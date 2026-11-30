# -*- coding: utf-8 -*-
"""qemu 里用 Python 出票（不依赖 C 小程序）。

    qemu-aarch64 -L /opt/arm64 /opt/arm64/usr/bin/python3 _mint_qemu.py  < bus_info

只依赖标准库 + ctypes，所以 rootfs 里装个 python3 就能跑（`sh tools/qemu_setup.sh py`）。
读 stdin 的 bus_info，stdout 打一行 JSON：{"ok":true,"uskey":…,"chars":…,"bytes":…,"magic":…}

为什么不用 mint_uk.py：那个把 LIB 写死在 /tmp/ukshim，且假设 shim 目录固定；
这里的路径全部从环境变量/自身位置推，方便换机器。
"""
import base64
import ctypes
import json
import os
import sys

APP_KEY = "0WIN06Y06DKV1IUQ"
APP_VER = "1.60.3400.35"
BUSID = "marvis"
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


USAGE = ("用法: python3 _mint_qemu.py '<bus_info>'        # 或从 stdin 读\n"
         "只有 aarch64 进程能跑（qemu-aarch64 -L <rootfs> <rootfs>/usr/bin/python3 ...）；"
         "在 x86_64/Windows 上直接用本机 python 跑，会在 dlopen 那步报错。")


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
        for n in ("libqimei_patched.so", "libqimei.so", "libc.so", "libandroid.so"):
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
    if not bus:
        # 没有参数时：stdin 是管道就照老规矩读；是终端就直接报错，别把人卡在那儿等输入
        if sys.stdin.isatty():
            print(json.dumps({"ok": False, "error": "缺 bus_info（终端下不会等 stdin）", "usage": USAGE}, ensure_ascii=False))
            return 2
        bus = sys.stdin.read().strip()
    if not bus:
        print(json.dumps({"ok": False, "error": "bus_info 为空", "usage": USAGE}, ensure_ascii=False))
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

    _preload(shim)   # 让 DT_NEEDED 的 soname 能认领到垫片

    so = os.path.join(shim, "libqimei_patched.so")
    if not os.path.exists(so):
        so = os.path.join(shim, "libqimei.so")
    try:
        lib = ctypes.CDLL(so, mode=ctypes.RTLD_GLOBAL)
    except Exception as e:
        print(json.dumps({"ok": False, "error": "dlopen: %s" % e}, ensure_ascii=False))
        return 3

    P, S = ctypes.c_void_p, ctypes.c_char_p
    try:
        init = lib.UKInstanceInit
        init.restype, init.argtypes = ctypes.c_int, [P, S, S]
        getd = lib.UKInstanceGetDefault
        getd.restype, getd.argtypes = P, []
        get = lib.UKInstanceGetUSkey
        get.restype, get.argtypes = S, [P, S, S, S]
    except AttributeError as e:
        print(json.dumps({"ok": False, "error": "缺 UKInstance* 符号: %s" % e}, ensure_ascii=False))
        return 4

    ctx = getd()
    init(ctypes.c_void_p(ctx), APP_KEY.encode(), APP_VER.encode())
    r = get(ctypes.c_void_p(ctx), BUSID.encode(), bus.encode(), b"")
    t = r.decode() if r else ""
    if not t:
        print(json.dumps({"ok": False, "error": "出票为空"}, ensure_ascii=False))
        return 5
    raw = base64.b64decode(t + "=" * (-len(t) % 4))
    print(json.dumps({"ok": True, "uskey": t, "chars": len(t),
                      "bytes": len(raw), "magic": raw[:6].hex()}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
