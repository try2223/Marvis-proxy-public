/* ============================================================
   pages/logs.js —— 日志（原「设置」页）
   三块：服务状态、日志尾巴、备份。都是只读 + 一两个动作按钮。
   ============================================================ */

import { api, h, esc, fmtInt, toast, toastError } from '../core.js';

const fmtSize = (n) => {
  const v = Number(n) || 0;
  if (v >= 1048576) return (v / 1048576).toFixed(1) + ' MB';
  if (v >= 1024) return Math.round(v / 1024) + ' KB';
  return v + ' B';
};

const fmtTime = (ts) => (ts ? new Date(Number(ts) * 1000).toLocaleString('zh-CN', { hour12: false }) : '—');

async function safe(p) {
  try { return await p; } catch (e) { console.warn(e); return null; }
}

export default {
  sub: '服务状态、日志尾巴、备份、项目链接。',

  async render() {
    const [health, prov, backups] = await Promise.all([
      safe(api.get('/health')),
      safe(api.get('/v1/provider')),
      safe(api.get('/admin/backups')),
    ]);

    const root = h(`<div class="stack"></div>`);
    let live = true;

    /* ---- 1. 服务状态 ---- */
    const bind = (health && health.bind) || {};
    const uskey = (health && health.uskey) || {};
    const accounts = (health && health.accounts) || {};
    // last_cleanup 是对象：{ok, removed_files, removed_tasks, removed_usage, at}
    const cleanup = (health && health.last_cleanup) || {};
    const cleanupFull = cleanup.at ? String(cleanup.at).replace('T', ' ') : '—';
    /* 卡片窄，只留「月-日 时:分:秒」，完整时间挂 title */
    const cleanupAt = cleanupFull.replace(/^\d{4}-/, '');
    const items = [
      ['版本', health ? health.version : '—'],
      ['监听', `${bind.host || '?'}:${bind.port || '?'}`],
      ['进程', health && health.pid ? 'PID ' + health.pid : '—'],
      ['后端', uskey.backend || '—'],
      ['账号', `${fmtInt(accounts.active)} 在岗 / ${fmtInt(accounts.total)} 个`],
      ['在途', `${fmtInt(health && health.inflight)} / 8`],
      ['运行任务', fmtInt(health && health.tasks_running)],
      ['上次清理', cleanupAt, cleanupFull],
    ];
    root.appendChild(h(`
      <div class="stack" style="gap:10px">
        <div class="shead">
          <span class="shead-label">服务状态</span>
          <span class="shead-rule"></span>
          <span class="shead-meta">${esc(prov && prov.name ? prov.name + ' ' + (prov.version || '') : '本机')}${cleanup.at ? ' · 上次清理删 ' + fmtInt(cleanup.removed_files) + ' 文件 / ' + fmtInt(cleanup.removed_usage) + ' 条用量' : ''}</span>
        </div>
        <div class="strip strip-4">
          ${items.map(([k, v, t]) => `
            <div class="readout">
              <span class="readout-label">${esc(k)}</span>
              <span class="readout-value is-name" style="font-size:15px"${t ? ` title="${esc(t)}"` : ''}>${esc(String(v))}</span>
            </div>`).join('')}
        </div>
      </div>`));

    /* ---- 2. 日志 ---- */
    const logPre = h(`<pre class="log" id="log-pre">读取中…</pre>`);
    const logMeta = h(`<span class="shead-meta">—</span>`);
    const sel = h(`<select class="select" id="log-file" style="width:auto;min-width:132px;padding:5px 8px;font-size:11.5px">
        <option value="serve.log">serve.log</option>
        <option value="watchdog.log">watchdog.log</option>
      </select>`);
    const btn = h(`<button class="btn" type="button">刷新</button>`);

    async function loadLog() {
      const file = sel.value;
      logMeta.textContent = '读取中…';
      const r = await safe(api.get(`/admin/log?file=${encodeURIComponent(file)}&tail=200`));
      if (!live) return;
      if (!r || !r.ok) {
        logPre.textContent = (r && r.error) || '读不到日志';
        logMeta.textContent = '读取失败';
        return;
      }
      logPre.textContent = r.lines.length ? r.lines.join('\n') : '（空文件）';
      logPre.scrollTop = logPre.scrollHeight;
      logMeta.textContent = `${file} · 末尾 ${fmtInt(r.lines.length)} 行 · ${fmtSize(r.size)} · ${fmtTime(r.mtime)}`;
    }

    sel.addEventListener('change', loadLog);
    btn.addEventListener('click', loadLog);

    const logHead = h(`<div class="shead">
        <span class="shead-label">日志</span>
        <span class="shead-rule"></span>
      </div>`);
    logHead.appendChild(logMeta);
    logHead.appendChild(sel);
    logHead.appendChild(btn);
    const logStack = h(`<div class="stack" style="gap:10px"></div>`);
    logStack.appendChild(logHead);
    logStack.appendChild(logPre);
    root.appendChild(logStack);
    loadLog();

    /* ---- 3. 备份 ---- */
    const backupBody = h(`<tbody></tbody>`);
    const backupMeta = h(`<span class="shead-meta">—</span>`);
    const backupBtn = h(`<button class="btn" type="button">立即备份</button>`);

    function paintBackups(data) {
      const files = (data && data.files) || [];
      backupMeta.textContent = files.length
        ? `共 ${files.length} 个 · 最近 ${esc(files[files.length - 1].name)}`
        : '还没有备份';
      backupBody.innerHTML = files.length
        ? files.slice().reverse().map((f) => `
            <tr>
              <td class="cell-strong">${esc(f.name)}</td>
              <td class="r">${esc(fmtSize(f.size))}</td>
            </tr>`).join('')
        : '<tr><td colspan="2" class="cell-mute">还没有备份文件</td></tr>';
    }

    async function reloadBackups() {
      const d = await safe(api.get('/admin/backups'));
      if (live && d) paintBackups(d);
    }

    backupBtn.addEventListener('click', async () => {
      backupBtn.disabled = true;
      try {
        const r = await api.post('/admin/backup');
        toast(r && r.file ? '已备份 ' + r.file : '备份完成', 'good');
        await reloadBackups();
      } catch (e) {
        toastError(e);
      } finally {
        backupBtn.disabled = false;
      }
    });

    paintBackups(backups);
    const bkHead = h(`<div class="shead">
        <span class="shead-label">备份</span>
        <span class="shead-rule"></span>
      </div>`);
    bkHead.appendChild(backupMeta);
    bkHead.appendChild(backupBtn);
    const bkWrap = h(`<div class="tbl-wrap is-scroll" style="max-height:300px">
        <table class="tbl">
          <thead><tr><th>文件</th><th class="r">大小</th></tr></thead>
        </table>
      </div>`);
    bkWrap.querySelector('table').appendChild(backupBody);
    const bkStack = h(`<div class="stack" style="gap:10px"></div>`);
    bkStack.appendChild(bkHead);
    bkStack.appendChild(bkWrap);
    root.appendChild(bkStack);

    /* ---- 4. 页脚：GitHub 身份卡（从侧栏搬过来，手机上也能看到） ---- */
    root.appendChild(h(`
      <div class="me-foot is-mobile-only">
        <a class="me" href="https://github.com/yy158358" target="_blank" rel="noreferrer">
          <img class="me-avatar" src="/console/img/avatar.jpg" alt="yy158358" width="34" height="34">
          <span class="me-text">
            <span class="me-name">yy158358</span>
            <span class="me-sub">GitHub 主页</span>
          </span>
        </a>
        <a class="me-repo" href="https://github.com/yy158358/Marvis-proxy-public" target="_blank" rel="noreferrer">
          <span>Marvis-proxy-public</span><span class="me-arrow" aria-hidden="true">↗</span>
        </a>
      </div>`));

    return { node: root, cleanup() { live = false; } };
  },
};
