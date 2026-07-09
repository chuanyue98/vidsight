# Library UX: Clickable Tags, Transcript Search Nav, Single Delete (PR 3/5) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Three independent library/reading UX gaps found during a codebase audit: keyword tags on cards are inert (not filters), transcript search has no match count or prev/next navigation in a long transcript, and there's no way to delete a single record without entering batch mode.

**Architecture:** All three fixes are frontend-only, reusing existing backend endpoints (`GET /api/analyses?q=`, `DELETE /api/analyses/{id}` already exist — no backend changes in this PR). Sort options (also flagged in the audit) are **out of scope** — the current `list_analyses` query only orders by `created_at DESC` in both its LIKE and FTS5 code paths (`web/library.py:394` and the FTS variant), and adding a sort parameter would require touching both paths plus the FTS ranking logic; that's a separate, backend-touching PR.

**Tech Stack:** Vue 3 `<script setup>`, Vitest + @vue/test-utils, jsdom.

## Global Constraints

- Branch name: `feat/library-tags-search-nav-delete`, branched from `main` **after** PR 2 (`feat/chat-markdown-and-busy-state`) is merged.
- Frontend build output (`web/static/`) is committed — run `npm run build` before opening the PR.
- Run `npm test` after each task.
- No new npm dependencies, no backend changes.

---

### Task 1: Clicking a keyword tag on a library card filters the library by that keyword

**Files:**
- Modify: `frontend/src/components/LibraryCard.vue:69`
- Modify: `frontend/src/components/LibraryPanel.vue` (pass a filter callback down)
- Test: `frontend/src/components/__tests__/LibraryCard.spec.js`, `frontend/src/components/__tests__/LibraryPanel.spec.js`

**Interfaces:**
- Consumes: existing `query` ref in `LibraryPanel.vue` (already wired to the search box and to `listAnalyses({ q: query.value, ... })`).
- Produces: `LibraryCard` emits a new `"filter-keyword"` event with the keyword string; `LibraryPanel` listens and sets `query.value` to it.

**Context:** Keywords already render as `.vs-tag-inline` chips (`LibraryCard.vue:69`) but are plain `<span>`s with no click handler. The search box already searches `title`/`owner`/`description`/`plain_text` (`web/library.py:373-379`) and the summary JSON (which contains the keywords) is part of the FTS-indexed columns, so setting `query.value` to the keyword text and letting the existing search path run is sufficient — no backend change needed.

- [ ] **Step 1: Write the failing LibraryCard test**

Add to `frontend/src/components/__tests__/LibraryCard.spec.js`:
```js
it("clicking a keyword tag emits filter-keyword with that keyword, without opening the card", async () => {
  const wrapper = mount(LibraryCard, {
    props: { item: { ...baseItem, keywords: ["AI", "教程"] } },
  });
  await wrapper.findAll(".rk .vs-tag-inline").at(0).trigger("click");
  expect(wrapper.emitted("filter-keyword")).toEqual([["AI"]]);
  expect(wrapper.emitted("open")).toBeUndefined();
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npm test -- LibraryCard`
Expected: FAIL — `filter-keyword` is never emitted (the tag has no click handler, and even a click on it currently bubbles to the card's `onCardClick`).

- [ ] **Step 3: Make the tag clickable and stop click propagation to the card**

In `frontend/src/components/LibraryCard.vue`, add `"filter-keyword"` to the `defineEmits` list on line 18:
```js
const emit = defineEmits(["open", "toggle-select", "filter-keyword"]);
```
Replace line 69:
```html
      <span v-for="k in tags" :key="k" class="vs-tag-inline sm"><span class="hash">#</span>{{ k }}</span>
```
with:
```html
      <span v-for="k in tags" :key="k" class="vs-tag-inline sm" style="cursor:pointer;" @click.stop="emit('filter-keyword', k)"><span class="hash">#</span>{{ k }}</span>
```

- [ ] **Step 4: Run test to verify it passes**

Run: `npm test -- LibraryCard`
Expected: PASS.

- [ ] **Step 5: Write the failing LibraryPanel test**

Add to `frontend/src/components/__tests__/LibraryPanel.spec.js` (mirror how `mountWithItems` mounts and inspect the rendered `LibraryCard`):
```js
it("clicking a keyword tag on a card sets it as the search query", async () => {
  const wrapper = await mountWithItems([{ ...item("v1"), keywords: ["AI知识库"] }]);
  await wrapper.findComponent(LibraryCard).vm.$emit("filter-keyword", "AI知识库");
  await nextTick();
  expect(wrapper.find(".lib-search-wrapper input").element.value).toBe("AI知识库");
});
```
Add `import LibraryCard from "../LibraryCard.vue";` at the top if not already imported, and ensure the mocked `item()` items include a `keywords` field where used (the existing `item()` helper doesn't set one — pass it inline as above).

- [ ] **Step 6: Run test to verify it fails**

Run: `npm test -- LibraryPanel`
Expected: FAIL — `LibraryCard` isn't listening for `filter-keyword` from the parent yet.

- [ ] **Step 7: Wire the event in LibraryPanel's template**

In `frontend/src/components/LibraryPanel.vue`, find the `<LibraryCard ... />` block (around line 208-216) and add the new listener:
```html
      <LibraryCard
        v-for="it in items"
        :key="it.id"
        :item="it"
        :batch-mode="batchMode"
        :selected="selectedIds.has(it.id)"
        @open="openDetail(it.id)"
        @toggle-select="toggleSelect(it.id)"
        @filter-keyword="query = $event"
      />
```

- [ ] **Step 8: Run test to verify it passes**

Run: `npm test -- LibraryPanel`
Expected: PASS. (The existing `watch(query, ...)` debounce will trigger a reload automatically — no extra wiring needed.)

- [ ] **Step 9: Commit**

```bash
git add frontend/src/components/LibraryCard.vue frontend/src/components/LibraryPanel.vue frontend/src/components/__tests__/LibraryCard.spec.js frontend/src/components/__tests__/LibraryPanel.spec.js
git commit -m "feat(library): clicking a keyword tag filters the library by that keyword"
```

---

### Task 2: Transcript search shows a match count and prev/next navigation

**Files:**
- Modify: `frontend/src/components/ReadingPanel.vue`
- Test: `frontend/src/components/__tests__/ReadingPanel.spec.js`

**Interfaces:**
- Consumes: existing `renderableBlocks`, `paragraphs`, `hasBlocks`, `debouncedQuery`, `paragraphRefs` already defined in the file.
- Produces: new computed `matchCount`, new function-backed navigation exposed only via template buttons (no new `defineExpose` entries needed).

**Context:** `searchClass()` (line 31-36) only highlights/dims matching blocks or paragraphs; in a long transcript the user has no way to know how many matches exist or jump between them — they must scroll and scan visually.

- [ ] **Step 1: Write the failing tests**

Add to `frontend/src/components/__tests__/ReadingPanel.spec.js`:
```js
it("shows a match count and enables prev/next once a search term matches something", async () => {
  const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript } });
  await wrapper.find(".vs-reading-search-input").setValue("句子1");
  await new Promise((r) => setTimeout(r, 160));
  await wrapper.vm.$nextTick();
  expect(wrapper.find(".vs-search-nav-count").text()).toBe("1 / 2");
  expect(wrapper.find(".vs-search-nav-next").attributes("disabled")).toBeUndefined();
});

it("next/prev wrap around and scroll the matched paragraph into view", async () => {
  const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript } });
  await wrapper.find(".vs-reading-search-input").setValue("句子");
  await new Promise((r) => setTimeout(r, 160));
  await wrapper.vm.$nextTick();
  expect(wrapper.find(".vs-search-nav-count").text()).toBe("1 / 2");
  await wrapper.find(".vs-search-nav-next").trigger("click");
  await wrapper.vm.$nextTick();
  expect(wrapper.find(".vs-search-nav-count").text()).toBe("2 / 2");
  await wrapper.find(".vs-search-nav-next").trigger("click");
  await wrapper.vm.$nextTick();
  expect(wrapper.find(".vs-search-nav-count").text()).toBe("1 / 2");
  expect(Element.prototype.scrollIntoView).toHaveBeenCalled();
});

it("shows no match-nav controls when the search box is empty", () => {
  const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript } });
  expect(wrapper.find(".vs-search-nav-count").exists()).toBe(false);
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npm test -- ReadingPanel`
Expected: FAIL — `.vs-search-nav-count` doesn't exist yet.

- [ ] **Step 3: Add match-position tracking and a `blockRefs` array (mirrors the existing `paragraphRefs` pattern)**

In `frontend/src/components/ReadingPanel.vue`, after the `paragraphRefs`/`lastActiveLineIndex` declarations (around line 85-86), add:
```js
const blockRefs = [];
watch(renderableBlocks, () => { blockRefs.length = 0; });

const matchPositions = computed(() => {
  const q = debouncedQuery.value;
  const positions = [];
  if (!q) return positions;
  if (hasBlocks.value) {
    renderableBlocks.value.forEach((b, i) => {
      if (b.kind === "text" && b.text.toLowerCase().includes(q)) positions.push(i);
    });
  } else {
    paragraphs.value.forEach((para, i) => {
      if (para.map((l) => l.text).join(" ").toLowerCase().includes(q)) positions.push(i);
    });
  }
  return positions;
});

const currentMatchPos = ref(-1);
watch(matchPositions, (positions) => {
  currentMatchPos.value = positions.length ? 0 : -1;
});

const matchCountLabel = computed(() =>
  currentMatchPos.value >= 0 ? `${currentMatchPos.value + 1} / ${matchPositions.value.length}` : ""
);

function scrollToCurrentMatch() {
  const blockIndex = matchPositions.value[currentMatchPos.value];
  if (blockIndex === undefined) return;
  nextTick(() => {
    const el = hasBlocks.value ? blockRefs[blockIndex] : paragraphRefs[blockIndex];
    el?.scrollIntoView({ behavior: "smooth", block: "center" });
  });
}

function gotoMatch(delta) {
  const count = matchPositions.value.length;
  if (count === 0) return;
  currentMatchPos.value = (currentMatchPos.value + delta + count) % count;
  scrollToCurrentMatch();
}
```
Note: `hasBlocks` and `hasLines` are declared further down the file (around line 169); since `<script setup>` hoists top-level `const`/function declarations within the same scope at parse time is NOT true for `const` (only `function` declarations hoist) — move this new block to **after** the existing `const hasBlocks = computed(...)` / `const hasLines = computed(...)` declarations (i.e., insert it right before `function seek(seconds)` near the bottom, not at line 85) so `hasBlocks` is already defined when `matchPositions` references it.

- [ ] **Step 4: Add refs to the block template so `blockRefs` gets populated**

In the `hasBlocks` branch of the template (around line 190-203), add a `:ref` to the dynamic `<component>`:
```html
    <template v-if="hasBlocks">
      <template v-for="(item, i) in renderableBlocks" :key="i">
        <ImageCarousel v-if="item.kind === 'carousel'" :srcs="item.srcs" />
        <component
          v-else
          :is="item.type === 'heading' ? ('h' + Math.min(Math.max(item.level || 2, 1), 4)) : 'p'"
          :ref="el => { if (el) blockRefs[i] = el.$el || el; }"
          class="vs-searchable-block"
          :class="searchClass(item.text)"
          :style="item.type === 'heading'
            ? 'font-weight:600; color:var(--fg); margin:20px 0 8px; line-height:1.4;'
            : 'color:var(--fg-2); line-height:1.8; margin:0 0 14px;'"
        >{{ item.text }}</component>
      </template>
    </template>
```

- [ ] **Step 5: Add the match-count/prev/next controls next to the search input**

Replace the search box block (around line 179-189):
```html
    <div style="margin-bottom: 12px; position: relative;">
      <span class="material-symbols-outlined" style="position: absolute; left: 10px; top: 50%; transform: translateY(-50%); font-size: 16px; color: var(--fg-subtle);">search</span>
      <input
        v-model="searchQuery"
        @input="onSearchInput"
        type="text"
        class="vs-url vs-reading-search-input"
        style="width: 100%; padding: 6px 10px 6px 32px; font-size: 12.5px;"
        placeholder="在字幕中搜索..."
      />
      <div v-if="debouncedQuery" style="position:absolute; right:8px; top:50%; transform:translateY(-50%); display:flex; align-items:center; gap:4px;">
        <span class="vs-mono vs-search-nav-count" style="font-size:11px; color:var(--fg-muted); min-width:36px; text-align:right;">{{ matchCountLabel || "0 / 0" }}</span>
        <button type="button" class="vs-btn ghost icon vs-search-nav-prev" style="width:22px; height:22px; padding:0;" :disabled="matchPositions.length === 0" @click="gotoMatch(-1)"><span class="material-symbols-outlined" style="font-size:16px;">expand_less</span></button>
        <button type="button" class="vs-btn ghost icon vs-search-nav-next" style="width:22px; height:22px; padding:0;" :disabled="matchPositions.length === 0" @click="gotoMatch(1)"><span class="material-symbols-outlined" style="font-size:16px;">expand_more</span></button>
      </div>
    </div>
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `npm test -- ReadingPanel`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add frontend/src/components/ReadingPanel.vue frontend/src/components/__tests__/ReadingPanel.spec.js
git commit -m "feat(reading): show transcript search match count with prev/next navigation"
```

---

### Task 3: Single-item delete from the library card and from the workbench

**Files:**
- Modify: `frontend/src/components/LibraryCard.vue`
- Modify: `frontend/src/components/LibraryPanel.vue`
- Modify: `frontend/src/components/WorkbenchPanel.vue`
- Modify: `frontend/src/App.vue`
- Test: `frontend/src/components/__tests__/LibraryCard.spec.js`, `frontend/src/components/__tests__/LibraryPanel.spec.js`, `frontend/src/components/__tests__/WorkbenchPanel.spec.js`, `frontend/src/__tests__/App.spec.js`

**Interfaces:**
- Consumes: existing `deleteAnalyses(ids)` from `api.js` (already used by `LibraryPanel.deleteSelected`), existing `confirmDialog`/`notify` from `ui.js`.
- Produces: `LibraryCard` emits `"delete"`; `WorkbenchPanel` emits `"deleted"`; `App.vue` handles `"deleted"` by refreshing the sidebar and returning to the library screen.

**Context:** `DELETE /api/analyses/{id}` already exists (`web/app.py:457`) and `deleteAnalyses` in `api.js` already accepts an array of ids, but no UI surface calls it for a single record outside of entering batch mode first.

- [ ] **Step 1: Write the failing LibraryCard test**

Add to `frontend/src/components/__tests__/LibraryCard.spec.js`:
```js
it("delete button emits delete with the item id and does not emit open", async () => {
  const wrapper = mount(LibraryCard, { props: { item: baseItem } });
  await wrapper.find('button[title="删除"]').trigger("click");
  expect(wrapper.emitted("delete")).toEqual([["id-1"]]);
  expect(wrapper.emitted("open")).toBeUndefined();
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npm test -- LibraryCard`
Expected: FAIL — no delete button exists.

- [ ] **Step 3: Add the delete button to LibraryCard's action row**

In `frontend/src/components/LibraryCard.vue`, add `"delete"` to `defineEmits` (line 18):
```js
const emit = defineEmits(["open", "toggle-select", "filter-keyword", "delete"]);
```
Add a fourth button inside `.lib-card-actions` (after the "导出文本" button, around line 63):
```html
        <button class="lib-action-btn" title="删除" @click.stop="emit('delete', item.id)">
          <span class="material-symbols-outlined" style="font-size:16px;">delete</span>
        </button>
```

- [ ] **Step 4: Run test to verify it passes**

Run: `npm test -- LibraryCard`
Expected: PASS.

- [ ] **Step 5: Write the failing LibraryPanel test**

Add to `frontend/src/components/__tests__/LibraryPanel.spec.js`:
```js
it("deleting a single card confirms, calls deleteAnalyses with one id, and reloads", async () => {
  const wrapper = await mountWithItems([item("v1"), item("v2")]);
  listAnalyses.mockResolvedValue({ items: [item("v2")], total: 1 });
  await wrapper.findAllComponents(LibraryCard).at(0).vm.$emit("delete", "v1");
  await flushPromises();
  expect(confirmDialog).toHaveBeenCalled();
  expect(deleteAnalyses).toHaveBeenCalledWith(["v1"]);
  expect(libraryBridge.onLibraryChanged).toHaveBeenCalled();
});

it("does not delete when the confirm dialog is cancelled", async () => {
  confirmDialog.mockResolvedValueOnce(false);
  const wrapper = await mountWithItems([item("v1")]);
  await wrapper.findComponent(LibraryCard).vm.$emit("delete", "v1");
  await flushPromises();
  expect(deleteAnalyses).not.toHaveBeenCalled();
});
```

- [ ] **Step 6: Run test to verify it fails**

Run: `npm test -- LibraryPanel`
Expected: FAIL — `LibraryPanel` has no handler for the card's `delete` event.

- [ ] **Step 7: Add the handler and wire it in the template**

In `frontend/src/components/LibraryPanel.vue`, add a new function near `deleteSelected` (around line 112-131):
```js
async function deleteOne(id) {
  const confirmed = await confirmDialog({
    title: "删除记录",
    message: "将永久删除这条分析记录，此操作不可撤销。",
    okText: "删除",
  });
  if (!confirmed) return;
  try {
    await deleteAnalyses([id]);
    notify("删除成功", "success");
    await load();
    libraryBridge.onLibraryChanged?.();
  } catch (e) {
    reportError("Delete one failed:", e);
    notify("删除失败: " + e.message, "error");
  }
}
```
Add the listener to the `<LibraryCard>` tag:
```html
        @filter-keyword="query = $event"
        @delete="deleteOne(it.id)"
```

- [ ] **Step 8: Run test to verify it passes**

Run: `npm test -- LibraryPanel`
Expected: PASS.

- [ ] **Step 9: Write the failing WorkbenchPanel test**

Check `frontend/src/components/__tests__/WorkbenchPanel.spec.js` for how `videoId`/`data` props and `api.js`/`ui.js` mocks are set up, then add (adjust mock import paths to match the file's existing `vi.mock` calls):
```js
it("more-menu delete option confirms, deletes, and emits deleted", async () => {
  deleteAnalyses.mockResolvedValueOnce({});
  const wrapper = mount(WorkbenchPanel, { props: { videoId: "v1", data: sampleData } });
  await wrapper.find("#btn-wb-more").trigger("click");
  await wrapper.find("#btn-wb-delete").trigger("click");
  await flushPromises();
  expect(confirmDialog).toHaveBeenCalled();
  expect(deleteAnalyses).toHaveBeenCalledWith(["v1"]);
  expect(wrapper.emitted("deleted")).toHaveLength(1);
});
```

- [ ] **Step 10: Run test to verify it fails**

Run: `npm test -- WorkbenchPanel`
Expected: FAIL — no `#btn-wb-delete` button or `deleted` emit exists.

- [ ] **Step 11: Add the delete action to WorkbenchPanel's more-menu**

In `frontend/src/components/WorkbenchPanel.vue`, import `deleteAnalyses` and add `"deleted"` to the emits list (line 6, 14):
```js
import { syncAnalysis, getAnalysisConfig, deleteAnalyses } from "../lib/api.js";
import { notify, confirmDialog } from "../lib/ui.js";
```
```js
const emit = defineEmits(["open-chat", "open-rewrite", "refresh", "deleted"]);
```
Add a function near `onProofread` (around line 202-207):
```js
async function onDeleteRecord() {
  if (!props.videoId) return;
  moreMenuOpen.value = false;
  const confirmed = await confirmDialog({
    title: "删除记录",
    message: "将永久删除这条分析记录，此操作不可撤销。",
    okText: "删除",
  });
  if (!confirmed) return;
  try {
    await deleteAnalyses([props.videoId]);
    notify("删除成功", "success");
    emit("deleted");
  } catch (err) {
    notify("删除失败: " + err.message, "error");
  }
}
```
Add the menu item to the more-menu (after the "AI 字幕校对" button, around line 286):
```html
                  <div style="height: 1px; background: var(--line); margin: 4px 0;"></div>
                  <button type="button" id="btn-wb-delete" @click="onDeleteRecord"><span class="material-symbols-outlined mi-sm">delete</span>删除记录</button>
```

- [ ] **Step 12: Run test to verify it passes**

Run: `npm test -- WorkbenchPanel`
Expected: PASS.

- [ ] **Step 13: Wire `deleted` in App.vue to refresh the sidebar and leave the workbench**

In `frontend/src/App.vue`, add a handler near `onWorkbenchRefresh` (around line 94-96):
```js
function onWorkbenchDeleted() {
  libraryBridge.onLibraryChanged?.();
  showScreen("library");
}
```
Add the listener to the `<WorkbenchPanel>` tag (around line 236-243):
```html
            <WorkbenchPanel
              ref="workbenchPanelRef"
              :video-id="currentVideoId"
              :data="workbenchData"
              @open-chat="chatOpen = true"
              @open-rewrite="rewriteOpen = true"
              @refresh="onWorkbenchRefresh"
              @deleted="onWorkbenchDeleted"
            />
```
Add a test to `frontend/src/__tests__/App.spec.js` mirroring however that file already mounts `App` and stubs `WorkbenchPanel`/`libraryBridge`:
```js
it("navigates to the library screen and refreshes it when the workbench emits deleted", async () => {
  const wrapper = await mountAppOnWorkbench(); // use whatever existing helper reaches the workbench screen
  await wrapper.findComponent({ name: "WorkbenchPanel" }).vm.$emit("deleted");
  await flushPromises();
  expect(wrapper.vm.activeScreen).toBe("library");
});
```
If `App.spec.js` has no existing helper to reach the workbench screen, read the file first and adapt this test to whatever setup pattern it already uses for `viewDetail`/`showScreen`.

- [ ] **Step 14: Run test to verify it passes**

Run: `npm test -- App.spec`
Expected: PASS (adjust the test to the file's actual mounting helpers if Step 13's placeholder doesn't match).

- [ ] **Step 15: Commit**

```bash
git add frontend/src/components/LibraryCard.vue frontend/src/components/LibraryPanel.vue frontend/src/components/WorkbenchPanel.vue frontend/src/App.vue frontend/src/components/__tests__/LibraryCard.spec.js frontend/src/components/__tests__/LibraryPanel.spec.js frontend/src/components/__tests__/WorkbenchPanel.spec.js frontend/src/__tests__/App.spec.js
git commit -m "feat(library,workbench): add single-record delete without entering batch mode"
```

---

### Task 4: Build frontend and final verification

- [ ] **Step 1: Run full frontend test suite**

Run: `npm test`
Expected: All tests PASS.

- [ ] **Step 2: Rebuild committed frontend assets**

Run: `npm run build`

- [ ] **Step 3: Commit the build output**

```bash
git add web/static/
git commit -m "build: rebuild frontend assets for library UX improvements"
```

- [ ] **Step 4: Request code review**

Use the `superpowers:requesting-code-review` skill on the full diff before opening the PR. Note in the PR description that sort options were scoped out (would need backend changes to both the LIKE and FTS5 query paths in `web/library.py`) and are a suggested follow-up.
