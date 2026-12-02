# 这是一份「去掉设备指纹与账号登录」的完整工作副本

打包时间：2026-12-02
来源：`/sdcard/1/workbuddy/marvis-proxy`（本机开发树）

## 这份副本里**没有**什么

| 去掉了 | 具体做法 |
| --- | --- |
| 设备指纹 `qimei36` | `config.json` 的 `marvis_qimei36` 置空；文档与脚本里出现的真实值全部替换成 `<qimei36>` / `<本机指纹已移除>`；`data/qimei36.txt` 本来就已经不存在（现在只存 config 一处） |
| 账号登录态 | `data/marvis.db` 的 `accounts`（4 条）、`sessions`、`login_pending` 全部清空 —— 换机器后必须重新登录 |
| 本机接线快照 | `wire_snapshots` 清空（那一行里有本机写进 DSH 配置的真实钥匙，且对本机之外的机器没有意义，留着只会显示「已配置」骗人） |
| 运行时日志 | `logs/` 整个没打进来（里面有指纹、会话 id、请求体片段） |
| 旧备份 | `backups/`、`data/archive/`、`dist/`、`wire-backup/`、`native/` 没打进来 |

## 这份副本里**还有**什么（自己注意）

- `data/marvis.db` 里保留 **`usage` 9,620 行**与 **`tasks` 66 行**：含历史提示词、模型名、耗时、点数。这是用量统计与「最近请求」的数据来源，删了控制台就空了；不想带就整个删掉 `data/marvis.db`，服务启动会重建空库。
- `data/client_keys.txt` 与 `client_keys` 表里保留 **2 把客户端 key**（含明文，用于「复制」按钮）。这属于 API 凭证，不是账号登录；如果这份副本要发给别人，先把这两把删掉、在新机器上重建。
- `data/files/` 有 16 MB 生图产物（历史图片）。不需要就删掉这个目录。
- `dev/`（5.8 MB）是开发档案：文档、测试脚本、逆向过程记录。公开发布包不含它，这里保留是为了让你在电脑上接着改。

## 在电脑上怎么起来

### Linux

```sh
sh deploy/linux/install.sh --check          # 只体检：python3 / 依赖 / 权限 / 指纹状态
sh deploy/linux/install.sh --qimei <36位>    # 写入这台机器的指纹并初始化配置
sh deploy/docker/entrypoint.sh               # 前台起服务；或按上一步提示装 systemd
```

`install.sh` 不带 `--qimei` 也能装，但服务起来后每次对话都会被 `403 / 4100404` 挡掉——它只是告诉你「缺指纹」，不会替你编一个。

### Windows

```bat
run.bat
```

出票走 ctypes？不，Windows 上是 `uskey_backend=ctypes` 调本机的 Marvis 客户端 DLL；`config.json` 里 `shim_dir` 已置空，会按默认候选去找。

### 起来之后

1. 打开 `http://127.0.0.1:8088/console/`
2. 账号池 → 加号 → 用 QQ 登录（**这台机器必须自己登一次**，登录态不能搬）
3. 密钥 → 新建 key，客户端用 `http://127.0.0.1:8088/v1` + 这把 key
4. 自检：`python3 deploy/check.py`

## 四条要记住的

- 一个 `qimei36` 同一时间只能用在一台机器上；多台同时用，全部 `403 / 4100404`。
- 换了机器要同时换三样：设备指纹、登录态、出口 IP。搬两样留一样，必然被拦。
- **加号别贪快：短时间内连加超过两个号会直接招来风控**（新号一登录就报错，严重时整池暂停）。加完一个先确认能正常出话，再加下一个。
- 机房、共享出口 IP 上跑，被拦概率明显更高；被拦之后停手，别重试。
