# ProcessingPanel Vue Migration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把解析流程屏幕（`#screen-processing` 的 SSE 流状态机：日志、进度条、5 步骤条、取消/重试/复制日志/查看结果）从 legacy-app.js 迁成 Vue 组件。

**Architecture:** 沿用 ReadingPanel/LibraryPanel 已验证的配方——`ProcessingPanel.vue` 持有全部响应式状态并暴露 `startParse(url)`/`handleFileUpload(file)` 方法（供 legacy 通过 `window.__vidsightApp` 调用，和 `requestProofread` 同模式）；`lib/processingBridge.js`（reactive 单例）承担 Vue→legacy 的两个退出点回调：`onComplete`（解析完成，legacy 渲染工作台）、`onExit`（取消/失败态返回首页）。

**Tech Stack:** Vue 3 `<script setup>`、Vitest + @vue/test-utils（已有）、现有 `lib/api.js` / `lib/ui.js` / `lib/content.js` / `lib/debug.js`。原生 `ReadableStream`/`TextEncoder`/`TextDecoder` 已确认在项目的 jsdom 测试环境下可用（spike 验证通过）。

**Spec:** `docs/superpowers/specs/2026-07-07-processing-panel-vue-migration-design.md`

## Global Constraints

- 行为必须与现状逐字段一致：日志文案、进度百分比公式（`(step+1)*20`，运行中上限 95%，完成后 100%）、状态标题/标签文案、步骤"已完成/处理中.../等待中"文案、终态判断（done 不显示复制日志/重试按钮；cancelled/error 显示）。
- 复制日志读取的文本用 `logLines.map(l => l.text).join("")`（无分隔符），忠实复刻原 `.textContent` 行为，不做"修复"。
- `startParse`/`handleFileUpload` 合并成内部 `runPipeline(commandLabel, requestFn, successNote)` 共享逻辑，仅通过 `successNote` 参数区分完成日志文案（"analysis" vs "upload analysis"）。
- `copyToClipboard` 从 legacy-app.js 移到 `lib/ui.js`，供 ProcessingPanel 和仍在 legacy 的 `btn-wb-copy` 共用。
- Home 屏幕的 URL 输入框/拖拽区/文件选择保留在 legacy，只改成调用 `window.__vidsightApp.startParse(url)` / `.handleFileUpload(file)`；空值校验（"请输入 URL"）在组件内部做，legacy 不重复判断。
- 所有 bridge 回调用可选链调用（`processingBridge.onComplete?.(...)`）。
- 迁移后必须 `npm run build` 重建 `web/static` 并一并提交（CI 强制校验构建产物与源码一致）。
- 测试命令：前端 `npm run test`，后端 `./run_tests.sh`。

---

### Task 1: processingBridge + copyToClipboard 移入 lib/ui.js

**Files:**
- Create: `frontend/src/lib/processingBridge.js`
- Modify: `frontend/src/lib/ui.js`
- Test: `frontend/src/lib/__tests__/ui.spec.js`（在现有文件里追加）

**Interfaces:**
- Produces:
  - `processingBridge = reactive({ onComplete: null, onExit: null })`
  - `copyToClipboard(text)`（async，成功/失败分别调用 `notify`）

- [ ] **Step 1: 写 processingBridge（数据对象，无逻辑，不单独测）**

`frontend/src/lib/processingBridge.js`：

```js
import { reactive } from "vue";

// legacy-app.js 与 ProcessingPanel 之间的唯一通道，模式同 libraryBridge：
// onComplete(finalData, finalDuration) — 解析完成，legacy 渲染工作台并切屏
// onExit() — 取消/失败态点"返回首页"，或空闲时点"取消"，legacy 切回首页
export const processingBridge = reactive({
  onComplete: null,
  onExit: null,
});
```

- [ ] **Step 2: 在 ui.spec.js 写失败测试**

打开 `frontend/src/lib/__tests__/ui.spec.js`，在文件顶部 import 中加入 `copyToClipboard`：

```js
import { notify, confirmDialog, copyToClipboard } from "../ui.js";
```

在文件末尾追加：

```js
describe("copyToClipboard", () => {
  beforeEach(() => {
    mountConfirmModalDom();
    Object.assign(navigator, { clipboard: { writeText: vi.fn(() => Promise.resolve()) } });
  });

  it("writes text to clipboard and notifies success", async () => {
    await copyToClipboard("hello");
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith("hello");
    const toast = document.querySelector("#toast-root .vs-toast.success");
    expect(toast).not.toBeNull();
  });

  it("notifies error when clipboard write rejects", async () => {
    navigator.clipboard.writeText = vi.fn(() => Promise.reject(new Error("denied")));
    await copyToClipboard("hello");
    const toast = document.querySelector("#toast-root .vs-toast.error");
    expect(toast).not.toBeNull();
  });
});
```

Since `vi` isn't imported yet in this file, also update the top import line:

```js
import { describe, it, expect, beforeEach, vi } from "vitest";
```

- [ ] **Step 3: 跑测试确认失败**

Run: `npm run test -- frontend/src/lib/__tests__/ui.spec.js`
Expected: FAIL（`copyToClipboard` 未从 `ui.js` 导出）

- [ ] **Step 4: 把 copyToClipboard 加进 lib/ui.js**

打开 `frontend/src/lib/ui.js`，顶部 import 改为：

```js
import { escapeHtml } from "./content.js";
import { debugLog, reportError } from "./debug.js";
```

在文件末尾（`confirmDialog` 函数之后）追加：

```js
export async function copyToClipboard(text) {
    try {
        await navigator.clipboard.writeText(text);
        notify("已复制到剪贴板", "success");
    } catch (err) {
        reportError('Failed to copy: ', err);
        notify("复制失败，请手动选择文字复制", "error");
    }
}
```

- [ ] **Step 5: 跑测试确认通过**

Run: `npm run test -- frontend/src/lib/__tests__/ui.spec.js`
Expected: PASS（原有 3 个 + 新增 2 个 = 5 个）

- [ ] **Step 6: Commit**

```bash
git add frontend/src/lib/processingBridge.js frontend/src/lib/ui.js frontend/src/lib/__tests__/ui.spec.js
git commit -m "feat: add processingBridge and move copyToClipboard into lib/ui.js"
```

---

### Task 2: ProcessingPanel 组件

**Files:**
- Create: `frontend/src/components/ProcessingPanel.vue`
- Test: `frontend/src/components/__tests__/ProcessingPanel.spec.js`

**Interfaces:**
- Consumes: Task 1 的 `processingBridge`、`copyToClipboard`；`lib/api.js` 的 `createAnalyzePayload(url)` / `fetchAnalysisStream(payload, signal)` / `uploadLocalAnalysis(file, signal)`；`lib/ui.js` 的 `notify(msg, type)`；`lib/debug.js` 的 `debugWarn`；`lib/content.js` 的 `formatDuration(seconds)`。
- Produces: `ProcessingPanel.vue` 暴露 `startParse(url)` / `handleFileUpload(file)`（供 Task 3 的 App.vue `defineExpose` 转发）。

- [ ] **Step 1: 写测试用的 SSE 流构造工具 + 失败测试**

`frontend/src/components/__tests__/ProcessingPanel.spec.js`：

```js
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import ProcessingPanel from "../ProcessingPanel.vue";
import { processingBridge } from "../../lib/processingBridge.js";

vi.mock("../../lib/api.js", () => ({
  createAnalyzePayload: vi.fn((url) => ({ url })),
  fetchAnalysisStream: vi.fn(),
  uploadLocalAnalysis: vi.fn(),
}));
vi.mock("../../lib/ui.js", () => ({
  notify: vi.fn(),
  copyToClipboard: vi.fn(),
}));

import { createAnalyzePayload, fetchAnalysisStream, uploadLocalAnalysis } from "../../lib/api.js";
import { notify, copyToClipboard } from "../../lib/ui.js";

// 构造一个可手动 push 事件、且在 abort signal 触发时自动 error 的 SSE 流，
// 模拟真实 fetch 的行为：signal.abort() 会让挂起的 reader.read() 以
// AbortError 拒绝（jsdom/Node 的 ReadableStream 不会自动帮我们做这件事，
// 因为这里没有真实网络请求，所以要手动接线）。
function makeSseStream() {
  let controllerRef;
  const stream = new ReadableStream({
    start(controller) {
      controllerRef = controller;
    },
  });
  const encoder = new TextEncoder();
  return {
    body: stream,
    push(obj) {
      controllerRef.enqueue(encoder.encode(`data: ${JSON.stringify(obj)}\n\n`));
    },
    close() {
      controllerRef.close();
    },
    wireAbort(signal) {
      signal.addEventListener("abort", () => {
        controllerRef.error(Object.assign(new Error("The operation was aborted"), { name: "AbortError" }));
      });
    },
  };
}

function mockStreamOnce(mockFn, sse) {
  mockFn.mockImplementationOnce((...args) => {
    const signal = args[args.length - 1];
    sse.wireAbort(signal);
    return Promise.resolve({ body: sse.body });
  });
}

let mounted = [];
function mountPanel() {
  const wrapper = mount(ProcessingPanel);
  mounted.push(wrapper);
  return wrapper;
}

describe("ProcessingPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    processingBridge.onComplete = vi.fn();
    processingBridge.onExit = vi.fn();
  });

  afterEach(() => {
    mounted.forEach((w) => w.unmount());
    mounted = [];
    processingBridge.onComplete = null;
    processingBridge.onExit = null;
  });

  it("startParse('') warns and does not call fetchAnalysisStream", () => {
    const wrapper = mountPanel();
    wrapper.vm.startParse("");
    expect(notify).toHaveBeenCalledWith("请输入 URL", "warning");
    expect(fetchAnalysisStream).not.toHaveBeenCalled();
  });

  it("handleFileUpload(null) is a no-op", () => {
    const wrapper = mountPanel();
    wrapper.vm.handleFileUpload(null);
    expect(uploadLocalAnalysis).not.toHaveBeenCalled();
  });
});
```

- [ ] **Step 2: 跑测试确认失败**

Run: `npm run test -- frontend/src/components/__tests__/ProcessingPanel.spec.js`
Expected: FAIL（`ProcessingPanel.vue` 不存在）

- [ ] **Step 3: 写 ProcessingPanel.vue**

`frontend/src/components/ProcessingPanel.vue`：

```vue
<script setup>
import { ref, computed, nextTick } from "vue";
import { createAnalyzePayload, fetchAnalysisStream, uploadLocalAnalysis } from "../lib/api.js";
import { notify, copyToClipboard } from "../lib/ui.js";
import { debugWarn } from "../lib/debug.js";
import { formatDuration } from "../lib/content.js";
import { processingBridge } from "../lib/processingBridge.js";

const STEPS = [
  { label: "拉取视频信息", detail: "正在识别平台并读取标题、作者和封面。" },
  { label: "下载字幕轨", detail: "正在获取字幕；没有字幕时会按配置尝试本地转写。" },
  { label: "分段与章节", detail: "正在整理时间线、章节和可跳转片段。" },
  { label: "生成总结", detail: "正在调用模型生成摘要、关键词和结构化结果。" },
  { label: "提取亮点", detail: "正在提取关键观点和可复用片段。" },
];

// 初始默认值对应原静态 HTML 里屏幕在任何交互之前的样子；这个屏幕在
// 首次触发解析前始终被 `showScreen` 隐藏，所以这里的默认值只影响
// 代码可读性，不影响用户可见行为。
const phase = ref("running"); // 'running' | 'done' | 'cancelled' | 'error'
const statusTitle = ref("解析中");
const statusTag = ref("RUNNING");
const elapsedStr = ref("0.0");
const durationLabel = ref("--:--");
const platformLabel = ref("...");
const sourceLabel = ref("...");
const titleText = ref("...");
const progressWidth = ref("0%");
const stepsDoneText = ref("0");
const percentText = ref("0%");
const footerMsg = ref("正在处理，请稍候…");
const activeStepIdx = ref(0);
const doneStepCount = ref(0);
const logLines = ref([]); // { cls, text }
const logBoxRef = ref(null);
const hasLastAction = ref(false);

let abortController = null;
let runId = 0;
let startTime = 0;
let intervalHandle = null;
let lastAction = null;
let finalData = null;
let finalDuration = "0.0";

const stepStates = computed(() =>
  STEPS.map((st, i) => {
    const state = i < doneStepCount.value ? "done" : i === activeStepIdx.value ? "active" : "pending";
    return {
      label: st.label,
      state,
      detailText: i < doneStepCount.value ? "已完成" : i === activeStepIdx.value ? "处理中..." : "等待中",
    };
  }),
);

const doneBtnText = computed(() =>
  phase.value === "running" ? "解析中…" : phase.value === "done" ? "查看结果" : "返回首页",
);
const copyLogVisible = computed(() => phase.value === "cancelled" || phase.value === "error");
const retryVisible = computed(() => (phase.value === "cancelled" || phase.value === "error") && hasLastAction.value);

function addLog(cls, text) {
  logLines.value.push({ cls, text });
  nextTick(() => {
    const el = logBoxRef.value;
    if (el) el.scrollTop = el.scrollHeight;
  });
}

function beginRequest() {
  if (abortController) abortController.abort();
  abortController = new AbortController();
  runId += 1;
  return { runId, signal: abortController.signal };
}

function isActiveRun(id) {
  return id === runId;
}

function resetUi() {
  phase.value = "running";
  logLines.value = [];
  statusTitle.value = "解析中";
  statusTag.value = "RUNNING";
  percentText.value = "0%";
  stepsDoneText.value = "0";
  titleText.value = "...";
  platformLabel.value = "...";
  sourceLabel.value = "...";
  durationLabel.value = "--:--";
  footerMsg.value = STEPS[0].detail;
  activeStepIdx.value = 0;
  doneStepCount.value = 0;
  progressWidth.value = "5%";

  startTime = Date.now();
  if (intervalHandle) clearInterval(intervalHandle);
  intervalHandle = setInterval(() => {
    elapsedStr.value = ((Date.now() - startTime) / 1000).toFixed(1);
  }, 100);
}

function finish(newPhase, message) {
  clearInterval(intervalHandle);
  abortController = null;
  phase.value = newPhase;
  footerMsg.value = message;
  statusTitle.value = newPhase === "done" ? "解析完成" : newPhase === "cancelled" ? "已取消" : "解析失败";
  statusTag.value = newPhase === "done" ? "DONE" : newPhase === "cancelled" ? "CANCELLED" : "ERROR";
}

async function readStream(res, activeRunId) {
  if (!res.body) throw new Error("未收到有效的响应流");
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let result = null;
  let buffer = "";

  try {
    while (true) {
      if (!isActiveRun(activeRunId)) {
        const err = new Error("请求已被新的解析替换");
        err.name = "AbortError";
        throw err;
      }
      const { value, done } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop();

      for (const line of lines) {
        const trimmed = line.trim();
        if (!trimmed || !trimmed.startsWith("data: ")) continue;

        let data;
        try {
          data = JSON.parse(trimmed.slice(6));
        } catch (e) {
          debugWarn("[Stream] Failed to parse JSON line:", trimmed);
          continue;
        }

        if (data.error) throw new Error(data.error);
        if (data.msg) addLog("ar", `→ ${data.msg}`);

        if (typeof data.step === "number") {
          activeStepIdx.value = data.step;
          doneStepCount.value = data.step;
          progressWidth.value = `${(data.step + 1) * 20}%`;
          stepsDoneText.value = String(Math.min(data.step + 1, STEPS.length));
          percentText.value = `${Math.min((data.step + 1) * 20, 95)}%`;
          footerMsg.value = STEPS[data.step]?.detail || "正在处理解析结果。";
          statusTitle.value = STEPS[data.step]?.label || "解析中";
          statusTag.value = `STEP ${Math.min(data.step + 1, STEPS.length)}/${STEPS.length}`;
        }

        if (data.video) {
          titleText.value = data.video.title;
          platformLabel.value = data.video.platform || "VIDEO";
          sourceLabel.value = data.video.owner || data.video.source || data.video.id || "";
          durationLabel.value = formatDuration(data.video.duration);
        }

        if (data.done) result = data.payload;
      }
    }
  } finally {
    reader.releaseLock();
  }
  return result;
}

async function runPipeline(commandLabel, requestFn, successNote) {
  const req = beginRequest();
  resetUi();
  addLog("pl", commandLabel);

  try {
    addLog("ar", "→ opening analysis stream...");
    const res = await requestFn(req.signal);

    const data = await readStream(res, req.runId);
    if (!isActiveRun(req.runId)) return;
    if (!data) throw new Error("未收到有效解析结果");

    finalDuration = ((Date.now() - startTime) / 1000).toFixed(1);
    finalData = data;
    clearInterval(intervalHandle);

    addLog("ok", `✓ ${successNote} complete in ${finalDuration}s`);
    activeStepIdx.value = -1;
    doneStepCount.value = STEPS.length;
    progressWidth.value = "100%";
    percentText.value = "100%";
    finish("done", "解析完成，可以查看结果。");
  } catch (e) {
    if (!isActiveRun(req.runId)) return;
    const aborted = e.name === "AbortError";
    addLog("err", `Error: ${e.message}`);
    notify(aborted ? "已取消解析" : "解析失败: " + e.message, aborted ? "warning" : "error");
    finish(
      aborted ? "cancelled" : "error",
      aborted ? "解析已取消，可返回首页或重试。" : "解析失败，日志已保留，可复制排查或重试。",
    );
  }
}

function startParse(url) {
  if (!url) return notify("请输入 URL", "warning");
  lastAction = () => startParse(url);
  hasLastAction.value = true;
  runPipeline(
    `$ vidsight parse ${url}`,
    (signal) => fetchAnalysisStream(createAnalyzePayload(url), signal),
    "analysis",
  );
}

function handleFileUpload(file) {
  if (!file) return;
  lastAction = () => handleFileUpload(file);
  hasLastAction.value = true;
  runPipeline(
    `$ vidsight upload ${file.name}`,
    (signal) => uploadLocalAnalysis(file, signal),
    "upload analysis",
  );
}

function onCancelClick() {
  if (abortController) {
    addLog("ar", "→ cancelling analysis...");
    abortController.abort();
  } else {
    processingBridge.onExit?.();
  }
}

function onDoneClick() {
  if (phase.value === "done") {
    processingBridge.onComplete?.(finalData, finalDuration);
  } else if (phase.value === "cancelled" || phase.value === "error") {
    processingBridge.onExit?.();
  }
}

function onCopyLog() {
  // 忠实复刻原 `$("proc-log").textContent` 的拼接方式：块级元素之间没有
  // 分隔符，所以这里也用 join("")，不加换行。
  const text = logLines.value.map((l) => l.text).join("");
  if (!text) return notify("暂无日志可复制", "warning");
  copyToClipboard(text);
}

function onRetry() {
  lastAction?.();
}

defineExpose({ startParse, handleFileUpload });
</script>

<template>
  <div class="vs-procbar">
    <span class="vs-eyebrow" id="proc-status-title">{{ statusTitle }}</span>
    <span class="vs-tag accent" id="proc-status-tag">{{ statusTag }}</span>
    <span class="vs-mono" style="margin-left: auto; font-size: 11px; color: var(--fg-subtle);">
      <span id="proc-elapsed">{{ elapsedStr }}</span>s · <span id="proc-tokens">—</span>
    </span>
    <button class="vs-btn sm ghost" id="btn-proc-cancel" style="margin-left: 8px;" @click="onCancelClick">
      <span class="material-symbols-outlined mi-sm">chevron_left</span>取消
    </button>
  </div>

  <div style="display: flex; gap: 14px; align-items: center; background: var(--ink-2); border: 1px solid var(--line); border-radius: 10px; padding: 14px;">
    <div id="proc-thumb" style="width: 112px; height: 63px; border-radius: 7px; flex-shrink: 0; background: #000; border: 1px solid var(--line); overflow: hidden; position: relative; display: flex; align-items: center; justify-content: center;">
      <div class="vs-mark-triangle" style="border-left-width: 13px; border-top-width: 9px; border-bottom-width: 9px; margin-left: 3px;"></div>
      <span id="proc-duration-label" style="position: absolute; bottom: 4px; right: 5px; font-family: var(--font-mono); font-size: 8.5px; color: #F4F1EA; background: rgba(0,0,0,0.6); padding: 0 4px; border-radius: 3px;">{{ durationLabel }}</span>
    </div>
    <div style="flex: 1; min-width: 0;">
      <div style="display: flex; align-items: center; gap: 8px; margin-bottom: 5px;">
        <span class="vs-tag sm" id="proc-platform-label">{{ platformLabel }}</span>
        <span id="proc-source-label" class="vs-mono" style="font-size: 10.5px; color: var(--fg-subtle); letter-spacing: 0.04em;">{{ sourceLabel }}</span>
      </div>
      <div id="proc-title" style="font-size: 14.5px; font-weight: 600; color: var(--fg); line-height: 1.35; letter-spacing: -0.01em; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">{{ titleText }}</div>
    </div>
  </div>

  <div>
    <div class="vs-progress"><div id="proc-progress-bar" class="bar" :style="{ width: progressWidth }"></div></div>
    <div style="display: flex; justify-content: space-between; margin-top: 8px;">
      <span class="vs-mono" style="font-size: 11px; color: var(--fg-muted);">
        <span id="proc-steps-done">{{ stepsDoneText }}</span> / 5 步完成
      </span>
      <span id="proc-percent" class="vs-mono" style="font-size: 11px; color: var(--accent); font-weight: 600;">{{ percentText }}</span>
    </div>
  </div>

  <div style="flex: 1; min-height: 0; display: grid; grid-template-columns: 1fr 1fr; gap: 16px;">
    <div id="proc-stepper" style="background: var(--ink-2); border: 1px solid var(--line); border-radius: 12px; padding: 6px 16px; overflow-y: auto;">
      <div v-for="(st, i) in stepStates" :key="i" class="vs-step" :class="st.state">
        <span :class="st.state === 'active' ? 'vs-spin' : 'chk'">
          <svg v-if="st.state === 'done'" width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3.4" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5" /></svg>
        </span>
        <div>
          <div class="lbl">{{ st.label }}</div>
          <div class="dt">{{ st.detailText }}</div>
        </div>
        <span class="tm">{{ st.state === 'done' ? '✓' : '' }}</span>
      </div>
    </div>
    <div class="vs-term">
      <div class="bar">
        <span class="dotr"><i style="background: #E0625C"></i><i style="background: #E0A340"></i><i style="background: #7FB89A"></i></span>
        <span class="ttl">parse.log</span>
      </div>
      <div id="proc-log" class="out" ref="logBoxRef">
        <div v-for="(line, i) in logLines" :key="i"><span :class="line.cls">{{ line.text }}</span></div>
      </div>
    </div>
  </div>

  <div style="display: flex; align-items: center; gap: 12px;">
    <span id="proc-footer-msg" class="vs-mono" style="font-size: 10.5px; color: var(--fg-subtle);">{{ footerMsg }}</span>
    <button v-show="copyLogVisible" id="proc-copy-log-btn" class="vs-btn sm" type="button" @click="onCopyLog">
      <span class="material-symbols-outlined mi-sm">content_copy</span>复制日志
    </button>
    <button v-show="retryVisible" id="proc-retry-btn" class="vs-btn sm" type="button" @click="onRetry">
      <span class="material-symbols-outlined mi-sm">refresh</span>重试
    </button>
    <button id="proc-done-btn" class="vs-btn lg" :disabled="phase === 'running'" :style="{ marginLeft: 'auto', opacity: phase === 'running' ? '0.55' : '1' }" @click="onDoneClick">
      <span v-if="phase === 'running'" class="vs-spin" id="proc-btn-spinner" style="border-top-color: currentColor;"></span>
      <span id="proc-btn-text">{{ doneBtnText }}</span>
    </button>
  </div>
</template>
```

- [ ] **Step 4: 跑测试确认这两个先写的用例通过**

Run: `npm run test -- frontend/src/components/__tests__/ProcessingPanel.spec.js`
Expected: PASS（2 tests）

- [ ] **Step 5: 追加 SSE 事件驱动的测试**

在同一个 `describe("ProcessingPanel", ...)` 块内追加：

```js
  it("processes step/video/msg/done events and updates rendered fields", async () => {
    const sse = makeSseStream();
    mockStreamOnce(fetchAnalysisStream, sse);
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();

    sse.push({ msg: "fetching page" });
    sse.push({ step: 1 });
    sse.push({ video: { title: "示例标题", platform: "bilibili", owner: "up主", duration: 125 } });
    await flushPromises();

    expect(wrapper.get("#proc-title").text()).toBe("示例标题");
    expect(wrapper.get("#proc-platform-label").text()).toBe("bilibili");
    expect(wrapper.get("#proc-source-label").text()).toBe("up主");
    expect(wrapper.get("#proc-duration-label").text()).toBe("2:05");
    expect(wrapper.get("#proc-steps-done").text()).toBe("2");
    expect(wrapper.get("#proc-percent").text()).toBe("40%");
    expect(wrapper.findAll(".vs-step.done")).toHaveLength(1);
    expect(wrapper.findAll(".vs-step.active")).toHaveLength(1);
    expect(wrapper.text()).toContain("→ fetching page");

    sse.push({ done: true, payload: { video: {}, summary: {} } });
    sse.close();
    await flushPromises();

    expect(wrapper.get("#proc-status-tag").text()).toBe("DONE");
    expect(wrapper.get("#proc-btn-text").text()).toBe("查看结果");
    expect(wrapper.get("#proc-done-btn").attributes("disabled")).toBeUndefined();
  });

  it("clicking 查看结果 after completion calls processingBridge.onComplete with final data", async () => {
    const sse = makeSseStream();
    mockStreamOnce(fetchAnalysisStream, sse);
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();
    sse.push({ done: true, payload: { marker: "final-payload" } });
    sse.close();
    await flushPromises();

    await wrapper.get("#proc-done-btn").trigger("click");

    expect(processingBridge.onComplete).toHaveBeenCalledWith(
      { marker: "final-payload" },
      expect.any(String),
    );
  });

  it("cancel button aborts the in-flight stream and transitions to cancelled", async () => {
    const sse = makeSseStream();
    mockStreamOnce(fetchAnalysisStream, sse);
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();

    await wrapper.get("#btn-proc-cancel").trigger("click");
    await flushPromises();

    expect(notify).toHaveBeenCalledWith("已取消解析", "warning");
    expect(wrapper.get("#proc-status-tag").text()).toBe("CANCELLED");
    expect(wrapper.get("#proc-btn-text").text()).toBe("返回首页");
  });

  it("cancel button when idle (already finished) calls processingBridge.onExit", async () => {
    const sse = makeSseStream();
    mockStreamOnce(fetchAnalysisStream, sse);
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();
    sse.push({ done: true, payload: { marker: "x" } });
    sse.close();
    await flushPromises();

    await wrapper.get("#btn-proc-cancel").trigger("click");

    expect(processingBridge.onExit).toHaveBeenCalledTimes(1);
  });

  it("starting a second parse aborts the first run and only the second run's data surfaces", async () => {
    const first = makeSseStream();
    const second = makeSseStream();
    mockStreamOnce(fetchAnalysisStream, first);
    mockStreamOnce(fetchAnalysisStream, second);
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/first");
    await flushPromises();

    wrapper.vm.startParse("https://b.example/second");
    await flushPromises();

    second.push({ video: { title: "第二次的标题", platform: "youtube", owner: "o2", duration: 10 } });
    await flushPromises();

    expect(wrapper.get("#proc-title").text()).toBe("第二次的标题");
    expect(notify).not.toHaveBeenCalledWith(expect.stringContaining("解析失败"), "error");
  });

  it("stream error transitions to error phase, shows retry, and retry re-invokes the same request", async () => {
    const first = makeSseStream();
    mockStreamOnce(fetchAnalysisStream, first);
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();

    first.push({ error: "上游解析失败" });
    await flushPromises();

    expect(wrapper.get("#proc-status-tag").text()).toBe("ERROR");
    expect(notify).toHaveBeenCalledWith("解析失败: 上游解析失败", "error");
    expect(wrapper.find("#proc-retry-btn").isVisible()).toBe(true);
    expect(wrapper.find("#proc-copy-log-btn").isVisible()).toBe(true);

    const second = makeSseStream();
    mockStreamOnce(fetchAnalysisStream, second);
    await wrapper.get("#proc-retry-btn").trigger("click");
    await flushPromises();

    expect(fetchAnalysisStream).toHaveBeenCalledTimes(2);
    expect(createAnalyzePayload).toHaveBeenLastCalledWith("https://a.example/x");
  });

  it("copy-log button warns when log is empty (fresh mount, nothing logged yet)", async () => {
    const wrapper = mountPanel();

    await wrapper.get("#proc-copy-log-btn").trigger("click");

    expect(notify).toHaveBeenCalledWith("暂无日志可复制", "warning");
    expect(copyToClipboard).not.toHaveBeenCalled();
  });

  it("copy-log button copies joined text when log has entries", async () => {
    const sse = makeSseStream();
    mockStreamOnce(fetchAnalysisStream, sse);
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();
    sse.push({ error: "boom" });
    await flushPromises();

    await wrapper.get("#proc-copy-log-btn").trigger("click");
    expect(copyToClipboard).toHaveBeenCalledTimes(1);
    const copiedText = copyToClipboard.mock.calls[0][0];
    expect(copiedText.length).toBeGreaterThan(0);
  });

  it("handleFileUpload success path logs 'upload analysis complete', not 'analysis complete'", async () => {
    const sse = makeSseStream();
    mockStreamOnce(uploadLocalAnalysis, sse);
    const wrapper = mountPanel();

    wrapper.vm.handleFileUpload(new File(["x"], "clip.mp4"));
    await flushPromises();
    sse.push({ done: true, payload: { ok: true } });
    sse.close();
    await flushPromises();

    expect(wrapper.text()).toContain("upload analysis complete");
    expect(wrapper.text()).not.toContain("✓ analysis complete");
  });
```

Note: the "copy-log warns when empty" test clicks `#proc-copy-log-btn` while it's `v-show`-hidden (phase is still the default `'running'`-looking initial state, so `copyLogVisible` is false). `trigger("click")` on a `v-show="false"` element still fires the click handler in `@vue/test-utils` (only `display:none` is applied, the element isn't removed from the DOM or disabled) — this is a deliberate direct unit-level check of `onCopyLog`'s guard clause, independent of the button's visibility wiring, which the other tests already exercise via the visible/error-phase path.

- [ ] **Step 6: 跑全部 ProcessingPanel 测试确认通过**

Run: `npm run test -- frontend/src/components/__tests__/ProcessingPanel.spec.js`
Expected: PASS（11 tests）

- [ ] **Step 7: Commit**

```bash
git add frontend/src/components/ProcessingPanel.vue frontend/src/components/__tests__/ProcessingPanel.spec.js
git commit -m "feat: add ProcessingPanel component with SSE parse/upload state machine"
```

---

### Task 3: 挂进 App.vue

**Files:**
- Modify: `frontend/src/App.vue`
- Test: `frontend/src/__tests__/App.spec.js`

**Interfaces:**
- Consumes: Task 2 的 `ProcessingPanel.vue`。
- Produces: App.vue 的 `defineExpose` 新增 `startParse` / `handleFileUpload`，转发到 `ProcessingPanel` 实例。

- [ ] **Step 1: 在 App.spec.js 补 mock 和挂载断言（先写测试）**

打开 `frontend/src/__tests__/App.spec.js`，把 `vi.mock("../lib/api.js", ...)` 的工厂函数补上 ProcessingPanel 用到的三个导出：

```js
vi.mock("../lib/api.js", () => ({
  proofreadSubtitles: vi.fn(() => Promise.resolve({ status: "ok" })),
  listAnalyses: vi.fn(() => Promise.resolve({ items: [], total: 0 })),
  deleteAnalyses: vi.fn(() => Promise.resolve({})),
  clearAllAnalyses: vi.fn(() => Promise.resolve({})),
  createAnalyzePayload: vi.fn((url) => ({ url })),
  fetchAnalysisStream: vi.fn(() => Promise.resolve({ body: null })),
  uploadLocalAnalysis: vi.fn(() => Promise.resolve({ body: null })),
}));
```

在文件顶部已有的 import 区加入：

```js
import ProcessingPanel from "../components/ProcessingPanel.vue";
import { createAnalyzePayload, fetchAnalysisStream } from "../lib/api.js";
```

在现有 describe 块内新增测试：

```js
it("mounts ProcessingPanel inside #screen-processing", () => {
  const wrapper = mount(App, { attachTo: document.body });
  expect(wrapper.find("#screen-processing").findComponent(ProcessingPanel).exists()).toBe(true);
  wrapper.unmount();
});

it("startParse delegates to the mounted ProcessingPanel, not a no-op stub", async () => {
  const wrapper = mount(App, { attachTo: document.body });

  wrapper.vm.startParse("https://example.com/video");
  await flushPromises();

  // A no-op stub could never reach these — proves the call reached
  // ProcessingPanel's real startParse/runPipeline implementation.
  expect(createAnalyzePayload).toHaveBeenCalledWith("https://example.com/video");
  expect(fetchAnalysisStream).toHaveBeenCalled();

  wrapper.unmount();
});
```

`flushPromises` should already be imported in this file from the LibraryPanel batch; if not, add `import { mount, flushPromises } from "@vue/test-utils";` (merge with the existing `mount` import).

- [ ] **Step 2: 跑测试确认新用例失败**

Run: `npm run test -- frontend/src/__tests__/App.spec.js`
Expected: FAIL（App.vue 里还没有 ProcessingPanel，`startParse` 未暴露）

- [ ] **Step 3: 改 App.vue**

`<script setup>` 顶部 import 区新增（放在 `LibraryPanel` 之后、`ReadingPanel` 之前，保持字母序）：

```js
import ProcessingPanel from "./components/ProcessingPanel.vue";
```

`readingPanelRef` 声明之后新增：

```js
const processingPanelRef = ref(null);
```

`defineExpose` 里新增两个方法：

```js
defineExpose({
  requestProofread: () => readingPanelRef.value?.requestProofread(),
  updatePlaybackTime: (t) => readingPanelRef.value?.updatePlaybackTime(t),
  get isProofreading() { return readingPanelRef.value?.isProofreading ?? false; },
  get proofreadingVideoId() { return readingPanelRef.value?.proofreadingVideoId ?? null; },
  startParse: (url) => processingPanelRef.value?.startParse(url),
  handleFileUpload: (file) => processingPanelRef.value?.handleFileUpload(file),
});
```

`#screen-processing` section 的内部全部标记（从 `<div class="vs-procbar">` 到最后一个 `</div>`，即原第 103-161 行的内容）替换为：

```html
<!-- PROCESSING SCREEN -->
<section id="screen-processing" class="vs-proc vs-screen hidden">
    <ProcessingPanel ref="processingPanelRef" />
</section>
```

- [ ] **Step 4: 跑测试确认通过**

Run: `npm run test -- frontend/src/__tests__/App.spec.js`
Expected: PASS（原有 3 个 + 新增 2 个 = 5 个）

- [ ] **Step 5: Commit**

```bash
git add frontend/src/App.vue frontend/src/__tests__/App.spec.js
git commit -m "feat: mount ProcessingPanel in App.vue processing screen"
```

---

### Task 4: legacy-app.js 摘除解析流程代码并接桥

**Files:**
- Modify: `frontend/src/legacy-app.js`

**Interfaces:**
- Consumes: Task 1 的 `processingBridge`、`copyToClipboard`（从 `./lib/ui.js` 导入）。
- Produces: legacy 侧新增 `triggerStartParse()`，`showScreen`/桥接不变；`processingBridge.onComplete`/`onExit` 注入。

- [ ] **Step 1: 更新顶部 import**

把：

```js
import { debugLog, debugWarn, reportError } from "./lib/debug.js";
import { notify } from "./lib/ui.js";
import { readingBridge } from "./lib/readingBridge.js";
import { libraryBridge } from "./lib/libraryBridge.js";
```

改为：

```js
import { debugLog, reportError } from "./lib/debug.js";
import { notify, copyToClipboard } from "./lib/ui.js";
import { readingBridge } from "./lib/readingBridge.js";
import { libraryBridge } from "./lib/libraryBridge.js";
import { processingBridge } from "./lib/processingBridge.js";
```

（`debugWarn` 只在即将删除的 `readStream` 里用过，删掉未使用的 import。）

- [ ] **Step 2: 删除解析流程相关的模块级变量**

把：

```js
let libraryItems = [];
let libraryTotal = 0;
let procStartTime = 0;
let procInterval = null;
let currentVideoId = null;
let procAbortController = null;
let chatHistory = []; // {role, content} turns for the current record's QA
let chatBusy = false;
let lastParseAction = null;
let procRunId = 0;
```

改为：

```js
let libraryItems = [];
let libraryTotal = 0;
let currentVideoId = null;
let chatHistory = []; // {role, content} turns for the current record's QA
let chatBusy = false;
```

- [ ] **Step 3: 在 View Management 区加 triggerStartParse**

找到：

```js
const toggleSettings = (show) => {
    const el = $("settings-modal");
    if (el) el.classList.toggle("hidden", !show);
    $("btn-sidebar-settings")?.classList.toggle("active", !!show);
};
```

在它之后新增：

```js
const triggerStartParse = () => {
    const input = $("home-url-input");
    const url = input ? input.value.trim() : "";
    window.__vidsightApp?.startParse(url);
};
```

- [ ] **Step 4: 删除整个 Analysis Workflow 代码块**

删除从 `// --- Analysis Workflow ---` 注释开始，到 `handleFileUpload` 函数结束（含 `addLog`、`STEPS`、`beginProcessingRequest`、`isActiveProcessingRun`、`resetProcessingUi`、`finishProcessingUi`、`renderSteps`、`readStream`、`startParse`、`handleFileUpload`）为止的全部内容——即原文件里从

```js
// --- Analysis Workflow ---
function addLog(k, s) {
```

到

```js
async function handleFileUpload(file) {
    ...
    } catch (e) {
        if (!isActiveProcessingRun(procRequest.runId)) return;
        const aborted = e.name === "AbortError";
        addLog('err', `Error: ${e.message}`);
        notify(aborted ? "已取消解析" : "解析失败: " + e.message, aborted ? "warning" : "error");
        finishProcessingUi(aborted ? "cancelled" : "error", aborted ? "解析已取消，可返回首页或重试。" : "解析失败，日志已保留，可复制排查或重试。");
    }
}
```

之间的所有代码，整段删除（紧接着下一段是 `// --- Video Player Controls ---`，那段保留不动）。

- [ ] **Step 5: 删除 copyToClipboard 函数（已移到 lib/ui.js）**

删除：

```js
async function copyToClipboard(text) {
    try {
        await navigator.clipboard.writeText(text);
        notify("已复制到剪贴板", "success");
    } catch (err) {
        reportError('Failed to copy: ', err);
        notify("复制失败，请手动选择文字复制", "error");
    }
}
```

（`btn-wb-copy` 的 onclick 逻辑不变，`copyToClipboard` 改从顶部 import 拿。）

- [ ] **Step 6: 更新 initApp 里的按钮绑定**

把：

```js
  if ($("btn-home-parse")) $("btn-home-parse").onclick = startParse;
```

改为：

```js
  if ($("btn-home-parse")) $("btn-home-parse").onclick = triggerStartParse;
```

删除这三段（`btn-proc-cancel`/`proc-copy-log-btn`/`proc-retry-btn`，现在完全由 ProcessingPanel 内部处理）：

```js
  if ($("btn-proc-cancel")) $("btn-proc-cancel").onclick = () => {
      if (procAbortController) {
          addLog('ar', '→ cancelling analysis...');
          procAbortController.abort();
      } else {
          showScreen('home');
      }
  };
  if ($("proc-copy-log-btn")) $("proc-copy-log-btn").onclick = () => {
      const text = $("proc-log")?.textContent?.trim() || "";
      if (!text) return notify("暂无日志可复制", "warning");
      copyToClipboard(text);
  };
  if ($("proc-retry-btn")) $("proc-retry-btn").onclick = () => {
      if (lastParseAction) lastParseAction();
  };
```

- [ ] **Step 7: 更新 URL 输入回车 和 拖拽上传/文件选择 触发点**

把：

```js
  const urlInput = $("home-url-input");
  if (urlInput) {
    urlInput.onfocus = () => $("home-url-box").classList.add("focus");
    urlInput.onblur = () => $("home-url-box").classList.remove("focus");
    urlInput.onkeydown = (e) => { if(e.key === 'Enter') startParse(); };
  }
```

改为：

```js
  const urlInput = $("home-url-input");
  if (urlInput) {
    urlInput.onfocus = () => $("home-url-box").classList.add("focus");
    urlInput.onblur = () => $("home-url-box").classList.remove("focus");
    urlInput.onkeydown = (e) => { if(e.key === 'Enter') triggerStartParse(); };
  }
```

把：

```js
      dropZone.ondrop = (e) => {
          e.preventDefault();
          dropZone.classList.remove("hover");
          if (e.dataTransfer.files.length) handleFileUpload(e.dataTransfer.files[0]);
      };
      
      fileInput.onchange = () => {
          if (fileInput.files.length) handleFileUpload(fileInput.files[0]);
      };
```

改为：

```js
      dropZone.ondrop = (e) => {
          e.preventDefault();
          dropZone.classList.remove("hover");
          if (e.dataTransfer.files.length) window.__vidsightApp?.handleFileUpload(e.dataTransfer.files[0]);
      };
      
      fileInput.onchange = () => {
          if (fileInput.files.length) window.__vidsightApp?.handleFileUpload(fileInput.files[0]);
      };
```

- [ ] **Step 8: 注入 processingBridge 回调，repoint window.startParse**

把文件底部：

```js
// Bridge callbacks: LibraryPanel 点卡片打开详情、删改后刷新侧边栏
libraryBridge.viewDetail = viewDetail;
libraryBridge.onLibraryChanged = loadLibrary;

// Global exports
window.viewDetail = viewDetail;
window.showScreen = showScreen;
window.startParse = startParse;
```

改为：

```js
// Bridge callbacks: LibraryPanel 点卡片打开详情、删改后刷新侧边栏
libraryBridge.viewDetail = viewDetail;
libraryBridge.onLibraryChanged = loadLibrary;

// Bridge callbacks: ProcessingPanel 完成后渲染工作台、取消/失败态退出返回首页
processingBridge.onComplete = (finalData, finalDuration) => {
    renderWorkbench(finalData, finalDuration);
    showScreen('workbench');
};
processingBridge.onExit = () => showScreen('home');

// Global exports
window.viewDetail = viewDetail;
window.showScreen = showScreen;
window.startParse = triggerStartParse;
```

- [ ] **Step 9: 确认无孤儿引用**

Run: `grep -n "addLog\|beginProcessingRequest\|isActiveProcessingRun\|resetProcessingUi\|finishProcessingUi\|renderSteps\|readStream\|procAbortController\|procRunId\|procStartTime\|procInterval\|lastParseAction\b" frontend/src/legacy-app.js`
Expected: 无输出（全部清除干净）

- [ ] **Step 10: 全量前端测试**

Run: `npm run test`
Expected: PASS（含 smoke/ui/readingBridge/ReadingPanel/LibraryCard/LibraryPanel/ProcessingPanel/App 全部）

- [ ] **Step 11: Commit**

```bash
git add frontend/src/legacy-app.js
git commit -m "refactor: remove processing screen code from legacy-app.js, wire via processingBridge"
```

---

### Task 5: 端到端验证 + 构建产物

**Files:**
- Modify: `web/static/`（`npm run build` 产物）

- [ ] **Step 1: 后端测试**

Run: `./run_tests.sh`
Expected: 173 passed

- [ ] **Step 2: 前端全量测试**

Run: `npm run test`
Expected: 全部 PASS

- [ ] **Step 3: 重建构建产物**

Run: `npm run build`
Expected: 构建成功，`web/static/` 更新

- [ ] **Step 4: 真实运行验证（superpowers:verification-before-completion）**

启动 `./serve`，用 Playwright 驱动真实服务器（参照 LibraryPanel 那批用过的手法）验证：
1. 首页输入一个会失败的 URL（如 `https://example.com/not-a-video`）并回车 → 切到解析屏幕，日志开始滚动，进度条推进或很快转为失败态（取决于后端如何处理未知 URL）
2. 失败态下"复制日志"和"重试"按钮出现且可点击
3. 点"返回首页"能正确切回首页
4. 检查浏览器控制台无页面错误（`pageerror`/`console.error`）

- [ ] **Step 5: Commit 构建产物**

```bash
git add web/static
git commit -m "build: rebuild frontend bundle for ProcessingPanel migration"
```
