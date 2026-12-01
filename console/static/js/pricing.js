/* ============================================================
   pricing.js —— 费用估算用的价目表

   两条口径，缺一条金额就是错的：

   1. **按上游真正跑的模型定价**，不是客户端传的壳子名。
      上游每次响应带 `Marvis-Actual-Model` 头，serve 侧已落进 `usage.actual_model`。
      实测（2026-11-26 逐模型探）：
        deepseek-v4-pro-external → deepseek-v4.1-flash-external   ← 名字带 pro，跑的是 Flash
        deepseek-v4-1-flash-261017(main-auto) → deepseek-v4.1-flash-external
        deepseek-v4-1-flash-261017 也见过 → deepseek-v4.1-flash-h20（同一档，另一个部署池）
        deepseek-v4-flash-202605  → deepseek-v4-flash-external
        hy3                       → hy3（混元档，DeepSeek 价目表里没有）
      所以按**前缀族**匹配，不按精确名，免得 h20 这种后缀把行打成「未收录」。

   2. **缓存命中单独算价**。上游 usage 里带
      `prompt_tokens_details: {cache_read_tokens, cached_tokens}`（实测同一段 1306 token
      的前缀第二次请求命中 1280），命中价 0.04 元/百万，是未命中的 1/50。
      `prompt_tokens` 已包含命中部分，所以命中数要从 prompt 里扣掉再按各自单价算。

   价格来源：https://api-docs.deepseek.com/zh-cn/quick_start/pricing/ （2026-11-26 抓取）
   单位：元 / 百万 tokens，下面是高峰档；空闲时段是高峰的一半（按请求时刻逐条判）。

   DeepSeek 官方说明：旧模型名 deepseek-v4-flash 已下线，请求由 DeepSeek-V4.1-Flash-1017
   提供服务，并按 Flash 价格计费 —— 所以 V4-Flash 也用 Flash 价。

   已知偏差只剩一条：法定节假日没有日历数据，按工作日算。
   ============================================================ */

/* 高峰时段（北京时间）：周一至周五 9:00-12:00、14:00-18:00；其余时间半价。 */
export const PEAK_WINDOWS = [[9, 12], [14, 18]];

/* 价目：按「上游实际模型」的**前缀族**匹配。顺序有讲究，长前缀在前。 */
export const PRICES = [
  {
    match: /^deepseek-v4\.1-flash/,
    label: 'DeepSeek-V4.1-Flash-1017',
    in: 2.0, out: 8.0, cacheIn: 0.04,
  },
  {
    match: /^deepseek-v4-flash/,
    /* 官方说明：该模型已下线，由 V4.1-Flash 承接并按 Flash 价计费 */
    label: 'DeepSeek-V4-Flash（由 V4.1-Flash 承接）',
    in: 2.0, out: 8.0, cacheIn: 0.04,
  },
];

/* 兜底：老库的行没有 actual_model（这一列是 2026-11-26 才加的），只能按槽位推。
   槽位与真实模型的对应关系来自实测的 Marvis-Actual-Model 头，见文件头注释。 */
export const SLOT_ACTUAL = {
  'main-auto': 'deepseek-v4.1-flash-external',
  'deepseek-v4-pro-external': 'deepseek-v4.1-flash-external',
  'deepseek-v4-flash-external': 'deepseek-v4-flash-external',
  'hy3-preview-agent': 'hy3',
  'hy3': 'hy3',
};

/** 北京时间（UTC+8）的星期与小时，不依赖浏览器时区。 */
function beijingParts(at) {
  const d = new Date((Number(at) + 8 * 3600) * 1000);
  return { day: d.getUTCDay(), hour: d.getUTCHours() + d.getUTCMinutes() / 60 };
}

/** 是否高峰时段。周末全天空闲；法定节假日没有日历，按工作日算。 */
export function isPeak(at) {
  const { day, hour } = beijingParts(at);
  if (day === 0 || day === 6) return false;
  return PEAK_WINDOWS.some(([from, to]) => hour >= from && hour < to);
}

/** 一行 usage 对应的真实模型名：优先取落库的 actual_model，老行按槽位推。 */
export function actualModelOf(row) {
  const a = (row && row.actual_model) || '';
  if (a) return a;
  const slot = (row && (row.slot || row.model)) || '';
  return SLOT_ACTUAL[slot] || slot;
}

/** 查单价：只看真实模型名；没收录返回 null。 */
export function priceOf(row) {
  const actual = actualModelOf(row);
  return PRICES.find((p) => p.match.test(actual)) || null;
}

/**
 * 按 usage 原始行估算金额（逐条按请求时刻判高峰/空闲，缓存命中单独计价）。
 * @param {Array} rows usage 行：{ at, slot, model, actual_model, cache_tokens, prompt_tokens, completion_tokens }
 * @returns {{total:number, buckets:Array, unknown:number, unknownTokens:number, rows:number,
 *            unknownModels:string[], cached:number, cachedShare:number}}
 */
export function estimateRows(rows) {
  const buckets = new Map();
  const unknownModels = new Set();
  let total = 0;
  let unknown = 0;
  let unknownTokens = 0;
  let counted = 0;
  let cachedAll = 0;
  let promptAll = 0;

  (rows || []).forEach((r) => {
    const actual = actualModelOf(r);
    const prompt = Number(r.prompt_tokens) || 0;
    const completion = Number(r.completion_tokens) || 0;
    /* 老行没有 cache_tokens 这一列，当 0 处理 = 全按未命中算（偏高，方向安全） */
    const cached = Math.min(Number(r.cache_tokens) || 0, prompt);
    const table = priceOf(r);
    if (!table) {
      unknown += 1;
      unknownTokens += prompt + completion;
      unknownModels.add(actual);
      return;
    }
    const factor = isPeak(r.at) ? 1 : 0.5;
    const cost = (((prompt - cached) * table.in) + (cached * table.cacheIn)
      + (completion * table.out)) / 1e6 * factor;
    total += cost;
    counted += 1;
    cachedAll += cached;
    promptAll += prompt;

    const b = buckets.get(table.label) || {
      label: table.label, requests: 0, prompt: 0, completion: 0, cached: 0, cost: 0,
    };
    b.requests += 1;
    b.prompt += prompt;
    b.completion += completion;
    b.cached += cached;
    b.cost += cost;
    buckets.set(table.label, b);
  });

  return {
    total,
    buckets: [...buckets.values()].sort((a, b) => b.cost - a.cost),
    unknown,
    unknownTokens,
    rows: counted,
    unknownModels: [...unknownModels],
    cached: cachedAll,
    cachedShare: promptAll ? cachedAll / promptAll : 0,
  };
}


/**
 * 按服务端 `/admin/cost` 的「模型 × 高峰/空闲」汇总估算金额。
 *
 * 逐条行有几百 KB，手机上要等好几秒；服务端先把 token 按价格档拆好，
 * 这里只做乘加。价格表仍然只有一份（就在本文件）。
 * @param {Array} models [{model, requests, prompt, completion, cache, peak:{...}, off:{...}}]
 */
export function estimateBuckets(models) {
  const buckets = new Map();
  const unknownModels = [];
  let total = 0;
  let unknown = 0;
  let counted = 0;
  let cachedAll = 0;
  let promptAll = 0;

  (models || []).forEach((m) => {
    const requests = Number(m.requests) || 0;
    const table = PRICES.find((p) => p.match.test(m.model || ''));
    if (!table) {
      if (requests) {
        unknown += requests;
        unknownModels.push(m.model || '?');
      }
      return;
    }
    let cost = 0;
    [['peak', 1], ['off', 0.5]].forEach(([key, factor]) => {
      const b = m[key] || {};
      const prompt = Number(b.prompt) || 0;
      const completion = Number(b.completion) || 0;
      const cached = Math.min(Number(b.cache) || 0, prompt);
      cost += (((prompt - cached) * table.in) + (cached * table.cacheIn)
        + (completion * table.out)) / 1e6 * factor;
      cachedAll += cached;
      promptAll += prompt;
    });
    total += cost;
    counted += requests;
    const bk = buckets.get(table.label) || {
      label: table.label, requests: 0, prompt: 0, completion: 0, cached: 0, cost: 0,
    };
    bk.requests += requests;
    bk.prompt += Number(m.prompt) || 0;
    bk.completion += Number(m.completion) || 0;
    bk.cached += Number(m.cache) || 0;
    bk.cost += cost;
    buckets.set(table.label, bk);
  });

  return {
    total,
    buckets: [...buckets.values()].sort((a, b) => b.cost - a.cost),
    unknown,
    unknownTokens: 0,
    rows: counted,
    unknownModels,
    cached: cachedAll,
    cachedShare: promptAll ? cachedAll / promptAll : 0,
  };
}

/** 金额格式化：大额两位小数，小额多给几位，免得 0.00。 */
export function fmtMoney(v) {
  const n = Number(v) || 0;
  if (n > 0 && n < 0.01) return '¥' + n.toFixed(4);
  if (n < 1) return '¥' + n.toFixed(3);
  return '¥' + n.toFixed(2);
}

/** 界面脚注用的一句话口径。 */
export function priceNote(est) {
  const hit = est && est.cached
    ? ` · 缓存命中 ${(est.cachedShare * 100).toFixed(0)}%（按 0.04 元/百万 tokens 计价）`
    : '';
  const extra = est && est.unknown
    ? ` · ${est.unknown} 条未收录模型不计入（${est.unknownModels.join('、')}）`
    : '';
  return '按上游实际模型名对公开刊例价估算，不是真实账单' + hit
    + '。空闲时段自动减半，法定节假日按工作日算' + extra + '。';
}
