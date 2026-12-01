# -*- coding: utf-8 -*-
"""制造一个「真正全新」的环境：换设备身份 + 清空账号库 + 重启 + 出登录链接。

用法：
  python3 tools/newenv.py --qimei random        # 随机 36 位 hex（本机从未出现过的设备身份）
  python3 tools/newenv.py --qimei <36位hex>     # 指定
  python3 tools/newenv.py --list                # 只看当前身份，不动

它做的事（顺序固定，避免半新半旧）：
 1) 停服务
 2) 写 config.json 的 marvis_qimei36（唯一存放位置；不再写 data/qimei36.txt）
 3) 归档旧库 data/marvis.db* → data/archive/db-<ts>/，账号与 usage 全清
 4) 起服务，校验 /health 的 uskey.ok 为 true
 5) POST /admin/login/start 出新 guid + 授权链接
"""
import argparse, json, os, random, shutil, subprocess, sys, time, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
sys.path.insert(0, ROOT)   # 以脚本方式运行时才能 import core.*


def cfg_path():
    """配置路径统一走 core/cfgpath（尊重 MARVIS_CONFIG），不硬拼 ROOT/config.json。"""
    from core.cfgpath import config_file
    return config_file(ROOT)



def port():
    try:
        return int(json.load(open(cfg_path(), encoding="utf-8")).get("port") or 8088)
    except Exception:
        return 8088


def rnd_qimei():
    return "".join(random.choice("0123456789abcdef") for _ in range(36))


def read_qimei():
    """唯一存放位置：config.json 的 marvis_qimei36（旧 data/qimei36.txt 已废弃）。"""
    try:
        return (json.load(open(cfg_path(), encoding="utf-8")).get("marvis_qimei36") or "").strip()
    except Exception:
        return ""


def run(*cmd):
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--qimei", default="")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--keep-db", action="store_true")
    a = ap.parse_args()

    if a.list:
        print("qimei36 =", read_qimei() or "(空)")
        r = run("sh", "run.sh", "status")
        print(r.stdout.strip() or r.stderr.strip())
        return

    new36 = rnd_qimei() if a.qimei in ("", "random") else a.qimei.strip()
    if len(new36) != 36 or any(ch not in "0123456789abcdef" for ch in new36):
        print("qimei 必须是 36 位小写十六进制"); return 2

    print("[1/5] 停服务"); print(run("sh", "run.sh", "stop").stdout.strip())

    print("[2/5] 换设备身份 ->", new36)
    os.makedirs(DATA, exist_ok=True)
    # 只写 config.json 一处；顺手清掉已废弃的旧缓存，避免两个来源打脸
    stale = os.path.join(DATA, "qimei36.txt")
    if os.path.exists(stale):
        os.remove(stale)
    cfg = json.load(open(cfg_path(), encoding="utf-8"))
    cfg["marvis_qimei36"] = new36
    json.dump(cfg, open(cfg_path(), "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    if not a.keep_db:
        print("[3/5] 归档旧库")
        ts = time.strftime("%Y%m%d-%H%M%S")
        dst = os.path.join(DATA, "archive", "db-" + ts)
        os.makedirs(dst, exist_ok=True)
        for n in os.listdir(DATA):
            if n.startswith("marvis.db"):
                shutil.move(os.path.join(DATA, n), os.path.join(dst, n))
        print("      ->", dst)
    else:
        print("[3/5] 保留旧库（--keep-db）")

    print("[4/5] 起服务")
    print(run("sh", "run.sh", "start").stdout.strip())
    time.sleep(8)
    try:
        h = json.load(urllib.request.urlopen("http://127.0.0.1:%d/health" % port(), timeout=15))
        u = h.get("uskey") or {}
        print("      uskey ok=%s backend=%s channels=%s" % (u.get("ok"), u.get("backend"), u.get("channels")))
        if not u.get("ok"):
            print("      ⚠️ 出票不可用，先修 qimei/通道再登录")
    except Exception as e:
        print("      /health 读失败:", e)

    print("[5/5] 出新环境登录链接")
    req = urllib.request.Request("http://127.0.0.1:%d/admin/login/start" % port(),
                                 data=b'{"type":"QC"}', headers={"Content-Type": "application/json"}, method="POST")
    d = json.load(urllib.request.urlopen(req, timeout=15))
    print("      state =", d["state"])
    print("      guid  =", d["guid"])
    print("      url   =", d["url"])


if __name__ == "__main__":
    sys.exit(main() or 0)
