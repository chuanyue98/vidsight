# Vidsight

一个本地运行的多平台内容获取和总结工具，既有网页界面，也保留 CLI。

网页界面支持：

- 输入 B 站、抖音、小红书或 `yt-dlp` 支持的公开视频链接
- 网页里直接播放原视频
- 展示完整原文转写
- 用可配置 LLM 做全文总结
- 保存 LLM 配置到浏览器本地
- 深色石墨主题的媒体库与分析工作台，支持桌面端和移动端自适应

内部会把不同平台统一成通用内容对象，包含平台、类型、标题、作者、正文/转写、图片、媒体地址和元数据。

## 使用

```bash
./vidsight summarize 'https://www.bilibili.com/video/BV...'
```

如果已经运行过 `./install_local_deps.sh`，推荐直接用项目脚本：

```bash
./vidsight summarize 'https://www.bilibili.com/video/BV...'
./serve
```

CLI：

```bash
./vidsight summarize --asr-model small 'https://www.bilibili.com/video/BV...'
./vidsight summarize --output summary.md 'https://www.bilibili.com/video/BV...'
./vidsight summarize --no-asr 'https://www.bilibili.com/video/BV...'
./vidsight summarize 'https://v.douyin.com/...'
./vidsight summarize 'https://www.xiaohongshu.com/discovery/item/...'
./vidsight summarize 'http://xhslink.com/o/...'
VIDSIGHT_COOKIE_FILE=/path/to/cookies.txt ./vidsight summarize 'https://zhuanlan.zhihu.com/p/...'
./vidsight summarize 'https://www.youtube.com/watch?v=...'
./vidsight summarize --transcript-file transcript.txt
./vidsight download 'https://www.bilibili.com/video/BV...' -o downloads
```

## 免费本地依赖

公开视频字幕路径不需要第三方 Python 包。无字幕视频需要本机安装：

```bash
sudo apt install ffmpeg
curl -LsSf https://astral.sh/uv/install.sh | sh
UV_CACHE_DIR=.uv-cache uv sync
```

或者直接运行项目里的安装脚本：

```bash
./install_local_deps.sh
```

macOS：

```bash
brew install ffmpeg
curl -LsSf https://astral.sh/uv/install.sh | sh
UV_CACHE_DIR=.uv-cache uv sync
```

说明：

- `yt-dlp` 用来下载视频音频。
- `ffmpeg` 是音视频处理基础工具。
- `faster-whisper` 是本地开源语音识别，不需要 API Key。
- `uv` 用来创建项目 `.venv` 并安装 Python 依赖，避免 Ubuntu 的 externally-managed-environment 问题。
- 首次运行 Whisper 会下载模型文件，例如 `base` / `small`，这是免费模型文件，但需要网络。

## 项目结构

项目保留两个用户入口：CLI 端和网页端。两端共享 `core/` 和 `platforms/` 里的平台解析、字幕/转写和摘要逻辑。

- `./vidsight`：统一 CLI 入口，支持 `summarize` 和 `download` 子命令。
- `./serve`：网页端启动入口，内部启动 `web.app:app`。
- `cli/`：命令行入口，包括总结和下载命令。
- `web/app.py`：FastAPI 网页端，提供 `/api/analyze`、`/api/config` 和历史记录 API。
- `web/static/`：网页端静态资源：
  - `index.html`：单页 Web 应用的 HTML 结构。
  - `style.css`：UI 样式。
  - `app.js`：前端交互逻辑。
- `core/`：共享核心逻辑，包括字幕处理、本地 ASR、抽取式摘要和 CLI 主流程。
- `platforms/`：多平台内容适配器。

新代码应优先放到对应的 `cli/`、`web/`、`core/`、`platforms/` 目录里。

## 网页入口

启动网页：

```bash
./serve
```

打开 `http://127.0.0.1:8000`。

如果浏览器仍显示旧样式，使用 `Ctrl + Shift + R` 强制刷新静态资源缓存。

网页端资源位于 `web/static/`：

- `index.html` 负责页面结构和 Tailwind 配置。
- `style.css` 负责深色石墨主题、响应式布局和组件视觉。
- `app.js` 负责媒体库、分析请求、历史记录和结果渲染。

LLM 配置说明：

- `LLM API Base` 默认是 `https://api.deepseek.com/v1`
- `LLM API Key` 只保存在浏览器本地 `localStorage`
- `Model` 默认是 `deepseek-chat`
- 没有填 API Key 时，会自动回退到本地抽取式摘要，页面仍然可用

## 当前能力

- 支持 B 站 `BV...` / `av...` 视频链接。
- 支持抖音分享链接，抖音会通过本地 Whisper 转写。
- 支持小红书公开图文笔记正文和图片链接提取，包括 `xhslink.com` 短链。
- 支持知乎 (Zhihu) 回答和专栏文章提取；知乎反爬较强，部分网络环境可能需要登录态。
- 小红书视频笔记在拿到视频地址时可转写。
- 支持 `yt-dlp` 可解析的公开视频链接作为通用 fallback，例如 YouTube 等。
- 支持链接里的 `?p=2` 分 P 参数。
- 优先选择中文字幕，找不到时使用字幕列表里的第一个字幕。
- 没有公开字幕时，可自动使用本地 Whisper 转写。
- 网页版会显示完整原文、LLM 总结、关键词和章节结构。
- 支持已有转写文本：`--transcript-file transcript.txt`。
- **历史记录管理**：内置 SQLite 数据库，自动保存分析过的视频历史，支持在网页端搜索和回顾。

## 平台扩展

平台获取逻辑集中在 `platforms/` 目录：

- `platforms/resolver.py` 负责识别 URL 并分发到具体平台适配器。
- `platforms/base.py` 定义统一的 `ContentItem` 数据结构。
- 新平台只需要新增适配器模块，并在 `EXTRACTORS` 里注册。

## 限制

- B 站部分视频可能需要登录态或 cookies，当前没有内置登录支持。
- CLI 当前使用本地抽取式摘要；网页端填入 OpenAI 兼容 API Key 后可使用 LLM 总结。
- 抖音页面结构和播放地址可能变化，解析失败时需要更新提取逻辑。
- 知乎对 IP 和网络环境非常敏感，若遇到 403 错误通常是因为触发了高级反爬验证；可用 `VIDSIGHT_COOKIE_FILE` 指向 Netscape 格式 cookie 文件。
- Whisper 转写速度取决于本机性能；`tiny` 更快但准确率低，`small` 较稳但更慢。

## 路线图 (Roadmap)

计划在未来加入以下功能：

- **多平台支持增强**：集成类似 `video_spider` 的多平台解析能力，支持快手、微博、YouTube 等。
- **完全离线 AI**：支持 Ollama 等本地 LLM 运行框架，实现转写与总结的全流程离线隐私保护。
- **自定义 Prompt**：允许用户在网页端配置总结的侧重点（如：提取菜谱、会议纪要模式等）。
- **进阶 AI 功能**：
  - **视频内容问答 (Q&A)**：针对视频内容进行即时提问。
  - **多语言翻译**：自动将外语视频转写并翻译为中文总结。
- **增强导出**：支持导出为 Markdown、PDF 或 `.srt` 字幕文件。
- **批量处理**：支持一次性输入多个 URL 进行后台排队处理。
