# -*- coding: utf-8 -*-
"""在 ARM 机器上验证 local 通道能不能用真指纹出票。

只打诊断信息，**不打票本体**（票里有设备指纹和签名，泄了等于把设备借给别人用）。

    MARVIS_QIMEI36=<36 位> python3 deploy/arm_uskey_probe.py
    MARVIS_QIMEI36=<36 位> GUID=<32 位 hex> python3 deploy/arm_uskey_probe.py

退出码：0 = 出票成功；2 = 拿不到真指纹；3 = 通道不可用；4 = 出票为空。
"""
import base64
import hashlib
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def main():
    import platform

    print("machine :", platform.machine())
    print("python  :", platform.python_version())
    print("shim    :", os.path.join(ROOT, "tools", "bionic_shim"))

    import cap.uskey_local as L

    q = L.qimei36({})
    print("qimei36 :", (q[:8] + "…") if q else "(空)")   # 只露前 8 位，够对上号就行
    if not q or len(q) != 36:
        print("结论    : 拿不到真指纹（设 MARVIS_QIMEI36 或 config.json 的 marvis_qimei36）")
        return 2

    ok_load = False
    try:
        ok_load = bool(L._load())
    except Exception as e:
        print("loader  : 异常 %s" % e)
    print("loader  :", "ok" if ok_load else "不可用（%s）" % L._where_looked())
    if not L.available({}):
        print("结论    : 通道不可用")
        return 3

    guid = (os.environ.get("GUID") or "00000000000000000000000000000000").strip()
    bus = "marvisAgentTag=main&marvisScene=agent_chat&nonce=armprobe"
    t = L.mint(bus, guid=guid)
    if not t:
        print("结论    : 出票为空")
        return 4

    raw = base64.b64decode(t + "=" * (-len(t) % 4))
    print("票长度  : %d 字符 / %d 字节" % (len(t), len(raw)))
    print("前缀    :", t[:6])
    print("魔数    :", raw[:6].hex())
    print("sha256  :", hashlib.sha256(t.encode()).hexdigest()[:16])
    print("结论    : 出票成功（332 字符 / 0820d50c2111 是 local 通道的正常形态）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
