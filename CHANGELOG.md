# 变更记录

按「对外可见的行为」记，不记内部重构细节。倒序。

## 0.3.3 — 2026-12-03

**修复**

- qemu 通道（x86_64 宿主）出票改用 `config.json` 的 `marvis_qimei36`：`mint_uk.c` 把 36 位指纹按两处区间写进 338 字节明文，`cap/uskey_qemu.py` 负责传参。此前靠 `libqimei_patched.so` 在 qemu 环境里自算指纹，票里的设备指纹和配置里的不是同一个，上游一律 `403 / 4100404`——这也是「qemu 通道明明出票成功却一直被风控」的真正原因。
- `run.sh start` 首次运行自动补齐 `config.json` 的 `shim_dir` / `qemu_bin` / `qemu_rootfs`（x86_64 上顺手把随包 qemu 复制到 `data/.qemu/` 并 `chmod +x`）。此前跳过 `install.sh` 直接 `run.sh start`，这三个键是空的，所有出票通道都探测不到，每句话都 `503`。只补空键，用户填过的值不动；`marvis_qimei36` 为空时给出明确提示。


**新增**

- `deploy/arm_uskey_probe.py` + `.github/workflows/arm-uskey.yml`：手动触发的 ARM（aarch64）出票探针。指纹从仓库 secret `MARVIS_QIMEI36` 读，日志只打前 8 位、票长和票的 sha256，不打印票本体。
- 同一工作流的可选「回传」步骤（`deploy/arm_ticket_post.py`）：把 ARM 出的票 POST 回自己的机器，用于验证「A 机出票、B 机发请求」的闭环。

**经验（写在这里省得下次再踩）**

- **票据可以跨机器用**：风控校验的是「指纹 + appKey + bus_info 三者自洽」，不绑定出票机器。实测 ARM（真 `libqimei`）出的 332 字符票，拿到 x86_64 云主机上以同一指纹发请求，返回 200。
- **guid 不能传空串**：空 guid 时 Beacon SDK 会返回一个 2 字符的怪结果（看着像成功），上游必然 403。`arm_ticket_post.py` 现在空 guid 一律补 32 个 0，并且票短于 100 字符就拒发。
- **上游只认槽位名**：请求体里的 `model` 要传 `models.json` 的 `slot`（如 `main-auto`），传 `/v1/models` 里那张对外名（如 `deepseek-v4-1-flash-261017`）会被判 `400 4130001 无效模型id`。
- **没有 bionic 环境的机器走 pure 通道**：`deploy/docker/entrypoint.sh` 会按架构强制覆盖 `config.json` 的 `uskey_backend`（aarch64→`local`、x86_64→`qemu`），所以 Linux 云主机上要改用 systemd 的 `Environment=MARVIS_USKEY_BACKEND=pure` 才生效。

## 0.3.2 — 2026-12-02

**修复**

- `deploy/check.py` 在 Windows 上把「qemu + mint_uk 实跑自检」当成失败并 exit 1：现在按平台分流，Windows 只核对随包文件是否齐备，并明确说明出票走 `ctypes` 通道；找不到 `readelf` 时不再假报「依赖闭包完整」，改为如实标注跳过。
- 版本号改为读仓库根的 `VERSION` 文件：`/health`、`/v1/provider` 与响应头 `Server:` 不再是写死的 0.3.0。

**CI**

- 新增 `deploy/lint_bat.py`：检查 `*.bat` / `*.cmd` 的裸 LF、UTF-8 BOM、非法编码，以及中文出现在 `chcp 65001` 之前的情况（0.3.1 的 `run.bat` 行尾事故就属于这类，三道闸都没有）。
- `ci.yml` 加了 `windows-latest` 作业：跑 `lint_bat.py`、`check.py`，再执行一次 `call run.bat status` 并断言没有 `is not recognized` 之类的解析错误；`scripts` 作业也加了 `lint_bat.py`。
- 英文版 Windows 的控制台代码页是 cp1252，`lint_bat.py`、`check.py`、`accept.py` 打印中文结论时会抛 `UnicodeEncodeError` 并把自己判成失败（0.3.2 首次 CI 就是这么挂的）。三个脚本启动时把输出流改判成 UTF-8（不可编码字符替换），`windows` 作业也补了 `PYTHONUTF8` / `PYTHONIOENCODING`。

**其他**

- `tools/accept.py` 里「`POST /v1/wire/apply` 无 key 被拒」的断言改成「不会匿名成功」——该接口的准入判据是 `admin_token` 而不是 API key，原断言永远 FAIL。
- `deploy/linux/make_tarball.sh` 排除 `maintenance/out/`：0.3.1 的发布包里混进了 `maintenance/out/relocate_ctx.json`（跑脚本时产生的运行产物）。

**风控经验**

- 加号别贪快：**短时间内连加超过两个号会直接触发风控**（表现为新号一登录就 `403 / 4100404`，严重时整池暂停）。README、`START-HERE.md` 与控制台「账号池 → 加号」面板都补了这条提示。

## 0.3.1 — 2026-12-02

**部署**

- 一条命令落地：`sh install.sh --systemd --qimei <36 位>`；`--check` 只体检、`--user <名>` 以专用用户运行、`--uninstall` 停服务并删单元（保留 `data/`、`logs/`）。
- 新增 `deploy/linux/make_tarball.sh`：打出可直接拷到 Linux 的包（`dist/marvis-proxy-<ver>.tar.gz`），包内已含 aarch64 垫片与 x86_64 用的静态 qemu + aarch64 glibc，**运行时不需要联网、不需要 apt、不需要 pip**。
- 新增 `config.example.json`：仓库不再携带真实配置（指纹、shim 路径、管理口令），首次启动按示例打底再被环境变量覆盖。
- 新增 `deploy/check.py`：一次体检出「依赖闭包 / 垫片目录 / qemu 能否真出一张票 / 配置路径 / 端口占用 / 指纹有没有填」，缺什么点名。
- 新增 `deploy/remote_test.sh`：陌生机器上一条命令跑完体检、冷启动与容器链路。
- 新增 `deploy/linux/setup_qemu.sh`（原在 `deploy/` 根下）：不随包分发 qemu 时从官方源现下。
- Docker：镜像不含 `config.json`；以非 root（uid 10001）运行；x86_64 容器启动即做出票自检，失败立刻退出。

**CI**

- 三个工作流合并为一个 `.github/workflows/ci.yml`，用矩阵跑「Docker × {x86_64, arm64}」与「原生 × {x86_64, arm64}」四条链路，断言各自应有的出票通道（`qemu` / `local`）。

**运行期**

- 设备指纹只存一处：`config.json` 的 `marvis_qimei36`（`data/qimei36.txt` 废弃，残留启动时自动迁入并删除）。
- 配置文件路径统一：`--config` / `MARVIS_CONFIG` / 仓库根，由同一处解析；脚本与服务不再各读一份。
- 账号池固定使用「在岗」那一个号，行为可预期（不再自动轮换/换号重试）。
- 日志不再重复写两遍（前台输出与 `logs/serve.log` 各自一份，不再叠加）。

**前端**

- 全站卡片化 + 卡片等高；账号池额度条拉通整行。
- 「Agent」板块：智能体工具卡片自带「一键配置 / 重新配置 / 还原」，一键写全部模型与思考强度。
- 模型页：槽位探测（真实模型名以响应体为准）、按槽位合并同名模型。
- 密钥页：弹窗新建，列表只显示掩码，需要时点「复制」。
- 账号序号按当前在池顺序显示（数据库 id 不再外露）。

## 0.3.0 — 2026-11-30

- 首个可公开的打包版本：文本/视觉对话、SSE 流式、`/v1/models`、`/v1/images/generations`、控制台七页、本地出票（aarch64 垫片）。
