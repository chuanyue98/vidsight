# Vidsight

Vidsight 是一个本地运行的多平台内容获取、转写和总结工具。它提供 Web 工作台和 CLI 两个入口，适合把公开视频、音频/播客、图文笔记、长篇文章、技术社区讨论与公开网页整理成可检索的知识记录。

## 从源码运行

请准备 Python 3.12、Node.js 24（含 npm）、[uv](https://docs.astral.sh/uv/getting-started/installation/) 和 FFmpeg（含 `ffprobe`）。在项目根目录运行；Windows PowerShell、macOS 和 Linux 可用同一组命令：

```text
uv sync --locked --python 3.12 --group playwright
npm ci
npm run build
uv run --no-sync uvicorn web.app:app --host 127.0.0.1 --port 8527
```

打开 `http://127.0.0.1:8527`。不填 API Key 也可提取内容、使用本地转写和抽取式摘要；转写模型首次使用时可能下载。CLI 可用 `uv run --no-sync vidsight --help`。Vidsight 面向本机单用户，不要直接对公网开放。[安全边界](SECURITY.md) · [许可证](LICENSE) · [第三方资源](THIRD_PARTY_NOTICES.md)

## 开发与调试

### 项目概览

| 维度 | 说明 |
|------|------|
| **技术栈** | 前端 Vue 3 + Vite（热更新），后端 Python FastAPI / Uvicorn |
| **前端端口** | `127.0.0.1:5173`（开发模式，Vite 代理 `/api` → 后端） |
| **后端端口** | `127.0.0.1:8527`（FastAPI，生产/开发共用） |
| **入口文件** | 前端: `frontend/src/main.js` → `App.vue`；后端: `web/app.py` |
| **状态管理** | Pinia (`frontend/src/stores/app.js`) |
| **CLI 入口** | `./vidsight` (Python)；`./serve` (Web 服务启动) |
| **数据库** | SQLite (`library.db`)，FTS5 全文搜索 |

### 启动步骤（开发模式）

```bash
# 1. 安装依赖（首次）
./install_local_deps.sh        # 安装 uv（缺失时）、Python 与 npm 依赖；ffmpeg 需自行安装，脚本会检测并提示

# 2. 启动后端（端口 8527）
uv run --group playwright uvicorn web.app:app --host 127.0.0.1 --port 8527

# 3. 启动前端开发服务器（端口 5173，热更新）
npm run dev

# 4. 打开浏览器访问
#    http://127.0.0.1:5173
```

> 生产模式：直接运行 `./serve`（自动构建前端 + 启动后端，单端口 8527）。

### 日常使用和测试共用同一份代码

- 平时用 `http://127.0.0.1:8527`。从项目根目录启动，继续使用原有的 `library.db` 和 `data/archives/`，或已配置的路径。重新构建前端不会重置内容库。重要改动前可在「设置 → 备份与恢复」下载备份，另存到项目目录以外。
- `uv run --no-sync python -m pytest` 使用临时存储；前端 `npm test` 使用内存中的浏览器存储。不要用日常服务测试新增、删除或恢复记录。
- 手动测网页时，使用已构建的前端（需要时先 `npm run build`），然后运行 `uv run --no-sync python -m web.sandbox`。用无痕窗口打开终端显示的随机本机地址，确认顶部有「临时测试库」再操作。每次新建空库、归档和模型目录，不加载项目 `.env`。`Ctrl+C` 正常停止后移除临时目录。不要在测试窗口配置个人密钥、同步目标或外部写入路径；临时目录不隔离网络、浏览器站点设置和手工下载到其他位置的文件。
- **单独运行 `npm run dev` 并不会切换数据库**：5173 默认代理至日常服务。调试前端写操作时，请先将 `VIDSIGHT_API_TARGET` 指向本次临时服务的地址，再启动 Vite，并使用独立的浏览器会话。

### 需要关注的关键文件

| 文件 | 用途 |
|------|------|
| `vite.config.js` | 前端构建配置，含 `/api` 代理目标 |
| `.env` | API Key 等环境变量（首次需自行填写） |
| `web/app.py` | FastAPI 路由、SSE、静态文件托管 |
| `web/analysis.py` | URL / 本地文件分析编排 |
| `core/asr.py` | 语音转写（faster-whisper / funasr / 云端） |
| `core/textproc.py` | URL 规范化、文本清洗、本地抽取式摘要（LLM 摘要见 `web/summarization.py`） |
| `frontend/src/stores/app.js` | Pinia 全局状态 |
| `frontend/src/lib/api.js` | 前端 API 封装 |

### 环境变量

Web 服务启动时会读取项目根目录的 `.env`，已导出的环境变量优先。使用 LLM 总结时，可在设置页填写服务和 Key，也可为默认 DeepSeek 服务设置 `DEEPSEEK_API_KEY`。不配置 LLM Key 也能提取、转写并生成本地抽取式摘要。完整变量见下方 [配置](#配置) 节。

## 功能

- **全平台多模态解析（分层路由）**：
  - **中文平台**：B 站（视频 / 番剧 / 专栏 / 动态图文 / 音频 / `b23.tv`）、抖音、小红书、快手（短视频 / 图集）、微博（视频 / 图文 / 长文 / 头条文章）、知乎（回答 / 文章 / 想法 / 收藏夹）、微信公众号、网易云音乐（歌曲 / 播客电台）、小宇宙（单集 / 播客主页），以及少数派、掘金、CSDN、博客园、开源中国、SegmentFault、InfoQ、36氪、虎嗅、澎湃新闻、今日头条、V2EX、豆瓣、百度贴吧、虎扑、AcFun 文章。
  - **全球社交与内容平台**：X/Twitter（含 `vxtwitter`/`fixupx`/`fxtwitter`）、Reddit、GitHub / Gist（仓库 README / Issue / PR / Discussion / Blob）、Hacker News、Bluesky / Mastodon / Threads、Instagram、Substack、Dev.to、Hashnode、Medium、Telegraph、Telegram 公开频道、Wikipedia、Stack Overflow / Stack Exchange、arXiv / Hugging Face Papers、Discourse 论坛、Apple Podcasts、RSS / Atom 订阅源。
  - **图集与通用兜底**：通过 `gallery-dl` 支持 Pixiv、ArtStation 等图集站点；通过 `yt-dlp` 专用解析器支持 YouTube、TikTok、Vimeo、Twitch、Dailymotion、TED、SoundCloud、Bandcamp 等音视频平台；其余公开链接先由通用网页提取器（`trafilatura` + OpenGraph/JSON-LD + 直链音视频/RSS 嗅探）提取，再兜底 `yt-dlp`。
- **列表/合集批量导入**：首页粘贴集合链接自动识别，支持抖音用户主页、知乎收藏夹、小红书主页、小宇宙播客主页、Apple 播客节目主页以及 RSS / Atom 订阅源列表勾选批量导入。
- **多模态阅读与播放器**：支持本地音视频上传与 `faster-whisper`/`funasr`/云端 ASR 转写；支持 `<audio>` 播客音频播放 card、原生视频/安全嵌入播放器；图文与文章按原文顺序保留标题、段落、代码块、引用块、图片与短文自动 OCR。
- **总结与导出**：支持结构化总结、关键词、章节/目录、原文细读，以及字幕（SRT/VTT）、纯文本和 Markdown 导出。
- **智能问答**：工作台支持对单条记录提问。内容库的「跨记录问答」先在本机检索原文，可勾选来源生成带编号引用的回答。
- **任务中心**：查看排队和运行进度、暂停或继续排队、取消任务、重试符合条件的失败任务。断网后可重新连接。
- **播放器同步**：点击原文句子或章节时间戳可跳转播放，播放时高亮当前句。浏览器在本地记住最近 100 条记录的原文阅读位置和原生音视频播放进度，第三方嵌入播放器不支持断点续播。
- **本地归档与知识库**：归档音视频、图片和弹幕，支持全文搜索、中文双字检索、命中高亮、收藏、置顶、标签、文件夹、批量整理和备份恢复。

## 快速开始

本地开发推荐 Python 3.12、Node.js 24（与 CI 一致），并准备 `ffmpeg`。在 Windows 上可使用 WSL 运行下列 Bash 脚本。

安装本地依赖：

```bash
./install_local_deps.sh
```

手动安装时需要准备 `ffmpeg`、`uv`、Python 依赖和前端依赖：

```bash
sudo apt install ffmpeg
curl -LsSf https://astral.sh/uv/install.sh | sh
uv sync
npm ci
```

启动 Web 服务：

```bash
./serve
```

访问：

```text
http://127.0.0.1:8527
```

前端开发服务：

```bash
npm run dev
```

Vite 默认运行在 `http://127.0.0.1:5173`，并把 `/api` 和 `/static` 代理到 FastAPI。

构建前端静态文件：

```bash
npm run build
```

构建产物输出到 `web/static/`，其中生成的 `index.html` 和 `assets/` 不提交到 Git。`./serve` 在有 npm 时自动重新构建；没有 npm 时只能使用已有的构建产物。

## CLI

### 从帮助菜单选择命令

在开发目录运行 `uv run --no-sync vidsight --help`，或在已激活的虚拟环境中直接用 `vidsight`。总菜单按任务列出命令，最前面是临时读取和保存摘要两种用法。

```bash
vidsight help agent             # 等同于 vidsight agent --help
vidsight help models install    # 查看子命令，不会安装模型
vidsight help --json            # 读取命令目录和示例
vidsight help agent --json      # 读取参数定义、互斥关系、回答字段说明和退出码
```

程序可以读取 `examples[].argv`，用实际链接或文件路径替换 `INPUT`，按参数数组调用。若从其他目录运行，把首项 `vidsight` 替换为可执行文件的绝对路径。`help` 只展示说明，无需先启动服务、配置密钥或安装 Skill。

### 让 Agent 总结一条视频

在已安装依赖的开发目录中，使用 `uv run --no-sync vidsight agent`。也可以直接调用项目的 `.venv/Scripts/vidsight.exe`（Windows）或 `.venv/bin/vidsight`（macOS 和 Linux）。不需要先启动 Web 服务。把用户输入作为单独的进程参数传给 CLI，避免拼接成 shell 命令。对于包含引号和特殊字符的分享文本，推荐用 `-` 从标准输入读取 UTF-8 文本。

```bash
# 由 Agent 阅读转写并自行总结，不调用摘要模型，不写个人库
uv run --no-sync vidsight agent "公开链接或本地视频路径" --no-llm --include-transcript --no-save

# 在内容库保留记录，返回结构化摘要、记录 ID 和是否复用
uv run --no-sync vidsight agent "链接或平台分享文本"
uv run --no-sync vidsight agent "会议录音.mp3" --require-llm --prompt "提炼结论和待办"
uv run --no-sync vidsight agent "字幕.srt" --no-llm
```

- 一次处理一个输入。`agent` 直接调用本地分析服务。默认按 URL、解析后的分 P 记录 ID 或文件内容哈希复用有效摘要。显式指定 `--bullets N` 时只复用要点数量设置匹配的结果。`--force` 会重新分析，`--prompt` 也会重新生成。`--no-save` 使用临时内容库和归档，跳过已有记录。模型缓存仍沿用本地配置，首次转写可能下载模型。`--no-asr` 关闭语音转写。
- 默认使用 DeepSeek 官方接口对应的 `DEEPSEEK_API_KEY`。也可用 `--api-base https://api.openai.com/v1 --model <模型名>` 配合 `OPENAI_API_KEY`。命令读取进程环境和开发目录 `.env` 中的相关配置，无法读取网页中保存的密钥。默认没有匹配密钥时使用本地抽取。指定 `--require-llm`、`--model` 或 `--prompt` 时必须有匹配的密钥，否则返回 `llm_unavailable` 并保留已有记录。`--no-llm` 禁用摘要模型调用，仍可复用已有摘要。需要本地语音处理时可显式指定 `--asr-backend faster-whisper`。
- 标准输出只返回一行 UTF-8 JSON，日志走标准错误。成功时 `version=1`、`ok=true`，检查 `summary.mode`、`summary.overview`、`summary.key_points`、`saved`、`record_id`、`reused`。`summary.truncated_input=true` 表示只总结了部分原文，旧记录缺少信息时为 `null`。`--include-transcript` 额外返回 `transcript` 字符串。失败时 `ok=false`，使用 `error.code` 和 `error.message`。退出码 `0` 表示成功，`1` 表示运行失败，`2` 表示输入或配置问题，`130` 表示用户中断。不要在平台限制或模型失败时自动重复提交。
- `--db-path` 不接受空值或纯空白，路径相对于调用者当前目录，`agent` 会在指定数据库旁使用同名加 `.archives` 的归档目录。普通 `summarize --json` 保持与 `summarize --format json` 一致，只返回摘要。旧命令仍支持自动发现服务，设置了数据库路径或使用临时测试环境时跳过自动发现。

### 让 Agent 看画面，而不只是读摘要

这些命令可以分别执行，不需要 Web 服务，也不自动写入内容库。只处理有权保存的音视频；无法访问原媒体时，改用已获授权的本地文件。

```powershell
# 只下载：JSON 的 path 是实际写出的文件，支持空格和中文路径
vidsight download "公开媒体链接" -o media --json
# Agent 能读视频：直接使用返回的 path；读不了则对这个本地文件抽帧
vidsight frames "media/视频.mp4" -o screenshots --count 12 --ocr
# 需要口播文字时才执行，OCR 不替代 ASR
vidsight transcribe "media/视频.mp4" --format srt --asr-backend faster-whisper -o speech.srt
```

`frames` 依赖 FFmpeg 与 ffprobe，返回 JPEG 路径、计划抽样秒数和可选的 OCR 结果；漏帧或 OCR 失败都有标记。抽样不是逐帧分析。`extract --save` 如入库失败会保留已生成的输出，但返回非零退出码；不带 `--save` 仍只提取。

### 其他命令

```bash
./vidsight summarize 'https://www.bilibili.com/video/BV...'
./vidsight summarize --asr-model small 'https://www.bilibili.com/video/BV...'
./vidsight summarize --output summary.md 'https://www.bilibili.com/video/BV...'
./vidsight download 'https://www.bilibili.com/video/BV...' -o downloads
./vidsight summarize meeting.mp3 --local-only
./vidsight extract 'https://www.xiaohongshu.com/explore/abc123' --format markdown
./vidsight transcribe lecture.mp4 --format srt -o lecture.srt
./vidsight list --json
./vidsight search '关键词'
./vidsight export '<record-id>' markdown -o note.md
./vidsight ask '<record-id>' '主要结论是什么？'
```

### 免登录提取与平台支持

首页点「查看平台支持」，或打开「设置 → 平台支持」。可以按平台名搜索，筛选图文、字幕或歌词、音视频、需浏览器和受限样本。清单来自[公开平台抽测](docs/public-platform-smoke-2026-12-12.md)，仅描述当时的样本。搜索在本地完成，打开面板或重新检查只请求本机的 `GET /api/platforms/browser`，检查 Playwright 和浏览器文件，不启动浏览器或向平台发送链接。

- 优先使用公开文章、单条帖子、带原生字幕的视频或公开播客单集。仅提取不会自动转写。节目说明和媒体链接无法替代逐字稿。
- 发现明确的预览、会员限制或验证页时，会提示原因。指定 Apple Podcasts 单集必须能核对归属，找不到时不会返回其他集。已有记录不会自动重新提取。

### 浏览器提取（可选功能）

安装 Playwright 后，匿名访问优先使用配套 Chromium。仅当其可执行文件缺失时，才尝试常见安装位置下的 Chrome、Edge。每次访问使用新上下文，不打开个人浏览器资料。需要配套 Chromium 时可执行以下命令。

```bash
uv run --group playwright python -m playwright install chromium
```

用 `--group playwright` 启动服务或运行 CLI，以启用浏览器依赖。公开页面回退最多复用两个 Chromium 工作进程，每次请求使用隔离的浏览器上下文，空闲 60 秒后释放资源。不同平台能提供的正文、原生字幕、图片和媒体链接不同。遇到登录要求、安全验证或限流时，任务中心会提示原因，公开提取无法保证获得受限内容。

平台回归默认使用离线样本。若要主动访问 Threads、Instagram、今日头条和 Hacker News 的公开样本，可设置 `VIDSIGHT_LIVE_PLATFORM_SMOKE=1`，运行 `uv run --group playwright python -m pytest -q tests/test_platform_regression.py -k live_public`。

### 模型管理（ASR 模型库）

本地 ASR 模型统一存放在项目 `models/` 目录（可用 `VIDSIGHT_MODELS_DIR` 覆盖），由 `core/models_store.py` 统一管理，faster-whisper 与 funasr 不再各自往 `~/.cache` 下载：

```bash
./vidsight models list               # 查看所有模型状态 / 已装大小
./vidsight models install --all      # 预装全部模型（首次自动下载，含字节进度）
./vidsight models install whisper-base
./vidsight models remove whisper-base
./vidsight models verify             # 对照清单校验完整性
```

- 首次转写命中未安装的模型会自动下载；下载失败会给出明确报错与重试命令。
- `vidsight models install` 会优先从 `~/.cache/huggingface/hub` 直接拷贝已存在的同版本模型（省去重新下载），不删除旧缓存。
- funasr 的 VAD/标点/说话人子模型会落在 `models/funasr/_cache`。
- Web 设置页「模型管理」也可查看状态、安装/删除，安装进度实时显示。

## Agent Skill

让 Claude Code 等 AI 助手直接调用本地 Vidsight 总结视频、检索内容库。安装：

```bash
npx skills add https://github.com/chuanyue98/vidsight/tree/main/skills/vidsight
```

本地单条总结可直接用上面的 `agent` 命令。本仓库的 [Skill](skills/vidsight/SKILL.md) 包含 CLI 调用说明，已安装的旧版 Skill 不会自动更新。远程实例、后台任务可使用 [Agent API](docs/agent-api.md)（`/api/agent/*`，提交 → 轮询 → 取结果），需要运行中的服务。相关环境变量如下。

- `VIDSIGHT_BASE_URL`：Vidsight 实例地址，默认 `http://127.0.0.1:8527`（agent 侧设置）。独立 CLI 也读取这个变量，但优先使用 `VIDSIGHT_SERVER_URL`。
- `VIDSIGHT_AGENT_TOKEN`：可选的 Bearer 鉴权 token。服务端设置后，agent 侧需配置相同值；不设置则跳过鉴权，适合纯本机使用。

安装后直接对 AI 助手说："用 vidsight 总结这个视频 https://www.bilibili.com/video/BV..."。

## 配置

常用环境变量：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `VIDSIGHT_DB_PATH` | `library.db` | SQLite 内容库路径 |
| `VIDSIGHT_ARCHIVE_DIR` | `data/archives` | 本地归档目录 |
| `VIDSIGHT_LOG_LEVEL` | `INFO` | 后端日志等级 |
| `VIDSIGHT_ASR_DEVICE` | `auto` | Faster Whisper 运行设备 |
| `VIDSIGHT_ASR_COMPUTE_TYPE` | `auto` | Faster Whisper compute type |
| `DEEPSEEK_API_KEY` | 无 | 默认 DeepSeek API Base 的服务端兜底 LLM Key（仅在未自定义 `api_base` 时使用） |
| `OPENAI_API_KEY` | 无 | CLI `ask` / `summarize` 使用 OpenAI 官方 HTTPS API 时的 Key。自定义服务地址请显式提供 `--api-key` |
| `ASR_API_KEY` | 无 | 云端 ASR（见下）的服务端兜底 Key，仅当客户端未填 Key 且未自定义 ASR API Base 时使用；客户端一旦自定义了 ASR API Base，必须自带 Key，服务端不会把这个兜底 Key 转发给自定义地址 |
| `VIDSIGHT_AGENT_MAX_JOBS` | `2` | 同时运行的后台分析任务数 |
| `VIDSIGHT_AGENT_MAX_QUEUE` | `20` | 等待名额，含暂停任务，设为 `0` 可禁用等待队列 |
| `VIDSIGHT_LOCAL_ASR_MAX_WORKERS` | `1` | 每个进程的本地分析转写并发上限，取消后仍在运行的线程继续占用名额 |
| `VIDSIGHT_ARCHIVE_MAX_WORKERS` | `2` | 每个进程的后台媒体归档并发上限，独立于转写 |
| `VIDSIGHT_SUMMARY_WORKERS` | `8` | 单进程共享的摘要并发上限，可设为 1–16 |
| `VIDSIGHT_EMBEDDING_DIR` | 无 | 本地语义检索模型目录，需有 `model.onnx` 和 `tokenizer.json` |
| `VIDSIGHT_AGENT_TOKEN` | 无 | 可选的 Agent API (`/api/agent/*`) Bearer 鉴权 token |
| `VIDSIGHT_BASE_URL` / `VIDSIGHT_SERVER_URL` | `http://127.0.0.1:8527` | Agent Skill 读取 `VIDSIGHT_BASE_URL`；CLI 两者都读，优先使用 `VIDSIGHT_SERVER_URL` |
| `VIDSIGHT_MODELS_DIR` | `models/` | 本地 ASR 模型库目录（可覆盖） |
| `VIDSIGHT_API_TARGET` | `http://127.0.0.1:8527` | Vite 开发代理目标 |

Web 设置页可配置模型服务、转写、总结偏好、平台 Cookie、归档与笔记同步。浏览器将这些配置保存在 localStorage，按功能随请求发送。「备份与恢复」可单独导出内容库。

### 任务、摘要和跨记录问答

- 从桌面侧栏或手机底栏打开「任务中心」。相同输入和配置的在途任务会合并。队列满时返回 HTTP 429，等已有任务完成后再提交。只有排队中的任务可以暂停，继续时排到队尾。取消时已保存的结果会保留，后续摘要分段、重试和合并会停止。已经发出的模型请求仍可能计费，本地 ASR 线程可能需要一些时间释放资源。
- 同一浏览器多个标签页中，批量队列由一个窗口执行。刷新时若尚未收到任务编号，队列会暂停，请先到任务中心核对，再决定是否重试。
- 任务调度使用单服务进程。SQLite 保留约 7 天任务历史，不保存请求密钥或 Cookie。部分不含凭据的链接任务可在同一进程内约 1 小时内直接重试。服务重启后，已保存记录的收尾任务显示完成，其他未完成任务需重新提交。上传任务可能需要重新选择文件。
- 长内容按顺序分段、分级合并。最多处理 60 段，超出时工作台会提示截断。失败后 15 分钟内，同进程重试可复用已成功的中间摘要。展开「查看模型用量」可看调用、耗时及服务商实际返回的 Token 统计。
- 模型返回无效摘要时保留原记录。在工作台「更多 → 摘要历史」可预览并恢复最近 20 个旧版本，恢复不改动原文或媒体。删除记录会同时删除其历史。
- 在「内容库 → 跨记录问答」输入问题并点击「查找原文」，这一步只在本机检索。可选用本地 ONNX 模型对最多 128 个候选片段重新排序，需安装 `onnxruntime` 和 `tokenizers` 并设置 `VIDSIGHT_EMBEDDING_DIR`。不会自动下载模型，未配置时使用关键词和中文双字匹配。
- 确认勾选的来源后，点击生成回答才会将问题和所选片段发给配置的模型。点击编号可以查看引用原文；能核对到字幕时间且使用原生音视频播放器时，会定位到该处但不自动播放。原文或时间轴已改动时仅展示当时的摘录。点击「返回问答」可继续看原答案，刷新页面不会保留这次问答。未配置密钥、请求失败或引用编号无效时，页面显示本地摘录。

ASR 后端可选本地 `faster-whisper`（默认）、本地 `funasr`，或云端 ASR：云端后端调用任意 OpenAI 兼容的 `/audio/transcriptions` 接口（填写 API Base、API Key、模型名，例如 `whisper-1`），免去本地部署 ASR 模型。

知乎文章/回答通常需要登录 Cookie。设置页支持 Netscape Cookie 文件内容，也支持 `name=value; name2=value2` 格式。

## 项目结构

```text
.
├── serve                      # Web 服务启动入口
├── vidsight                   # CLI 启动入口
├── cli/                       # CLI 入口（agent/summarize/download/transcribe/ask/list/search/export/models）
├── core/                      # 转写、下载、模型库、摘要、导出等共享逻辑
│   └── models_store.py        # 统一 ASR 模型管理与完整性校验
├── platforms/                 # 各平台内容解析适配器
├── models/
│   └── manifest.json          # ASR 模型清单
├── web/
│   ├── app.py                 # FastAPI 路由、SSE、静态文件托管
│   ├── agent.py               # Agent 异步任务 API (/api/agent/*) 与 JobManager
│   ├── analysis.py            # URL 和本地文件分析编排服务
│   ├── library.py             # SQLite 内容库和归档持久化
│   ├── schemas.py             # Pydantic 请求模型、path/SSRF 校验
│   ├── summarization.py       # LLM / 本地摘要、问答、改写、字幕校对
│   ├── sync/                  # 笔记同步适配器（Notion / Obsidian / 飞书）
│   │   ├── __init__.py
│   │   ├── notion.py
│   │   ├── obsidian.py
│   │   └── feishu.py
│   └── static/                # 前端构建产物
├── frontend/
│   └── src/
│       ├── App.vue            # Vue 页面壳层
│       ├── components/        # Vue 组件（含 TranscriptPanel.vue、ReadingPanel.vue 等）
│       ├── stores/
│       │   └── app.js         # Pinia 全局状态（替代 bridge 单例）
│       ├── lib/
│       │   ├── api.js         # 前端 API 和配置读取封装
│       │   ├── content.js     # 内容展示 helper
│       │   └── debug.js       # 前端调试日志封装
│       ├── style.css          # 页面样式
│       └── tokens.css         # 设计 token
├── tests/                     # Python 测试
├── data/archives/             # 默认本地归档目录
└── .github/workflows/tests.yml
```

后端分析流程由 `web.analysis.AnalysisService` 编排。`web/app.py` 只负责接收请求、写入上传文件、输出 SSE 事件和挂载静态资源。这样 URL 解析和本地文件上传共享同一套转写、总结和入库逻辑。

全局状态使用 Pinia 管理（`frontend/src/stores/app.js`），替代了原先的三个 bridge 单例。各面板组件通过 `useAppStore()` 直接读写状态，iframe 播放器跳转等跨组件通信仍保留回调注入模式以保持对 DOM 元素的访问。

## 先看、稍后读，还是直接保存？

- **临时速览**：在首页粘贴单条链接，点输入框下方「临时速览」。本地音视频可在上传前勾选「本地文件也用临时速览」。看完可关闭丢弃，或点「保存到内容库」，直接保存这次分析的原文和摘要，不再次转写、调用模型或自动同步。相同记录已存在时打开旧记录，不覆盖原有内容。要离线保存在线媒体，再到工作台点「保存到本地」。
- **仅收藏链接**：只写入链接和本地推断的标题等信息，不访问原站。可在内容库按「待读链接」筛选，打开后再速览。对已有同链接记录只添加收藏标记。待读链接不充当跨记录问答的证据。合集请走「解析」后选择条目。
- **解析并保存 / 仅提取原文**：仍按原流程保存记录。只想拿到文字且不入库、不总结，可使用「提取文案」。粘贴后显示的是网址识别结果，不代表已联网检查。YouTube `/playlist?list=…` 和订阅源打开条目选择；`watch?v=…&list=…` 仍只处理一个视频。

速览不创建内容库记录或任务历史，不保留媒体副本，不写笔记服务。临时结果留在浏览器内存中，关闭或刷新后不可恢复；本地服务重启会使未保存的速览凭据失效。速览不是离线模式：仍会按配置访问原站、模型或转写服务，可能发生费用、临时下载或模型缓存。关闭请求不能撤回已发出的调用。上传文件请自行保管原件。

## 数据和归档

- SQLite 默认文件是项目根目录的 `library.db`。环境变量里的相对数据库、模型、归档路径均按项目根目录解析。若过去从其他目录启动并在当地保留过 `library.db`，用绝对路径指定 `VIDSIGHT_DB_PATH` 可继续使用那份库。不会自动合并多个库。
- 数据库通过 `PRAGMA user_version` 管理结构版本。现有库需要变更表、索引或触发器时，先在同目录创建并校验 `库文件名.pre-v旧版本-to-v新版本-随机串.sqlite3`。快照失败停止升级，事务失败回滚，遇到更高版本拒绝打开。新库和结构已匹配的旧库无需快照。首次升级要留足磁盘空间，快照含未加密内容，需自行妥善保管。快照不含媒体，重要资料建议另存完整备份。
- 本地归档默认保存到 `data/archives/`。
- **分析完成不等于媒体已归档。** 查看工作台播放器下方或任务中心的副本状态。全局归档设置用于新解析，重复提交旧记录不会自动下载；对已入库的在线音视频，点「保存到本地」即可从原链接重新获取媒体，不会重新转写、生成摘要或同步笔记。只保存有权保留的内容。原站已不可用、身份不匹配或缺少 `ffprobe` 等依赖时可能失败，可独立重试。状态按记录显示，不代表历史任务当时的结果。
- 副本缺失时可手动尝试在线播放、打开原网页、重新下载或重新检查。确认「移除副本」只移除当前记录独占的音视频文件，不删除文字和封面，旧版共享目录不支持此操作。本地上传不自动保留原件，请自行保存源文件。媒体流检查不保证文件每一帧完整或浏览器支持该编码。
- 后端把归档目录挂载为 `/static/archives/...`。
- 如果设置了 `VIDSIGHT_ARCHIVE_DIR`，服务启动时会使用配置的归档目录。
- 旧记录继续使用已保存的归档链接。新归档按完整记录 ID 分目录，视频保留原容器扩展名。单条删除和批量删除会清理对应的新式目录。旧式目录可能被多条记录共用，这两种删除操作会保留它们。「清空内容库」仍会删除整个内容库及归档目录下的所有子目录。
- 要一次下载多条记录，在内容库点「批量管理」，勾选记录，选 Markdown、纯文本、SRT 或 VTT，再点「导出 ZIP」。压缩包中每条记录一个所选格式的文件（Markdown 是摘要，纯文本是原文或转写）。**不打包原始视频、音频或图片，也不会更改本地归档。**

## 内容库备份与恢复

在「设置 → 备份与恢复」下载 ZIP，可选打包本地归档。旧式目录只打包记录明确引用且能确认归属的媒体，备份中的链接会改用新版目录，不修改原库。若下载或预览提示有归档引用未打包，请保留原归档并核对缺失文件。备份包括记录、转写、摘要及历史版本、收藏、置顶、文件夹和标签。浏览器配置、任务和远端同步状态及链接不随包迁移。备份包**未加密**，可能包含私人原文和媒体，请妥善保管。

仅选择可信的原始备份包，点击「验证并预览」，检查新增和跳过数量后再点「确认合并」。已有 ID 的记录及其归档会一起跳过，同名文件不会被覆盖。预览有效期 15 分钟，合并计划变化时需重新预览。整包上限 1 GiB，记录数据上限 256 MiB，单行上限 8 MiB，最多 10 万条记录和 8192 个文件。

## 笔记同步

可选功能。需要时在「设置 → 归档与同步」配置 Notion 或飞书，然后在记录工作台点「同步笔记」，把摘要发送到指定的笔记服务。也可以开启「解析完成后自动同步笔记」。如果不配置目标，解析和内容库仍可正常使用。

同一条记录向同一目标同步相同的导出内容时，Vidsight 会复用已保存的链接。导出内容或目标变化时会创建新文档，保留旧文档和在远端做的编辑。多个目标部分失败后，重试会复用此前成功目标的链接。

Notion 每批最多写入 99 块，飞书每批最多写入 50 块，长笔记自动分批。全部批次确认后才登记成功。失败后重试会从检查点继续。遇到响应超时等结果不明的情况，程序先核对远端已写内容，无法确认时会停止追加，避免重复。若创建成功却没收到文档 ID，远端仍可能留下未登记文档。升级前的旧链接可能对应截断内容，首次同步可能创建新文档。

修改标题、原文、来源链接或摘要会将此前的同步状态标记为待同步。若只有部分目标写入成功，工作台会显示已成功的目标及失败原因。

## Docker 部署

一键容器化部署，无需在服务器上安装 `ffmpeg`、`uv`、Python 或 Node：

```bash
docker compose up --build -d
```

镜像分两阶段构建：先用 Node 24 镜像编译前端，再把生成的文件拷进基于 `python:3.12-slim`、内置 `ffmpeg`、通过 `uv sync --frozen` 安装锁定依赖的运行时镜像。

端口默认只绑定宿主机本地回环（`127.0.0.1:8527`），请在运行容器的电脑上访问 `http://127.0.0.1:8527`。Docker 发布端口可能绕过 UFW 等系统防火墙；保持回环绑定，不要直接开放 8527。

### 后续更新

```bash
git pull
docker compose up --build -d
docker image prune -f   # 可选：清理旧镜像层
```

数据不受更新影响：SQLite 内容库、归档和下载的 ASR 模型（`VIDSIGHT_MODELS_DIR=/app/data/models`）都在命名卷 `vidsight-data` 中（容器内 `/app/data`），重建容器不会丢失，模型也不必重新下载。依赖层有缓存，只有 `uv.lock` 变化时才会重装依赖。回滚就是 `git checkout <旧提交>` 再重建。

### API Key 策略

默认**不向容器传入任何 LLM API Key**：每个使用者在设置页填写自己的 Key，Key 保存在各自浏览器的 localStorage 中、随请求携带，服务端不落盘。`.dockerignore` 已排除 `.env`、`*cookies.txt` 和 `*cookies*.json`，秘密不会被打进镜像。

如果部署为仅自己可访问（VPN/内网/前置认证），可以在 `docker-compose.yml` 中取消 `env_file: .env` 的注释，让服务端 Key 兜底，免去每个浏览器手动填写。

### 暴露边界

Vidsight 目前面向本机单用户，**不提供全站登录或用户隔离**。能访问到端口的人可以读写内容库、发起分析，并消耗计算资源及所配置 API Key 的额度。保持默认的回环绑定；`VIDSIGHT_AGENT_TOKEN` 不替代全站认证。

服务端会对所有写操作（POST/PUT/PATCH/DELETE）校验请求的 `Origin`/`Referer` 是否与自己看到的 `Host` 一致，不一致直接拒绝——用来挡跨站表单/CSRF 触发的写操作。如果前置了反向代理，务必确保代理把原始 `Host`（或至少一致的值）转发给后端（如 nginx 的 `proxy_set_header Host $host`），否则正常的同源请求也会被误判为跨域而拒绝。

`faster-whisper` 的 ASR 模型在首次转写时按需下载到容器内。可通过环境变量覆盖默认配置（`VIDSIGHT_LOG_LEVEL`、`VIDSIGHT_ASR_DEVICE`、`VIDSIGHT_ASR_COMPUTE_TYPE` 等，见上文「配置」一节）。

## 测试和构建

运行 Python 测试：

```bash
./run_tests.sh
```

或手动运行：

```bash
uv run pytest
```

运行前端构建：

```bash
npm run build
```

CI 会运行：

- `uv run --no-sync ruff check .`
- `uv run --no-sync pytest --cov=cli --cov=core --cov=platforms --cov=web --cov-report=term --cov-report=html`
- `npm ci`
- `npm run lint`
- `npm run typecheck`
- `npm run test`
- `npm run build`

## 开发提示

- `web/static/index.html` 和 `web/static/assets/` 是构建产物，不提交到 Git；`./serve`（有 npm 时）和 Docker 构建会自动编译。
- 修改平台解析逻辑时，优先在 `platforms/` 增加适配器测试或 fixture。
- 修改分析流程时，优先保持 `AnalysisService` 的 URL 分析和本地上传路径行为一致。
- 本项目默认面向本地运行；如果要部署到局域网或公网，需要重新评估 API Key、Cookie 和归档文件的暴露边界。

## Roadmap

- 多语言翻译：外语内容转写后生成中文摘要。
- ~~视频问答：基于当前记录上下文做问答。~~（已完成，工作台「智能问答」抽屉）
- ~~Docker：提供一键容器化部署。~~（已完成，见上文 [Docker 部署](#docker-部署)）
