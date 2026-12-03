#!/bin/sh
# 容器 / 原生两用入口：按架构选好出票通道，把路径写进 config.json，然后前台跑 serve.py。
#
# 可用环境变量：
#   MARVIS_HOST / MARVIS_PORT        监听地址与端口（默认 0.0.0.0:8088）
#   MARVIS_DATA_DIR                  数据目录（默认 <repo>/data）
#   MARVIS_ADMIN_TOKEN               控制台管理口令（留空 = 本机免鉴权）
#   MARVIS_SHIM_DIR                  垫片目录（默认 <repo>/tools/bionic_shim）
#   MARVIS_USKEY_BACKEND             出票通道：local / qemu / phone / ctypes（默认按架构选）
#   MARVIS_QIMEI36                   本机设备指纹；写进 config.json 的 marvis_qimei36（唯一存放位置）
#   MARVIS_QEMU_ROOTFS               qemu 的 sysroot（amd64 默认 /，即镜像里装的 arm64 libc）
set -e
# 仓库根：容器里是 /app（Dockerfile 的 WORKDIR 也就是它），原生跑时按脚本位置往上两级，
# 免得在宿主机上没设 APP_DIR 就 cd 到不存在的 /app。
if [ -z "${APP_DIR:-}" ]; then
  APP_DIR=$(cd "$(dirname "$0")/../.." && pwd)
fi
cd "$APP_DIR"
export PYTHONDONTWRITEBYTECODE=1   # 导入 core.cfgpath 时别在仓库里留 __pycache__

ARCH=$(uname -m)
SHIM="${MARVIS_SHIM_DIR:-$(pwd)/tools/bionic_shim}"
export MARVIS_SHIM_DIR="$SHIM"
export MARVIS_HOST="${MARVIS_HOST:-0.0.0.0}"
export PYTHONUNBUFFERED=1

# 数据目录可能被指到卷上；logs 跟着它走（容器里 /app/logs 是别的挂载点）
DATA="${MARVIS_DATA_DIR:-$(pwd)/data}"
mkdir -p "$DATA" logs

# ── 架构 → 默认出票通道 ──────────────────────────────────────────────────
if [ -z "$MARVIS_USKEY_BACKEND" ]; then
  case "$ARCH" in
    aarch64|arm64) MARVIS_USKEY_BACKEND=local ;;
    x86_64|amd64)  MARVIS_USKEY_BACKEND=qemu ;;
    *) echo "[entrypoint] 警告：不认识的架构 $ARCH，不会自动选通道；" \
            "请显式设置 MARVIS_USKEY_BACKEND（local/qemu/phone/ctypes）。" >&2 ;;
  esac
  export MARVIS_USKEY_BACKEND
fi
if [ "$MARVIS_USKEY_BACKEND" = "qemu" ]; then
  # 优先用随包的静态 qemu 与 aarch64 libc（x86_64 上不需要装任何系统包）
  BUNDLED_QEMU="$(pwd)/tools/qemu/qemu-aarch64"
  BUNDLED_ROOTFS="$(pwd)/tools/qemu/rootfs"
  if [ -z "$MARVIS_QEMU_BIN" ] && [ -f "$BUNDLED_QEMU" ]; then
    # 只在这里放一份可执行的副本：仓库可能躺在 noexec 挂载上（如 /sdcard）
    QDIR="$DATA/.qemu"
    mkdir -p "$QDIR"
    QDST="$QDIR/qemu-aarch64"
    if [ ! -f "$QDST" ] || [ "$(wc -c < "$BUNDLED_QEMU")" != "$(wc -c < "$QDST")" ]; then
      cp -f "$BUNDLED_QEMU" "$QDST"
      chmod +x "$QDST" 2>/dev/null || true
    fi
    if [ ! -x "$QDST" ]; then
      echo "[entrypoint] 错误：$QDST 不可执行——data 目录所在文件系统不支持可执行位？" \
           "把仓库挪到普通文件系统（如 /opt）再启动。" >&2
      exit 1
    fi
    MARVIS_QEMU_BIN="$QDST"          # QDST 是绝对路径，别再加 $PWD（会拼成 /app//app/data/.qemu/...）
  fi
  if [ -z "$MARVIS_QEMU_ROOTFS" ] && [ -f "$BUNDLED_ROOTFS/lib/libc.so.6" ]; then
    MARVIS_QEMU_ROOTFS="$BUNDLED_ROOTFS"
  fi
  if [ -z "$MARVIS_QEMU_ROOTFS" ] && [ -f /lib/ld-linux-aarch64.so.1 ]; then
    MARVIS_QEMU_ROOTFS=/          # 没打包时退回系统里装的 libc6:arm64
  fi
  if [ -z "$MARVIS_QEMU_BIN" ] || [ -z "$MARVIS_QEMU_ROOTFS" ]; then
    echo "[entrypoint] 警告：qemu 通道缺 qemu_bin 或 qemu_rootfs，" \
         "出票会失败（见 deploy/README.md 的排障）。" >&2
    # 之前只报一句「缺」，容器里根本看不出是「没打包」还是「路径算错」，这里把现场摊开
    echo "    解析结果：qemu_bin=${MARVIS_QEMU_BIN:-（空）} qemu_rootfs=${MARVIS_QEMU_ROOTFS:-（空）}" >&2
    echo "    随包位置：$BUNDLED_QEMU（$([ -f "$BUNDLED_QEMU" ] && echo 有 || echo 无)）" \
         "$BUNDLED_ROOTFS/lib/libc.so.6（$([ -f "$BUNDLED_ROOTFS/lib/libc.so.6" ] && echo 有 || echo 无)）" >&2
    echo "    目录内容：$(ls -1 "$BUNDLED_ROOTFS" 2>&1 | tr '\n' ' ')" >&2
  else
    # 开机先自检一次：真跑一遍 mint_uk。x86_64 上这条链路没有别的地方能验证，
    # 与其等第一条请求 403，不如启动时就报清楚。（MARVIS_SKIP_SELFTEST=1 可跳过）
    MINT="$SHIM/mint_uk"
    if [ -f "$MINT" ] && [ ! -x "$MINT" ]; then
      # 仓库可能来自 noexec 挂载（如 /sdcard）或 git 丢了执行位：拷一份到 data 下补权限
      mkdir -p "$DATA/.qemu"
      cp -f "$MINT" "$DATA/.qemu/mint_uk"
      chmod +x "$DATA/.qemu/mint_uk" 2>/dev/null || true
      MINT="$DATA/.qemu/mint_uk"
    fi
    # 出票要带账号的 qimei36：mint_uk 走的是 uk(appkey, qimei36, guid, busid, bus_info)，
    # 没有指纹虽然还能出票（长度够、magic 对），但上游会把票判成 403 4100404。
    Q36="${MARVIS_QIMEI36:-}"
    if [ -z "$Q36" ] && [ -f config.json ]; then
      Q36=$(python3 -c 'import json;print(json.load(open("config.json")).get("marvis_qimei36") or "")' 2>/dev/null) || Q36=""
    fi
    # guid 只影响参数校验（空串会被 uk 直接拒成 -2），给全 0 即可
    if [ -z "$MARVIS_SKIP_SELFTEST" ] && [ -x "$MINT" ]; then
     if [ -z "$Q36" ]; then
      echo "[entrypoint] 警告：config.json 里没有 marvis_qimei36，跳过 qemu 自检。" \
           "没有指纹出的票上游会判 403 4100404（先跑 run.sh init 或手填 marvis_qimei36）。" >&2
     else
      # 注意 `|| true`：set -e 下命令替换失败会直接退出，连报错都来不及打
      OUT=$( cd "$SHIM" && timeout 25 "$MARVIS_QEMU_BIN" -L "$MARVIS_QEMU_ROOTFS" \
             "$MINT" 'bus_info=1' "$Q36" '00000000000000000000000000000000' 2>&1 ) || true
      case "$OUT" in
        *'"ok": true'*|*'"ok":true'*)
          echo "[entrypoint] qemu 自检通过：$(printf '%s' "$OUT" | cut -c1-80)" >&2 ;;
        *)
          echo "[entrypoint] 错误：qemu 出票自检失败。输出：" >&2
          printf '%s\n' "$OUT" | head -5 | sed 's/^/    /' >&2
          echo "    实际用了：qemu=$MARVIS_QEMU_BIN rootfs=$MARVIS_QEMU_ROOTFS" >&2
          echo "    排查：$MARVIS_QEMU_BIN 是否 x86_64 静态二进制；rootfs 是否有 ld-linux-aarch64.so.1；" \
               "或先跑 deploy/README.md 里那条单独验证命令。" >&2
          case "$OUT" in
            *'No such file or directory'*|*'not found'*)
              echo "    线索：qemu 或 mint_uk 的路径本身不存在/不可执行，先确认上面那个路径。" >&2 ;;
            *'Exec format error'*|*'cannot execute binary file'*)
              echo "    线索：内核不允许执行异构 ELF（binfmt_misc 未挂载）。" \
                   "换真机/真 VM，或用 arm64 机器走 local 通道。" >&2 ;;
            *)
              if [ -r /proc/sys/fs/binfmt_misc/status ] && [ -s /proc/sys/fs/binfmt_misc/status ]; then
                :
              else
                echo "    线索：/proc/sys/fs/binfmt_misc 没挂载，这类容器沙箱往往不允许执行异构 ELF。" >&2
              fi ;;
          esac
          exit 1 ;;
      esac
     fi
    fi
  fi
  export MARVIS_QEMU_BIN MARVIS_QEMU_ROOTFS
fi

if [ ! -f "$SHIM/libqimei_patched.so" ]; then
  echo "[entrypoint] 警告：$SHIM 里没有 libqimei_patched.so，出票会失败" >&2
fi

# ── 把环境变量落进 config.json（qemu 组与 shim_dir 只有配置文件一条路）──
python3 - <<'PY'
import json, os, sys
root = os.getcwd()
# 配置文件位置走 core/cfgpath.py 的同一条规则（支持 MARVIS_CONFIG），
# 否则设了 MARVIS_CONFIG 时会写到一份没人读的 config.json 里
sys.path.insert(0, root)
try:
    from core.cfgpath import config_file
except Exception:
    def config_file(r, cfg=None):
        return os.path.join(r, "config.json")
path = config_file(root)
cfg = {}
if os.path.exists(path):
    with open(path, encoding="utf-8-sig") as f:
        cfg = json.load(f) or {}
else:
    # 首次启动：拿 config.example.json 打底（带全部可调项，但不含任何本机指纹/路径）
    ex = os.path.join(root, "config.example.json")
    if os.path.exists(ex):
        try:
            with open(ex, encoding="utf-8-sig") as f:
                cfg = json.load(f) or {}
            print("[entrypoint] 首次启动：用 config.example.json 初始化 %s" % path)
        except Exception as e:
            print("[entrypoint] config.example.json 读不了（%s），用内置默认值" % e)
            cfg = {}
before = json.dumps(cfg, sort_keys=True)
cfg["shim_dir"] = os.environ.get("MARVIS_SHIM_DIR", "")
be = (os.environ.get("MARVIS_USKEY_BACKEND") or "").strip().lower()
if be in ("local", "qemu", "phone", "ctypes", "pure", "node"):
    cfg["uskey_backend"] = be
if be == "qemu":
    cfg["qemu_rootfs"] = os.environ.get("MARVIS_QEMU_ROOTFS", "")
    cfg["qemu_mode"] = os.environ.get("MARVIS_QEMU_MODE", "exe")
    if os.environ.get("MARVIS_QEMU_BIN"):
        cfg["qemu_bin"] = os.environ["MARVIS_QEMU_BIN"]
if os.environ.get("MARVIS_QIMEI36"):
    cfg["marvis_qimei36"] = os.environ["MARVIS_QIMEI36"]
# 只在内容真变了才写回：否则每次重启都会改 mtime、弄脏 git 工作区
if json.dumps(cfg, sort_keys=True) != before:
    try:
        # MARVIS_CONFIG 可能指到还没建的目录
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
            f.write("\n")
    except OSError as e:
        print("[entrypoint] config.json 不可写（%s）；路径靠环境变量传递" % e)
# qimei36 只存 config.json 一处（2026-12-01 收敛）。旧的 data/qimei36.txt 不再生成，
# 启动时 cap/autoconfig.py 会把残留的它迁进 config.json 并删掉。
q = (os.environ.get("MARVIS_QIMEI36") or cfg.get("marvis_qimei36") or "").strip()
if q:
    qf = os.path.join(os.environ.get("MARVIS_DATA_DIR") or os.path.join(root, "data"),
                      "qimei36.txt")
    if os.path.exists(qf):
        print("[entrypoint] 发现旧缓存 data/qimei36.txt，指纹以 config.json 为准，启动后会自动清理")
PY

echo "[entrypoint] arch=$ARCH backend=$MARVIS_USKEY_BACKEND shim=$SHIM" \
     "rootfs=${MARVIS_QEMU_ROOTFS:-}" "port=${MARVIS_PORT:-8088}" >&2

# 起来之后怎么用：三行足够，省得再去翻 README
_P=${MARVIS_PORT:-8088}
_H=${MARVIS_HOST:-0.0.0.0}
case "$_H" in
  0.0.0.0|::|"") _URL="http://127.0.0.1:$_P" ;;
  *)            _URL="http://$_H:$_P" ;;
esac
echo "[entrypoint] 控制台   $_URL/console/" >&2
echo "[entrypoint] 建 key   python3 tools/admin.py key new --note 我的客户端" >&2
echo "[entrypoint] 自检     python3 deploy/check.py" >&2

exec python3 -u serve.py
