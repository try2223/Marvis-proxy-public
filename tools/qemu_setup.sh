#!/bin/sh
# 在 x86_64 Linux 上把 qemu 出票通道装起来（装完 config.json 填 qemu_bin/qemu_rootfs 即可）。
#
#   sh tools/qemu_setup.sh check                 # 只体检，不动系统
#   sudo sh tools/qemu_setup.sh install          # 装 qemu-user-static + aarch64 sysroot
#   sh tools/qemu_setup.sh build                 # 编 aarch64 的 mint_uk（C 版；用 py 版则不需要）
#   sudo sh tools/qemu_setup.sh py                # 往 sysroot 里装 python3（Python 出票版）
#   sh tools/qemu_setup.sh verify                # 真出一张票看看
#
# 默认 sysroot 放 /opt/arm64（debootstrap minbase，约 300MB）。想换位置设 ARM64_ROOT。
set -e

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(dirname "$HERE")
SHIM=${SHIM_DIR:-$HERE/bionic_shim}
ARM64_ROOT=${ARM64_ROOT:-/opt/arm64}
EXE=$SHIM/mint_uk

say() { printf '%s\n' "$*"; }

check() {
  say "== 体检 =="
  ARCH=$(uname -m)
  say "宿主架构        $ARCH"
  [ "$ARCH" = "aarch64" ] && say "  ↳ 是 aarch64：其实不需要 qemu，local 通道直接能用；qemu 只作交叉验证"
  QBIN=$(command -v qemu-aarch64-static || command -v qemu-aarch64 || true)
  say "qemu-aarch64    ${QBIN:-（没装）}"
  say "aarch64 sysroot ${ARM64_ROOT}$([ -d "$ARM64_ROOT" ] || echo '（不存在）')"
  [ -f "$EXE" ] && say "mint_uk(C 版)   存在" || say "mint_uk(C 版)   缺失（只在 qemu_mode=exe 时需要）"
  PYBIN=$(ls "$ARM64_ROOT"/usr/bin/python3 2>/dev/null || true)
  say "rootfs python3  ${PYBIN:-（没装，py 模式用它出票）}"
  [ -f "$SHIM/_mint_qemu.py" ] && say "_mint_qemu.py   存在（py 模式脚本）" || say "_mint_qemu.py   缺失"
  [ -f "$SHIM/libqimei_patched.so" ] && say "垫片            存在" || say "垫片            缺失（先跑 sh $SHIM/build.sh $SHIM <原版 libqimei.so>）"
  grep -q '"marvis_qimei36": *"[0-9a-f]\{36\}"' "$ROOT/config.json" 2>/dev/null \
    && say "qimei36         有值（config.json，唯一存放位置）" || say "qimei36         为空（先 python3 tools/grab_device.py --write）"
}

install_all() {
  say "== 装 qemu-user-static =="
  if command -v apt-get >/dev/null 2>&1; then
    apt-get update -qq && apt-get install -y qemu-user-static
  elif command -v dnf >/dev/null 2>&1; then
    dnf install -y qemu-user-static
  else
    say "没有 apt/dnf，自己装 qemu-user-static 后重跑"; exit 1
  fi
  say "== 准备 aarch64 sysroot（$ARM64_ROOT）=="
  if [ -d "$ARM64_ROOT/lib" ] || [ -d "$ARM64_ROOT/usr/lib" ]; then
    say "已存在，跳过"; else
    if command -v debootstrap >/dev/null 2>&1; then
      debootstrap --arch=arm64 --variant=minbase bookworm "$ARM64_ROOT" http://deb.debian.org/debian
    else
      say "没 debootstrap：apt-get install -y debootstrap 后重跑"; exit 1
    fi
  fi
}

build_exe() {
  say "== 编 mint_uk =="
  if [ "$(uname -m)" = "aarch64" ]; then
    gcc -O2 -o "$EXE" "$SHIM/mint_uk.c" -ldl && say "本机直编 OK"
  elif command -v aarch64-linux-gnu-gcc >/dev/null 2>&1; then
    aarch64-linux-gnu-gcc -O2 -o "$EXE" "$SHIM/mint_uk.c" -ldl && say "交叉编译 OK"
  else
    say "缺 aarch64-linux-gnu-gcc：apt-get install -y gcc-aarch64-linux-gnu"
    say "（或者把一个已在 aarch64 机器上编好的 mint_uk 拷到 $EXE）"; exit 1
  fi
  chmod +x "$EXE"
  say "注意：so 与 mint_uk 必须放在本地盘（/opt、/root 等），FUSE 目录（/sdcard）会报 failed to map segment"
}

verify() {
  say "== 真出一张票 =="
  BUS='marvisAgentTag=main&marvisConversationID=conv_verify&marvisResponseID=resp_verify&marvisScene=agent_chat&model=deepseek-v4-pro-external&nonce=1&originOpenID=X'
  QBIN=$(command -v qemu-aarch64-static || command -v qemu-aarch64 || true)
  if [ "$(uname -m)" = "aarch64" ]; then
    ( cd "$SHIM" && LD_LIBRARY_PATH="$SHIM" "$EXE" "$BUS" )
  elif [ -n "$QBIN" ]; then
    ( cd "$SHIM" && LD_LIBRARY_PATH="$SHIM" QEMU_LD_PREFIX="$ARM64_ROOT" \
        "$QBIN" -L "$ARM64_ROOT" "$EXE" "$BUS" )
  else
    say "既不是 aarch64 也没装 qemu，没法验"; exit 1
  fi
}

py() {
  say "== 往 sysroot 装 python3（$ARM64_ROOT）=="
  [ -d "$ARM64_ROOT/usr" ] || { say "sysroot 还没建，先 install"; exit 1; }
  if [ -x "$ARM64_ROOT/usr/bin/python3" ]; then say "已装，跳过"; return; fi
  mount -t proc proc "$ARM64_ROOT/proc" 2>/dev/null || true
  chroot "$ARM64_ROOT" /bin/sh -c 'apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3'
  umount "$ARM64_ROOT/proc" 2>/dev/null || true
  say "装完：$("$ARM64_ROOT/usr/bin/python3" -V 2>&1 || echo '（本机不是 aarch64，需在 qemu 里验证）')"
}

case "${1:-check}" in
  check)   check ;;
  install) install_all ;;
  build)   build_exe ;;
  py)      py ;;
  verify)  verify ;;
  *) say "用法: sh tools/qemu_setup.sh {check|install|build|py|verify}"; exit 2 ;;
esac
