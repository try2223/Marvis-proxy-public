# -*- coding: utf-8 -*-
"""qemu 通道：在 x86_64 Linux 上用 qemu-user 跑一个 aarch64 出票小程序。

## 为什么需要它

`libqimei.so` 是 AArch64 的 bionic 库。aarch64 宿主机上 `local` 通道直接能加载它；
x86_64 宿主机（大多数免费云主机、PC）加载会报 ELF 类/机器不匹配，只能：
  · 用 qemu-user-static 起一个 aarch64 进程去跑（本模块）
  · 或者把出票留在 aarch64 机器上做网关

出票本身是「dlopen + 调 Java 层 native `uk()`」的纯用户态动作，不需要 Android 运行时，
所以 qemu 里只需要一份 aarch64 的 libc 与那个小程序（`tools/bionic_shim/mint_uk`）。

## 为什么必须把 qimei36 递进去（2026-12-03 修）

早期小程序调的是 SDK 封装层 `UKInstanceInit/UKInstanceGetUSkey`，设备指纹由 SDK
在进程环境里自己「猜」（qemu 里是垫片伪造的 vivo 参数），与 `config.json` 里账号的
`marvis_qimei36` 无关 → 票能出，但上游一律 `403 4100404`。
真入口是 Java 层注册的 native：

    uk(appkey, qimei36, guid, busid, bus_info)     # 顺序不能变

qimei36 由调用方给，`guid` 必须非空（空串直接返回 `-2`）。
现在 `mint_uk` 走这条入口，qimei36 从 `config.json` 的 `marvis_qimei36` 取，
出票格式与 aarch64 上 `local` 通道完全一致（332 字符 / 248 字节，魔数 `0820d50c2111`）。

## 依赖

1. `qemu-aarch64-static`（Debian/Ubuntu: `apt install qemu-user-static`）
2. aarch64 的 sysroot（提供 `ld-linux-aarch64.so.1` + `libc.so.6`）：
   `debootstrap --arch=arm64 --variant=minbase bookworm /opt/arm64 http://deb.debian.org/debian`
3. 引号里的三个资产：`libqimei_patched.so` 与四个垫片（`tools/bionic_shim/build.sh` 生成），
   以及编好的 aarch64 小程序 `mint_uk`（本机就是 aarch64，直接 gcc 编出来即可）

## 配置（config.json）

    "qemu_bin":    "qemu-aarch64-static"      # 留空 = 自动找 qemu-aarch64-static / qemu-aarch64
    "qemu_rootfs": "/opt/arm64"               # 留空 = 不给 -L（小程序静态链接时不需要）
    "qemu_exe":    ""                         # 留空 = tools/bionic_shim/mint_uk
    "qemu_timeout": 25

## 实测开销

本机（aarch64，直跑）出票 ~10–30ms；x86_64 + qemu-user 大约多 60–150ms，
但票缓存命中时不重复出票，对首字延迟的影响可以接受。
"""
import json
import os
import shutil
import subprocess
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHIM = os.path.join(ROOT, "tools", "bionic_shim")

_CACHE = {"at": 0, "probe": None}
_PROBE_TTL = 60


def _cfg(config=None):
    if config:
        return config
    for name in ("config.json",):
        p = os.path.join(ROOT, name)
        if os.path.exists(p):
            try:
                with open(p, encoding="utf-8-sig") as f:
                    return json.load(f)
            except Exception:
                return {}
    return {}


def _bin(config):
    want = (os.environ.get("MARVIS_QEMU_BIN") or config.get("qemu_bin") or "").strip()
    if want:
        return shutil.which(want) or (want if os.path.exists(want) else "")
    for n in ("qemu-aarch64-static", "qemu-aarch64", "qemu-aarch64-static.bin"):
        p = shutil.which(n)
        if p:
            return p
    return ""


def _exe(config):
    want = (os.environ.get("MARVIS_QEMU_EXE") or config.get("qemu_exe") or "").strip()
    if want:
        return want if os.path.isabs(want) else os.path.join(ROOT, want)
    for n in ("mint_uk", "mint_uk.aarch64"):
        p = os.path.join(SHIM, n)
        if os.path.exists(p):
            return p
    return ""


def _shim(config):
    """垫片目录：环境变量 > config.qemu_shim_dir > config.shim_dir > tools/bionic_shim。

    注意 so 必须放在可执行映射的本地盘上（/sdcard 这类 FUSE 目录 dlopen 会报
    `failed to map segment from shared object`），所以真跑的时候通常指向
    /root/marvis-shim 或 /opt/marvis-shim。
    """
    for v in (os.environ.get("MARVIS_QEMU_SHIM"), config.get("qemu_shim_dir"),
              config.get("shim_dir")):
        v = (v or "").strip()
        if v and os.path.isdir(v):
            return v
    return SHIM


def _mode(config):
    """py / exe / auto。py = qemu 里跑 python3 出票（不用编 C）；exe = 跑 mint_uk 小程序。"""
    v = (os.environ.get("MARVIS_QEMU_MODE") or config.get("qemu_mode") or "auto").strip().lower()
    return v if v in ("py", "exe", "auto") else "auto"


def _py(config):
    """rootfs 里的 python3。默认 <rootfs>/usr/bin/python3。"""
    v = (os.environ.get("MARVIS_QEMU_PY") or config.get("qemu_python") or "").strip()
    if v:
        return v
    rootfs = _rootfs(config)
    for rel in ("usr/bin/python3", "usr/local/bin/python3", "bin/python3"):
        if rootfs and os.path.exists(os.path.join(rootfs, rel)):
            return os.path.join(rootfs, rel)
    return ""


PY_SCRIPT_NAME = "_mint_qemu.py"


def _py_script(config):
    """出票脚本位置：先找垫片目录，再找 tools/bionic_shim（脚本常跟着代码走，未必跟着 so 走）。"""
    for d in (_shim(config), SHIM):
        p = os.path.join(d, PY_SCRIPT_NAME)
        if os.path.exists(p):
            return p
    return ""


def _rootfs(config):
    v = (os.environ.get("MARVIS_QEMU_ROOTFS") or config.get("qemu_rootfs") or "").strip()
    return v if v and os.path.isdir(v) else ""


def probe(config=None):
    """探测通道能不能用。结果缓存 60 秒（起服务时会被 /health 频繁调用）。"""
    config = _cfg(config)
    now = time.time()
    if _CACHE["probe"] and now - _CACHE["at"] < _PROBE_TTL:
        return _CACHE["probe"]

    qbin = _bin(config)
    exe = _exe(config)
    rootfs = _rootfs(config)
    shim = _shim(config)
    so = os.path.join(shim, "libqimei_patched.so")

    mode = _mode(config)
    py = _py(config)
    script = _py_script(config)
    reasons = []
    if not qbin:
        reasons.append("没找到 qemu-aarch64-static")
    if mode == "py":
        if not py:
            reasons.append("py 模式缺 rootfs 里的 python3（sh tools/qemu_setup.sh py）")
        if not script:
            reasons.append("py 模式缺 %s（tools/bionic_shim/ 下应自带）" % PY_SCRIPT_NAME)
    elif mode == "exe":
        if not exe or not os.path.exists(exe):
            reasons.append("exe 模式缺出票小程序 mint_uk（sh tools/qemu_setup.sh build）")
    else:   # auto：两样都没有才算不可用
        if not script and (not exe or not os.path.exists(exe)):
            reasons.append("py 与 exe 两套出票程序都没有（装 python3 或编 mint_uk）")
    if not os.path.exists(so):
        reasons.append("垫片目录里没有 libqimei_patched.so（跑 tools/bionic_shim/build.sh）")
    will_be_py = (mode == "py") or (mode == "auto" and py and script)
    if not will_be_py and qbin and exe and os.path.exists(exe) and not os.access(exe, os.X_OK):
        # git/压缩包经常会丢执行位（尤其仓库放在 /sdcard 这种存不住权限的文件系统上），
        # 能补就自己补，补不了才算不可用。
        try:
            os.chmod(exe, 0o755)
        except OSError:
            reasons.append("mint_uk 没有执行权限（chmod +x %s）" % exe)
    if rootfs == "":
        reasons.append("未配置 qemu_rootfs（动态链接的小程序需要 aarch64 sysroot，给 -L）")
    elif not will_be_py:
        # 只跑 mint_uk 时，rootfs 里必须有垫片依赖的那几个 glibc 库：
        # libqimei_patched.so → libm.so（垫片）→ 真要 libm.so.6；缺了就是
        # "dlopen: libm.so.6: cannot open shared object file"。
        # sysroot 用「目标机绝对路径」布局：/lib/ld-linux-aarch64.so.1 与 /lib/*.so.6
        # （qemu -L 会把 <rootfs> 当根，扁平放在 rootfs 根下它会找不到）。两种布局都认。
        def _in_rootfs(name):
            return any(os.path.exists(os.path.join(rootfs, d, name))
                       for d in ("lib", "lib/aarch64-linux-gnu", ""))
        miss = [n for n in ("libc.so.6", "libm.so.6") if not _in_rootfs(n)]
        if miss:
            reasons.append("rootfs 里缺 %s（qemu -L 只认 sysroot，不认宿主的库；"
                           "从 arm64 libc6 包里取同名文件放进 %s）" % ("、".join(miss), rootfs))

    # 动态链接的程序必须有 sysroot；py 模式同理（python3 也是动态链接的）
    need_rootfs = bool(reasons and any("rootfs" in r for r in reasons))
    eff = "py" if (mode in ("py", "auto") and py and script) else "exe"
    if mode == "auto" and not (py and script) and exe and os.path.exists(exe):
        eff = "exe"
    res = {"ok": not reasons or (len(reasons) == 1 and "rootfs" in reasons[0]),
           "mode": eff, "py": py, "script": script,
           "bin": qbin, "exe": exe, "rootfs": rootfs, "shim": shim,
           "reason": "；".join(reasons)}
    _CACHE.update({"at": now, "probe": res})
    return res


def available(config=None):
    return bool(probe(config).get("ok"))


def _qimei36(config, qimei=None):
    """出票要用的设备指纹：参数 > 环境变量 > config.json 的 marvis_qimei36。

    为什么要自己取：qemu 里跑的 libqimei 只认调用方递给它的 qimei36
    （Java 层 uk(appkey, qimei36, guid, busid, bus_info) 的第 2 个参数）。
    以前用 UKInstance* 那套封装层，指纹由 SDK 在进程环境里自己猜，
    qemu 里猜出来的永远是垫片伪造的 vivo 参数 → 上游 403 4100404。
    """
    v = (qimei or "").strip()
    if v:
        return v
    try:
        from cap import uskey_local
        return (uskey_local.qimei36(config) or "").strip()
    except Exception:
        return ((config or {}).get("marvis_qimei36") or "").strip()


def mint(bus_info, guid="", openid="", login_type="6", timeout=None, qimei=None, config=None):
    """在 qemu 里跑 mint_uk 拿票。失败返回 ""。"""
    if not bus_info:
        return ""
    config = _cfg(config)
    p = probe(config)
    if not p.get("ok"):
        return ""
    q36 = _qimei36(config, qimei)
    if not q36:
        # 没指纹就不出票：随机/自猜的指纹上游必拒（403 4100404），
        # 让它明确失败，好让 _AUTO_ORDER 继续往下试别的通道。
        return ""
    cmd = [p["bin"]]
    if p.get("rootfs"):
        cmd += ["-L", p["rootfs"]]
    if p.get("mode") == "py":
        cmd += [p["py"], p["script"], bus_info, q36, guid or ""]
    else:
        cmd += [p["exe"], bus_info, q36, guid or ""]
    env = dict(os.environ)
    # 垫片按 soname 认领需要能被 ld.so 找到；小程序里也会按 ./ 相对路径 dlopen 一遍
    env["LD_LIBRARY_PATH"] = p["shim"] + ":" + env.get("LD_LIBRARY_PATH", "")
    env["MARVIS_SHIM_DIR"] = p["shim"]
    env["MARVIS_QIMEI36"] = q36          # 小程序读 argv[2]，这里再兜一层
    env["QEMU_LD_PREFIX"] = p.get("rootfs") or env.get("QEMU_LD_PREFIX", "")
    try:
        r = subprocess.run(cmd, cwd=p["shim"], env=env, capture_output=True,
                           timeout=timeout or int(config.get("qemu_timeout") or 25))
    except Exception:
        return ""
    out = r.stdout.decode("utf-8", "ignore").strip().splitlines()
    for line in reversed(out):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            d = json.loads(line)
        except Exception:
            continue
        if d.get("ok") and d.get("uskey"):
            return d["uskey"]
        return ""
    return ""


def status(config=None):
    p = probe(config)
    return {"ok": p.get("ok", False), "mode": p.get("mode", ""), "bin": p.get("bin", ""),
            "exe": os.path.basename(p.get("exe", "") or ""),
            "py": p.get("py", ""), "rootfs": p.get("rootfs", ""), "reason": p.get("reason", "")}
