# 随包的第三方二进制

`tools/qemu/` 里不是本项目代码，是从上游取的构建产物，用来在没有 aarch64 机器时也能出票。分发时请保留本文件。

| 文件 | 来源 | 版本 | 许可 |
| --- | --- | --- | --- |
| `tools/qemu/qemu-aarch64` | Alpine Linux `community/x86_64` 的 `qemu-aarch64` 包（musl 静态链接） | 9.0.2-r0 | GPL-2.0-or-later（QEMU）；内含 musl libc（MIT） |
| `tools/qemu/rootfs/lib/ld-linux-aarch64.so.1` | Debian 12 `libc6` arm64 包 | 2.36-9+deb12u14 | LGPL-2.1-or-later（glibc） |
| `tools/qemu/rootfs/lib/libc.so.6` | 同上 | 同上 | 同上 |
| `tools/qemu/rootfs/lib/libm.so.6` | 同上 | 同上 | 同上 |
| `tools/qemu/rootfs/lib/libdl.so.2` | 同上 | 同上 | 同上 |

为什么放在 `rootfs/lib/` 而不是 `rootfs/` 根下：`qemu-aarch64 -L <sysroot>` 把这个目录当成「目标系统的根」，按目标机的绝对路径去拼——ELF 的 PT_INTERP 是 `/lib/ld-linux-aarch64.so.1`，glibc 又去 `/lib`、`/usr/lib` 找库，所以文件必须落在 `<sysroot>/lib/` 下；直接放根目录 qemu 会报 `Could not open '/lib/ld-linux-aarch64.so.1'`。

为什么 rootfs 里还要放 `libm.so.6`：`tools/bionic_shim/libm.so` 是 bionic 的垫片，它自己的 `DT_NEEDED` 里写着真要 `libm.so.6`（`libc.so` 同理要 `libc.so.6`）。`qemu-aarch64 -L <sysroot>` 只在这个 sysroot 里找库、**不认宿主机的** `/lib/aarch64-linux-gnu/`，所以 x86_64 机器上少这一个文件就会报：

```
dlopen: libm.so.6: cannot open shared object file
```

`libdl.so.2` 当前这套闭包里其实没被引用（垫片 `libdl.so` 没有 `NEEDED`），放它是为了兼容别的 glibc 组合，代价 66 KB。跑 `python3 deploy/check.py` 会把垫片与 rootfs 的 `NEEDED` 走一遍，缺哪个直接点名。

对应源码：

- QEMU 9.0.2：<https://download.qemu.org/qemu-9.0.2.tar.xz>（或 <https://gitlab.com/qemu-project/qemu>，tag `v9.0.2`）
- Alpine 打包脚本：<https://gitlab.alpinelinux.org/alpine/aports/-/tree/master/community/qemu>
- glibc 2.36：<https://ftp.gnu.org/gnu/glibc/glibc-2.36.tar.xz>
- Debian 打包：<https://salsa.debian.org/glibc-team/glibc>

GPL/LGPL 要求分发二进制时能提供对应源码。上面给了官方下载地址；如果你把本项目再分发给别人，请一并保留这些链接，或按 GPL-2.0 §3 提供书面报价与源码副本。

`tools/bionic_shim/` 里的垫片是本项目自己写的桩（`shim.c` / `empty.c` / `ver.map`），随本项目许可；`libqimei_patched.so` 是从本机客户端提取并打了版本表补丁的库，**不随公开仓库分发**。
