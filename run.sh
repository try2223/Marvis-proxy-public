#!/bin/sh
# 马维斯反代 控制脚本
#   ./run.sh start|stop|restart|status|log|fg
# 只监听 127.0.0.1，不对外网开放。
DIR=$(cd "$(dirname "$0")" && pwd)
cd "$DIR" || exit 1

SELF="$DIR/$(basename "$0")"
PIDFILE="$DIR/data/serve.pid"
LOG="$DIR/logs/serve.log"
MAXLOG=5242880          # 5MB 轮转一次，只留一个 .1

mkdir -p data/files logs

# 配置文件位置：与服务端同一条规则（MARVIS_CONFIG > <repo>/config.json）
CFGPATH=${MARVIS_CONFIG:-$DIR/config.json}
case "$CFGPATH" in
  /*) ;;
  *) CFGPATH="$DIR/$CFGPATH" ;;
esac

cfgval() {  # cfgval <key> <default>
  python3 - "$CFGPATH" "$1" "$2" <<'PY'
import json, sys
try:
    v = json.load(open(sys.argv[1], encoding="utf-8-sig")).get(sys.argv[2])
except Exception:
    v = None
print(sys.argv[3] if v in (None, "") else v)
PY
}

port() {
  if [ -n "$MARVIS_PORT" ]; then echo "$MARVIS_PORT"; return; fi
  cfgval port 8088
}

# ── 首次运行自动补齐出票路径（等价于 install.sh 回写的那几行）───────────────
# 为什么放在 run.sh：很多人是「解包 → 填 qimei36 → sh run.sh start」，
# 跳过 install.sh 之后 config.json 里 shim_dir / qemu_bin / qemu_rootfs 全是空的，
# 通道一个都探测不到，于是每句话都 503。这里只补空的键，用户填过的值一律不动。
ensure_paths() {
  if [ ! -f "$CFGPATH" ] && [ -f "$DIR/config.example.json" ]; then
    cp -f "$DIR/config.example.json" "$CFGPATH" 2>/dev/null \
      && echo "配置不存在，已用 config.example.json 初始化：$CFGPATH"
  fi
  [ -f "$CFGPATH" ] || return 0
  python3 - "$CFGPATH" "$DIR" <<'PY'
import json, os, platform, shutil, sys

cfg_path, root = sys.argv[1], sys.argv[2]
try:
    cfg = json.load(open(cfg_path, encoding="utf-8-sig"))
except Exception as exc:                       # 配置坏了就别动它，让服务端自己报错
    print("首次运行：读不了 %s（%s），跳过自动补路径" % (cfg_path, exc))
    sys.exit(0)

data = os.environ.get("MARVIS_DATA_DIR") or os.path.join(root, "data")
changed = []

shim = os.path.join(root, "tools", "bionic_shim")
if not (cfg.get("shim_dir") or "").strip() and os.path.isdir(shim):
    cfg["shim_dir"] = shim
    changed.append(("shim_dir", shim))

if platform.machine().lower() in ("x86_64", "amd64"):
    # x86_64 宿主加载不了 aarch64 的 .so，只能走 qemu：随包的静态 qemu 复制到可写盘
    rootfs = os.path.join(root, "tools", "qemu", "rootfs")
    if not (cfg.get("qemu_rootfs") or "").strip() and os.path.isdir(rootfs):
        cfg["qemu_rootfs"] = rootfs
        changed.append(("qemu_rootfs", rootfs))
    if not (cfg.get("qemu_bin") or "").strip():
        src = os.path.join(root, "tools", "qemu", "qemu-aarch64")
        dst = os.path.join(data, ".qemu", "qemu-aarch64")
        if os.path.exists(src):
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                if not os.path.exists(dst):
                    shutil.copy2(src, dst)
                os.chmod(dst, 0o755)
            except OSError as exc:
                print("首次运行：复制 qemu 到 %s 失败（%s）" % (dst, exc))
            else:
                cfg["qemu_bin"] = dst
                changed.append(("qemu_bin", dst))

if changed:
    tmp = cfg_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, cfg_path)
    for key, val in changed:
        print("首次运行：config.json 的 %s 是空的，已自动补成 %s" % (key, val))

if not (cfg.get("marvis_qimei36") or os.environ.get("MARVIS_QIMEI36") or "").strip():
    print("注意：marvis_qimei36 是空的 —— 出票会失败。"
          "填 config.json 的 marvis_qimei36（或环境变量 MARVIS_QIMEI36）后再起。")
PY
}

# ── 出票 shim 目录：不写死，自动推导 + 自举拷贝 ─────────────────────────────
# 为什么不能只用项目内目录：/sdcard 是 FUSE(fuseblk)，.so 的 PT_LOAD 段没法 mmap 进去，
# dlopen 会报 "failed to map segment from shared object"。所以必须落到一个真实文件系统上。
# 顺序：$MARVIS_SHIM_DIR > config.json 的 shim_dir > /root/marvis-shim > $HOME/.marvis-shim
SHIM_SO="libqimei_patched.so libjni_stub.so libc.so libm.so libdl.so libandroid.so"

shim_dir() {
  if [ -n "$MARVIS_SHIM_DIR" ]; then echo "$MARVIS_SHIM_DIR"; return; fi
  CFG=$(cfgval shim_dir "")
  if [ -n "$CFG" ]; then echo "$CFG"; return; fi
  if [ -w /root ] 2>/dev/null; then echo /root/marvis-shim; return; fi
  echo "${HOME:-/tmp}/.marvis-shim"
}

# 缺哪个补哪个；补完再验一遍。返回 0 = 可用。
ensure_shim() {
  D=$(shim_dir)
  SRC="$DIR/tools/bionic_shim"
  MISSING=""
  for f in $SHIM_SO; do
    [ -f "$D/$f" ] || MISSING="$MISSING $f"
  done
  if [ -n "$MISSING" ]; then
    mkdir -p "$D" 2>/dev/null
    echo "出票 shim 缺失，从 tools/bionic_shim 自举到 $D:$MISSING"
    for f in $MISSING; do
      if [ -f "$SRC/$f" ]; then
        cp -f "$SRC/$f" "$D/$f" 2>/dev/null || { echo "  ✗ 拷贝 $f 失败（目录不可写？）"; return 1; }
      else
        echo "  ✗ 源文件也不存在: $SRC/$f"; return 1
      fi
    done
    chmod 600 "$D"/*.so 2>/dev/null
  fi
  for f in $SHIM_SO; do
    [ -f "$D/$f" ] || { echo "  ✗ 自举后仍缺 $f"; return 1; }
  done
  MARVIS_SHIM_DIR="$D"
  export MARVIS_SHIM_DIR
  return 0
}

alive() {
  [ -f "$PIDFILE" ] || return 1
  PID=$(cat "$PIDFILE" 2>/dev/null)
  [ -n "$PID" ] || return 1
  kill -0 "$PID" 2>/dev/null || return 1
  # pid 可能被系统复用：必须核对命令行真的是 serve.py
  tr '\0' ' ' < "/proc/$PID/cmdline" 2>/dev/null | grep -q "serve.py"
}

rotate() {
  [ -f "$LOG" ] || return 0
  SIZE=$(wc -c < "$LOG" 2>/dev/null || echo 0)
  if [ "$SIZE" -gt "$MAXLOG" ]; then
    mv -f "$LOG" "$LOG.1"
  fi
}

wait_up() {
  P=$(port)
  i=0
  while [ $i -lt 40 ]; do
    if curl -s -m 1 "http://127.0.0.1:$P/health" >/dev/null 2>&1; then return 0; fi
    i=$((i+1)); sleep 0.5
  done
  return 1
}

case "$1" in
  start)
    if alive; then echo "已在运行 pid=$(cat "$PIDFILE")"; exit 0; fi
    ensure_paths
    if ! ensure_shim; then
      echo "出票模块不可用：对话请求会被上游 403（4100404）。"
      echo "修法：把 tools/bionic_shim/*.so 拷到一个真实文件系统目录，再 sh run.sh start"
      exit 1
    fi
    rotate
    setsid env LD_LIBRARY_PATH="$MARVIS_SHIM_DIR:$DIR/tools/bionic_shim:${LD_LIBRARY_PATH:-}" \
        nohup python3 -u serve.py >> "$LOG" 2>&1 &
    echo $! > "$PIDFILE"
    if wait_up; then
      echo "已启动 pid=$(cat "$PIDFILE")  http://127.0.0.1:$(port)  shim=$MARVIS_SHIM_DIR"
      # 设备指纹的用法提醒：这行是给人看的，不是给解析的
      _tip="提示：qimei36 可以换设备用，但同一时间只能一台在用；多台同时用会被风控（403 / 4100404）。"
      if [ -t 1 ]; then printf '\033[31m%s\033[0m\n' "$_tip"; else echo "$_tip"; fi
    else
      echo "启动失败，最后 20 行日志："
      tail -20 "$LOG"
      exit 1
    fi
    ;;
  stop)
    if ! alive; then echo "未在运行"; rm -f "$PIDFILE"; exit 0; fi
    PID=$(cat "$PIDFILE")
    kill "$PID" 2>/dev/null
    i=0
    while [ $i -lt 20 ] && kill -0 "$PID" 2>/dev/null; do i=$((i+1)); sleep 0.5; done
    kill -9 "$PID" 2>/dev/null
    rm -f "$PIDFILE"
    echo "已停止 pid=$PID"
    ;;
  restart)
    sh "$SELF" stop
    sleep 1
    sh "$SELF" start
    ;;
  status)
    if alive; then
      P=$(port)
      echo "运行中 pid=$(cat "$PIDFILE")  http://127.0.0.1:$P"
      curl -s -m 2 "http://127.0.0.1:$P/health" | python3 -m json.tool 2>/dev/null
    else
      echo "未运行"
    fi
    ;;
  log)
    tail -n "${2:-50}" "$LOG"
    ;;
  fg)
    rotate
    ensure_paths
    ensure_shim || echo "警告：出票模块不可用，对话会被 403"
    exec env LD_LIBRARY_PATH="$MARVIS_SHIM_DIR:$DIR/tools/bionic_shim:${LD_LIBRARY_PATH:-}" python3 -u serve.py
    ;;
  shim)
    ensure_paths
    D=$(shim_dir)
    echo "shim 目录: $D"
    for f in $SHIM_SO; do
      if [ -f "$D/$f" ]; then echo "  ✓ $f"; else echo "  ✗ $f（缺，start 时会自举）"; fi
    done
    echo "自举源  : $DIR/tools/bionic_shim"
    ;;
  autostart)
    # 把自启钩子写成「当前安装位置」，项目目录换了只要重跑这一条
    HOOK=/etc/profile.d/99-marvis-proxy.sh
    if [ ! -d /etc/profile.d ]; then echo "本机没有 /etc/profile.d，无法装自启钩子"; exit 1; fi
    # 钩子内容单一真相源：tools/autostart-hook.sh（@@MP@@ 是安装位置占位符）
    SRC_T="$DIR/tools/autostart-hook.sh"
    if [ ! -f "$SRC_T" ]; then echo "缺 $SRC_T，无法生成自启钩子"; exit 1; fi
    sed "s#@@MP@@#$DIR#" "$SRC_T" > "$HOOK"
    chmod 644 "$HOOK" 2>/dev/null
    echo "自启钩子已写入 $HOOK → $DIR"
    ;;
  *)
    echo "用法: $0 start|stop|restart|status|log [行数]|fg|autostart|shim"
    exit 2
    ;;
esac
