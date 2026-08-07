# 提取视频文案（Transcript Extract）设计

日期：2026-08-07
状态：已批准
范围：后端新端点 + 前端独立页面，纯提取文案，不写库、不做 LLM 总结

## 背景与需求

用户有一个明确的轻量需求：拿到一个链接，只需要**提取它的视频文案**，不想走完整的"解析视频"流程（下载、ASR、LLM 总结、入库、归档、同步）。

项目现有能力已经包含完整的文案提取路径（B站字幕 API、图文平台正文、小红书 OCR、ASR 语音转写），只是全部被包在 `AnalysisService.analyze_url()` 的完整分析编排里，无法单独使用。

本设计把**提取文案**从完整分析中拆出，作为一个独立、轻量、不落库的功能。

## 需求要点（已与用户确认）

- 独立页面/标签，不混入主页解析流程
- 粘贴链接 → 提取文案（纯文本）
- **时间戳可单独开关**：关 = 纯文本；开 = `[mm:ss-mm:ss]` 带时间戳文本
- 可复制（一键）、可下载 .txt；时间戳开启时可下载 .srt
- 文本可编辑（改完再复制/下载）
- 无字幕时回退 ASR 语音转写
- **不写库、不做 LLM 总结、不归档、不同步**
- 输入自动抠链（复用 `firstUrlIn`）

## 已确认的交互决策

- 入口：**侧边栏独立图标按钮**（非主页加开关）
- 下载逻辑：
  - 时间戳开关关 → 仅 .txt
  - 时间戳开关开 → .txt 与 .srt 都给

## 架构与数据流

### 后端：新增 SSE 端点 `POST /api/transcript/extract`

与 `/api/analyze` 平行，复用 `AnalysisService` 的步骤 0→1→2，拿到 `lines` 后立刻返回。

请求体（复用 `AnalyzeRequest` 的子集）：

```json
{
  "url": "https://...",
  "zhihu_cookies": null,
  "asr_model": null,
  "allow_asr": true
}
```

SSE 事件（与现有 `/api/analyze` 同构，前端可复用 `fetchAnalysisStream`）：

| 事件 | 字段 | 说明 |
|---|---|---|
| `{step:0, msg, video}` | `video` = ContentInfo | 拉取视频信息，返回标题/作者/平台 |
| `{step:1, msg, asr_progress}` | 0..1 | 无字幕时启动 ASR 回退，复用 `_run_remote_asr` 的进度上报 |
| `{step:2, text, timestamped_text, srt, source, title}` | | 文案就绪，`srt` 由后端用 `to_srt` 生成，结束 |
| `{error}` | | 失败（ASR 关闭/无字幕/网络错误等） |
| `{done}` | | 兜底收尾 |

实现：在 `AnalysisService` 新增方法 `extract_transcript(config) -> AsyncIterator[dict]`，内部：
1. `self.deps.resolve_content(url, cookies)` → `ContentInfo`、`ContentItem`
2. 若 `content.requires_asr`：校验 `allow_asr`，执行 ASR（复用 `_run_remote_asr`），`source="asr"`
3. 否则 `lines = content.transcript`，`source = content.transcript_source`
4. `lines` 为空 → `VideoSummaryError("转写结果为空或不可用")`
5. 返回：
   - `text = transcript_lines_to_text(lines)`
   - `timestamped_text = transcript_lines_to_timestamped_text(lines)`
   - `srt = to_srt([asdict(l) for l in lines])`
   - `source`、`info.title`

`web/app.py` 注册：

```python
@app.post("/api/transcript/extract")
async def transcript_extract(req: AnalyzeRequest, request: Request):
    ... # 复用 analyze 的 SSE StreamingResponse 模式
```

注意：**不调用** `_summarize_and_save`、`archive_task`、`sync_analysis`；`finally` 中仍执行 `cleanup_asr_temp_parent` 清理 ASR 临时文件。

### 前端：新页面 `TranscriptPanel.vue`

- 新增路由 `/transcript`（`router.js` 加占位路由，模板留空）
- `App.vue`：
  - `activeScreen === 'transcript'` 分支，`v-show` 显示 `TranscriptPanel`
  - 桌面侧边栏加「提取文案」图标按钮（`material-symbols` `subtitles`），置于内容库按钮旁
  - 移动端底部导航同步加该入口
- 三段式布局：
  1. **输入区**：URL 输入框 + 「提取文案」按钮；用 `firstUrlIn` 自动抠链；ASR 开关复用配置（`allow_asr`）
  2. **进度区**：轻量进度条（仅 step0/1，含 ASR 百分比），仿 `ProcessingPanel` 的步骤/进度显示但不做完整五步
  3. **结果区**：
     - 时间戳开关（默认关）→ 切换 `text` / `timestamped_text` 显示
     - 可编辑 `textarea`（用户可改）
     - 按钮：一键复制（`copyToClipboard`）、下载 .txt（时间戳关）；下载 .txt + .srt（时间戳开）

SRT 生成：**由后端生成**，在 `step:2` 事件中一并返回 `srt` 字段（复用 `core/export.to_srt`，接收 `[SubtitleLine]` 的 dict 形式），前端只做下载，避免重复实现。

### 平台支持

平台分发复用 `platforms/resolver.resolve_content()`，全部 8 个平台自动支持：B站 / 抖音 / 小红书 / 知乎 / 微信 / 网易云 / 推特 / yt-dlp。

## 错误处理

| 场景 | 行为 |
|---|---|
| 无字幕 且 `allow_asr=false` | 报错：`该内容没有可直接读取的字幕，且本地 ASR 已关闭。`，提示用完整解析 |
| ASR 转写失败 / 网络错误 | 复用现有 `VideoSummaryError` / OSError 分支，SSE 返回 `{error}` |
| lines 为空 | `转写结果为空或不可用` |
| 客户端断开 | 复用 `_ensure_connected` 的 `ClientDisconnected` 中止逻辑 |

## 测试

- 后端：`tests/` 下新增或扩展用例，覆盖 `extract_transcript` 的纯字幕路径（mock `resolve_content` 返回字幕）与 ASR 回退路径（mock `_run_remote_asr`），断言**不调用** `_summarize_and_save`
- 前端：手工验证三条链路（纯字幕 / ASR 回退 / 无字幕且关 ASR）

## 不做的事（YAGNI）

- 不写库、不做 LLM 总结、不归档、不同步
- 不做批量提取、不做历史记录
- 不改动现有 `/api/analyze` 流程
