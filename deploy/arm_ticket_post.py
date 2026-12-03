# -*- coding: utf-8 -*-
"""在 ARM 上出一张真票，然后把它 POST 回自己的服务器（不落日志、不落 artifact）。

配合 `.github/workflows/arm-uskey.yml` 用：

    BUS=<bus_info> HOOK_URL=https://… HOOK_TOKEN=<token> \
    MARVIS_QIMEI36=<36 位> python3 deploy/arm_ticket_post.py

票只在内存里过一手，日志里只有长度和 sha256 前 16 位。
"""
import hashlib
import json
import os
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def main():
    bus = (os.environ.get("BUS") or "").strip()
    hook = (os.environ.get("HOOK_URL") or "").strip()
    token = (os.environ.get("HOOK_TOKEN") or "").strip()
    # guid 空串会让 SDK 返回一个 2 字符的怪结果，必须是个 32 位 hex
    guid = (os.environ.get("GUID") or "").strip() or ("0" * 32)
    if not bus or not hook or not token:
        print("缺 BUS / HOOK_URL / HOOK_TOKEN")
        return 2

    import cap.uskey_local as L

    q = L.qimei36({})
    if not q:
        print("拿不到真指纹")
        return 3
    t = L.mint(bus, guid=guid)
    if not t or len(t) < 100:
        print("出票为空或异常短（%d 字符），不往外发" % len(t))
        return 4
    print("出票 ok：%d 字符，sha256 %s" % (len(t), hashlib.sha256(t.encode()).hexdigest()[:16]))

    body = json.dumps({"bus": bus, "ticket": t, "qimei36": q}).encode()
    req = urllib.request.Request(hook, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            print("回传:", r.status, r.read(200).decode("utf-8", "replace"))
    except Exception as e:
        print("回传失败:", e)
        return 5
    return 0


if __name__ == "__main__":
    sys.exit(main())
