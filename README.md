# Vidsight

一个本地运行的多平台内容获取和总结工具，提供沉浸式的工程化网页界面（Flow UI）和强大的 CLI 入口。

网页界面（Flow UI）特性：

- **沉浸式解析流程**：从首页粘贴链接，到动态日志处理页，最后进入全功能工作台，全流程无缝衔接。
- **三栏式工作台**：左侧历史轨迹、中间核心视频与元数据、右侧结构化 AI 总结。
- **工程化视觉风格**：采用 CodeAgent 设计语言，石墨黑主题搭配香槟金点缀，针对长文阅读和数据密度进行了深度优化。
- **多维度总结展示**：包含全文摘要、带索引的核心亮点、分段章节详情以及 AI 延伸思考。
- **实时终端日志**：在解析过程中提供透明的 `parse.log` 实时进度展示。
- **多平台支持**：输入 B 站、抖音、小红书或 `yt-dlp` 支持的公开链接，支持自动处理分 P 视频。

## 使用

### 网页端

启动网页：

```bash
./serve
```

访问 `http://127.0.0.1:8000`。界面采用响应式设计，完美适配桌面端大屏体验。

### 命令行 (CLI)

```bash
./vidsight summarize 'https://www.bilibili.com/video/BV...'
```

更多命令：

```bash
./vidsight summarize --asr-model small 'https://www.bilibili.com/video/BV...'
./vidsight summarize --output summary.md 'https://www.bilibili.com/video/BV...'
./vidsight download 'https://www.bilibili.com/video/BV...' -o downloads
```

## 本地依赖安装

运行项目预设的安装脚本（推荐）：

```bash
./install_local_deps.sh
```

或者手动安装：

```bash
# Ubuntu/Linux
sudo apt install ffmpeg
curl -LsSf https://astral.sh/uv/install.sh | sh
uv sync
```

說明：

- `yt-dlp`：负责视频音频的可靠下载，已内置 B 站反爬绕过逻辑。
- `ffmpeg`：音视频处理基础工具。
- `faster-whisper`：本地开源语音识别，实现 100% 离线隐私保护。
- `uv`：现代 Python 包管理工具，确保环境隔离。

## 测试

本项目包含自动化的单元测试和集成测试，确保核心逻辑的稳定性。

运行所有测试：

```bash
./run_tests.sh
```

或者手动运行：

```bash
PYTHONPATH=. uv run pytest
```

## 项目结构

- `./vidsight`：统一 CLI 入口。
- `./serve`：网页端启动入口。
- `web/app.py`：FastAPI 后端，处理 API 请求与历史记录持久化。
- `web/static/`：Flow UI 静态资源：
  - `index.html`：单页应用结构。
  - `style.css` & `tokens.css`：核心设计系统样式。
  - `app.js`：现代化的前端交互逻辑与状态管理。
- `core/`：共享核心逻辑，包含转写、总结算法和 CLI 流程。
- `platforms/`：多平台内容适配器，负责元数据提取。

## 关键技术修复

### B 站解析 412 错误修复
针对 B 站近期加强的反爬虫机制（HTTP 412 Precondition Failed），本项目已在后端下载与解析逻辑中显式注入了标准浏览器 User-Agent 和 Referer 请求头。

### 抖音/主流平台 403 播放与下载优化
- **403 防盗链修复**：针对抖音等平台视频播放 403 问题，优化了 `yt-dlp` 下载头信息（注入 Referer）及高清格式选择策略。
- **本地回退机制**：对于无法在网页直接嵌入播放的平台视频，已实现本地归档自动回退至本地播放器播放。

### 转写与时长校准
- **时间轴幻觉抑制**：引入 `vad_filter` 过滤静音片段，防止 Whisper 在长静音时段产生幻听并导致总时长异常暴涨。
- **元数据二次校准**：对比 API 官方时长与转写实际时长，强制修正章节划分逻辑中的异常数据，确保 100% 精准排期。
- **缓存复用**：针对同一视频的转写与归档任务，实现视频文件的物理复用，彻底避免冗余网络下载。

## 🚀 路线图 (Roadmap)

### 1. 深度交互增强 (Completed)
- [x] **视频时间轴联动 (Video Seek)**: 点击章节或高亮自动跳转播放器进度。
- [x] **原文细读 (Reading Mode)**: 结构化的全文字幕段落展示，支持点击跳转视频。
- [x] **音视频进度同步**: 播放时自动滚动高亮当前对应的字幕段落。

### 2. 智能功能补全
- [ ] **视频问答 (Chat)**: 在侧边栏实现基于当前视频上下文的 RAG 实时 AI 问答。
- [ ] **多语言自动翻译**: 将外语视频一键转写并翻译为中文摘要。
- [x] **全局检索 (Completed)**: 跨视频记录的标题、作者、描述及全文摘要关键词搜索定位。
- [x] **本地归档 (Completed)**: 支持视频、图片及弹幕的本地持久化存储与原生播放。

### 3. 工程化与导出 (Completed)
- [x] **自动化测试 & CI**: 全面的单元测试与 GitHub Actions 自动验证。
- [x] **多格式导出**: 支持导出为结构化 Markdown (Obsidian/Notion) 或标准 SRT 字幕。
- [ ] **离线大模型支持**: 集成 Ollama，支持完全离线的总结生成。
- [ ] **Docker 支持**: 容器化一键部署。

---
*Vidsight - 赋予视频深度检索与思考的能力。*
