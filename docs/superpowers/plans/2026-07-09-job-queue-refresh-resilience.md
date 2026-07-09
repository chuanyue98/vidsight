# Background Job Polling for URL Parsing + Non-Blocking Proofread (PR 4/5) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix two "long operation dies with the tab/screen" bugs found during a codebase audit: (1) parsing a URL runs entirely over a single page-lifetime `fetch` stream, so refreshing the browser mid-parse loses all progress; (2) AI subtitle proofreading shows a full-viewport `position:fixed` overlay teleported to `<body>`, which — because `WorkbenchPanel`/`ReadingPanel` stay mounted (`v-show`, not `v-if`) under every screen in `App.vue` — visually blocks the *entire app* (Home, Library, Settings) for the whole 10-30s duration, not just the workbench.

**Architecture:**
- For (1): reuse the **already-implemented, currently-unused** `web/agent.py` `JobManager` (`POST /api/agent/analyze` → `job_id`, `GET /api/agent/jobs/{job_id}` → status) instead of building a new job system. It needs two additions: track `step` and `video` snapshot per job (today it only tracks a `message` string), matching the three pieces of data `ProcessingPanel.vue` currently reads out of the SSE stream. The frontend replaces its stream-reading loop with a submit-then-poll loop, and persists the `job_id` to `localStorage` so a page refresh can resume polling instead of restarting.
- **Scope boundary (deliberately excluded from this PR):** local file upload (`handleFileUpload` / `uploadLocalAnalysis` / `/api/analyze/local`) keeps using the existing direct-stream approach unchanged. It isn't refresh-resilient either, but wiring it into the job queue would require a second job-submission code path (the current `/api/agent/analyze` endpoint only accepts URL-shaped `AnalyzeRequest`, not file uploads) — a separate follow-up PR.
- For (2): no backend change. Replace the full-screen blocking `<Teleport>` overlay with a small, non-blocking corner badge; the existing `notify()` toasts already communicate start/success/error. The router guard that blocks switching to a *different video's* workbench while proofreading (`router.js:44-53`) stays as-is — it's still needed because `ReadingPanel`'s `isProofreading`/`proofreadingVideoId` state is local to one mounted instance and would otherwise show a stale badge against the wrong video.

**Tech Stack:** Vue 3 `<script setup>`, FastAPI, Vitest + @vue/test-utils + fake timers, pytest.

## Global Constraints

- Branch name: `feat/job-queue-refresh-resilience`, branched from `main` **after** PR 3 (`feat/library-tags-search-nav-delete`) is merged.
- Frontend build output (`web/static/`) is committed — run `npm run build` before opening the PR.
- Run `npm test` (frontend) and `uv run pytest tests/test_agent_api.py tests/test_api.py` (backend) after each task.
- No new dependencies, frontend or backend.
- Do not touch `handleFileUpload`/`uploadLocalAnalysis`/the local-file-upload tests — out of scope (see Architecture).

---

### Task 1: Backend — track `step` and `video` snapshot per job

**Files:**
- Modify: `web/agent.py`
- Test: `tests/test_agent_api.py`

**Interfaces:**
- Consumes: the same `event` dicts already yielded by `AnalysisService.analyze_url` (`web/analysis.py:77,85,92,102,103,120,147,149`) — `{"step": int, "msg": str}`, `{"video": dict}`, `{"done": True, "payload": dict}`, `{"error": str}`.
- Produces: `GET /api/agent/jobs/{job_id}` response gains two new always-present fields: `"step": int | null` and `"video": dict | null`.

**Context:** `JobManager._run_job` (`web/agent.py:94-149`) already iterates every event from `service.analyze_url(...)` but only ever copies `event["msg"]` into `self._jobs[job_id]["message"]`; it discards `event["step"]` and `event["video"]` entirely. The frontend rewrite in Task 2 needs both to reconstruct the same step-progress UI it currently gets from the SSE stream.

- [ ] **Step 1: Write the failing test**

Add to `tests/test_agent_api.py` (check the top of the file for the `app`/`sync_client` fixtures and how `build_analysis_service` is mocked/patched elsewhere in the file, then mirror that pattern):
```python
@pytest.mark.anyio
async def test_job_status_reports_step_and_video_snapshot(clean_env, monkeypatch):
    from web.agent import JobManager
    from web.schemas import AnalyzeRequest

    async def fake_analyze_url(config, background_tasks):
        yield {"step": 0, "msg": "正在拉取视频信息..."}
        yield {"step": 1, "msg": "解析成功: t", "video": {"title": "t", "platform": "bilibili", "owner": "o", "duration": 12}}
        yield {"done": True, "payload": {"video": {"id": "rec-1"}}}

    class FakeService:
        def analyze_url(self, config, background_tasks):
            return fake_analyze_url(config, background_tasks)

    monkeypatch.setattr("web.agent.build_analysis_service", lambda: FakeService())

    manager = JobManager()
    job_id = manager.submit_job(AnalyzeRequest(url="https://example.com/x"))

    for _ in range(50):
        job = manager.get_job(job_id)
        if job["status"] == "done":
            break
        await asyncio.sleep(0.02)

    job = manager.get_job(job_id)
    assert job["status"] == "done"
    assert job["step"] == 1
    assert job["video"] == {"title": "t", "platform": "bilibili", "owner": "o", "duration": 12}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_agent_api.py -k test_job_status_reports_step_and_video_snapshot -v`
Expected: FAIL with `KeyError: 'step'` or `assert None == 1`.

- [ ] **Step 3: Track `step` and `video` in the job dict**

In `web/agent.py`, add the two new fields to the initial job dict in `submit_job` (line 77-84):
```python
        self._jobs[job_id] = {
            "status": "queued",
            "message": "已入队，等待调度...",
            "step": None,
            "video": None,
            "record_id": None,
            "error": None,
            "created_at": time.time(),
            "completed_at": None,
        }
```
In `_run_job`'s inner `run_analysis()` (around line 105-122), capture the two new keys alongside the existing `msg` handling:
```python
                async def run_analysis() -> None:
                    service = build_analysis_service()
                    async for event in service.analyze_url(config, bg_tasks):
                        if job_id not in self._jobs:
                            return
                        if "msg" in event:
                            self._jobs[job_id]["message"] = event["msg"]
                        if "step" in event:
                            self._jobs[job_id]["step"] = event["step"]
                        if "video" in event:
                            self._jobs[job_id]["video"] = event["video"]

                        if event.get("done") and "payload" in event:
                            payload = event["payload"]
                            record_id = payload["video"]["id"]
                            self._jobs[job_id]["status"] = "done"
                            self._jobs[job_id]["record_id"] = record_id
                            self._jobs[job_id]["completed_at"] = time.time()
                        elif "error" in event:
                            self._jobs[job_id]["status"] = "error"
                            self._jobs[job_id]["error"] = event["error"]
                            self._jobs[job_id]["completed_at"] = time.time()
```

- [ ] **Step 4: Expose `step` and `video` in the status endpoint response**

In `web/agent.py`'s `get_job_status_endpoint` (around line 202-207), add the two fields to `res`:
```python
    res = {
        "status": job["status"],
        "message": job["message"],
        "step": job["step"],
        "video": job["video"],
        "created_at": created_at,
        "elapsed_seconds": round(elapsed, 1),
    }
```

- [ ] **Step 5: Run test to verify it passes**

Run: `uv run pytest tests/test_agent_api.py -k test_job_status_reports_step_and_video_snapshot -v`
Expected: PASS.

- [ ] **Step 6: Run the full backend agent test file to check for regressions**

Run: `uv run pytest tests/test_agent_api.py -v`
Expected: All PASS.

- [ ] **Step 7: Commit**

```bash
git add web/agent.py tests/test_agent_api.py
git commit -m "feat(agent-api): track step and video snapshot per background job"
```

---

### Task 2: Frontend — add API wrappers for the agent job endpoints

**Files:**
- Modify: `frontend/src/lib/api.js`

**Interfaces:**
- Produces: `submitAgentAnalysis(payload): Promise<{job_id: string}>` (POST `/api/agent/analyze`), `getAgentJobStatus(jobId): Promise<{status, message, step, video, record_id?, error?, elapsed_seconds}>` (GET `/api/agent/jobs/{jobId}`).

- [ ] **Step 1: Add the two functions**

Append to `frontend/src/lib/api.js` (reuses the existing `fetchJson` helper defined earlier in the same file):
```js
export const submitAgentAnalysis = (payload) =>
  fetchJson(
    "/api/agent/analyze",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
    "提交解析任务失败",
  );

export const getAgentJobStatus = (jobId) => fetchJson(`/api/agent/jobs/${jobId}`);
```

- [ ] **Step 2: Commit**

```bash
git add frontend/src/lib/api.js
git commit -m "feat(api): add submitAgentAnalysis/getAgentJobStatus wrappers for the job-polling endpoints"
```

(No dedicated unit test for these two one-line wrappers — they're exercised end-to-end by Task 3's `ProcessingPanel` tests, consistent with how the file's other thin `fetchJson` wrappers aren't separately unit-tested either.)

---

### Task 3: Frontend — rewrite URL parsing to submit-then-poll a background job

**Files:**
- Modify: `frontend/src/components/ProcessingPanel.vue`
- Test: `frontend/src/components/__tests__/ProcessingPanel.spec.js`

**Interfaces:**
- Consumes: `submitAgentAnalysis`, `getAgentJobStatus`, `getAnalysisDetail`, `createAnalyzePayload` from `api.js`; unchanged `fetchAnalysisStream`/`uploadLocalAnalysis` for the file-upload path.
- Produces: `startParse(url)` keeps its existing signature and externally-visible behavior (`processingBridge.onStart/onComplete/onExit`, `#proc-*` DOM ids) — only its internal transport changes from stream-reading to job-polling. `handleFileUpload` is untouched.

**Context:** `runPipeline`/`readStream` (`ProcessingPanel.vue:115-176,178-211`) currently read Server-Sent-Event-style lines out of a single long-lived `fetch` response body for **both** `startParse` and `handleFileUpload`. This task splits that: `handleFileUpload` keeps calling `runPipeline` unchanged; `startParse` gets a new `runJobPipeline` that submits a job and polls it every 1.5s, persisting the job id to `localStorage` so a page reload can resume it (Task 4).

- [ ] **Step 1: Update the test file's mocks to add the two new API functions**

In `frontend/src/components/__tests__/ProcessingPanel.spec.js`, replace the `vi.mock("../../lib/api.js", ...)` block (lines 6-10) and its import (line 16):
```js
vi.mock("../../lib/api.js", () => ({
  createAnalyzePayload: vi.fn((url) => ({ url })),
  fetchAnalysisStream: vi.fn(),
  uploadLocalAnalysis: vi.fn(),
  submitAgentAnalysis: vi.fn(),
  getAgentJobStatus: vi.fn(),
  getAnalysisDetail: vi.fn(),
}));
```
```js
import { createAnalyzePayload, fetchAnalysisStream, uploadLocalAnalysis, submitAgentAnalysis, getAgentJobStatus, getAnalysisDetail } from "../../lib/api.js";
```

- [ ] **Step 2: Add a job-polling mock helper next to the existing `makeSseStream` helper**

Add after `mockStreamOnce` (around line 53):
```js
function makeJobMock(jobId = "job-1") {
  submitAgentAnalysis.mockResolvedValueOnce({ job_id: jobId });
  let current = { status: "running", message: "", step: null, video: null, elapsed_seconds: 0 };
  getAgentJobStatus.mockImplementation(() => Promise.resolve(current));
  return {
    jobId,
    setStatus(next) { current = { ...current, ...next }; },
  };
}

async function advancePoll() {
  await vi.advanceTimersByTimeAsync(1600);
}
```

- [ ] **Step 3: Rewrite the 8 `startParse`-via-SSE tests to use the job-polling mock**

Replace the test at lines 86-96 (`startParse(url) with a valid URL calls processingBridge.onStart...`):
```js
  it("startParse(url) with a valid URL calls processingBridge.onStart so it switches to the processing screen", async () => {
    makeJobMock();
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();

    expect(processingBridge.onStart).toHaveBeenCalledTimes(1);
    expect(submitAgentAnalysis).toHaveBeenCalledWith({ url: "https://a.example/x" });
  });
```

Replace the test at lines 103-133 (`processes step/video/msg/done events and updates rendered fields`):
```js
  it("processes step/video/msg/done job-status updates and updates rendered fields", async () => {
    vi.useFakeTimers();
    const job = makeJobMock();
    getAnalysisDetail.mockResolvedValueOnce({ video: {}, summary: {} });
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();

    job.setStatus({ message: "fetching page", step: 1, video: { title: "示例标题", platform: "bilibili", owner: "up主", duration: 125 } });
    await advancePoll();

    expect(wrapper.get("#proc-title").text()).toBe("示例标题");
    expect(wrapper.get("#proc-platform-label").text()).toBe("bilibili");
    expect(wrapper.get("#proc-source-label").text()).toBe("up主");
    expect(wrapper.get("#proc-duration-label").text()).toBe("2:05");
    expect(wrapper.get("#proc-steps-done").text()).toBe("2");
    expect(wrapper.get("#proc-percent").text()).toBe("40%");
    expect(wrapper.findAll(".vs-step.done")).toHaveLength(1);
    expect(wrapper.findAll(".vs-step.active")).toHaveLength(1);
    expect(wrapper.text()).toContain("→ fetching page");

    job.setStatus({ status: "done", record_id: "rec-1" });
    await advancePoll();

    expect(wrapper.get("#proc-status-tag").text()).toBe("DONE");
    expect(wrapper.get("#proc-btn-text").text()).toBe("查看结果");
    expect(wrapper.get("#proc-done-btn").attributes("disabled")).toBeUndefined();
    vi.useRealTimers();
  });
```

Replace the test at lines 135-152 (`clicking 查看结果 after completion calls processingBridge.onComplete with final data`):
```js
  it("clicking 查看结果 after completion calls processingBridge.onComplete with the fetched detail", async () => {
    vi.useFakeTimers();
    const job = makeJobMock();
    getAnalysisDetail.mockResolvedValueOnce({ marker: "final-payload" });
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();
    job.setStatus({ status: "done", record_id: "rec-1" });
    await advancePoll();

    await wrapper.get("#proc-done-btn").trigger("click");

    expect(getAnalysisDetail).toHaveBeenCalledWith("rec-1");
    expect(processingBridge.onComplete).toHaveBeenCalledWith(
      { marker: "final-payload" },
      expect.any(String),
    );
    vi.useRealTimers();
  });
```

Replace the test at lines 154-168 (`cancel button aborts the in-flight stream and transitions to cancelled`):
```js
  it("cancel button stops polling and transitions to cancelled", async () => {
    vi.useFakeTimers();
    makeJobMock();
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();

    await wrapper.get("#btn-proc-cancel").trigger("click");
    await advancePoll();

    expect(notify).toHaveBeenCalledWith("已取消解析", "warning");
    expect(wrapper.get("#proc-status-tag").text()).toBe("CANCELLED");
    expect(wrapper.get("#proc-btn-text").text()).toBe("返回首页");
    vi.useRealTimers();
  });
```

Replace the test at lines 170-184 (`cancel button when idle (already finished) calls processingBridge.onExit`) — only its setup needs to change:
```js
  it("cancel button when idle (already finished) calls processingBridge.onExit", async () => {
    vi.useFakeTimers();
    const job = makeJobMock();
    getAnalysisDetail.mockResolvedValueOnce({ marker: "x" });
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();
    job.setStatus({ status: "done", record_id: "rec-1" });
    await advancePoll();

    await wrapper.get("#btn-proc-cancel").trigger("click");

    expect(processingBridge.onExit).toHaveBeenCalledTimes(1);
    vi.useRealTimers();
  });
```

Replace the test at lines 186-204 (`starting a second parse aborts the first run and only the second run's data surfaces`):
```js
  it("starting a second parse abandons the first job's polling and only the second run's data surfaces", async () => {
    vi.useFakeTimers();
    const first = makeJobMock("job-1");
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/first");
    await flushPromises();

    const second = makeJobMock("job-2");
    wrapper.vm.startParse("https://b.example/second");
    await flushPromises();

    first.setStatus({ video: { title: "不该出现的标题" } });
    second.setStatus({ video: { title: "第二次的标题", platform: "youtube", owner: "o2", duration: 10 } });
    await advancePoll();

    expect(wrapper.get("#proc-title").text()).toBe("第二次的标题");
    expect(notify).not.toHaveBeenCalledWith(expect.stringContaining("解析失败"), "error");
    vi.useRealTimers();
  });
```

Replace the test at lines 206-229 (`stream error transitions to error phase, shows retry, and retry re-invokes the same request`):
```js
  it("job error transitions to error phase, shows retry, and retry re-invokes the same request", async () => {
    vi.useFakeTimers();
    const first = makeJobMock("job-1");
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();

    first.setStatus({ status: "error", error: "上游解析失败" });
    await advancePoll();

    expect(wrapper.get("#proc-status-tag").text()).toBe("ERROR");
    expect(notify).toHaveBeenCalledWith("解析失败: 上游解析失败", "error");
    expect(wrapper.find("#proc-retry-btn").isVisible()).toBe(true);
    expect(wrapper.find("#proc-copy-log-btn").isVisible()).toBe(true);

    makeJobMock("job-2");
    await wrapper.get("#proc-retry-btn").trigger("click");
    await flushPromises();

    expect(submitAgentAnalysis).toHaveBeenCalledTimes(2);
    expect(createAnalyzePayload).toHaveBeenLastCalledWith("https://a.example/x");
    vi.useRealTimers();
  });
```

Replace the test at lines 240-254 (`copy-log button copies joined text when log has entries`):
```js
  it("copy-log button copies joined text when log has entries", async () => {
    vi.useFakeTimers();
    const job = makeJobMock();
    const wrapper = mountPanel();

    wrapper.vm.startParse("https://a.example/x");
    await flushPromises();
    job.setStatus({ status: "error", error: "boom" });
    await advancePoll();

    await wrapper.get("#proc-copy-log-btn").trigger("click");
    expect(copyToClipboard).toHaveBeenCalledTimes(1);
    const copiedText = copyToClipboard.mock.calls[0][0];
    expect(copiedText.length).toBeGreaterThan(0);
    vi.useRealTimers();
  });
```

Leave `startParse('') warns...` (line 78), `handleFileUpload(null) is a no-op` (line 97), `copy-log button warns when log is empty` (line 231), and the `handleFileUpload` success test (line 256) exactly as-is — none of them touch `fetchAnalysisStream` via the URL path.

- [ ] **Step 4: Run the (still-failing) test suite to confirm it exercises the not-yet-implemented job path**

Run: `npm test -- ProcessingPanel`
Expected: FAIL — `submitAgentAnalysis`/`getAgentJobStatus` are never called yet because `startParse` still calls `fetchAnalysisStream`.

- [ ] **Step 5: Implement `runJobPipeline` and rewire `startParse`**

In `frontend/src/components/ProcessingPanel.vue`, update the import line (line 3):
```js
import { createAnalyzePayload, fetchAnalysisStream, uploadLocalAnalysis, submitAgentAnalysis, getAgentJobStatus, getAnalysisDetail } from "../lib/api.js";
```
Add near the top-level state (after `let finalDuration = "0.0";` around line 44):
```js
const ACTIVE_JOB_KEY = "vidsight_active_job";

function persistActiveJob(jobId, url) {
  localStorage.setItem(ACTIVE_JOB_KEY, JSON.stringify({ jobId, url }));
}
function clearActiveJob() {
  localStorage.removeItem(ACTIVE_JOB_KEY);
}
function readActiveJob() {
  try {
    const raw = localStorage.getItem(ACTIVE_JOB_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}
```
Add the new pipeline function after `runPipeline` (after line 211):
```js
async function runJobPipeline(url, resumeJobId = null) {
  const req = beginRequest();
  resetUi();
  addLog("pl", resumeJobId ? `$ vidsight resume ${url}` : `$ vidsight parse ${url}`);
  if (resumeJobId) addLog("ar", "→ 恢复之前未完成的解析任务...");

  let lastSeenStep = -1;
  let lastSeenMessage = "";
  let videoSet = false;

  try {
    let jobId = resumeJobId;
    if (!jobId) {
      addLog("ar", "→ submitting analysis job...");
      const submitted = await submitAgentAnalysis(createAnalyzePayload(url));
      if (!isActiveRun(req.runId)) return;
      jobId = submitted.job_id;
    }
    persistActiveJob(jobId, url);

    while (true) {
      if (!isActiveRun(req.runId)) {
        const err = new Error("请求已被新的解析替换");
        err.name = "AbortError";
        throw err;
      }
      const status = await getAgentJobStatus(jobId);
      if (!isActiveRun(req.runId)) return;

      if (typeof status.step === "number" && status.step !== lastSeenStep) {
        lastSeenStep = status.step;
        activeStepIdx.value = status.step;
        doneStepCount.value = status.step;
        progressWidth.value = `${(status.step + 1) * 20}%`;
        stepsDoneText.value = String(Math.min(status.step + 1, STEPS.length));
        percentText.value = `${Math.min((status.step + 1) * 20, 95)}%`;
        footerMsg.value = STEPS[status.step]?.detail || "正在处理解析结果。";
        statusTitle.value = STEPS[status.step]?.label || "解析中";
        statusTag.value = `STEP ${Math.min(status.step + 1, STEPS.length)}/${STEPS.length}`;
      }
      if (status.message && status.message !== lastSeenMessage) {
        lastSeenMessage = status.message;
        addLog("ar", `→ ${status.message}`);
      }
      if (status.video && !videoSet) {
        titleText.value = status.video.title;
        platformLabel.value = status.video.platform || "VIDEO";
        sourceLabel.value = status.video.owner || status.video.source || status.video.id || "";
        durationLabel.value = formatDuration(status.video.duration);
        videoSet = true;
      }

      if (status.status === "done") {
        const detail = await getAnalysisDetail(status.record_id);
        if (!isActiveRun(req.runId)) return;
        clearActiveJob();
        finalDuration = String(status.elapsed_seconds ?? ((Date.now() - startTime) / 1000).toFixed(1));
        finalData = detail;
        clearInterval(intervalHandle);
        addLog("ok", `✓ analysis complete in ${finalDuration}s`);
        activeStepIdx.value = -1;
        doneStepCount.value = STEPS.length;
        progressWidth.value = "100%";
        percentText.value = "100%";
        finish("done", "解析完成，可以查看结果。");
        return;
      }
      if (status.status === "error") {
        clearActiveJob();
        throw new Error(status.error || "解析失败");
      }

      await new Promise((r) => setTimeout(r, 1500));
    }
  } catch (e) {
    if (!isActiveRun(req.runId)) return;
    const aborted = e.name === "AbortError";
    if (!aborted) clearActiveJob();
    addLog("err", `Error: ${e.message}`);
    notify(aborted ? "已取消解析" : "解析失败: " + e.message, aborted ? "warning" : "error");
    finish(
      aborted ? "cancelled" : "error",
      aborted ? "解析已取消，可返回首页或重试。" : "解析失败，日志已保留，可复制排查或重试。",
    );
  }
}
```
Replace `startParse` (lines 213-222):
```js
function startParse(url) {
  if (!url) return notify("请输入 URL", "warning");
  lastAction = () => startParse(url);
  hasLastAction.value = true;
  runJobPipeline(url);
}
```
Update `onCancelClick` (lines 235-242) to also clear any persisted job on manual cancel:
```js
function onCancelClick() {
  if (abortController || phase.value === "running") {
    addLog("ar", "→ cancelling analysis...");
    runId += 1;
    clearActiveJob();
    if (abortController) abortController.abort();
  } else {
    processingBridge.onExit?.();
  }
}
```

- [ ] **Step 6: Run test to verify it passes**

Run: `npm test -- ProcessingPanel`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add frontend/src/components/ProcessingPanel.vue frontend/src/components/__tests__/ProcessingPanel.spec.js
git commit -m "feat(processing): submit-then-poll a background job for URL parsing instead of a page-lifetime stream"
```

---

### Task 4: Frontend — resume an in-progress job after a page refresh

**Files:**
- Modify: `frontend/src/components/ProcessingPanel.vue`
- Test: `frontend/src/components/__tests__/ProcessingPanel.spec.js`

**Interfaces:**
- Consumes: `readActiveJob()` from Task 3.
- Produces: on mount, if a job was persisted and never cleared, automatically calls `processingBridge.onStart()` (via `resetUi()` inside `runJobPipeline`) and resumes polling — no user action needed.

- [ ] **Step 1: Write the failing test**

Add to `frontend/src/components/__tests__/ProcessingPanel.spec.js`:
```js
  it("resumes polling a persisted job on mount (simulating a page refresh mid-parse)", async () => {
    vi.useFakeTimers();
    localStorage.setItem("vidsight_active_job", JSON.stringify({ jobId: "job-resumed", url: "https://a.example/resumed" }));
    const job = makeJobMock("job-resumed");
    getAnalysisDetail.mockResolvedValueOnce({ marker: "resumed-payload" });

    const wrapper = mountPanel();
    await flushPromises();

    expect(processingBridge.onStart).toHaveBeenCalledTimes(1);
    expect(submitAgentAnalysis).not.toHaveBeenCalled();
    expect(getAgentJobStatus).toHaveBeenCalledWith("job-resumed");

    job.setStatus({ status: "done", record_id: "rec-1" });
    await advancePoll();

    expect(wrapper.get("#proc-status-tag").text()).toBe("DONE");
    vi.useRealTimers();
    localStorage.removeItem("vidsight_active_job");
  });

  it("does nothing on mount when no job is persisted", () => {
    localStorage.removeItem("vidsight_active_job");
    mountPanel();
    expect(processingBridge.onStart).not.toHaveBeenCalled();
  });
```
Also add `localStorage.removeItem("vidsight_active_job");` to the file's existing `beforeEach` (around line 63-68) so leftover state from one test can't bleed into the next.

- [ ] **Step 2: Run test to verify it fails**

Run: `npm test -- ProcessingPanel`
Expected: FAIL — nothing currently reads `localStorage` on mount.

- [ ] **Step 3: Add the resume-on-mount logic**

In `frontend/src/components/ProcessingPanel.vue`, add `onMounted` to the Vue import (line 2):
```js
import { ref, computed, nextTick, onMounted } from "vue";
```
Add near the bottom, just before `defineExpose` (line 264):
```js
onMounted(() => {
  const persisted = readActiveJob();
  if (persisted?.jobId) {
    lastAction = () => startParse(persisted.url);
    hasLastAction.value = true;
    runJobPipeline(persisted.url, persisted.jobId);
  }
});
```

- [ ] **Step 4: Run test to verify it passes**

Run: `npm test -- ProcessingPanel`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/ProcessingPanel.vue frontend/src/components/__tests__/ProcessingPanel.spec.js
git commit -m "feat(processing): resume an in-progress parse job after a page refresh"
```

---

### Task 5: Replace the full-screen blocking proofread overlay with a non-blocking badge

**Files:**
- Modify: `frontend/src/components/ReadingPanel.vue`
- Test: `frontend/src/components/__tests__/ReadingPanel.spec.js`

**Interfaces:**
- Consumes: existing `isProofreading` ref (already toggled correctly in `requestProofread`, lines 148/162).
- Produces: no signature change to `requestProofread`/`defineExpose`; only the template's visual treatment changes.

**Context:** `ReadingPanel`'s `<Teleport to="body">` block (lines 237-247) renders a `position:fixed; inset:0` overlay whenever `isProofreading` is true. Because `WorkbenchPanel` (and therefore `ReadingPanel`) stays mounted under `App.vue`'s `v-show="activeScreen === 'workbench'"` (not `v-if`), and `Teleport` moves the node to `<body>` regardless of the parent's `display:none`, this overlay keeps covering the *entire application* — Home, Library, Settings — for the whole proofread duration, even though the router guard (`router.js:44-53`) only restricts switching to a *different video's* workbench. The existing `notify()` calls already tell the user proofreading started/finished/failed; the overlay is redundant and overly disruptive.

- [ ] **Step 1: Update the existing overlay test to expect the new badge**

`frontend/src/components/__tests__/ReadingPanel.spec.js:225-243` already tests this exact scenario against the old element id. Replace it:
```js
  it("shows a non-blocking badge (teleported to body) while proofreading and hides it after", async () => {
    let resolveProofread;
    proofreadSubtitles.mockReturnValue(new Promise((r) => { resolveProofread = r; }));
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript }, attachTo: document.body });

    const promise = wrapper.vm.requestProofread();
    await wrapper.vm.$nextTick();
    await wrapper.vm.$nextTick();
    expect(wrapper.vm.isProofreading).toBe(true);
    expect(document.querySelector(".vs-proofread-badge")).not.toBeNull();
    expect(document.getElementById("proofread-loading-overlay")).toBeNull();

    resolveProofread({ status: "ok" });
    await promise;
    await wrapper.vm.$nextTick();
    expect(wrapper.vm.isProofreading).toBe(false);
    expect(document.querySelector(".vs-proofread-badge")).toBeNull();

    wrapper.unmount();
  });
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npm test -- ReadingPanel`
Expected: FAIL — `#proofread-loading-overlay` still exists; `.vs-proofread-badge` doesn't.

- [ ] **Step 3: Replace the Teleport overlay with a corner badge**

Replace `frontend/src/components/ReadingPanel.vue` lines 237-247:
```html
    <Teleport to="body">
      <div
        v-if="isProofreading"
        id="proofread-loading-overlay"
        style="position:fixed; top:0; left:0; right:0; bottom:0; background:rgba(11, 13, 17, 0.85); -webkit-backdrop-filter:blur(4px); backdrop-filter:blur(4px); display:flex; align-items:center; justify-content:center; flex-direction:column; gap:16px; z-index:9999;"
      >
        <span class="vs-spin" style="width: 32px; height: 32px; border-width: 3px;"></span>
        <span style="font-size: 14px; font-weight: 600; color: var(--fg);">AI 正在智能校对字幕...</span>
        <span class="vs-mono" style="font-size: 11px; color: var(--fg-muted);">这大约需要 10-30 秒，完成后将自动刷新页面</span>
      </div>
    </Teleport>
```
with:
```html
    <Teleport to="body">
      <div
        v-if="isProofreading"
        class="vs-proofread-badge"
        style="position:fixed; bottom:20px; right:20px; display:flex; align-items:center; gap:10px; background:var(--ink-2); border:1px solid var(--line); border-radius:8px; padding:10px 14px; box-shadow:var(--sh-3); z-index:9999;"
      >
        <span class="vs-spin" style="width: 16px; height: 16px; border-width: 2px;"></span>
        <span style="font-size: 12.5px; color: var(--fg);">AI 正在智能校对字幕...</span>
      </div>
    </Teleport>
```
This keeps the rest of the app fully interactive (Home/Library/Settings are no longer visually blocked) while the user still gets a persistent, unobtrusive indicator that proofreading is in progress on the current record.

- [ ] **Step 4: Run test to verify it passes**

Run: `npm test -- ReadingPanel`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/ReadingPanel.vue frontend/src/components/__tests__/ReadingPanel.spec.js
git commit -m "fix(reading): replace full-screen proofread overlay with a non-blocking corner badge"
```

---

### Task 6: Build, backend test suite, and final verification

- [ ] **Step 1: Run full frontend test suite**

Run: `npm test`
Expected: All tests PASS.

- [ ] **Step 2: Run the backend test suite**

Run: `uv run pytest tests/test_agent_api.py tests/test_api.py -v`
Expected: All tests PASS.

- [ ] **Step 3: Manually smoke-test refresh resilience**

Run: `./serve` (or reuse an already-running instance), start a real URL parse from the home screen, then refresh the browser tab mid-parse.
Expected: the processing screen reappears automatically (not the home screen) and progress continues from where it left off, without resubmitting a duplicate job.

- [ ] **Step 4: Rebuild committed frontend assets**

Run: `npm run build`

- [ ] **Step 5: Commit the build output**

```bash
git add web/static/
git commit -m "build: rebuild frontend assets for job-queue refresh resilience"
```

- [ ] **Step 6: Request code review**

Use the `superpowers:requesting-code-review` skill on the full diff before opening the PR. Note in the PR description that local file upload is intentionally still not refresh-resilient (separate follow-up), and that manual cancel currently stops client-side polling but does not stop the job server-side (the `JobManager` has no cancel endpoint) — also a suggested follow-up.
