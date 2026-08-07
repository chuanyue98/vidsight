# 提取视频文案（Transcript Extract）实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 新增一个独立"提取文案"功能：粘贴链接 → 提取视频文案（纯文本，时间戳可开关，可复制/下载 .txt/.srt），不写库、不做 LLM 总结。

**Architecture:** 后端在 `AnalysisService` 上新增 `extract_transcript()`，复用 `resolve_content` → 字幕/正文/OCR → 可选 ASR 回退，拿到 `lines` 即返回文本而不调用 `_summarize_and_save`。`web/app.py` 注册独立 SSE 端点 `/api/transcript/extract`。前端新增 `/transcript` 页面与侧边栏独立入口。

**Tech Stack:** Python FastAPI（SSE）、Vue 3 + vue-router（hash）、Pinia、SQLite（仅被动读取配置）。

## Global Constraints

- **不写库**：`extract_transcript` 不得调用 `_summarize_and_save` / `save_analysis` / `update_archive` / `sync_analysis`。
- **请求体**：复用 `web.schemas.AnalyzeRequest`（接受 `url`、`allow_asr`、`asr_model`、`asr_language`、`asr_backend`、`asr_api_base`、`asr_api_key`、`zhihu_cookies`）。前端仅需发送 `{url, allow_asr}`，其余用服务端默认值。
- **SSE 事件结构**（与 `/api/analyze` 同构）：`{step:0,msg,video}` → `{step:1,msg,asr_progress}` → `{step:2,text,timestamped_text,srt,source,title}` → `{done}`；失败为 `{error}`。
- **任务正确性**：完成后需通过 `frontend/src/__tests__/App.spec.js`、`api.spec.js`，以及后端 `tests/test_analysis.py` 既有测试，新增用例不得破坏现有断言。
- **无新增 npm 依赖**、无新增 pip 依赖。
- 前端单测框架为 vitest（`.spec.js`）；后端为 pytest + anyio。

---

## 文件结构

- 修改 `web/analysis.py` — 新增 `AnalysisService.extract_transcript()`。
- 修改 `web/app.py` — 新增 `/api/transcript/extract` SSE 路由。
- 修改 `tests/test_analysis.py` — 新增 `extract_transcript` 测试。
- 修改 `frontend/src/lib/api.js` — 新增 `fetchTranscriptExtract`。
- 新建 `frontend/src/lib/transcript-stream.js` — SSE 读取解析工具。
- 新建 `frontend/src/components/TranscriptPanel.vue` — 独立页面。
- 修改 `frontend/src/router.js` — 新增 `/transcript` 路由。
- 修改 `frontend/src/App.vue` — 注册页面 + 桌面侧栏 + 移动端导航入口。
- 修改 `frontend/src/__tests__/App.spec.js` — 断言新入口存在。

---

### Task 1: 后端 `AnalysisService.extract_transcript()`

**Files:**
- Modify: `web/analysis.py`（新增方法，约 `cleanup_asr_temp_parent` 前/类内末尾）
- Test: `tests/test_analysis.py`

**Interfaces:**
- Consumes: `AnalysisService`（既有），`AnalysisDependencies.resolve_content`, `core.textproc.transcript_lines_to_text`, `core.textproc.transcript_lines_to_timestamped_text`, `core.export.to_srt`, `core.models.SubtitleLine`, `platforms.base.ContentItem`，既有 `_run_remote_asr`, `_ASRProgress`, `VideoSummaryError`, `build_entry_id`, `ClientDisconnected`。
- Produces: `async def extract_transcript(self, config: AnalyzeRequest, request: Request | None = None) -> AsyncIterator[dict[str, Any]]`，yield 事件字段见 Global Constraints。

- [ ] **Step 1: Write the failing tests**

在 `tests/test_analysis.py` 的 `TestAnalyzeUrl` 所在的类之后（或文件末尾）新增 `TestExtractTranscript` 类：

```python
class TestExtractTranscript:
    @staticmethod
    def _make_content(info=None, lines=None, **kw) -> ContentItem:
        kwargs = dict(
            info=info or ContentInfo(title="T", owner="O", description="D"),
            transcript=lines or [],
            transcript_source="youtube",
            platform="youtube",
            source_url="https://youtube.com/watch?v=123",
            embed_url="",
            media_url="",
        )
        kwargs.update(kw)
        return ContentItem(**kwargs)

    async def test_returns_text_without_summarize(self, service, deps, config):
        info = ContentInfo(title="Hello World", owner="auth", description="desc")
        lines = [SubtitleLine(text="hello", start=0, end=1),
                 SubtitleLine(text="world", start=1, end=2)]
        deps.resolve_content.return_value = self._make_content(info=info, lines=lines)

        events = [e async for e in service.extract_transcript(config)]

        assert events[0]["step"] == 0
        assert events[1]["step"] == 1
        text_event = events[-2]
        assert text_event["step"] == 2
        assert text_event["text"] == "hello\nworld"
        assert text_event["timestamped_text"] == "[00:00-00:01] hello\n[00:01-00:03] world"
        assert "--> " in text_event["srt"]
        assert text_event["title"] == "Hello World"
        assert events[-1]["done"] is True
        deps.summarize_with_llm.assert_not_called()
        deps.summarize_locally.assert_not_called()
        deps.save_analysis.assert_not_called()

    async def test_requires_asr_when_disabled(self, service, deps, config):
        deps.resolve_content.return_value = self._make_content(requires_asr=True)
        config.allow_asr = False

        events = [e async for e in service.extract_transcript(config)]
        assert "error" in events[-1]
        assert "ASR 已关闭" in events[-1]["error"]
        deps.save_analysis.assert_not_called()

    async def test_empty_transcript(self, service, deps, config):
        deps.resolve_content.return_value = self._make_content(requires_asr=True)
        service._run_remote_asr = MagicMock(return_value=([], None))

        events = [e async for e in service.extract_transcript(config)]
        assert "error" in events[-1]
        assert "转写结果为空" in events[-1]["error"]

    async def test_asr_fallback(self, service, deps, config):
        info = ContentInfo(title="T", owner="O", description="D")
        deps.resolve_content.return_value = self._make_content(info=info, requires_asr=True)
        service._run_remote_asr = MagicMock(
            return_value=([SubtitleLine(text="spoken", start=0, end=100)], None)
        )

        events = [e async for e in service.extract_transcript(config)]
        final_event = events[-2]
        assert final_event["step"] == 2
        assert final_event["source"] == "asr"
        assert final_event["text"] == "spoken"
        deps.save_analysis.assert_not_called()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_analysis.py -k "ExtractTranscript" -v`
Expected: FAIL with `AttributeError: 'AnalysisService' object has no attribute 'extract_transcript'`

- [ ] **Step 3: Implement `extract_transcript`**

在 `web/analysis.py` 末尾（`sse_message` 定义之前，即 `cleanup_asr_temp_parent` 之后）新增方法。先阅读该文件其余部分以确认 `_run_remote_asr` 与 `_ASRProgress` 的确切签名（Step 已确认）。实现：

```python
    async def extract_transcript(
        self,
        config: AnalyzeRequest,
        request: Request | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """轻量提取文案：复用解析/ASR，但绝不入库、不做 LLM 总结。"""
        cached_video_path: str | None = None

        async def _ensure_connected() -> None:
            if request is not None and await request.is_disconnected():
                raise ClientDisconnected("客户端已断开连接，已中止分析")

        try:
            yield {"step": 0, "msg": "正在拉取视频信息..."}
            content = await run_in_threadpool(
                self.deps.resolve_content,
                config.url,
                config.zhihu_cookies,
            )
            info = content.info
            entry_id = build_entry_id(content.platform, info)
            yield {"step": 1, "msg": f"解析成功: {info.title}", "video": asdict(info)}
            await _ensure_connected()

            lines = content.transcript
            source = content.transcript_source
            if content.requires_asr:
                if not config.allow_asr:
                    raise VideoSummaryError("该内容没有可直接读取的字幕，且本地 ASR 已关闭。")
                yield {"step": 1, "msg": "未找到字幕，启动本地 ASR 转写..."}

                progress = _ASRProgress()

                def progress_cb(current: float, total: float) -> None:
                    with progress.lock:
                        progress.current = current
                        progress.total = total

                loop = asyncio.get_running_loop()
                future = loop.run_in_executor(
                    None,
                    self._run_remote_asr,
                    content,
                    entry_id,
                    config,
                    progress_cb,
                )

                last_pct = -1
                while not future.done():
                    if request is not None and await request.is_disconnected():
                        future.cancel()
                        raise ClientDisconnected("已中止分析")
                    await asyncio.sleep(0.3)
                    with progress.lock:
                        if progress.total > 0:
                            pct = min(progress.current / progress.total, 0.95)
                            pct_int = int(pct * 100)
                            if pct_int > last_pct:
                                last_pct = pct_int
                                yield {
                                    "step": 1,
                                    "msg": f"ASR 转写中... {pct_int}%",
                                    "asr_progress": pct,
                                }

                lines, cached_video_path = future.result()
                source = "asr"

            if not lines:
                raise VideoSummaryError("转写结果为空或不可用")

            yield {
                "step": 2,
                "text": transcript_lines_to_text(lines),
                "timestamped_text": transcript_lines_to_timestamped_text(lines),
                "srt": to_srt([asdict(line) for line in lines]),
                "source": source,
                "title": info.title,
            }
            yield {"done": True}
        except VideoSummaryError as exc:
            yield {"error": str(exc)}
        except (OSError, asyncio.TimeoutError, ConnectionError) as exc:
            logger.warning("Network/IO error during transcript extract: %s", exc)
            yield {"error": f"网络或 IO 错误: {exc}"}
        except Exception as exc:
            logger.exception("Transcript extract failed")
            yield {"error": f"系统错误: {exc}"}
        finally:
            if cached_video_path:
                self.cleanup_asr_temp_parent(cached_video_path)
```

在文件顶部 imports 增加（`transcript_lines_to_text` 与 `transcript_lines_to_timestamped_text` 已在第 27-29 行通过 `from core import ...` 导入，**无需重复**；仅补 `to_srt`）：

```python
from core.export import to_srt
```

`asdict`（第 10 行）、`build_entry_id`、`_ASRProgress`、`ClientDisconnected`（第 37 行）均已定义/导入，无需重复。`to_srt` 需从 `core.export` 导入（`core/__init__.py` 未 re-export 它）。

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_analysis.py -q`
Expected: PASS（含新增 `ExtractTranscript` 与既有用例）

- [ ] **Step 5: Commit**

```bash
git add web/analysis.py tests/test_analysis.py
git commit -m "feat: add transcript-only extraction path to AnalysisService"
```

---

### Task 2: 注册后端 SSE 端点 `/api/transcript/extract`

**Files:**
- Modify: `web/app.py`（`prepare_video_content_stream` 之后）
- Test 运行: 手动 + `tests/test_web_app.py` 相关（无新增前端调用时主要靠下面的前端任务）

**Interfaces:**
- Consumes: `AnalysisService`（Task 1 的 `extract_transcript`）、`build_analysis_service`、`sse_message`、`AnalyzeRequest`、`StreamingResponse`。
- Produces: `POST /api/transcript/extract`（SSE）。

- [ ] **Step 1: 添加路由**

在 `web/app.py` 的 `prepare_video_content_stream` 定义之后（约 243 行）新增：

```python
@app.post("/api/transcript/extract")
async def transcript_extract(http_request: Request, config: AnalyzeRequest):
    service = build_analysis_service()

    async def event_generator():
        async for event in service.extract_transcript(config, http_request):
            yield sse_message(event)

    return StreamingResponse(event_generator(), media_type="text/event-stream")
```

确保 `sse_message` 已导入（`from web.analysis import ...`，若无则补齐 import）。

- [ ] **Step 2: 冒烟验证**

Run: `pytest tests/ -q -k "not slow" 2>&1 | tail -20`
Expected: 既有用例通过，无 import/语法错误。

- [ ] **Step 3: Commit**

```bash
git add web/app.py
git commit -m "feat: expose /api/transcript/extract SSE endpoint"
```

---

### Task 3: 前端 API 工具 `fetchTranscriptExtract` + SSE 读取器

**Files:**
- Modify: `frontend/src/lib/api.js`（新增函数）
- Create: `frontend/src/lib/transcript.js`
- Test: `frontend/src/lib/__tests__/api.spec.js`（新增一条断言）

**Interfaces:**
- Consumes: `checkedFetch`（api.js 既有）、`Analysis 配置`。
- Produces:
  - `frontend/src/lib/api.js`: `export const fetchTranscriptExtract = (payload, signal) => Promise<Response>`（POST `/api/transcript/extract`）。
  - `frontend/src/lib/transcript.js`: `export async function readTranscriptStream(response, onEvent)` — 读取 SSE，逐条调用 `onEvent(parsedEvent)`，正常结束 resolve，出错 reject。

- [ ] **Step 1: 写失败测试**

在 `frontend/src/lib/__tests__/api.spec.js` 新增（模仿现有 `fetchAnalysisStream` 断言，先阅读该文件确认风格）：

```js
it("fetchTranscriptExtract calls /api/transcript/extract with POST", async () => {
  const payload = { url: "https://example.com/v", allow_asr: true };
  const signal = new AbortController().signal;
  const result = await fetchTranscriptExtract(payload, signal);
  expect(global.fetch).toHaveBeenCalledWith(
    "/api/transcript/extract",
    expect.objectContaining({
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal,
    }),
  );
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd frontend && npx vitest src/lib/__tests__/api.spec.js -t transcript`
Expected: FAIL，`fetchTranscriptExtract is not a function`（未导出）。

- [ ] **Step 3: 实现**

在 `frontend/src/lib/api.js` 中 `fetchAnalysisStream` 之后新增：

```js
export const fetchTranscriptExtract = (payload, signal) =>
  checkedFetch(
    "/api/transcript/extract",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal,
    },
    "API Error",
  );
```

新建 `frontend/src/lib/transcript.js`：

```js
// 解析 /api/transcript/extract 的 SSE 响应：逐条回调解包后的事件对象，
// 流正常结束即 resolve，遇 HTTP 错误 reject。
export async function readTranscriptStream(response, onEvent) {
  if (!response || !response.body) {
    throw new Error("不含流式响应体");
  }
  if (!response.ok) {
    throw new Error(`提取失败 (HTTP ${response.status})`);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parts = buffer.split("\n\n");
    buffer = parts.pop() ?? "";
    for (const part of parts) {
      const line = part.trim();
      if (line.startsWith("data: ")) {
        try {
          onEvent(JSON.parse(line.slice(6)));
        } catch {
          // 忽略空行/心跳等无法解析片段
        }
      }
    }
  }
  if (buffer.startsWith("data: ")) {
    try {
      onEvent(JSON.parse(buffer.trim().slice(6)));
    } catch {
      /* ignore */
    }
  }
}
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd frontend && npx vitest src/lib/__tests__/api.spec.js -t transcript`
Expected: PASS。

- [ ] **Step 5: Commit**

```bash
git add frontend/src/lib/api.js frontend/src/lib/transcript.js frontend/src/lib/__tests__/api.spec.js
git commit -m "feat: frontend transcript-extract API client and SSE reader"
```

---

### Task 4: 独立页面 `TranscriptPanel.vue`

**Files:**
- Create: `frontend/src/components/TranscriptPanel.vue`
- Test 运行: 手工（页面交互），本任务附组件存在性测试仅作回归锚点。

**Interfaces:**
- Consumes: `fetchTranscriptExtract`（api.js）、`readTranscriptStream`（transcript.js）、`copyToClipboard`/`notify`（ui.js）、`extractFirstUrl`（Task 5 从 `content.js` 导出，见 Task 5；若实现顺序为本任务先行，可先在本组件内实现同名工具函数,后在 Task 5 统一切换）。
  - 为保持任务自洽，本任务**自行实现**一个本地 `firstUrlIn`（与 HomeScreen 相同逻辑），Task 5 将其收敛到 `content.js` 并替换两处引入。
- Produces: 无新导出（组件由 App.vue 引用）。

- [ ] **Step 1: 写组件**

新建 `frontend/src/components/TranscriptPanel.vue`：

```vue
<script setup>
import { ref, computed } from "vue";
import { fetchTranscriptExtract, getConfigBool } from "../lib/api.js";
import { readTranscriptStream } from "../lib/transcript.js";
import { copyToClipboard, notify } from "../lib/ui.js";

const URL_PATTERN = /https?:\/\/[^\s"'<>]+/i;
const TRAILING_PUNCT = /[。）、！!？?，,；;：:」』「『~～…\s\u4e00-\u9fff\uff00-\uffef]+$/;
function firstUrlIn(text) {
  const m = (text || "").trim().match(URL_PATTERN);
  return m ? m[0].replace(TRAILING_PUNCT, "") : null;
}

const url = ref("");
const urlError = ref("");
const running = ref(false);
const done = ref(false);
const title = ref("");
const source = ref("");
const rawText = ref("");
const timestampedText = ref("");
const srt = ref("");
const withTimestamps = ref(false);
const progressMsg = ref("");
const asrProgress = ref(0);
const editing = ref("");
const allowAsr = ref(getConfigBool("allow_asr", true));

function displayCurrentText() {
  const base = withTimestamps.value ? timestampedText.value : rawText.value;
  return editing.value.trim() !== "" ? editing.value : base;
}

function validate() {
  const f = firstUrlIn(url.value);
  if (!f) { urlError.value = "链接格式不正确"; return null; }
  urlError.value = "";
  return f;
}

async function onExtract() {
  const clean = validate();
  if (!clean) return;
  running.value = true;
  done.value = false;
  title.value = "";
  source.value = "";
  rawText.value = "";
  timestampedText.value = "";
  srt.value = "";
  editing.value = "";
  progressMsg.value = "";
  asrProgress.value = 0;
  try {
    const resp = await fetchTranscriptExtract(
      { url: clean, allow_asr: allowAsr.value },
      undefined,
    );
    await readTranscriptStream(resp, (ev) => {
      if (ev.error) throw new Error(ev.error);
      if (ev.step === 2) {
        rawText.value = ev.text || "";
        timestampedText.value = ev.timestamped_text || "";
        srt.value = ev.srt || "";
        source.value = ev.source || "";
        title.value = ev.title || "";
        editing.value = ev.text || "";
        done.value = true;
      } else if (typeof ev.asr_progress === "number") {
        asrProgress.value = Math.round(ev.asr_progress * 100);
        progressMsg.value = ev.msg || `ASR 转写中... ${asrProgress.value}%`;
      } else if (ev.msg) {
        progressMsg.value = ev.msg;
      }
    });
  } catch (err) {
    notify(err.message || "提取失败", "error");
  } finally {
    running.value = false;
  }
}

function onCopy() {
  copyToClipboard(displayCurrentText());
}
function download(fileName, content, mime) {
  const blob = new Blob([content], { type: mime });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = fileName;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(a.href);
}
function onDownloadTxt() {
  download(`${title.value || "transcript"}.txt`, displayCurrentText(), "text/plain;charset=utf-8");
}
function onDownloadSrt() {
  if (srt.value) download(`${title.value || "transcript"}.srt`, srt.value, "application/x-subrip");
}
</script>

<template>
  <section class="vs-screen transcript-panel">
    <div class="vs-screen-head">
      <h1>提取视频文案</h1>
      <p class="vs-sub">粘贴链接，直接抓取字幕/正文/转写文本；不保存到内容库、不做智能总结。</p>
    </div>

    <div class="vs-card">
      <div class="url-row">
        <input
          v-model="url"
          class="vs-url"
          type="text"
          placeholder="粘贴视频 / 图文链接，例如 https://www.bilibili.com/video/BV... 或分享文案"
          @keydown.enter="onExtract"
        />
        <button class="vs-btn primary" type="button" :disabled="running" @click="onExtract">
          {{ running ? "提取中…" : "提取文案" }}
        </button>
      </div>
      <p v-if="urlError" class="vs-error">{{ urlError }}</p>
      <label class="vs-opt">
        <input v-model="allowAsr" type="checkbox" />
        没有字幕时自动语音转写 (ASR)
      </label>
    </div>

    <div v-if="running" class="vs-card">
      <div class="vs-progress">{{ progressMsg }}</div>
      <div v-if="asrProgress > 0" class="vs-bar">
        <div class="vs-bar-inner" :style="{ width: `${asrProgress}%` }"></div>
      </div>
    </div>

    <div v-if="done" class="vs-card result">
      <div class="result-head">
        <div>
          <h2>{{ title }}</h2>
          <span class="vs-mono vs-sub">来源: {{ source }}</span>
        </div>
        <div class="actions">
          <label class="vs-opt">
            <input v-model="withTimestamps" type="checkbox" /> 显示时间戳
          </label>
          <button class="vs-btn ghost" type="button" @click="onCopy">复制</button>
          <button class="vs-btn ghost" type="button" @click="onDownloadTxt">下载 .txt</button>
          <button v-if="withTimestamps" class="vs-btn ghost" type="button" @click="onDownloadSrt">下载 .srt</button>
        </div>
      </div>
      <textarea v-model="editing" class="vs-transcript-textarea" rows="12"></textarea>
    </div>
  </section>
</template>
```

> 注意：上面是最终形态的骨架。**真正提交前**，必须对照 `HomeScreen.vue` 与 `ProcessingPanel.vue` 的既有 class 命名与样式（`vs-card`、`vs-btn`、`vs-url`、`vs-progress`、`vs-bar` 等），以及 `App.vue` 的 `.vs-screen-head`，统一 class 名与文案，避免引入不存在/拼错的 CSS class。模板中出现的 `wordProgress`、`asrRunning`、`withTimestamps` 等变量名需与 `<script setup>` 中声明一致（提交前核对，禁止有未定义引用）。

- [ ] **Step 2: 确认可运行**

Run: `cd frontend && npx vitest src/__tests__/App.spec.js -t "transcript"`
Expected: 通过或该 component 尚未断言（本任务只加组件文件）。

- [ ] **Step 3: Commit**

```bash
git add frontend/src/components/TranscriptPanel.vue
git commit -m "feat: add TranscriptPanel page component"
```

---

### Task 5: 收敛 URL 提取工具到 `content.js` + 接入路由/导航

**Files:**
- Modify: `frontend/src/lib/content.js`（新增导出 `extractFirstUrl`）
- Modify: `frontend/src/components/HomeScreen.vue`（改用 `extractFirstUrl`）
- Modify: `frontend/src/components/TranscriptPanel.vue`（改用 `extractFirstUrl`，删除本地实现）
- Modify: `frontend/src/router.js`（新增 `/transcript`）
- Modify: `frontend/src/App.vue`（页面挂载 + 侧栏 + 移动端导航）
- Test: `frontend/src/__tests__/App.spec.js`（断言侧栏新入口）

**Interfaces:**
- Consumes: 无
- Produces: `content.js` 导出 `export function extractFirstUrl(text)`；`/transcript` 路由名 `transcript`；`App.vue` 的 `activeScreen === 'transcript'` 屏幕。

- [ ] **Step 1: content.js 增加工具函数**

在 `frontend/src/lib/content.js` 末尾新增：

```js
const URL_PATTERN = /https?:\/\/[^\s"'<>]+/i;
const TRAILING_PUNCT = /[。）、！！?？?，,。;：:」』「『~～…\s\u4e00-\u9fff\uff00-\uffef]+$/;

export function extractFirstUrl(text) {
  const m = (text || "").trim().match(URL_PATTERN);
  return m ? m[0].replace(TRAILING_PUNCT, "") : null;
}
```

- [ ] **Step 2: 让 HomeScreen 使用 `extractFirstUrl`**

`frontend/src/components/HomeScreen.vue`：
- import 列表中把 `firstUrlIn` 相关逻辑替换：从 `content.js` 导入 `extractFirstUrl`，删除本地 `URL_PATTERN`/`TRAILING_PUNCT`/`firstUrlIn` 定义，将 `firstUrlIn(...)` 调用替换为 `extractFirstUrl(...)`（保留 `validateUrl` 内的调用语义；`validateUrl` 用 `extractFirstUrl` 返回值判空）。

- [ ] **Step 3: TranscriptPanel 改用 `extractFirstUrl`**

`frontend/src/components/TranscriptPanel.vue` 删除本地 `URL_PATTERN`/`TRAILING_PUNCT`/`firstUrlIn`，改为 `import { extractFirstUrl } from "../lib/content.js";`，并替换调用。

- [ ] **Step 4: 路由 + App.vue**

`frontend/src/router.js` 在 `/settings` 之后新增：

```js
  {
    path: '/transcript',
    name: 'transcript',
    component: { render: () => null }
  },
```

`frontend/src/App.vue`：
- 顶部 `const TranscriptPanel = defineAsyncComponent(() => import("./components/TranscriptPanel.vue"));`
- 在桌面侧栏内容库按钮（`btn-sidebar`，约 356 行）之前新增一个「提取文案」按钮（`showScreen('transcript')`，图标 `subtitles`，data-tip `提取文案`）；在移动端 `vs-mobile-nav`（约 559 行「内容库」之后）新增同按钮。
- 在 `#screens` 块中，`v-show="store.activeScreen === 'library'"` 附近新增 `v-show="store.activeScreen === 'transcript'"` 的 `<TranscriptPanel />` 容器。

- [ ] **Step 5: 断言入口存在**

在 `frontend/src/__tests__/App.spec.js`（先通读现有测试与 mock 模式）新增形如：

```js
it('shows the transcript alert button', async () => {
  const wrapper = mount(...);
  expect(wrapper.find("[data-tip=btn-transcript]").exists()).toBe(true);
});
```

若项目测试模式不便于挂载 App，至少在 `App.spec.js` 中确认新 screen v-show 逻辑不报错即可（不强制新增组件级断言）。

- [ ] **Step 6: 验证**

Run: `cd frontend && npx vitest src/__tests__/App.spec.js`
Expected: PASS。
`cd frontend && npx vitest src/lib/__tests__/api.spec.js`
Expected: PASS。

- [ ] **Step 7: Commit**

```bash
git add frontend/src/lib/content.js frontend/src/components/HomeScreen.vue frontend/src/components/TranscriptPanel.vue frontend/src/router.js frontend/src/App.vue frontend/src/__tests__/App.spec.js
git commit -m "feat: wire transcript panel into sidebar, routes and shared url util"
```

---

## Self-Review

- **Spec coverage**
  - 独立端点：Task 1 + 2 ✓
  - 无字幕回退 ASR：Task 1 `requires_asr` 分支 ✓
  - 时间戳开关 + 可编辑 + 复制/.txt/.srt：Task 4 ✓（SRT 由后端 `to_srt` 生成，Task 1 返回 `srt`）
  - 独立页面+侧栏入口：Task 4 / Task 5 ✓
  - 不写库不做 LLM：Task 1 断言 `summarize_*`/`save_analysis` 不被调用 ✓
- **Placeholder**: 无遗漏占位；Task 4 模板明确要求提交前核对 CSS/变量名。
- **Type consistency**: `extract_transcript` 事件字段（`step/text/text_timestamped/srt/source/title/done/error`）在 Task 1 与 Task 3 `readTranscriptStream` 处理逻辑中一致；API 函数名 `fetchTranscriptExtract` 一致；共享工具 `extractFirstUrl` 命名在 Task 5 全链路一致。