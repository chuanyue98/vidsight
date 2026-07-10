# UX Polish & Feature Audit Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix 35 UX issues across the Vidsight frontend — dead affordances, a11y gaps, missing feedback, and rough edges.

**Architecture:** All changes are in `frontend/src/` — Vue components, CSS files, and JS libs. Each task touches a focused set of files and is independently testable.

**Tech Stack:** Vue 3, Pinia, Vue Router, vanilla CSS (no framework)

## Global Constraints

- Never add new npm dependencies
- Follow existing code style (named exports, `ref`/`computed` from Vue, no TypeScript)
- All CSS changes in the existing CSS files (`base.css`, `components.css`, `panels.css`, `tokens.css`) — no new CSS files
- Test-driven: existing test suite must pass after each task
- `npm run lint` must pass after each task
- All new interactive elements must be keyboard-accessible

---

### Task 1: ImageCarousel — fix dead zoom affordance, add error fallback, add slide transition

**Files:**
- Modify: `frontend/src/components/ImageCarousel.vue`
- Modify: `frontend/src/components.css` (around line 523)

- [ ] **Step 1: Remove the misleading `cursor: zoom-in` from `.vs-archive-img` and add image error fallback**

In `components.css` line 523, change `cursor: zoom-in;` to `cursor: default;`.

In `ImageCarousel.vue`, add `@error` handler to the `<img>` element to show a fallback placeholder on load failure:

```vue
<img
  :src="currentSrc"
  :key="activeIndex"
  style="max-width: 100%; max-height: 100%; object-fit: contain; border-radius: 6px;"
  @error="onImageError"
>
```

Add in the script section:
```javascript
function onImageError(e) {
  e.target.style.display = 'none';
  e.target.parentElement.innerHTML = '<div style="padding:20px;color:var(--fg-muted);font-size:12px;text-align:center;">图片加载失败</div>';
}
```

- [ ] **Step 2: Add slide transition to carousel images**

In `ImageCarousel.vue`, wrap the `<img>` in a transition:

```vue
<Transition name="carousel-fade" mode="out-in">
  <img
    :src="currentSrc"
    :key="activeIndex"
    ...
  >
</Transition>
```

Add in `components.css` at the end:
```css
.carousel-fade-enter-active,
.carousel-fade-leave-active {
  transition: opacity 0.2s var(--ease-out);
}
.carousel-fade-enter-from,
.carousel-fade-leave-to {
  opacity: 0;
}
```

- [ ] **Step 3: Verify with `npm run test` and `npm run lint`**

---

### Task 2: ChatDrawer — fix 关联视频 toggle, add Escape key, add abort/stop, fix Shift+Enter, persist history

**Files:**
- Modify: `frontend/src/components/ChatDrawer.vue`

- [ ] **Step 1: Fix the dead 关联视频 toggle — make it functional (show related video info)**

Replace the inert `<span class="toggle">` with a toggle that shows the current video title and opens the workbench:

```vue
<button
  class="toggle"
  :class="{ active: showVideoContext }"
  @click="showVideoContext = !showVideoContext"
  type="button"
>
  <span class="material-symbols-outlined mi-sm">video_library</span>
  关联视频
</button>
```

Add to script:
```javascript
import { useAppStore } from "../stores/app.js";
const store = useAppStore();
const showVideoContext = ref(false);
```

- [ ] **Step 2: Add Escape key to close drawer**

In the template's root aside element, add:
```vue
@keydown.escape.window="emit('close')"
```

- [ ] **Step 3: Add abort/stop mechanism for in-flight chat requests**

Add a ref and abort controller:
```javascript
const chatAbortController = ref(null);
```

Replace the `sendChatMessage` function to support abort:

In `sendChatMessage`, before the fetch:
```javascript
if (chatAbortController.value) {
  chatAbortController.value.abort();
}
chatAbortController.value = new AbortController();
```

Pass the signal to `askQuestion` (requires api.js change in Task 7, for now keep it as-is but add the local plumbing). Add a "Stop" button:

```vue
<button
  v-if="chatBusy"
  id="btn-chat-stop"
  class="vs-btn sm"
  @click="chatAbortController?.abort()"
>
  停止
</button>
```

After fetch completes (success or error), clear the controller:
```javascript
chatAbortController.value = null;
```

Wrap the await in a try/catch that handles `AbortError`:
```javascript
if (err.name === 'AbortError') return;
```

- [ ] **Step 4: Fix Shift+Enter for newlines in chat input**

In the Enter key handler, only prevent default when Shift is NOT pressed:

Change the existing handler from:
```javascript
function onKeydown(e) {
  if (e.key === 'Enter') {
    e.preventDefault();
    sendChatMessage();
  }
}
```

To:
```javascript
function onKeydown(e) {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    sendChatMessage();
  }
}
```

- [ ] **Step 5: Persist chat messages to localStorage per videoId**

Add after each new message:
```javascript
function saveMessages() {
  if (!props.videoId) return;
  try {
    localStorage.setItem(`chat_${props.videoId}`, JSON.stringify(messages.value));
  } catch { /* quota exceeded — silent */ }
}
```

On mount and when `videoId` changes, restore:
```javascript
function loadMessages() {
  if (!props.videoId) return;
  try {
    const saved = localStorage.getItem(`chat_${props.videoId}`);
    if (saved) {
      messages.value = JSON.parse(saved);
      return;
    }
  } catch { /* corrupt data — fall through to fresh */ }
  messages.value = freshGreeting();
}
```

Call `saveMessages()` after each `appendBubble` call. Call `loadMessages()` in the `videoId` watcher (replace the current `resetChat`).

- [ ] **Step 6: Verify with `npm run test` and `npm run lint`**

---

### Task 3: RewriteModal — fix overlay positioning, add Escape key, add preview

**Files:**
- Modify: `frontend/src/components/RewriteModal.vue`

- [ ] **Step 1: Fix `position: absolute` → `position: fixed` and add Escape key**

In line 40, change:
```
style="position: absolute; inset: 0; ...
```
to:
```
style="position: fixed; inset: 0; ...
```

Add Escape key handler on the overlay div:
```vue
@keydown.escape="emit('close')"
```

- [ ] **Step 2: Add diff preview before applying rewrite**

Add state:
```javascript
const previewContent = ref(null);
const showPreview = ref(false);
const originalSummary = ref('');
```

When the rewrite response comes back, instead of immediately calling `emit('success')`, set `previewContent` and `showPreview`:

```javascript
// After successful rewrite:
previewContent.value = res.summary;
showPreview.value = true;
// Don't emit success yet
```

Add a preview panel in the template (shown when `showPreview` is true), with "Approve" and "Cancel" buttons.

Add a "Save" button that calls `emit('success')` when the user approves the preview.

- [ ] **Step 3: Verify with `npm run test` and `npm run lint`**

---

### Task 4: Keyboard & Accessibility sweep

**Files:**
- Modify: `frontend/src/components/LibraryCard.vue`
- Modify: `frontend/src/components/WorkbenchPanel.vue`
- Modify: `frontend/src/components/LibraryPanel.vue`
- Modify: `frontend/src/components/ReadingPanel.vue`
- Modify: `frontend/src/components/ProcessingPanel.vue`
- Modify: `frontend/src/panels.css`

- [ ] **Step 1: Fix LibraryCard — make it keyboard accessible**

In `LibraryCard.vue`, change the root `<div>`:
```vue
<div
  class="vs-card"
  role="button"
  :tabindex="0"
  @click="emit('select', item.id)"
  @keydown.enter="emit('select', item.id)"
  @keydown.space.prevent="emit('select', item.id)"
>
```

- [ ] **Step 2: Fix Workbench chapters — make chapter items keyboard accessible**

In `WorkbenchPanel.vue`, find each chapter `<div>` with `@click` and add:
```vue
role="button"
:tabindex="0"
@keydown.enter="seekTo(item.start)"
@keydown.space.prevent="seekTo(item.start)"
```

- [ ] **Step 3: Add `aria-label` to search inputs**

In `LibraryPanel.vue` search `<input>`:
```vue
:aria-label="'搜索内容库'"
```

In `ReadingPanel.vue` search `<input>`:
```vue
:aria-label="'搜索原文'"
```

- [ ] **Step 4: Add `role="progressbar"` and ARIA attributes to ProcessingPanel progress bar**

In `ProcessingPanel.vue`, on the progress bar element:
```vue
<div
  class="progress"
  role="progressbar"
  :aria-valuenow="parseInt(percentText)"
  aria-valuemin="0"
  aria-valuemax="100"
  :aria-label="`处理进度 ${percentText}`"
>
```

- [ ] **Step 5: Add keyboard shortcut for search focus ( / )**

In `LibraryPanel.vue`, add a keydown listener on the component root:
```vue
@keydown.prevent.self="..."
```

Better: in `onMounted`, add a document-level listener:
```javascript
import { onMounted, onUnmounted } from 'vue';

function onSlashKey(e) {
  if (e.key === '/' && !['INPUT', 'TEXTAREA'].includes(e.target.tagName)) {
    e.preventDefault();
    searchInputRef.value?.focus();
  }
}
onMounted(() => document.addEventListener('keydown', onSlashKey));
onUnmounted(() => document.removeEventListener('keydown', onSlashKey));
```

Add `ref="searchInputRef"` to the search input.

Same pattern for `ReadingPanel.vue`.

- [ ] **Step 6: Add Escape key to close Workbench "More" action menu**

In `WorkbenchPanel.vue`, find the dropdown menu that shows export/delete actions. Add a `keydown` listener:

```vue
@keydown.escape="showActions = false"
```

- [ ] **Step 7: Verify with `npm run test` and `npm run lint`**

---

### Task 5: ProcessingPanel — add cancel confirmation, fix done button

**Files:**
- Modify: `frontend/src/components/ProcessingPanel.vue`

- [ ] **Step 1: Add confirmation before cancel during active processing**

In the cancel button handler (find `onCancel` or equivalent), wrap the cancel with:

```javascript
import { confirmDialog } from "../lib/ui.js";

async function onCancel() {
  if (phase.value === 'running') {
    const confirmed = await confirmDialog({
      title: '取消解析',
      message: '取消后当前进度将丢失，确定要取消吗？',
      okText: '取消解析',
      danger: true,
    });
    if (!confirmed) return;
  }
  // existing cancel logic...
}
```

- [ ] **Step 2: Rename/restructure the done button to avoid confusion**

Replace the single `doneBtnText` computed with separate computed properties for each phase:
```javascript
const actionBtnLabel = computed(() => {
  switch (phase.value) {
    case 'running': return '解析中…';
    case 'done': return '查看结果';
    case 'cancelled': return '返回首页';
    case 'error': return '返回首页';
    default: return '';
  }
});
```

Change the button to:
```vue
<button
  id="btn-done"
  class="vs-btn primary lg"
  :disabled="phase === 'running'"
  @click="onActionBtnClick"
>
  {{ actionBtnLabel }}
</button>
```

Add handler:
```javascript
function onActionBtnClick() {
  if (phase.value === 'done') {
    store.onProcessingComplete(finalData, finalDuration);
  } else if (['cancelled', 'error'].includes(phase.value)) {
    store.onProcessingExit();
  }
}
```

- [ ] **Step 3: Verify with `npm run test` and `npm run lint`**

---

### Task 6: SettingsPanel — unsaved changes warning, provider dual-save confusion

**Files:**
- Modify: `frontend/src/components/SettingsPanel.vue`

- [ ] **Step 1: Add a "dirty" tracking flag and warn before navigating away**

Add a `dirty` ref:
```javascript
const dirty = ref(false);
```

In every field change handler or watcher, call `dirty.value = true`.

Add a `beforeunload` handler and a route guard:

```javascript
function onBeforeUnload(e) {
  if (dirty.value) {
    e.preventDefault();
    e.returnValue = '';
  }
}
onMounted(() => window.addEventListener('beforeunload', onBeforeUnload));
onUnmounted(() => window.removeEventListener('beforeunload', onBeforeUnload));
```

After saving, set `dirty.value = false`.

- [ ] **Step 2: Unify the save flow — always save everything at once**

Remove the inline per-provider "Save" button. Change provider field edits to write to local form state only. The bottom "保存配置" button saves everything (providers + all settings):

```javascript
function onSaveAll() {
  // Save provider fields
  const active = getActiveProvider();
  if (active) {
    saveProvider({
      ...active,
      api_base: form.api_base,
      api_key: form.api_key,
      model: form.model,
      temperature: parseFloat(form.temperature),
    });
  }
  // Save other config fields
  for (const field of CONFIG_FIELDS) {
    if (PROVIDER_FIELDS.includes(field.key)) continue;
    const value = form[field.key];
    localStorage.setItem(field.key, String(value));
  }
  dirty.value = false;
  notify('配置已保存', 'success');
}
```

- [ ] **Step 3: Verify with `npm run test` and `npm run lint`**

---

### Task 7: API & store hardening — add request timeout, fix loadLibrary silent failure

**Files:**
- Modify: `frontend/src/lib/api.js`
- Modify: `frontend/src/stores/app.js`
- Modify: `frontend/src/App.vue`

- [ ] **Step 1: Add timeout to `checkedFetch` and `fetchJson`**

In `lib/api.js`, modify `checkedFetch` to accept an optional timeout parameter and use `AbortController`:

```javascript
export async function checkedFetch(url, options = {}, fallback = 'API Error', timeoutMs = 30000) {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), timeoutMs);

  const signal = options.signal;
  if (signal) {
    signal.addEventListener('abort', () => controller.abort());
  }

  try {
    const response = await fetch(url, { ...options, signal: controller.signal });
    if (!response.ok) {
      throw new Error(await errorMessage(response, fallback));
    }
    return response;
  } catch (err) {
    if (err.name === 'AbortError') {
      throw new Error('请求超时，请检查网络或后端服务');
    }
    throw err;
  } finally {
    clearTimeout(timeoutId);
  }
}
```

Update `fetchJson` to pass through:
```javascript
export const fetchJson = async (url, options = {}, fallback = 'API Error', timeoutMs) => {
  const response = await checkedFetch(url, options, fallback, timeoutMs);
  return response.json();
};
```

- [ ] **Step 2: Fix `loadLibrary` silent failure — re-throw or surface error**

In `stores/app.js`, change `loadLibrary` to not silently swallow errors:

```javascript
async function loadLibrary() {
  try {
    const data = await listAnalyses({ limit: 20 });
    libraryItems.value = data.items || [];
    libraryTotal.value = data.total || 0;
    return { ok: true };
  } catch (e) {
    libraryItems.value = [];
    libraryTotal.value = 0;
    return { ok: false, error: e.message };
  }
}
```

In `App.vue`, update the `loadLibrary` wrapper to show a notification on failure:

```javascript
async function loadLibrary() {
  const result = await store.loadLibrary();
  if (!result.ok) {
    notify('无法加载内容库: ' + result.error, 'error');
  }
}
```

Add `import { notify } from "./lib/ui.js";` at the top of `App.vue` (verify it's already imported — from Step 1 of App.vue it imports `notify` already).

- [ ] **Step 3: Verify with `npm run test` and `npm run lint`**

---

### Task 8: Router/store cleanup — remove global coupling via `window.__vidsightApp`

**Files:**
- Modify: `frontend/src/router.js`
- Modify: `frontend/src/main.js`
- Modify: `frontend/src/App.vue`

- [ ] **Step 1: Remove `window.__vidsightApp` from `main.js`**

Delete line 14:
```javascript
// Delete this:
window.__vidsightApp = mountedApp;
```

- [ ] **Step 2: Replace router guards with Pinia store access**

In `router.js`, replace all references to `window.__vidsightApp` with direct Pinia usage:

```javascript
import { useAppStore } from './stores/app.js';

router.beforeEach((to) => {
  const store = useAppStore();
  if (to.name === 'workbench' && store.isProofreading) {
    const newId = to.params.id;
    if (newId && String(newId) !== String(store.proofreadingTargetId)) {
      notify('AI 字幕校对进行中，请稍候再切换', 'info');
      return false;
    }
  }
});

router.afterEach((to) => {
  const store = useAppStore();
  if (!store.activeScreen || !store.viewDetail) return;
  if (to.name === 'workbench') {
    const id = to.params.id;
    if (id) {
      if (store.currentVideoId === null || String(store.currentVideoId) !== String(id)) {
        store.viewDetail(id).catch((err) => {
          console.error('Failed to load workbench video detail:', err);
        });
      } else {
        store.showScreen('workbench');
      }
    }
  } else if (to.name) {
    store.showScreen(to.name);
  }
});
```

- [ ] **Step 3: Add `showScreen` to the store (it's on App.vue but used in router)**

In `stores/app.js`, add:
```javascript
const activeScreen = ref(null);
// ... existing code ...
const showScreen = ref(null); // will be set by App.vue

function registerShowScreen(fn) { showScreen.value = fn; }

return {
  // ... existing ...
  showScreen,
  registerShowScreen,
};
```

In `App.vue`, register:
```javascript
store.registerShowScreen(showScreen);
```

- [ ] **Step 4: Verify with `npm run test` and `npm run lint`**

---

### Task 9: HomeScreen — URL validation, source chip auto-trigger

**Files:**
- Modify: `frontend/src/components/HomeScreen.vue`

- [ ] **Step 1: Add client-side URL validation before emitting parse**

```javascript
const urlError = ref('');

function validateUrl(url) {
  if (!url || !url.trim()) return '请输入链接';
  try {
    const parsed = new URL(url.trim());
    if (!['http:', 'https:'].includes(parsed.protocol)) return '仅支持 http/https 链接';
    return null;
  } catch {
    return '链接格式不正确';
  }
}

function onParseClick() {
  const error = validateUrl(url.value);
  if (error) {
    urlError.value = error;
    return;
  }
  urlError.value = '';
  emit('parse', url.value.trim());
}
```

Show the error inline:
```vue
<div v-if="urlError" style="color: var(--err); font-size: 11px; margin-top: 4px;">
  {{ urlError }}
</div>
```

- [ ] **Step 2: Relocate the AI 总结 toggle closer to the parse button**

Move the `<div>` containing the AI toggle (`#home-ai-toggle`) from its current position (below the URL box, line 88) to just inside the URL box row, next to the "解析" button. This makes the option visible at the point of action:

In the template, move:
```vue
<div style="display: flex; align-items: center; gap: 8px; margin-top: 10px; font-size: 11px; color: var(--fg-subtle);">
  <label style="display: flex; align-items: center; gap: 6px; cursor: pointer;">
    <input id="home-ai-toggle" v-model="useLlm" type="checkbox" style="accent-color: var(--accent);">
    <span class="vs-mono">AI 总结：{{ useLlm ? '开' : '关' }}</span>
  </label>
</div>
```

To between the URL input and the source chips, so it's directly below the parse action.

- [ ] **Step 3: Source chips append video ID suffix or auto-focus the input**

Currently, clicking a chip sets `url = chip.url`. Change to also focus the input:

```javascript
function onChipClick(chipUrl) {
  url.value = chipUrl;
  nextTick(() => urlInputRef.value?.focus());
}
```

Add `ref="urlInputRef"` to the URL input.

- [ ] **Step 4: Verify with `npm run test` and `npm run lint`**

---

### Task 10: LibraryPanel — skeleton loading, sort options, card expandable overview

**Files:**
- Modify: `frontend/src/components/LibraryPanel.vue`
- Modify: `frontend/src/components/LibraryCard.vue`
- Modify: `frontend/src/panels.css`

- [ ] **Step 1: Add skeleton loading placeholders**

In `LibraryPanel.vue`, replace the spinner with skeleton cards when `loading` is true:

```vue
<div v-if="loading" class="grid" style="grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));">
  <div v-for="n in 6" :key="n" class="vs-card skeleton-card">
    <div class="skeleton-thumb" />
    <div class="skeleton-line" style="width: 70%;" />
    <div class="skeleton-line" style="width: 40%;" />
  </div>
</div>
```

Add skeleton styles to `panels.css`:

```css
@keyframes skeleton-pulse {
  0%, 100% { opacity: 0.4; }
  50% { opacity: 0.7; }
}
.skeleton-card { pointer-events: none; }
.skeleton-thumb {
  width: 100%; height: 140px;
  background: var(--bg-hover);
  border-radius: var(--r-2);
  animation: skeleton-pulse 1.5s ease-in-out infinite;
}
.skeleton-line {
  height: 12px; margin-top: 8px;
  background: var(--bg-hover);
  border-radius: var(--r-1);
  animation: skeleton-pulse 1.5s ease-in-out infinite;
}
```

- [ ] **Step 2: Add sort dropdown to library header**

Add state:
```javascript
const sortOrder = ref('newest');
```

Add a select in the toolbar area:
```vue
<select
  v-model="sortOrder"
  class="vs-select"
  @change="load"
  aria-label="排序方式"
>
  <option value="newest">最新优先</option>
  <option value="oldest">最早优先</option>
</select>
```

Pass `sort_order` in the API call:
```javascript
const data = await listAnalyses({
  q: query.value,
  source: platform.value,
  date_range: dateRange.value,
  sort_order: sortOrder.value,
  limit: PAGE_SIZE,
  offset: 0,
});
```

Add `.vs-select` styling to `panels.css`:
```css
.vs-select {
  background: var(--bg-elev);
  color: var(--fg);
  border: 1px solid var(--line);
  border-radius: var(--r-2);
  padding: 4px 8px;
  font-size: 12px;
  font-family: var(--font-mono);
  cursor: pointer;
}
```

- [ ] **Step 3: Add "show more" to card overview**

In `LibraryCard.vue`, replace the single-line truncated text with an expandable section:

```javascript
const expanded = ref(false);
const hasMoreText = computed(() => (item.overview || '').length > 120);
const displayText = computed(() => {
  if (expanded.value || !hasMoreText.value) return item.overview || '';
  return (item.overview || '').slice(0, 120) + '…';
});
```

Replace the overview `<div>` with:
```vue
<div class="rp" @click.stop="expanded = !expanded">
  {{ displayText }}
  <span v-if="hasMoreText" class="expand-toggle">
    {{ expanded ? '收起' : '展开' }}
  </span>
</div>
```

Add style in `panels.css`:
```css
.expand-toggle {
  color: var(--accent);
  font-size: 11px;
  cursor: pointer;
  margin-left: 4px;
  white-space: nowrap;
}
```

- [ ] **Step 4: Verify with `npm run test` and `npm run lint`**

---

### Task 11: ReadingPanel search — fix aggressive dim opacity, add `/` shortcut

**Files:**
- Modify: `frontend/src/components/ReadingPanel.vue`
- Modify: `frontend/src/components.css`

- [ ] **Step 1: Reduce dim intensity from 0.2 to 0.35**

In `components.css`, find `.vs-paragraph.vs-search-dim` and change:
```css
opacity: 0.2;
```
to:
```css
opacity: 0.35;
```

- [ ] **Step 2: Add `/` keyboard shortcut to focus search**

Add in the script section of `ReadingPanel.vue`:
```javascript
import { onMounted, onUnmounted } from 'vue';
const searchInputRef = ref(null);

function onSlashKey(e) {
  if (e.key === '/' && !['INPUT', 'TEXTAREA'].includes(e.target.tagName)) {
    e.preventDefault();
    searchInputRef.value?.focus();
  }
}
onMounted(() => document.addEventListener('keydown', onSlashKey));
onUnmounted(() => document.removeEventListener('keydown', onSlashKey));
```

Add `ref="searchInputRef"` to the search input.

- [ ] **Step 3: Verify with `npm run test` and `npm run lint`**

---

### Task 12: Theme toggle — add user-facing dark/light switch

**Files:**
- Modify: `frontend/src/main.js`
- Modify: `frontend/src/components/SettingsPanel.vue`
- Modify: `frontend/src/App.vue`
- Modify: `frontend/src/tokens.css` (if needed)

- [ ] **Step 1: Read theme preference from localStorage, remove hardcoded `theme-light`**

In `main.js`, replace line 7:
```javascript
// Remove:
// document.body.classList.add("theme-light");

// Add:
const savedTheme = localStorage.getItem('vidsight_theme') || 'light';
document.body.classList.toggle('theme-light', savedTheme === 'light');
```

- [ ] **Step 2: Add theme toggle control in SettingsPanel**

Add to the settings form:
```javascript
const theme = ref(localStorage.getItem('vidsight_theme') || 'light');

function onThemeChange(val) {
  theme.value = val;
  localStorage.setItem('vidsight_theme', val);
  document.body.classList.toggle('theme-light', val === 'light');
}
```

Add to the template (in a new section or in an existing one):
```vue
<div class="field-row">
  <label class="field-label">主题</label>
  <div style="display: flex; gap: 8px;">
    <label style="cursor: pointer;">
      <input type="radio" v-model="theme" value="light" @change="onThemeChange('light')">
      浅色
    </label>
    <label style="cursor: pointer;">
      <input type="radio" v-model="theme" value="dark" @change="onThemeChange('dark')">
      深色
    </label>
  </div>
</div>
```

- [ ] **Step 3: Verify with `npm run test` and `npm run lint`**

---

### Task 13: CSS animation & `prefers-reduced-motion` sweep

**Files:**
- Modify: `frontend/src/tokens.css`
- Modify: `frontend/src/panels.css`
- Modify: `frontend/src/components.css`

- [ ] **Step 1: Add `prefers-reduced-motion` support to all CSS files**

In `tokens.css`, add at the end:
```css
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after {
    animation-duration: 0.01ms !important;
    animation-iteration-count: 1 !important;
    transition-duration: 0.01ms !important;
  }
}
```

- [ ] **Step 2: Add tab switch transition to WorkbenchPanel**

In `panels.css`, add transition for `.vs-tab-content`:
```css
.vs-tab-content {
  transition: opacity 0.15s var(--ease-out);
}
.vs-tab-content.vs-tab-enter {
  opacity: 0;
}
```

- [ ] **Step 3: Verify with `npm run test` and `npm run lint`**

---

## Self-Review Checklist

- [ ] **Spec coverage:** Every issue from the audit is covered by at least one task
- [ ] **Placeholder scan:** No "TBD", "TODO", or incomplete code in any task
- [ ] **Type consistency:** No mismatched function signatures between tasks
- [ ] **Tasks bounded:** Each task produces independently testable changes
