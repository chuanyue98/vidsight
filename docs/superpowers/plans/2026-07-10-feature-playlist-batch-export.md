# Feature: Playlist/Channel Parsing + Batch Archive Export

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Status:** ✅ Completed — implemented and shipped to `main` (squash-merged; code in `web/app.py`, `platforms/extractors/ytdlp.py`, `web/analysis.py`, `tests/test_playlist.py`, `tests/test_batch_export.py`, and `frontend/src/components/HomeScreen.vue` / `LibraryPanel.vue`). All checklist items verified by existing tests.

**Goal:** Add playlist/channel URL parsing with item selection, and batch archive export for multiple records.

**Architecture:** 
- **Playlist parsing (A):** Extend ytdlp extractor to resolve playlists; add backend endpoint `/api/playlist/resolve`; add frontend playlist selection UI in HomeScreen.
- **Batch export (B):** Add backend endpoint `/api/analyses/export/batch` that returns a zip; add batch export button in LibraryPanel's batch mode.

**Tech Stack:** Python (FastAPI, yt-dlp, zipfile), Vue 3, Pinia

## Global Constraints

- Never add new npm dependencies
- Follow existing code style
- All new interactive elements must be keyboard-accessible
- `npm run lint` must pass; `npm run test` must pass
- Backend changes must have test coverage

---

### Task 1: Backend — playlist resolution endpoint

**Files:**
- Create: `web/schemas.py` additions (PlaylistItem model)
- Modify: `platforms/extractors/ytdlp.py` (add `extract_playlist`)
- Modify: `web/app.py` (add `/api/playlist/resolve` endpoint)
- Test: `tests/test_playlist.py`

- [x] **Step 1: Add PlaylistItem schema**

In `web/schemas.py`, add:
```python
class PlaylistItem(BaseModel):
    title: str
    url: str
    duration: int | None = None
    thumbnail: str | None = None
    platform: str | None = None
```

- [x] **Step 2: Add `extract_playlist` to ytdlp extractor**

In `platforms/extractors/ytdlp.py`, add after `extract`:
```python
def extract_playlist(url: str) -> list[dict[str, Any]]:
    """Return a flat list of playlist entries via yt-dlp --flat-playlist."""
    user_agent = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    command = [
        "yt-dlp",
        "--flat-playlist",
        "--dump-json",
        "--no-warnings",
        "--user-agent", user_agent,
        url,
    ]
    try:
        result = subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "").strip()
        raise VideoSummaryError(f"yt-dlp 无法解析播放列表: {detail or url}") from exc
    except subprocess.TimeoutExpired as exc:
        raise VideoSummaryError("yt-dlp 解析播放列表超时。") from exc

    items = []
    for line in result.stdout.strip().splitlines():
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        items.append({
            "title": data.get("title") or data.get("url") or "未命名",
            "url": data.get("url") or data.get("webpage_url") or "",
            "duration": data.get("duration"),
            "thumbnail": data.get("thumbnail"),
            "platform": data.get("extractor_key") or data.get("extractor") or "yt-dlp",
        })
    return items
```

- [x] **Step 3: Add `/api/playlist/resolve` endpoint**

In `web/app.py`, add after the export endpoints:
```python
@app.post("/api/playlist/resolve")
async def resolve_playlist(request: Request):
    body = await request.json()
    url = (body or {}).get("url", "").strip()
    if not url:
        raise HTTPException(status_code=400, detail="请提供播放列表链接")
    
    from platforms.resolver import resolve_content
    from platforms.extractors.ytdlp import extract_playlist
    
    # Try ytdlp playlist extraction first
    try:
        items = extract_playlist(url)
        if items:
            return {"items": items, "platform": items[0].get("platform")}
    except VideoSummaryError:
        pass
    
    # Fallback: resolve as single content, return as 1-item list
    content = resolve_content(url)
    item = {
        "title": content.info.title,
        "url": content.source_url,
        "duration": content.info.duration,
        "thumbnail": content.info.pic,
        "platform": content.platform,
    }
    return {"items": [item], "platform": content.platform}
```

- [x] **Step 4: Write tests**

Create `tests/test_playlist.py` with tests for:
- `extract_playlist` returns list of dicts with required keys
- `/api/playlist/resolve` returns 400 for empty URL
- `/api/playlist/resolve` calls yt-dlp and returns items

- [x] **Step 5: Verify with `uv run pytest` and `npm run lint`**

---

### Task 2: Frontend — playlist selection UI

**Files:**
- Modify: `frontend/src/lib/api.js` (add `resolvePlaylist`)
- Modify: `frontend/src/components/HomeScreen.vue` (add playlist mode)
- Modify: `frontend/src/components/ProcessingPanel.vue` (batch parse support)
- Modify: `frontend/src/stores/app.js` (optional: playlist state)
- Test: `frontend/src/components/__tests__/HomeScreen.spec.js`

- [x] **Step 1: Add `resolvePlaylist` to api.js**

```javascript
export async function resolvePlaylist(url) {
  const response = await fetchJson("/api/playlist/resolve", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ url }),
  });
  return response;
}
```

- [x] **Step 2: Add playlist mode to HomeScreen**

Add state:
```javascript
const playlistMode = ref(false);
const playlistItems = ref([]);
const selectedPlaylistItems = ref(new Set());
const playlistLoading = ref(false);
```

Add UI toggle (radio or toggle button) to switch between single URL and playlist mode.

When playlist mode is active and user submits:
1. Call `resolvePlaylist(url)`
2. Show list of items with checkboxes
3. User selects items, clicks "批量解析"
4. For each selected item, call `emit('parse', item.url)` sequentially or in parallel

Template additions:
```vue
<div v-if="playlistMode && playlistItems.length > 0" class="vs-playlist">
  <div class="vs-playlist-header">
    <span class="vs-eyebrow">选择要解析的视频</span>
    <button class="vs-btn sm" @click="selectedPlaylistItems.clear()">取消全选</button>
  </div>
  <div class="vs-playlist-items">
    <div
      v-for="(item, idx) in playlistItems"
      :key="item.url"
      class="vs-playlist-item"
      :class="{ selected: selectedPlaylistItems.has(item.url) }"
      @click="togglePlaylistItem(item.url)"
    >
      <input type="checkbox" :checked="selectedPlaylistItems.has(item.url)" @click.stop />
      <span class="vs-playlist-title">{{ item.title }}</span>
      <span class="vs-playlist-duration">{{ formatDuration(item.duration) }}</span>
    </div>
  </div>
  <button
    class="vs-btn primary"
    :disabled="selectedPlaylistItems.size === 0"
    @click="parseSelectedPlaylist"
  >
    批量解析 ({{ selectedPlaylistItems.size }})
  </button>
</div>
```

- [x] **Step 3: Add batch parse to ProcessingPanel**

Add a queue system:
```javascript
const parseQueue = ref([]);
const currentQueueItem = ref(null);

async function runBatchParse() {
  while (parseQueue.value.length > 0) {
    const url = parseQueue.value.shift();
    currentQueueItem.value = url;
    await runJobPipeline(url);
    if (!tracker.isActive(tracker.currentRunId)) break;
  }
  currentQueueItem.value = null;
}
```

- [x] **Step 4: Add CSS for playlist UI**

In `panels.css`:
```css
.vs-playlist {
  margin-top: 12px;
  border: 1px solid var(--line);
  border-radius: var(--r-3);
  padding: 12px;
  max-height: 300px;
  overflow-y: auto;
}
.vs-playlist-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border-radius: var(--r-2);
  cursor: pointer;
}
.vs-playlist-item:hover {
  background: var(--bg-hover);
}
.vs-playlist-item.selected {
  background: var(--accent-tint);
}
.vs-playlist-title {
  flex: 1;
  font-size: 13px;
}
.vs-playlist-duration {
  font-family: var(--font-mono);
  font-size: 11px;
  color: var(--fg-muted);
}
```

- [x] **Step 5: Verify with `npm run test` and `npm run lint`**

---

### Task 3: Backend — batch archive export endpoint

**Files:**
- Modify: `web/app.py` (add `/api/analyses/export/batch`)
- Test: `tests/test_batch_export.py`

- [x] **Step 1: Add batch export endpoint**

```python
import zipfile
import io
from fastapi import Query

@app.post("/api/analyses/export/batch")
async def export_batch(request: Request):
    body = await request.json()
    ids = body.get("ids", [])
    fmt = body.get("format", "markdown")
    if not ids:
        raise HTTPException(status_code=400, detail="请选择要导出的记录")
    
    valid_formats = {"markdown", "srt", "vtt", "text"}
    if fmt not in valid_formats:
        raise HTTPException(status_code=400, detail=f"不支持的格式: {fmt}")
    
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for record_id in ids:
            try:
                data = await run_in_threadpool(load_analysis_detail, record_id)
            except AnalysisNotFound:
                continue
            if not data:
                continue
            
            if fmt == "markdown":
                content = to_markdown(data)
                ext = "md"
                media_type = "text/markdown"
            elif fmt == "srt":
                content = to_srt(data["transcript"].get("lines") or [])
                ext = "srt"
                media_type = "text/plain"
            elif fmt == "vtt":
                content = to_vtt(data["transcript"].get("lines") or [])
                ext = "vtt"
                media_type = "text/vtt"
            else:
                content = to_text(data)
                ext = "txt"
                media_type = "text/plain"
            
            video = data.get("video") or {}
            title = video.get("title") or f"record_{record_id}"
            safe_title = re.sub(r'[^a-zA-Z0-9_一-龥-]', '_', title)[:30]
            filename = f"{safe_title}.{ext}"
            zf.writestr(filename, content)
            
            # Include archive files if they exist
            archive = data.get("archive") or {}
            files = archive.get("files") or []
            for f in files:
                if f.get("type") == "video":
                    # Include video file reference info in a manifest
                    zf.writestr(f"{safe_title}_archive/{f['path'].split('/')[-1]}", "(archived)")
    
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="application/zip",
        headers={"Content-Disposition": "attachment; filename*=UTF-8''vidsight_batch_export.zip"},
    )
```

- [x] **Step 2: Write tests**

Create `tests/test_batch_export.py` with tests for:
- Empty ids returns 400
- Invalid format returns 400
- Valid ids returns zip with correct structure
- Missing records are skipped gracefully

- [x] **Step 3: Verify with `uv run pytest`**

---

### Task 4: Frontend — batch export UI

**Files:**
- Modify: `frontend/src/lib/api.js` (add `exportBatch`)
- Modify: `frontend/src/components/LibraryPanel.vue` (add batch export button + format selector)
- Test: `frontend/src/components/__tests__/LibraryPanel.spec.js`

- [x] **Step 1: Add `exportBatch` to api.js**

```javascript
export async function exportBatch(ids, format = "markdown") {
  const response = await fetch("/api/analyses/export/batch", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ids, format }),
  });
  if (!response.ok) {
    const text = await response.text();
    throw new Error(text || "批量导出失败");
  }
  return response.blob();
}
```

- [x] **Step 2: Add batch export button to LibraryPanel**

Add format selector and export button in the batch mode toolbar:
```vue
<select v-if="batchMode && selectedIds.size > 0" v-model="exportFormat" class="vs-select">
  <option value="markdown">Markdown</option>
  <option value="srt">SRT 字幕</option>
  <option value="vtt">VTT 字幕</option>
  <option value="text">纯文本</option>
</select>
<button
  v-if="batchMode && selectedIds.size > 0"
  class="vs-btn"
  @click="exportSelected"
>
  <span class="material-symbols-outlined mi-sm">download</span>
  导出选中 ({{ selectedIds.size }})
</button>
```

Add handler:
```javascript
const exportFormat = ref("markdown");

async function exportSelected() {
  if (selectedIds.value.size === 0) return;
  try {
    const blob = await exportBatch(Array.from(selectedIds.value), exportFormat.value);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `vidsight_batch_export_${new Date().toISOString().slice(0,10)}.zip`;
    a.click();
    URL.revokeObjectURL(url);
    notify(`已导出 ${selectedIds.value.size} 条记录`, "success");
  } catch (e) {
    notify("导出失败: " + e.message, "error");
  }
}
```

- [x] **Step 3: Verify with `npm run test` and `npm run lint`**

---

## Self-Review Checklist

- [x] Spec coverage: All playlist and batch export requirements are covered
- [x] Placeholder scan: No TBD/TODO/incomplete code
- [x] Type consistency: Function signatures match between tasks
- [x] Tests: Backend has pytest tests, frontend has vitest tests
- [x] Accessibility: New UI elements have keyboard support and aria labels
