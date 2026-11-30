/* ============================================================
   pages/overview.js —— 概览
   一屏四块：当前账号（含输出速度与额度进度）、今日读数、最近请求、页脚。
   数字口径：用量与金额只算本代理自己记录的行；额度来自上游钱包（整体余量）。
   ============================================================ */

import {
  api, h, esc, fmtInt, fmtPct, fmtTok, fmtPts, fmtPtsNum, ptsCell,
  countUp,
} from '../core.js';
import { estimateBuckets, fmtMoney, priceNote } from '../pricing.js';

/* 时间与耗时：表格、英雄格共用 */
const clock = (at) => new Date((Number(at) || 0) * 1000)
  .toLocaleTimeString('zh-CN', { hour12: false });
const dur = (ms) => {
  const n = Number(ms) || 0;
  if (n < 1000) return Math.round(n) + 'ms';
  if (n < 60000) return (n / 1000).toFixed(1) + 's';
  return (n / 60000).toFixed(1) + 'm';
};

const scaleText = (n, sc) => {
  const v = (Number(n) || 0) / sc;
  if (sc === 1e4) return Math.abs(Number(n) || 0) < 1e6 ? v.toFixed(1) : String(Math.round(v));
  if (sc === 1e8) return String(v.toFixed(1)).replace(/\.0$/, '');
  return String(Math.round(v));
};

async function safe(p) {
  try { return await p; } catch (e) { console.warn(e); return null; }
}

export default {
  sub: '当前账号、今日用量与费用估算、额度余量、最近请求。',

  async render() {
    const [health, acc, today, routing, trace, trImg] = await Promise.all([
      safe(api.get('/health')),
      safe(api.get('/admin/accounts')),
      // 服务端已按「本机今天 × 模型 × 高峰/空闲」拆好，回包几百字节；
      // 原来拉 1000 条逐条行（383 KB）在手机上要等好几秒，切页时就是一片空白。
      safe(api.get('/admin/cost?today=1')),
      safe(api.get('/admin/routing')),
      // 分两次取：对话量大的时候 100 条窗口十几分钟就刷满，生图会被挤出去
      safe(api.get('/admin/trace?limit=100&minutes=1440&kind=chat')),
      safe(api.get('/admin/trace?limit=60&minutes=1440&kind=image')),
    ]);

    if (!health) {
      return { node: h(`<div class="notice is-bad"><strong>读不到 /health。</strong><br>服务可能没起来，或者令牌不对。</div>`) };
    }

    const counts = acc && acc.counts ? acc.counts : { total: 0, active: 0, cooling: 0, expired: 0 };
    const accList = (acc && acc.accounts) || [];

    /* ---- 今日汇总（服务端算好）---- */
    const sums = (today && today.total) || { requests: 0, prompt: 0, completion: 0, cache: 0 };
    const est = estimateBuckets((today && today.models) || []);
    const sp = (today && today.speed) || { n: 0, tps: 0 };
    const complete = true;   // 服务端按零点切好，不存在「跨天」的推定

    /* ---- 当前账号 ---- */
    const hop = routing && routing.last_hop ? routing.last_hop : null;
    const routeAccs = (routing && routing.accounts) || [];
    const hopAcc = hop ? routeAccs.find((a) => a.id === hop.account_id) || null : null;
    const busiest = accList.slice().sort((a, b) => (Number(b.last_used) || 0) - (Number(a.last_used) || 0))[0] || null;
    const curId = hop ? hop.account_id : (busiest ? busiest.id : null);

    const curLabel = hopAcc ? hopAcc.label : hop ? hop.label : (busiest ? busiest.openid : '—');
    const curState = hopAcc ? (hopAcc.status === 'active' ? (hopAcc.usable === false ? '打满' : '在岗')
      : hopAcc.status === 'expired' ? '已失效' : '停用')
      : busiest ? (busiest.status === 'active' ? '在岗' : busiest.status) : '';
    const curNote = hop
      ? `${clock(hop.at)} 最近一次 · 在途 ${hopAcc ? hopAcc.inflight : 0}`
      : busiest ? `${clock(busiest.last_used)} 最近使用` : '今天还没有请求';

    const root = h(`<div class="stack"></div>`);

    /* ---- 块 0：风控熔断横幅（上游 403/4100404 时池内整体暂停）----
       暂停期内所有对话请求直接 503、不碰上游，所以这一条要放在最上面，
       否则用户只会看到「模型不回话」而不知道原因。 */
    const risk = (health && health.risk) || {};
    if (risk.paused) {
      root.appendChild(h(`
        <div class="notice is-bad" id="risk-banner">
          <strong>上游风控期，池内已暂停。</strong>
          剩余 ${esc(fmtInt(risk.remaining))} 秒（到 ${esc(risk.until || '—')}）· 触发码 ${esc(risk.reason || '403/4100404')}
          · 期间请求直接返回 503，不会打到上游。
          <button class="btn btn-ghost" id="risk-resume">立即恢复</button>
        </div>`));
    }

    /* ---- 块 1：当前账号 + 输出速度 + 额度进度 ---- */
    root.appendChild(h(`
      <div class="hero">
        <div class="hero-cell">
          <span class="hero-label">当前账号</span>
          <span class="hero-name">${esc(curLabel)}<em class="${curState === '在岗' ? '' : 'is-off'}">${esc(curState)}</em></span>
          <span class="hero-meta">${esc(curNote)}</span>
        </div>
        <div class="hero-cell">
          <span class="hero-label">输出速度</span>
          <span class="hero-num"><span id="hero-tps">—</span><u>tok/s</u></span>
          <span class="hero-meta" id="hero-tps-note">—</span>
        </div>
        <div class="hero-cell">
          <span class="hero-label">额度</span>
          <span class="hero-num"><span id="hero-quota-used">—</span><u>点已用</u></span>
          <span class="hero-bar" id="hero-bar"><i style="width:0%"></i></span>
          <span class="hero-meta" id="hero-quota">读取上游额度…</span>
        </div>
      </div>`));

    let alive = true;
    if (sp.n) {
      const tpsEl = root.querySelector('#hero-tps');
      countUp(tpsEl, sp.tps, (n) => (Number(n) || 0).toFixed(1));
    }

    /* ---- 输出速度：口径同 DSH（服务端累加已结算的请求再相除）----
       TPS = Σ 输出token ÷ Σ (落库时刻 − 首token时刻)，不含排队与 TTFT；
       分母只算已结算的流式请求（ttft_ms > 0 且解码时长 > 0.5 秒），不做实时估算。
       统计窗口固定为自然日 00:00–23:59（服务端 sp_since/sp_until 给定）。 */
    const tpsNote = root.querySelector('#hero-tps-note');
    if (tpsNote) {
      const secs = (Number(sp.decode_ms) || 0) / 1000;
      tpsNote.textContent = sp.n
        ? `00:00–23:59 · ${sp.n} 条已结算 · 解码 ${secs >= 60 ? (secs / 60).toFixed(1) + ' 分' : secs.toFixed(0) + ' 秒'}`
        : '今天（00:00–23:59）还没有可计的生成';
    }

    /* ---- 块 2：今日读数 ---- */
    const totalTokens = (Number(sums.prompt) || 0) + (Number(sums.completion) || 0);
    const promptTokens = Number(sums.prompt) || 0;
    const completionTokens = Number(sums.completion) || 0;
    const reqs = Number(sums.requests) || 0;

    const strip = h(`
      <div class="strip">
        <div class="readout">
          <span class="readout-label">账号</span>
          <span class="readout-value" data-count="${counts.total}" data-scale="1"><span class="rv-main">0</span><span class="readout-unit">个</span></span>
          <span class="readout-note">在岗 ${fmtInt(counts.active)}${counts.cooling ? ' · 冷却 ' + fmtInt(counts.cooling) : ''}${counts.expired ? ' · 失效 ' + fmtInt(counts.expired) : ''}</span>
        </div>

        <div class="readout">
          <span class="readout-label">今日请求</span>
          <span class="readout-value" data-count="${reqs}" data-scale="1"><span class="rv-main">0</span><span class="readout-unit">次</span></span>
          <span class="readout-note">${est.rows ? '已计费 ' + fmtInt(est.rows) + ' 条' : '—'}</span>
        </div>

        <div class="readout">
          <span class="readout-label">今日用量</span>
          <span class="readout-value" data-count="${totalTokens}" data-scale="1" data-fmt="tok"><span class="rv-main">0</span><span class="readout-unit">token</span></span>
          <span class="readout-note">输入 ${esc(fmtTok(promptTokens))} · 输出 ${esc(fmtTok(completionTokens))}</span>
        </div>

        <div class="readout">
          <span class="readout-label">预估金额</span>
          <span class="readout-value">${esc(fmtMoney(est.total))}${complete ? '' : '<span class="readout-unit">起</span>'}</span>
          <span class="readout-note">按刊例价 · 逐条按时刻</span>
        </div>

        <div class="readout" id="total-quota-cell">
          <span class="readout-label">账号总额度</span>
          <span class="readout-value"><span id="tq-used">—</span></span>
          <span class="readout-bar" id="tq-bar"><i style="width:0%"></i></span>
          <span class="readout-note" id="tq-note">池内合计 · 上游口径</span>
        </div>
      </div>`);

    strip.querySelectorAll('[data-count]').forEach((el) => {
      const to = Number(el.dataset.count) || 0;
      const sc = Number(el.dataset.scale) || 1;
      /* token 量级用细粒度单位滚动（1.05亿），其余走万/亿的粗口径 */
      const fmt = el.dataset.fmt === 'tok' ? fmtTok : (n) => scaleText(n, sc);
      countUp(el.querySelector('.rv-main'), to, fmt);
    });
    root.appendChild(strip);

    /* ---- 块 3：告警（有才显示） ---- */
    const alerts = [];
    const expiredList = accList.filter((a) => a.status === 'expired');
    const coolingList = accList.filter((a) => a.cooldown > 0);
    const expiringList = accList.filter((a) => a.days_left !== null && a.days_left !== undefined && a.days_left >= 0 && a.days_left < 4);
    if (expiredList.length) alerts.push({ kind: 'bad', text: `${expiredList.length} 个号已失效，不再参与调度。`, detail: expiredList.map((a) => a.openid).join('、') });
    if (expiringList.length) alerts.push({ kind: 'warn', text: `${expiringList.length} 个号 4 天内到期。`, detail: expiringList.map((a) => `${a.openid}（余 ${a.days_left} 天）`).join('、') });
    if (coolingList.length) alerts.push({ kind: 'warn', text: `${coolingList.length} 个号正在冷却，等退避结束。`, detail: coolingList.map((a) => `${a.openid}（${a.cooldown}s）`).join('、') });
    if (counts.total > 0 && counts.active === 0) alerts.push({ kind: 'bad', text: '账号池里没有一个在岗的号，所有请求都会失败。', detail: '去「账号池」加号或启用被停用的账号。' });
    if (alerts.length) {
      root.appendChild(h(`<div class="alerts">${alerts.map((a) => `
        <div class="notice is-${a.kind}">
          <strong>${esc(a.text)}</strong>
          <span class="alert-detail">${esc(a.detail)}</span>
        </div>`).join('')}</div>`));
    }

    /* ---- 块 4：最近请求 ---- */
    // 两条流合并：生图优先占位（最多 40 条），剩下的名额给对话，再按时间倒序。
    // 不能「先合并再截 100」——聊天密的时候 100 条只覆盖十几分钟，生图会被整批截掉。
    const imgItems = ((trImg && trImg.items) || []).slice(0, 40);
    const chatItems = (trace && trace.items) || [];
    const items = imgItems.concat(chatItems.slice(0, Math.max(0, 100 - imgItems.length)))
      .sort((a, b) => (Number(b.at) || 0) - (Number(a.at) || 0));
    const rows = items.slice(0, 100).map((r) => {
      const bad = Number(r.status) >= 400;
      const outTok = Number(r.completion_tokens) || 0;
      // 生图行：上游不回 token，输出列改显示尺寸，消耗列用它事后量到的额度点
      const isImg = (r.kind || 'chat') === 'image';
      const pts = isImg
        ? (r.points == null ? null : Number(r.points))
        : (((Number(r.prompt_tokens) || 0) - (Number(r.cache_tokens) || 0) + (Number(r.completion_tokens) || 0)) / 2);
      const outCell = isImg ? esc(r.slot || '—') : (outTok ? esc(fmtTok(outTok)) : '—');
      const typeCell = isImg ? '生图' : (r.stream ? '流式' : '单次');
      const costCell = esc(isImg ? ptsCell(r) : fmtPtsNum(pts));
      // 生图行的悬停文案：去掉 detail 开头的 [img_xxx] 标记，只留提示词摘要
      const clip = isImg
        ? ((r.detail || '').replace(/^\[[^\]]+\]\s*/, '') || r.model || '')
        : (r.model || '');
      // 账号列：#1 / #2 这种序号；有备注的号把备注放悬停里
      const accNo = r.acc_no || '';
      const accCell = accNo
        ? `<span title="${esc(r.account || '')}">${esc(accNo)}</span>`
        : '<span class="cell-mute">—</span>';
      return `<tr${bad ? ' class="is-hot"' : ''}>
        <td class="nowrap cell-mute">${esc(clock(r.at))}</td>
        <td class="cell-strong"><div class="clip" title="${esc(clip)}">${esc(r.model || '—')}</div></td>
        <td class="nowrap cell-mute">${accCell}</td>
        <td class="r">${outCell}</td>
        <td class="r">${esc(dur(r.ms))}</td>
        <td class="r ${bad ? '' : 'cell-mute'}">${esc(String(r.status || ''))}</td>
        <td class="cell-caps">${typeCell}</td>
        <td class="r ${isImg && !(Number(r.points) > 0) ? 'cell-mute' : ''}">${costCell}</td>
      </tr>`;
    }).join('');

    root.appendChild(h(`
      <div class="stack" style="gap:10px">
        <div class="shead">
          <span class="shead-label">最近请求</span>
          <span class="shead-rule"></span>
          <span class="shead-meta">近 24 小时 · 最多 100 条 · 框内滚动</span>
        </div>
        <div class="tbl-wrap is-scroll">
          <table class="tbl is-recent">
            <thead><tr>
              <th>时间</th><th>模型</th><th>账号</th><th class="r">输出</th><th class="r">耗时</th><th class="r">状态</th><th>类型</th><th class="r" title="额度点：对话按 (非缓存输入+输出)/2 估算；生图是钱包差值量出来的">消耗（点）</th>
            </tr></thead>
            <tbody>${rows || '<tr><td colspan="8" class="cell-mute">近 24 小时还没有请求</td></tr>'}</tbody>
          </table>
        </div>
      </div>`));

    /* ---- 块 5：页脚一行 ---- */
    const bind = (health && health.bind) || {};
    const addr = (bind.host || '127.0.0.1') + ':' + (bind.port || 8088);
    root.appendChild(h(`
      <div class="page-foot">
        <span><b>Marvis Proxy</b> ${esc(health.version || '')} · 反向代理</span>
        <a href="http://${esc(addr)}" target="_blank" rel="noreferrer">http://${esc(addr)}</a>
      </div>`));

    /* ---- 额度：三个号并发读上游，别的先渲染，这一格后到 ---- */
    api.get('/admin/wallet?all=1').then((w) => {
      if (!alive || !w || !w.ok) return;
      const mine = (w.accounts || []).find((a) => a.id === curId && a.ok) || (w.accounts || []).find((a) => a.ok);
      const bar = root.querySelector('#hero-bar');
      const quota = root.querySelector('#hero-quota');
      const usedEl = root.querySelector('#hero-quota-used');
      if (mine && bar && quota) {
        bar.querySelector('i').style.width = Math.min(100, mine.percent || 0).toFixed(1) + '%';
        bar.classList.toggle('is-alert', (mine.percent || 0) > 90);
        const used = Number(mine.used) || 0;
        const totalv = Number(mine.total) || 0;
        if (usedEl) usedEl.textContent = fmtPtsNum(used);
        quota.textContent = `占 ${fmtPct(mine.percent || 0)} · 总量 ${fmtPts(totalv)}`;
      }
      const tq = root.querySelector('#tq-used');
      const tqBar = root.querySelector('#tq-bar');
      const tqNote = root.querySelector('#tq-note');
      if (tq) {
        tq.textContent = fmtPts(w.total);
        tqNote.textContent = `已用 ${fmtPts(w.used)} · ${fmtPct(w.percent || 0)}`;
        tqBar.querySelector('i').style.width = Math.min(100, w.percent || 0).toFixed(1) + '%';
        const fails = (w.accounts || []).filter((a) => !a.ok).length;
        tqNote.textContent = `已用 ${fmtPts(w.used)} · ${fmtPct(w.percent || 0)}`
          + (fails ? ` · ${fails} 个读不到` : '');
      }
    }).catch((e) => console.warn('wallet', e));

    const resumeBtn = root.querySelector('#risk-resume');
    if (resumeBtn) {
      resumeBtn.addEventListener('click', async () => {
        try { await api.post('/admin/risk/resume', {}); } catch (e) { console.warn(e); }
        resumeBtn.textContent = '已恢复';
        resumeBtn.disabled = true;
      });
    }

    return { node: root, cleanup() { alive = false; } };
  },
};
