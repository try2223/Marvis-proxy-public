/* ============================================================
   pages/accounts.js —— 账号池
   一行一个号：左边身份 + 额度条（条在名字下面），中间今日用量与健康信息，右边操作。
   号一多就折叠：正常的号压成一行（约 52px），有问题的（失效/停用/3 天内到期）
   默认展开成完整版；列表头可「全部展开 / 全部收起」。
   ============================================================ */

import {
  api, h, esc, fmtInt, fmtAgo, fmtTime, fmtPct, fmtTok, fmtPts,
  ledTag, toast, toastError, copyBox, countUp, accSeqMap, seqNo,
} from '../core.js';

const STATE_KIND = { active: 'ok', disabled: 'warn', expired: 'bad' };
// 接口给的是原始英文状态词，界面上要说人话
const STATE_LABEL = { active: '正常', disabled: '已停用', expired: '已失效' };

const MODE_KEY = 'acc-expand-mode';   // auto | all | none
/* 号少时不值得折叠：一屏放得下就全展开，省一次点击 */
const AUTO_EXPAND_MAX = 6;
let totalCount = 0;

/* 有问题的号排前面：失效 → 停用 → 正常；同组按 id */
function rank(a) {
  if (a.status === 'expired') return 0;
  if (a.status === 'disabled') return 1;
  return 2;
}

/* 需要人看一眼的号：这些默认展开，正常号默认折叠 */
function isProblem(a) {
  if (a.status !== 'active') return true;
  if (a.days_left !== null && a.days_left < 3) return true;
  return false;
}

/* 额度条：没拿到上游数据时先占位，别显示 0 骗人 */
function quotaHtml(w) {
  if (!w) return `<div class="acc-bar"><i style="width:0%"></i></div>
    <div class="acc-quota-num"><span class="cell-mute">额度读取中…</span></div>`;
  if (!w.ok || w.used === null || w.total === null) {
    return `<div class="acc-bar"><i style="width:0%"></i></div>
      <div class="acc-quota-num"><span class="cell-mute">额度读取失败 · 上游没给数</span></div>`;
  }
  const pct = Number(w.percent) || 0;
  const cls = pct > 90 ? ' is-alert' : pct > 70 ? ' is-warn' : '';
  return `<div class="acc-bar${cls}"><i style="width:${Math.min(100, pct).toFixed(1)}%"></i></div>
    <div class="acc-quota-num">${esc(fmtPts(w.used))} / ${esc(fmtPts(w.total))}
      <em>${esc(fmtPct(pct))}</em></div>`;
}

function usageHtml(t) {
  if (!t) return '今日用量读取中…';
  if (!t.requests) return '今日还没有请求';
  return `今日 ${esc(fmtInt(t.requests))} 次 · 输入 ${esc(fmtTok(t.prompt))} · 输出 ${esc(fmtTok(t.completion))} · 消耗 ${esc(fmtPts(t.spend))}`;
}

/* 折叠态那一行只留一句话：次数 + 消耗，够判断“这号今天忙不忙” */
function compactUsageHtml(t) {
  if (!t) return '今日用量读取中…';
  if (!t.requests) return '今日还没有请求';
  return `今日 ${esc(fmtInt(t.requests))} 次 · 消耗 ${esc(fmtPts(t.spend))}`;
}

function metaHtml(a) {
  const days = a.days_left;
  const expText = days === null ? '余期未知' : days < 0 ? `已过期 ${Math.abs(days)} 天` : `余期 ${days.toFixed(0)} 天`;
  const expCls = days !== null && days < 0 ? ' is-bad' : days !== null && days < 4 ? ' is-warn' : '';
  return `<div class="acc-meta">
      <span title="${esc(fmtTime(a.last_used))}">上次 ${esc(fmtAgo(a.last_used))}</span>
      <span>在途 ${esc(a.inflight)}</span>
      <span class="${expCls.trim()}">${esc(expText)}</span>
      <span class="acc-note" data-slot="note" title="点击编辑备注" role="button" tabindex="0">备注 ${esc(a.note || '—')}</span>
    </div>`;
}

function rowHtml(a, open, seq) {
  const kind = STATE_KIND[a.status] || 'idle';
  const stateText = a.status === 'active' ? '正常' : (STATE_LABEL[a.status] || a.status);
  const tag = ledTag(stateText, kind);
  const bad = a.status === 'expired' ? ' is-bad' : '';

  const idbox = `<div class="acc-idbox">
      <div class="acc-idline">
        <span class="acc-id" title="数据库 id ${esc(a.id)}">${esc(seqNo(seq, a.id, '#' + a.id))}</span>
        <span class="acc-oid" title="OpenID 前 6 位（脱敏）">${esc(a.openid || a.tail || '')}</span>
        ${a.current ? '<span class="acc-cur">使用中</span>' : ''}
        ${tag}
      </div>
    </div>`;
  /* 额度条独占一行、横贯整行（2026-11-29 用户要求「把进度条调长，字放条的下边」）：
     数字跟在条下面，左端是「已用 / 总额度」，右端是百分比。 */
  const quota = `<div class="acc-quota" data-slot="quota">${quotaHtml(a.wallet)}</div>`;

  if (!open) {
    return `<article class="acc-item is-compact${bad}" data-id="${a.id}" title="点击展开">
      ${idbox}
      ${quota}
      <div class="acc-body">
        <div class="acc-usage" data-slot="usage">${compactUsageHtml(a.today)}</div>
        ${metaHtml(a)}
      </div>
      <div class="acc-acts"><button class="btn btn-xs btn-ghost" data-act="more" type="button" title="更多操作">⋯</button></div>
    </article>`;
  }

  return `<article class="acc-item${bad}" data-id="${a.id}">
    ${idbox}
    ${quota}
    <div class="acc-body">
      <div class="acc-usage" data-slot="usage">${usageHtml(a.today)}</div>
      ${metaHtml(a)}
    </div>
    <div class="acc-acts">
      ${a.current
        ? '<button class="btn btn-xs btn-ghost" data-act="use" type="button" disabled>使用中</button>'
        : `<button class="btn btn-xs btn-primary" data-act="use" type="button"${a.status === 'active' ? '' : ' disabled'}>切到此号</button>`}
      <button class="btn btn-xs btn-ghost" data-act="refresh" type="button">续期</button>
      <button class="btn btn-xs btn-ghost" data-act="toggle" type="button">${a.status === 'active' ? '禁用' : '启用'}</button>
      <button class="btn btn-xs btn-danger" data-act="delete" type="button">删除</button>
    </div>
  </article>`;
}

export default {
  sub: '手动选号：服务端只用「使用中」那一个号，不自动轮换、不自动换号。要换就在行上点「切到此号」。',

  async render() {
    const root = h(`<div class="stack"></div>`);

    /* ---------------- 折叠状态 ---------------- */
    let mode = 'auto';
    try { mode = localStorage.getItem(MODE_KEY) || 'auto'; } catch (e) { /* 隐私模式 */ }
    const overrides = new Map();   // 单行的临时展开/收起，优先于 mode

    function isOpen(a) {
      if (overrides.has(a.id)) return overrides.get(a.id);
      if (mode === 'all') return true;
      if (mode === 'none') return false;
      if (totalCount <= AUTO_EXPAND_MAX) return true;
      return isProblem(a);
    }

    /* ---------------- 读数带 ---------------- */
    const strip = h(`<div class="strip">
      <div class="readout is-good"><span class="readout-label">正常</span>
        <span class="readout-value"><span class="rv-main">0</span><span class="readout-unit">个</span></span>
        <span class="readout-note" data-note="act">—</span></div>
      <div class="readout"><span class="readout-label">在岗</span>
        <span class="readout-value"><span class="rv-main">—</span></span>
        <span class="readout-note" data-note="cur">—</span></div>
      <div class="readout"><span class="readout-label">已失效</span>
        <span class="readout-value"><span class="rv-main">0</span><span class="readout-unit">个</span></span>
        <span class="readout-note" data-note="exp">—</span></div>
      <div class="readout"><span class="readout-label">池内额度</span>
        <span class="readout-value"><span class="rv-main">—</span></span>
        <span class="readout-note" data-note="quota">读取上游额度…</span></div>
    </div>`);

    /* ---------------- 加号面板 ---------------- */
    const addPanel = h(`
      <div class="block" id="add-panel" style="display:none">
        <div class="shead"><span class="shead-label">加号</span><span class="shead-rule"></span>
          <span class="shead-meta">授权链接约 5 分钟有效</span></div>
        <div class="well" style="padding:16px">
          <p class="field-hint" style="margin:0 0 12px">
            ⚠️ <strong>别连着加号</strong>：短时间内加超过两个号会直接招来风控（新号一登录就
            <code>403 / 4100404</code>，严重时整池暂停）。加完一个先用它跑一句话，确认能出内容，再加下一个。
          </p>
          <div class="form-row">
            <div class="field" style="min-width:150px">
              <label class="field-label" for="login-type">登录方式</label>
              <select class="select" id="login-type">
                <option value="QC">QQ 登录</option>
                <option value="WX">微信登录</option>
              </select>
            </div>
            <button class="btn btn-primary" id="login-start">生成授权链接</button>
          </div>
          <div id="login-step2" style="display:none;margin-top:16px">
            <div class="field">
              <span class="field-label">在手机浏览器打开</span>
              <div id="login-url"></div>
              <p class="field-hint" id="login-hint"></p>
              <p class="field-hint" id="login-expire"></p>
            </div>
            <div class="field" style="margin-top:16px">
              <label class="field-label" for="login-text">把落地页整段内容粘回来</label>
              <textarea class="textarea" id="login-text" placeholder="JSON 正文优先；没有就贴地址栏整条 URL"></textarea>
              <p class="field-hint">回填后调用 <code>POST /admin/login/exchange</code>，凭证直接入库，不会回显明文。</p>
            </div>
            <div class="row" style="margin-top:12px">
              <button class="btn btn-primary" id="login-exchange">兑换并加入池子</button>
              <button class="btn btn-ghost" id="login-cancel">取消</button>
            </div>
          </div>
        </div>
      </div>`);

    const addBtn = h(`<button class="btn btn-xs btn-primary" id="add-open" type="button">＋ 加号</button>`);
    addBtn.addEventListener('click', () => {
      const open = addPanel.style.display === 'none';
      addPanel.style.display = open ? '' : 'none';
      addBtn.textContent = open ? '收起' : '＋ 加号';
      if (open) {
        addPanel.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        document.getElementById('login-type').focus();
      }
    });

    /* 一键探测：以前每行一个「探测」，号多了要点 N 次；现在列表头一次全打（并发 4 路）。
       结果用列表上方居中的气泡弹一下，2 秒后自己消失——不用全局吐司（在右下角，离按钮太远）。 */
    const probeNote = h(`<div class="acc-probe-note" id="probe-note" style="display:none"><span class="acc-bubble"></span></div>`);
    const probeBubble = probeNote.querySelector('.acc-bubble');
    let probeTimer = 0;
    function sayBubble(text, kind, ms) {
      clearTimeout(probeTimer);
      /* 浮层贴到列表头的正下方、内容列居中，不挤动列表 */
      const hb = head.getBoundingClientRect();
      const cb = cardsWrap.getBoundingClientRect();
      probeNote.style.left = cb.left + 'px';
      probeNote.style.width = cb.width + 'px';
      probeNote.style.top = (hb.bottom + 6) + 'px';
      probeNote.style.display = '';
      probeBubble.className = 'acc-bubble' + (kind ? ' is-' + kind : '');
      probeBubble.textContent = text;
      probeBubble.classList.remove('is-out');
      /* 重新触发入场动画：摘掉节点再放回 */
      void probeBubble.offsetWidth;
      if (ms > 0) {
        probeTimer = setTimeout(() => {
          probeBubble.classList.add('is-out');
          probeTimer = setTimeout(() => { probeNote.style.display = 'none'; }, 220);
        }, ms);
      }
    }
    const probeAllBtn = h(`<button class="btn btn-xs btn-ghost" id="probe-all" type="button">一键探测</button>`);
    probeAllBtn.addEventListener('click', async () => {
      const label = probeAllBtn.textContent;
      probeAllBtn.disabled = true;
      probeAllBtn.textContent = '探测中…';
      sayBubble('正在探测（并发 4）…', '', 0);
      try {
        const r = await api.post('/admin/accounts/probe-all', {});
        const res = r.results || [];
        const secs = ((r.ms || 0) / 1000).toFixed(1);
        const at = new Date().toLocaleTimeString('zh-CN', { hour12: false });
        if (!res.length) {
          sayBubble('池子里还没有号', 'bad', 2000);
        } else if (res.every((x) => x.ok)) {
          sayBubble(`探测 ${res.length}/${res.length} 全部通过 · ${secs}s · ${at}`, 'good', 2000);
        } else {
          const bad = res.filter((x) => !x.ok)
            .map((x) => `#${x.id}${x.status ? ' ' + x.status : ''}${x.msg ? ' ' + String(x.msg).slice(0, 60) : ''}`);
          sayBubble(`探测 ${r.passed}/${r.total} 通过 · ${secs}s · ${at} —— ${bad.join('；')}`, 'bad', 2000);
        }
        await reload();
      } catch (err) {
        sayBubble('探测失败：' + (err && err.message ? err.message : String(err)), 'bad', 2000);
      } finally {
        probeAllBtn.disabled = false;
        probeAllBtn.textContent = label;
      }
    });

    const toggleAllBtn = h(`<button class="btn btn-xs btn-ghost" id="toggle-all" type="button">全部展开</button>`);
    toggleAllBtn.addEventListener('click', () => {
      mode = mode === 'all' ? 'none' : 'all';
      overrides.clear();
      try { localStorage.setItem(MODE_KEY, mode); } catch (e) { /* 忽略 */ }
      paint(rowsCache);
    });

    /* ---------------- 列表 ---------------- */
    const cardsWrap = h(`<div class="acc-list"></div>`);
    const detailMap = new Map();
    let rowsCache = [];
    let countsCache = {};

    function view(a) {
      const d = detailMap.get(a.id);
      return d ? { ...a, ...d } : a;
    }

    function paint(rows, counts) {
      rowsCache = rows;
      if (counts) countsCache = counts;
      const c = countsCache || {};
      const cells = strip.querySelectorAll('.rv-main');
      countUp(cells[0], c.active || 0, (v) => String(Math.round(v)));
      countUp(cells[2], c.expired || 0, (v) => String(Math.round(v)));
      strip.children[0].classList.toggle('is-alert', (c.expired || 0) > 0);
      strip.children[2].classList.toggle('is-alert', (c.expired || 0) > 0);

      const notes = strip.querySelectorAll('[data-note]');
      const expiring = rows.filter((a) => a.days_left !== null && a.days_left >= 0 && a.days_left < 4);
      notes[0].textContent = `共 ${c.total || 0} 个号在池子里`;
      /* 「在岗」这格放当前号：所有请求都走它（不再轮换） */
      const curRow = rows.find((a) => a.current) || rows.find((a) => a.id === c.active_id) || null;
      cells[1].textContent = curRow ? seqNo(accSeqMap(rows), curRow.id, '#' + curRow.id) : '—';
      notes[1].textContent = curRow ? '所有请求都走这个号' : '没有可用的在岗号';
      notes[2].textContent = (c.expired || 0) > 0 ? '需重新授权才能恢复' : '没有失效的号';
      if (expiring.length) notes[3].textContent = `${expiring.length} 个号即将到期`;

      totalCount = rows.length;
      const sorted = rows.slice().sort((x, y) => rank(x) - rank(y) || x.id - y.id);
      const seq = accSeqMap(rows);
      cardsWrap.innerHTML = sorted.map((a) => rowHtml(view(a), isOpen(a), seq)).join('');

      const collapsed = sorted.filter((a) => !isOpen(a)).length;
      toggleAllBtn.textContent = collapsed > 0 ? `全部展开（${sorted.length - collapsed}/${sorted.length}）` : '全部收起';
    }

    async function reload() {
      const data = await api.get('/admin/accounts');
      paint(data.accounts || [], data.counts);

      /* 额度与今日用量是第二次请求：上游钱包最慢 25 秒，
         先把状态、按钮放出来，别让整页等在那儿转圈。 */
      api.get('/admin/accounts?detail=1').then((d) => {
        const detail = (d && d.accounts) || [];
        if (!detail.length) return;
        let used = 0; let total = 0; let got = false;
        detail.forEach((a) => {
          detailMap.set(a.id, { today: a.today, wallet: a.wallet });
          if (a.wallet && a.wallet.ok) {
            used += Number(a.wallet.used) || 0;
            total += Number(a.wallet.total) || 0;
            got = true;
          }
        });
        /* 整排重画：折叠态与展开态的额度块结构不同，逐节点改容易漏 */
        paint(rowsCache, countsCache);

        const cells = strip.querySelectorAll('.rv-main');
        if (got && total) {
          countUp(cells[3], total, fmtPts);
          const pct = (used / total) * 100;
          strip.children[3].querySelector('[data-note="quota"]').textContent =
            `已用 ${fmtPts(used)} · ${fmtPct(pct)}`;
          strip.children[3].classList.toggle('is-alert', pct > 90);
        } else {
          cells[3].textContent = '—';
          strip.children[3].querySelector('[data-note="quota"]').textContent = '上游额度读取失败';
        }
      }).catch(() => {
        strip.children[3].querySelector('[data-note="quota"]').textContent = '上游额度读取失败';
      });
    }

    /* ---------------- 行操作 ---------------- */
    let menuEl = null;

    function closeMenu() {
      if (menuEl) {
        if (menuEl._off) document.removeEventListener('click', menuEl._off);
        menuEl.remove();
        menuEl = null;
      }
    }

    function openMenu(btn, id) {
      closeMenu();
      const a = rowsCache.find((x) => String(x.id) === String(id));
      if (!a) return;
      const m = h(`<div class="acc-menu">
        ${a.current ? '' : `<button type="button" data-m="use"${a.status === 'active' ? '' : ' disabled'}>切到此号</button>`}
        <button type="button" data-m="refresh">续期</button>
        <button type="button" data-m="toggle">${a.status === 'active' ? '禁用' : '启用'}</button>
        <button type="button" data-m="delete" class="is-danger">删除</button>
      </div>`);
      document.body.appendChild(m);
      const r = btn.getBoundingClientRect();
      const w = 104;
      m.style.left = `${Math.max(8, Math.min(window.innerWidth - w - 8, r.right - w))}px`;
      m.style.top = `${r.bottom + 4}px`;
      const hgt = m.offsetHeight;
      if (r.bottom + 4 + hgt > window.innerHeight - 8) {
        m.style.top = `${Math.max(8, r.top - hgt - 4)}px`;
      }
      menuEl = m;

      m.addEventListener('click', (ev) => {
        const b = ev.target.closest('button[data-m]');
        if (!b) return;
        ev.stopPropagation();
        const act = b.dataset.m;
        closeMenu();
        runAction(id, act);
      });

      setTimeout(() => {
        const off = (ev) => {
          if (m.contains(ev.target)) return;
          closeMenu();
        };
        document.addEventListener('click', off);
        m._off = off;
      }, 0);
    }

    async function runAction(id, act) {
      try {
        if (act === 'delete') {
          if (!window.confirm(`确定删除 #${id}？这个号会连同凭证一起移除，撤不回来。`)) return;
          await api.post(`/admin/accounts/${id}/delete`);
          toast(`已删除 #${id}`, 'good');
        } else if (act === 'toggle') {
          const a = rowsCache.find((x) => String(x.id) === String(id));
          const isActive = a ? a.status === 'active' : true;
          await api.post(`/admin/accounts/${id}/${isActive ? 'disable' : 'enable'}`);
          toast(`#${id} 已${isActive ? '禁用' : '启用'}`, 'good');
        } else if (act === 'use') {
          const r = await api.post(`/admin/accounts/${id}/use`, {});
          toast(`已切到 #${id}${r && r.active_id ? '' : ''}`, 'good');
        } else if (act === 'refresh') {
          await api.post(`/admin/accounts/${id}/refresh`, {});
          toast(`#${id} 已续期`, 'good');
        }
        await reload();
      } catch (err) {
        toastError(err);
      }
    }

    /* 事件委托：备注编辑 → 按钮 → 展开/收起 */
    cardsWrap.addEventListener('click', (e) => {
      const noteEl = e.target.closest('[data-slot="note"]');
      if (noteEl && !noteEl.classList.contains('is-editing')) {
        const card = noteEl.closest('.acc-item');
        openNoteEditor(card, card.dataset.id);
        return;
      }

      const btn = e.target.closest('button[data-act]');
      if (btn) {
        const card = btn.closest('.acc-item');
        const id = card.dataset.id;
        const act = btn.dataset.act;
        if (act === 'more') { openMenu(btn, id); return; }
        btn.disabled = true;
        runAction(id, act).finally(() => { btn.disabled = false; });
        return;
      }

      const card = e.target.closest('.acc-item');
      if (card) {
        const a = rowsCache.find((x) => String(x.id) === String(card.dataset.id));
        if (a) {
          overrides.set(a.id, !isOpen(a));
          paint(rowsCache);
        }
      }
    });

    /* 备注就地编辑：点「备注 …」把这一处换成输入框，回车/保存提交 */
    function openNoteEditor(card, id) {
      const slot = card.querySelector('[data-slot="note"]');
      if (!slot) return;
      const cur = (slot.textContent || '').replace(/^备注\s*/, '');
      slot.classList.add('is-editing');
      slot.innerHTML = `
        <input class="input acc-note-input" type="text" maxlength="200" value="${esc(cur === '—' ? '' : cur)}"
               placeholder="这个号用在哪、怎么来的…">
        <button class="btn btn-xs btn-primary" data-act="note-save" type="button">保存</button>
        <button class="btn btn-xs btn-ghost" data-act="note-cancel" type="button">取消</button>`;
      const input = slot.querySelector('input');
      input.focus();
      input.select();

      const save = async () => {
        const note = input.value.trim();
        try {
          await api.post(`/admin/accounts/${id}/note`, { note });
          toast(`#${id} 备注已保存`, 'good');
          await reload();
        } catch (err) { toastError(err); }
      };
      slot.querySelector('[data-act="note-save"]').addEventListener('click', save);
      slot.querySelector('[data-act="note-cancel"]').addEventListener('click', () => reload());
      input.addEventListener('keydown', (ev) => {
        if (ev.key === 'Enter') { ev.preventDefault(); save(); }
        if (ev.key === 'Escape') reload();
      });
    }

    /* ---------------- 加号交互 ---------------- */
    const typeSel = addPanel.querySelector('#login-type');
    const startBtn = addPanel.querySelector('#login-start');
    const step2 = addPanel.querySelector('#login-step2');
    const urlBox = addPanel.querySelector('#login-url');
    const hintEl = addPanel.querySelector('#login-hint');
    const expireEl = addPanel.querySelector('#login-expire');

    startBtn.addEventListener('click', async () => {
      startBtn.disabled = true;
      startBtn.textContent = '生成中…';
      try {
        const r = await api.post('/admin/login/start', { type: typeSel.value });
        urlBox.innerHTML = '';
        urlBox.appendChild(copyBox(r.url, '授权链接'));
        hintEl.textContent = r.hint || '';
        expireEl.textContent = r.expires_note || '';
        step2.style.display = '';
        addPanel.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      } catch (err) {
        toastError(err);
      } finally {
        startBtn.disabled = false;
        startBtn.textContent = '重新生成链接';
      }
    });

    addPanel.querySelector('#login-cancel').addEventListener('click', () => {
      step2.style.display = 'none';
      urlBox.innerHTML = '';
      addPanel.querySelector('#login-text').value = '';
    });

    addPanel.querySelector('#login-exchange').addEventListener('click', async (e) => {
      const btn = e.target;
      const text = addPanel.querySelector('#login-text').value.trim();
      if (!text) { toast('先粘贴落地页内容', 'bad'); return; }
      btn.disabled = true;
      btn.textContent = '兑换中…';
      try {
        const r = await api.post('/admin/login/exchange', { text });
        const probe = r.probe || {};
        toast(`已加入池子 #${r.id}（${r.source}），探测${probe.ok ? '通过' : '未通过'}`, probe.ok ? 'good' : 'bad');
        step2.style.display = 'none';
        urlBox.innerHTML = '';
        addPanel.querySelector('#login-text').value = '';
        await reload();
      } catch (err) {
        toastError(err);
      } finally {
        btn.disabled = false;
        btn.textContent = '兑换并加入池子';
      }
    });

    /* ---------------- 组装 ---------------- */
    const head = h(`<div class="shead">
      <span class="shead-label">账号池</span><span class="shead-rule"></span>
      <span class="shead-meta">号少时全部展开 · 号多时只展开有问题的 · 点行切换</span>
    </div>`);
    head.appendChild(toggleAllBtn);
    head.appendChild(probeAllBtn);
    head.appendChild(addBtn);

    root.appendChild(strip);
    root.appendChild(addPanel);
    root.appendChild(head);
    root.appendChild(probeNote);
    root.appendChild(cardsWrap);

    await reload();

    return { node: root, cleanup: closeMenu };
  },
};
