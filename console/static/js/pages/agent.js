/* ============================================================
   pages/agent.js —— Agent（智能体 + 模型）
   原来是「模型」和「接线」两个一级页；2026-11-30 用户要求合并成一个
   板块叫 Agent，里面两页：智能体（把本机 agent 工具接到代理上）、模型
   （对外暴露的清单）。两页各自还是原来的模块，这里只做壳和切换。
   ============================================================ */

import { h, esc, segmented } from '../core.js';
import agentsPage from './wiring.js';
import modelsPage from './models.js';

const TABS = [
  { v: 'agents', label: '智能体', page: agentsPage },
  { v: 'models', label: '模型', page: modelsPage },
];

/** 当前该显示哪一页。兼容旧书签 #/models、#/wiring。 */
function tabFromHash() {
  const parts = (location.hash || '')
    .replace(/^#\/?/, '')
    .split(/[?#]/)[0]
    .split('/')
    .filter(Boolean);
  if (parts[0] === 'models') return 'models';
  if (parts[0] === 'wiring') return 'agents';
  return parts[1] === 'models' ? 'models' : 'agents';
}

export default {
  sub: '一个板块两页：智能体把本机 agent 工具接到代理上，模型是客户端能看到的清单。',

  async render() {
    const root = h(`<div class="stack"></div>`);
    const body = h(`<div class="agent-body"></div>`);

    let cur = tabFromHash();
    let gen = 0;        // 防止快速连点时旧的渲染结果盖回来
    let alive = true;

    function applyChrome(tab) {
      const sub = document.getElementById('page-sub');
      if (sub) sub.textContent = tab.page.sub || '';
      document.title = `Agent · ${tab.label} · Marvis Proxy`;
    }

    async function load(v) {
      const tab = TABS.find((t) => t.v === v) || TABS[0];
      const my = ++gen;
      body.classList.add('is-loading');
      try {
        const res = await tab.page.render();
        if (!alive || my !== gen) return;
        body.innerHTML = '';
        if (res && res.node) body.appendChild(res.node);
        if (res && res.onMount) res.onMount();
      } catch (e) {
        if (!alive || my !== gen) return;
        body.innerHTML = '';
        body.appendChild(h(`<div class="notice is-bad">这一页没能读出来：${esc(e && e.message ? e.message : String(e))}</div>`));
      } finally {
        if (my === gen) body.classList.remove('is-loading');
      }
    }

    const tabBar = segmented(
      TABS.map((t) => ({ v: t.v, label: t.label })),
      cur,
      (v) => {
        cur = v;
        applyChrome(TABS.find((t) => t.v === v) || TABS[0]);
        // 用 replaceState 只改地址、不触发 hashchange：切页不必整壳重画
        try { history.replaceState(null, '', `#/agent/${v}`); } catch (_) {}
        load(v);
      }
    );

    const head = h(`<div class="agent-tabs"></div>`);
    head.appendChild(tabBar.node);

    root.appendChild(head);
    root.appendChild(body);

    applyChrome(TABS.find((t) => t.v === cur) || TABS[0]);
    load(cur);

    return {
      node: root,
      cleanup() { alive = false; gen++; },
    };
  },
};
