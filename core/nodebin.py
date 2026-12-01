"""找 node 可执行文件（qimei36 的 node 兜底通道用）。

原先有两个实现：`cap/autoconfig.py:find_node()` 与 `tools/qimei36_fetch.py:find_node()`。
候选列表不一样 —— autoconfig 支持通配符（nvm / 各软件的私有运行时），
qimei36_fetch 只认几个固定路径。结果是同一台 Windows 机器上，服务能走 node 兜底、
手动脚本却报「找不到 node」。这里合成一份超集，两边都改成调它。

搜索顺序（命中即返回）：
  1. 环境变量 QIMEI_NODE
  2. PATH 里的 node / node.exe
  3. 仓库自带的便携版 tools/node/node.exe、tools/node/bin/node
  4. 候选清单（可含通配符；带 * 的取排序后最大的那个，即版本最新的）
"""
import glob
import os
import shutil

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 仓库自带的便携版（tools/setup_node.py 下载到这里）
PROJECT_CANDIDATES = (
    os.path.join(ROOT, "tools", "node", "node.exe"),
    os.path.join(ROOT, "tools", "node", "bin", "node"),
)

# 标准安装 + 常见软件自带的私有运行时 + POSIX 路径。
# 很多机器上没有系统级 Node.js，但 node 会作为别的软件的私有运行时存在。
DEFAULT_HINTS = (
    # 标准安装
    r"C:\Program Files\nodejs\node.exe",
    r"%PROGRAMFILES%\nodejs\node.exe",
    r"%LOCALAPPDATA%\Programs\nodejs\node.exe",
    r"%APPDATA%\nvm\current\node.exe",
    r"%USERPROFILE%\.nvm\current\node.exe",
    # 常见软件自带的私有运行时
    r"%USERPROFILE%\.workbuddy\binaries\node\versions\*\node.exe",
    r"%LOCALAPPDATA%\Programs\Microsoft VS Code\resources\app\..\..\node.exe",
    r"%LOCALAPPDATA%\Programs\cursor\resources\app\..\..\node.exe",
    r"%PROGRAMFILES%\Microsoft VS Code\node.exe",
    r"%USERPROFILE%\scoop\apps\nodejs\current\node.exe",
    r"%PROGRAMDATA%\chocolatey\bin\node.exe",
    # POSIX
    "/usr/bin/node",
    "/usr/local/bin/node",
    "/opt/homebrew/bin/node",
    os.path.expanduser("~/.nvm/versions/node/*/bin/node"),
)


def find_node(extra_hints=()):
    """返回 node 可执行文件的绝对路径；找不到返回 ""。"""
    env = (os.environ.get("QIMEI_NODE") or "").strip()
    if env and os.path.exists(env):
        return env

    p = shutil.which("node") or shutil.which("node.exe")
    if p:
        return p

    for h in PROJECT_CANDIDATES:
        if os.path.exists(h):
            return h

    for h in tuple(extra_hints) + DEFAULT_HINTS:
        if not h:
            continue
        h = os.path.expandvars(os.path.expanduser(h))
        if "*" in h:
            hits = sorted(glob.glob(h), reverse=True)
            if hits:
                return hits[0]
        elif os.path.exists(h):
            return h
    return ""
