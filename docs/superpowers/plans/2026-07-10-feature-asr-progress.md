# Feature: ASR Transcription Progress Bar

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Status:** ✅ Completed — implemented and shipped to `main` (squash-merged; code in `core/asr.py`, `web/analysis.py`, `frontend/src/components/ProcessingPanel.vue`, and `tests/test_analysis.py`). `progress_callback` is optional and backward compatible.

**Goal:** Add real-time progress reporting during ASR transcription, replacing the current coarse "step 1/5" placeholder with actual percentage progress.

**Architecture:** 
- `core/asr.py`: Add optional `progress_callback(current_seconds, total_seconds)` to `transcribe_audio()`
- `web/analysis.py`: Pass progress callback through, yield `asr_progress` SSE events during transcription
- `frontend/src/components/ProcessingPanel.vue`: Recognize `asr_progress` in SSE data and display it

**Tech Stack:** Python (faster-whisper, threading), Vue 3

## Global Constraints

- Never add new npm dependencies
- Follow existing code style
- `npm run test` must pass; `npm run lint` must pass
- Backend changes must have test coverage
- Backward compatible: `progress_callback` is optional, existing callers unaffected

---

### Task 1: Backend — add progress callback to ASR

**Files:**
- Modify: `core/asr.py`
- Modify: `core/__init__.py` (if needed)
- Test: `tests/test_asr.py`

- [x] **Step 1: Add progress_callback to transcribe_audio()**

In `core/asr.py`, change the function signature:
```python
def transcribe_audio(
    audio_path: Path,
    work_dir: Path,
    model: str,
    language: str,
    progress_callback=None,
) -> list[SubtitleLine]:
```

In the transcribe loop, get `info.duration` and report progress:
```python
segments, info = whisper.transcribe(
    str(audio_path),
    language=normalize_asr_language(language),
    condition_on_previous_text=False,
    vad_filter=True,
)

total_duration = float(info.duration or 0)
lines = []
transcript_parts = []

for segment in segments:
    text = segment.text.strip()
    if not text:
        continue
    lines.append(SubtitleLine(start=segment.start, end=segment.end, text=text))
    transcript_parts.append(text)
    
    if progress_callback and total_duration > 0:
        progress_callback(segment.end, total_duration)
```

- [x] **Step 2: Update callers to pass progress_callback**

In `transcribe_video_url()` and `transcribe_local_file()`, add `progress_callback=None` parameter and pass it through to `transcribe_audio()`.

- [x] **Step 3: Write tests**

Create `tests/test_asr.py` with tests:
- `test_transcribe_audio_progress_callback` — mock whisper, verify callback is called with correct args
- `test_transcribe_audio_no_callback` — verify works without callback (backward compat)

- [x] **Step 4: Verify with `uv run pytest`**

---

### Task 2: Backend — wire progress through analysis.py

**Files:**
- Modify: `web/analysis.py`

- [x] **Step 1: Add ASR progress holder and callback**

In `AnalysisService`, add an inner class or use a simple dict:
```python
class _ASRProgress:
    def __init__(self):
        self.current = 0.0
        self.total = 0.0
        self.lock = threading.Lock()
```

- [x] **Step 2: Modify `analyze_url` to report ASR progress**

In `analyze_url()`, when `content.requires_asr`:
```python
progress = _ASRProgress()

def progress_cb(current, total):
    with progress.lock:
        progress.current = current
        progress.total = total

# Wrap the ASR call to include progress callback
# ... pass progress_cb through to transcribe_audio

# After yielding ASR start message, poll progress and yield events
last_pct = -1
while not task.done():
    await asyncio.sleep(0.3)
    with progress.lock:
        if progress.total > 0:
            pct = min(progress.current / progress.total, 0.95)
            pct_int = int(pct * 100)
            if pct_int > last_pct:
                last_pct = pct_int
                yield {"step": 1, "msg": f"ASR 转写中... {pct_int}%", "asr_progress": pct}
```

- [x] **Step 3: Same for `analyze_local_file`**

Apply same pattern in `analyze_local_file()` for local file ASR.

- [x] **Step 4: Write tests**

Add to `tests/test_asr.py` or create `tests/test_analysis.py`:
- Test that `analyze_url` yields `asr_progress` events during ASR
- Test that progress percentage increases monotonically

- [x] **Step 5: Verify with `uv run pytest`**

---

### Task 3: Frontend — display ASR progress in ProcessingPanel

**Files:**
- Modify: `frontend/src/components/ProcessingPanel.vue`
- Test: `frontend/src/components/__tests__/ProcessingPanel.spec.js`

- [x] **Step 1: Add ASR progress state**

```javascript
const asrProgress = ref(0); // 0 to 1
const asrActive = ref(false);
```

- [x] **Step 2: Handle `asr_progress` in readStream**

In `readStream()`, when processing SSE data:
```javascript
if (typeof data.asr_progress === "number") {
  asrProgress.value = data.asr_progress;
  asrActive.value = true;
}
if (data.step !== undefined && data.step !== 1) {
  asrActive.value = false; // ASR done when we move past step 1
}
```

- [x] **Step 3: Display ASR progress bar**

In the template, add a dedicated ASR progress indicator shown when `asrActive`:
```vue
<div v-if="asrActive" class="vs-asr-bar">
  <div class="vs-asr-label">ASR 转写中...</div>
  <div class="vs-asr-track">
    <div class="vs-asr-fill" :style="{ width: (asrProgress * 100) + '%' }"></div>
  </div>
  <div class="vs-asr-pct">{{ Math.round(asrProgress * 100) }}%</div>
</div>
```

Add CSS in `panels.css`:
```css
.vs-asr-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
}
.vs-asr-label {
  font-size: 11px;
  color: var(--fg-subtle);
  white-space: nowrap;
}
.vs-asr-track {
  flex: 1;
  height: 4px;
  background: var(--bg-hover);
  border-radius: 2px;
  overflow: hidden;
}
.vs-asr-fill {
  height: 100%;
  background: var(--accent);
  border-radius: 2px;
  transition: width 0.3s var(--ease-out);
}
.vs-asr-pct {
  font-family: var(--font-mono);
  font-size: 11px;
  color: var(--fg-muted);
  min-width: 32px;
  text-align: right;
}
```

- [x] **Step 4: Write tests**

Update `ProcessingPanel.spec.js`:
- Test that `asr_progress` in SSE data updates `asrProgress` ref
- Test that ASR bar is visible when `asrActive` is true
- Test that ASR bar hides when step moves past 1

- [x] **Step 5: Verify with `npm run test` and `npm run lint`**

---

## Self-Review Checklist

- [x] Spec coverage: ASR progress flows from faster-whisper → core → web → SSE → frontend
- [x] Placeholder scan: No TBD/TODO/incomplete code
- [x] Backward compat: Existing callers without progress_callback still work
- [x] Thread safety: progress_callback accesses shared state with proper locking
- [x] Tests: Both backend (pytest) and frontend (vitest) have coverage
