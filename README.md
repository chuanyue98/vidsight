# Vidsight

Vidsight 是一个本地运行的多平台内容获取、转写和总结工具。它提供 Web 工作台和 CLI 两个入口，适合把公开视频、音频/播客、图文笔记、长篇文章、技术社区讨论与公开网页整理成可检索的知识记录。

## 快速上手（AI 助手 / 开发者）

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
- **基于上下文的智能问答**：依据当前记录的转写或正文内容回答提问。
- **播放器同步**：原文细读支持逐句点击跳转音视频播放器并随进度高亮当前句；LLM 亮点和章节引用真实时间戳（`[mm:ss]`）可点击跳转。
- **本地归档与知识库**：把视频、音频、图片、弹幕等原始资源保存到本机，提供 SQLite FTS5 全文搜索、批量删除与记录回看。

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

### 抖音用户主页导入（可选功能）

抖音的 web 接口需要 `a_bogus` 签名，用户主页本身也是 JS 反爬壳，无法用普通 HTTP 抓取。Vidsight 用可选的无头浏览器（Playwright）方案解决：让 Chromium 运行抖音自己的 JS 建立可信会话，再从页面内部翻页拉取完整视频列表（2026-08 实测可用，无需逆向签名算法）。

```bash
uv run --group playwright python -m playwright install chromium   # 一次性下载浏览器内核（~150MB）
```

之后在首页直接粘贴抖音用户主页链接（会自动识别为列表，无需手动切换模式），即可看到该用户的全部视频并勾选批量解析；“提取视频文案”页面也支持同样的列表-勾选-批量提取流程。未安装时使用该功能会给出明确的安装提示，不影响其它功能。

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

skill 通过 [Agent API](docs/agent-api.md)（`/api/agent/*`，提交 → 轮询 → 取结果）与运行中的 `./serve` 实例通信。相关环境变量：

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
| `VIDSIGHT_AGENT_TOKEN` | 无 | 可选的 Agent API (`/api/agent/*`) Bearer 鉴权 token |
| `VIDSIGHT_BASE_URL` / `VIDSIGHT_SERVER_URL` | `http://127.0.0.1:8527` | Agent Skill 读取 `VIDSIGHT_BASE_URL`；CLI 两者都读，优先使用 `VIDSIGHT_SERVER_URL` |
| `VIDSIGHT_MODELS_DIR` | `models/` | 本地 ASR 模型库目录（可覆盖） |
| `VIDSIGHT_API_TARGET` | `http://127.0.0.1:8527` | Vite 开发代理目标 |

Web 设置页（侧边栏 ⚙，独立 `/settings` 屏）按分组配置：模型服务（API Base/Key、模型、温度）、转写 ASR（开关、后端、模型、语言）、总结偏好（LLM 总结开关、要点条数 `0`=自动 5-10 条、emoji、自定义总结要求）、平台 Cookie（知乎）、归档与笔记同步（原始数据归档、Notion/Obsidian/飞书、完成后自动同步）。所有配置保存在浏览器 localStorage，随请求携带。

ASR 后端可选本地 `faster-whisper`（默认）、本地 `funasr`，或云端 ASR：云端后端调用任意 OpenAI 兼容的 `/audio/transcriptions` 接口（填写 API Base、API Key、模型名，例如 `whisper-1`），免去本地部署 ASR 模型。

知乎文章/回答通常需要登录 Cookie。设置页支持 Netscape Cookie 文件内容，也支持 `name=value; name2=value2` 格式。

## 项目结构

```text
.
├── serve                      # Web 服务启动入口
├── vidsight                   # CLI 启动入口
├── cli/                       # CLI 入口（summarize/download/transcribe/ask/list/search/export/models）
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

## 数据和归档

- 内容库使用 SQLite，默认文件是 `library.db`。
- 本地归档默认保存到 `data/archives/`。
- 后端把归档目录挂载为 `/static/archives/...`。
- 如果设置了 `VIDSIGHT_ARCHIVE_DIR`，服务启动时会使用配置的归档目录。
- 旧记录继续使用已保存的归档链接。新归档按完整记录 ID 分目录，视频保留原容器扩展名。单条删除和批量删除会清理对应的新式目录。旧式目录可能被多条记录共用，这两种删除操作会保留它们。「清空内容库」仍会删除整个内容库及归档目录下的所有子目录。
- 要一次下载多条记录，在内容库点「批量管理」，勾选记录，选 Markdown、纯文本、SRT 或 VTT，再点「导出 ZIP」。压缩包中每条记录一个所选格式的文件（Markdown 是摘要，纯文本是原文或转写）。**不打包原始视频、音频或图片，也不会更改本地归档。**

## 笔记同步

可选功能。需要时在「设置 → 归档与同步」配置 Notion 或飞书，然后在记录工作台点「同步笔记」，把摘要发送到指定的笔记服务。也可以开启「解析完成后自动同步笔记」。如果不配置目标，解析和内容库仍可正常使用。

同一条记录向同一目标同步相同的导出内容时，Vidsight 会复用已保存的链接。导出内容或目标变化时会创建新文档，保留旧文档和在远端做的编辑。多个目标部分失败后，重试会复用此前成功目标的链接。

旧版本没有保存同步链接，升级后首次同步可能再创建一份。远端已创建文档但请求中断，或飞书创建后写入正文失败时，该目标仍可能留下未登记的文档。Notion 和飞书目前分别最多同步 99 块和 50 块，超出的部分保留在本地记录中。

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
