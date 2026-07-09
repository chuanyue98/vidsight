# UI Quick Fixes (PR 1/5) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix five small, independent UI correctness/trust bugs found during a codebase audit: fabricated stats, a dead button, broken demo links, an unsafe confirm-dialog default, a clipboard fallback gap, and a library empty-state flash.

**Architecture:** Each fix is a localized change to one existing file. No new components, no new dependencies. This is PR 1 of a 5-PR sequence (see `docs/superpowers/plans/2026-07-09-chat-improvements.md`, `2026-07-09-library-ux.md`, `2026-07-09-job-queue-refresh-resilience.md`, `2026-07-09-architecture-cleanup.md`); do them in that order, branch from `main` after the prior PR is merged.

**Tech Stack:** Vue 3 `<script setup>`, Vitest + @vue/test-utils, jsdom.

## Global Constraints

- Branch name: `fix/ui-quick-fixes-audit`.
- Frontend build output (`web/static/`) is a committed Vite artifact — run `npm run build` from repo root before opening the PR (see `frontend-build-committed` project convention).
- Run `npm test` (== `vitest run`) after each task; all existing tests must keep passing.
- No new npm dependencies for this PR.
- Keep diffs minimal — do not refactor surrounding inline styles or unrelated code in this PR (that's PR 5's job).

---

### Task 1: Remove fabricated stats and dead "+ 订阅" button

**Files:**
- Modify: `frontend/src/components/WorkbenchPanel.vue:240,243,326,336,375`
- Test: `frontend/src/components/__tests__/WorkbenchPanel.spec.js`

**Interfaces:**
- Consumes: existing `transcript`, `video`, `summary` computed properties already defined in the file.
- Produces: no new exports; `tokensLabel` computed is removed, its one usage in the template is removed too.

**Context:** Line 243 computes `tokensLabel` as `transcript.line_count * 12` — not a real token count. Line 336 hardcodes a view count `--` that never changes. Line 375 hardcodes language `ZH` regardless of actual content language. Line 326 renders a "+ 订阅" (subscribe) button with no click handler — it does nothing.

- [ ] **Step 1: Read current WorkbenchPanel.spec.js to see existing assertions that touch these regions**

Run: `grep -n "tok\|订阅\|wb-views\|wb-stat-lang" frontend/src/components/__tests__/WorkbenchPanel.spec.js`
Expected: shows any existing assertions on these ids/text so you know what to update. If none, no test currently pins this markup.

- [ ] **Step 2: Remove the `tokensLabel` computed and its template usage**

In `frontend/src/components/WorkbenchPanel.vue`, delete line 243:
```js
const tokensLabel = computed(() => (transcript.value ? (transcript.value.line_count * 12).toLocaleString() : "--"));
```
In the template (around line 368), change:
```html
<b id="wb-parsed-at">{{ parsedAtLabel }}</b> · 用时 <span id="wb-proc-time">{{ procTime }}</span>s · <span id="wb-tokens">{{ tokensLabel }}</span> tok
```
to:
```html
<b id="wb-parsed-at">{{ parsedAtLabel }}</b> · 用时 <span id="wb-proc-time">{{ procTime }}</span>s
```

- [ ] **Step 3: Remove the hardcoded view-count stat block**

Delete this block from the template (around line 334-337):
```html
<span class="vs-mono" style="font-size: 11px; color: var(--fg-muted);">
    <span class="material-symbols-outlined mi-sm" style="vertical-align: -2px;">visibility</span>
    <span id="wb-views">--</span>
</span>
```

- [ ] **Step 4: Remove the hardcoded language stat**

Delete this block from the `.vs-statstrip` (around line 375):
```html
<div class="vs-stat"><span class="lbl"><span class="material-symbols-outlined mi-sm">language</span>语言</span><span class="val" id="wb-stat-lang" style="font-size: 15px;">ZH</span></div>
```

- [ ] **Step 5: Remove the dead subscribe button**

Delete line 326:
```html
<button class="vs-btn sm">+ 订阅</button>
```

- [ ] **Step 6: Run the component test suite and fix any broken snapshot/text assertions**

Run: `npm test -- WorkbenchPanel`
Expected: PASS. If any existing test asserted on `#wb-tokens`, `#wb-views`, `#wb-stat-lang`, or the subscribe button text, update those assertions to match the removed markup (delete the assertion, don't replace with a weaker one).

- [ ] **Step 7: Commit**

```bash
git add frontend/src/components/WorkbenchPanel.vue frontend/src/components/__tests__/WorkbenchPanel.spec.js
git commit -m "fix(workbench): remove fabricated stats and dead subscribe button"
```

---

### Task 2: Fix broken demo source chips on the home screen

**Files:**
- Modify: `frontend/src/components/HomeScreen.vue:16-21`
- Test: `frontend/src/components/__tests__/HomeScreen.spec.js`

**Interfaces:**
- Consumes: nothing new.
- Produces: `SOURCE_CHIPS` array unchanged in shape (`{label, url}`), only values change.

**Context:** `SOURCE_CHIPS` (lines 16-21) fills the URL input with fake IDs on click. The 抖音 (Douyin) chip even points at `tiktok.com`, a different platform. Clicking any chip then "解析" is guaranteed to fail. Replace with a note that clicking inserts an example placeholder the user must replace, or better: point at real, public, stable example content on each platform so "解析" actually works as a demo. Use the platform's own official/demo content where predictable — since third-party live URLs can rot, instead change chip behavior to focus the input and prefill the platform's URL prefix (so the user pastes the ID) rather than a fake full URL.

- [ ] **Step 1: Update the existing chip test and add a douyin-domain regression test**

`frontend/src/components/__tests__/HomeScreen.spec.js:34-38` currently pins the exact old (broken) URL:
```js
  it("clicking a source chip fills the url input", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    await wrapper.get(".vs-srcchip").trigger("click");
    expect(wrapper.get("#home-url-input").element.value).toBe("https://www.bilibili.com/video/BV1xK4y1A7Wz");
  });
```
Replace it with:
```js
  it("clicking a source chip fills the url input with that platform's domain", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    await wrapper.get(".vs-srcchip").trigger("click");
    expect(wrapper.get("#home-url-input").element.value).toBe("https://www.bilibili.com/video/");
  });

  it("douyin chip prefills a douyin.com url, not tiktok.com", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    const chip = wrapper.findAll(".vs-srcchip").find((c) => c.text() === "抖音");
    await chip.trigger("click");
    expect(wrapper.get("#home-url-input").element.value).toContain("douyin.com");
  });
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npm test -- HomeScreen`
Expected: FAIL — the first updated test fails because the current code still fills the old full fake URL; the douyin test fails because the current chip points at `tiktok.com`.

- [ ] **Step 3: Fix `SOURCE_CHIPS`**

Replace lines 16-21 of `frontend/src/components/HomeScreen.vue`:
```js
const SOURCE_CHIPS = [
  { label: "B站", url: "https://www.bilibili.com/video/" },
  { label: "YouTube", url: "https://youtu.be/" },
  { label: "抖音", url: "https://www.douyin.com/video/" },
  { label: "小红书", url: "https://www.xiaohongshu.com/explore/" },
];
```
This makes every chip prefill a real platform domain (a prefix the user completes by pasting an ID), instead of a fabricated full URL that's guaranteed to 404.

- [ ] **Step 4: Run test to verify it passes**

Run: `npm test -- HomeScreen`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/HomeScreen.vue frontend/src/components/__tests__/HomeScreen.spec.js
git commit -m "fix(home): correct source chip urls (douyin chip pointed at tiktok.com)"
```

---

### Task 3: Confirm dialog defaults focus to Cancel, not the destructive action

**Files:**
- Modify: `frontend/src/lib/ui.js:58`
- Test: `frontend/src/lib/__tests__/ui.spec.js`

**Interfaces:**
- Consumes: existing `confirmDialog()` DOM contract (`#confirm-cancel`, `#confirm-ok`).
- Produces: no signature change.

**Context:** `confirmDialog()` calls `okBtn?.focus()` at line 58. Since `okText` defaults to a destructive action ("清空", "删除"), a stray Enter keypress right after opening the dialog confirms the destructive action. Focus should default to Cancel.

- [ ] **Step 1: Write the failing test**

Add to `frontend/src/lib/__tests__/ui.spec.js` inside the `confirmDialog` describe block:
```js
it("focuses the Cancel button by default, not the destructive OK button", () => {
  confirmDialog({ title: "t", message: "m", okText: "清空" });
  expect(document.activeElement).toBe(document.getElementById("confirm-cancel"));
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npm test -- ui.spec`
Expected: FAIL — `document.activeElement` is `#confirm-ok`.

- [ ] **Step 3: Fix the focus target**

In `frontend/src/lib/ui.js` line 58, change:
```js
okBtn?.focus();
```
to:
```js
cancelBtn?.focus();
```

- [ ] **Step 4: Run test to verify it passes**

Run: `npm test -- ui.spec`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/lib/ui.js frontend/src/lib/__tests__/ui.spec.js
git commit -m "fix(ui): default confirm-dialog focus to Cancel instead of the destructive action"
```

---

### Task 4: Add a clipboard fallback for insecure (non-HTTPS/LAN) origins

**Files:**
- Modify: `frontend/src/lib/ui.js:62-70`
- Test: `frontend/src/lib/__tests__/ui.spec.js`

**Interfaces:**
- Consumes: nothing new.
- Produces: `copyToClipboard(text)` keeps the same signature and success/error notify behavior; only the internal write mechanism gains a fallback.

**Context:** `navigator.clipboard` is undefined on non-secure origins (plain `http://` on a LAN IP, which is exactly how this locally-hosted server is often reached from another device). Today that hits the `catch` and always reports "复制失败". Add a `document.execCommand("copy")` fallback via a temporary offscreen `<textarea>`.

- [ ] **Step 1: Write the failing test**

Add to `frontend/src/lib/__tests__/ui.spec.js` inside the `copyToClipboard` describe block:
```js
it("falls back to execCommand when navigator.clipboard is unavailable", async () => {
  Object.assign(navigator, { clipboard: undefined });
  document.execCommand = vi.fn(() => true);
  await copyToClipboard("hello");
  expect(document.execCommand).toHaveBeenCalledWith("copy");
  const toast = document.querySelector("#toast-root .vs-toast.success");
  expect(toast).not.toBeNull();
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npm test -- ui.spec`
Expected: FAIL — `navigator.clipboard` is undefined, so `navigator.clipboard.writeText` throws a `TypeError` inside the `try`, caught, and it notifies an error instead of calling `execCommand`.

- [ ] **Step 3: Implement the fallback**

Replace `frontend/src/lib/ui.js:62-70`:
```js
function fallbackCopy(text) {
    const textarea = document.createElement("textarea");
    textarea.value = text;
    textarea.style.position = "fixed";
    textarea.style.opacity = "0";
    document.body.appendChild(textarea);
    textarea.focus();
    textarea.select();
    try {
        const ok = document.execCommand("copy");
        if (!ok) throw new Error("execCommand copy returned false");
    } finally {
        document.body.removeChild(textarea);
    }
}

export async function copyToClipboard(text) {
    try {
        if (navigator.clipboard?.writeText) {
            await navigator.clipboard.writeText(text);
        } else {
            fallbackCopy(text);
        }
        notify("已复制到剪贴板", "success");
    } catch (err) {
        reportError('Failed to copy: ', err);
        notify("复制失败，请手动选择文字复制", "error");
    }
}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `npm test -- ui.spec`
Expected: PASS. Also re-run the two pre-existing `copyToClipboard` tests to confirm the `navigator.clipboard` path still works when it *is* present (they set `Object.assign(navigator, { clipboard: {...} })` in their own `beforeEach`, so they're unaffected by this test's `undefined` override as long as vitest resets `navigator` between tests — confirm by running the whole file).

Run: `npm test -- ui.spec`
Expected: All `copyToClipboard` tests PASS.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/lib/ui.js frontend/src/lib/__tests__/ui.spec.js
git commit -m "fix(ui): add execCommand clipboard fallback for insecure/LAN origins"
```

---

### Task 5: Fix library empty-state flash and distinguish "empty library" from "no search match"

**Files:**
- Modify: `frontend/src/components/LibraryPanel.vue:206-226`
- Test: `frontend/src/components/__tests__/LibraryPanel.spec.js`

**Interfaces:**
- Consumes: existing `items`, `loading`, `query`, `platform`, `dateRange` refs already defined in the file.
- Produces: no new exports.

**Context:** `LibraryPanel` is mounted once at app start inside a `v-show` (not `v-if`) in `App.vue:226`, and stays mounted (just hidden) until the user first navigates to the library screen, at which point `App.vue`'s `showScreen('library')` bumps `libraryBridge.refreshTick`, whose watcher (no `{ immediate: true }`) asynchronously calls `load()`. Because `loading` starts as `ref(false)` (`LibraryPanel.vue:18`) and `items` starts as `ref([])`, there's a window — from mount until that watcher actually fires — where `items.length === 0` and `loading === false`, so the `v-else` empty state (`没有找到匹配的记录`, line 223-226) renders even though no load has been attempted yet. The same empty state is also shown, with the same copy, when a search/filter genuinely finds nothing — a first-time user with zero records reads "no match" as if *their search* failed, when really the library itself is empty.

- [ ] **Step 1: Write the failing tests**

`frontend/src/components/__tests__/LibraryPanel.spec.js` already provides `mountPanel()` (mounts without touching `refreshTick`) and `mountWithItems(items)` (mounts and bumps `refreshTick`, then flushes). Add these tests inside the existing `describe("LibraryPanel", ...)` block:
```js
it("does not show any empty-state message before the library has ever loaded", async () => {
  const wrapper = mountPanel();
  await nextTick();
  expect(wrapper.text()).not.toContain("没有找到匹配的记录");
  expect(wrapper.text()).not.toContain("还没有任何记录");
});

it("shows a first-parse invitation when the library has zero records and no filters are active", async () => {
  const wrapper = await mountWithItems([]);
  expect(wrapper.text()).toContain("还没有任何记录");
});

it("shows a no-match message when filters produce zero results but the library isn't empty", async () => {
  listAnalyses.mockResolvedValue({ items: [], total: 0 });
  const wrapper = mountPanel();
  libraryBridge.refreshTick++;
  await flushPromises();
  vi.useFakeTimers();
  await wrapper.find(".lib-search-wrapper input").setValue("nonexistent");
  vi.advanceTimersByTime(350);
  vi.useRealTimers();
  await flushPromises();
  expect(wrapper.text()).toContain("没有找到匹配的记录");
});
```
Add `import { nextTick } from "vue";` at the top of the file if it isn't imported already.

- [ ] **Step 2: Run tests to verify they fail**

Run: `npm test -- LibraryPanel`
Expected: FAIL — the first test sees the empty state on a fresh, not-yet-loaded mount; the second sees "没有找到匹配的记录" instead of "还没有任何记录" (both branches currently share the same copy).

- [ ] **Step 3: Default `loading` to `true` and split the empty-state copy**

In `frontend/src/components/LibraryPanel.vue`, change line 18:
```js
const loading = ref(false);
```
to:
```js
const loading = ref(true);
```
This guarantees the component never renders "no results" before its first real `load()` call has had a chance to run, regardless of watcher-flush timing — `load()` already sets `loading.value = true` itself (redundant but harmless) and `false` in its `finally` block once data actually arrives.

Add a computed after the existing refs (near line 20):
```js
const hasActiveFilter = computed(() => query.value.trim() !== "" || platform.value !== "" || dateRange.value !== "");
```
Replace the template block at lines 206-226:
```html
  <div v-if="items.length > 0" style="flex: 1; overflow-y: auto; padding-bottom: 20px; display: flex; flex-direction: column; gap: 16px;">
    <div class="vs-recent-grid">
      <LibraryCard
        v-for="it in items"
        :key="it.id"
        :item="it"
        :batch-mode="batchMode"
        :selected="selectedIds.has(it.id)"
        @open="openDetail(it.id)"
        @toggle-select="toggleSelect(it.id)"
      />
    </div>
    <button v-if="items.length < total" class="vs-btn" style="align-self: center;" :disabled="loadingMore" @click="loadMore">
      <span v-if="loadingMore" class="vs-spin" style="border-top-color: currentColor; width: 12px; height: 12px; margin-right: 4px;"></span>
      {{ loadingMore ? '加载中...' : `加载更多（已显示 ${items.length} / ${total}）` }}
    </button>
  </div>
  <div v-else-if="!loading && hasActiveFilter" style="flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; color: var(--fg-muted);">
    <span class="material-symbols-outlined" style="font-size: 48px; margin-bottom: 12px; opacity: 0.3;">inventory_2</span>
    <p>没有找到匹配的记录</p>
  </div>
  <div v-else-if="!loading" style="flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; color: var(--fg-muted);">
    <span class="material-symbols-outlined" style="font-size: 48px; margin-bottom: 12px; opacity: 0.3;">video_library</span>
    <p>还没有任何记录</p>
    <p style="font-size: 12px; margin-top: 4px;">回到首页粘贴一个链接，开始你的第一条解析</p>
  </div>
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `npm test -- LibraryPanel`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/LibraryPanel.vue frontend/src/components/__tests__/LibraryPanel.spec.js
git commit -m "fix(library): stop empty-state flash during initial load, split empty vs no-match copy"
```

---

### Task 6: Build frontend and final verification

**Files:**
- Modify (generated): `web/static/**`

- [ ] **Step 1: Run full frontend test suite**

Run: `npm test`
Expected: All tests PASS (no regressions from Tasks 1-5).

- [ ] **Step 2: Rebuild committed frontend assets**

Run: `npm run build`
Expected: build succeeds; `git status` shows changes under `web/static/`.

- [ ] **Step 3: Commit the build output**

```bash
git add web/static/
git commit -m "build: rebuild frontend assets for UI quick fixes"
```

- [ ] **Step 4: Request code review**

Use the `superpowers:requesting-code-review` skill on the full diff of this branch before opening the PR.
