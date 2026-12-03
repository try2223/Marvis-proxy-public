# -*- coding: utf-8 -*-
"""qemu 里用 Python 出票（不依赖 C 小程序）。

    qemu-aarch64 -L /opt/arm64 /opt/arm64/usr/bin/python3 _mint_qemu.py \
        '<bus_info>' <qimei36> [guid]

只依赖标准库 + ctypes，所以 rootfs 里装个 python3 就能跑（`sh tools/qemu_setup.sh py`）。
读 argv 或 stdin 的 bus_info，stdout 打一行 JSON：{"ok":true,"uskey":…,"chars":…,"bytes":…,"magic":…}

## 走的哪条入口（2026-12-03 改）

以前调 SDK 封装层 `UKInstanceInit/UKInstanceGetUSkey`：设备指纹由 SDK 自己猜，
qemu 里猜出来的是垫片伪造的 vivo 参数，与 config.json 里账号的 qimei36 无关，
票能出但上游一律 403 4100404。

现在与 `cap/uskey_local.py` 走同一条真入口 —— Java 层注册的 native：

    uk(appkey, qimei36, guid, busid, bus_info)      # 顺序不能变

通过 `libjni_stub.so` 造一个假 JNIEnv 去调（`make_env2()` / `call_uk()` / `get_last()`）。
`guid` 必须非空：空串会让 uk 直接返回 `-2`。
"""
import base64
import ctypes
import json
import os
import sys

APP_KEY = "0WIN06Y06DKV1IUQ"
BUSID = "marvis"
UK_FN_RVA = 0xEF454          # Java 层 uk(5×String) 在 libqimei 里的偏移
PRELOAD = ("libc.so", "libm.so", "libdl.so", "libandroid.so")


def _preload(shim):
    """按 soname 顺序把垫片用绝对路径 RTLD_GLOBAL 预先加载，让 libqimei 的 DT_NEEDED 能认领。"""
    for n in PRELOAD:
        p = os.path.join(shim, n)
        if os.path.exists(p):
            try:
                ctypes.CDLL(p, mode=ctypes.RTLD_GLOBAL)
            except Exception:
                pass


def _base_addr(needle):
    """从 /proc/self/maps 里取 .so 的加载基址（uk 是未导出符号，只能按 RVA 调）。"""
    try:
        with open("/proc/self/maps") as f:
            for line in f:
                if needle in line:
                    return int(line.split("-")[0], 16)
    except Exception:
        pass
    return 0


def _magic(t):
    try:
        raw = base64.b64decode(t + "=" * (-len(t) % 4))
        return raw[:6].hex()
    except Exception:
        return ""


USAGE = ("用法: python3 _mint_qemu.py '<bus_info>' <qimei36> [guid]   # 或 stdin 读 bus_info\n"
         "只有 aarch64 进程能跑（qemu-aarch64 -L <rootfs> <rootfs>/usr/bin/python3 ...）；"
         "在 x86_64/Windows 上直接用本机 python 跑，会在 dlopen 那步报错。")


def _qimei6(v):
    v = (v or "").strip()
    return v if len(v) == 36 else ""


def _mint(bus, q36, guid):
    here = os.path.dirname(os.path.abspath(__file__))
    shim = (os.environ.get("MARVIS_SHIM_DIR") or "").strip() or here
    _preload(shim)

    lib_path = os.path.join(shim, "libqimei_patched.so")
    if not os.path.exists(lib_path):
        lib_path = os.path.join(shim, "libqimei.so")
    stub_path = os.path.join(shim, "libjni_stub.so")
    try:
        ctypes.CDLL(lib_path, mode=ctypes.RTLD_GLOBAL)
    except Exception as e:
        return {"ok": False, "error": "dlopen libqimei: %s" % e}
    try:
        stub = ctypes.CDLL(stub_path, mode=ctypes.RTLD_GLOBAL)
    except Exception as e:
        return {"ok": False, "error": "dlopen libjni_stub: %s" % e}

    base = _base_addr("libqimei_patched.so") or _base_addr("libqimei.so")
    if not base:
        return {"ok": False, "error": "取不到 libqimei 加载基址（/proc/self/maps 里没有）"}

    P, S = ctypes.c_void_p, ctypes.c_char_p
    try:
        stub.make_env2.restype = P
        stub.call_uk.restype = P
        stub.call_uk.argtypes = [P, P] + [S] * 5
        stub.get_last.restype = S
    except AttributeError as e:
        return {"ok": False, "error": "libjni_stub 缺 make_env2/call_uk/get_last: %s" % e}

    env = stub.make_env2()
    if not env:
        return {"ok": False, "error": "make_env2 返回空"}
    # uk(appkey, qimei36, guid, busid, bus_info)
    stub.call_uk(P(base + UK_FN_RVA), P(env),
                 APP_KEY.encode(), q36.encode(), (guid or "").encode(),
                 BUSID.encode(), bus.encode())
    r = stub.get_last()
    t = r.decode() if r else ""
    if not t:
        return {"ok": False, "error": "出票为空"}
    if t == "-2":
        return {"ok": False, "error": "uk() 返回 -2：guid 为空或参数不对"}
    if not t.startswith("CCDVDC"):
        return {"ok": False, "error": "出票异常: %s" % t[:40]}
    return {"ok": True, "uskey": t, "chars": len(t),
            "bytes": len(t) * 3 // 4, "magic": _magic(t)}


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    shim = (os.environ.get("MARVIS_SHIM_DIR") or "").strip() or here

    if any(a in ("-h", "--help") for a in sys.argv[1:]):
        print(USAGE)
        return 0

    if "--selftest" in sys.argv:
        # 给「在电脑上跑没输出」用的：这一步不碰网络、不碰票，必然有输出。
        info = {"python": sys.version.split()[0], "machine": "", "platform": sys.platform,
                "shim": shim, "files": {}, "dlopen": ""}
        try:
            info["machine"] = os.uname().machine
        except Exception:
            info["machine"] = os.environ.get("PROCESSOR_ARCHITECTURE", "?")
        for n in ("libqimei_patched.so", "libqimei.so", "libc.so", "libandroid.so", "libjni_stub.so"):
            info["files"][n] = os.path.exists(os.path.join(shim, n))
        _preload(shim)
        so = os.path.join(shim, "libqimei_patched.so")
        if os.path.exists(so):
            try:
                ctypes.CDLL(so, mode=ctypes.RTLD_GLOBAL)
                info["dlopen"] = "ok"
            except Exception as e:
                info["dlopen"] = str(e)
        else:
            info["dlopen"] = "so 不在 %s" % shim
        print(json.dumps(info, ensure_ascii=False, indent=1))
        return 0

    bus = (sys.argv[1] if len(sys.argv) > 1 else "").strip()
    q36 = _qimei6(sys.argv[2] if len(sys.argv) > 2 else "")
    guid = (sys.argv[3] if len(sys.argv) > 3 else "").strip()
    if not q36:
        q36 = _qimei6(os.environ.get("MARVIS_QIMEI36"))
    if not bus:
        # 没有参数时：stdin 是管道就照老规矩读；是终端就直接报错，别把人卡在那儿等输入
        if sys.stdin.isatty():
            print(json.dumps({"ok": False, "error": "缺 bus_info（终端下不会等 stdin）", "usage": USAGE}, ensure_ascii=False))
            return 2
        bus = sys.stdin.read().strip()
    if not bus:
        print(json.dumps({"ok": False, "error": "bus_info 为空", "usage": USAGE}, ensure_ascii=False))
        return 2
    if not q36:
        print(json.dumps({"ok": False, "error": "缺 qimei36（argv[2] 或 MARVIS_QIMEI36，必须 36 位）"}, ensure_ascii=False))
        return 2

    mach = ""
    try:
        mach = os.uname().machine
    except Exception:
        pass
    if mach and mach not in ("aarch64", "arm64"):
        print(json.dumps({"ok": False, "arch": mach,
                          "error": "本进程是 %s，加载不了 aarch64 的 libqimei；要用 qemu-aarch64 起 aarch64 的 python3" % mach}))
        return 6

    d = _mint(bus.strip(), q36, guid)
    print(json.dumps(d, ensure_ascii=False))
    return 0 if d.get("ok") else 3


if __name__ == "__main__":
    sys.exit(main())
