# -*- coding: utf-8 -*-
"""客户端升级后，自动重新定位 beacon_wrapper.dll 里「取单例 ctx」的函数 RVA。

## 为什么需要它

`cap/uskey.py` 里有一行硬编码：

    _CTX_GETTER_RVA = 0x3E230

这个偏移是我从**当前版本**（1.60.3400.35）的 `beacon_wrapper.dll` 里反汇编挖出来的。
腾讯发新版客户端后，DLL 重新编译，这个 RVA **几乎一定会变**。变了之后
`_load_ctypes()` 会在错误地址上 `call`，轻则拿到 null 降级 node，重则进程崩溃。

本脚本的作用就是：**不用人工逆向，自动把新 RVA 找出来并写回 `cap/uskey.py`。**

## 怎么识别（模式特征）

当前版本 0x3E230 处的反汇编：

    0x18003E230  sub   rsp, 0x38
    0x18003E234  mov   ecx, dword ptr [rip + 0x322332]   ; TLS index
    0x18003E23A  mov   rax, qword ptr gs:[0x58]          ; ← 关键特征 1
    0x18003E243  mov   edx, 0x10
    0x18003E248  mov   rcx, qword ptr [rax + rcx*8]
    0x18003E24C  mov   eax, dword ptr [rdx + rcx]
    0x18003E24F  cmp   dword ptr [rip + 0x323b0b], eax  ; ← TLS 块头校验
    0x18003E255  jg    0x18003e263
    0x18003E257  lea   rax, [rip + 0x314e12]            ; ← 关键特征 2：返回单例地址
    0x18003E25E  add   rsp, 0x38
    0x18003E262  ret

归纳出的模式（**顺序固定**）：
1. 函数体内出现 `gs:[0x58]`（TLS 数组起始）；
2. 之后出现 `lea rax, [rip + X]`；
3. 紧接着 `add rsp, imm` + `ret`（函数结尾）；
4. 整个函数不超过 ~64 字节（就是个取地址的薄壳）。

脚本会在 `.text` 全段扫描满足 1→2→3 的短函数，然后**用 ctypes 实际调用验证**：
返回的指针非空、且该指针指向的内存可读、且 `[ctx+0x48]` 指向的地址落在 DLL 或
`beacon_sdk.dll` 的映射范围内 —— 三条都过才认。

## 用法

    py -3 riskcontrol\\relocate_ctx.py                 # 只探测，打印新 RVA（不改文件）
    py -3 riskcontrol\\relocate_ctx.py --apply         # 探测并写回 cap/uskey.py
    py -3 riskcontrol\\relocate_ctx.py --dll <path>    # 指定别的 DLL
    py -3 riskcontrol\\relocate_ctx.py --no-verify     # 跳过实际调用验证（纯静态）

退出码：
    0 = 找到并（如指定）已写回
    1 = 没找到
    2 = 静态找到了但实际调用验证失败（大概率是模式对上了但选错函数）
    3 = 环境问题（缺 capstone / DLL 不存在 / 非 Windows）
"""
import argparse
import ctypes
import os
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)          # 本脚本在 maintenance/ 下，往上一级才是仓库根
USKEY_PY = os.path.join(ROOT, "cap", "uskey.py")
OUT_DIR = os.path.join(HERE, "out")

# 已知正确值，用来在「找到多个候选」时做 sanity check。
# 不写死——从 cap/uskey.py 里读当前值，客户端升级后这里自动跟着走。
KNOWN_RVA = 0
KNOWN_DLL_VER = ""


def _load_known():
    """从 cap/uskey.py 读出当前的 _DEFAULT_CTX_GETTER_RVA 与 APP_VER，作为基准。

    读不到就返回 (0, "")，调用方退化成"不做 sanity check"，不影响主流程。
    """
    rva, ver = 0, ""
    try:
        with open(USKEY_PY, "r", encoding="utf-8") as f:
            src = f.read()
        m = re.search(r"^_DEFAULT_CTX_GETTER_RVA\s*=\s*(0x[0-9A-Fa-f]+|\d+)", src, re.M)
        if m:
            rva = int(m.group(1), 0)
        m2 = re.search(r"^APP_VER\s*=\s*\"([^\"]+)\"", src, re.M)
        if m2:
            ver = m2.group(1)
    except Exception:
        pass
    return rva, ver


KNOWN_RVA, KNOWN_DLL_VER = _load_known()

APP_KEY = b"0WIN06Y06DKV1IUQ"
APP_VER = b"1.60.3400.35"
MAX_FUNC_LEN = 64          # 取址薄壳不会超过这么多字节
TEXT_FLAG = 0x20000000     # IMAGE_SCN_MEM_EXECUTE


# ---------------------------------------------------------------- PE 解析

def pe_info(raw):
    """返回 dict：image_base / sections[list of (name, va, vsize, raw_ptr, raw_size, chars)]"""
    if raw[:2] != b"MZ":
        raise ValueError("不是 PE（缺 MZ）")
    lb = struct.unpack_from("<I", raw, 0x3C)[0]
    if raw[lb:lb + 4] != b"PE\0\0":
        raise ValueError("不是 PE（缺 PE\\0\\0）")
    coff = lb + 4
    nsec = struct.unpack_from("<H", raw, coff + 2)[0]
    opt_size = struct.unpack_from("<H", raw, coff + 16)[0]
    opt = coff + 20
    magic = struct.unpack_from("<H", raw, opt)[0]
    if magic == 0x20B:      # PE32+
        image_base = struct.unpack_from("<Q", raw, opt + 24)[0]
    elif magic == 0x10B:    # PE32
        image_base = struct.unpack_from("<I", raw, opt + 28)[0]
    else:
        raise ValueError("未知 OptionalHeader magic 0x%X" % magic)
    so = opt + opt_size
    secs = []
    for i in range(nsec):
        o = so + i * 40
        name = raw[o:o + 8].rstrip(b"\0").decode("ascii", "replace")
        vsize = struct.unpack_from("<I", raw, o + 8)[0]
        va = struct.unpack_from("<I", raw, o + 12)[0]
        raw_size = struct.unpack_from("<I", raw, o + 16)[0]
        raw_ptr = struct.unpack_from("<I", raw, o + 20)[0]
        chars = struct.unpack_from("<I", raw, o + 36)[0]
        secs.append((name, va, vsize, raw_ptr, raw_size, chars))
    return {"image_base": image_base, "sections": secs}


def text_section(info):
    for name, va, vsize, raw_ptr, raw_size, chars in info["sections"]:
        if (chars & TEXT_FLAG) or name == ".text":
            return va, vsize, raw_ptr, raw_size
    return None


# ---------------------------------------------------------------- 静态扫描

def scan_candidates(raw, info):
    """在 .text 里扫「取 TLS 单例地址」的薄壳函数，返回 [(rva, length, notes)]。"""
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    base = info["image_base"]
    sec = text_section(info)
    if not sec:
        return []
    va, vsize, raw_ptr, raw_size = sec
    n = min(vsize, raw_size)
    code = raw[raw_ptr:raw_ptr + n]

    # 特征 1 的原始字节：mov rax, qword ptr gs:[0x58]
    #   65 48 8B 04 25 58 00 00 00
    GS_PAT = b"\x65\x48\x8b\x04\x25\x58\x00\x00\x00"
    hits = []
    start = 0
    while True:
        i = code.find(GS_PAT, start)
        if i < 0:
            break
        start = i + 1
        # 从 i 往前退到函数开头（sub rsp, imm8 = 48 83 EC xx）
        head = None
        for back in range(0, min(40, i + 1)):
            p = i - back
            if code[p:p + 3] == b"\x48\x83\xec" and p + 3 <= i:
                head = p
                break
        if head is None:
            head = i
        # 反汇编这一段（最多 MAX_FUNC_LEN 字节）
        chunk = code[head:head + MAX_FUNC_LEN]
        insns = list(md.disasm(chunk, base + va + head))
        if not insns:
            continue
        saw_gs = False
        lea_after_gs = None
        end_rva = None
        for ins in insns:
            if "gs:[0x58]" in ins.op_str.replace(" ", ""):
                saw_gs = True
                continue
            if saw_gs and ins.mnemonic == "lea" and ins.op_str.startswith("rax,") \
                    and "rip" in ins.op_str:
                lea_after_gs = ins
                continue
            if lea_after_gs is not None and ins.mnemonic == "ret":
                end_rva = ins.address
                break
            if lea_after_gs is not None and ins.mnemonic in ("call", "jmp"):
                # 取址壳里不该有调用或跳转，放弃这条
                lea_after_gs = None
                saw_gs = False
                break
        if lea_after_gs is None or end_rva is None:
            continue
        length = end_rva - (base + va + head) + 1
        hits.append((va + head, length, lea_after_gs.op_str))
    # 去重（同一个函数可能被多次命中）
    seen = {}
    for rva, length, note in hits:
        if rva not in seen:
            seen[rva] = (rva, length, note)
    return sorted(seen.values())


# ---------------------------------------------------------------- 动态验证

def verify(rva, dll_path, native_dir):
    """真的 call 一下，确认返回的是可读指针且 [ctx+0x48] 落在已知模块里。"""
    try:
        if hasattr(os, "add_dll_directory"):
            os.add_dll_directory(native_dir.encode("utf-8", "replace"))
        dll = ctypes.WinDLL(dll_path)
        dll.beacon_init.restype = ctypes.c_int
        dll.beacon_init.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        rc = dll.beacon_init(APP_KEY, APP_VER)
        if rc != 0:
            return False, "beacon_init rc=%d" % rc
        base = ctypes.cast(dll._handle, ctypes.c_void_p).value
        getter = ctypes.CFUNCTYPE(ctypes.c_void_p)(base + rva)
        ctx = getter()
        if not ctx:
            return False, "返回 null"
        # ctx 指向的内存必须可读
        try:
            vt = ctypes.c_void_p.from_address(ctx).value
        except Exception as e:
            return False, "ctx 不可读：%r" % (e,)
        if not vt:
            return False, "ctx->vtable 为 null"
        # 模块范围检查：vtable 应该落在本 DLL 或 beacon_sdk.dll 的映射区间
        ranges = []
        for name in ("beacon_wrapper.dll", "beacon_sdk.dll"):
            p = os.path.join(native_dir, name)
            if os.path.exists(p):
                try:
                    h = ctypes.WinDLL(p)._handle
                    mod_base = ctypes.cast(h, ctypes.c_void_p).value
                    ranges.append((name, mod_base, mod_base + 0x4000000))
                except Exception:
                    pass
        if ranges:
            ok = any(lo <= vt < hi for _n, lo, hi in ranges)
            if not ok:
                return False, "vtable 0x%X 不在已知模块范围内" % vt
        # [vtable+0x48] 应该是可执行地址
        try:
            fn = ctypes.c_void_p.from_address(vt + 0x48).value
        except Exception as e:
            return False, "[vtable+0x48] 不可读：%r" % (e,)
        if not fn:
            return False, "[vtable+0x48] 为 null"
        return True, "ctx=0x%X vtable=0x%X fn_48=0x%X" % (ctx, vt, fn)
    except Exception as e:
        return False, repr(e)


# ---------------------------------------------------------------- 写回

# 只改「出厂兜底」那一行 _DEFAULT_CTX_GETTER_RVA。
# 运行时生效的 _CTX_GETTER_RVA 由 _resolve_ctx_getter_rva() 算出来，不能直接改。
RVA_RX = re.compile(r"^_DEFAULT_CTX_GETTER_RVA\s*=\s*(0x[0-9A-Fa-f]+|\d+)", re.M)
# 兼容旧版：若 _DEFAULT_ 行不存在，退回改老名字的常量
RVA_RX_LEGACY = re.compile(r"^_CTX_GETTER_RVA\s*=\s*(0x[0-9A-Fa-f]+|\d+)", re.M)


def _rx_for(src):
    """选一个能在 src 里命中的正则（新名字优先，旧名字兜底）。"""
    if RVA_RX.search(src):
        return RVA_RX
    if RVA_RX_LEGACY.search(src):
        return RVA_RX_LEGACY
    return None


def current_rva():
    try:
        src = open(USKEY_PY, "r", encoding="utf-8").read()
    except Exception:
        return None
    rx = _rx_for(src)
    if not rx:
        return None
    m = rx.search(src)
    try:
        return int(m.group(1), 0)
    except Exception:
        return None


def apply_rva(new_rva):
    src = open(USKEY_PY, "r", encoding="utf-8").read()
    rx = _rx_for(src)
    if not rx:
        return False, "cap/uskey.py 里找不到 _DEFAULT_CTX_GETTER_RVA 赋值行"
    bak = USKEY_PY + ".bak-relocate"
    if not os.path.exists(bak):
        open(bak, "w", encoding="utf-8").write(src)
    name = "_DEFAULT_CTX_GETTER_RVA" if rx is RVA_RX else "_CTX_GETTER_RVA"
    src2 = rx.sub("%s = 0x%X" % (name, new_rva), src, count=1)
    open(USKEY_PY, "w", encoding="utf-8").write(src2)
    return True, "已写回 %s = 0x%X（备份 %s）" % (name, new_rva, os.path.basename(bak))


# ---------------------------------------------------------------- main

def find_native(cli_dll):
    if cli_dll:
        return os.path.dirname(os.path.abspath(cli_dll))
    env = os.environ.get("MARVIS_NATIVE_DIR", "")
    if env and os.path.exists(os.path.join(env, "beacon_wrapper.dll")):
        return env
    for d in ["%s:" % c for c in "CDEFGH"]:
        base = os.path.join(d + os.sep, "Program Files", "Tencent", "Marvis", "Application")
        if not os.path.isdir(base):
            continue
        for ver in sorted(os.listdir(base), reverse=True):
            p = os.path.join(base, ver, "win32-native")
            if os.path.exists(os.path.join(p, "beacon_wrapper.dll")):
                return p
    return None


def main():
    ap = argparse.ArgumentParser(description="重新定位 beacon_wrapper.dll 的 ctx getter RVA")
    ap.add_argument("--dll", default="", help="beacon_wrapper.dll 路径（默认自动查找）")
    ap.add_argument("--apply", action="store_true", help="找到后写回 cap/uskey.py")
    ap.add_argument("--no-verify", action="store_true", help="跳过实际调用验证")
    ap.add_argument("--all", action="store_true", help="列出所有静态候选（调试用）")
    args = ap.parse_args()

    try:
        import capstone  # noqa: F401
    except Exception:
        print("缺 capstone：py -3 -m pip install capstone")
        return 3

    native = find_native(args.dll)
    if not native:
        print("找不到 win32-native 目录（马维斯客户端没装？）")
        return 3
    dll_path = args.dll or os.path.join(native, "beacon_wrapper.dll")
    if not os.path.exists(dll_path):
        print("DLL 不存在：%s" % dll_path)
        return 3

    ver = os.path.basename(os.path.dirname(native))
    raw = open(dll_path, "rb").read()
    print("DLL      : %s (%d B)" % (dll_path, len(raw)))
    print("版本目录 : %s" % ver)
    info = pe_info(raw)
    print("ImageBase: 0x%X" % info["image_base"])

    old = current_rva()
    print("当前 RVA : %s" % ("0x%X" % old if old is not None else "（未读到）"))
    print()

    cands = scan_candidates(raw, info)
    print("静态候选 : %d 个" % len(cands))
    if args.all:
        for rva, length, note in cands:
            print("  0x%-8X len=%-3d %s" % (rva, length, note))
    print()

    if not cands:
        print("没有扫到符合「gs:[0x58] → lea rax,[rip+X] → ret」的函数。")
        print("可能腾讯改了单例实现方式（比如用 std::call_once / __declspec(thread) 变量）。")
        print("需要人工看 beacon_get_uskey 的开头，看它怎么拿 ctx。")
        return 1

    # 优先试「当前 RVA 恰好还在候选里」的情况（说明版本没变）
    ordered = sorted(cands, key=lambda t: (t[0] != old, t[0]))

    chosen = None
    if args.no_verify:
        chosen = ordered[0]
        print("跳过验证，取第一个候选 0x%X" % chosen[0])
    else:
        for rva, length, note in ordered:
            ok, why = verify(rva, dll_path, native)
            mark = "OK  " if ok else "FAIL"
            print("  0x%-8X len=%-3d %s  %s" % (rva, length, mark, why))
            if ok:
                chosen = (rva, length, note)
                break

    print()
    if not chosen:
        print("静态候选全部未通过实际调用验证。")
        print("说明：要么模式对上了但都是别的 TLS 单例，要么真 getter 不满足这个模式。")
        return 2

    new_rva = chosen[0]
    print("命中 RVA : 0x%X" % new_rva)
    if old is not None:
        if new_rva == old:
            print("与当前硬编码值一致 —— 这个版本不需要改。")
        else:
            print("与当前硬编码值不同 —— 需要更新！")

    if args.apply:
        if old == new_rva:
            print("无需写回。")
            return 0
        ok, msg = apply_rva(new_rva)
        print(msg)
        if not ok:
            return 2
        print("提醒：cap/uskey.py 是模块级常量，改动需要重启 serve.py 才生效。")
    elif old != new_rva:
        print("（未写回。加 --apply 自动更新 cap/uskey.py）")

    try:
        os.makedirs(OUT_DIR, exist_ok=True)
        import json
        p = os.path.join(OUT_DIR, "relocate_ctx.json")
        json.dump({"dll": dll_path, "version_dir": ver, "old_rva": old,
                   "new_rva": new_rva, "candidates": [
                       {"rva": r, "len": l, "note": n} for r, l, n in cands]},
                  open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("结果已存：%s" % p)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    sys.exit(main())
