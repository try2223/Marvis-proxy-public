/* ============================================================
   pages/usage.js —— 用量
   请求量、token 构成、延迟分位，按天 / 模型 / 账号切。
   ============================================================ */

import {
  api, h, esc, fmtInt, fmtCompact, fmtMs, fmtPct, fmtWan, fmtTok, fmtPts, fmtPtsNum, ptsCell,
  areaChart, enableTips, sparkline, bars, mixChart, countUp, segmented, toastError,
  accSeqMap, seqNo,
} from '../core.js';

const DAYS = [
  { v: 1, label: '今天' },
  { v: 3, label: '3 天' },
  { v: 7, label: '7 天' },
  { v: 30, label: '30 天' },
  { v: 90, label: '90 天' },
];

const BY = [
  { v: 'day', label: '按天' },
];

export default {
  sub: '数据直接来自 usage 表聚合。token 分两段：输入、输出；推理含在输出里，单列只为看比例。',

  async render() {
    const root = h(`<div class="stack"></div>`);
    let days = 1;
    let by = 'day';
    let rangeToday = true;

    const strip = h(`<div class="strip strip-6 strip-cards">
      <div class="readout"><span class="readout-label">请求</span>
        <span class="readout-value"><span class="rv-main">0</span><span class="readout-unit">次</span></span>
        <span class="readout-note" data-note="req">—</span>
        <span class="kpi-spark" data-spark="req"></span></div>
      <div class="readout"><span class="readout-label">Token</span>
        <span class="readout-value"><span class="rv-main">0</span></span>
        <span class="readout-note" data-note="tok">—</span>
        <span class="kpi-spark" data-spark="tok"></span></div>
      <div class="readout"><span class="readout-label">输出速度</span>
        <span class="readout-value"><span class="rv-main" data-speed="tps">—</span><span class="readout-unit">tok/s</span></span>
        <span class="readout-note" id="sp-note">首字 — · 平均 — · p95 —</span></div>
      <div class="readout"><span class="readout-label">消耗</span>
        <span class="readout-value"><span class="rv-main">0</span><span class="readout-unit">点</span></span>
        <span class="readout-note" data-note="spend">—</span></div>
      <div class="readout"><span class="readout-label">命中缓存</span>
        <span class="readout-value"><span class="rv-main" data-cache="pct">—</span></span>
        <span class="readout-note" data-note="cache">—</span>
        <span class="cache-mini" data-cache="bar-wrap"><i data-cache="bar"></i></span></div>
      <div class="readout"><span class="readout-label">异常</span>
        <span class="readout-value"><span class="rv-duo"><i>失败</i><b class="rv-main">0</b></span><span class="rv-duo"><i>限流</i><b class="rv-main">0</b></span></span>
        <span class="readout-note" data-note="err">—</span></div>
    </div>`);

    const chartWell = h(`<div class="well well-grid"></div>`);
    const tableWrap = h(`<div class="tbl-wrap"></div>`);

    let lastItems = [];
    let lastResp = null;
    let lastHourly = [];
    let lastHourlyMs = [];
    let metric = 'requests';

    /** 柱：请求数；线：平均延迟（右轴）。按区间换桶：今天按小时，其余按天。 */
    function chartRows() {
      if (rangeToday && lastHourly.length) {
        /* 只画已经过去的小时（含当前这一小时），未来的钟点不占位 */
        const upto = Math.min(24, new Date().getHours() + 1);
        return lastHourly.slice(0, upto).map((n, i) => ({
          label: `${String(i).padStart(2, '0')}:00`,
          xLabel: String(i).padStart(2, '0'),
          requests: n,
          avg_ms: lastHourlyMs[i] || 0,
          prompt_tokens: 0, completion_tokens: 0, p95_ms: 0,
        }));
      }
      return (lastItems || []).map((it) => ({
        label: String(it.bucket),
        /* 按模型/按账号时桶名就是模型名，挤在轴上必然重叠，交给悬停气泡显示 */
        xLabel: by === 'day' ? String(it.bucket).slice(5) : '',
        requests: it.requests || 0,
        avg_ms: it.avg_ms || 0,
        prompt_tokens: it.prompt_tokens || 0,
        completion_tokens: it.completion_tokens || 0,
        p95_ms: it.p95_ms || 0,
      }));
    }

    function drawChart() {
      const w = Math.max(320, Math.round(chartWell.clientWidth) - 8) || 900;
      const rows = chartRows();
      const chartItems = rows.map((it) => ({
        label: it.label,
        xLabel: it.xLabel,
        value: it.requests,
        line: it.avg_ms,
        tip: `<b>${esc(it.label)}</b><br>请求 ${fmtInt(it.requests)} 次`
          + `<br>平均延迟 ${fmtMs(it.avg_ms)}`
          + (it.prompt_tokens ? `<br>输入 ${fmtTok(it.prompt_tokens)} · 输出 ${fmtTok(it.completion_tokens)}` : ''),
      }));
      chartWell.innerHTML = `
        ${mixChart(chartItems, {
          width: w, height: 190, unit: '请求与延迟', showX: true,
          barFormat: (v) => fmtInt(Math.round(v)), lineFormat: (v) => fmtMs(v),
        })}
        <div class="legend" style="padding:2px 14px 10px">
          <span class="legend-item"><i class="legend-key" style="background:#12696E"></i>请求数（柱）</span>
          <span class="legend-item"><i class="legend-key" style="background:#C43F27"></i>平均延迟（线 · 右轴）</span>
          <span class="legend-item legend-dim">${rangeToday ? '按小时' : '按天'}</span>
        </div>`;
      enableTips(chartWell);
    }

    const daySeg = segmented(
      DAYS.map((d) => ({ v: d.v, label: d.label })),
      days,
      (v) => { days = Number(v); load(); }
    );


    async function load() {
      rangeToday = days === 1;
      chartWell.classList.add('is-loading');
      tableWrap.classList.add('is-loading');
      try {
        const q = days === 1 ? '&today=1' : '';
        const [r, accList] = await Promise.all([
          api.get(`/admin/usage?days=${days}&by=${by}${q}`),
          api.get('/admin/accounts').catch(() => null),
        ]);
        const accSeq = accSeqMap((accList && accList.accounts) || []);
        const items = r.items || [];

        const sum = items.reduce((s, it) => {
          s.requests += it.requests || 0;
          s.prompt += it.prompt_tokens || 0;
          s.completion += it.completion_tokens || 0;
          s.reasoning += it.reasoning_tokens || 0;
          s.total += it.total_tokens || 0;
          s.errors += it.errors || 0;
          s.throttled += it.throttled || 0;
          s.streaming += it.streaming || 0;
          s.avgSum += (it.avg_ms || 0) * (it.requests || 0);
          return s;
        }, { requests: 0, prompt: 0, completion: 0, reasoning: 0, total: 0, errors: 0, throttled: 0, streaming: 0, avgSum: 0 });
        /* 区间 p95 由后端整段重算，不能再拿各组的最大值冒充 */
        const rangeP95 = r.p95_ms || 0;

        const avg = sum.requests ? Math.round(sum.avgSum / sum.requests) : 0;

        // 四格读数：请求 / Token / 延迟（含 p95）/ 异常（失败 + 限流）
        const cells = strip.querySelectorAll('.rv-main');
        countUp(cells[0], sum.requests, fmtWan);
        countUp(cells[1], sum.total, fmtTok);
        cells[2].textContent = r.out_speed ? String(Math.round(r.out_speed)) : '—';
        cells[3].textContent = fmtTok(r.spend || 0);   /* 单位「点」，见卡片 HTML */
        cells[4].textContent = `${(r.cache_pct || 0).toFixed(1)}%`;
        countUp(cells[5], sum.errors, fmtInt);
        countUp(cells[6], sum.throttled, fmtInt);
        const ro = strip.querySelectorAll('.readout');
        ro[2].classList.toggle('is-alert', (r.out_speed || 0) > 0 && (r.out_speed || 0) < 30);
        ro[3].classList.toggle('is-alert', (r.quota || 0) > 0 && (r.spend || 0) / r.quota > 0.8);
        ro[5].classList.toggle('is-alert', sum.errors + sum.throttled > 0);




        const notes = strip.querySelectorAll('[data-note]');
        const streamingPct = sum.requests ? Math.round((sum.streaming / sum.requests) * 100) : 0;
        const errPct = sum.requests ? (sum.errors / sum.requests) * 100 : 0;
        const thrPct = sum.requests ? (sum.throttled / sum.requests) * 100 : 0;
        notes[0].textContent = sum.requests
          ? `流式 ${fmtInt(sum.streaming)} 次 · ${streamingPct}%`
          : '这个区间没有记录';
        notes[1].textContent = sum.total
          ? `输入 ${fmtTok(sum.prompt)} · 输出 ${fmtTok(sum.completion)}`
          : '—';
        const spNote = strip.querySelector('#sp-note');
        if (spNote) {
          spNote.textContent = `首字 ${fmtMs(r.ttft_p50 || 0)} · 平均 ${fmtMs(avg)} · p95 ${fmtMs(r.p95_ms || 0)}`;
        }
        const imgNote = r.images
          ? ` · 生图 ${r.images} 张${r.images_pending ? `（${r.images_pending} 张待入账）` : ''}`
          : '';
        notes[2].textContent = r.quota
          ? `额度 ${fmtPts(r.quota)} · ${fmtPct(((r.spend || 0) / r.quota) * 100)}${imgNote}`
          : '—';
        notes[3].textContent = sum.total
          ? `命中 ${fmtTok(r.cache_tokens || 0)} · 输入 ${fmtTok(sum.prompt)}`
          : '—';
        notes[4].textContent = sum.requests
          ? `占请求 ${fmtPct(errPct + thrPct)} · 共 ${fmtInt(sum.requests)} 次`
          : '—';

        const cacheBar = strip.querySelector('[data-cache="bar"]');
        if (cacheBar) cacheBar.style.width = `${Math.min(100, r.cache_pct || 0)}%`;

        lastResp = r;

        const sparkReq = strip.querySelector('[data-spark="req"]');
        const sparkTok = strip.querySelector('[data-spark="tok"]');
        if (sparkReq) {
          sparkReq.innerHTML = items.length >= 2
            ? sparkline(items.map((it) => it.requests || 0), { width: 120, height: 20, color: '#12696E' })
            : '';
        }
        if (sparkTok) {
          sparkTok.innerHTML = items.length >= 2
            ? sparkline(items.map((it) => it.total_tokens || 0), { width: 120, height: 20, color: '#8B8477' })
            : '';
        }

        // 两张补充卡：24 小时分布 + 模型排行
        lastHourly = r.hourly || [];
        lastHourlyMs = r.hourly_ms || [];

        const tops = r.top_models || [];
        const tokAll = tops.reduce((a, b) => a + (b.tokens || 0), 0) || 1;
        topBody.innerHTML = tops.length ? tops.map((m) => `
          <div class="rank-row">
            <span class="rank-name" title="${esc(m.name)}">${esc(m.name)}</span>
            <span class="rank-bar"><i style="width:${((m.tokens / tokAll) * 100).toFixed(1)}%"></i></span>
            <span class="rank-num">${esc(fmtTok(m.tokens))}</span>
            <span class="rank-pct">${fmtPct((m.tokens / tokAll) * 100)}</span>
          </div>`).join('') : '<div class="cell-mute" style="padding:10px 0">这个区间还没有模型记录</div>';
        topFoot.textContent = tops.length ? `共 ${tops.length} 个模型 · 按 token 前 8` : '';

        // 右侧「Token 构成」：总量 + 三类 + 分段条 + 均值（口径与明细表一致）
        /* 总量 = 输入 + 输出（已实测 total_tokens 恰好等于两者之和）；推理含在输出里，只是单列看比例 */
        const tokTotal = sum.prompt + sum.completion || 1;
        const comp = [
          { name: '输入', v: sum.prompt, bar: sum.prompt, color: '#8B8477' },
          { name: '输出', v: sum.completion, bar: Math.max(0, sum.completion - sum.reasoning), color: '#12696E' },
          { name: '其中推理', v: sum.reasoning, bar: sum.reasoning, color: '#C43F27' },
        ];
        const pctOf = (v) => (v / tokTotal) * 100;
        compBody.innerHTML = `
          <div class="comp-total">
            <span class="comp-total-num">${esc(fmtTok(sum.total))}</span>
            <span class="comp-total-unit">token</span>
          </div>
          ${comp.map((c) => `
            <div class="comp-row">
              <i class="legend-key" style="background:${c.color}"></i>
              <span class="comp-name">${c.name}</span>
              <span class="comp-val">${esc(fmtTok(c.v))}</span>
              <span class="comp-pct">${fmtPct(pctOf(c.v))}</span>
            </div>`).join('')}
          <div class="comp-bar">
            ${comp.map((c) => `<i style="width:${pctOf(c.bar).toFixed(2)}%;background:${c.color}"></i>`).join('')}
          </div>
          <div class="comp-note">平均值 ${esc(fmtTok(sum.requests ? Math.round(sum.total / sum.requests) : 0))} token / 次</div>`;

        // 工具条右端的区间合计
        countUp(agg.querySelector('.rv-main'), sum.requests, fmtInt);

        // 图：请求量柱（纯色柱高 = 请求数）。token 构成看右侧那张卡，不在图上。
        lastItems = items;
        drawChart();

        if (!items.length) {
          tableWrap.innerHTML = `<div class="empty">
            <div class="empty-title">这个区间没有记录</div>
            <div class="empty-text">换个时间窗，或者让上游先跑几轮。</div>
          </div>`;
          return;
        }

        // 明细行是「模型 × 账号」：同模型连续多行，模型格用 rowspan 合并，
        // 一眼能看出这个模型的量分在哪个号上。行序由服务端排好，前端不再排。
        const mrows = r.model_rows || [];
        const span = [];
        mrows.forEach((it, i) => {
          span[i] = (i > 0 && mrows[i - 1].name === it.name) ? 0 : 1;
          if (span[i]) {
            let n = 1;
            while (i + n < mrows.length && mrows[i + n].name === it.name) n += 1;
            span[i] = n;
          }
        });
        tableWrap.innerHTML = `
          <table class="tbl">
            <thead><tr>
              <th>模型</th>
              <th>账号</th>
              <th class="r">请求</th>
              <th class="r" title="额度点：对话行按 (输入−缓存输入+输出)/2 现算；生图行是钱包差值量出的，量不到写「待入账」">消耗（点）</th>
              <th class="r">输入</th><th class="r">输出</th><th class="r" title="推理包含在输出里，不是额外一段">推理*</th>
              <th class="r">平均</th><th class="r">p95</th>
            </tr></thead>
            <tbody>
              ${mrows.map((it, i) => `
                <tr>
                  ${span[i] ? `<td class="cell-strong nowrap" rowspan="${span[i]}">${esc(it.name)}</td>` : ''}
                  <td class="nowrap cell-mute">${it.acc_no
                    ? `<span title="${esc(it.acc_gone ? '该账号已删除，这是历史用量（数据库 id ' + (it.account_id || '') + '）'
                        : ((it.account ? it.account + ' · ' : '') + '数据库 id ' + (it.account_id || '')))}">${esc(it.acc_gone ? it.acc_no : seqNo(accSeq, it.account_id, it.acc_no))}${it.acc_gone ? '<i class="cell-gone">*</i>' : ''}</span>`
                    : '—'}</td>
                  <td class="r">${esc(fmtInt(it.requests))}</td>
                  <td class="r">${it.images ? esc(ptsCell(it)) : esc(fmtPtsNum(Math.round(it.spend || 0)))}</td>
                  <td class="r">${esc(fmtTok(it.prompt_tokens))}</td>
                  <td class="r">${esc(fmtTok(it.completion_tokens))}</td>
                  <td class="r cell-mute">${esc(fmtTok(it.reasoning_tokens))}</td>
                  <td class="r">${esc(fmtMs(it.avg_ms))}</td>
                  <td class="r">${esc(fmtMs(it.p95_ms))}</td>
                </tr>`).join('')}
            </tbody>
          </table>`;
      } catch (e) {
        chartWell.innerHTML = `<div class="notice is-bad" style="margin:14px">${esc(e.message)}</div>`;
        tableWrap.innerHTML = '';
        toastError(e);
      } finally {
        chartWell.classList.remove('is-loading');
        tableWrap.classList.remove('is-loading');
      }
    }

    const chartHead = h(`<div class="shead">
      <span class="shead-label" data-chart-title>请求与延迟</span><span class="shead-rule"></span>
      <span class="shead-meta" data-chart-meta>柱 = 请求数 · 线 = 平均延迟</span>
    </div>`);



    const tableHead = h(`<div class="shead">
      <span class="shead-label">明细</span><span class="shead-rule"></span>
      <span class="shead-meta" id="usage-meta"></span>
    </div>`);

    const tools = h(`<div class="toolbar"></div>`);
    tools.appendChild(daySeg.node);

    // Magpie 那一行的右边放的是「这一段的总量」。用量页没有价格，
    // 但「区间合计」是同一个作用：一眼知道这段时间烧了多少。
    const agg = h(`<div class="agg">
      <span class="agg-label">区间合计</span>
      <span class="agg-value"><span class="rv-main">0</span><span class="agg-unit">次请求</span></span>
    </div>`);
    tools.appendChild(agg);

    const compBody = h(`<div class="comp-body"></div>`);
    const chartCard = h(`<section class="card"></section>`);
    chartCard.appendChild(chartHead);
    chartCard.appendChild(chartWell);
    const compCard = h(`<section class="card card-side"></section>`);
    compCard.appendChild(h(`<div class="shead">
      <span class="shead-label">Token 构成</span><span class="shead-rule"></span>
      <span class="shead-meta">区间口径</span>
    </div>`));
    compCard.appendChild(compBody);
    const dash = h(`<div class="dash dash-full"></div>`);
    dash.appendChild(chartCard);

    const topBody = h(`<div class="rank-body"></div>`);
    const topFoot = h(`<div class="rank-foot"></div>`);
    const topCard = h(`<section class="card card-half rank-card"></section>`);
    topCard.appendChild(h(`<div class="shead">
      <span class="shead-label">模型排行</span><span class="shead-rule"></span>
      <span class="shead-meta">按 token 取前 8</span>
    </div>`));
    topCard.appendChild(topBody);
    topCard.appendChild(topFoot);

    // Token 构成 + 模型排行 并排：左卡片放构成，右卡片放排行
    const dash2 = h(`<div class="dash dash-2"></div>`);
    dash2.appendChild(compCard);
    dash2.appendChild(topCard);

    const tableCard = h(`<section class="card card-wide"></section>`);
    tableCard.appendChild(tableHead);
    tableCard.appendChild(tableWrap);

    root.appendChild(strip);
    root.appendChild(tools);
    root.appendChild(dash);
    root.appendChild(dash2);
    root.appendChild(tableCard);

    await load();
    const onResize = () => { drawChart(); };
    window.addEventListener('resize', onResize);
    return {
      node: root,
      onMount: () => { drawChart(); },
      cleanup: () => window.removeEventListener('resize', onResize),
    };
  },
};
