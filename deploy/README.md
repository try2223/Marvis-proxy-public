# 部署：Linux 与 Docker

三条路，挑一条。共同前提只有一个：**本机设备指纹（qimei36）** —— 36 位十六进制，来自你自己的客户端，填一次即可。

```sh
MARVIS_QIMEI36=0123456789abcdef0123456789abcdef   # 换成你自己的值
```

不填也能起服务、能开控制台，只是每条对话都会被上游拒绝（`403 / 4100404`）。`deploy/check.py` 会把这一项列成 `[缺失]`。

> ⚠️ **风控提示（部署前先读）**
> - **一个 `qimei36` 只部署一台机器**。同一个指纹在两台机器上同时跑，两边都会被拒（`403 / 4100404`）——这不是配额问题，是身份冲突。
> - 换机器要连着换三样：指纹、登录态（账号必须在新机器上重新登录）、出口 IP 不要与其它的冲突。
> - 机房 / 容器 / 共享出口 IP 比家宽更容易被拦；同一出口后面只放一份部署。
> - 看到 `403 / 4100404` 立刻停手，别循环重试：实测继续打会让池内暂停更久，还会连带同号其它设备。
> - 本项目只做协议转换，不提供绕过风控的手段，也不保证账号可用性。

---

## 先看这个：哪些验过，哪些没验过

| 平台 / 方式 | 出票通道 | 状态 |
| --- | --- | --- |
| Linux **aarch64** 原生 | `local`（仓库自带垫片） | 端到端跑通：出票 → `/health` → 真对话 200 |
| Linux **x86_64** 原生 | `qemu`（随包静态 qemu + aarch64 glibc） | 端到端跑通（CI 在真 x86_64 VM 上跑，票据 268 字符） |
| Linux **aarch64** + Docker | `local` | 跑通（CI：镜像构建 → 容器 → `backend=local`） |
| Linux **x86_64** + Docker | `qemu` | 跑通（CI：同上，`backend=qemu` + 日志含 `qemu 自检通过`） |
| Android arm64（termux 类环境） | `local` | 跑通 |
| Windows x86_64 | `ctypes` | 需先装官方客户端（借用它的 `beacon_wrapper.dll`） |
| **macOS** | — | 没有可用出票库，跑不起来对话 |
| **32 位 ARM（armhf）** | — | 不支持：仓库里的垫片是 `ELF64/AArch64` |

“跑通”= `/health` 的 `uskey.backend` 是预期通道、`uskey.ok` 为 true，且 `mint_uk` 能出一张真票据；x86_64 的容器链路另有 `[entrypoint] qemu 自检通过` 一行。

**唯一的环境硬要求**：x86_64 机器要允许执行异构 ELF（真机、云主机、KVM/VMware 都行；限制 `personality`、没挂 `binfmt_misc` 的容器沙箱不行）。判据与处置见「排障」。

---

## 环境变量（三条路通用）

| 变量 | 默认 | 作用 |
| --- | --- | --- |
| `MARVIS_QIMEI36` | 无 | 本机设备指纹。唯一存放位置是 `config.json` 的 `marvis_qimei36`；这个变量只是启动时覆盖/播种一次 |
| `MARVIS_CONFIG` | `<repo>/config.json` | 配置文件路径。相对路径按仓库根解析。设了它以后，服务、`run.sh`、`install.sh`、入口脚本读写的都是这一份 |
| `MARVIS_DATA_DIR` | `<repo>/data` | 数据目录（sqlite、生图产物、pid 文件）。入口脚本的 `data/.qemu` 也跟着它走 |
| `MARVIS_SHIM_DIR` | 自动探测 | 垫片目录。顺序：配置里的 `shim_dir` → 本变量 → `/root/marvis-shim` → `~/.marvis-shim` → `<repo>/tools/bionic_shim` |
| `MARVIS_USKEY_BACKEND` | 按架构 | `local` / `qemu` / `phone` / `ctypes`。留空时 aarch64→`local`、x86_64→`qemu` |
| `MARVIS_HOST` / `MARVIS_PORT` | `0.0.0.0` / `8088` | 监听地址与端口（容器里默认全网卡，原生默认 `127.0.0.1`） |
| `MARVIS_ADMIN_TOKEN` | 空 | 控制台管理口令。留空 = 仅本机可用（服务只监听回环时） |
| `MARVIS_QEMU_BIN` / `MARVIS_QEMU_ROOTFS` | 随包 | 只在 `qemu` 通道用；填了就跳过随包文件 |
| `MARVIS_SKIP_SELFTEST` | 空 | 设 1 跳过启动时的 qemu 出票自检（不建议） |

---

## 一、Docker

```sh
# 在仓库根目录。data/ 与 logs/ 会被容器里的 marvis 用户（uid 10001）写入：
sudo mkdir -p data logs && sudo chown -R 10001:10001 data logs
docker compose -f deploy/docker/docker-compose.yml up -d --build
curl -s http://127.0.0.1:8088/health
```

想用自己的 uid（避免 chown）：`MARVIS_UID=$(id -u) MARVIS_GID=$(id -g) docker compose -f deploy/docker/docker-compose.yml up -d`。

镜像里**不带 `config.json`**（`.dockerignore` 排除了，免得把指纹和口令打进层里）：容器启动时按 `config.example.json` 打底、再用环境变量覆盖。要自定义，就把宿主那份显式挂进去：`-v $PWD/config.json:/app/config.json`。

控制台：<http://127.0.0.1:8088/console/>（端口只发布到宿主的 127.0.0.1）。

镜像按**构建机的架构**出，两条都**不需要** apt 装 qemu、不需要 root：

| 宿主机 | 通道 | 说明 |
| --- | --- | --- |
| arm64（Apple Silicon、鲲鹏、飞腾） | `local` | 直接加载 `tools/bionic_shim` 里的 aarch64 垫片，原生速度 |
| x86_64 / amd64（Intel、AMD、海光、兆芯） | `qemu` | 随包静态 qemu（5.4 MB，musl，无动态依赖）+ 随包 aarch64 glibc；每票多 60–150 ms |

首次启动带上指纹：

```sh
sudo mkdir -p data logs && sudo chown -R 10001:10001 data logs
MARVIS_QIMEI36=你的指纹 docker compose -f deploy/docker/docker-compose.yml up -d --build
```

x86_64 容器启动时先跑一次出票自检（`[entrypoint] qemu 自检通过`），失败就直接退出并打印原因，不等你发第一条请求。想跳过：`-e MARVIS_SKIP_SELFTEST=1`。

---

## 二、原生 Linux

```sh
# 0) 打一个干净包（可选；也可以直接 tar 整个仓库，但别带 data/ logs/ config.json）
sh deploy/linux/make_tarball.sh                 # 产物在 dist/，含大小与 sha256

# 1) 解包 → 体检 → 装
tar -xzf marvis-proxy-0.3.3.tar.gz && cd marvis-proxy-0.3.3
sudo sh install.sh --check                      # 只体检，不改任何文件
sudo sh install.sh --systemd --qimei <36位十六进制>

# 2) 看健康
curl -s http://127.0.0.1:8088/health | head -c 200
# 关心 uskey.backend（local / qemu）与 uskey.ok（true）
```

根目录的 `install.sh` 就是 `deploy/linux/install.sh` 的转发，少打几个字。

`install.sh` 会做四件事：

1. 检查 Python ≥ 3.8（**没有其它第三方依赖**，全部是标准库）；
2. 没有 `config.json` 时用 `config.example.json` 打底（示例里不带任何指纹与路径）；
3. aarch64 用仓库垫片；x86_64 用随包静态 qemu（`tools/qemu/` 含 `qemu-aarch64` 与 `rootfs/lib/` 下四个 aarch64 glibc）；随包缺失时才回退 `apt install qemu-user-static + libc6:arm64`；
4. 把 `shim_dir` / `uskey_backend`（必要时 `qemu_*`）与 `--qimei` 写进 `config.json`。

不想装成服务、只想前台跑起来的话，`sh run.sh start` 就够了——它首次运行会自己补
`shim_dir` / `qemu_bin` / `qemu_rootfs`（x86_64 上顺手把随包 qemu 复制到 `data/.qemu/`），
所以也可以只填 `marvis_qimei36` 就直接 `sh run.sh start`；已经填过值的键不会被覆盖。

装成开机自启（按真实路径改写 unit、启动并等 `/health`，顺带装 `/etc/logrotate.d/marvis-proxy`）：

```sh
sudo sh deploy/linux/install.sh --systemd --qimei <36位>            # 默认以 root 运行
sudo sh deploy/linux/install.sh --systemd --user marvis --qimei …   # 降权：专用用户（会自动 chown data/logs）
sudo sh deploy/linux/install.sh --uninstall                         # 停服务、删单元；data/logs 保留
```

手工装：

```sh
sudo cp -r . /opt/marvis-proxy
sudo cp deploy/linux/marvis-proxy.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now marvis-proxy
journalctl -u marvis-proxy -f
```

不想用随包 qemu（比如想省 8 MB，或想用系统自带的）：随包目录删掉，然后
`sh deploy/linux/setup_qemu.sh`（从 Alpine / Debian 官方源现下同名文件），或直接
`apt install qemu-user-static && dpkg --add-architecture arm64 && apt install libc6:arm64`。

---

## 三、排障

**`/health` 里 `uskey.ok` 为 false、channels 全 false？**
先看 `config.json` 的 `marvis_qimei36` 有没有值（唯一存放位置；`data/qimei36.txt` 自 2026-12-01 起废弃，残留会在启动时自动迁进 config 并删除）。空就填 36 位十六进制，或临时设 `MARVIS_QIMEI36`。

**容器起不来，日志说 `Permission denied` 写 `data/`？**
数据目录属主不是容器里的 uid 10001：`sudo chown -R 10001:10001 data logs`，或用 `MARVIS_UID=$(id -u) MARVIS_GID=$(id -g)`。

**`docker compose` 起来了但请求 403？**
看 `docker compose logs` 里 `[entrypoint]` 那行的 `backend`；再看 `/health` 的 `uskey.qimei36` 是否为空。

**x86_64 上报 `ELF class mismatch` / `cannot open shared object`？**
`uskey_backend` 还是 `local`。改成 `qemu`；`qemu_rootfs` 应指向 `tools/qemu/rootfs`。

**出票报 `dlopen: libm.so.6: cannot open shared object file`（或 `libc.so.6`）？**
`qemu-aarch64 -L <sysroot>` 只认 sysroot 里的库，不认宿主机的 `/lib/aarch64-linux-gnu/`。垫片 `libm.so` 自己 `NEEDED libm.so.6`、`libc.so` `NEEDED libc.so.6`，所以 rootfs 里必须四个都在：`ld-linux-aarch64.so.1`、`libc.so.6`、`libm.so.6`、`libdl.so.2`，且放在 `rootfs/lib/` 下（`-L` 把该目录当目标系统根，ELF 的 `PT_INTERP` 是 `/lib/...`）。缺哪个 `deploy/check.py` 会点名。

**先跑一次体检，别靠猜：**

```sh
python3 deploy/check.py     # 逐项 OK/缺失、依赖闭包、qemu 真跑一次、配置路径、端口占用、指纹
```

**单独验随包 qemu（x86_64 上）：**

```sh
tools/qemu/qemu-aarch64 -L tools/qemu/rootfs tools/bionic_shim/mint_uk bus_info=1
# 期望 {"ok":true,"uskey":"…","chars":268,…}
```

**`qemu` 能 `--version`，但一跑 `mint_uk` 就 `Exec format error`（或零输出、退出码 1）？**

不是包的问题，是**这台机器不允许执行异构 ELF**：

- 真机、云主机、KVM/VMware 虚拟机：正常；
- 限制 `personality`、没挂载 `/proc/sys/fs/binfmt_misc` 的容器沙箱：qemu 能启动，但一加载 aarch64 ELF 就失败；
- 判据：`cat /proc/sys/fs/binfmt_misc/status`，读不到就是没挂载；`deploy/check.py` 与 `deploy/remote_test.sh` 都会直接指出。

换真机 / 真 VM，或改用 arm64 机器走 `local`。

**仓库放在 `/sdcard` 之类 noexec 挂载上，`mint_uk` 跑不了。** 复制到 `/opt` 或 `$HOME`。

---

## 四、改完部署脚本先跑回归

```sh
sh deploy/remote_test.sh     # 体检 + 冷启动 + 容器/原生链路，把输出贴回来即可
```

它不需要 x86_64、不需要 docker；容器与原生链路会自动跳过并说明原因。改这几个脚本时，下面六件事每次都要确认（CI 的 `scripts` job 会逐条验）：

1. 设了 `MARVIS_CONFIG` 却写到仓库根（服务读前者，改了不生效）；
2. `MARVIS_DATA_DIR` 指到别处，`data/.qemu` 仍建在仓库里；
3. 每次启动都重写 `config.json`（mtime 一直变，弄脏工作区）；
4. qemu 自检失败却不肯退出，等第一条请求才发现；
5. `install.sh --check` 声称不改文件，实际写了 `__pycache__` 或 `data/`；
6. 用户显式选的 `uskey_backend` 被安装脚本覆盖。

---

## 五、CI（GitHub Actions）

`.github/workflows/ci.yml` 一个文件、三个 job，推送 / PR 自动跑，**不需要任何密钥**：

| job | 矩阵 | 验什么 |
| --- | --- | --- |
| `scripts` | `ubuntu-24.04` | 六个脚本 `sh -n`、`install.sh --check` 不许改动工作区、`deploy/check.py`；开发仓库另含 26 项部署回归 |
| `docker` | × {`ubuntu-24.04` → `qemu`, `ubuntu-24.04-arm` → `local`} | `docker build` → 起容器 → 断言 `/health` 的 `uskey.backend` 等于该架构应有的通道且 `uskey.ok`、`/v1/models` 非空、控制台静态资源可访问；qemu 那条还要求日志含 `qemu 自检通过` |
| `native` | × {x86_64 → `qemu`, arm64 → `local`} | 宿主机直跑（不装 docker）：`check.py` → 起服务 → 断言通道 → 独立出一张真票据（字符数下限 268 / 332）→ 回归 |

设备指纹用假值 `0123…cdef`，只为让「通道就绪」这一判定成立；`mint_uk` 是纯本地计算，不联网、拿不到任何真票据。

拿不到 arm64 托管 runner 的 fork：把 `matrix` 里 `ubuntu-24.04-arm` 那条删掉即可，其余不受影响。

---

## 六、第三方组件与许可

随包带了两个不是本项目的二进制，来源、版本、许可与源码地址集中在 **[`THIRD-PARTY.md`](../THIRD-PARTY.md)** 与 **`tools/qemu/NOTICE.md`**：

- `tools/qemu/qemu-aarch64` —— QEMU 9.0.2-r0（Alpine main），**GPL-2.0**
- `tools/qemu/rootfs/lib/*` —— Debian 12 glibc 2.36（`libc6_2.36-9+deb12u14_arm64`），**LGPL-2.1**

`tools/bionic_shim/` 里除 `libqimei_patched.so`（自有，按原样分发）外，`libc.so` / `libm.so` / `libdl.so` / `libandroid.so` 是为在 glibc 上加载它而写的转发垫片，源码就在同目录（`shim.c`、`build.sh`）。
