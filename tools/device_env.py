# -*- coding: utf-8 -*-
"""设备三件套提取器：qimei36 / qimei16 / guid（附带 openid、appid、login_type、uskey 预览）。

为什么要它：上游把 `token + guid + qimei36` 当一组看（2026-11-27 06:08 与 07:17 两次
事故都是「票换设备没换账号」造成的），排查时要能一眼把这三样倒出来、并且能对着抓包核对。

三种来源：
  python3 tools/device_env.py                  # 工程现场：config.json + accounts 表
  python3 tools/device_env.py --account 3      # 指定账号（默认用「使用中」那个号）
  python3 tools/device_env.py --har x.har      # 从 HAR / 抓包文本 / 日志里挖（支持 .har 与纯文本）
  python3 tools/device_env.py --so /tmp/ukshim # 用 libqimei.so 出一张票，顺手验证 .so 通道

  --json    只吐 JSON，给脚本/别的机器用
  --mask    脱敏输出（前 8 位 + …），贴群里用这个

注意：libqimei.so 只导出 UKInstance*（出票），**没有 qimei 取值接口**，
所以 `--so` 只能验证出票通道、票长与魔数，拿不到 qimei36；qimei36 只能来自本机文件或抓包。
"""
import argparse
import base64
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

RE_Q36 = re.compile(r'(?i)\bq(?:imei)?[_-]?36["\']?\s*[:=]\s*["\']?([0-9a-f]{36})')
RE_Q16 = re.compile(r'(?i)\bq(?:imei)?[_-]?16["\']?\s*[:=]\s*["\']?([0-9a-f]{16})')
RE_BARE36 = re.compile(r'\b([0-9a-f]{36})\b')
RE_GUID = re.compile(r'(?i)(?:device[_-]?guid|client[_-]?guid|["\']?guid["\']?)\s*[:=]\s*["\']?([0-9a-f]{32})')
RE_BARE32 = re.compile(r'\b([0-9a-f]{32})\b')
RE_OPENID = re.compile(r'(?i)(?:originopenid|openid|open_id)\s*[:=&"\']+\s*([0-9A-Fa-f]{32})')


def _mask(v, keep=8):
    if not v:
        return ""
    return v[:keep] + "…" if len(v) > keep else v


def from_project(account_id=None, root=ROOT):
    from core.cfgpath import config_file
    cfg = json.load(open(config_file(root), encoding="utf-8-sig"))
    data_dir = cfg.get("data_dir") or os.path.join(root, "data")
    if not os.path.isabs(data_dir):
        data_dir = os.path.join(root, data_dir)

    out = {"source": "project", "root": root, "qimei36": "", "qimei16": "", "guid": "",
           "openid": "", "appid": "", "login_type": "", "account_id": None,
           "qimei36_from": "", "notes": []}

    # 全局 qimei36：唯一来源是 config.json 的 marvis_qimei36（2026-12-01 收敛）
    q36 = (cfg.get("marvis_qimei36") or "").strip()
    if q36:
        out["qimei36"], out["qimei36_from"] = q36, "config.json:marvis_qimei36"

    p16 = os.path.join(data_dir, "qimei16.txt")
    if os.path.exists(p16):
        v = open(p16, encoding="utf-8").read().strip()
        if len(v) == 16:
            out["qimei16"] = v

    import sqlite3
    db = os.path.join(data_dir, "marvis.db")
    if os.path.exists(db):
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        cols = [r[1] for r in conn.execute("PRAGMA table_info(accounts)")]
        # 选哪个号：与运行期 core/pool.py:current_id() 同一套规则
        # （--account > config.active_account_id > 最小 id 的 active 号）
        from core.accpick import pick as pick_account
        picked, rule = pick_account(conn, cfg, account_id)
        out["account_rule"] = rule
        if picked is not None:
            d = picked
            out["account_id"] = d.get("id")
            out["openid"] = d.get("openid") or ""
            out["guid"] = d.get("guid") or ""
            out["appid"] = str(d.get("appid") or "")
            out["login_type"] = str(d.get("login_type") or "")
            if "qimei36" in cols and (d.get("qimei36") or "").strip():
                out["qimei36"] = d["qimei36"].strip()
                out["qimei36_from"] = "accounts.qimei36(id=%s)" % d.get("id")
            if not out["qimei16"] and "qimei16" in cols and (d.get("qimei16") or "").strip():
                out["qimei16"] = d["qimei16"].strip()
        else:
            out["notes"].append("库里没有可用账号行")
        conn.close()
    else:
        out["notes"].append("没有 data/marvis.db")

    if not out["qimei36"]:
        out["notes"].append("qimei36 为空 → cap/uskey_local.available() 会返回 False，local 通道不可用")
    return out


def from_text(path):
    raw = open(path, "rb").read()
    if raw[:1] not in (b"{", b"["):  # HAR 是 JSON；其它当纯文本/二进制日志
        txt = raw.decode("utf-8", "ignore")
    else:
        txt = raw.decode("utf-8", "ignore")

    out = {"source": path, "qimei36": "", "qimei16": "", "guid": "", "openid": "",
           "q36_hits": [], "q16_hits": [], "guid_hits": [], "notes": []}

    out["q36_hits"] = sorted(set(RE_Q36.findall(txt)))
    if not out["q36_hits"]:
        out["q36_hits"] = sorted(set(RE_BARE36.findall(txt)))
    out["q16_hits"] = sorted(set(RE_Q16.findall(txt)))
    out["guid_hits"] = sorted(set(RE_GUID.findall(txt)))
    if not out["guid_hits"]:
        out["guid_hits"] = sorted(set(RE_BARE32.findall(txt)))[:10]

    for k, arr in (("qimei36", "q36_hits"), ("qimei16", "q16_hits"), ("guid", "guid_hits")):
        vals = out[arr]
        if not vals:
            out["notes"].append("%s 没命中" % k)
            continue
        # 出现次数最多的当主值（同一个 guid 常在 Ual-Access-Guid 与 X-Device-GUID 各出现一次）
        counts = {v: txt.count(v) for v in vals}
        best = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        out[k] = best[0][0]
        if len(vals) > 1:
            out["notes"].append("%s 命中 %d 个不同值，已选出现最多的（%d 次）：%s"
                                % (k, len(vals), best[0][1],
                                   ", ".join("%s×%d" % (v[:16] + "…", c) for v, c in best[:4])))

    m = RE_OPENID.search(txt)
    if m:
        out["openid"] = m.group(1)
    return out


def from_so(shim_dir, bus_info=None):
    """用 libqimei.so 出一张票：验证通道、票长、魔数。拿不到 qimei36（.so 不导出取值接口）。"""
    so = os.path.join(shim_dir, "libqimei_patched.so")
    if not os.path.exists(so):
        so = os.path.join(shim_dir, "libqimei.so")
    out = {"source": "so:" + so, "qimei36": "", "qimei16": "", "guid": "",
           "notes": ["libqimei 只导出 UKInstanceInit/GetDefault/GetUSkey/FreeUskey，没有 qimei 取值接口"]}
    if not os.path.exists(so):
        out["notes"].append("找不到 so")
        return out
    # LD_LIBRARY_PATH 必须在进程启动前生效（glibc 启动时缓存），所以走子进程
    code = "\n".join([
        "import importlib.util, json, base64",
        "spec = importlib.util.spec_from_file_location('_mk', %r)" % os.path.join(ROOT, "tools", "bionic_shim", "mint_uk.py"),
        "m = importlib.util.module_from_spec(spec)",
        "spec.loader.exec_module(m)",
        "m.LIB = %r" % so,
        "bus = %r or m.build_bus_info('')" % (bus_info or ""),
        "t = m.mint(bus, '', '')",
        "raw = base64.b64decode(t + '=' * (-len(t) % 4)) if t else b''",
        "print(json.dumps({'uskey': t, 'chars': len(t), 'bytes': len(raw), 'magic': raw[:6].hex(), 'bus_info': bus}))",
    ])
    env = dict(os.environ)
    env["LD_LIBRARY_PATH"] = shim_dir + ":" + env.get("LD_LIBRARY_PATH", "")
    try:
        import subprocess
        r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, timeout=90)
        lines = [x for x in r.stdout.decode("utf-8", "ignore").strip().splitlines() if x.startswith("{")]
        data = json.loads(lines[-1]) if lines else {}
        out.update({"uskey": data.get("uskey") or "", "uskey_chars": data.get("chars", 0),
                    "uskey_bytes": data.get("bytes", 0), "magic": data.get("magic", ""),
                    "bus_info": data.get("bus_info", "")})
        if not data.get("uskey"):
            err = r.stderr.decode("utf-8", "ignore").strip().splitlines()
            out["notes"].append("出票为空：通道没通（先看 cap/uskey.py status()）；stderr: %s"
                                % ((err[-1][:120] if err else "(空)")))
    except Exception as e:
        out["notes"].append("调 so 失败：%s: %s" % (type(e).__name__, str(e)[:100]))
    return out


def render(d, mask=False):
    m = _mask if mask else (lambda v, keep=8: v or "")
    lines = ["来源        %s" % d.get("source", ""), ""]
    lines.append("qimei36    %-40s %s" % (m(d.get("qimei36")), d.get("qimei36_from", "") or ""))
    lines.append("qimei16    %s" % m(d.get("qimei16")))
    lines.append("guid       %s" % m(d.get("guid")))
    if d.get("account_id") is not None:
        lines.append("")
        lines.append("账号       #%s  openid=%s  appid=%s  login_type=%s"
                     % (d["account_id"], m(d.get("openid")), d.get("appid") or "-", d.get("login_type") or "-"))
    elif d.get("openid"):
        lines.append("openid     %s" % m(d.get("openid")))
    if d.get("uskey"):
        lines.append("uskey      %s…  %d 字符 / %d 字节 / magic %s"
                     % (d["uskey"][:16], d["uskey_chars"], d["uskey_bytes"], d["magic"]))
    if d.get("notes"):
        lines.append("")
        for n in d["notes"]:
            lines.append("· %s" % n)
    if d.get("q36_hits"):
        lines.append("")
        lines.append("命中明细：qimei36=%d 个  qimei16=%d 个  guid=%d 个"
                     % (len(d["q36_hits"]), len(d.get("q16_hits") or []), len(d.get("guid_hits") or [])))
    # 可直接粘贴的配置片段
    if d.get("qimei36") or d.get("guid"):
        lines.append("")
        lines.append("config.json 片段：")
        lines.append(json.dumps({"marvis_qimei36": d.get("qimei36") or ""}, ensure_ascii=False, indent=2))
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="提取设备三件套 qimei36 / qimei16 / guid")
    ap.add_argument("--account", type=int, default=None, help="账号 id，默认用使用中的号")
    ap.add_argument("--har", metavar="FILE", help="从 HAR / 抓包文本 / 日志里挖")
    ap.add_argument("--so", metavar="DIR", help="用 libqimei.so 出票验证通道（目录里放 so 与 libc 等垫片）")
    ap.add_argument("--json", action="store_true", help="只输出 JSON")
    ap.add_argument("--mask", action="store_true", help="脱敏")
    a = ap.parse_args()

    if a.har:
        d = from_text(a.har)
        if a.so and not d.get("qimei36"):
            d.update({k: v for k, v in from_so(a.so).items() if k in ("uskey", "uskey_chars", "uskey_bytes", "magic")})
    elif a.so:
        d = from_so(a.so)
        p = from_project(a.account)
        for k in ("qimei36", "qimei16", "guid", "openid", "appid", "login_type", "account_id", "qimei36_from"):
            if p.get(k):
                d[k] = p[k]
        d["source"] = "so + project"
    else:
        d = from_project(a.account)

    if a.json:
        print(json.dumps(d, ensure_ascii=False, indent=2))
    else:
        print(render(d, a.mask))
    return 0


if __name__ == "__main__":
    sys.exit(main())
