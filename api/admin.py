# -*- coding: utf-8 -*-
"""管理面：加号（出链接 / 收回填）、账号池、用量、清理。只监听 127.0.0.1。"""
import json
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from cap import chat as chat_cap
from cap import login as login_cap
from cap import guard as guard_cap
from cap import uskey as uskey_cap
from core.store import iso, now
from core import risk as risk_cap
from core.version import VERSION


class AdminError(Exception):
    def __init__(self, status, message):
        Exception.__init__(self, message)
        self.status = status
        self.message = message


# ---------------- 加号 ----------------
def login_start(ctx, body=None):
    store = ctx["store"]
    lt = str((body or {}).get("type") or (body or {}).get("login_type") or "QC").upper()
    if lt not in login_cap.LOGIN_TYPE:
        raise AdminError(400, "type 只能是 QC 或 WX")
    state = uuid.uuid4().hex[:8]
    guid = uuid.uuid4().hex
    store.x("INSERT OR REPLACE INTO login_pending(state,guid,login_type,at) VALUES(?,?,?,?)",
            (state, guid, lt, now()))
    # 只留最近 10 条「还没走完的」。
    # 早先只按 at 保留 10 条，成功兑换或放弃的记录没人删，7 条里最老的一条躺了 4 天 ——
    # 它不会撞上别人（state 是随机 8 位），但会让 --state 缺省的 exchange 落到一条
    # 早就过期的记录上（L72 就是「没有 state 就取最近一条」），拿旧的 guid 去兑换必失败。
    # 所以这里顺带清掉 24 小时前的：微信授权 5 分钟就过期，留一天已经够宽容。
    store.x("DELETE FROM login_pending WHERE at < ?", (now() - 24 * 3600,))
    store.x("DELETE FROM login_pending WHERE state NOT IN "
            "(SELECT state FROM login_pending ORDER BY at DESC LIMIT 10)")
    hint = ("这个链接在手机浏览器里打开 → 登录 → 授权 → 复制落地页的整段内容（JSON 正文优先，"
            "其次是地址栏整条 URL）→ POST /admin/login/exchange {\"text\": \"...\"}")
    if lt == "WX":
        hint = ("微信登录：把链接发到另一台设备用微信扫码/打开（同机浏览器通常会要求「用微信打开」）"
                "→ 授权后同样把落地页整段内容回填 POST /admin/login/exchange")
    return {
        "ok": True, "state": state, "guid": guid,
        "login_type": lt,
        "url": login_cap.authorize_url(state, lt),
        "hint": hint,
        "expires_note": "本链接约 5 分钟有效，别重复点 start（会换 state）",
    }


def login_exchange(ctx, body):
    text = (body.get("text") or body.get("url") or body.get("code") or "").strip()
    if not text:
        raise AdminError(400, "text 不能为空：把落地页整段内容或地址栏 URL 整个发过来")
    store, pool = ctx["store"], ctx["pool"]

    if text.startswith("{"):
        try:
            obj = json.loads(text)
        except Exception as e:
            raise AdminError(400, "看起来是 JSON 但解析失败：%s" % e)
        info = login_cap._normalize(obj.get("user_info") or obj.get("userInfo") or {})
        if not info:
            raise AdminError(400, "这段 JSON 里没有 user_info/access_token")
        return _save(ctx, info, "paste-json")

    code, state = login_cap.parse_callback(text)
    if not code:
        raise AdminError(400, "没找到 code：确认复制的是落地页地址栏，或整段 JSON")
    pend = None
    if state:
        pend = store.q1("SELECT * FROM login_pending WHERE state=?", (state,))
    if pend is None:
        pend = store.q1("SELECT * FROM login_pending ORDER BY at DESC LIMIT 1")
    guid = (pend["guid"] if pend else "") or uuid.uuid4().hex
    login_type = pend["login_type"] if pend else "QC"

    r = login_cap.exchange(code, state, guid, login_type,
                           config=ctx.get("config"), ctx=ctx)
    if not r.get("ok"):
        raise AdminError(400, "兑换失败：%s (status=%s code=%s msg=%s)"
                         % (r.get("error"), r.get("status"), r.get("code"), r.get("msg")))
    info = r["info"]
    info["guid"] = guid
    info["login_type"] = login_type
    if pend:
        store.x("DELETE FROM login_pending WHERE state=?", (pend["state"],))
    return _save(ctx, info, "login-here")


def _save(ctx, info, source):
    pool = ctx["pool"]
    if not info.get("openid") or not info.get("access_token"):
        raise AdminError(400, "缺 openid 或 access_token")
    acc_id = pool.add_account(info, note="added by " + source)
    row = pool.get(acc_id)
    probe = chat_cap.probe({"openid": row["openid"], "access_token": row["access_token"],
                            "guid": row["guid"], "login_type": row["login_type"]}, ctx["config"])
    return {"ok": True, "id": acc_id, "openid": (row["openid"] or "")[:6] + "…",
            "token_len": len(row["access_token"] or ""),
            "has_refresh": bool(row["refresh_token"]),
            "probe": probe, "source": source}


# ---------------- 账号池 ----------------
def accounts(ctx, body=None, detail=False):
    """账号池。detail=True 时额外带上「今天用了多少」和「上游额度还剩多少」。

    额度是上游网络调用（最慢 25 秒），所以页面先按基础字段渲染，钱包那一段后到再填；
    snapshot_all 自带 60 秒缓存，和概览页共用同一份，不会因为多开一页多打上游。
    """
    pool = ctx["pool"]
    rows = pool.masked()
    active_id = pool.current_id()
    for r in rows:
        r["inflight"] = pool.inflight(r["id"])
        r["current"] = (int(r["id"]) == active_id)
        real = pool.get(r["id"])
        r["tail"] = (real["openid"] or "")[-6:] if real is not None else ""
        # 账号级设备指纹；空串 = 沿用 config.marvis_qimei36 的全局值
        q36 = (real["qimei36"] or "") if real is not None else ""
        r["qimei36"] = q36
        r["qimei_short"] = (q36[:8] + "…") if q36 else ""
    out = {"ok": True, "counts": pool.counts(), "accounts": rows,
           "account_mode": "manual" if pool.is_manual() else "auto",
           "active_id": active_id}
    if not detail:
        return out

    since = _local_midnight()
    agg = {}
    for row in ctx["store"].q(
            "SELECT account_id, prompt_tokens, cache_tokens, completion_tokens"
            " FROM usage WHERE at >= ?", (since,)):
        a = agg.setdefault(int(row["account_id"] or 0),
                           {"requests": 0, "prompt": 0, "completion": 0, "spend": 0.0})
        p_tok = int(row["prompt_tokens"] or 0)
        c_tok = int(row["completion_tokens"] or 0)
        k_tok = int(row["cache_tokens"] or 0)
        a["requests"] += 1
        a["prompt"] += p_tok
        a["completion"] += c_tok
        a["spend"] += (p_tok - k_tok + c_tok) / 2.0
    for r in rows:
        t = agg.get(int(r["id"]), {"requests": 0, "prompt": 0, "completion": 0, "spend": 0.0})
        t["spend"] = int(t["spend"])
        r["today"] = t

    try:
        from cap import wallet as wallet_cap
        snap = wallet_cap.snapshot_all(ctx)
        by_id = {int(w["id"]): w for w in (snap.get("accounts") or [])}
    except Exception as e:
        by_id = {}
        out["wallet_error"] = str(e)[:200]
    for r in rows:
        w = by_id.get(int(r["id"]))
        r["wallet"] = ({"ok": bool(w.get("ok")), "used": w.get("used"),
                        "total": w.get("total"), "percent": w.get("percent"),
                        "cached": bool(w.get("cached"))} if w
                       else {"ok": False, "used": None, "total": None,
                             "percent": None, "cached": False})
    return out


# ---------------- 路由视角 ----------------
def routing(ctx):
    """路由视角：此刻请求会被送到谁、凭什么送过去。

    /admin/accounts 回答的是「账号有哪些」；这里回答的是调度器眼里的那张图：
    候选集合、每个号的负载、最后一轮请求的实际落点、还有多少会话粘在它身上。

    候选集合直接问池子（pool._candidates），和真实调度同一条路径——
    所以这里列出来的号，就是真会被挑中的那些号，图上不会画出假候选。
    """
    pool, config, store = ctx["pool"], ctx["config"], ctx["store"]
    cap = int(config.get("account_max_concurrency") or 0)
    sticky_wait_ms = int(config.get("sticky_wait_ms") or 0)
    session_ttl_days = float(config.get("session_ttl_days") or 0)

    # 与 pool.pick() 同口径的候选集（含 0 权重号的半开复活、并发上限过滤）
    try:
        usable_ids = set(int(r["id"]) for r in pool._candidates(respect_limit=True))
    except Exception:
        usable_ids = set()

    # 会话粘性：只统计条数，不外露 client_key / session_id
    sticky = {}
    try:
        ttl_cut = now() - session_ttl_days * 86400 if session_ttl_days > 0 else 0
        for row in store.q(
                "SELECT account_id, COUNT(*) n FROM sessions WHERE at > ? GROUP BY account_id",
                (ttl_cut,)):
            sticky[int(row["account_id"])] = int(row["n"])
    except Exception:
        pass

    # 近 15 分钟各账号承接的请求数——比瞬时 inflight 更能看出「谁在扛流量」。
    # 负载条画这个；inflight 单独作为一个状态显示。
    window_sec = 15 * 60
    share = {}
    total_req = 0
    try:
        since2 = now() - window_sec
        for row in store.q(
                "SELECT account_id, COUNT(*) n FROM usage WHERE at > ? GROUP BY account_id",
                (since2,)):
            n = int(row["n"])
            share[int(row["account_id"])] = n
            total_req += n
    except Exception:
        pass

    # 判定链的真实状态：pool.pick 的顺序是 粘性 → 负载 → 权重。
    # 这里算的是「一个不带 session_id 的新请求会落到谁」——
    # 口径与 pool._choose 完全一致：先取在途最少的并列集，再按 max(1, weight) 加权。
    # 概率 = 该号在这个并列集里的中签份额，是真值不是估计。
    prob = {}
    tied_ids = []
    min_inflight = 0
    try:
        rows = pool._candidates(respect_limit=True)
    except Exception:
        rows = []
    if rows:
        min_inflight = min(pool.inflight(r["id"]) for r in rows)
        tied = [r for r in rows if pool.inflight(r["id"]) == min_inflight]
        tied_ids = [int(r["id"]) for r in tied]
        wsum = sum(max(1, int(r["weight"] or 0)) for r in tied) or 1
        for r in tied:
            prob[int(r["id"])] = round(max(1, int(r["weight"] or 0)) * 100.0 / wsum, 1)

    out = []
    for r in pool.masked():
        rid = int(r["id"])
        inflight = pool.inflight(rid)
        usable = rid in usable_ids
        reqs = share.get(rid, 0)
        traffic = round(reqs * 100.0 / total_req, 1) if total_req else 0.0

        # 负载口径：在途 / 单号并发上限；上限没配就退回权重（0..100）。
        if cap > 0:
            load = round(min(100.0, inflight * 100.0 / cap), 1)
            load_label = "%d / %d 在途" % (inflight, cap)
        else:
            load = float(r["weight"])
            load_label = "权重 %d / 100" % r["weight"]

        # 不可用的原因要说清楚：图上灰掉的号，得让人知道为什么灰。
        # reason 是完整文案（进 title 提示），reason_short 是能塞进窄列的版本。
        reason = ""
        reason_short = ""
        reason_kind = ""
        if r["status"] == "expired":
            reason = r["expiry_warn"] or "已失效，需要重新加号"
            reason_short = "已过期，需重新加号"
            reason_kind = "失效"
        elif r["status"] == "disabled":
            reason = "已停用"
            reason_short = "已停用"
            reason_kind = "停用"
        elif r["cooldown"] > 0:
            reason = "冷却中，%d 秒后复检" % r["cooldown"]
            reason_short = "%d 秒后复检" % r["cooldown"]
            reason_kind = "冷却"
        elif cap > 0 and inflight >= cap:
            reason = "并发已满（%d / %d）" % (inflight, cap)
            reason_short = "并发已满 %d/%d" % (inflight, cap)
            reason_kind = "满载"
        elif not usable and r["weight"] <= 0:
            reason = "权重已归零，等待冷却复检"
            reason_short = "权重归零，待复检"
            reason_kind = "降权"

        out.append({
            "id": rid,
            "label": r["openid"],
            "note": r["note"],
            "status": r["status"],
            "usable": usable,
            "reason": reason,
            "reason_short": reason_short,
            "reason_kind": reason_kind,
            "cooldown": r["cooldown"],
            "weight": r["weight"],
            "inflight": inflight,
            "capacity": cap,
            "load": load,
            "load_label": load_label,
            "requests": reqs,
            "traffic": traffic,
            # 判定链第一步：会话粘性。这个号身上粘着几个会话？
            "sticky": sticky.get(rid, 0),
            # 判定链第二步：在途负载。它在并列集里吗？
            "in_tied": rid in tied_ids,
            "min_inflight": min_inflight,
            # 判定链第三步：权重加权。它在这一轮的中签份额（%）。
            "win_prob": prob.get(rid, 0.0),
            "ok_count": r["ok_count"],
            "fail_count": r["fail_count"],
            "last_used": r["last_used"],
            "days_left": r["days_left"],
        })

    # 最后一轮请求的实际落点：usage 表里有 account_id，能对上号。
    last_hop = None
    try:
        row = store.q1(
            "SELECT u.at AS at, u.model AS model, u.slot AS slot, u.status AS status,"
            " u.ms AS ms, u.account_id AS account_id, a.openid AS openid"
            " FROM usage u LEFT JOIN accounts a ON a.id = u.account_id"
            " ORDER BY u.id DESC LIMIT 1")
        if row is not None:
            d = dict(row)
            raw = (d.get("openid") or "")
            last_hop = {
                "at": d.get("at") or 0,
                "model": d.get("model") or "",
                "slot": d.get("slot") or "",
                "status": d.get("status") or 0,
                "ms": d.get("ms") or 0,
                "account_id": int(d.get("account_id") or 0) or None,
                "label": (raw[:6] + "…") if raw else "",
            }
    except Exception:
        pass

    try:
        from api import wire as wire_api
        gateway = wire_api.base_url_of(ctx)
    except Exception:
        gateway = "http://%s:%s/v1" % (config.get("host") or "127.0.0.1",
                                        config.get("port") or 8088)

    rules = [
        "先挑在途请求最少的号；只有一个号可用时直接给它",
        "并列最闲时按权重加权随机（401 归零冷却、429/5xx 扣 20、成功 +5）",
    ]
    if sticky_wait_ms > 0:
        rules.append("同一会话粘同一个号；粘住的号打满时先等 %.1f 秒再换"
                     % (sticky_wait_ms / 1000.0))
    else:
        rules.append("同一会话粘同一个号")

    strategy = {
        "id": "least-load",
        "name": "最小负载优先",
        "rules": rules,
        "capacity": cap,
        "sticky_wait_ms": sticky_wait_ms,
        "session_ttl_days": session_ttl_days,
        "probe_weight": int(config.get("cooldown_probe_weight") or 20),
        # 判定链三步。页签切的是「看第几步」，不是切换策略——
        # Marvis 只有一套调度，三步是它的固定顺序。
        "chain": [
            {
                "id": "sticky",
                "name": "会话粘性",
                "desc": "同一会话固定回到原来那个号。粘住的号打满时先排队等 %.1f 秒，"
                        "等不到才换号，且不改写绑定。"
                        % (sticky_wait_ms / 1000.0),
            },
            {
                "id": "load",
                "name": "最小负载",
                "desc": "先挑在途请求最少的号。只有一个号可用时直接给它。",
            },
            {
                "id": "weight",
                "name": "权重加权",
                "desc": "并列最闲时按权重加权随机。401 归零冷却、429/5xx 扣 20、成功 +5。",
            },
        ],
        "min_inflight": min_inflight,
        "tied_count": len(tied_ids),
    }

    return {
        "ok": True,
        "provider": config.get("provider_name") or "Marvis Proxy",
        "gateway": gateway,
        "strategy": strategy,
        "accounts": out,
        "last_hop": last_hop,
        "totals": {
            "total": len(out),
            "usable": len([a for a in out if a["usable"]]),
            "inflight": pool.total_inflight(),
            "requests": total_req,
            "window_minutes": window_sec // 60,
            "sessions": sum(sticky.values()),
        },
    }


def probe_all(ctx, body=None):
    """一键探测：池里每个号都打一次 max_tokens=1 的探活，并发 4 路。

    以前是每行一个「探测」按钮，号一多就得点 N 次；现在列表头一个按钮全打。
    探活只验 token 还能不能用，不改号的状态——失败也不自动禁用，交给人判断。
    """
    pool, config = ctx["pool"], ctx["config"]
    rows = pool.all()
    if not rows:
        return {"ok": True, "total": 0, "passed": 0, "ms": 0, "results": []}

    def one(row):
        t0 = time.time()
        r = chat_cap.probe({"openid": row["openid"], "access_token": row["access_token"],
                            "guid": row["guid"], "login_type": row["login_type"]}, config)
        return {
            "id": row["id"],
            "openid": (row["openid"] or "")[:6] + "…",
            "ok": bool(r.get("ok")),
            "status": r.get("status"),
            "ms": int(r.get("ms") or int((time.time() - t0) * 1000)),
            "code": r.get("code") or "",
            "msg": str(r.get("msg") or r.get("error") or "")[:200],
            "actual_model": r.get("actual_model") or "",
        }

    t0 = time.time()
    out = []
    with ThreadPoolExecutor(max_workers=min(4, len(rows))) as ex:
        for r in ex.map(one, rows):
            out.append(r)
    out.sort(key=lambda x: x["id"])
    return {"ok": True, "total": len(out), "passed": len([x for x in out if x["ok"]]),
            "ms": int((time.time() - t0) * 1000), "results": out}


# ---------------- 槽位探测 ----------------
SLOT_PROBE_FILE = "slot_probe.json"


def _slot_probe_path(ctx):
    return os.path.join(ctx.get("data_dir") or "data", SLOT_PROBE_FILE)


def load_slot_probe(ctx):
    """读上次的槽位探测结果；没探过就是空 dict。文件坏了也当没探过，不拦页面。"""
    try:
        with open(_slot_probe_path(ctx), "r", encoding="utf-8") as f:
            obj = json.load(f)
    except (OSError, ValueError):
        return {}
    return obj if isinstance(obj, dict) else {}


def _save_slot_probe(ctx, obj):
    path = _slot_probe_path(ctx)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def slot_order(models):
    """槽位顺序：模型清单里的先后 → claude 兼容名用到的 → 预算表里剩下的。"""
    order = []

    def bump(name):
        if name and name not in order:
            order.append(name)

    for a in models.get("aliases") or []:
        bump(a.get("slot"))
    for a in models.get("claude_aliases") or []:
        bump(a.get("slot"))
    for name in models.get("slot_budgets") or {}:
        bump(name)
    return order


def slot_routes(models):
    """槽位 → 路由到它的名字（我们的别名 + claude 兼容名）。"""
    routes = {}
    for a in models.get("aliases") or []:
        routes.setdefault(a.get("slot"), {"aliases": [], "claude": []})
        routes[a.get("slot")]["aliases"].append(a["name"])
    for a in models.get("claude_aliases") or []:
        routes.setdefault(a.get("slot"), {"aliases": [], "claude": []})
        routes[a.get("slot")]["claude"].append(a["name"])
    return routes


def _probe_account(pool):
    """挑一个号去打探测：手动模式下用当前号，否则用第一个可用号。"""
    rows = pool.all()
    if not rows:
        return None
    cur = pool.current_id() if pool.is_manual() else None
    if cur is not None:
        for r in rows:
            if r["id"] == cur and r["status"] == "active":
                return r
    for r in rows:
        if r["status"] == "active":
            return r
    return rows[0]


def probe_slots(ctx, body=None):
    """重新探测：逐个上游槽位打一发 max_tokens=1，读回 Marvis-Actual-Model。

    上游的槽位名是我们自己起的（main-auto 之类），真正落到哪个模型只有它回的头
    才知道——`/v1/models` 里那张表是按 models.json 写的，属于「我们以为的路由」，
    这个接口探的是「实际的路由」。结果落 data/slot_probe.json，页面下次打开直接显示。
    """
    pool, config, models = ctx["pool"], ctx["config"], ctx["models"]
    slots = slot_order(models)
    routes = slot_routes(models)
    row = _probe_account(pool)
    if row is None:
        return {"ok": True, "at": "", "total": 0, "passed": 0, "ms": 0, "slots": [],
                "error": "池里没有账号，探不了"}
    acc = {"openid": row["openid"], "access_token": row["access_token"],
           "guid": row["guid"], "login_type": row["login_type"]}
    timeout = float(config.get("slot_probe_timeout") or 45)

    def one(slot):
        r = chat_cap.probe_slot(acc, config, slot, timeout=timeout)
        rt = routes.get(slot) or {"aliases": [], "claude": []}
        actual = r.get("actual_model") or ""
        body_model = r.get("body_model") or ""
        # venus-vision-llm 这类槽位打进来会回 server:279790 / model=default，
        # 那是网关内部编号，不是模型名——标出来，别让人以为真探到了。
        odd = bool(actual.startswith("server:") or body_model.strip().lower() == "default")
        return {"slot": slot, "ok": bool(r.get("ok")), "status": r.get("status"),
                "ms": r.get("ms"), "actual_model": actual,
                "body_model": body_model, "odd": odd,
                "code": r.get("code"), "msg": str(r.get("msg") or "")[:200],
                "aliases": rt["aliases"], "claude": rt["claude"]}

    t0 = time.time()
    out = []
    with ThreadPoolExecutor(max_workers=min(3, max(1, len(slots)))) as ex:
        for r in ex.map(one, slots):
            out.append(r)
    out.sort(key=lambda x: slots.index(x["slot"]))
    res = {"ok": True, "at": iso(),
           "account": {"id": row["id"], "openid": (row["openid"] or "")[:6] + "…"},
           "total": len(out), "passed": len([x for x in out if x["ok"]]),
           "ms": int((time.time() - t0) * 1000), "slots": out}
    try:
        _save_slot_probe(ctx, res)
    except OSError as e:
        res["warning"] = "结果没写进 %s：%s" % (_slot_probe_path(ctx), e)
    return res


def account_action(ctx, account_id, action, body=None):
    pool, config = ctx["pool"], ctx["config"]
    row = pool.get(account_id)
    if row is None:
        raise AdminError(404, "账号不存在：%s" % account_id)
    if action == "probe":
        return {"ok": True, "probe": chat_cap.probe(
            {"openid": row["openid"], "access_token": row["access_token"],
             "guid": row["guid"], "login_type": row["login_type"]}, config)}
    if action == "refresh":
        from api.openai import ensure_token
        new_row = ensure_token({"pool": pool, "store": ctx["store"], "config": config}, row)
        if new_row is None:
            raise AdminError(400, "续期失败（可能 refresh_token 已失效，需要重新加号）")
        return {"ok": True, "refreshed": True, "token_len": len(new_row["access_token"] or "")}
    if action == "disable":
        pool.set_status(account_id, "disabled")
        return {"ok": True, "status": "disabled"}
    if action == "enable":
        pool.set_status(account_id, "active")
        return {"ok": True, "status": "active"}
    if action == "delete":
        pool.delete(account_id)
        return {"ok": True, "deleted": account_id}
    if action == "use":
        try:
            active_id = pool.set_current(account_id)
        except ValueError as e:
            raise AdminError(400, str(e))
        return {"ok": True, "active_id": active_id}
    if action == "qimei":
        q36 = str((body or {}).get("qimei36") or "").strip()
        if q36 and (len(q36) != 36 or any(c not in "0123456789abcdefABCDEF" for c in q36)):
            raise AdminError(400, "qimei36 必须是 36 位十六进制（留空表示用全局值）")
        ctx["store"].x("UPDATE accounts SET qimei36=? WHERE id=?", (q36.lower(), account_id))
        return {"ok": True, "qimei36": q36.lower()}
    if action == "note":
        note = str((body or {}).get("note") or "").strip()[:200]
        ctx["store"].x("UPDATE accounts SET note=? WHERE id=?", (note, account_id))
        return {"ok": True, "note": note}
    raise AdminError(400, "未知动作：%s（use/probe/refresh/disable/enable/delete/note/qimei）" % action)


# ---------------- 其它 ----------------
def usage(ctx, limit=50):
    rows = ctx["store"].q("SELECT * FROM usage ORDER BY id DESC LIMIT ?", (int(limit),))
    return {"ok": True, "items": [dict(r) for r in rows]}


REPORT_BUCKETS = {
    "day": "strftime('%Y-%m-%d', at, 'unixepoch', 'localtime')",
    "model": "model",
    "account": "CAST(account_id AS TEXT)",
}


def usage_report(ctx, days=7, by="day", today=False):
    """按天 / 按模型 / 按账号聚合。纯 SQL GROUP BY，不需要新表。

    ``days`` 是「最近 N×24 小时」的滚动窗口；``today=True`` 改成「本机时区的今天零点起」，
    概览页的「今日」必须用后者，否则过了零点还会把昨天后半段算进来。
    """
    if by not in REPORT_BUCKETS:
        raise AdminError(400, "by 只能是 day / model / account")
    expr = REPORT_BUCKETS[by]
    if today:
        import time as _time
        t = _time.localtime()
        since = _time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))
    else:
        since = now() - float(days) * 86400
    rows = ctx["store"].q(
        "SELECT {e} AS bucket, COUNT(*) AS requests,"
        " COALESCE(SUM(prompt_tokens),0) AS prompt_tokens,"
        " COALESCE(SUM(completion_tokens),0) AS completion_tokens,"
        " COALESCE(SUM(total_tokens),0) AS total_tokens,"
        " COALESCE(SUM(reasoning_tokens),0) AS reasoning_tokens,"
        " COALESCE(SUM(cache_tokens),0) AS cache_tokens,"
        " CAST(COALESCE(AVG(ms),0) AS INTEGER) AS avg_ms,"
        " COALESCE(SUM(CASE WHEN status>=400 THEN 1 ELSE 0 END),0) AS errors,"
        " COALESCE(SUM(CASE WHEN status=429 THEN 1 ELSE 0 END),0) AS throttled,"
        " COALESCE(SUM(CASE WHEN stream=1 THEN 1 ELSE 0 END),0) AS streaming"
        " FROM usage WHERE at >= ? AND COALESCE(kind,'chat') != 'image'"
        " GROUP BY bucket ORDER BY bucket".format(e=expr),
        (since,))
    items = [dict(r) for r in rows]
    for it in items:                       # 生图另算：它们没有 token，混进均值/p95 会毁掉口径
        it["images"] = 0
        it["points"] = 0.0
    imgrows = ctx["store"].q(
        "SELECT {e} AS bucket, COUNT(*) AS images, COALESCE(SUM(points),0) AS points"
        " FROM usage WHERE at >= ? AND kind='image' GROUP BY bucket".format(e=expr),
        (since,))
    by_bucket = {r["bucket"]: r for r in imgrows}
    for it in items:
        ir = by_bucket.get(it["bucket"])
        if ir:
            it["images"] = ir["images"]
            it["points"] = ir["points"]
    for it in items:                       # p95 单独取，避免在 SQL 里算分位
        b = ctx["store"].q(
            "SELECT ms FROM usage WHERE at >= ? AND {e} IS NOT NULL AND {e} = ?"
            " AND COALESCE(kind,'chat') != 'image' AND ms IS NOT NULL"
            " ORDER BY ms".format(e=expr), (since, it["bucket"]))
        vals = [x["ms"] for x in b if x["ms"] is not None]
        it["p95_ms"] = vals[int(len(vals) * 0.95)] if vals else 0
    # ---- 按「模型 × 账号」的明细（明细表用）----
    # 一张表里既有模型又有账号：同模型的多行在页面上用 rowspan 合并，
    # 所以这里必须按模型分组返回（前端不排序，照着顺序渲染）。
    mrows = ctx["store"].q(
        "SELECT CASE WHEN model = '' THEN '未知' ELSE model END AS name,"
        " account_id AS account_id,"
        " COUNT(*) AS requests,"
        " COALESCE(SUM(prompt_tokens),0) AS prompt_tokens,"
        " COALESCE(SUM(completion_tokens),0) AS completion_tokens,"
        " COALESCE(SUM(total_tokens),0) AS total_tokens,"
        " COALESCE(SUM(reasoning_tokens),0) AS reasoning_tokens,"
        " COALESCE(SUM(cache_tokens),0) AS cache_tokens,"
        " CAST(COALESCE(AVG(ms),0) AS INTEGER) AS avg_ms,"
        " COALESCE(SUM(CASE WHEN status>=400 THEN 1 ELSE 0 END),0) AS errors,"
        " COALESCE(SUM(CASE WHEN status=429 THEN 1 ELSE 0 END),0) AS throttled,"
        " COALESCE(SUM(CASE WHEN stream=1 THEN 1 ELSE 0 END),0) AS streaming,"
        " COALESCE(SUM(CASE WHEN kind='image' THEN 1 ELSE 0 END),0) AS images,"
        " COALESCE(SUM(points),0) AS points"
        " FROM usage WHERE at >= ? GROUP BY name, account_id", (since,))
    model_rows = [dict(r) for r in mrows]
    # 模型总计决定模型之间的顺序（token 多的在前），组内按各行 token 降序
    model_total = {}
    for r in model_rows:
        model_total[r["name"]] = model_total.get(r["name"], 0) + (r["total_tokens"] or 0)
    model_rows.sort(key=lambda r: (-model_total[r["name"]], r["name"],
                                   -(r["total_tokens"] or 0), r["account_id"] or 0))
    # 账号列只给序号 #N；备注按 trace 同一套口径遮掉实现痕迹
    notes = {}
    for a in ctx["store"].q("SELECT id, note FROM accounts"):
        hint = (a["note"] or "").strip().lower()
        notes[a["id"]] = hint[:24] if hint and "recon" not in hint and "added by" not in hint else ""
    for r in model_rows:
        aid = r.get("account_id")
        r["acc_no"] = ("#%d" % aid) if aid else ""
        r["account"] = notes.get(aid, "") if aid else ""
        # 号被删了但历史用量还在：标出来，别让页面上出现一个账号列表里找不到的 #5
        r["acc_gone"] = bool(aid) and aid not in notes
        # 对话行的额度点：与 spend 同一条公式（缓存输入不计费、结果除 2）；
        # 生图行用 points（钱包差值量的），两条加起来就是卡片里的消耗
        r["spend"] = ((r.get("prompt_tokens") or 0) - (r.get("cache_tokens") or 0)
                      + (r.get("completion_tokens") or 0)) / 2.0
    mms = ctx["store"].q(
        "SELECT CASE WHEN model = '' THEN '未知' ELSE model END AS name,"
        " account_id, ms"
        " FROM usage WHERE at >= ? AND ms IS NOT NULL", (since,))
    bucket_ms = {}
    for r in mms:
        bucket_ms.setdefault((r["name"], r["account_id"]), []).append(r["ms"])
    for r in model_rows:
        vals = bucket_ms.get((r["name"], r["account_id"]), [])
        r["p95_ms"] = vals[int(len(vals) * 0.95)] if vals else 0

    # 整区间 p95：把窗口内所有请求的耗时放一起重算，才是「最慢 5%」的真实门槛。
    # 各组 p95 再取 max 是错的口径（少请求的组会被单条慢请求放大）。
    allms = ctx["store"].q(
        "SELECT ms FROM usage WHERE at >= ? AND ms IS NOT NULL"
        " AND COALESCE(kind,'chat') != 'image' ORDER BY ms", (since,))
    allvals = [x["ms"] for x in allms]
    overall_p95 = allvals[int(len(allvals) * 0.95)] if allvals else 0

    tot = ctx["store"].q1(
        "SELECT COUNT(*) AS requests, COALESCE(SUM(total_tokens),0) AS total_tokens"
        " FROM usage WHERE at >= ? AND COALESCE(kind,'chat') != 'image'", (since,))

    # ---- 下面几块是给卡片化图表用的汇总，一次查询算完，别在循环里再打库 ----
    import time as _time
    wrows = ctx["store"].q(
        "SELECT at, ms, ttft_ms, prompt_tokens, cache_tokens, total_tokens, completion_tokens,"
        " kind, points FROM usage WHERE at >= ?", (since,))
    ttfts = sorted(x["ttft_ms"] for x in wrows if x["ttft_ms"])
    ttft_p50 = ttfts[len(ttfts) // 2] if ttfts else 0
    ttft_p95 = ttfts[int(len(ttfts) * 0.95)] if ttfts else 0
    # 输出速度：只算「首字之后」的解码时间，攒批样本（解码 < 600ms）不计入
    sp_tokens = 0
    sp_ms = 0
    sp_n = 0
    for x in wrows:
        c = x["completion_tokens"] or 0
        ms = x["ms"] or 0
        ttft = x["ttft_ms"] or 0
        dec = ms - ttft
        if c > 0 and ttft > 0 and dec >= 600:
            sp_tokens += c
            sp_ms += dec
            sp_n += 1
    out_speed = round(sp_tokens / (sp_ms / 1000.0), 1) if sp_ms else 0.0
    # 上游计费口径：对话消耗 = (非缓存输入 + 输出) / 2；生图那条链不回 token，
    # 只能用它事后量到的额度点（kind='image' 的 points，见 core/imgmeter.py）。
    spend = sum(((x["prompt_tokens"] or 0) - (x["cache_tokens"] or 0) + (x["completion_tokens"] or 0)) / 2.0
                for x in wrows if (x["kind"] or "chat") != "image")
    image_points = sum((x["points"] or 0) for x in wrows if (x["kind"] or "chat") == "image")
    spend += image_points
    images = sum(1 for x in wrows if (x["kind"] or "chat") == "image")
    # 「待入账」只算还在等钱包回填的；改造前补记的行点数无从回溯，不算待入账
    images_pending = 0
    for x in ctx["store"].q(
            "SELECT detail FROM usage WHERE at >= ? AND kind='image' AND points IS NULL",
            (since,)):
        if "历史补记" not in (x["detail"] or ""):
            images_pending += 1
    try:
        n_acc = int(ctx["store"].q1("SELECT COUNT(*) AS n FROM accounts")["n"] or 0)
    except Exception:
        n_acc = 0
    prompt_sum = sum(x["prompt_tokens"] or 0 for x in wrows)
    cache_sum = sum(x["cache_tokens"] or 0 for x in wrows)
    hourly = [0] * 24
    hms_sum = [0] * 24
    hms_cnt = [0] * 24
    for x in wrows:
        hh = _time.localtime(x["at"]).tm_hour
        hourly[hh] += 1
        if x["ms"]:
            hms_sum[hh] += x["ms"]
            hms_cnt[hh] += 1
    hourly_ms = [int(hms_sum[i] / hms_cnt[i]) if hms_cnt[i] else 0 for i in range(24)]
    top = ctx["store"].q(
        "SELECT CASE WHEN model = '' THEN '未知' ELSE model END AS name,"
        " COUNT(*) AS requests, COALESCE(SUM(total_tokens),0) AS tokens"
        " FROM usage WHERE at >= ? AND COALESCE(kind,'chat')!='image'"
        " GROUP BY name ORDER BY tokens DESC LIMIT 8", (since,))
    top_list = [dict(r) for r in top]

    return {"ok": True, "days": days, "by": by, "today": bool(today), "since": int(since), "items": items,
            "p95_ms": overall_p95, "p95_n": len(allvals),
            "ttft_p50": ttft_p50, "ttft_p95": ttft_p95,
            "out_speed": out_speed, "out_speed_n": sp_n, "out_speed_ms": sp_ms,
            "spend": int(spend), "quota": 10000000 * n_acc, "accounts": n_acc,
            "images": images, "image_points": int(image_points), "images_pending": images_pending,
            "cache_tokens": cache_sum,
            "cache_pct": round(cache_sum * 100.0 / prompt_sum, 1) if prompt_sum else 0.0,
            "hourly": hourly,
            "hourly_ms": hourly_ms,
            "top_models": top_list,
            "model_rows": model_rows,
            "total": dict(tot) if tot else {"requests": 0, "total_tokens": 0}}


TRACE_FIELDS = ("at", "time", "model", "slot", "prompt_tokens",
                "completion_tokens", "reasoning_tokens", "total_tokens", "ms",
                "stream", "status", "kind", "cache_tokens", "points", "detail")


def _local_midnight():
    import time as _time
    t = _time.localtime()
    return _time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))


def _is_peak(ts):
    """北京时间周一至周五 09:00-12:00 / 14:00-18:00 计高峰价，其余半价。

    与前端 `pricing.js` 的 `isPeak()` 是同一条规则；改一处必须改另一处。
    """
    import time as _time
    t = _time.localtime(ts)
    if t.tm_wday >= 5:
        return False
    return 9 <= t.tm_hour < 12 or 14 <= t.tm_hour < 18


def day_summary(ctx, today=True):
    """今日聚合：给概览页用。

    逐条行（/admin/usage?limit=1000）动辄 380 KB，手机上要等几秒才有内容；
    这里在服务端把「按模型 × 高峰/空闲」的 token 拆好，再单独算一个解码速度，
    回给页面只有几百字节。金额仍由前端价目表乘出来（价格只放一处）。
    """
    days = 1
    since = _local_midnight() if today else now() - days * 86400
    rows = ctx["store"].q(
        # 生图行没有 token，混进来会把「按模型金额」算成 0 还占请求数，
        # 它的额度点在 /admin/usage 的 points 里，不进这张 token 表。
        "SELECT at, COALESCE(NULLIF(actual_model,''), model) AS model,"
        " prompt_tokens, completion_tokens, cache_tokens, ms, ttft_ms, status"
        " FROM usage WHERE at >= ? AND COALESCE(kind,'chat')!='image'", (since,))

    models = {}
    total = {"requests": 0, "prompt": 0, "completion": 0, "cache": 0, "errors": 0}
    sp_since = _local_midnight()   # 速度口径固定为今天 00:00–23:59
    sp_until = sp_since + 86399
    sp_tokens = 0
    sp_decode_ms = 0
    sp_n = 0
    for r in rows:
        m = r["model"] or "unknown"
        peak = _is_peak(r["at"])
        slot = models.setdefault(m, {
            "model": m,
            "requests": 0,
            "prompt": 0, "completion": 0, "cache": 0, "errors": 0,
            "peak": {"prompt": 0, "completion": 0, "cache": 0},
            "off": {"prompt": 0, "completion": 0, "cache": 0},
        })
        b = slot["peak"] if peak else slot["off"]
        p_tok = int(r["prompt_tokens"] or 0)
        c_tok = int(r["completion_tokens"] or 0)
        k_tok = int(r["cache_tokens"] or 0)
        b["prompt"] += p_tok
        b["completion"] += c_tok
        b["cache"] += k_tok
        slot["requests"] += 1
        slot["prompt"] += p_tok
        slot["completion"] += c_tok
        slot["cache"] += k_tok
        total["requests"] += 1
        total["prompt"] += p_tok
        total["completion"] += c_tok
        total["cache"] += k_tok
        if int(r["status"] or 0) >= 400:
            slot["errors"] += 1
            total["errors"] += 1
        # 解码速度按自然日统计：00:00–23:59，不管外面查的是几天
        ttft = int(r["ttft_ms"] or 0)
        ms = int(r["ms"] or 0)
        if r["at"] >= sp_since and c_tok > 0 and ttft > 0 and ms - ttft >= 600:
            sp_tokens += c_tok
            sp_decode_ms += ms - ttft
            sp_n += 1

    items = sorted(models.values(), key=lambda x: -x["requests"])

    return {
        "ok": True,
        "today": bool(today),
        "since": int(since),
        "total": total,
        "models": items,
        "speed": {
            "from": int(sp_since),
            "to": int(sp_until),
            "n": sp_n,
            "tokens": sp_tokens,
            "decode_ms": sp_decode_ms,
            "tps": (sp_tokens / (sp_decode_ms / 1000.0)) if sp_decode_ms else 0,
        },
    }


def trace(ctx, limit=20, minutes=60, kind=None):
    """最近 N 轮请求摘要，给「另一个人 / 另一个 agent」看链路用。

    只读 usage 表。**不含** uskey/票据（按用户要求不加），**不含** prompt 正文，
    **不含** openid / access_token / 内部 account_id —— 只给账号备注当提示，
    避免把账号指纹带出去。
    """
    limit = max(1, min(int(limit or 20), 200))
    try:
        minutes = float(minutes or 60)
    except (TypeError, ValueError):
        minutes = 60.0
    since = now() - minutes * 60
    rows = ctx["store"].q(
        "SELECT u.at AS at, u.iso AS time, u.model AS model, u.slot AS slot,"
        " u.prompt_tokens AS prompt_tokens, u.completion_tokens AS completion_tokens,"
        " u.reasoning_tokens AS reasoning_tokens, u.total_tokens AS total_tokens,"
        " u.ms AS ms, u.stream AS stream, u.status AS status, u.kind AS kind,"
        " u.cache_tokens AS cache_tokens, u.points AS points, u.detail AS detail,"
        " a.note AS acc_hint, a.id AS acc_id"
        " FROM usage u LEFT JOIN accounts a ON a.id = u.account_id"
        " WHERE u.at >= ?" + (" AND u.kind = ?" if kind else "")
        + " ORDER BY u.at DESC, u.id DESC LIMIT ?",
        (since, kind, limit) if kind else (since, limit))
    items = []
    for r in rows:
        d = dict(r)
        hint = (d.pop("acc_hint", "") or "").strip().lower()
        aid = d.pop("acc_id", None)
        # 备注只在「是正常人写的说明」时才外露；"recon 实测链路取得的凭证"、
        # "added by exchange-url" 这类是实现细节/取证痕迹，一律不外露。
        if hint and "recon" not in hint and "added by" not in hint:
            d["account"] = hint[:24]
        else:
            d["account"] = ""
        # 账号编号只给「#1」这种序号，不带 openid/token；控制台的账号页用的也是这个号
        d["acc_no"] = ("#%d" % aid) if aid else ""
        items.append({k: d.get(k) for k in TRACE_FIELDS + ("account", "acc_no")})
    acc = ctx["store"].q1("SELECT COUNT(*) n FROM accounts")
    return {
        "ok": True,
        "provider": ctx["config"].get("provider_name") or "Marvis Proxy",
        "upstream": "yybadaccess.3g.qq.com",
        "window_minutes": minutes,
        "limit": limit,
        "count": len(items),
        "accounts_total": acc["n"] if acc else 0,
        "items": items,
        "how_to_read": {
            "route": "客户端请求 /v1/chat/completions 带 model=你传的名字 → "
                     "slot 是解析出的槽位 → 上游按槽位路由到真实模型",
            "model": "客户端传进来（或回显）的名字，包含友好别名",
            "slot": "内部槽位名（main-auto / deepseek-v4-pro-external / …）",
            "paused": "本接口不提供票据(uskey)、prompt 正文、openid/access_token",
        },
        "note": "只含请求摘要：不含票据(uskey)、不含 prompt 正文、不含凭证明文。",
    }


def health(ctx):
    pool = ctx["pool"]
    tasks = ctx["store"].q1("SELECT COUNT(*) n FROM tasks WHERE state IN ('queued','submitted','working')")
    rows = pool.masked()
    return {
        "ok": True, "time": iso(), "pid": os.getpid(),
        "accounts": pool.counts(),
        "accounts_expiring": len([r for r in rows if r.get("expiry_warn")]),
        "accounts_expired": pool.counts().get("expired", 0),
        # 选号模式：manual = 只用在岗号、不自动换号（默认）；auto = 粘性+加权轮询
        "account_mode": "manual" if pool.is_manual() else "auto",
        "active_account": pool.current_id(),
        "models": [a["name"] for a in ctx["models"].get("aliases") or []],
        "tasks_running": tasks["n"] if tasks else 0,
        "inflight": pool.total_inflight(),
        "last_cleanup": ctx.get("last_cleanup"),
        "uskey": _uskey_brief(),
        # 风控熔断状态：paused=true 时所有对话请求直接 503，不碰上游
        "risk": risk_cap.status(),
        "bind": _bind_brief(ctx),
        "version": VERSION,
    }


def risk_status(ctx, body=None):
    """风控熔断状态。"""
    return {"ok": True, "risk": risk_cap.status()}


def risk_resume(ctx, body=None):
    """手动解除熔断（自动到期之外的口子）。"""
    before = risk_cap.status()
    risk_cap.reset()
    return {"ok": True, "before": before, "now": risk_cap.status()}


def _bind_brief(ctx):
    """监听地址一览。host 若是 127.0.0.1，手机就连不上——这里能一眼看出来。

    config.json 的 host 曾被外部改写回 127.0.0.1，导致手机那条路静默失效，
    所以把它放进 /health，每次核对都不必再去翻配置文件。
    """
    cfg = ctx.get("config") or {}
    host = str(cfg.get("host") or "")
    port = cfg.get("port")
    lan_ok = host in ("0.0.0.0", "::", "")
    return {"host": host, "port": port, "lan_reachable": lan_ok}


def _uskey_brief():
    """出票后端一览。ticket ok=False 时上游必 403，看这里就能定位。

    app_ver / ctx_getter 是客户端升级后最先失效的两样东西：
    版本号对不上或 getter 偏移变了，ctypes 通道要么 403 要么直接把进程崩掉。
    这里暴露出来，升级后一眼就能看出是不是又漂移了。

    selected / pure / last 是后端切换状态：
    selected 是配置值（auto/ctypes/pure/node），pure 表示纯 Python 通道可用，
    last 是各通道最近一次成败 —— ctypes 挂了但 pure 在撑，这里看得见。
    """
    try:
        st = uskey_cap.status()
    except Exception as e:          # 出票模块自己挂了也不能让 /health 500
        return {"ok": False, "backend": "", "error": str(e)[:120]}
    out = {"ok": bool(st.get("ok")), "backend": st.get("backend") or ""}
    for k in ("app_ver", "ctx_getter", "selected"):
        if st.get(k):
            out[k] = st[k]
    det = st.get("detail") or {}
    if det:
        out["channels"] = {k: bool(v) for k, v in det.items()}
    # 每个通道自己的失败原因都要透出：只报「全不可用」等于让用户去猜是哪个挂了。
    # pure 和 local 是两条独立的纯 Python 路线，挂的原因完全不同。
    for channel in ("pure", "local", "node"):
        reason = st.get(channel + "_err")
        if reason:
            out[channel + "_err"] = str(reason)[:160]
    # 各通道最近一次成败：ctypes 挂了但 pure 在撑，这里看得见
    last = st.get("last") or {}
    if last:
        out["last"] = last
    if not out["ok"]:
        dead = [k for k, v in (det or {}).items() if not v]
        out["error"] = (
            "无可用出票通道（%s 全不可用），将退回随机 uskey，上游必然 403。"
            "逐条原因见 channels / *_err 字段。" % ("、".join(dead) or "DLL、纯 Python、node、local")
        )
    return out


def cleanup(ctx):
    """清理过期产物与过期记录。手动接口和后台清理线程跑的是同一段代码。"""
    keep = int(ctx["config"].get("artifact_keep_days") or 30)
    cutoff = now() - keep * 86400
    files_dir = ctx["files_dir"]
    removed = 0
    if os.path.isdir(files_dir):
        for name in os.listdir(files_dir):
            p = os.path.join(files_dir, name)
            try:
                if os.path.isfile(p) and os.path.getmtime(p) < cutoff:
                    os.remove(p)
                    removed += 1
            except Exception:
                pass
    store = ctx["store"]
    usage_keep = int(ctx["config"].get("usage_keep_days") or 90)
    kept_usage = store.conn().execute(
        "SELECT COUNT(*) FROM usage WHERE at < ?", (now() - usage_keep * 86400,)).fetchone()[0]
    store.x("DELETE FROM usage WHERE at < ?", (now() - usage_keep * 86400,))
    # 过期的会话绑定也清掉（只增不减会一直涨，且老绑定会把人钉在低权重号上）
    ttl_days = float(ctx["config"].get("session_ttl_days") or 0)
    if ttl_days > 0:
        store.x("DELETE FROM sessions WHERE at < ?", (now() - ttl_days * 86400,))
    # tasks 只增不减，老记录一并清掉（只删已终态、且超过保留期的）
    task_keep = int(ctx["config"].get("task_keep_days") or 90)
    store.x("DELETE FROM tasks WHERE state IN ('completed','failed') AND created_at < ?",
            (now() - task_keep * 86400,))
    removed_tasks = store.conn().execute("SELECT changes()").fetchone()[0]
    result = {"ok": True, "removed_files": removed, "removed_tasks": removed_tasks,
              "removed_usage": kept_usage, "usage_keep_days": usage_keep,
              "keep_days": keep, "at": iso()}
    ctx["last_cleanup"] = result
    return result

def sanitize_info(ctx):
    """护栏现状：规则、策略、记忆条数、熔断。"""
    cfg = guard_cap.load_rules(ctx)
    rules = [{"id": r["id"], "where": r["where"], "pattern": r["rx"].pattern,
              "replace": r["replace"]} for r in cfg["rules"]]
    plans = []
    try:
        rows = ctx["store"].q(
            "SELECT fp, level, rule_ver, updated_at FROM sanitize_plan ORDER BY updated_at DESC LIMIT 50")
        plans = [{"fp": r["fp"], "level": r["level"], "rule_ver": r["rule_ver"],
                  "updated": iso(r["updated_at"])} for r in rows]
    except Exception:
        pass
    return {"ok": True, "path": cfg["path"], "rule_ver": cfg["mtime"],
            "policy": cfg["policy"], "rules": rules, "plans": plans,
            "stats": guard_cap.stats()}


def sanitize_reset(ctx):
    return guard_cap.reset_plans(ctx)


def _esc(v):
    """Prometheus 标签值转义：只处理反斜杠、引号、换行。"""
    return str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _quantile(vals, q):
    if not vals:
        return 0
    idx = int(len(vals) * q)
    if idx >= len(vals):
        idx = len(vals) - 1
    return int(vals[idx])


def metrics_text(ctx, window=60):
    """Prometheus 文本格式（纯文本，curl | grep 就能读）。

    数据源只有 usage 表 + 内存瞬时值，不引入计数器，因此重启不归零。
    """
    window = max(5.0, min(float(window), 86400.0))
    since = now() - window
    out = []

    rows = ctx["store"].q(
        "SELECT model, status, COUNT(*) AS n,"
        " COALESCE(SUM(prompt_tokens),0) AS pt,"
        " COALESCE(SUM(completion_tokens),0) AS ct,"
        " COALESCE(SUM(reasoning_tokens),0) AS rt"
        " FROM usage WHERE at >= ? GROUP BY model, status ORDER BY model, status", (since,))
    for r in rows:
        m = _esc(r["model"] or "unknown")
        st = _esc(int(r["status"] or 0))
        out.append('marvis_requests_total{model="%s",status="%s"} %d' % (m, st, r["n"]))
        out.append('marvis_tokens_total{model="%s",kind="prompt"} %d' % (m, r["pt"]))
        out.append('marvis_tokens_total{model="%s",kind="completion"} %d' % (m, r["ct"]))
        out.append('marvis_tokens_total{model="%s",kind="reasoning"} %d' % (m, r["rt"]))

    for mrow in ctx["store"].q(
            "SELECT model FROM usage WHERE at >= ? GROUP BY model ORDER BY model", (since,)):
        m = _esc(mrow["model"] or "unknown")
        vals = [x["ms"] for x in ctx["store"].q(
            "SELECT ms FROM usage WHERE at >= ? AND model IS ? ORDER BY ms",
            (since, mrow["model"])) if x["ms"] is not None]
        for q in (0.5, 0.9, 0.99):
            out.append('marvis_duration_ms{model="%s",quantile="%s"} %d' % (m, q, _quantile(vals, q)))

    all_ms = [x["ms"] for x in ctx["store"].q(
        "SELECT ms FROM usage WHERE at >= ? ORDER BY ms", (since,)) if x["ms"] is not None]
    for q in (0.5, 0.9, 0.99):
        out.append('marvis_duration_ms{model="",quantile="%s"} %d' % (q, _quantile(all_ms, q)))

    try:
        out.append("marvis_inflight %d" % int(ctx["pool"].total_inflight()))
    except Exception:
        out.append("marvis_inflight 0")
    try:
        for k, v in sorted(ctx["pool"].counts().items()):
            if isinstance(v, int):
                out.append('marvis_accounts{state="%s"} %d' % (_esc(k), v))
    except Exception:
        pass
    for r in ctx["store"].q("SELECT state, COUNT(*) n FROM tasks GROUP BY state"):
        out.append('marvis_tasks{state="%s"} %d' % (_esc(r["state"]), r["n"]))

    started = ctx.get("started") or 0
    out.append("marvis_uptime_seconds %d" % (int(time.time() - started) if started else 0))
    out.append("marvis_usage_window_seconds %d" % int(window))
    return "\n".join(out) + "\n"
