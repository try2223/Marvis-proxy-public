# -*- coding: utf-8 -*-
"""实时输出速度（纯进程内状态，不落库）。

为什么要估算：查过上游的流式响应，**用量只在最后一包出现**——前面几十个 chunk
里 ``usage`` 一直是 null，最后一包才给累计值。所以「边写边算 token/s」拿不到真数，
只能退一步用字符数估：

- 流式过程中累加 delta 的字符数（正文 + reasoning），按「tokens/字符」折算；
- 这个折算率按模型学习：每路流结束时用上游给的真实 ``completion_tokens`` 除以本路
  字符数，平滑更新 ``_RATIO``（默认 0.5，中文约 1.8 字符/token）；
- 页面上的实时值是**估算**，历史平均值用的是库里真实 token 数，两者不混。

空闲时（最近 2 秒没有新字符）直接报 0，不做衰减外推。
"""
import threading
import time

WINDOW = 5.0          # 页面显示的窗口（秒）
STALE = 600.0         # 在途条目多久没动静就当垃圾清掉

_LOCK = threading.Lock()
_TOTAL = 0.0
_SAMPLES = []         # [(ts, 累计估算 token)]
_INFLIGHT = {}        # key -> {"started","model","account_id","chars","est","updated","ratio"}
_RATIO = {}           # model -> tokens/char（学习出来的）
_LAST = {"at": 0.0, "model": "", "account_id": None, "tps": None, "tokens": 0, "decode_ms": 0}


def _prune(t):
    global _SAMPLES
    if _SAMPLES and t - _SAMPLES[-1][0] > 180:
        _SAMPLES = _SAMPLES[-1:]
    for k, ent in list(_INFLIGHT.items()):
        if t - ent["updated"] > STALE:
            _INFLIGHT.pop(k, None)


def ratio_of(model):
    return _RATIO.get(model) or 0.5


def begin(key, model="", account_id=None):
    t = time.time()
    with _LOCK:
        _INFLIGHT[key] = {"started": t, "model": model or "", "account_id": account_id,
                          "chars": 0, "est": 0.0, "updated": t, "ratio": ratio_of(model or "")}


def tick_chars(key, chars, model="", account_id=None):
    """流式过程中按已输出字符数更新（chars 是本路累计字符数，不是增量）。"""
    global _TOTAL
    t = time.time()
    with _LOCK:
        ent = _INFLIGHT.get(key)
        if ent is None:
            ent = {"started": t, "model": model or "", "account_id": account_id,
                   "chars": 0, "est": 0.0, "updated": t, "ratio": ratio_of(model or "")}
            _INFLIGHT[key] = ent
        ent["chars"] = max(ent["chars"], int(chars or 0))
        ent["updated"] = t
        if model:
            ent["model"] = model
        if account_id is not None:
            ent["account_id"] = account_id
        est = ent["chars"] * ent["ratio"]
        delta = est - ent["est"]
        if delta <= 0:
            return
        ent["est"] = est
        _TOTAL += delta
        # 每 4 个点留一个，够算速度又不会让列表无限长
        if not _SAMPLES or t - _SAMPLES[-1][0] >= 0.05:
            _SAMPLES.append((t, _TOTAL))
        _LAST.update({"at": t, "model": ent["model"], "account_id": ent["account_id"]})
        _prune(t)


def end(key, chars=None, real_tokens=None, model="", decode_ms=None):
    """流结束：用真实 token 数校准字符折算率，并记下这路真实的 tok/s（口径同 DSH：
    真实输出 token ÷ 首 token 之后的解码时长）。"""
    with _LOCK:
        ent = _INFLIGHT.pop(key, None)
        total_chars = int(chars if chars is not None else (ent or {}).get("chars") or 0)
        real = int(real_tokens or 0)
        m = model or (ent or {}).get("model") or ""
        # 只认「解码时长够长」的样本：上游有时把整段内容一口气灌下来（首 token 很晚、
        # 之后几百毫秒内全到），算出来会变成 3000 tok/s 这种假速度。
        if real > 0 and decode_ms and decode_ms >= 500 and real >= 20:
            _LAST["tps"] = round(real / (decode_ms / 1000.0), 1)
            _LAST["tokens"] = real
            _LAST["decode_ms"] = int(decode_ms)
            _LAST["at"] = time.time()
            _LAST["model"] = m or _LAST["model"]
            if ent:
                _LAST["account_id"] = ent.get("account_id")
        if total_chars >= 20 and real > 0:
            got = real / float(total_chars)
            old = _RATIO.get(m)
            _RATIO[m] = got if old is None else round(old * 0.7 + got * 0.3, 4)
        _RATIO.setdefault("", 0.5)


def snapshot():
    t = time.time()
    with _LOCK:
        _prune(t)
        total = _TOTAL
        active = sum(1 for e in _INFLIGHT.values() if t - e["updated"] < 5.0)
        fresh = bool(_SAMPLES) and (t - _SAMPLES[-1][0]) <= 2.0
        if fresh:
            cutoff = t - WINDOW
            base_val, base_ts = _SAMPLES[0][1], _SAMPLES[0][0]
            for ts, val in _SAMPLES:
                if ts <= cutoff:
                    base_val, base_ts = val, ts
                else:
                    break
            span = min(WINDOW, max(t - base_ts, 0.4))
            rate = (total - base_val) / span
        else:
            span, rate = 0.0, 0.0
        return {
            "tok_s": round(rate, 1),
            "window": round(span, 2),
            "inflight": len(_INFLIGHT),
            "active": active,
            "idle": round(t - _LAST["at"], 1) if _LAST["at"] else None,
            "last_model": _LAST["model"] or "",
            "last_account": _LAST["account_id"],
            "chars": round(sum(e["chars"] for e in _INFLIGHT.values())),
            "last_tps": _LAST.get("tps"),
            "last_tokens": _LAST.get("tokens") or 0,
            "last_decode_ms": _LAST.get("decode_ms") or 0,
            "ratio": ratio_of(_LAST["model"] or ""),
        }
