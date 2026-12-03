#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""部署自检：把出票要用到的每个文件挨个点一遍，缺什么直接说缺什么。

用法：
    python3 deploy/check.py            # 在当前目录（仓库根）检查
    python3 deploy/check.py /opt/marvis-proxy

不装任何依赖、不改任何文件，只读。退出码：0 全好；1 有缺件。
"""
import json
import os
import platform
import subprocess
import sys
import time
import urllib.request

# Windows 控制台默认代码页（cp1252 / cp936）装不下中文，不先兜住的话
# 自检会在打印结论时抛 UnicodeEncodeError，把"全好"变成"失败"。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else
                       os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SHIM = os.path.join(ROOT, "tools", "bionic_shim")
QM = os.path.join(ROOT, "tools", "qemu")

# Windows 上这两个 ELF 根本执行不了，也不需要执行：Windows 走 ctypes 通道
# （cap/uskey_ctypes.py 读本机 Marvis 客户端的设备上下文出票），qemu 通道只在
# Linux x86_64 上被选中。所以下面凡是「真跑一次 aarch64 程序」的检查，
# Windows 必须跳过——不跳的话每次体检都会报一条假的失败，还带 exit code 1。
WIN = sys.platform.startswith("win")

# 出票必须的文件：名字 -> 说明
SHIM_FILES = [
    ("libqimei_patched.so", "打过版本表补丁的 libqimei（真正算票的）"),
    ("libjni_stub.so", "假 JNIEnv，用来调 Java 层注册的 native"),
    ("libc.so", "垫片（bionic libc 的空壳）"),
    ("libm.so", "垫片"),
    ("libdl.so", "垫片"),
    ("libandroid.so", "垫片（libqimei 依赖它）"),
]
QEMU_FILES = [
    ("qemu-aarch64", "x86_64 上跑 aarch64 小程序的 qemu（静态，musl）"),
    (os.path.join("rootfs", "lib", "ld-linux-aarch64.so.1"), "aarch64 动态加载器"),
    (os.path.join("rootfs", "lib", "libc.so.6"), "aarch64 glibc（mint_uk 与垫片都要）"),
    (os.path.join("rootfs", "lib", "libm.so.6"), "aarch64 libm（垫片 libm.so 依赖它）"),
    (os.path.join("rootfs", "lib", "libdl.so.2"), "aarch64 libdl（部分 glibc 组合会用到）"),
]

bad = 0


def mark(ok):
    return "OK  " if ok else "缺失"


def check(path, desc, need_exec=False):
    global bad
    ex = os.path.exists(path)
    if not ex:
        bad += 1
        print("  [缺失] %-46s %s" % (os.path.relpath(path, ROOT), desc))
        return False
    size = os.path.getsize(path)
    xok = (not need_exec) or os.access(path, os.X_OK)
    if not xok:
        bad += 1
        print("  [无执行位] %-42s %s（%d 字节）—— 用 sh 跑或 chmod +x" %
              (os.path.relpath(path, ROOT), desc, size))
        return False
    print("  [OK  ] %-46s %s（%d 字节）" % (os.path.relpath(path, ROOT), desc, size))
    return True


def cfg_path():
    """与服务端同一条规则：MARVIS_CONFIG（相对路径按仓库根）> <repo>/config.json。"""
    env = (os.environ.get("MARVIS_CONFIG") or "").strip()
    if env:
        return env if os.path.isabs(env) else os.path.join(ROOT, env)
    return os.path.join(ROOT, "config.json")


def cfg():
    try:
        with open(cfg_path(), encoding="utf-8-sig") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def qemu_selftest(qbin, rootfs, shim, qimei36=""):
    """在 x86_64 上真的执行一次 mint_uk。

    返回 (ok, 说明行列表)。这是「这台机器到底能不能出票」的唯一硬证据：
    文件在不在、权限对不对，都不如真跑一次来得可靠。
    ok 为 None 表示这次没条件真跑（比如没配指纹），不该算成失败。
    """
    lines = []
    prefix = ["-L", rootfs] if os.path.isdir(rootfs) else []
    exe = os.path.join(shim, "mint_uk")
    if not os.path.exists(exe):
        return None, ["  [跳过] %s 不存在，qemu 通道用不了" % exe]
    q36 = (qimei36 or os.environ.get("MARVIS_QIMEI36") or "").strip()
    if not q36:
        lines.append("实跑自检（qemu + mint_uk）—— 跳过：还没配设备指纹。")
        lines.append("         mint_uk 必须拿真指纹出票，没有指纹只能证明「进程起得来」。")
        lines.append("         → 跑 sh deploy/linux/install.sh --qimei <36位十六进制> 之后再来自检")
        return None, lines
    lines.append("实跑自检（qemu + mint_uk）—— 这一步在这台机器的内核上真的执行一次 aarch64 程序：")
    t0 = time.time()
    rc, out = None, ""
    env = dict(os.environ)
    env["MARVIS_QIMEI36"] = q36
    try:
        r = subprocess.run([qbin] + prefix + ["./mint_uk", "bus_info=1"],
                           cwd=shim, capture_output=True, text=True, timeout=60, env=env)
        rc, out = r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()
    except Exception as e:
        rc, out = -1, "%s: %s" % (type(e).__name__, e)
    ms = (time.time() - t0) * 1000
    got = _json_in(out)
    if rc == 0 and isinstance(got, dict) and got.get("ok") is True:
        lines.append("  [OK  ] 出票 %s 字符，%.0f ms" % (len(got.get("uskey") or ""), ms))
        return True, lines
    if isinstance(got, dict) and "qimei36" in str(got.get("error") or ""):
        lines.append("  [跳过] 没配指纹（%s），实跑没法做" % got.get("error"))
        lines.append("         → 先 install.sh --qimei，再来自检")
        return None, lines
    lines.append("  [失败] qemu 跑不动 mint_uk（退出码 %s，%.0f ms）" % (rc, ms))
    lines.append("         输出：%s" % (out[:200].replace("\n", " / ") or "（空——进程什么都没打印）"))
    why = _hetero_exec_hint()
    if why:
        lines.append("         线索：%s" % why)
    lines.append("         这不是本包文件不全（缺文件会在上面单列），是这台机器执行不了异构 ELF。")
    lines.append("         → 换一台真机 / 真 VM 再跑；容器沙箱里常见此限制。")
    return False, lines



def _json_in(text):
    """从输出里挑出第一个 {...} 并解析，拿不到就返回 None。"""
    i, j = text.find("{"), text.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        return json.loads(text[i:j + 1])
    except Exception:
        return None


def _hetero_exec_hint():
    """判断「本机能不能执行 aarch64 程序」，返回一句人话原因或空串。

    只做诊断用，不下结论拦人：显式调用 qemu 不需要 binfmt，但内核/沙箱
    不允许执行异构 ELF 时，qemu 也会在加载 guest 时立刻失败。
    """
    bits = []
    status = "/proc/sys/fs/binfmt_misc/status"
    try:
        with open(status) as fh:
            if not fh.read().strip():
                bits.append("binfmt_misc 未挂载")
    except OSError:
        bits.append("binfmt_misc 未挂载")
    if os.path.exists("/.dockerenv"):
        bits.append("当前进程在容器里")
    try:
        with open("/proc/1/cgroup") as fh:
            cg = fh.read()
        if "docker" in cg or "kubepods" in cg or "containerd" in cg:
            bits.append("PID 1 属于容器运行时")
    except OSError:
        pass
    if not bits:
        return ""
    return "、".join(bits) + "（这类环境往往禁止执行异构 ELF）"


def main():
    global bad
    c = cfg()
    arch = platform.machine()
    print("仓库：%s" % ROOT)
    print("架构：%s    Python：%s" % (arch, platform.python_version()))
    try:
        glibc = os.confstr("CS_GNU_LIBC_VERSION")
    except Exception:
        glibc = "未知"
    print("C 库：%s" % glibc)
    cp = cfg_path()
    print("配置：%s%s" % (cp, "（%d 键）" % len(c) if c else "（不存在，全用默认值）"))
    if os.path.abspath(cp) != os.path.join(ROOT, "config.json"):
        print("      注意：MARVIS_CONFIG 生效，服务启动时会读这份，而不是仓库根的同名文件")
    # 首次落地：没有 config.json 是正常的（install.sh / entrypoint.sh 会用 config.example.json 打底）
    if not c:
        ex = os.path.join(ROOT, "config.example.json")
        print("      首次部署：还没有 config.json，跑 install.sh 会用 %s 初始化"
              % ("config.example.json" if os.path.exists(ex) else "内置默认值"))
    else:
        sd = str(c.get("shim_dir") or "").strip()
        if sd and not os.path.isdir(sd):
            print("      注意：config.json 里的 shim_dir 指向不存在的目录（从别的机器抄来的？）：%s" % sd)
            print("            跑一次 install.sh 会按本机实际情况重写")
    print()

    print("垫片（tools/bionic_shim）—— local 通道与 qemu 通道都要：")
    for name, desc in SHIM_FILES:
        check(os.path.join(SHIM, name), desc)
    print()

    # 设备指纹：空着不会让服务起不来，但每条对话都会被上游拒
    q36 = str(c.get("marvis_qimei36") or "").strip()
    print("设备指纹（qimei36）：")
    if q36:
        print("  [OK  ] %s…（%d 位）" % (q36[:8], len(q36)))
    else:
        print("  [缺失] config.json 里 marvis_qimei36 为空 —— 服务能起，但对话会被 403")
        print("         写入：sh deploy/linux/install.sh --qimei <36位十六进制>")
    print()

    want_qemu = arch in ("x86_64", "AMD64", "amd64") and not WIN
    if WIN:
        qemu_head = "本机是 Windows，出票走 ctypes 通道，这里只核对随包文件在不在"
    elif want_qemu:
        qemu_head = "本机是 x86_64，出票必须走这里"
    else:
        qemu_head = "本机不是 x86_64，用不到"
    print("qemu（tools/qemu）—— %s：" % qemu_head)
    for name, desc in QEMU_FILES:
        # 只有本机真要跑 qemu 时才计较执行位；别的架构上这文件只是随包放着
        check(os.path.join(QM, name), desc,
              need_exec=(want_qemu and name == "qemu-aarch64"))
    print()

    # 通道解析：按 cap/uskey_local.py 的真实规则算一遍，看它最终挑中哪个目录
    print("通道解析：")
    sys.path.insert(0, ROOT)
    try:
        from cap import uskey_local
        d = uskey_local.SHIM_DIR
        print("  垫片目录解析为：%s" % d)
        for n in ("libqimei_patched.so", "libjni_stub.so"):
            p = os.path.join(d, n)
            if not os.path.exists(p):
                bad += 1
                print("  [缺失] %s —— 运行时就会报「缺少 libqimei_patched.so 或 libjni_stub.so」" % p)
        want_shim = str(c.get("shim_dir") or "").strip()
        if want_shim and os.path.abspath(want_shim) != os.path.abspath(d):
            print("  [提示] config.json 里 shim_dir=%s，实际解析到 %s —— 以解析结果为准；"
                  "想固定就把它写对或设 MARVIS_SHIM_DIR" % (want_shim, d))
        ent = c.get("uskey_backend") or os.environ.get("MARVIS_USKEY_BACKEND") or "auto"
        auto_hint = ("（自动：Windows→ctypes，aarch64→local，x86_64→qemu）" if WIN
                     else "（自动：aarch64→local，x86_64→qemu）")
        print("  uskey_backend：%s%s" % (ent, auto_hint if ent == "auto" else ""))
    except Exception as e:
        bad += 1
        print("  [失败] 导入 cap.uskey_local 出错：%s: %s" % (type(e).__name__, e))
    print()

    # 静态闭包检查：把垫片与 rootfs 的 NEEDED 走一遍，缺谁就点名谁
    print("依赖闭包（垫片 + rootfs 互相找）：")
    try:
        import subprocess as sp

        def dyn(path):
            try:
                r = sp.run(["readelf", "-d", path], capture_output=True, text=True, timeout=10)
            except Exception:
                return None, None
            if r.returncode != 0:
                return None, None
            out = r.stdout or ""
            need = [ln.split("[")[1].rstrip("]") for ln in out.splitlines() if "(NEEDED)" in ln]
            son = [ln.split("[")[1].rstrip("]") for ln in out.splitlines() if "(SONAME)" in ln]
            return need, (son[0] if son else os.path.basename(path))

        provided, missing = {}, []
        seen_any = False
        for d in (SHIM, os.path.join(QM, "rootfs"), os.path.join(QM, "rootfs", "lib")):
            if not os.path.isdir(d):
                continue
            for f in sorted(os.listdir(d)):
                path = os.path.join(d, f)
                if not (f.endswith(".so") or ".so." in f or f == "mint_uk"):
                    continue
                if not os.path.isfile(path):
                    continue
                need, soname = dyn(path)
                if need is None:
                    continue
                seen_any = True
                if soname:
                    provided[soname] = f
                for n in need:
                    if n not in provided:
                        missing.append((f, n))
        # 再走一遍：前面可能先扫到需求方、后扫到提供方
        for f, n in list(missing):
            if n in provided:
                missing.remove((f, n))
        if not seen_any:
            # 没有 readelf（Windows 默认就没有）时，一个库都读不出来。
            # 这种时候报「闭包完整」是假绿，宁可说没查。
            print("  [跳过] 找不到 readelf，读不了 ELF 的 NEEDED —— 这一项没查（Linux 上正常）")
        elif missing:
            bad += 1
            for f, n in missing:
                print("  [缺失] tools/…/%s 需要 %s，垫片和 rootfs 里都没有" % (f, n))
        else:
            print("  [OK  ] 闭包完整（%d 个库互相满足）" % len(provided))
    except Exception as e:
        print("  [跳过] 没法算（%s: %s）" % (type(e).__name__, e))
    print()

    # x86_64 上真跑一次：文件在不在、权限对不对，都不如真执行一次可靠
    if want_qemu and os.access(os.path.join(QM, "qemu-aarch64"), os.X_OK):
        okq, lines = qemu_selftest(os.path.join(QM, "qemu-aarch64"),
                                   os.path.join(QM, "rootfs"), SHIM, q36)
        for ln in lines:
            print(ln)
        if okq is False:
            bad += 1
        print()
    elif WIN:
        print("实跑自检（qemu + mint_uk）—— 跳过：Windows 上不出票走 qemu。")
        print("  要验证出票，起服务后看 /health 里的 uskey.channels.ctypes 是否为 true。")
        print()

    # 批处理：Linux 上这几行代码跑不到，但发出去的 .bat 是 Windows 用户的第一步。
    # 0.3.1 的 run.bat 是裸 LF，所有 Linux 检查全绿、用户一双击就报错 —— 这里补上。
    print("批处理（*.bat / *.cmd 的行尾与编码）：")
    lint = os.path.join(ROOT, "deploy", "lint_bat.py")
    if not os.path.exists(lint):
        print("  [跳过] 没有 deploy/lint_bat.py")
    else:
        try:
            r = subprocess.run([sys.executable, lint, ROOT],
                               capture_output=True, text=True, timeout=60)
            out = ((r.stdout or "") + (r.stderr or "")).strip()
            for ln in out.splitlines():
                print("  " + ln)
            if r.returncode != 0 and "没有找到" not in out:
                bad += 1
        except Exception as e:
            print("  [跳过] 跑不起来：%s: %s" % (type(e).__name__, e))
    print()

    # 端口：有人占着就别再起一份
    host = c.get("host") or os.environ.get("MARVIS_HOST") or "127.0.0.1"
    try:
        port = int(c.get("port") or os.environ.get("MARVIS_PORT") or 8088)
    except (TypeError, ValueError):
        port = 8088
    print("端口 %s:%d：" % (host, port))
    busy = False
    try:
        import socket
        sock = socket.socket()
        sock.settimeout(1)
        busy = sock.connect_ex(("127.0.0.1" if host in ("0.0.0.0", "::", "") else host, port)) == 0
        sock.close()
    except Exception:
        busy = False
    if not busy:
        print("  [空闲] 可以启动")
    else:
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/health" % port, timeout=2) as r:
                d = json.loads(r.read().decode())
            print("  [已在运行] pid=%s ok=%s —— 不用再启动一份" % (d.get("pid"), d.get("ok")))
        except Exception:
            print("  [被占用] 端口有人用但不是本服务的 /health，换个 MARVIS_PORT 或先停掉那个进程")
    print()

    if bad:
        print("结论：%d 处问题。文件缺就补齐（重新完整克隆/解包仓库）；"
              "qemu 跑不动是环境问题，换真机/真 VM" % bad)
        return 1
    print("结论：全部就绪。可以直接启动：%s" % (
        "run.bat bg" if WIN else "python3 -u serve.py"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
