#!/bin/sh
# 在临时测试机上补齐 tools/qemu（从官方源现下，不从手机传 8MB）
#   sh deploy/linux/setup_qemu.sh /opt/marvis-proxy
set -eu

ROOT=${1:-/opt/marvis-proxy}
QDIR="$ROOT/tools/qemu"
RS="$QDIR/rootfs"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

mkdir -p "$QDIR" "$RS"

APK_URL=https://dl-cdn.alpinelinux.org/alpine/v3.20/main/x86_64/qemu-aarch64-9.0.2-r0.apk
DEB_URL=https://deb.debian.org/debian/pool/main/g/glibc/libc6_2.36-9+deb12u14_arm64.deb

echo "== 下载 qemu-aarch64（Alpine 9.0.2-r0）"
curl -fsSL --retry 3 -o "$TMP/qemu.apk" "$APK_URL"
tar -xzf "$TMP/qemu.apk" -C "$TMP" usr/bin/qemu-aarch64 2>/dev/null \
  || tar -xzf "$TMP/qemu.apk" -C "$TMP"
BIN=$(find "$TMP" -name 'qemu-aarch64' -type f | head -1)
[ -n "$BIN" ] || { echo "!! apk 里没找到 qemu-aarch64"; exit 1; }
cp "$BIN" "$QDIR/qemu-aarch64"
chmod +x "$QDIR/qemu-aarch64"
echo "   $(ls -l "$QDIR/qemu-aarch64" | awk '{print $5" bytes"}')  $(file "$QDIR/qemu-aarch64" 2>/dev/null | cut -d: -f2-)"

echo "== 下载 Debian arm64 libc6（glibc 2.36）"
curl -fsSL --retry 3 -o "$TMP/libc6.deb" "$DEB_URL"
mkdir -p "$TMP/deb"
( cd "$TMP/deb" && ar x "$TMP/libc6.deb" )
DATA=$(find "$TMP/deb" -name 'data.tar.*' | head -1)
[ -n "$DATA" ] || { echo "!! deb 里没有 data.tar.*"; exit 1; }
tar -xf "$DATA" -C "$TMP/deb" \
  ./lib/aarch64-linux-gnu/libc.so.6 \
  ./lib/aarch64-linux-gnu/libm.so.6 \
  ./lib/aarch64-linux-gnu/libdl.so.2 \
  ./lib/ld-linux-aarch64.so.1 2>/dev/null || true

for f in libc.so.6 libm.so.6 libdl.so.2; do
  src="$TMP/deb/lib/aarch64-linux-gnu/$f"
  [ -f "$src" ] || { echo "!! 找不到 $f"; exit 1; }
  cp "$src" "$RS/$f"
  echo "   $f $(ls -l "$src" | awk '{print $5" bytes"}')"
done
cp "$TMP/deb/lib/ld-linux-aarch64.so.1" "$RS/ld-linux-aarch64.so.1"
echo "   ld-linux-aarch64.so.1 $(ls -l "$RS/ld-linux-aarch64.so.1" | awk '{print $5" bytes"}')"

echo "== 依赖闭包自检（用 arm64 的 loader 跑 mint_uk）"
SHIM="$ROOT/tools/bionic_shim"
if [ -x "$RS/ld-linux-aarch64.so.1" ]; then
  "$RS/ld-linux-aarch64.so.1" --library-path "$SHIM:$RS" "$SHIM/mint_uk" 'bus_info=1' 2>&1 | head -3 || true
fi

echo "== 完成：$QDIR"
ls -l "$QDIR" "$RS"
