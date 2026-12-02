#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""批处理体检：*.bat / *.cmd 的行尾、编码、代码页。

为什么值得单独一个脚本：0.3.1 发布时 run.bat 是「裸 LF + UTF-8 中文」。cmd.exe
按字节偏移解析批处理，每遇到一个裸 LF 就吞掉下一行的第一个字符，于是报出一堆
'foreground'、've.pid'、'.org' 这样的碎片，最后一句是「文件名、目录名或卷标
语法不正确」。包装得再完整，用户第一步就跑不起来。

判据（前三条是硬错，第四条分情况）：
  1. 裸 LF —— cmd 不认 \\n 作行分隔符，必须全是 \\r\\n。这条几乎必然是事故。
  2. UTF-8 BOM —— cmd 会把 BOM 当命令的一部分，第一行必错。
  3. 非法 UTF-8（GBK 等）—— 编辑器代码页一换就整行崩，无法自动判断怎么解。
  4. 非 ASCII：
     · 在 rem / :: 注释行里 —— 不管（注释不参与解析，也不输出）
     · 出现在 `chcp 65001` 之前的实句 —— 错（此时控制台用的是 OEM 代码页，
       中文输出必乱码，某些字节还会被当成语法）
     · 出现在 `chcp 65001` 之后 —— 警告（能跑，但换台机器仍可能乱码，
       发布用的入口脚本建议一律改英文）

用法：
    python3 deploy/lint_bat.py            # 检查仓库根下所有 .bat/.cmd
    python3 deploy/lint_bat.py <目录>

退出码：0 没有硬错；1 有硬错（会点名文件和行号）。
"""
import os
import re
import sys

# Windows 控制台默认代码页（cp1252 / cp936）装不下中文结论，不先兜住的话
# 本脚本会在"打印提醒"时抛 UnicodeEncodeError，自己把自己判成失败。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

SKIP_DIRS = {".git", "__pycache__", "node_modules", "dist", "build",
             "backups", "data", "logs", "wire-backup", "native"}
EXTS = (".bat", ".cmd")
COMMENT = re.compile(rb"^\s*(rem\b|::|@rem\b)", re.I)
CHCP = re.compile(rb"^\s*@?\s*chcp\b[^\r\n]*65001", re.I)


def walk(root):
    for cur, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs
                         if d not in SKIP_DIRS and not d.startswith(".sync-bak"))
        for f in sorted(files):
            if f.lower().endswith(EXTS):
                yield os.path.join(cur, f)


def lint(path):
    """返回 (硬错列表, 警告列表)，每项是一条人话。"""
    errs, warns = [], []
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as e:
        return ["读不了：%s" % e], []
    if not raw:
        return errs, warns

    if raw.startswith(b"\xef\xbb\xbf"):
        errs.append("带 UTF-8 BOM —— cmd 会把 BOM 当命令的一部分，第一行必错")

    for i, b in enumerate(raw):
        if b == 0x0A and (i == 0 or raw[i - 1] != 0x0D):
            errs.append("第 %d 行是裸 LF（必须以 \\r\\n 结尾）"
                        % (raw.count(b"\n", 0, i) + 1))
            break

    try:
        raw.decode("utf-8")
    except UnicodeDecodeError as e:
        line = raw.count(b"\n", 0, e.start) + 1
        errs.append("第 %d 行不是合法 UTF-8（多半是 GBK/ANSI 存的）：%s" % (line, e.reason))

    lines = re.split(rb"\r\n|\n", raw)
    chcp_at = 0
    for idx, ln in enumerate(lines, 1):
        if CHCP.match(ln):
            chcp_at = idx
            break

    for idx, ln in enumerate(lines, 1):
        if not any(x >= 0x80 for x in ln):
            continue
        if COMMENT.match(ln):
            continue
        try:
            txt = ln.decode("utf-8").strip()[:70]
        except UnicodeDecodeError:
            txt = "<见上面的非法 UTF-8>"
        if idx > chcp_at and chcp_at:
            warns.append("第 %d 行有中文（chcp 之前已切 65001，能跑，但建议改英文）：%s"
                         % (idx, txt))
        else:
            errs.append("第 %d 行有中文但 %s —— 控制台此时不是 65001，输出必乱码：%s"
                        % (idx, "整份文件都没有 `chcp 65001`" if not chcp_at
                           else "`chcp 65001` 在第 %d 行，比它晚" % chcp_at, txt))
    return errs, warns


def main(argv):
    root = os.path.abspath(argv[1] if len(argv) > 1 else
                           os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    files = list(walk(root))
    if not files:
        print("没有找到 .bat/.cmd —— 目录是不是不对？%s" % root)
        return 1

    bad = 0
    for path in files:
        rel = os.path.relpath(path, root)
        errs, warns = lint(path)
        if errs:
            bad += 1
            print("[错] %s" % rel)
            for why in errs:
                print("       %s" % why)
        if warns:
            print("[提醒] %s" % rel)
            for why in warns[:3]:
                print("       %s" % why)
            if len(warns) > 3:
                print("       …… 另有 %d 行同类" % (len(warns) - 3))

    if bad:
        print()
        print("结论：%d / %d 个批处理文件有硬错（发布前必须修）。" % (bad, len(files)))
        print("改行尾：编辑器切成 CRLF，或")
        print("    python3 -c \"import pathlib,sys;p=pathlib.Path(sys.argv[1]);"
              "p.write_bytes(p.read_bytes().replace(b'\\r\\n',b'\\n')"
              ".replace(b'\\n',b'\\r\\n'))\" 出问题的文件.bat")
        print("改编码：存成 ASCII/UTF-8 无 BOM；中文一律换英文（发布用脚本）。")
        print("另外确认 .gitattributes 里有 `*.bat text eol=crlf`，否则检出时又变回 LF。")
        return 1

    print("结论：%d 个批处理文件没有硬错。" % len(files))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
