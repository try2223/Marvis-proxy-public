#!/bin/sh
# 在 glibc 主机/容器里编译垫片，并放入已打过 versym 补丁的 libqimei。
#
# 用法：sh deploy/docker/build_shims.sh /opt/marvis-shim
#
# 什么时候需要跑：仓库里自带的 tools/bionic_shim/*.so 实测能在 glibc 上直接加载，
# 容器/装机都不必重编；只有在换了 C 库/ABI、或仓库里那份缺失/损坏时才用这个脚本从源码重编。
set -e
D=${1:?用法: build_shims.sh <目标目录>}
SRC=$(cd "$(dirname "$0")/../../tools/bionic_shim" && pwd)
mkdir -p "$D"
cd "$D"
gcc -shared -fPIC -o libc.so      "$SRC/shim.c"  -Wl,--version-script="$SRC/ver.map" -Wl,-soname,libc.so
gcc -shared -fPIC -o libm.so      "$SRC/empty.c" -Wl,--version-script="$SRC/ver.map" -Wl,-soname,libm.so -Wl,--no-as-needed -l:libm.so.6
gcc -shared -fPIC -o libdl.so     "$SRC/empty.c" -Wl,--version-script="$SRC/ver.map" -Wl,-soname,libdl.so
gcc -shared -fPIC -o libandroid.so "$SRC/shim.c" -Wl,--version-script="$SRC/ver.map" -Wl,-soname,libandroid.so
cp -f "$SRC/libqimei_patched.so" "$D/libqimei_patched.so"
cp -f "$SRC/libjni_stub.so"      "$D/libjni_stub.so"
chmod 644 "$D"/*.so 2>/dev/null || true
echo "垫片已就绪：$D"
