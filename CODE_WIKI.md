# Vidsight Code Wiki

> 本文档为 [Vidsight](https://github.com/chuanyue98/vidsight) 项目的结构化代码百科，涵盖项目整体架构、主要模块职责、关键类与函数说明、依赖关系以及项目运行方式。
>
> 本文是前端 V2.4.2 时期的架构快照，不保证与当前源码一致。当前启动方式见 [README](README.md)，接口契约见 [Agent API](docs/agent-api.md)。

---

## 目录

- [1. 项目概览](#1-项目概览)
- [2. 整体架构](#2-整体架构)
- [3. 目录结构](#3-目录结构)
- [4. 核心模块详解](#4-核心模块详解)
  - [4.1 core/ — 共享核心层](#41-core--共享核心层)
  - [4.2 platforms/ — 平台抽取适配器](#42-platforms--平台抽取适配器)
  - [4.3 web/ — FastAPI Web 服务](#43-web--fastapi-web-服务)
  - [4.4 cli/ — 命令行入口](#44-cli--命令行入口)
  - [4.5 frontend/ — Vue 3 前端](#45-frontend--vue-3-前端)
- [5. 数据流与端到端流程](#5-数据流与端到端流程)
- [6. 依赖关系](#6-依赖关系)
- [7. 运行与部署](#7-运行与部署)
- [8. 测试与 CI](#8-测试与-ci)
- [9. 安全设计](#9-安全设计)
- [10. 关键设计要点](#10-关键设计要点)

---

## 1. 项目概览

Vidsight 是一个**本地运行**的多平台内容获取、转写和总结工具。它把公开视频、图文笔记、文章和本地音视频整理成可检索的知识记录，提供 Web 工作台和 CLI 两个入口。

### 核心能力

- **多平台支持**：B 站、抖音、小红书、知乎、微信、X/Twitter、网易云音乐，以及 `yt-dlp` 可解析的任意公开视频链接。
- **本地 ASR 转写**：基于 `faster-whisper`（默认）或 `funasr`，也支持任意 OpenAI 兼容的云端 ASR 接口。
- **结构化总结**：基于带时间戳的转写生成概览、要点、章节大纲、关键词、Action Items，亮点引用真实时间戳 `[mm:ss]` 可点击跳转播放器。
- **图文内容**：按原文顺序保留标题、段落、图片块；小红书图文支持图片 OCR。
- **导出与同步**：SRT/VTT/Markdown/纯文本导出，以及 Notion / Obsidian / 飞书同步。
- **智能问答**：基于当前记录转写/正文内容的 RAG 式问答。
- **本地归档**：把视频、图片、弹幕等原始资源保存到本机，挂载为 `/static/archives/...`。
- **内容库**：SQLite + FTS5 全文检索、相关度排序、批量删除与详情回看。

### 技术栈

| 层 | 技术 |
|---|---|
| 后端 | Python ≥ 3.10、FastAPI、Uvicorn、SQLite（FTS5）、httpx |
| ASR | faster-whisper（默认）、funasr（可选，~2GB torch）、云端 OpenAI 兼容 API |
| 媒体下载 | yt-dlp、ffmpeg |
| OCR | rapidocr-onnxruntime |
| 前端 | Vue 3 (`<script setup>`)、Pinia、Vue Router (hash)、Vite 8 |
| 包管理 | uv（Python）、npm（前端） |
| 容器化 | Docker 多阶段构建 |

---

## 2. 整体架构

Vidsight 采用**分层 + 适配器**架构，CLI 与 Web 双入口共享同一套核心业务层。

```
                    ┌─────────────────────────────────────┐
                    │           入口层 (Entry)             │
                    │  ┌──────────┐    ┌────────────────┐ │
                    │  │ ./vidsight│    │   ./serve      │ │
                    │  │  (CLI)   │    │  (Web Server)  │ │
                    │  └────┬─────┘    └───────┬────────┘ │
                    └───────┼──────────────────┼──────────┘
                            │                  │
                ┌───────────▼──────┐   ┌───────▼────────────┐
                │   cli/ (薄封装)   │   │  web/ (FastAPI)    │
                │ summarize/download│   │ app/agent/analysis │
                └───────┬──────────┘   │ library/summarize  │
                        │              │ sync/              │
                        │              └────────┬───────────┘
                        │                       │
                ┌───────▼───────────────────────▼───────────┐
                │           核心层 (core/)                   │
                │ textproc / net / asr / archive /          │
                │ export / ocr / models / models_store      │
                └───────▲───────────────────────▲───────────┘
                        │                       │
                ┌───────┴────────┐     ┌────────┴─────────┐
                │ platforms/     │     │   外部依赖        │
                │ resolver + 8   │     │ yt-dlp / ffmpeg  │
                │ extractors     │     │ faster-whisper   │
                │ cookies/signing│     │ rapidocr / httpx │
                └────────────────┘     └──────────────────┘
```

### 分层职责

| 层 | 包 | 职责 |
|---|---|---|
| 入口 | `./vidsight`、`./serve` | Shell 启动脚本，用 `uv` 驱动 Python |
| CLI 适配 | `cli/` | 命令分发与参数解析，薄封装 |
| Web 适配 | `web/` | FastAPI 路由、SSE、持久化、同步、Agent API |
| 核心 | `core/` | 转写、下载、摘要、导出、归档等共享逻辑 |
| 平台适配 | `platforms/` | 各平台 URL 解析与内容抽取 |
| 前端 | `frontend/` | Vue 3 SPA，多屏工作台 |
| 外部依赖 | — | yt-dlp、ffmpeg、whisper、OCR 等 |

### 关键设计原则

1. **CLI 与 Web 共享 core**：业务逻辑下沉到 `core`，CLI 只是 `core.main` 的薄封装，Web 通过 `AnalysisService` 编排。
2. **平台无关数据模型**：`ContentInfo` + `ContentItem` 是平台无关契约，平台特定字段塞进 `metadata` 字典。
3. **鸭子类型 extractor**：无抽象基类，`resolver.py` 通过 `inspect.signature` 动态发现 `match`/`extract`。
4. **统一中间表示**：字幕(`subtitle`)、歌词(`lyric`)、正文文本(`text`)、OCR 文本统一为 `list[SubtitleLine]`。
5. **懒加载**：`faster_whisper`、`funasr`、`rapidocr`、`yt_dlp`、`platforms` 全部按需 import，缺包抛带安装提示的 `VideoSummaryError`。
6. **SSE 流式 + 客户端断连感知**：长耗时 ASR/LLM 通过 SSE 推送进度，断连即取消任务避免浪费。

---

## 3. 目录结构

```text
.
├── serve                       # Web 服务启动入口（uvicorn）
├── vidsight                    # CLI 启动入口（python -m cli）
├── install_local_deps.sh       # 安装本地依赖（ffmpeg + uv + Python deps）
├── run_tests.sh                # 运行 Python 测试
├── pyproject.toml              # Python 项目配置（uv 管理）
├── uv.lock                     # Python 依赖锁定
├── package.json                # 前端依赖与脚本
├── package-lock.json
├── Dockerfile                  # 多阶段构建
├── docker-compose.yml          # 容器编排
├── vite.config.js              # Vite 构建配置
├── vitest.config.js            # Vitest 测试配置
├── eslint.config.js            # ESLint flat config
├── index.html                  # Vite HTML 入口
├── .env.example                # 环境变量示例
│
├── core/                       # 转写、下载、模型库、摘要、导出等共享逻辑
│   ├── __init__.py             # 公开 API 懒加载再导出
│   ├── main.py                 # 旧 CLI 兼容入口
│   ├── models.py               # SubtitleLine、异常基类
│   ├── models_store.py         # 统一 ASR 模型管理与校验
│   ├── textproc.py             # URL 规范化、文本清洗、抽取式摘要
│   ├── net.py                  # HTTP 抓取、yt-dlp 命令、媒体下载
│   ├── asr.py                  # 三后端 ASR（faster-whisper/funasr/cloud）
│   ├── archive.py              # 本地归档（视频/图片/封面）
│   ├── export.py               # SRT/VTT/Markdown/Text 导出
│   └── ocr.py                  # rapidocr 封装
│
├── platforms/                  # 各平台内容解析适配器
│   ├── __init__.py             # 导出 resolve_content
│   ├── base.py                 # ContentInfo / ContentItem 数据模型
│   ├── resolver.py             # 顺序匹配调度器
│   ├── collections.py          # 合集/收藏夹解析
│   ├── cookies.py              # 4 级优先级 cookie 管理
│   ├── signing.py              # 可插拔请求签名钩子
│   ├── htmlblocks.py           # HTML → 结构化块解析
│   └── extractors/
│       ├── __init__.py         # 共享工具 extract_script_json
│       ├── bilibili.py
│       ├── douyin.py
│       ├── netease.py
│       ├── twitter.py
│       ├── weixin.py
│       ├── xiaohongshu.py
│       ├── ytdlp.py            # 兜底通用 extractor
│       └── zhihu.py
│
├── web/                        # FastAPI Web 服务
│   ├── __init__.py
│   ├── app.py                  # 主应用、路由、CSRF 中间件、生命周期
│   ├── agent.py                # Agent API + JobManager
│   ├── analysis.py             # AnalysisService 编排（SSE）
│   ├── library.py              # SQLite 持久层（含 FTS5）
│   ├── schemas.py              # Pydantic 请求模型 + SSRF 校验
│   ├── summarization.py        # LLM 调用、摘要/问答/改写/校对
│   ├── static/                 # 前端构建产物（gitignore）
│   └── sync/
│       ├── __init__.py         # sync_analysis 分发器
│       ├── notion.py
│       ├── obsidian.py
│       └── feishu.py
│
├── cli/                        # CLI 命令行入口（8 个子命令）
│   ├── __init__.py
│   ├── __main__.py             # 命令分发（懒加载各子命令）
│   ├── client.py               # 运行中服务 HTTP 委托客户端
│   ├── summarize.py            # summarize 子命令
│   ├── download.py             # download 子命令
│   ├── transcribe.py           # transcribe 子命令
│   ├── ask.py                  # ask 子命令
│   ├── export_cmd.py           # export 子命令
│   ├── list_cmd.py             # list 子命令
│   ├── models.py               # models 子命令
│   └── search.py               # search 子命令
│
├── frontend/                   # Vue 3 前端
│   └── src/
│       ├── main.js             # 应用入口
│       ├── App.vue             # 根组件（多屏容器）
│       ├── router.js           # Vue Router（hash history）
│       ├── stores/app.js       # Pinia 全局状态
│       ├── components/         # 13 个 Vue 组件
│       ├── lib/                # API 客户端、工具函数
│       └── *.css               # 样式（tokens/components/panels/base）
│
├── tests/                      # Python 测试（含单元测试与 e2e 测试）
├── scripts/                    # 构建辅助脚本
├── skills/vidsight/SKILL.md    # Agent Skill 定义
├── docs/                       # 设计文档与 incident 记录
└── public/                     # Vite 公共资源
```

---

## 4. 核心模块详解

### 4.1 core/ — 共享核心层

`core` 是 Vidsight 的业务核心，提供从 URL 解析、字幕提取、ASR 转写、文本摘要到内容归档的完整能力。各模块刻意保持职责单一，`__init__.py` 把所有公开 API 集中再导出。

#### 4.1.1 数据模型 — [models.py](core/models.py)

| 名称 | 类型 | 说明 |
|---|---|---|
| `SubtitleLine` | `@dataclass` | 字幕行统一载体：`start: float`、`end: float`、`text: str` |
| `VideoSummaryError` | `RuntimeError` | 全包通用运行时错误基类 |
| `MissingSubtitleError` | `VideoSummaryError` | 找不到可用字幕/文本的错误 |

#### 4.1.2 文本处理 — [textproc.py](core/textproc.py)

纯函数式文本处理模块，仅依赖 stdlib + `core.models`，避免拖入 HTTP/yt-dlp/Whisper。

**关键常量**：
- `STOPWORDS: set[str]` — 中文停用词集合（约 30 个），用于 `tokenize` 过滤。

**关键函数**：

| 函数 | 签名 | 说明 |
|---|---|---|
| `clean_text` | `(value: str) -> str` | `html.unescape` → 去 HTML 标签 → 折叠空白 |
| `normalize_url` | `(url: str) -> str` | 从分享文本抽 URL，还原终端转义的 query 字符 |
| `is_douyin_url` | `(url: str) -> bool` | 判断是否 douyin.com 域 |
| `format_time` | `(seconds: float) -> str` | 秒 → `MM:SS` |
| `transcript_lines_to_text` | `(lines) -> str` | 字幕行 → 纯文本（`\n` 拼接） |
| `transcript_lines_to_timestamped_text` | `(lines) -> str` | 字幕行 → `[MM:SS-MM:SS] text` |
| `transcript_lines_to_prompt_text` | `(lines) -> str` | 字幕行 → `[MM:SS] text`（喂 LLM，让其回显时间戳） |
| `load_transcript_file` | `(path: str) -> list[SubtitleLine]` | 读 UTF-8 文件 → clean_text → 单元素列表 |
| `split_sentences` | `(text: str) -> list[str]` | 按 `。！？!?；;\n` 切句，回退按 `,，` 切 |
| `tokenize` | `(text: str) -> list[str]` | 中文 2-gram + 英文整词，过滤停用词 |
| `sentence_scores` | `(sentences) -> list[tuple[int, float]]` | TextRank 风格句子打分（归一词频 + 句长加权） |
| `summarize` | `(lines, bullet_count, video_duration=None) -> dict` | 入口摘要：bullets + keywords + outline + chars |
| `extract_keywords` | `(text, limit=12) -> list[str]` | 中英 n-gram 关键词抽取，去重 + 剪枝 |
| `build_outline` | `(lines, video_duration=None) -> list[tuple]` | 按时长分桶取代表句，最多 8 桶 |
| `build_document_outline` | `(text, sections=None, max_sections=8) -> list[dict]` | 纯文本文档大纲（无时间轴） |
| `render_summary` | `(info, result, source) -> str` | 渲染最终 Markdown 摘要 |

#### 4.1.3 网络与下载 — [net.py](core/net.py)

HTTP 抓取、`yt-dlp` 命令构造与媒体下载。

**关键常量**：
- `USER_AGENT` — 默认 Chrome/124 UA
- `MAX_IMAGE_DOWNLOAD_BYTES = 20 * 1024 * 1024` — 单图 20MB 上限
- `_DOWNLOAD_CHUNK = 65536` — 流式下载块大小

**关键函数**：

| 函数 | 说明 |
|---|---|
| `ytdlp_request_args(url, user_agent=USER_AGENT)` | 按域名追加 yt-dlp 参数（B 站/抖音/Twitter 加 Referer） |
| `should_write_danmaku(url) -> bool` | B 站/b23.tv 返回 True（是否下载弹幕） |
| `build_ytdlp_download_command(url, *, output_template, format_selector, write_danmaku=False)` | 组装下载命令 |
| `build_ytdlp_metadata_command(url, user_agent=USER_AGENT)` | 组装 `--dump-single-json` 元数据命令 |
| `yt_dlp_command() -> list[str]` | 优先 `python -m yt_dlp`，回退 PATH 查找 |
| `require_command(name, install_hint) -> str` | `shutil.which` + venv 回退查找 |
| `fetch_text(url, referer=None, headers=None) -> str` | 拒绝非 http/https（防 SSRF），urllib 抓取 |
| `run_command(command, error_prefix)` | `subprocess.run(check=True)`，错误包装为 `VideoSummaryError` |
| `download_audio(url, work_dir) -> Path` | 下载音频，返回最大候选文件 |
| `download_video_and_audio(url, work_dir) -> tuple[Path, Path]` | 下载视频+音频，B 站自动弹幕 |
| `stream_download(url, dest, *, headers=None, max_bytes=..., timeout=30)` | 流式分块下载，超 max_bytes 抛错 |
| `download_image(url, work_dir, filename=None) -> Path` | 基于 `stream_download` 的便利封装 |

#### 4.1.4 ASR 转写 — [asr.py](core/asr.py)

支持三种后端：本地 `faster-whisper`、本地 `funasr`（子进程协议）、云端 OpenAI 兼容 ASR。

**关键配置**：
- `VIDSIGHT_ASR_DEVICE`（默认 `auto`）、`VIDSIGHT_ASR_COMPUTE_TYPE`（默认 `auto`）
- `_MAX_CACHED_WHISPER_MODELS = 2` — Whisper 模型 LRU 缓存上限
- `_FUNASR_IDLE_TIMEOUT = 300`、`_FUNASR_READ_TIMEOUT = 1800`

**关键类**：

`_FunASRWorker` — 以子进程常驻运行的 funasr，通过 stdin/stdout「每行一个 JSON」协议通信。方法：`_ensure_alive()`、`_read_stdout_line(timeout)`（带超时 readline）、`transcribe(audio_path, model_id) -> list[dict]`、`close()`。模块级单例 `_FUNASR_WORKER` + `atexit.register(close_funasr_worker)`。

**关键函数**：

| 函数 | 说明 |
|---|---|
| `normalize_backend(value) -> str` | 别名归一为 `funasr` / `cloud` / `faster-whisper` |
| `select_asr_model(duration, language, backend, model=None) -> str` | 按时长自动选 Whisper 模型（`<120s→tiny`、`<600s→base`、`<1800s→small`、`<3600s→medium`、否则 `large-v3-turbo`） |
| `transcribe_audio(audio_path, work_dir, model, language, progress_callback=None, backend="faster-whisper", api_base="", api_key="") -> list[SubtitleLine]` | 统一转写入口，按 backend 分派 |
| `get_whisper_model(model) -> Any` | 懒加载 + LRU 缓存 `WhisperModel` |
| `transcribe_with_funasr(...)` | 通过 `_FunASRWorker` 转写 |
| `normalize_asr_api_base(api_base) -> str` | 校验协议、自动补 `/v1` |
| `transcribe_with_cloud_asr(...)` | POST `{api_base}/audio/transcriptions`，httpx 600s 超时 |
| `normalize_asr_language(language) -> str \| None` | `auto/空→None`，别名归一（`中文/zh-cn→zh`） |
| `transcribe_video_url(url, work_dir, keep_files, model, language, ...)` | URL 转写：下载音频 → transcribe_audio |
| `transcribe_local_file(file_path, work_dir, model, language, ...)` | 本地文件转写 |

#### 4.1.5 归档 — [archive.py](core/archive.py)

把原始内容归档到本地，生成 `/static/archives/...` 路径。

| 函数 | 说明 |
|---|---|
| `archive_content(url, platform, external_id, images=None, archive_base_dir=None, existing_video=None) -> dict` | 归档视频（bilibili/douyin/ytdlp/twitter）与图片（仅 http/https）；返回 `{files, platform, images, image_map}` |
| `archive_cover(cover_url, external_id, referer=None, archive_base_dir=None) -> str \| None` | 下载封面图，扩展名限白名单，已存在则跳过 |

**安全**：`_safe_id` 过滤危险字符防目录穿越；拒绝 `file://` 协议；`stream_download` 有字节上限。

#### 4.1.6 导出 — [export.py](core/export.py)

| 函数 | 说明 |
|---|---|
| `to_srt(lines) -> str` | 转 SRT（`HH:MM:SS,mmm`） |
| `to_vtt(lines) -> str` | 转 WebVTT（`HH:MM:SS.mmm`，首行 `WEBVTT`） |
| `to_text(data) -> str` | 纯文本：标题 + 作者 + URL + plain_text |
| `to_markdown(data) -> str` | 结构化 Markdown：Overview / Key Highlights / Chapter Outline / Keywords / Action Items |

无第三方依赖，`_format_time` 用单次总毫秒数进位避免 `59.9997s → ...,1000` 非法值。

#### 4.1.7 OCR — [ocr.py](core/ocr.py)

基于 `rapidocr-onnxruntime` 的轻量封装。

| 函数 | 说明 |
|---|---|
| `ocr_image(image_path: Path) -> str` | 单图 OCR，文件不存在返回 `""` |
| `ocr_images(image_paths: list[Path]) -> str` | 多图 OCR，`\n\n` 分隔 |

懒加载 `RapidOCR()` 单例，缺包抛带安装提示的 `VideoSummaryError`。

#### 4.1.8 CLI 编排 — [main.py](core/main.py)

| 函数 | 说明 |
|---|---|
| `build_parser() -> argparse.ArgumentParser` | 构造 `vidsight summarize` 参数解析器（`url`、`--transcript-file`、`--bullets`、`--output`、`--no-asr`、`--asr-model`、`--asr-language`、`--work-dir`、`--keep-files`） |
| `main(argv) -> int` | CLI 主流程：解析 → `resolve_content` → 取字幕（无字幕则 `transcribe_video_url`）→ `summarize` → `render_summary` |

#### 4.1.9 包导出 — [__init__.py](core/__init__.py)

集中再导出各子模块的公开符号，按分组：`models`、`textproc`、`net`、`asr`、`archive`、`cli`。便于 `from core import X` 旧调用方式。

---

### 4.2 platforms/ — 平台抽取适配器

多平台内容抽取子系统，将用户输入的 URL 解析为统一的 `ContentItem`。采用「按域名匹配 + 单一抽取函数」设计，每个平台一个 extractor 模块，通过 `resolver.py` 顺序匹配。

**抽取器执行顺序**：`douyin → bilibili → xiaohongshu → weixin → zhihu → netease → twitter → ytdlp`（ytdlp 兜底，匹配所有 http/https）。

#### 4.2.1 数据模型 — [base.py](platforms/base.py)

`@dataclass ContentInfo` — 视频/文章元信息（平台无关）：
- `title`、`content_type`（`video`/`article`/`note`/`answer`/`post`）、`external_id`、`author`、`owner`、`description`、`pic`、`owner_pic`、`duration`、`embed_url`、`metadata: dict`（平台特定字段）

`@dataclass ContentItem` — 抽取结果完整载体：
- `platform`、`info: ContentInfo`、`source_url`、`media_url`、`embed_url`、`images`、`blocks`（结构化正文块）、`transcript: list[SubtitleLine]`、`transcript_source`（`subtitle`/`lyric`/`text`）、`requires_asr`

辅助函数：`extract_text_content`（其余 HTML/块解析位于 `platforms.htmlblocks`）。

#### 4.2.2 调度器 — [resolver.py](platforms/resolver.py)

```python
def resolve_content(url: str, raw_cookies: str | None = None) -> ContentItem
```

1. `normalize_url(url)` 规范化
2. 依次 `extractor.match(normalized)` 找首个命中
3. **`inspect.signature` 检测 `extract` 是否接受 `raw_cookies`**，按需传入
4. 全未命中抛 `VideoSummaryError("暂不支持该链接...")`

#### 4.2.3 横切关注点

**[cookies.py](platforms/cookies.py)** — 4 级优先级 cookie 管理：
显式 `raw_cookies` 参数 > 运行时内存存储 > 平台特定环境变量文件 > 通用环境变量文件（`VIDSIGHT_COOKIE_FILE`）。

| 函数 | 说明 |
|---|---|
| `set_cookies(platform, raw_cookies)` | 运行时注入（覆盖 env 文件） |
| `clear_cookies(platform=None)` | 清除运行时 cookie |
| `cookie_header(platform, raw_cookies=None) -> str` | 按 4 级优先级返回扁平 `name=value; ...` 头 |
| `parse_cookie_header(raw_cookies) -> str` | 解析 Netscape cookie 文件或扁平字符串 |

**[signing.py](platforms/signing.py)** — 可插拔请求签名钩子（预留接口，当前 no-op）：

```python
Signer = Callable[[dict, str], dict]  # (params, url) -> params_to_send
def register_signer(platform, signer) -> None
def sign(platform, params, url="") -> dict  # 无 signer 时原样返回
```

**[htmlblocks.py](platforms/htmlblocks.py)** — HTML → 结构化块解析（`heading` / `text` / `image`），基于 `HTMLParser`，保留阅读顺序，处理懒加载图片（`data-original` / `data-src` / `src`）。

| 函数 | 说明 |
|---|---|
| `html_to_blocks(content_html) -> list[dict]` | HTML → 块列表 |
| `blocks_to_text(blocks) -> str` | 块 → 纯文本 |
| `blocks_to_sections(blocks) -> list[dict]` | 按前导 heading 分组为 `{title, text}` |
| `images_from_blocks(blocks) -> list[str]` | 去重提取所有 image src |

**[collections.py](platforms/collections.py)** — 合集/收藏夹解析（知乎收藏夹、抖音用户主页，以及 `/api/playlist/resolve` 中的小红书个人主页与播放列表支持）：

```python
def resolve_collection(url, raw_cookies=None) -> list[dict] | None
```

返回扁平条目列表 `{title, url, duration, thumbnail, platform}`。

#### 4.2.4 抽取器一览

下表汇总 8 个 extractor 的关键特性：

| 平台 | URL 匹配 | content_type | transcript_source | requires_asr | 特殊处理 |
|---|---|---|---|---|---|
| [bilibili](platforms/extractors/bilibili.py) | `b23.tv` / `*.bilibili.com` + `/video/` | `video` | `subtitle` | False/True | 官方 API 取字幕；BV/av 号；分 P `?p=N`；`_CaptureRedirect` 解 b23 短链 |
| [douyin](platforms/extractors/douyin.py) | `is_douyin_url` | video/article/note | 无/text | True/False | 三态分支（视频/图文/长文章）；签名钩子；API 失败回退分享页；播放 URL 缓存（TTL 300s） |
| [xiaohongshu](platforms/extractors/xiaohongshu.py) | `xiaohongshu.com` / `xhslink.com` | video/note | 无/text(含OCR) | True/False | 桌面 UA 强制；INITIAL_STATE 解析；图片 URL 多场景优选；图文 OCR（最多 20 张） |
| [weixin](platforms/extractors/weixin.py) | `mp.weixin.qq.com` | article | text | False | `#js_content` 嵌套深度计数提取；article_id 跨 URL 形态稳定 |
| [zhihu](platforms/extractors/zhihu.py) | `*.zhihu.com`（排除 `link.`） | answer/article | text | False | 接受 `raw_cookies`；两步 `/udid` 取 `d_c0`；gzip 解压；403 反爬识别；收藏夹分页（上限 500/60 页） |
| [netease](platforms/extractors/netease.py) | `music.163.com` / `163cn.tv` | video | lyric | False | 把音乐当视频；LRC 歌词作字幕；`parse_lrc` 支持多时间戳行 |
| [twitter](platforms/extractors/twitter.py) | `TWITTER_HOSTS` + status id | video/article/post | 无/text | True/False | 四层回退：yt-dlp → syndication → fxtwitter → OG meta；article 检测；头像升级 |
| [ytdlp](platforms/extractors/ytdlp.py) | 任意 http/https | video | 无 | True | 兜底通用；`--dump-single-json`；`extract_playlist` 解播放列表 |

**Extractor 接口契约**（鸭子类型，无抽象基类）：

| 函数 | 必需 | 签名 |
|---|---|---|
| `match` | 是 | `match(url: str) -> bool` |
| `extract` | 是 | `extract(url: str, raw_cookies: str \| None = None) -> ContentItem` |
| `match_collection` | 否 | `match_collection(url: str) -> bool` |
| `extract_collection` | 否 | `extract_collection(url, raw_cookies=None) -> list[dict]` |

**共享工具** — [extractors/__init__.py](platforms/extractors/__init__.py) 提供 `extract_script_json(html, prefix_pattern, raw_processor=None)`，从 HTML `<script>` 提取嵌入 JSON，核心鲁棒性：遍历每个 `</script>` 边界返回首个能 `json.loads` 成功的载荷（避免 JSON 内含字面 `</script>` 时提前截断）。

---

### 4.3 web/ — FastAPI Web 服务

基于 FastAPI 的视频/图文内容摘要与笔记同步服务。通过解析平台链接或本地上传，调用 ASR + LLM 生成结构化摘要，落库 SQLite，支持导出与同步。

#### 4.3.1 主应用 — [app.py](web/app.py)

- 创建 FastAPI `app`（`title="Video Summarizer"`，带 `lifespan`）
- 手动加载 `.env`（不依赖 python-dotenv）
- 注册 CSRF 中间件 `RejectCrossOriginWritesMiddleware`
- lifespan 中初始化 SQLite、归档目录、`JobManager` 持久化、复用 httpx 客户端
- 挂载静态文件（`/static`、`/static/archives`）
- 通过 `app.include_router(agent_router)` 挂载 Agent 子路由

**关键类**：

`RejectCrossOriginWritesMiddleware(BaseHTTPMiddleware)` — 对 `POST/PUT/PATCH/DELETE` 校验 `Origin`/`Referer` 的 netloc 与 `Host` 一致，不一致返回 403；opaque origin（`null`）视为不匹配。防范无登录场景跨站 form CSRF。

**关键函数**：

| 函数 | 说明 |
|---|---|
| `async lifespan(_)` | `init_db` → `prepare_archive_dir` → `job_manager.configure_persistence` → `recover_after_restart` → 创建 `_HTTPX_CLIENT` |
| `build_analysis_service() -> AnalysisService` | 工厂，注入 `AnalysisDependencies` |
| `prepare_video_content_stream(request, config, background_tasks)` | 返回 SSE `StreamingResponse` |
| `_export_response(content, title, ext, media_type)` | 通用导出响应（RFC 5987 风格 Content-Disposition） |
| `_annotate_in_library(items)` | 给播放列表候选项打 `in_library` 标记 |
| `load_analysis_detail(id)` | 包装 `repo_load_analysis_detail`，未找到抛 404 |
| `init_db()` / `prepare_archive_dir()` / `save_analysis(payload)` | `web.library` 薄封装 |

**用户面向 API 路由**：

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/` | 返回 `static/index.html` |
| GET | `/api/config` | 返回 `{has_env_api_key, has_env_asr_api_key}`（不返回 key 本身） |
| POST | `/api/analyze` | 流式 SSE 分析 URL（核心入口） |
| POST | `/api/analyze/local` | multipart 上传本地文件 → 流式 SSE 分析 |
| POST | `/api/analyses/{id}/resummarize` | 从已存 `lines_json` 重做摘要 |
| POST | `/api/analyses/{id}/reanalyze` | 基于 `source_url` 重新提交后台 job |
| POST | `/api/analyses/{id}/retranscribe` | 同上，强制 `force_asr=True` |
| POST | `/api/analyses/{id}/ask` | 单记录 QA |
| POST | `/api/analyses/{id}/sync` | 同步到 Notion/Obsidian/飞书 |
| POST | `/api/analyses/{id}/rewrite` | LLM 改写摘要（返回预览） |
| POST | `/api/analyses/{id}/rewrite/commit` | 提交预览落库 |
| POST | `/api/analyses/{id}/proofread` | LLM 校对字幕 |
| POST | `/api/models/list` | 列出 OpenAI 兼容 `/models` |
| GET | `/api/analyses` | 分页 + FTS/LIKE 检索（`q`/`source`/`date_range`/`category`/`limit`/`offset`） |
| DELETE | `/api/analyses` | 批量删除（含归档） |
| DELETE | `/api/analyses/all/clear` | 清空全部 |
| GET | `/api/analyses/{id}` | 单条详情 |
| DELETE | `/api/analyses/{id}` | 删除单条 |
| GET | `/api/analyses/{id}/export/{format}` | 导出（markdown/srt/vtt/text） |
| POST | `/api/analyses/export/batch` | 批量 zip 导出（最多 200 条） |
| POST | `/api/playlist/resolve` | 解析播放列表/收藏夹/单条 |
| POST | `/api/transcript/extract` | 流式 SSE 提取文案（支持纯文本 / 带时间戳 / SRT） |
| GET | `/api/models` | 查看本地 ASR 模型清单与安装状态 |
| POST | `/api/models/install` | 启动指定 ASR 模型下载任务 |
| POST | `/api/models/remove` | 删除已下载的 ASR 模型文件 |
| GET | `/api/media-proxy` | 仅 `platform=douyin`，防盗链媒体代理 |

#### 4.3.2 Agent API — [agent.py](web/agent.py)

为自治 Agent（Claude Code 等）设计的异步任务驱动接口，前缀 `/api/agent`。

**关键类**：

`UploadTooLargeError(Exception)` — 上传超限异常。

`JobManager` — 内存任务表 + 持久化层，协调后台 ASR/LLM：

- 属性：`_jobs`（内存）、`_active_tasks`、`_db_path`、`_semaphore: asyncio.Semaphore`（`VIDSIGHT_AGENT_MAX_JOBS` 默认 2）
- 主要方法：
  - `configure_persistence(db_path)` / `recover_after_restart()`（重启后 queued/running 标 error）
  - `_persist(job_id)` / `_persist_now(job_id)` / `_persist_throttled(job_id)`（2s 节流）
  - `clean_old_jobs()`（完成超 1h 清理）
  - `submit_job(config, ...) -> str`（生成 uuid4，创建 task 走 `_run_job`）
  - `get_job(job_id)` / `cancel_job(job_id)`
  - `_handle_job_event(job_id, event) -> bool`（把 AnalysisService 事件流应用到 job 状态）
  - `_run_job(job_id, config, ...)`（拿 semaphore，30 分钟硬上限，处理 Timeout/Cancel/异常）

**关键函数**：
- `max_upload_bytes() -> int` — 读 `VIDSIGHT_MAX_UPLOAD_BYTES`（默认 2 GiB）
- `stream_upload_to_tempfile(file, limit, suffix="") -> tuple[Path, hashlib._Hash]` — 分块读上传 + sha256
- `verify_agent_token(request, authorization=Header(None))` — Depends 依赖：无 env token 放行；同源浏览器放行；否则要求 `Bearer <token>` 且 `secrets.compare_digest` 通过

**Agent 路由**：

| 方法 | 路径 | 状态码 | 用途 |
|---|---|---|---|
| POST | `/api/agent/analyze` | 202 | 提交 URL 后台分析任务，返回 `{job_id}` |
| POST | `/api/agent/analyze/local` | 202 | multipart 上传 → 后台任务 |
| GET | `/api/agent/jobs/{job_id}` | 200 | 轮询状态（`queued`/`running`/`done`/`cancelled`/`error`） |
| DELETE | `/api/agent/jobs/{job_id}` | 202 | 取消任务 |

#### 4.3.3 分析编排 — [analysis.py](web/analysis.py)

`AnalysisService` 把「解析 → 封面归档 → ASR → 摘要 → 落库 → 后台归档 → 后台同步」串成异步事件流（SSE）。同时服务于前端 SSE 和 Agent 后台 job。

**关键类**：

- `ClientDisconnected(VideoSummaryError)` — 标记 SSE 客户端断开
- `_ASRProgress` — 线程安全进度存储（`current`、`total`、`lock`）
- `AnalysisDependencies` (`@dataclass`) — 依赖注入容器，字段均为 `Callable`：`resolve_content`、`summarize_with_llm`、`summarize_locally`、`save_analysis`、`update_archive`、`update_analysis_pic`

**关键函数**：

| 函数 | 说明 |
|---|---|
| `build_entry_id(platform, info) -> str` | 命名空间化主键：`{platform}:{external_id}`；bilibili 多 P 加 `:p{page_no}` |
| `_sync_request_from_config(config) -> SyncRequest` | 从 AnalyzeRequest 抽取同步字段 |
| `sse_message(event: dict) -> str` | 格式化为 `data: <json>\n\n` SSE 帧 |

**`AnalysisService` 主要方法**：

- `async analyze_url(config, background_tasks, request=None) -> AsyncIterator[dict]` — URL 分析主流程（事件流）
- `async analyze_local_file(*, file_path, filename, config, digest, background_tasks, request=None)` — 本地文件分析
- `_run_local_asr(file_path, config, progress_callback=None) -> list[SubtitleLine]`
- `_run_remote_asr(content, entry_id, config, progress_callback=None) -> tuple[list[SubtitleLine], str \| None]`
- `async _summarize_and_save(*, info, lines, source, config, video_extra, transcript_extra) -> dict`
- `archive_task(url, platform, external_id, images, entry_id, existing_video_path=None)` — 后台归档
- `cover_task(cover_url, referer, external_id, entry_id)` — 后台封面归档

**编排流程**：

```
resolve_content ─▶ archive_cover (前置) ─▶ [requires_asr?] _run_remote_asr / _run_local_asr
                                            │
                                            ▼
                              _summarize_and_save (LLM or local)
                                            │
              ┌─────────────────────────────┼─────────────────────────────────┐
              ▼                             ▼                                 ▼
        save_analysis             archive_task (bg)              sync_analysis (bg, optional)
       (sync, repo)             update_archive (repo)         update_analysis_sync_status (repo)
```

**SSE 断连感知**：ASR 轮询循环中检测 `request.is_disconnected()`，命中即 `future.cancel()` + 抛 `ClientDisconnected`，避免继续浪费 LLM/ASR。

#### 4.3.4 SQLite 持久层 — [library.py](web/library.py)

维护 `analyses` 主表 + `analyses_fts` FTS5 虚表 + `analysis_jobs` 表。

**数据库 Schema（核心表 `analyses`）**：

| 列 | 类型 | 说明 |
|---|---|---|
| id | TEXT PK | `platform:external_id[:p{n}]` 或完整 64 位 `local_<sha256>` |
| title / owner / owner_pic / description / pic | TEXT | 元信息 |
| duration | INTEGER | 秒 |
| source_url / embed_url | TEXT | |
| source | TEXT | `asr` / 平台字幕源标识 |
| platform / media_url / external_id | TEXT | |
| images_json / blocks_json | TEXT | JSON |
| plain_text / timestamped_text / lines_json | TEXT | 字幕数据 |
| summary / archive_json | TEXT | JSON |
| content_type | TEXT | `video/note/article/answer/post` |
| sync_status / sync_error / sync_platforms | TEXT | 同步状态 |
| category | TEXT | 计算得出（如"B站视频"） |
| created_at | TIMESTAMP | 默认 `CURRENT_TIMESTAMP` |

**FTS5 虚表**（`trigram` tokenizer，镜像 `title/owner/description/plain_text/summary` 列，3 个触发器同步）：
```sql
CREATE VIRTUAL TABLE IF NOT EXISTS analyses_fts USING fts5(
    title, owner, description, plain_text, summary,
    content='analyses', content_rowid='rowid', tokenize='trigram'
);
```
FTS5/trigram 不可用时静默降级到 LIKE 检索。

**`analysis_jobs` 表**：`id`、`status`、`message`、`step`、`video_json`、`record_id`、`error`、`created_at`、`completed_at`。

**关键函数**：

| 函数 | 说明 |
|---|---|
| `_connect(db_path)` | 上下文管理器：WAL 模式 + busy_timeout 5000 |
| `init_db(db_path)` | 建表 + 迁移列（容错 ALTER） + 建索引 + FTS + jobs |
| `save_analysis(payload, db_path)` | `INSERT ... ON CONFLICT DO UPDATE`，`archive_json` 用 COALESCE 保留 |
| `update_archive(entry_id, archive_data, db_path)` | 写 archive_json + 重写 blocks/images URL |
| `existing_analysis_ids(ids, db_path) -> set[str]` | 分块（chunk_size=999）查询已存在主键 |
| `load_analysis_record(id, db_path) -> dict` | 未找到抛 `AnalysisNotFound` |
| `update_analysis_summary / pic / transcript / sync_status` | 各字段更新 |
| `list_analyses(db_path, q="", source="", date_range="", category="", limit=24, offset=0)` | q ≥3 字符走 FTS5 + bm25 排序，否则 LIKE |
| `delete_analyses(ids, db_path, archive_dir)` | 分块 500 一批 DELETE + 删归档 |
| `clear_all_analyses(db_path, archive_dir)` | 全表 DELETE + 递归删归档子目录 |
| `load_analysis_detail(id, db_path)` | 完整详情组装 |
| `infer_platform(source_url, stored_source=None)` | 按 `PLATFORM_DOMAINS` 匹配 |
| `save_job / load_job / delete_expired_jobs / mark_incomplete_jobs_interrupted` | Agent job 持久化 |

#### 4.3.5 请求模型 — [schemas.py](web/schemas.py)

**默认值常量**：
- `DEFAULT_API_BASE = "https://api.deepseek.com/v1"`
- `DEFAULT_MODEL = "deepseek-chat"`
- `DEFAULT_ASR_BACKEND = "faster-whisper"`
- `DEFAULT_ASR_API_BASE = "https://api.openai.com/v1"`

**SSRF 防护函数**：
- `get_allowed_api_bases() -> tuple[str, ...] | None` — 读 `VIDSIGHT_ALLOWED_API_BASES` 白名单
- `validate_api_base(api_base) -> str` — 校验 http(s) + 主机与白名单
- `resolve_api_key(client_key, api_base="") -> str` — 客户端 key 优先；仅默认 base 才回退 env key（防 env key 外泄到第三方）
- `resolve_asr_api_key(client_key, api_base="")` — 同上

**Pydantic 模型**：`AnalyzeRequest`、`AskRequest`、`SyncRequest`、`RewriteRequest`、`RewriteCommitRequest`、`ProofreadRequest`、`ModelListRequest`、`DeleteRequest`、`ReanalyzeRequest`、`PlaylistResolveRequest`。

`AnalyzeRequest` 关键校验：
- `@field_validator("work_dir")` — 拒绝路径穿越与系统目录（`/etc /usr /bin ...`）
- `@field_validator("api_base")` / `asr_api_base` — 调 `validate_api_base`
- `effective_api_key()` / `effective_asr_api_key()` — 解析最终 key

#### 4.3.6 LLM 摘要 — [summarization.py](web/summarization.py)

封装 OpenAI 兼容 `/chat/completions` 调用（含重试/退避）、长文本 map-reduce 摘要、单记录问答、摘要改写、字幕校对、本地兜底摘要。

**关键常量**：
- `DOCUMENT_TYPES = {"article","answer","note","post"}`
- `TIMESTAMP_MARK_RE = re.compile(r"\[\d{1,3}:\d{2}(?::\d{2})?\]")` — 匹配 `[mm:ss]`
- `MAX_SUMMARY_CHUNKS = 60` — 分段上限

**关键函数**：

| 函数 | 说明 |
|---|---|
| `normalize_api_base(api_base) -> str` | 去尾斜杠、截 `/chat/completions`、补 `/v1` |
| `extract_json_object(text) -> dict` | 剥 ```json fence → 取首个 `{` 到末 `}` → json.loads，失败走 `_repair_truncated_json` |
| `_repair_truncated_json(fragment) -> str` | 字符级状态机修复被 max_tokens 截断的 JSON |
| `_backoff_sleep(attempt, retry_after)` | 优先 Retry-After，否则 `min(2**attempt, 30)` 指数退避 |
| `openai_chat_completion(api_base, api_key, model, messages, temperature, max_tokens, timeout=60.0, max_retries=3) -> str` | urllib POST，429/5xx 退避重试 |
| `list_openai_models(api_base, api_key, timeout=15.0) -> list[str]` | GET `/models` |
| `chunk_text(text, chunk_chars) -> list[str]` | 按句末标点切句累加到上限 |
| `is_document(info) -> bool` | `content_type in DOCUMENT_TYPES` |
| `_summarize_long(info, chunks, config) -> dict` | Map-Reduce：每 chunk 独立总结后 merge |
| `_build_summary_prompt(info, full_transcript, config) -> tuple[str, str]` | 图文/视频分两路，视频要求 key_points 带 `[mm:ss]` |
| `_call_llm_and_parse(merged_prompt, kind_label, config, info) -> dict` | 调 LLM + extract_json_object，失败回退 |
| `summarize_with_llm(info, transcript_text, config) -> dict` | 主入口：chunk → 单次或 map-reduce |
| `answer_question(title, transcript_text, question, history, config) -> tuple[str, bool]` | RAG 问答（系统提示「只能依据内容回答」） |
| `summarize_locally(info, lines) -> dict` | 无 LLM 兜底：`core.summarize` + `build_document_outline` |
| `rewrite_summary(title, current_summary, style, custom_prompt, config) -> dict` | 4 种风格改写（concise/professional/colloquial/detailed） |
| `proofread_subtitles(title, lines, config) -> list[dict]` | 按块校对字幕（保持 start/end 不变，只改 text） |

#### 4.3.7 笔记同步 — [sync/](web/sync)

[sync/__init__.py](web/sync/__init__.py) 提供 `sync_analysis(analysis_id, sync_req, db_path) -> dict[str, str]` 编排函数：
1. 标 `syncing` → load detail → 按 `sync_req` 字段选适配器
2. 三个适配器独立调用，单平台失败不影响其他
3. 全成功标 `success` + `sync_platforms`，有错标 `failed`

**三个适配器对比**：

| 维度 | [notion.py](web/sync/notion.py) | [obsidian.py](web/sync/obsidian.py) | [feishu.py](web/sync/feishu.py) |
|---|---|---|---|
| 凭证 | `api_key`（Bearer） | 无（本地 FS） | `app_id` + `app_secret`（换 tenant_access_token） |
| 目标 | Notion page（database/page parent） | 本地 `.md` 文件 | 飞书 docx 文档 |
| 内容形态 | rich_text blocks | markdown 全文（`to_markdown`） | block_type 数字编码 |
| 上限 | 99 children / 2000 字符 | 无 | 50 blocks |
| 安全检查 | 凭证非空 | 路径白名单（home 或 /mnt，拒敏感目录） | 凭证非空 |
| 失败回退 | database→page parent | 文件重名加时间戳 | 无 |
| 返回 | page url 或 "Success" | 本地文件路径 | `https://open.feishu.cn/docx/{doc_id}` |

---

### 4.4 cli/ — 命令行入口

CLI 是轻量入口层，业务逻辑下沉到 `core` 与 `platforms`。

#### 文件职责

| 文件 | 职责 |
|---|---|
| [__init__.py](cli/__init__.py) | 包标记（仅 docstring） |
| [__main__.py](cli/__main__.py) | 命令分发器：懒加载 8 个子命令（`summarize`、`download`、`transcribe`、`ask`、`list`、`search`、`export`、`models`），未知命令返回 2 |
| [client.py](cli/client.py) | 检测并委托运行中的 Web 服务处理，不可达时回退本地执行 |
| [download.py](cli/download.py) | `download` 子命令：`resolve_content` 解析 → SSRF 校验 → yt-dlp 下载 |
| [summarize.py](cli/summarize.py) | `summarize` 子命令（URL / 本地文件转写与摘要） |
| [transcribe.py](cli/transcribe.py) | `transcribe` 子命令（文本 / 时间戳 / SRT 导出） |
| [ask.py](cli/ask.py) | `ask` 子命令（针对历史记录问答） |
| [list_cmd.py](cli/list_cmd.py) | `list` 子命令（列出已保存分析记录） |
| [search.py](cli/search.py) | `search` 子命令（FTS5 全文检索） |
| [export_cmd.py](cli/export_cmd.py) | `export` 子命令（Markdown/SRT/VTT/纯文本导出） |
| [models.py](cli/models.py) | `models` 子命令（`list` / `install` / `remove` / `verify`） |

#### CLI 用法

```bash
./vidsight summarize 'https://www.bilibili.com/video/BV...'
./vidsight summarize --asr-model small 'https://www.bilibili.com/video/BV...'
./vidsight summarize --output summary.md 'https://www.bilibili.com/video/BV...'
./vidsight download 'https://www.bilibili.com/video/BV...' -o downloads
./vidsight transcribe lecture.mp4 --format srt -o lecture.srt
./vidsight list --json
./vidsight search '关键词'
./vidsight export '<record-id>' markdown -o note.md
./vidsight ask '<record-id>' '主要结论是什么？'
./vidsight models list
```

#### 启动脚本

[vidsight](vidsight) — 通过 `uv` 在隔离环境运行 `python -m cli`，`VIDSIGHT_ASR=funasr` 时加 `--group funasr`。

[serve](serve) — 启动 `uvicorn web.app:app --host 127.0.0.1 --port 8527`，启动前自动重建前端（nvm 兼容处理 + `npm run build`）。

[install_local_deps.sh](install_local_deps.sh) — 检查 ffmpeg + 安装 uv + `uv sync`。

---

### 4.5 frontend/ — Vue 3 前端

基于 Vue 3 (`<script setup>`) + Pinia + Vue Router (hash) 的多屏 SPA。屏幕显隐由 Pinia store 的 `activeScreen` 驱动，Router 主要负责 URL 同步与导航守卫。

#### 4.5.1 应用入口与根组件

**[main.js](frontend/src/main.js)** — `createApp(App)` + `app.use(router)` + `app.use(createPinia())` + 全局错误处理 + `app.mount("#app")`。读 `localStorage.vidsight_theme` 设置 light 主题。

**[App.vue](frontend/src/App.vue)** — 根组件，承载：
- 侧边栏（品牌、新建解析按钮、浏览历史列表、内容库/设置入口、版本号）
- 七个屏幕容器（home/collection/library/processing/transcript/workbench/settings）
- `ChatDrawer`、`RewriteModal`、确认弹窗、toast root

关键函数：`onResolveList`、`onCollectionBatchParse`、`loadLibrary`、`showScreen`、`viewDetail`（防重入）、`onReanalyze`、`onRetranscribe`、`onMessage`（监听 iframe postMessage，校验 origin）。

#### 4.5.2 路由 — [router.js](frontend/src/router.js)

Hash history。**路由组件均为空渲染 `{ render: () => null }`**——实际屏幕显隐由 `App.vue` 的 `activeScreen` 驱动，Router 仅用于 URL 同步与守卫。

| 路径 | name |
|---|---|
| `/` | home |
| `/library` | library |
| `/processing` | processing |
| `/collection` | collection |
| `/settings` | settings |
| `/transcript` | transcript |
| `/workbench/:id` | workbench |
| `/:pathMatch(.*)*` | redirect → `/` |

`beforeEach` 守卫：设置未保存（`settingsDirty`）弹确认；字幕校对中（`isProofreading`）拦截跳转。

#### 4.5.3 全局状态 — [stores/app.js](frontend/src/stores/app.js)

Pinia store `"app"`（组合式风格）。

**State**：`activeScreen`、`currentVideoId`、`workbenchData`、`libraryItems`、`libraryTotal`、`chatOpen`、`rewriteOpen`、`currentlyLoadingId`、`libraryRefreshTick`、`readingVideoId`、`isProofreading`、`proofreadingTargetId`、`settingsDirty`、`hasEnvApiKey`、`configVersion`。

**Actions**：`refreshLibrary()`（自增 tick 触发刷新）、`async loadLibrary()`（`listAnalyses({limit:20})`）。

#### 4.5.4 API 客户端与配置 — [lib/api.js](frontend/src/lib/api.js)

**Provider 管理**（localStorage `vidsight_providers` + `vidsight_active_provider`）：`getProviders`、`getActiveProvider`、`setActiveProvider`、`saveProvider`、`deleteProvider`，自动从旧版单 provider 配置迁移。

**配置读取**：`getConfigBool`、`getAnalysisConfig`、`createAnalyzePayload(url)`、`createLocalAnalysisFormData(file)`。

**HTTP 基建**：`checkedFetch(url, options, fallback, timeoutMs=30000)`（AbortController 超时 + 级联取消）、`fetchJson`。

**API 客户端方法**：

| 函数 | HTTP | 端点 |
|---|---|---|
| `fetchAnalysisStream(payload, signal)` | POST | `/api/analyze` |
| `uploadLocalAnalysis(file, signal)` | POST(form) | `/api/analyze/local` |
| `listAnalyses(params)` | GET | `/api/analyses` |
| `getAnalysisDetail(id)` | GET | `/api/analyses/:id` |
| `askQuestion(id, question, history)` | POST | `/api/analyses/:id/ask` |
| `deleteAnalyses(ids)` | DELETE | `/api/analyses` |
| `clearAllAnalyses()` | DELETE | `/api/analyses/all/clear` |
| `syncAnalysis(id, payload)` | POST | `/api/analyses/:id/sync` |
| `rewriteSummary(id, payload)` | POST | `/api/analyses/:id/rewrite` |
| `commitRewriteSummary(id, summary)` | POST | `/api/analyses/:id/rewrite/commit` |
| `proofreadSubtitles(id)` | POST | `/api/analyses/:id/proofread` |
| `listAvailableModels(apiBase, apiKey)` | POST | `/api/models/list` |
| `submitAgentAnalysis(payload)` | POST | `/api/agent/analyze` |
| `submitLocalAnalysis(formData, signal)` | POST | `/api/agent/analyze/local`（30 分钟超时） |
| `getAgentJobStatus(jobId, signal)` | GET | `/api/agent/jobs/:jobId` |
| `cancelAgentJob(jobId)` | DELETE | `/api/agent/jobs/:jobId` |
| `reanalyzeAnalysis(id)` | POST | `/api/analyses/:id/reanalyze` |
| `retranscribeAnalysis(id)` | POST | `/api/analyses/:id/retranscribe` |
| `exportBatch(ids, format)` | POST | `/api/analyses/export/batch` |
| `resolvePlaylist(url)` | POST | `/api/playlist/resolve` |

#### 4.5.5 工具库

| 文件 | 职责 |
|---|---|
| [content.js](frontend/src/lib/content.js) | 平台/类型标签、分类、时长/日期格式化、HTML 转义、`renderInlineMarkdown`（占位符隔离代码 span 防正则误伤） |
| [stream.js](frontend/src/lib/stream.js) | `abortableSleep(signal, ms)`、`createRunTracker()`（单活跃运行追踪，防竞态） |
| [debug.js](frontend/src/lib/debug.js) | `debugLog`/`debugWarn`（DEV 或 localStorage 门控）、`reportError` |
| [ui.js](frontend/src/lib/ui.js) | `notify`、`confirmDialog`、`promptDialog`、`openUrl`（仅 http/https 防 XSS）、`copyToClipboard` |
| [analysisConfigSchema.js](frontend/src/lib/analysisConfigSchema.js) | `CONFIG_FIELDS` schema（驱动设置表单与序列化） |
| [debounce.js](frontend/src/lib/debounce.js) | `debounce(fn, delayMs)`（带 `.cancel()`） |

#### 4.5.6 Vue 组件

| 组件 | 职责 |
|---|---|
| [HomeScreen.vue](frontend/src/components/HomeScreen.vue) | 首页：URL 输入、本地文件上传（拖拽）、来源快捷入口、最近记录、播放列表入口 |
| [CollectionPanel.vue](frontend/src/components/CollectionPanel.vue) | 合集解析屏：条目列表、批量勾选、批量解析（默认全选未入库条目） |
| [LibraryPanel.vue](frontend/src/components/LibraryPanel.vue) | 内容库浏览：搜索/筛选/分页/批量模式/清空 |
| [LibraryCard.vue](frontend/src/components/LibraryCard.vue) | 单条记录卡片：缩略图、标题、平台、概览折叠、标签、导出 |
| [ProcessingPanel.vue](frontend/src/components/ProcessingPanel.vue) | 解析进度屏：提交任务、轮询状态、步骤进度/ASR 进度/日志 |
| [TranscriptPanel.vue](frontend/src/components/TranscriptPanel.vue) | 文案提取屏：单条与列表批量提取视频文案/字幕 |
| [VidsightEmpty.vue](frontend/src/components/VidsightEmpty.vue) | 通用空状态组件 |
| [WorkbenchPanel.vue](frontend/src/components/WorkbenchPanel.vue) | 工作台详情屏：元信息、AI 总结、章节、观点、逐字稿/字幕多 Tab、同步/删除/重解析 |
| [ReadingPanel.vue](frontend/src/components/ReadingPanel.vue) | 逐字稿/阅读视图：搜索高亮、blocks 渲染、连续 image 合并轮播、AI 字幕校对 |
| [ImageCarousel.vue](frontend/src/components/ImageCarousel.vue) | 多图轮播组件 |
| [ChatDrawer.vue](frontend/src/components/ChatDrawer.vue) | AI 问答抽屉（含白名单 HTML 消毒器，防 localStorage 预渲染 XSS） |
| [RewriteModal.vue](frontend/src/components/RewriteModal.vue) | AI 改写弹窗：选风格、生成预览、确认保存 |
| [SettingsPanel.vue](frontend/src/components/SettingsPanel.vue) | 系统设置：主题、LLM Provider 管理、ASR、总结偏好、Cookie、归档与同步 |

#### 4.5.7 路由 ↔ 屏 ↔ 组件映射

| 路由 | activeScreen | 承载组件 |
|---|---|---|
| `/` | home | HomeScreen |
| `/collection` | collection | CollectionPanel |
| `/library` | library | LibraryPanel → LibraryCard |
| `/processing` | processing | ProcessingPanel |
| `/transcript` | transcript | TranscriptPanel |
| `/workbench/:id` | workbench | WorkbenchPanel → ReadingPanel → ImageCarousel |
| `/settings` | settings | SettingsPanel |
| (全局浮层) | — | ChatDrawer / RewriteModal |

---

## 5. 数据流与端到端流程

### 5.1 URL 分析流程（Web SSE）

```
用户输入 URL
    │
    ▼
POST /api/analyze ──────────────▶ AnalysisService.analyze_url
    │                                    │
    │ (SSE 流式响应)                      ▼
    │                            resolve_content(url, zhihu_cookies)
    │                                    │  platforms.resolver 顺序匹配
    │                                    ▼
    │                            ContentItem { info, transcript, requires_asr, ... }
    │                                    │
    │  ◀── SSE: step 0 "正在拉取视频信息..."
    │                                    ▼
    │                            archive_cover(info.pic, entry_id, ...)
    │                                    │
    │  ◀── SSE: step 1 "解析成功: {title}"
    │                                    ▼
    │                            ┌─── requires_asr? ───┐
    │                            │ No                  │ Yes
    │                            ▼                     ▼
    │                       直接用 transcript    _run_remote_asr
    │                                            │ download_video_and_audio
    │                                            │ transcribe_audio
    │                                            │ (faster-whisper/funasr/cloud)
    │  ◀── SSE: step 1 "ASR 转写中... {pct}%" ◀─┘
    │                                    │
    │  ◀── SSE: step 2 "获取到 N 条文本内容"
    │                                    ▼
    │                            _summarize_and_save
    │                            │ use_llm? → summarize_with_llm (map-reduce)
    │                            │          else → summarize_locally
    │                            │ save_analysis(payload) → SQLite
    │  ◀── SSE: step 3 "正在生成结构化总结..."
    │  ◀── SSE: step 4 "摘要生成完成"
    │                                    │
    │                            ┌─── allow_archive? ──┐
    │                            │ Yes                 │ No
    │                            ▼                     │
    │                    background_tasks.add_task(archive_task)
    │                            │                     │
    │                            ┌─── sync_on_complete? ┴──┐
    │                            │ Yes                     │ No
    │                            ▼                         │
    │                    background_tasks.add_task(sync_analysis)
    │                                    │
    │  ◀── SSE: { done: true, payload: {...} }
```

### 5.2 Agent API 流程（Submit → Poll → Fetch）

```
Agent                            Vidsight Server
  │
  │  POST /api/agent/analyze {url, use_llm, asr_*, ...}
  │ ─────────────────────────────────────────────▶
  │                                    JobManager.submit_job → uuid4
  │  ◀── 202 {job_id}                  status: "queued"
  │                                    │
  │                                    ▼ (semaphore 获取后)
  │                            _run_job → AnalysisService.analyze_url
  │                                    (复用同一套编排，事件流应用到 job 状态)
  │
  │  GET /api/agent/jobs/{job_id}  (每 5-10s 轮询)
  │ ─────────────────────────────────────────────▶
  │  ◀── 200 {status, message, step, asr_progress, ...}
  │       (queued → running → done/error/cancelled)
  │
  │  (done 时附 record_id)
  │
  │  GET /api/analyses/{record_id}             (结构化 JSON)
  │  GET /api/analyses/{record_id}/export/markdown  (Mode B)
  │  GET /api/analyses/{record_id}/export/text      (Mode A)
  │ ─────────────────────────────────────────────▶
  │  ◀── 结果
```

**两种摘要模式**：
- **Mode A（Agent 驱动，`use_llm: false`）**：服务端仅转录，Agent 拉 `/export/text` 自行总结。
- **Mode B（Vidsight 驱动，`use_llm: true`，默认）**：服务端调 LLM 生成章节/要点，Agent 拉 `/export/markdown` 即用。

### 5.3 本地文件上传流程

```
用户拖拽文件 → HomeScreen.upload
    │
    ▼
POST /api/analyze/local (multipart)
    │ stream_upload_to_tempfile → sha256 digest
    ▼
AnalysisService.analyze_local_file
    │ entry_id = "local_{digest[:16]}"
    │ ContentInfo(title=filename, owner="本地上传")
    │ _run_local_asr (不再下载)
    │ _summarize_and_save
    ▼
SSE 流式响应（同 URL 分析）
```

### 5.4 CLI 流程

```
./vidsight summarize <url>
    │
    ▼
cli/__main__.py main() → summarize_main
    │
    ▼
core/main.py main()
    │
    ▼
platforms.resolve_content(url) → ContentItem
    │
    ├── 有字幕 ──▶ 直接用 transcript
    │
    └── requires_asr ──▶ core.asr.transcribe_video_url
                            │ download_audio + transcribe_audio
    │
    ▼
core.textproc.summarize(lines, bullets)
    │
    ▼
core.textproc.render_summary(info, result, source)
    │
    ▼
stdout 或 --output 文件
```

---

## 6. 依赖关系

### 6.1 Python 依赖（[pyproject.toml](pyproject.toml)）

**运行时依赖**：
- `fastapi>=0.139.2` — Web 框架
- `faster-whisper>=1.1.1` — 本地 ASR（默认）
- `uvicorn>=0.30.0` — ASGI 服务器
- `yt-dlp>=2025.5.22` — 媒体下载
- `python-multipart>=0.0.32` — multipart 解析
- `rapidocr-onnxruntime>=1.3.0` — OCR
- `opencc>=1.1.9` — 繁简转换（Whisper / 正文简体化）
- `httpx>=0.27.0` — 异步 HTTP（媒体代理）

**可选依赖组**：
- `dev`：`pytest`、`pytest-cov`、`ruff`
- `playwright`：`playwright`（抖音用户主页列表导入可选无头浏览器）
- `funasr`：`funasr`、`torch`、`torchaudio`（~2GB，需 `VIDSIGHT_ASR=funasr` 启用）

**系统依赖**：`ffmpeg`（音视频抽取与 ASR）。

### 6.2 前端依赖（[package.json](package.json)）

**dependencies**：
- `vue@^3.5.39`、`vue-router@^5.1.0`、`pinia@^3.0.4`

**devDependencies**：`vite@^8.1.4`、`@vitejs/plugin-vue@^6.0.7`、`eslint`、`prettier`、`vitest`、`@vue/test-utils`、`jsdom`、`vue-tsc`、`typescript`。

### 6.3 模块间依赖图

```
cli ──────▶ core ◀──────── web
             │               │
             │               ├──▶ platforms (resolve_content)
             │               │
             ├──▶ platforms ◀┘
             │
             ▼
        外部依赖（yt-dlp / ffmpeg / whisper / ocr）

core 内部:
  models (叶子)
    ▲
  textproc ──▶ models
    ▲
  net ──▶ textproc, models
    ▲
  asr ──▶ net, models
  archive ──▶ net, textproc, models
  export (独立)
  ocr (独立)
  main ──▶ 几乎全部 + platforms

platforms 内部:
  base ──▶ htmlblocks, core
  resolver ──▶ base + 8 extractors
  extractors/* ──▶ base, cookies, signing, htmlblocks, core
  cookies / signing / htmlblocks (横切)

web 内部:
  app ──▶ analysis, library, schemas, agent, sync, core, platforms
  agent ──▶ analysis, library, schemas, core
  analysis ──▶ core, platforms, schemas, library
  library ──▶ core.export (仅 to_markdown)
  summarization ──▶ core, schemas
  sync/* ──▶ core.export, schemas, library

frontend 内部:
  App.vue ──▶ 所有 components, stores/app, lib/*, router
  components ──▶ stores/app, lib/*, router
  lib/api ──▶ lib/analysisConfigSchema
  router ──▶ stores/app, lib/ui
```

### 6.4 懒加载策略

以下模块全部按需延迟 import，缺包时统一抛带安装提示的 `VideoSummaryError`：
- `faster_whisper.WhisperModel`
- `funasr.AutoModel`（子进程内）
- `rapidocr_onnxruntime.RapidOCR`
- `yt_dlp`
- `platforms`（在 `core.main` 内延迟导入）

---

## 7. 运行与部署

### 7.1 本地开发

**安装依赖**：
```bash
./install_local_deps.sh
# 或手动：
sudo apt install ffmpeg
curl -LsSf https://astral.sh/uv/install.sh | sh
uv sync
npm ci
```

**启动 Web 服务**：
```bash
./serve
# 访问 http://127.0.0.1:8527
```
`./serve` 每次启动自动重建前端（~200ms），保证跑最新代码。

**前端开发服务**：
```bash
npm run dev
# Vite 默认 http://127.0.0.1:5173，/api 和 /static 代理到 FastAPI
```

**构建前端**：
```bash
npm run build
# 产物输出到 web/static/（gitignore）
```

**CLI**：
```bash
./vidsight summarize 'https://www.bilibili.com/video/BV...'
./vidsight download 'https://www.bilibili.com/video/BV...' -o downloads
```

### 7.2 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `VIDSIGHT_DB_PATH` | `library.db` | SQLite 内容库路径 |
| `VIDSIGHT_ARCHIVE_DIR` | `data/archives` | 本地归档目录 |
| `VIDSIGHT_LOG_LEVEL` | `INFO` | 后端日志等级 |
| `VIDSIGHT_ASR_DEVICE` | `auto` | Faster Whisper 设备 |
| `VIDSIGHT_ASR_COMPUTE_TYPE` | `auto` | Faster Whisper compute type |
| `VIDSIGHT_ASR` | — | 设为 `funasr` 启用 funasr 后端 |
| `VIDSIGHT_FUNASR_PYTHON` | — | 指定装 funasr 的解释器路径 |
| `ASR_API_KEY` | 无 | 云端 ASR 服务端兜底 Key（仅默认 base 才用） |
| `DEEPSEEK_API_KEY` | 无 | LLM 服务端兜底 Key（仅默认 base 才用） |
| `VIDSIGHT_AGENT_TOKEN` | 无 | Agent API Bearer 鉴权 token |
| `VIDSIGHT_AGENT_MAX_JOBS` | `2` | Agent 并发任务上限 |
| `VIDSIGHT_MAX_UPLOAD_BYTES` | 2 GiB | 本地文件上传上限 |
| `VIDSIGHT_ALLOWED_API_BASES` | 无 | LLM api_base 白名单（逗号分隔，SSRF 防护） |
| `VIDSIGHT_API_TARGET` | `http://127.0.0.1:8527` | Vite dev 代理目标 |
| `VIDSIGHT_COOKIE_FILE` | 无 | 通用 cookie 文件路径 |

### 7.3 Docker 部署

```bash
docker compose up --build -d
# 访问 http://127.0.0.1:8527
```

**多阶段构建**（[Dockerfile](Dockerfile)）：
1. **阶段一（前端构建）**：`node:22-slim`，`npm ci` + `npm run build` → `web/static/`
2. **阶段二（运行时）**：`python:3.12-slim` + `ffmpeg` + `uv`，`uv sync --frozen --no-dev`，拷入代码 + 前端产物，启动 `uvicorn web.app:app --host 0.0.0.0 --port 8527`

**docker-compose.yml** 要点：
- 端口默认仅绑 `127.0.0.1:8527:8527`（安全默认，防公网裸奔）
- 命名卷 `vidsight-data` 挂载 `/app/data`，持久化 SQLite + 归档
- 默认不透传 LLM Key（`env_file: .env` 注释掉），用户在浏览器自填
- `restart: unless-stopped`

**更新**：
```bash
git pull
docker compose up --build -d
docker image prune -f
```

### 7.4 暴露边界（安全提示）

Vidsight 是**单用户工作台，自身无登录与用户隔离**。不要直接暴露 8527 到公网：
- 首选 Tailscale/WireGuard 等 VPN
- 或仅局域网使用
- 必须走公网时，前置认证（Cloudflare Access / 反向代理 + Basic Auth）+ HTTPS

写操作有同源校验（`RejectCrossOriginWritesMiddleware`），反代需正确转发 `Host`。

---

## 8. 测试与 CI

### 8.1 Python 测试

```bash
./run_tests.sh
# 或 uv run pytest
```

测试根目录 [tests/](tests/) 包含单元测试与 `e2e/` 端到端测试 + `conftest.py`（环境与数据库隔离 fixture），多数用 `httpx.ASGITransport` 做进程内 ASGI 测试。

**按模块归类**：

| 类别 | 测试文件 | 覆盖范围 |
|---|---|---|
| 平台抽取器 | `test_bilibili*.py`、`test_douyin.py`、`test_netease.py`、`test_twitter.py`、`test_weixin.py`、`test_xiaohongshu.py`、`test_ytdlp.py`、`test_zhihu.py` | URL 匹配（含 SSRF 防护）、ID 解析、内容抽取 |
| 平台基础设施 | `test_resolver.py`、`test_collections.py`、`test_cookies.py`、`test_signing.py`、`test_htmlblocks.py` | 调度、cookie、签名、HTML 块解析 |
| Core | `test_core.py`、`test_core_main.py`、`test_textproc.py`、`test_asr.py`、`test_net.py`、`test_archive.py`、`test_cover_archiving.py`、`test_export.py` | 文本处理、ASR、网络、归档、导出 |
| Web | `test_api.py`、`test_web_app.py`、`test_web_library.py`、`test_library_search.py`、`test_analysis.py`、`test_agent_api.py`、`test_batch_export.py`、`test_summarization.py`、`test_features.py`、`test_schemas.py`、`test_playlist.py` | API、库、FTS5、Agent、同步、Schema 安全 |
| 同步 | `test_sync.py`、`test_sync_feishu.py`、`test_sync_notion.py`、`test_sync_obsidian.py` | 三适配器 |
| CLI | `test_cli.py`、`test_download.py` | 命令分发、下载 |

### 8.2 前端测试

```bash
npm run test   # Vitest (jsdom)
```

测试位于 `frontend/src/**/__tests__/*.spec.js`，覆盖组件、工具模块、Store 与路由守卫。

### 8.3 CI 流水线（[.github/workflows/tests.yml](.github/workflows/tests.yml)）

触发：push 到 `main` + 针对 `main` 的 PR。两个并行 Job：

**Job 1 `python-tests`**：
1. checkout
2. `setup-uv@v5`（缓存 uv.lock）
3. `uv python install 3.12`
4. `uv sync --group dev`
5. setup Node 24（构建前端避免 `GET /` 测试 404）
6. `npm ci && npm run build`
7. **Lint**：`uv run ruff check . --select F,E9,I`
8. **测试 + 覆盖率**：`uv run pytest --cov --cov-report=term --cov-report=html`
9. 上传 coverage artifact

**Job 2 `frontend-tests`**：
1. checkout
2. setup Node 24
3. `npm ci`
4. **Lint**：`npm run lint`（ESLint）
5. **Typecheck**：`npm run typecheck`（vue-tsc）
6. **测试**：`npm run test`（Vitest）
7. **构建**：`npm run build`

### 8.4 Lint 配置

**Python**（[pyproject.toml](pyproject.toml)）：ruff，`line-length=100`，`select=["F","E9","I"]`（pyflakes、语法、import 顺序）。

**前端**（[eslint.config.js](eslint.config.js)）：flat config，`@eslint/js recommended` + `eslint-plugin-vue flat/recommended`，作用域 `frontend/src/**/*.{js,vue}`。

---

## 9. 安全设计

Vidsight 作为本地工作台，安全设计集中在「防 SSRF、防 CSRF、防路径穿越、防 key 外泄」。

### 9.1 SSRF 防护

- **平台 URL host 严格匹配**：所有平台 `match` 函数拒绝伪造 host（如 `attacker.com/bilibili.com/...`、`bilili.com.attacker.com`）。
- **`fetch_text` 协议白名单**：拒绝非 `http://`/`https://`（防 `file://`）。
- **`archive.archive_content`/`archive_cover`**：图片仅下载 http/https。
- **`asr.normalize_asr_api_base`**：校验云端 ASR 端点协议。
- **`VIDSIGHT_ALLOWED_API_BASES` 白名单**：配置后 LLM api_base 必须在白名单内。
- **API Key 不外泄**：`resolve_api_key`/`resolve_asr_api_key` 仅在默认 base 下回退 env key；自定义 base 必须自带 key（防服务端把 env key 转发到攻击者端点）。`test_schemas.py` 专门覆盖。

### 9.2 CSRF 防护

- **`RejectCrossOriginWritesMiddleware`**（[app.py](web/app.py)）：所有 `POST/PUT/PATCH/DELETE` 校验 `Origin`/`Referer` 的 netloc 与 `Host` 一致，不一致返回 403。opaque origin（`null`）视为不匹配。
- **`verify_agent_token` 同源豁免**（[agent.py](web/agent.py)）：Agent API 用 Bearer token 鉴权，但同源浏览器请求豁免（操作者 UI 无需知道 secret）。

### 9.3 路径穿越防护

- **`work_dir` 校验**（[schemas.py](web/schemas.py)）：拒绝 `/etc /usr /bin /sbin /var /sys /proc /boot /dev /root /lib` 与 `/`。
- **`archive._safe_id`**：`re.sub(r"[^a-zA-Z0-9_-]", "", external_id)` 过滤危险字符。
- **Obsidian vault 路径白名单**（[sync/obsidian.py](web/sync/obsidian.py)）：必须相对 `Path.home()` 或 `/mnt`；拒绝 `.ssh/.gnupg/.config/.gem` 等敏感目录；`/mnt` 根或 `/mnt/{drive}` 根拒绝。
- **导出文件名清洗**：`re.sub(r'[^a-zA-Z0-9_一-龥-]', '_', ...)`。

### 9.4 前端安全

- **`openUrl`**（[lib/ui.js](frontend/src/lib/ui.js)）：仅允许 http/https（防 `javascript:`/`data:` XSS），`window.open` 加 `noopener,noreferrer` 清 opener（防反向 tabnabbing）。
- **`ChatDrawer.vue` 白名单 HTML 消毒器**：从 localStorage 还原预渲染聊天历史时，用 `DOMParser` + 白名单标签/属性 + 危险 URL/CSS 过滤。
- **`renderInlineMarkdown`**（[lib/content.js](frontend/src/lib/content.js)）：全程基于 `escapeHtml` 转义输入，用占位符隔离代码 span 防正则误伤。
- **`App.vue onMessage`**：校验 `event.origin === window.location.origin` 才处理 iframe postMessage。

### 9.5 容器与部署安全

- **端口默认仅绑回环**：docker-compose 默认 `127.0.0.1:8527:8527`。
- **默认不透传 LLM Key**：`env_file: .env` 默认注释，用户在浏览器自填 Key 存 localStorage。
- **`.dockerignore`** 排除 `.env` 和 `*cookies.txt`，秘密不会打进镜像。

### 9.6 资源限制

- **`MAX_IMAGE_DOWNLOAD_BYTES = 20MB`**：单图下载上限防爆内存。
- **`VIDSIGHT_MAX_UPLOAD_BYTES`**（默认 2 GiB）：本地文件上传上限。
- **`_FunASRWorker`**：stderr drain 线程 + 带超时 readline 防子进程死锁。
- **`stream_download`**：超 max_bytes 立即抛错，避免超大响应打爆内存/磁盘。

---

## 10. 关键设计要点

### 10.1 持久化与崩溃恢复

`JobManager` 内存任务表 + `analysis_jobs` 表双写：
- 终态用 `_persist_now`（await 写），中间进度用 `_persist_throttled`（2s 节流）
- 重启时 `recover_after_restart` 把 queued/running 标记为 error "服务已重启，任务已停止，请重试"，避免呈现"卡住的进行中任务"

### 10.2 SSE 流式 + 客户端断连感知

`AnalysisService.analyze_url/analyze_local_file` 在 ASR 轮询循环中检测 `request.is_disconnected()`，命中即 `future.cancel()` + 抛 `ClientDisconnected`，避免继续浪费 LLM/ASR。

### 10.3 map-reduce 摘要

超 `max_input_chars` 走 `_summarize_long`，每 chunk 独立总结后 merge；超 `MAX_SUMMARY_CHUNKS=60` 截断并标记 `truncated_input` 给 UI 提示。

### 10.4 JSON 容错

`_repair_truncated_json` / `_repair_truncated_json_list` 字符级状态机修复被 `max_tokens` 截断的 JSON；`extract_json_object` / `extract_json_list` 先剥 fence 再尝试解析。

### 10.5 FTS5 优雅降级

`_init_fts` 和 `_list_analyses_fts` 均捕获 `sqlite3.OperationalError`，环境无 FTS5/trigram 时降级到 LIKE；q 长度 <3 也直接走 LIKE（trigram 至少需 3 字符）。

### 10.6 主键命名空间化

`build_entry_id` 用 `{platform}:{external_id}[:p{n}]` 避免跨平台/同 BV 不同 P 冲突；仅影响新记录，老记录保持裸 id（无迁移）。

### 10.7 三个同步适配器解耦

`sync_analysis` 编排器独立调用三个无副作用的 `sync_to_*` 函数，单平台失败不影响其他平台，最终聚合 `sync_status/sync_platforms` 落库。

### 10.8 多层 fallback

- **twitter**：yt-dlp → syndication → fxtwitter → OG meta（4 层）
- **douyin**：API → 分享页回退
- **zhihu**：initialData 多 prefix、note 多路径
- **xiaohongshu**：多图片场景优选

### 10.9 横切关注点单点注入

- `cookies.py` 统一 cookie 来源（4 级优先级 + 运行时可注入，预留浏览器扩展同步接缝）
- `signing.py` 预留签名钩子（对齐 MediaCrawlerPro SignSrv 思路），未来变更收敛到一处

### 10.10 前端多屏 + Router 解耦

屏组件直接由 `App.vue` 渲染，Router 仅做 URL 同步与守卫，`component: { render: () => null }` 避免生产构建运行时编译告警。配置多 Provider 用 localStorage 存多套 LLM Provider 并自动从旧版迁移。

### 10.11 竞态与取消

`stream.js` 的 `createRunTracker` + `abortableSleep` 被 `ProcessingPanel`/`CollectionPanel`/`LibraryPanel` 用于防止过期请求/任务轮询竞态；`api.js` 的 `checkedFetch` 统一超时与 AbortController 级联取消。

---

## 附录：Agent Skill

[skills/vidsight/SKILL.md](skills/vidsight/SKILL.md) 定义了供 Claude Code 等 AI 助手调用的 Skill。

**安装**：
```bash
npx skills add https://github.com/chuanyue98/vidsight/tree/main/skills/vidsight
```

**四个工作流**：
1. **分析 URL**（Submit → Poll → Fetch）：`POST /api/agent/analyze` → 轮询 `GET /api/agent/jobs/{job_id}` → 取结果
2. **搜索内容库**：`GET /api/analyses?q=...&limit=10`（FTS5 相关性排序）
3. **对单条记录提问**：`POST /api/analyses/{record_id}/ask`
4. **导出字幕**：`/export/srt`、`/export/vtt`

**配置**：
- `VIDSIGHT_BASE_URL`（默认 `http://127.0.0.1:8527`）
- `VIDSIGHT_AGENT_TOKEN`（可选 Bearer token）

详细 API 文档见 [docs/agent-api.md](docs/agent-api.md)。

---

> 本文档基于代码库当前状态生成，如代码有重大变更请同步更新。贡献指南见 [CONTRIBUTING.md](CONTRIBUTING.md)。
