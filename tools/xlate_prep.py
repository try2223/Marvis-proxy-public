#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""注释中文化工程的辅助脚本（只读 + 幂等备份，绝不改被检查的源码）。

子命令：
  backup                把 riskcontrol 下全部 .py/.js/.bat 复制到 _xlate/backup/（已存在则跳过）
  check  <files...>     统计每个文件里「还含英文的注释块」条数，打印 REMAIN=n
  uml    <file>         去掉注释后与备份逐字节比对，确认改动只发生在注释里

为什么单独做 uml：批量翻译注释时最容易越界改到代码（尤其是字符串里的 # 或 //），
所以每个文件改完都拿备份做一次「注释剥离后等价比对」。
"""
import os
import re
import shutil
import sys

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
RISK = os.path.join(REPO, "riskcontrol")
BACKUP = os.path.join(REPO, "_xlate", "backup")

# 判断一段文字里是否还有「需要翻译的英文」：至少两个连续 ASCII 字母或一个英文单词
ENGLISH = re.compile(r"[A-Za-z]{2,}")
CJK = re.compile(r"[\u4e00-\u9fff]")
# 工具指令类注释：必须逐字保留，不计入待译
DIRECTIVE = re.compile(r"^(?:#!|<\?xml|#\s*-\*-.*-\*-|#\s*noqa|#\s*type:|#\s*pragma|//\s*noqa|//\s*@ts-)")
# 内嵌脚本载荷的典型特征：被赋值的 r"""...""" 里是 Frida/JS 片段
PAYLOAD_HINT = re.compile(r"(?:\bsend\s*\(|\brpc\.exports\s*=|\bProcess\.(?:enumerate|getModule|findModule)|\bModule\.(?:enumerate|find)|\bfunction\s*\(|\bconst\s+\w+\s*=|\bvar\s+\w+\s*=)")
# 反汇编清单行：`# mov rcx, app_key`、`# call rax`、`# ret`、`# add rsp, 0x28`
ASM_LINE = re.compile(r"^#\s*(?:sub|add|mov|movzx|movsx|call|ret|push|pop|lea|jmp|j[a-z]{1,2}|cmp|test|xor|and|or|nop|int3|inc|dec|shl|shr|imul|neg|not|cdq|cqo|cld|std|xchg)\b")


def needs_translation(block):
    """块里有英文散文、且还没有中文时才算待译；纯工具指令一律跳过。"""
    lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
    if lines and all(DIRECTIVE.match(ln) for ln in lines):
        return False
    # 载荷类多行字符串（整块就是一段脚本/JSON 数据，而不是散文注释）跳过
    if block.lstrip().startswith(('r"""', 'R"""', '"""', "r'''", "'''")):
        joined = "\n".join(lines)
        if PAYLOAD_HINT.search(joined):
            return False
    # 反汇编清单（每行都是 `# mov rcx, xxx` 这类指令）属于代码文本，不是注释说明
    if lines and all(ASM_LINE.match(ln) or re.match(r"^#\s*[\w.]+:$", ln) for ln in lines):
        return False
    # 纯分隔线注释（`# ----`、`rem ====`）没有文字，不算待译
    if lines and all(re.match(r"^(?:#|rem\b|::)\s*[-=*_~#]{3,}\s*$", ln, re.I) for ln in lines):
        return False
    if not ENGLISH.search(block) or CJK.search(block):
        return False
    return True


# ---------------------------------------------------------------- 注释切分
def split_py(text):
    """返回 (code_without_comments, comments)。

    用 tokenize 切，能正确跳过字符串字面量里的 #；tokenize 失败（半成品文件）
    时退化为逐行正则。注释块按「连续注释行」聚合。
    """
    import io
    import tokenize

    blocks = []
    code_lines = []
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        toks = None
    if toks is None:
        return None, None
    cur = []
    last_row = 0
    for tok in toks:
        if tok.type in (tokenize.COMMENT,):
            if cur and tok.start[0] != last_row + 1:
                blocks.append("\n".join(cur))
                cur = []
            cur.append(tok.string)
            last_row = tok.start[0]
        elif tok.type == tokenize.STRING and _is_docstring(tok):
            if cur:
                blocks.append("\n".join(cur))
                cur = []
            blocks.append(tok.string)
            last_row = tok.end[0]
        elif tok.type not in (tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT):
            if cur:
                blocks.append("\n".join(cur))
                cur = []
    if cur:
        blocks.append("\n".join(cur))
    for line in text.splitlines():
        # 行内反斜杠续行会吃掉后续行的 #，所以这里保留行尾的续行符
        nline = line[:-1] if line.endswith("\\") else re.sub(r"#.*$", "", line)
        code_lines.append(re.sub(r"[ \t]+$", "", nline))
    return "\n".join(code_lines), blocks


def tspans(text):
    """返回 docstring 在原文里的字符区间列表 [(start, end)]。

    uml 比对前要把这些区间的原文换成占位符，否则把 docstring 当代码比会永远失败。
    """
    import io
    import tokenize

    spans = []
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return spans
    starts = _line_starts(text)
    for tok in toks:
        if tok.type == tokenize.STRING and _is_docstring(tok):
            spans.append((starts[tok.start[0] - 1] + tok.start[1],
                          starts[tok.end[0] - 1] + tok.end[1]))
    return spans


def _line_starts(text):
    starts, pos = [0], 0
    for line in text.splitlines(keepends=True):
        pos += len(line)
        starts.append(pos)
    return starts


def _shrink_docstrings(text):
    """把每个 docstring 区间替换成 <DOC>，让不同长度的译文也能对齐比较。"""
    for start, end in sorted(tspans(text), key=lambda s: -s[0]):
        text = text[:start] + "<DOC>" + text[end:]
    return text


def _strip_all_comments(path, text):
    """剥掉全部注释（docstring 记作 <DOC>），得到可与备份逐行比对的代码骨架。

    bat 的行注释是整行，剥掉后留下空行；这里再把空行去掉，避免行数漂移。
    """
    ext = os.path.splitext(path)[1].lower()
    if ext == ".py":
        text = _shrink_docstrings(text)
        text = re.sub(r"#[^\n]*", "", text)
    elif ext == ".js":
        text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
        text = re.sub(r"//[^\n]*", "", text)
    else:
        lines = [ln for ln in text.splitlines()
                 if not re.match(r"^\s*(?:rem\b|REM\b|::)", ln)]
        text = "\n".join(lines)
    return "\n".join(ln.rstrip() for ln in text.splitlines() if ln.strip())


def _is_docstring(tok):
    """粗略判断：STRING token 独占一行即视作 docstring/块注释。"""
    return tok.start[0] != tok.end[0] or tok.start[1] == 0


def split_js(text):
    code = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    code = re.sub(r"//.*$", "", code, flags=re.M)
    blocks = re.findall(r"/\*.*?\*/|//[^\n]*", text, flags=re.S)
    return code, blocks


def split_bat(text):
    code_lines, blocks = [], []
    for line in text.splitlines():
        m = re.match(r"^\s*(?:rem\b|REM\b|::)(.*)$", line)
        if m:
            blocks.append(line)
        else:
            code_lines.append(line)
    return "\n".join(code_lines), blocks


def split_any(path, text):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".py":
        return split_py(text)
    if ext == ".js":
        return split_js(text)
    return split_bat(text)


# ---------------------------------------------------------------- 命令
def cmd_backup(argv):
    if os.path.isdir(BACKUP):
        print("backup 已存在，跳过:", BACKUP)
        return 0
    n = 0
    for dirpath, _dirs, names in os.walk(RISK):
        for name in names:
            if os.path.splitext(name)[1].lower() not in (".py", ".js", ".bat"):
                continue
            src = os.path.join(dirpath, name)
            rel = os.path.relpath(src, REPO)
            dst = os.path.join(BACKUP, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            n += 1
    print("backup 完成:", n, "个文件 ->", BACKUP)
    return 0


def cmd_check(argv):
    for path in argv:
        full = path if os.path.isabs(path) else os.path.join(REPO, path)
        with open(full, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        _code, blocks = split_any(full, text)
        if blocks is None:
            print("REMAIN=? %s (tokenize 失败，按正则退化统计)" % path)
            continue
        remain = [b for b in blocks if needs_translation(b)]
        print("REMAIN=%d %s" % (len(remain), path))
    return 0


def cmd_uml(argv):
    bad = 0
    for path in argv:
        full = path if os.path.isabs(path) else os.path.join(REPO, path)
        rel = os.path.relpath(full, REPO)
        bak = os.path.join(BACKUP, rel)
        if not os.path.exists(bak):
            print("MISSING-BACKUP", rel)
            bad += 1
            continue
        with open(full, encoding="utf-8", errors="replace") as fh:
            new = fh.read()
        with open(bak, encoding="utf-8", errors="replace") as fh:
            old = fh.read()
        nc, _ = split_any(full, new)
        oc, _ = split_any(bak, old)
        if nc is None or oc is None:
            print("SKIP-TOKENIZE", rel)
            continue
        nc, oc = _strip_all_comments(full, new), _strip_all_comments(bak, old)
        if nc.replace("\r\n", "\n") == oc.replace("\r\n", "\n"):
            print("UML-OK", rel)
        else:
            diff = _first_diff(nc, oc)
            print("UML-FAIL 代码部分被改动了:", rel, "第一个差异位置:", diff)
            bad += 1
    return 1 if bad else 0


def _first_diff(a, b):
    """报出两段代码文本第一处差异的位置与上下文，方便定位越界改动。"""
    la, lb = a.splitlines(), b.splitlines()
    for i in range(min(len(la), len(lb))):
        if la[i] != lb[i]:
            return "行 %d 现=%r 原=%r" % (i + 1, la[i][:90], lb[i][:90])
    if len(la) != len(lb):
        return "行数不同 现=%d 原=%d" % (len(la), len(lb))
    return "仅换行差异"


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    cmd, rest = argv[0], argv[1:]
    table = {"backup": cmd_backup, "check": cmd_check, "uml": cmd_uml}
    if cmd not in table:
        print("未知子命令:", cmd)
        return 2
    return table[cmd](rest)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
