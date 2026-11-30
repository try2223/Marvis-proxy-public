# -*- coding: utf-8 -*-
"""额度（token 余额）：/v3/marvis_get_wallet，需要业务签名头。

签名 = md5(body + timestamp_ms + ACCESS_KEY + nonce)，ACCESS_KEY 来自客户端常量。
"""
import hashlib
import json
import random
import time
import urllib.error
import urllib.request

BASE = "https://yybadaccess.3g.qq.com"
WALLET_PATH = "/v3/marvis_get_wallet"
ACCESS_KEY = "fpzkeTlcGLVP37qiOWd29MyaOqaJYxMi"
BUSINESS_ID = "marvis_client"

# 账号 id -> {"at": 时间, "data": 返回值}。以前只有一格，首页要看「所有号合计」时会互相顶掉。
_CACHE = {}


def headers(account, body, config):
    ts = str(int(time.time() * 1000))
    nonce = str(1000 + random.randint(0, 8999))
    sig = hashlib.md5((body + ts + ACCESS_KEY + nonce).encode("utf-8")).hexdigest()
    return {
        "Accept": "*/*",
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": config.get("user_agent") or "Marvis/1.0",
        "Ual-Access-Businessid": BUSINESS_ID,
        "Ual-Access-Timestamp": ts,
        "Ual-Access-Nonce": nonce,
        "Ual-Access-Signature": sig,
        "Ual-Access-Guid": account.get("guid") or "",
        "Ual-Access-Access-Token": account.get("access_token") or "",
        "Ual-Access-Login-Type": str(account.get("login_type") or 1),
        "Ual-Access-Openid": account.get("openid") or "",
    }


def fetch(account, config, timeout=25):
    body = "{}"
    req = urllib.request.Request(BASE + WALLET_PATH, data=body.encode(),
                                 headers=headers(account, body, config), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status, raw = r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return {"ok": False, "status": e.code,
                "error": e.read().decode("utf-8", "replace")[:300]}
    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}
    try:
        data = json.loads(raw)
    except Exception:
        return {"ok": False, "status": status, "error": "响应不是 JSON: " + raw[:200]}
    if data.get("code") != 0:
        return {"ok": False, "status": status, "code": data.get("code"), "error": data.get("msg")}
    d = data.get("data") or {}

    def num(k):
        try:
            return int(float(d.get(k) or 0))
        except Exception:
            return 0

    total, used = num("total_tokens"), num("used_tokens")
    return {"ok": True, "status": status,
            "total": total, "used": used, "avail": num("avail_tokens"), "frozen": num("frozen_tokens"),
            "percent": round(used * 100.0 / total, 1) if total else None,
            "wallet_status": d.get("status")}


def _pick(ctx, account_id=None):
    pool = ctx["pool"]
    if account_id is not None:
        for row in pool.all():
            if int(row["id"]) == int(account_id):
                return dict(row)
    for row in pool.all():
        if row["status"] == "active":
            return dict(row)
    return None


def _cached_fetch(ctx, acc, ttl, force):
    key = str(acc["id"])
    hit = _CACHE.get(key)
    if not force and hit and time.time() - hit["at"] < ttl:
        return dict(hit["data"], cached=True, age=round(time.time() - hit["at"], 1))
    data = fetch(acc, ctx["config"])
    if data.get("ok"):
        _CACHE[key] = {"at": time.time(), "data": data}
    return dict(data, cached=False, account_id=acc["id"])


def snapshot(ctx, ttl=60.0, force=False, account_id=None):
    """60 秒缓存：额度接口偶尔要 10 秒，不该被 UI 反复打。

    account_id 指定读哪个号的钱包（首页要显示「当前在用的那个号」）；
    不传就退回第一个在岗号。缓存按账号分键，换号不会读到别人的数。"""
    acc = _pick(ctx, account_id)
    if acc is None:
        return {"ok": False, "error": "没有可用账号"}
    return _cached_fetch(ctx, acc, ttl, force)


def snapshot_all(ctx, ttl=60.0, force=False):
    """所有账号的额度合计。首页只要一个「池子里一共多少、用了多少」。

    每个号各发一次请求，串行最坏 25 秒 × N，这里并发；单个号失败只影响它自己那一行。
    缓存同 snapshot，按账号分键，所以 60 秒内反复刷首页不会再打上游。"""
    from concurrent.futures import ThreadPoolExecutor

    rows = [dict(r) for r in ctx["pool"].all()]
    if not rows:
        return {"ok": False, "error": "没有可用账号"}

    def one(row):
        return _cached_fetch(ctx, row, ttl, force)

    with ThreadPoolExecutor(max_workers=min(4, len(rows))) as ex:
        results = list(ex.map(one, rows))

    accounts, total, used, avail = [], 0, 0, 0
    for row, data in zip(rows, results):
        item = {"id": row["id"], "status": row.get("status"), "cached": bool(data.get("cached"))}
        if data.get("ok"):
            total += int(data.get("total") or 0)
            used += int(data.get("used") or 0)
            avail += int(data.get("avail") or 0)
            item.update({"ok": True, "total": data.get("total"), "used": data.get("used"),
                         "avail": data.get("avail"), "percent": data.get("percent")})
        else:
            item.update({"ok": False, "error": data.get("error")})
        accounts.append(item)

    return {"ok": True, "accounts": accounts, "total": total, "used": used, "avail": avail,
            "percent": round(used * 100.0 / total, 1) if total else None}
