# 马维斯反代（marvis-proxy）

把马维斯账号里的对话与文生图能力，包装成本机可用的 **OpenAI / Anthropic 兼容接口**。
纯 Python 标准库实现，不装任何第三方包，默认只监听 `127.0.0.1`。

同一份代码同时支持 Windows、macOS/Linux、Android（Termux / PRoot）。
启动后打开 <http://127.0.0.1:8088/> 就是 Web 控制台。

---

## 功能

| 能力 | 说明 |
|---|---|
| 对话 | `/v1/chat/completions`：流式与非流式、多轮、tools / function calling、推理字段 |
| Anthropic 兼容 | `/v1/messages`、`/v1/messages/count_tokens`，可直接接 Claude 风格客户端 |
| 模型清单 | `/v1/models`：对外名字、上下文与输出上限、能力标记 |
| 文生图 | `/v1/images/generations`：同步或异步，支持正方形与非正方形尺寸，结果落到本地文件 |
| 多账号池 | 加号、启用/禁用、并发上限、冷却与自动重试、粘性会话 |
| 用量统计 | 请求量、token、消耗点数、延迟分位，按天 / 模型 / 账号切分 |
| Web 控制台 | 概览、账号池、用量、Agent（智能体 + 模型）、密钥、日志 |
| 文本护栏 | `sanitize.json` 里的规则，热加载，用来改写会被上游拒绝的固定句式 |
| 全本地 | 配置、数据库、日志、生成的文件都在本机，不外发 |

---

## 实现方式

| 层 | 位置 | 做什么 |
|---|---|---|
| 入口 | `serve.py` | 单进程 `ThreadingHTTPServer`，路由、鉴权、静态文件 |
| 协议翻译 | `api/` | OpenAI / Anthropic 请求 ↔ 上游请求，SSE 流式透传，错误码归一 |
| 上游适配 | `cap/` | 对话、生图、登录态、余额、运行时组件加载（按平台选择可用实现） |
| 基础设施 | `core/` | 账号池调度、SQLite 存储、任务队列、备份、版本号 |
| 控制台 | `console/static/` | 普通 ES module + 一份 CSS，不打包、不构建、无依赖 |
| 工具 | `tools/` | 自检、验收、备份、管理命令行、生图 MCP、移动端运行时资产 |

几个实现上的取舍：

- **只用标准库**：`http.server` + `threading` + `sqlite3` + `urllib`，拷过去就能跑，不用建虚拟环境。
- **单进程多线程**：账号池在内存里排队，SQLite 用 WAL，写操作串行；没有 Redis / 消息队列。
- **流式直通**：上游 SSE 边收边转，不在中间攒整段，首字延迟基本等于上游首字延迟。
- **前端零构建**：改一行 CSS 刷新就生效，不需要 node / npm。
- **状态都在本地**：`data/marvis.db` 一张库管账号、用量、任务、密钥；备份就是拷这个文件。

---

## 安装

需要 **Python 3.8+**，不装任何第三方包；另需要一个你自己已登录的账号（控制台里扫码添加）。
能不能开箱跑起来，取决于本机有没有可用的**出票通道**——这一点按平台差别很大：

| 平台 | 状态 | 出票通道 |
|---|---|---|
| Android（arm64，Termux / PRoot） | 开箱可用 | `local`，包内自带 `tools/bionic_shim/*.so` |
| Windows | 需先装官方 Windows 客户端 | `ctypes`，直接调客户端目录里的 `beacon_wrapper.dll` |
| Linux **aarch64** | 可用 | `local`（与 Android 同一套 .so） |
| Linux **x86_64** | 需自备 qemu | `qemu`，要装 `qemu-user-static` 和一个 aarch64 sysroot |
| macOS | **暂不支持** | 无（没有客户端 DLL，也没有 qemu-user 这条路） |

### Android（Termux / PRoot）

```sh
sh run.sh start
```

### Windows

先在机器上装好官方 Windows 客户端（提供 `beacon_wrapper.dll`），然后：

```bat
run.bat
```

### Linux

- aarch64：`sh run.sh start` 即可。
- x86_64：宿主加载不了 aarch64 的 `.so`，需要 `qemu-aarch64-static` 与一个 aarch64 的 sysroot，
  然后在 `config.json` 里填 `qemu_bin`、`qemu_rootfs`（部署细节见 `docs/`）。这不是开箱可用的路径。

### macOS

暂不支持。控制台能起来，但请求会在出票这步失败——没有可用通道。

启动后打开 <http://127.0.0.1:8088/>。首次启动会在 `data/` 下建库并生成本地缓存。

常用命令：

| 命令 | 作用 |
|---|---|
| `run.bat` / `./run.sh start` | 前台启动（`Ctrl+C` 停） |
| `run.bat status` / `./run.sh status` | 看服务与账号池状态 |
| `run.bat stop` / `./run.sh stop` | 停掉后台进程 |
| `python tools/selfcheck.py` | 自检：静态检查 + 本地接口 + 运行时状态 |

---

## 快速上手

1. 启动服务，打开控制台。
2. **账号池 → ＋加号**：用客户端扫二维码登录你自己的账号。
3. **密钥 → 新建 key**：填名字（必填）和备注，生成后把全文复制走。
4. 在任意 OpenAI / Anthropic 兼容客户端里填 Base URL 与这把 key。

```sh
# OpenAI 协议
curl http://127.0.0.1:8088/v1/chat/completions \
  -H "Authorization: Bearer mvk_你的key" \
  -H "Content-Type: application/json" \
  -d '{"model":"deepseek-v4-1-flash-261017","messages":[{"role":"user","content":"你好"}]}'

# Anthropic 协议
curl http://127.0.0.1:8088/v1/messages \
  -H "x-api-key: mvk_你的key" \
  -H "anthropic-version: 2023-06-01" \
  -H "Content-Type: application/json" \
  -d '{"model":"claude-sonnet-4-5","max_tokens":256,"messages":[{"role":"user","content":"你好"}]}'
```

生成图片：

```sh
curl http://127.0.0.1:8088/v1/images/generations \
  -H "Authorization: Bearer mvk_你的key" \
  -H "Content-Type: application/json" \
  -d '{"prompt":"一只橘猫坐在窗台上，写实风格","size":"768x512","wait":true}'
```

`size` 可以写 `1024`（正方形，走白名单）或 `1024x768`（非正方形，每边 256–2048，长短边不超过 3:1）。
`wait: false` 时返回任务 id，用 `/v1/images/tasks/<id>` 查进度。

---

## 配置

`config.json` 每一项都有默认值，不填也能跑。常用的几项：

| 键 | 默认 | 说明 |
|---|---|---|
| `host` | `127.0.0.1` | 监听地址，局域网共享填 `0.0.0.0` |
| `port` | `8088` | 端口 |
| `data_dir` | `data` | 数据库、日志、生成文件的位置 |
| `admin_token` | `""` | 管理令牌；留空时本机免鉴权 |
| `account_mode` | `manual` | `manual`：只用你选中的那个号，不轮换；`auto`：多号分摊（老行为） |
| `image_sizes` | `[512,768,1024,1280]` | 正方形生图允许的边长 |
| `image_prompt_hints` | `true` | 把尺寸与张数拼进提示词 |
| `usage_keep_days` | `90` | 用量明细保留天数 |

环境变量优先级高于配置文件：`MARVIS_PORT`、`MARVIS_DATA_DIR` 等，见 `config.json` 顶部注释。

---

## 常见问题

**控制台打不开 / 端口被占用**
换 `port`，或 `run.bat stop` 之后重开；`run.bat status` 会显示当前监听。

**401 缺少或无效的 API Key**
建过至少一把启用的 key 之后，`/v1/*` 就必须带 key。客户端里填 `Authorization: Bearer mvk_...`
（Anthropic 协议是 `x-api-key`）。

**接口报 4xx / 429**
上游偶发限流或过载时，服务会按账号池里的冷却策略换号重试；控制台「概览」能看到当前冷却的账号。
如果所有账号都在冷却，等冷却结束再试。

**一个号能一直用吗，多号怎么排**
默认 `account_mode: manual`：服务端不在账号之间轮换或分摊，固定用你在控制台选中的那个号。
推荐用法是**先用一个号，等它打满或者不可用了，再手动切到下一个**——多号来回轮换更容易被上游盯上。
需要老的轮询行为可以把 `account_mode` 改成 `auto`，但那样每个号都在动，不好判断是谁出的问题。

**账号被上游限制后多久恢复**
观察到的规律是：第一次大约要等 24 小时，再次发生可能要 48 小时左右，中间偶尔会有短暂可用的窗口。
这只是使用中的观察，不代表固定规则，也不保证；账号池里多放几个号比等恢复更实际。

**生图很慢**
上游出图本身通常 50–80 秒，模型侧不设更短的超时；`wait: true` 会一直等到出图或超时（默认 480 秒）。
并发张数由 `image_workers` 控制。

**生成的文件在哪**
`data/files/`，通过 `/files/<名字>` 访问；`artifact_keep_days` 到期自动清理。

**手机 / 容器里启动报缺少运行时文件**
服务需要本机客户端提供的运行时组件；如果你所在的系统没有，跑 `run.bat status` 看它具体缺哪一项，
控制台「日志」页也会写清楚。

**数据怎么备份**
`data/marvis.db` 就是全部状态；控制台「概览 → 备份」或 `python tools/backup_now.py` 会打一个带时间戳的包。
恢复时停服务、换回 db 再启动。

---

## 贡献

- 提 issue 请带上：平台、`/health` 输出、相关日志片段（注意抹掉 key 与账号信息）。
- 改代码前先跑 `python tools/selfcheck.py` 和 `python tools/wire_selftest.py`，两个都绿了再提 PR。
- 不要提交 `data/`、`logs/`、`backups/`、任何账号凭据或本地缓存。
- 保持「只用标准库」这条线；引入第三方依赖的 PR 需要先讨论。

---

## 许可

MIT，见 [LICENSE](LICENSE)。使用前请自行确认你所在地区的法律和上游服务的用户协议是否允许；
使用本项目产生的一切后果由使用者自负。
