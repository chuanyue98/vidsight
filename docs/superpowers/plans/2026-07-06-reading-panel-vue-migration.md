# Reading Panel Vue Migration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Extract the reading panel (transcript rendering, in-panel search, playback-sync highlighting, AI proofread) out of `frontend/src/legacy-app.js`'s imperative DOM code into a real Vue component (`ReadingPanel.vue`) with reactive state, bridged to the surrounding imperative code via one shared `reactive()` object and a small set of exposed methods.

**Architecture:** `App.vue` mounts `<ReadingPanel>` inside the existing `#wb-reading-col` wrapper (whose show/hide via `style.display` stays owned by `legacy-app.js`'s `switchWorkbenchTab`, untouched). Data flows in via `frontend/src/lib/readingBridge.js`, a `reactive()` object that `legacy-app.js` writes to and `App.vue`/`ReadingPanel` read from. Actions flow from outside Vue into the component via methods `App.vue` exposes with `defineExpose`, reached through `window.__vidsightApp` (set once in `main.js`). The reverse direction — the component asking the player to seek — goes through a `seekTo` function reference placed on the same bridge object, so there is exactly one shared interface object plus one window handle, not a spread of ad hoc globals.

**Tech Stack:** Vue 3 (`<script setup>`), Vite 6, Vitest + `@vue/test-utils` + `jsdom` (new — first frontend test setup in this repo).

## Global Constraints

- Do not rename existing CSS classes used by `frontend/src/style.css`: `.vs-paragraph`, `.vs-searchable-block`, `.vs-search-match`, `.vs-search-dim`, `.active`, `.line-active`, `.content`, `.time-anchor`, `.rline`. The new component's rendered markup must keep using these exact class names so existing styles keep applying with zero CSS changes.
- `#wb-reading-col`'s outer wrapper `<div>` (id, `class="vs-reading"`, inline `style="display:none"`) stays exactly as-is in `App.vue` — `legacy-app.js`'s `switchWorkbenchTab` keeps toggling its `style.display` directly. Only what's *inside* that wrapper changes.
- No Pinia. The bridge is a single plain `reactive()` object exported from `frontend/src/lib/readingBridge.js`.
- `legacy-app.js` stays a non-module side-effect script (no new `export` statements added to it) — anything it needs to hand off goes through `readingBridge` or `window.__vidsightApp`, and anything it needs to receive from the component comes back through `readingBridge.seekTo`.
- New devDependencies: `vitest`, `@vue/test-utils`, `jsdom`. New `package.json` script: `"test": "vitest run"`.

---

### Task 1: Vitest tooling setup

**Files:**
- Modify: `package.json`
- Create: `vitest.config.js`
- Create: `frontend/src/lib/__tests__/smoke.spec.js`

**Interfaces:**
- Produces: a working `npm run test` command that later tasks' test files rely on.

- [ ] **Step 1: Add devDependencies and test script to package.json**

Current `package.json`:

```json
{
  "scripts": {
    "dev": "vite --host 127.0.0.1",
    "build": "vite build",
    "postbuild": "node scripts/prune-static-assets.cjs",
    "preview": "vite preview --host 127.0.0.1"
  },
  "dependencies": {
    "@vitejs/plugin-vue": "^5.2.0",
    "vite": "^6.0.0",
    "vue": "^3.5.0"
  },
  "devDependencies": {
    "playwright": "^1.60.0"
  }
}
```

Replace with:

```json
{
  "scripts": {
    "dev": "vite --host 127.0.0.1",
    "build": "vite build",
    "postbuild": "node scripts/prune-static-assets.cjs",
    "preview": "vite preview --host 127.0.0.1",
    "test": "vitest run"
  },
  "dependencies": {
    "@vitejs/plugin-vue": "^5.2.0",
    "vite": "^6.0.0",
    "vue": "^3.5.0"
  },
  "devDependencies": {
    "playwright": "^1.60.0",
    "vitest": "^3.0.0",
    "@vue/test-utils": "^2.4.6",
    "jsdom": "^25.0.1"
  }
}
```

- [ ] **Step 2: Install dependencies**

Run: `npm install`
Expected: `package-lock.json` updated, `node_modules/vitest`, `node_modules/@vue/test-utils`, `node_modules/jsdom` present, exit code 0.

- [ ] **Step 3: Create vitest.config.js**

```javascript
import { defineConfig } from "vitest/config";
import vue from "@vitejs/plugin-vue";

export default defineConfig({
  plugins: [vue()],
  test: {
    environment: "jsdom",
    globals: false,
  },
});
```

- [ ] **Step 4: Write a smoke test**

Create `frontend/src/lib/__tests__/smoke.spec.js`:

```javascript
import { describe, it, expect } from "vitest";

describe("vitest toolchain", () => {
  it("runs a basic assertion", () => {
    expect(1 + 1).toBe(2);
  });

  it("has a DOM (jsdom environment)", () => {
    const div = document.createElement("div");
    div.textContent = "hello";
    document.body.appendChild(div);
    expect(document.body.textContent).toBe("hello");
  });
});
```

- [ ] **Step 5: Run the smoke test**

Run: `npm run test`
Expected: `Test Files 1 passed`, `Tests 2 passed`, exit code 0.

- [ ] **Step 6: Commit**

```bash
git add package.json package-lock.json vitest.config.js frontend/src/lib/__tests__/smoke.spec.js
git commit -m "test: add Vitest toolchain with a smoke test"
```

---

### Task 2: Extract notify/confirmDialog into lib/ui.js

**Files:**
- Create: `frontend/src/lib/ui.js`
- Modify: `frontend/src/legacy-app.js:1-26` (imports), `frontend/src/legacy-app.js:67-122` (remove moved functions)
- Test: `frontend/src/lib/__tests__/ui.spec.js`

**Interfaces:**
- Produces: `notify(msg, type = "info")`, `confirmDialog({ title, message, okText, danger }) => Promise<boolean>` — both operate on `#toast-root` / `#confirm-modal`/`#confirm-title`/`#confirm-message`/`#confirm-cancel`/`#confirm-ok` by id, exactly as before. `ReadingPanel.vue` (Task 7) imports both from this file.

- [ ] **Step 1: Write the failing test**

Create `frontend/src/lib/__tests__/ui.spec.js`:

```javascript
import { describe, it, expect, beforeEach } from "vitest";
import { notify, confirmDialog } from "../ui.js";

function mountConfirmModalDom() {
  document.body.innerHTML = `
    <div id="toast-root"></div>
    <div id="confirm-modal" class="hidden">
      <h2 id="confirm-title"></h2>
      <p id="confirm-message"></p>
      <button id="confirm-cancel"></button>
      <button id="confirm-ok"></button>
    </div>
  `;
}

describe("notify", () => {
  beforeEach(() => mountConfirmModalDom());

  it("appends a toast with the message text", () => {
    notify("hello world", "success");
    const toast = document.querySelector("#toast-root .vs-toast");
    expect(toast).not.toBeNull();
    expect(toast.textContent).toContain("hello world");
    expect(toast.className).toContain("success");
  });
});

describe("confirmDialog", () => {
  beforeEach(() => mountConfirmModalDom());

  it("resolves true when OK is clicked", async () => {
    const promise = confirmDialog({ title: "t", message: "m", okText: "go" });
    expect(document.getElementById("confirm-modal").classList.contains("hidden")).toBe(false);
    document.getElementById("confirm-ok").click();
    await expect(promise).resolves.toBe(true);
    expect(document.getElementById("confirm-modal").classList.contains("hidden")).toBe(true);
  });

  it("resolves false when Cancel is clicked", async () => {
    const promise = confirmDialog({});
    document.getElementById("confirm-cancel").click();
    await expect(promise).resolves.toBe(false);
  });
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npx vitest run frontend/src/lib/__tests__/ui.spec.js`
Expected: FAIL — `Cannot find module '../ui.js'` (file doesn't exist yet).

- [ ] **Step 3: Create lib/ui.js with the moved functions**

Create `frontend/src/lib/ui.js`. This is `notify`/`confirmDialog` moved verbatim from `legacy-app.js` lines 68-122, with `export` added and `escapeHtml`/`debugLog` imported:

```javascript
import { escapeHtml } from "./content.js";
import { debugLog } from "./debug.js";

const $ = (id) => document.getElementById(id);

export function notify(msg, type = "info") {
    debugLog(`[Notify] ${type}: ${msg}`);
    const root = $("toast-root");
    if (!root) return;
    const toast = document.createElement("div");
    const icon = type === "success" ? "check_circle" : type === "error" ? "error" : type === "warning" ? "warning" : "info";
    toast.className = `vs-toast ${type}`;
    toast.innerHTML = `
      <span class="material-symbols-outlined">${icon}</span>
      <div class="msg">${escapeHtml(msg)}</div>
      <button class="close" type="button" aria-label="关闭通知"><span class="material-symbols-outlined" style="font-size:16px;">close</span></button>
    `;
    const close = () => toast.remove();
    toast.querySelector(".close").onclick = close;
    root.appendChild(toast);
    setTimeout(close, type === "error" ? 7000 : 3600);
}

export function confirmDialog({ title = "确认操作", message = "此操作不可撤销。", okText = "确认", danger = true } = {}) {
    const modal = $("confirm-modal");
    if (!modal) return Promise.resolve(false);
    const titleEl = $("confirm-title");
    const msgEl = $("confirm-message");
    const cancelBtn = $("confirm-cancel");
    const okBtn = $("confirm-ok");
    if (titleEl) titleEl.textContent = title;
    if (msgEl) msgEl.textContent = message;
    if (okBtn) {
        okBtn.textContent = okText;
        okBtn.classList.toggle("danger", danger);
    }
    modal.classList.remove("hidden");

    return new Promise(resolve => {
        const finish = (value) => {
            modal.classList.add("hidden");
            cancelBtn?.removeEventListener("click", onCancel);
            okBtn?.removeEventListener("click", onOk);
            modal.removeEventListener("click", onBackdrop);
            document.removeEventListener("keydown", onKeydown);
            resolve(value);
        };
        const onCancel = () => finish(false);
        const onOk = () => finish(true);
        const onBackdrop = (e) => { if (e.target === modal) finish(false); };
        const onKeydown = (e) => {
            if (e.key === "Escape") finish(false);
        };
        cancelBtn?.addEventListener("click", onCancel);
        okBtn?.addEventListener("click", onOk);
        modal.addEventListener("click", onBackdrop);
        document.addEventListener("keydown", onKeydown);
        okBtn?.focus();
    });
}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `npx vitest run frontend/src/lib/__tests__/ui.spec.js`
Expected: `Test Files 1 passed`, `Tests 3 passed`.

- [ ] **Step 5: Update legacy-app.js to import from lib/ui.js and remove the local definitions**

In `frontend/src/legacy-app.js`, find:

```javascript
import { debugLog, debugWarn, reportError } from "./lib/debug.js";
```

Replace with:

```javascript
import { debugLog, debugWarn, reportError } from "./lib/debug.js";
import { notify, confirmDialog } from "./lib/ui.js";
```

Then find and delete this entire block (the local `notify`/`confirmDialog` definitions, now redundant):

```javascript
// --- UI Feedback ---
function notify(msg, type = "info") {
    debugLog(`[Notify] ${type}: ${msg}`);
    const root = $("toast-root");
    if (!root) return;
    const toast = document.createElement("div");
    const icon = type === "success" ? "check_circle" : type === "error" ? "error" : type === "warning" ? "warning" : "info";
    toast.className = `vs-toast ${type}`;
    toast.innerHTML = `
      <span class="material-symbols-outlined">${icon}</span>
      <div class="msg">${escapeHtml(msg)}</div>
      <button class="close" type="button" aria-label="关闭通知"><span class="material-symbols-outlined" style="font-size:16px;">close</span></button>
    `;
    const close = () => toast.remove();
    toast.querySelector(".close").onclick = close;
    root.appendChild(toast);
    setTimeout(close, type === "error" ? 7000 : 3600);
}

function confirmDialog({ title = "确认操作", message = "此操作不可撤销。", okText = "确认", danger = true } = {}) {
    const modal = $("confirm-modal");
    if (!modal) return Promise.resolve(false);
    const titleEl = $("confirm-title");
    const msgEl = $("confirm-message");
    const cancelBtn = $("confirm-cancel");
    const okBtn = $("confirm-ok");
    if (titleEl) titleEl.textContent = title;
    if (msgEl) msgEl.textContent = message;
    if (okBtn) {
        okBtn.textContent = okText;
        okBtn.classList.toggle("danger", danger);
    }
    modal.classList.remove("hidden");

    return new Promise(resolve => {
        const finish = (value) => {
            modal.classList.add("hidden");
            cancelBtn?.removeEventListener("click", onCancel);
            okBtn?.removeEventListener("click", onOk);
            modal.removeEventListener("click", onBackdrop);
            document.removeEventListener("keydown", onKeydown);
            resolve(value);
        };
        const onCancel = () => finish(false);
        const onOk = () => finish(true);
        const onBackdrop = (e) => { if (e.target === modal) finish(false); };
        const onKeydown = (e) => {
            if (e.key === "Escape") finish(false);
        };
        cancelBtn?.addEventListener("click", onCancel);
        okBtn?.addEventListener("click", onOk);
        modal.addEventListener("click", onBackdrop);
        document.addEventListener("keydown", onKeydown);
        okBtn?.focus();
    });
}
```

- [ ] **Step 6: Verify no other references break**

Run: `node -c frontend/src/legacy-app.js`
Expected: no output (valid syntax).

Run: `npx vitest run`
Expected: all existing tests (smoke + ui) still pass — `notify`/`confirmDialog` are called from many places in `legacy-app.js` via the same names, now resolved via the new import instead of a local function declaration, so no call site needs to change.

- [ ] **Step 7: Commit**

```bash
git add frontend/src/lib/ui.js frontend/src/lib/__tests__/ui.spec.js frontend/src/legacy-app.js
git commit -m "refactor: extract notify/confirmDialog into lib/ui.js"
```

---

### Task 3: Create readingBridge.js

**Files:**
- Create: `frontend/src/lib/readingBridge.js`
- Test: `frontend/src/lib/__tests__/readingBridge.spec.js`

**Interfaces:**
- Produces: `export const readingBridge = reactive({ transcript: null, videoId: null, activeTab: "summary", seekTo: null })`. `App.vue` (Task 8) reads `transcript`/`activeTab` as props into `ReadingPanel`; `legacy-app.js` (Task 9) writes `transcript`/`videoId`/`activeTab`/`seekTo`; `ReadingPanel.vue` (Task 4) calls `readingBridge.seekTo?.(seconds)`.

- [ ] **Step 1: Write the failing test**

Create `frontend/src/lib/__tests__/readingBridge.spec.js`:

```javascript
import { describe, it, expect } from "vitest";
import { watchEffect } from "vue";
import { readingBridge } from "../readingBridge.js";

describe("readingBridge", () => {
  it("has the expected initial shape", () => {
    expect(readingBridge.transcript).toBeNull();
    expect(readingBridge.videoId).toBeNull();
    expect(readingBridge.activeTab).toBe("summary");
    expect(readingBridge.seekTo).toBeNull();
  });

  it("is reactive: mutating a field triggers watchers", () => {
    let seen = null;
    watchEffect(() => { seen = readingBridge.videoId; });
    expect(seen).toBeNull();
    readingBridge.videoId = "abc123";
    expect(seen).toBe("abc123");
  });
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npx vitest run frontend/src/lib/__tests__/readingBridge.spec.js`
Expected: FAIL — `Cannot find module '../readingBridge.js'`.

- [ ] **Step 3: Create lib/readingBridge.js**

```javascript
import { reactive } from "vue";

export const readingBridge = reactive({
  transcript: null,
  videoId: null,
  activeTab: "summary",
  seekTo: null,
});
```

- [ ] **Step 4: Run test to verify it passes**

Run: `npx vitest run frontend/src/lib/__tests__/readingBridge.spec.js`
Expected: `Test Files 1 passed`, `Tests 2 passed`.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/lib/readingBridge.js frontend/src/lib/__tests__/readingBridge.spec.js
git commit -m "feat: add readingBridge reactive store"
```

---

### Task 4: ReadingPanel.vue — transcript parsing and rendering

**Files:**
- Create: `frontend/src/components/ReadingPanel.vue`
- Test: `frontend/src/components/__tests__/ReadingPanel.spec.js`

**Interfaces:**
- Consumes: `readingBridge.seekTo` (from Task 3).
- Produces: `ReadingPanel` component with prop `transcript: Object | null`. Internal parsed state (`paragraphs`, `blocks`) that Tasks 5 and 6 add search/highlight behavior on top of. Emits nothing yet (click-to-seek calls `readingBridge.seekTo` directly, per the Global Constraints bridge design).

- [ ] **Step 1: Write the failing test**

Create `frontend/src/components/__tests__/ReadingPanel.spec.js`:

```javascript
import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount } from "@vue/test-utils";
import ReadingPanel from "../ReadingPanel.vue";
import { readingBridge } from "../../lib/readingBridge.js";

const linesTranscript = {
  lines: Array.from({ length: 7 }, (_, i) => ({ start: i * 2, text: `句子${i}` })),
};

const blocksTranscript = {
  blocks: [
    { type: "heading", level: 2, text: "标题" },
    { type: "text", text: "第一段" },
    { type: "image", src: "a.jpg" },
    { type: "text", text: "第二段" },
  ],
};

beforeEach(() => {
  readingBridge.seekTo = null;
  // jsdom doesn't implement scrollIntoView; mock it globally (not just in the
  // one test that asserts on it) so every playback-sync test that triggers a
  // paragraph transition doesn't throw an unhandled rejection from inside the
  // component's own `nextTick(() => el?.scrollIntoView(...))` callback.
  Element.prototype.scrollIntoView = vi.fn();
});

describe("ReadingPanel transcript parsing", () => {
  it("shows a placeholder when transcript is null", () => {
    const wrapper = mount(ReadingPanel, { props: { transcript: null } });
    expect(wrapper.text()).toContain("无转写数据");
  });

  it("groups lines transcripts into paragraphs of up to 5 lines", () => {
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript } });
    const paragraphs = wrapper.findAll(".vs-paragraph");
    // 7 lines -> [5, 2]
    expect(paragraphs).toHaveLength(2);
    expect(paragraphs[0].findAll(".rline")).toHaveLength(5);
    expect(paragraphs[1].findAll(".rline")).toHaveLength(2);
  });

  it("renders blocks transcripts as searchable text nodes plus a carousel for images", () => {
    const wrapper = mount(ReadingPanel, { props: { transcript: blocksTranscript } });
    // The original renderReadingMode applied `vs-searchable-block` to both
    // headings and paragraphs (see legacy-app.js pre-migration), so headings
    // are searchable too — 3 matches total (1 heading + 2 paragraphs).
    const searchableBlocks = wrapper.findAll(".vs-searchable-block");
    expect(searchableBlocks).toHaveLength(3);
    expect(wrapper.find("h2.vs-searchable-block").text()).toBe("标题");
    const paragraphs = wrapper.findAll("p.vs-searchable-block");
    expect(paragraphs).toHaveLength(2);
    expect(paragraphs[0].text()).toBe("第一段");
    expect(paragraphs[1].text()).toBe("第二段");
  });

  it("calls readingBridge.seekTo when a time-anchor is clicked", async () => {
    const seekTo = vi.fn();
    readingBridge.seekTo = seekTo;
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript } });
    await wrapper.find(".vs-paragraph .time-anchor").trigger("click");
    expect(seekTo).toHaveBeenCalledWith(0);
  });

  it("calls readingBridge.seekTo when a line span is clicked", async () => {
    const seekTo = vi.fn();
    readingBridge.seekTo = seekTo;
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript } });
    const secondLine = wrapper.findAll(".rline")[1];
    await secondLine.trigger("click");
    expect(seekTo).toHaveBeenCalledWith(2);
  });
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npx vitest run frontend/src/components/__tests__/ReadingPanel.spec.js`
Expected: FAIL — `Cannot find module '../ReadingPanel.vue'`.

- [ ] **Step 3: Create components/ReadingPanel.vue (parsing/rendering only, no search/playback/proofread yet)**

```vue
<script setup>
import { computed } from "vue";
import { escapeHtml, formatDuration } from "../lib/content.js";
import { readingBridge } from "../lib/readingBridge.js";

const props = defineProps({
  transcript: {
    type: Object,
    default: null,
  },
});

const blocks = computed(() => props.transcript?.blocks || []);

// Groups consecutive "image" blocks into one carousel entry so the template
// stays a flat v-for instead of a manual imperative DOM loop.
const renderableBlocks = computed(() => {
  const out = [];
  const list = blocks.value;
  for (let i = 0; i < list.length; i++) {
    const b = list[i];
    if (!b || !b.type) continue;
    if (b.type === "image") {
      const srcs = [];
      while (i < list.length && list[i] && list[i].type === "image") {
        if (list[i].src) srcs.push(list[i].src);
        i++;
      }
      i--;
      if (srcs.length > 0) out.push({ kind: "carousel", srcs });
      continue;
    }
    out.push({ kind: "text", type: b.type, level: b.level, text: b.text });
  }
  return out;
});

const lines = computed(() => props.transcript?.lines || []);

// Groups lines into paragraphs of up to 5, same as the previous imperative
// renderReadingMode grouping.
const paragraphs = computed(() => {
  const out = [];
  let current = [];
  lines.value.forEach((line, i) => {
    current.push(line);
    if (current.length >= 5 || i === lines.value.length - 1) {
      out.push(current);
      current = [];
    }
  });
  return out;
});

const hasBlocks = computed(() => blocks.value.length > 0);
const hasLines = computed(() => !hasBlocks.value && lines.value.length > 0);

function seek(seconds) {
  readingBridge.seekTo?.(seconds);
}
</script>

<template>
  <div>
    <template v-if="hasBlocks">
      <template v-for="(item, i) in renderableBlocks" :key="i">
        <div v-if="item.kind === 'carousel'" class="vs-image-carousel">
          <img v-for="(src, j) in item.srcs" :key="j" :src="src" loading="lazy" referrerpolicy="no-referrer" />
        </div>
        <component
          v-else
          :is="item.type === 'heading' ? ('h' + Math.min(Math.max(item.level || 2, 1), 4)) : 'p'"
          class="vs-searchable-block"
          :style="item.type === 'heading'
            ? 'font-weight:600; color:var(--fg); margin:20px 0 8px; line-height:1.4;'
            : 'color:var(--fg-2); line-height:1.8; margin:0 0 14px;'"
        >{{ item.text }}</component>
      </template>
    </template>

    <div v-else-if="hasLines">
      <div v-for="(para, pi) in paragraphs" :key="pi" class="vs-paragraph">
        <div class="time-anchor" :data-time="para[0].start" @click="seek(para[0].start)">
          <span class="material-symbols-outlined" style="font-size:14px;">play_circle</span>
          {{ formatDuration(Math.floor(para[0].start)) }}
        </div>
        <div class="content">
          <span
            v-for="(l, li) in para"
            :key="li"
            class="rline"
            :data-start="typeof l.start === 'number' ? l.start : 0"
            :title="`跳转到 ${formatDuration(Math.floor(typeof l.start === 'number' ? l.start : 0))}`"
            @click="seek(typeof l.start === 'number' ? l.start : 0)"
          >{{ l.text }}</span>
        </div>
      </div>
    </div>

    <div v-else style="padding:40px; text-align:center; color:var(--fg-muted);">无转写数据</div>
  </div>
</template>
```

Note: `escapeHtml` is imported but unused in this initial version because Vue's `{{ }}` interpolation already escapes text — it's kept imported here only if a later task needs it; if a lint step flags the unused import, remove it (it is not required by this task's tests).

- [ ] **Step 4: Run test to verify it passes**

Run: `npx vitest run frontend/src/components/__tests__/ReadingPanel.spec.js`
Expected: `Test Files 1 passed`, `Tests 5 passed`.

If the unused `escapeHtml` import causes a Vite/Vitest warning (not a failure), remove that import from the `<script setup>` block.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/ReadingPanel.vue frontend/src/components/__tests__/ReadingPanel.spec.js
git commit -m "feat: add ReadingPanel component with transcript parsing"
```

---

### Task 5: ReadingPanel.vue — search

**Files:**
- Modify: `frontend/src/components/ReadingPanel.vue`
- Modify: `frontend/src/components/__tests__/ReadingPanel.spec.js`

**Interfaces:**
- Produces: internal `searchQuery` ref bound to a new `<input>` in the template; each `.vs-paragraph`/`.vs-searchable-block` element gets `vs-search-match`/`vs-search-dim` classes applied per the existing `style.css` rules (`:not(.active)` already excludes the currently-playing paragraph from dimming — Task 6 adds the `.active` class itself).

- [ ] **Step 1: Write the failing tests**

Add to `frontend/src/components/__tests__/ReadingPanel.spec.js` (append a new `describe` block, keep the existing ones and imports):

```javascript
import { vi } from "vitest";

describe("ReadingPanel search", () => {
  it("debounces input and marks matching/non-matching paragraphs", async () => {
    vi.useFakeTimers();
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript } });
    const input = wrapper.find("input.vs-reading-search-input");
    await input.setValue("句子1");
    // Not yet applied: debounced.
    expect(wrapper.findAll(".vs-search-match")).toHaveLength(0);
    vi.advanceTimersByTime(200);
    await wrapper.vm.$nextTick();
    const matched = wrapper.findAll(".vs-search-match");
    const dimmed = wrapper.findAll(".vs-search-dim");
    expect(matched.length).toBeGreaterThan(0);
    expect(dimmed.length).toBeGreaterThan(0);
    vi.useRealTimers();
  });

  it("clears match/dim classes when the query is emptied", async () => {
    vi.useFakeTimers();
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript } });
    const input = wrapper.find("input.vs-reading-search-input");
    await input.setValue("句子1");
    vi.advanceTimersByTime(200);
    await wrapper.vm.$nextTick();
    await input.setValue("");
    vi.advanceTimersByTime(200);
    await wrapper.vm.$nextTick();
    expect(wrapper.findAll(".vs-search-match")).toHaveLength(0);
    expect(wrapper.findAll(".vs-search-dim")).toHaveLength(0);
    vi.useRealTimers();
  });

  it("matches blocks-based (document) transcripts too", async () => {
    vi.useFakeTimers();
    const wrapper = mount(ReadingPanel, { props: { transcript: blocksTranscript } });
    const input = wrapper.find("input.vs-reading-search-input");
    await input.setValue("第一段");
    vi.advanceTimersByTime(200);
    await wrapper.vm.$nextTick();
    // Select by tag, not raw findAll index — the heading also carries
    // .vs-searchable-block (see Task 4), so index 0 would be the heading.
    const paragraphs = wrapper.findAll("p.vs-searchable-block");
    expect(paragraphs[0].classes()).toContain("vs-search-match");
    expect(paragraphs[1].classes()).toContain("vs-search-dim");
    vi.useRealTimers();
  });
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npx vitest run frontend/src/components/__tests__/ReadingPanel.spec.js`
Expected: FAIL — no `input.vs-reading-search-input` found in the rendered output.

- [ ] **Step 3: Add search to ReadingPanel.vue**

In the `<script setup>` block, add (after the existing imports/props):

```javascript
import { ref } from "vue";

const searchQuery = ref("");
const debouncedQuery = ref("");
let searchDebounceHandle = null;

function onSearchInput() {
  clearTimeout(searchDebounceHandle);
  searchDebounceHandle = setTimeout(() => {
    debouncedQuery.value = searchQuery.value.trim().toLowerCase();
  }, 150);
}

function searchClass(text) {
  const q = debouncedQuery.value;
  if (!q) return {};
  const matches = text.toLowerCase().includes(q);
  return { "vs-search-match": matches, "vs-search-dim": !matches };
}
```

Update the template: add the search input above the transcript body, and apply `searchClass(...)` to each paragraph/block. Replace the outer `<div>` wrapper's contents — find:

```html
<template>
  <div>
    <template v-if="hasBlocks">
```

Replace with:

```html
<template>
  <div>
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
    </div>
    <template v-if="hasBlocks">
```

Find the block-rendering `<component>`:

```html
        <component
          v-else
          :is="item.type === 'heading' ? ('h' + Math.min(Math.max(item.level || 2, 1), 4)) : 'p'"
          class="vs-searchable-block"
          :style="item.type === 'heading'
            ? 'font-weight:600; color:var(--fg); margin:20px 0 8px; line-height:1.4;'
            : 'color:var(--fg-2); line-height:1.8; margin:0 0 14px;'"
        >{{ item.text }}</component>
```

Replace with:

```html
        <component
          v-else
          :is="item.type === 'heading' ? ('h' + Math.min(Math.max(item.level || 2, 1), 4)) : 'p'"
          class="vs-searchable-block"
          :class="searchClass(item.text)"
          :style="item.type === 'heading'
            ? 'font-weight:600; color:var(--fg); margin:20px 0 8px; line-height:1.4;'
            : 'color:var(--fg-2); line-height:1.8; margin:0 0 14px;'"
        >{{ item.text }}</component>
```

Find the paragraph `<div>`:

```html
      <div v-for="(para, pi) in paragraphs" :key="pi" class="vs-paragraph">
```

Replace with (paragraph search match is based on the joined text of all its lines):

```html
      <div
        v-for="(para, pi) in paragraphs"
        :key="pi"
        class="vs-paragraph"
        :class="searchClass(para.map(l => l.text).join(' '))"
      >
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `npx vitest run frontend/src/components/__tests__/ReadingPanel.spec.js`
Expected: `Test Files 1 passed`, all tests pass (8 total: 5 from Task 4 + 3 new).

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/ReadingPanel.vue frontend/src/components/__tests__/ReadingPanel.spec.js
git commit -m "feat: add debounced search to ReadingPanel"
```

---

### Task 6: ReadingPanel.vue — playback sync

**Files:**
- Modify: `frontend/src/components/ReadingPanel.vue`
- Modify: `frontend/src/components/__tests__/ReadingPanel.spec.js`

**Interfaces:**
- Consumes: new prop `activeTab: String` (from `readingBridge.activeTab`, wired in Task 8).
- Produces: exposed method `updatePlaybackTime(currentTime: number)` (called by `legacy-app.js` via `window.__vidsightApp.updatePlaybackTime`, wired in Task 9). Adds the `.active` class to the current paragraph and `.line-active` to the current line span, using the same incremental-scan algorithm as the old `updateProgress`. Auto-scroll checkbox becomes internal state (`autoScrollEnabled` ref) rendered in this component's own template.

- [ ] **Step 1: Write the failing tests**

Append to `frontend/src/components/__tests__/ReadingPanel.spec.js`:

```javascript
describe("ReadingPanel playback sync", () => {
  it("highlights the paragraph and line containing the current time", async () => {
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript, activeTab: "reading" } });
    wrapper.vm.updatePlaybackTime(5);
    await wrapper.vm.$nextTick();
    const activeParas = wrapper.findAll(".vs-paragraph.active");
    expect(activeParas).toHaveLength(1);
    // start times are 0,2,4,6,8,10,12 grouped [0,2,4,6,8],[10,12] -> t=5 is within first paragraph
    expect(activeParas[0].findAll(".rline")[0].classes()).not.toContain("line-active");
    const activeLine = wrapper.find(".rline.line-active");
    expect(activeLine.text()).toBe("句子2"); // start=4 is the active line at t=5
  });

  it("updates highlight correctly on backward seek", async () => {
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript, activeTab: "reading" } });
    wrapper.vm.updatePlaybackTime(11);
    await wrapper.vm.$nextTick();
    wrapper.vm.updatePlaybackTime(1);
    await wrapper.vm.$nextTick();
    const activeLine = wrapper.find(".rline.line-active");
    expect(activeLine.text()).toBe("句子0");
  });

  it("only auto-scrolls when activeTab is reading/subs and autoScroll is enabled", async () => {
    // Element.prototype.scrollIntoView is already mocked in the top-level
    // beforeEach; reference it directly instead of reassigning.
    const scrollIntoView = Element.prototype.scrollIntoView;

    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript, activeTab: "summary" } });
    wrapper.vm.updatePlaybackTime(5);
    await wrapper.vm.$nextTick();
    expect(scrollIntoView).not.toHaveBeenCalled();

    await wrapper.setProps({ activeTab: "reading" });
    // linesTranscript groups into paragraph 0 (starts 0,2,4,6,8) and paragraph 1
    // (starts 10,12); t=9 is still within paragraph 0 (no transition, so no
    // scroll — matches the original app's "only scroll when the active
    // paragraph actually changes" behavior). Use t=11 to actually cross into
    // paragraph 1.
    wrapper.vm.updatePlaybackTime(11);
    await wrapper.vm.$nextTick();
    expect(scrollIntoView).toHaveBeenCalled();
  });

  it("regression: a search-dimmed paragraph that is also the active (currently playing) one keeps both classes, deferring the visual suppression to the existing CSS :not(.active) rule rather than JS", async () => {
    vi.useFakeTimers();
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript, activeTab: "reading" } });
    // t=5 falls in paragraph 0 (lines starting 0,2,4,6,8); query "句子6" only matches paragraph 1.
    wrapper.vm.updatePlaybackTime(5);
    await wrapper.vm.$nextTick();
    await wrapper.find("input.vs-reading-search-input").setValue("句子6");
    vi.advanceTimersByTime(200);
    await wrapper.vm.$nextTick();

    const paragraphs = wrapper.findAll(".vs-paragraph");
    expect(paragraphs[0].classes()).toContain("active");
    expect(paragraphs[0].classes()).toContain("vs-search-dim");
    // The component does not special-case this combination in JS; style.css's
    // `.vs-paragraph.vs-search-dim:not(.active)` rule is what keeps it visible.
    vi.useRealTimers();
  });

  it("clears stale paragraph refs when the transcript shrinks to fewer paragraphs", async () => {
    const scrollIntoView = Element.prototype.scrollIntoView;
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript, activeTab: "reading" } });
    wrapper.vm.updatePlaybackTime(11); // activates paragraph 1 (of 2: [0,2,4,6,8] / [10,12])
    await wrapper.vm.$nextTick();
    expect(wrapper.findAll(".vs-paragraph.active")).toHaveLength(1);

    // Shrink to a transcript with only 1 paragraph (3 lines, all under 5).
    const shorterTranscript = { lines: linesTranscript.lines.slice(0, 3) };
    await wrapper.setProps({ transcript: shorterTranscript });
    await wrapper.vm.$nextTick();

    scrollIntoView.mockClear();
    wrapper.vm.updatePlaybackTime(0); // activates the only remaining paragraph (index 0)
    await wrapper.vm.$nextTick();
    // If paragraphRefs still held a stale reference to the old paragraph-1
    // element (removed from the DOM by the shrink), scrollIntoView would
    // either not be called or would scroll a detached node — this asserts
    // it was called (so the ref pointed at a real, current element) and
    // that exactly one paragraph is active in the now-shorter list.
    expect(scrollIntoView).toHaveBeenCalled();
    expect(wrapper.findAll(".vs-paragraph.active")).toHaveLength(1);
  });
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npx vitest run frontend/src/components/__tests__/ReadingPanel.spec.js`
Expected: FAIL — `wrapper.vm.updatePlaybackTime is not a function`.

- [ ] **Step 3: Add playback sync to ReadingPanel.vue**

Add `activeTab` prop — find:

```javascript
const props = defineProps({
  transcript: {
    type: Object,
    default: null,
  },
});
```

Replace with:

```javascript
const props = defineProps({
  transcript: {
    type: Object,
    default: null,
  },
  activeTab: {
    type: String,
    default: "",
  },
});
```

Add playback-sync state and the exposed method. Add after the `paragraphs` computed and before `const hasBlocks = ...`:

**Note on DOM lookup:** an earlier draft of this plan used `document.querySelectorAll(".vs-paragraph")[index]` to find the scroll target. That fails under `@vue/test-utils`' default `mount()`, which renders into a detached container not attached to `document` — so a global `document.querySelectorAll` can never find the rendered elements in tests (this was verified experimentally: reverting to `document.querySelectorAll` reintroduces the exact test failure that motivated switching away from it). Use a Vue template-ref array instead, which captures element references directly from the render regardless of DOM attachment. Clear the array whenever `paragraphs` changes so it doesn't accumulate stale references from a previous transcript with more paragraphs.

```javascript
const activeParaIndex = ref(-1);
const activeLineIndex = ref(-1);
const autoScrollEnabled = ref(true);
const paragraphRefs = [];
let lastActiveLineIndex = -1;

// Flat list of every line across all paragraphs, in order, mirroring the
// previous `readingLines` cache, needed for the incremental scan below.
const flatLines = computed(() => paragraphs.value.flat());

// Reset collected refs and the line-scan cursor whenever the paragraph list
// changes shape, so a transcript with fewer paragraphs/lines than the
// previous one doesn't leave stale trailing ref entries pointing at detached
// elements, and doesn't leave `lastActiveLineIndex` pointing past the end of
// the new (shorter) `flatLines` array on the next `updatePlaybackTime` call.
watch(paragraphs, () => {
  paragraphRefs.length = 0;
  lastActiveLineIndex = -1;
});

function updatePlaybackTime(currentTime) {
  if (paragraphs.value.length === 0) return;

  let newActiveParaIndex = -1;
  for (let i = 0; i < paragraphs.value.length; i++) {
    if (currentTime >= paragraphs.value[i][0].start) {
      newActiveParaIndex = i;
    } else {
      break;
    }
  }
  if (newActiveParaIndex !== activeParaIndex.value) {
    activeParaIndex.value = newActiveParaIndex;
    if (autoScrollEnabled.value && (props.activeTab === "reading" || props.activeTab === "subs") && newActiveParaIndex >= 0) {
      nextTick(() => {
        const el = paragraphRefs[newActiveParaIndex];
        el?.scrollIntoView({ behavior: "smooth", block: "center" });
      });
    }
  }

  const lines = flatLines.value;
  if (lines.length > 0) {
    let idx = lastActiveLineIndex;
    while (idx + 1 < lines.length && currentTime >= lines[idx + 1].start) idx++;
    while (idx >= 0 && currentTime < lines[idx].start) idx--;
    lastActiveLineIndex = idx;
    activeLineIndex.value = idx;
  }
}

defineExpose({ updatePlaybackTime });
```

Add the `nextTick` import — find:

```javascript
import { computed, ref } from "vue";
```

(this import statement was introduced piecemeal across Tasks 4-5; consolidate it to:)

```javascript
import { computed, ref, nextTick, watch } from "vue";
```

Wire `activeParaIndex`/`activeLineIndex` into the template and add the auto-scroll checkbox. Find:

```html
    <div v-else-if="hasLines">
      <div
        v-for="(para, pi) in paragraphs"
        :key="pi"
        class="vs-paragraph"
        :class="searchClass(para.map(l => l.text).join(' '))"
      >
        <div class="time-anchor" :data-time="para[0].start" @click="seek(para[0].start)">
          <span class="material-symbols-outlined" style="font-size:14px;">play_circle</span>
          {{ formatDuration(Math.floor(para[0].start)) }}
        </div>
        <div class="content">
          <span
            v-for="(l, li) in para"
            :key="li"
            class="rline"
            :data-start="typeof l.start === 'number' ? l.start : 0"
            :title="`跳转到 ${formatDuration(Math.floor(typeof l.start === 'number' ? l.start : 0))}`"
            @click="seek(typeof l.start === 'number' ? l.start : 0)"
          >{{ l.text }}</span>
        </div>
      </div>
    </div>
```

Replace with (adds `active` class per paragraph, `line-active` per line via a running global line counter, and the auto-scroll checkbox above the list):

```html
    <div v-else-if="hasLines">
      <label style="display: flex; align-items: center; gap: 8px; cursor: pointer; user-select: none; margin-bottom: 12px;">
        <input type="checkbox" v-model="autoScrollEnabled" style="accent-color: var(--accent);" />
        <span class="vs-mono" style="font-size: 11px; color: var(--fg-muted);">自动跟进播放进度</span>
      </label>
      <div
        v-for="(para, pi) in paragraphs"
        :key="pi"
        :ref="el => { if (el) paragraphRefs[pi] = el; }"
        class="vs-paragraph"
        :class="{ ...searchClass(para.map(l => l.text).join(' ')), active: pi === activeParaIndex }"
      >
        <div class="time-anchor" :data-time="para[0].start" @click="seek(para[0].start)">
          <span class="material-symbols-outlined" style="font-size:14px;">play_circle</span>
          {{ formatDuration(Math.floor(para[0].start)) }}
        </div>
        <div class="content">
          <span
            v-for="(l, li) in para"
            :key="li"
            class="rline"
            :class="{ 'line-active': flatLines.indexOf(l) === activeLineIndex }"
            :data-start="typeof l.start === 'number' ? l.start : 0"
            :title="`跳转到 ${formatDuration(Math.floor(typeof l.start === 'number' ? l.start : 0))}`"
            @click="seek(typeof l.start === 'number' ? l.start : 0)"
          >{{ l.text }}</span>
        </div>
      </div>
    </div>
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `npx vitest run frontend/src/components/__tests__/ReadingPanel.spec.js`
Expected: `Test Files 1 passed`, all tests pass (13 total).

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/ReadingPanel.vue frontend/src/components/__tests__/ReadingPanel.spec.js
git commit -m "feat: add playback-sync highlighting to ReadingPanel"
```

---

### Task 7: ReadingPanel.vue — AI proofread state machine

**Files:**
- Modify: `frontend/src/components/ReadingPanel.vue`
- Modify: `frontend/src/components/__tests__/ReadingPanel.spec.js`

**Interfaces:**
- Consumes: `readingBridge.videoId`, `notify`/`confirmDialog` from `frontend/src/lib/ui.js` (Task 2), `proofreadSubtitles` from `frontend/src/lib/api.js` (already exists, unchanged).
- Produces: exposed `requestProofread()` (async), exposed reactive getters `isProofreading`, `proofreadingVideoId` (read by `App.vue`'s `defineExpose` in Task 8). Renders the loading overlay via `<Teleport to="body">` so it stays visible regardless of which workbench tab is active — the Vue-idiomatic replacement for the `document.body.appendChild`/`.remove()` dance fixed earlier this session.

- [ ] **Step 1: Write the failing tests**

Append to `frontend/src/components/__tests__/ReadingPanel.spec.js`, and add a `vi.mock` for the two modules this task's code will call:

At the top of the file (with the other imports), add:

```javascript
vi.mock("../../lib/ui.js", () => ({
  notify: vi.fn(),
  confirmDialog: vi.fn(() => Promise.resolve(true)),
}));
vi.mock("../../lib/api.js", () => ({
  proofreadSubtitles: vi.fn(() => Promise.resolve({ status: "ok" })),
}));
```

Then append:

```javascript
import { confirmDialog } from "../../lib/ui.js";
import { proofreadSubtitles } from "../../lib/api.js";

describe("ReadingPanel proofread", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    confirmDialog.mockResolvedValue(true);
    proofreadSubtitles.mockResolvedValue({ status: "ok" });
    readingBridge.videoId = "vid-1";
  });

  it("shows the overlay (teleported to body) while proofreading and hides it after", async () => {
    let resolveProofread;
    proofreadSubtitles.mockReturnValue(new Promise((r) => { resolveProofread = r; }));
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript }, attachTo: document.body });

    const promise = wrapper.vm.requestProofread();
    await wrapper.vm.$nextTick();
    expect(wrapper.vm.isProofreading).toBe(true);
    expect(document.getElementById("proofread-loading-overlay")).not.toBeNull();

    resolveProofread({ status: "ok" });
    await promise;
    await wrapper.vm.$nextTick();
    expect(wrapper.vm.isProofreading).toBe(false);
    expect(document.getElementById("proofread-loading-overlay")).toBeNull();

    wrapper.unmount();
  });

  it("rejects a concurrent requestProofread call while one is in flight", async () => {
    let resolveProofread;
    proofreadSubtitles.mockReturnValue(new Promise((r) => { resolveProofread = r; }));
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript }, attachTo: document.body });

    const first = wrapper.vm.requestProofread();
    await wrapper.vm.$nextTick();
    await wrapper.vm.requestProofread(); // should no-op immediately
    expect(proofreadSubtitles).toHaveBeenCalledTimes(1);

    resolveProofread({ status: "ok" });
    await first;
    wrapper.unmount();
  });

  it("does not call the API if the user cancels the confirm dialog", async () => {
    confirmDialog.mockResolvedValue(false);
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript } });
    await wrapper.vm.requestProofread();
    expect(proofreadSubtitles).not.toHaveBeenCalled();
    expect(wrapper.vm.isProofreading).toBe(false);
  });

  it("resets isProofreading after a failed proofread", async () => {
    proofreadSubtitles.mockResolvedValue({ status: "error" });
    const wrapper = mount(ReadingPanel, { props: { transcript: linesTranscript } });
    await wrapper.vm.requestProofread();
    expect(wrapper.vm.isProofreading).toBe(false);
  });
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npx vitest run frontend/src/components/__tests__/ReadingPanel.spec.js`
Expected: FAIL — `wrapper.vm.requestProofread is not a function`.

- [ ] **Step 3: Add the proofread state machine to ReadingPanel.vue**

Add imports — find:

```javascript
import { computed, ref, nextTick } from "vue";
import { escapeHtml, formatDuration } from "../lib/content.js";
import { readingBridge } from "../lib/readingBridge.js";
```

Replace with:

```javascript
import { computed, ref, nextTick, Teleport } from "vue";
import { formatDuration } from "../lib/content.js";
import { readingBridge } from "../lib/readingBridge.js";
import { notify, confirmDialog } from "../lib/ui.js";
import { proofreadSubtitles } from "../lib/api.js";
```

(`escapeHtml` is dropped here — it was never used per Task 4's note, and `Teleport` is imported explicitly for clarity even though `<script setup>` templates can also reference it as a global compiler macro; explicit import avoids relying on that.)

Add state and the method. Add after the `defineExpose({ updatePlaybackTime });` line — replace that single line with:

```javascript
const isProofreading = ref(false);
const proofreadingVideoId = ref(null);

async function requestProofread() {
  if (isProofreading.value) return;
  const videoId = readingBridge.videoId;
  if (!videoId) return;

  const ok = await confirmDialog({
    title: "AI 字幕校对",
    message: "确定开始 AI 字幕校对吗？这会使用大模型对当前识别的字幕做纠错和润色，可能需要 10-30 秒时间。",
    okText: "开始校对",
    danger: false,
  });
  if (!ok) return;

  isProofreading.value = true;
  proofreadingVideoId.value = videoId;
  notify("正在进行 AI 字幕校对，请稍候...", "info");

  try {
    const res = await proofreadSubtitles(videoId);
    if (res.status === "ok") {
      notify("字幕校对完成", "success");
    } else {
      notify("字幕校对失败", "error");
    }
  } catch (err) {
    notify(`字幕校对错误: ${err.message}`, "error");
  } finally {
    isProofreading.value = false;
    proofreadingVideoId.value = null;
  }
}

defineExpose({ updatePlaybackTime, requestProofread, isProofreading, proofreadingVideoId });
```

Add the teleported overlay to the template. Find the closing tag of the component's root `<div>`:

```html
    <div v-else style="padding:40px; text-align:center; color:var(--fg-muted);">无转写数据</div>
  </div>
</template>
```

Replace with:

```html
    <div v-else style="padding:40px; text-align:center; color:var(--fg-muted);">无转写数据</div>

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
  </div>
</template>
```

Note: unlike the pre-migration code, this component does not call `viewDetail()` after a successful proofread — that stays the orchestrator's job. `legacy-app.js`'s `renderWorkbench` (Task 9) re-runs and rewrites `readingBridge.transcript` whenever `viewDetail` is called again; wiring *when* to re-fetch after a successful proofread is handled in Task 9's update to the "更多操作" menu button handler, not inside this component.

- [ ] **Step 4: Run tests to verify they pass**

Run: `npx vitest run frontend/src/components/__tests__/ReadingPanel.spec.js`
Expected: `Test Files 1 passed`, all tests pass (17 total).

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/ReadingPanel.vue frontend/src/components/__tests__/ReadingPanel.spec.js
git commit -m "feat: add AI-proofread state machine to ReadingPanel"
```

---

### Task 8: Wire ReadingPanel into App.vue and main.js

**Files:**
- Modify: `frontend/src/App.vue`
- Modify: `frontend/src/main.js`
- Test: `frontend/src/__tests__/App.spec.js`

**Interfaces:**
- Produces: `window.__vidsightApp` with `.requestProofread()`, `.updatePlaybackTime(t)`, `.isProofreading` (getter), `.proofreadingVideoId` (getter) — consumed by `legacy-app.js` in Task 9.

- [ ] **Step 1: Write the failing test**

Create `frontend/src/__tests__/App.spec.js`:

```javascript
import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount } from "@vue/test-utils";
import App from "../App.vue";
import { readingBridge } from "../lib/readingBridge.js";

vi.mock("../lib/ui.js", () => ({
  notify: vi.fn(),
  confirmDialog: vi.fn(() => Promise.resolve(true)),
}));
vi.mock("../lib/api.js", () => ({
  proofreadSubtitles: vi.fn(() => Promise.resolve({ status: "ok" })),
}));

import { confirmDialog } from "../lib/ui.js";
import { proofreadSubtitles } from "../lib/api.js";

describe("App.vue ReadingPanel bridge", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    readingBridge.transcript = null;
    readingBridge.videoId = null;
  });

  it("updatePlaybackTime delegates to the mounted ReadingPanel and affects its rendered output", async () => {
    // A no-op stub exposed method would pass a "doesn't throw" check but
    // could never make this assertion pass — this proves the call actually
    // reached ReadingPanel's internal state and re-rendered the DOM.
    readingBridge.transcript = { lines: [{ start: 0, text: "a" }, { start: 5, text: "b" }] };
    const wrapper = mount(App, { attachTo: document.body });

    wrapper.vm.updatePlaybackTime(5);
    await wrapper.vm.$nextTick();
    expect(wrapper.findAll(".vs-paragraph.active")).toHaveLength(1);

    wrapper.unmount();
  });

  it("requestProofread delegates to the mounted ReadingPanel's confirm/API flow, not a no-op stub", async () => {
    readingBridge.videoId = "vid-1";
    const wrapper = mount(App, { attachTo: document.body });

    const promise = wrapper.vm.requestProofread();
    expect(wrapper.vm.isProofreading).toBe(false); // still awaiting confirmDialog
    await promise;

    // A no-op stub could never call these — proves the call reached
    // ReadingPanel's actual requestProofread() implementation.
    expect(confirmDialog).toHaveBeenCalledTimes(1);
    expect(proofreadSubtitles).toHaveBeenCalledWith("vid-1");
    expect(wrapper.vm.isProofreading).toBe(false); // reset after completion

    wrapper.unmount();
  });
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npx vitest run frontend/src/__tests__/App.spec.js`
Expected: FAIL — `wrapper.vm.isProofreading` is `undefined` (App.vue doesn't expose anything yet), or the test throws because `<ReadingPanel>` isn't in the template yet.

- [ ] **Step 3: Update App.vue**

Add the `<script setup>` imports and expose block. Find:

```html
<script setup>
const appIconUrl = `${import.meta.env.BASE_URL}vidsight-icon.svg`;
</script>
```

Replace with:

```html
<script setup>
import { ref } from "vue";
import ReadingPanel from "./components/ReadingPanel.vue";
import { readingBridge } from "./lib/readingBridge.js";

const appIconUrl = `${import.meta.env.BASE_URL}vidsight-icon.svg`;
const readingPanelRef = ref(null);

defineExpose({
  requestProofread: () => readingPanelRef.value?.requestProofread(),
  updatePlaybackTime: (t) => readingPanelRef.value?.updatePlaybackTime(t),
  get isProofreading() { return readingPanelRef.value?.isProofreading ?? false; },
  get proofreadingVideoId() { return readingPanelRef.value?.proofreadingVideoId ?? null; },
});
</script>
```

Replace the reading-column markup. Find:

```html
                    <!-- Reading Mode View (Transcript) -->
                    <div id="wb-reading-col" class="vs-reading" style="display: none;">
                        <div style="display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px; padding: 0 4px;">
                            <span class="vs-eyebrow">全文字幕转写</span>
                            <label style="display: flex; align-items: center; gap: 8px; cursor: pointer; user-select: none;">
                                <input type="checkbox" id="chk-auto-scroll" checked style="accent-color: var(--accent);" />
                                <span class="vs-mono" style="font-size: 11px; color: var(--fg-muted);">自动跟进播放进度</span>
                            </label>
                        </div>
                        <div style="margin-bottom: 12px; position: relative;">
                            <span class="material-symbols-outlined" style="position: absolute; left: 10px; top: 50%; transform: translateY(-50%); font-size: 16px; color: var(--fg-subtle);">search</span>
                            <input id="reading-search-input" type="text" class="vs-url" style="width: 100%; padding: 6px 10px 6px 32px; font-size: 12.5px;" placeholder="在字幕中搜索..." />
                        </div>
                        <div id="wb-reading-content"></div>
                    </div>
```

Replace with:

```html
                    <!-- Reading Mode View (Transcript) -->
                    <div id="wb-reading-col" class="vs-reading" style="display: none;">
                        <span class="vs-eyebrow" style="display: block; margin-bottom: 12px;">全文字幕转写</span>
                        <ReadingPanel
                            ref="readingPanelRef"
                            :transcript="readingBridge.transcript"
                            :active-tab="readingBridge.activeTab"
                        />
                    </div>
```

Note: the `#wb-reading-content` id and `#chk-auto-scroll`/`#reading-search-input` ids are gone from `App.vue`'s static markup — they now live inside `ReadingPanel.vue`'s own template (Tasks 4-6). Task 9 removes every `legacy-app.js` reference to those ids.

- [ ] **Step 4: Update main.js**

Find:

```javascript
import { createApp, nextTick } from "vue";
import App from "./App.vue";
import "./style.css";

document.body.classList.add("theme-light");

createApp(App).mount("#app");

nextTick(async () => {
  await import("./legacy-app.js");
});
```

Replace with:

```javascript
import { createApp, nextTick } from "vue";
import App from "./App.vue";
import "./style.css";

document.body.classList.add("theme-light");

const app = createApp(App).mount("#app");
window.__vidsightApp = app;

nextTick(async () => {
  await import("./legacy-app.js");
});
```

- [ ] **Step 5: Run test to verify it passes**

Run: `npx vitest run frontend/src/__tests__/App.spec.js`
Expected: `Test Files 1 passed`, `Tests 2 passed`.

- [ ] **Step 6: Run the full test suite**

Run: `npm run test`
Expected: all test files pass (smoke, ui, readingBridge, ReadingPanel, App — no regressions from earlier tasks).

- [ ] **Step 7: Commit**

```bash
git add frontend/src/App.vue frontend/src/main.js frontend/src/__tests__/App.spec.js
git commit -m "feat: mount ReadingPanel in App.vue and expose it via window.__vidsightApp"
```

---

### Task 9: Rewire legacy-app.js to use the bridge, remove dead code

**Files:**
- Modify: `frontend/src/legacy-app.js`

**Interfaces:**
- Consumes: `readingBridge` (Task 3), `window.__vidsightApp.{requestProofread,updatePlaybackTime,isProofreading,proofreadingVideoId}` (Task 8).
- Produces: none (this is the orchestration layer; nothing new depends on it).

This task has no new automated tests of its own — it rewires already-tested logic (Tasks 4-8 covered the new behavior; this task only removes the old call paths and points the remaining orchestration code at the bridge). Verification is Step 8 below (full test suite + syntax check) and Task 11 (manual browser walkthrough).

- [ ] **Step 1: Add the readingBridge import**

Find:

```javascript
import { debugLog, debugWarn, reportError } from "./lib/debug.js";
import { notify, confirmDialog } from "./lib/ui.js";
```

Replace with:

```javascript
import { debugLog, debugWarn, reportError } from "./lib/debug.js";
import { notify, confirmDialog } from "./lib/ui.js";
import { readingBridge } from "./lib/readingBridge.js";
```

- [ ] **Step 2: Remove the now-dead module-level state**

Find:

```javascript
let readingParagraphs = []; // Cached references for performance
let readingLines = []; // Per-line {el, start} for fine-grained seek/highlight
let activeLineEl = null; // Currently highlighted transcript line element
let lastActiveLineIndex = -1; // Cursor into readingLines for incremental scan
let autoScrollEnabled = true;
let isBatchMode = false;
let selectedIds = new Set();
let currentVideoId = null;
let procAbortController = null;
let chatHistory = []; // {role, content} turns for the current record's QA
let chatBusy = false;
let isProofreading = false;
let proofreadingVideoId = null;
let lastParseAction = null;
```

Replace with:

```javascript
let isBatchMode = false;
let selectedIds = new Set();
let currentVideoId = null;
let procAbortController = null;
let chatHistory = []; // {role, content} turns for the current record's QA
let chatBusy = false;
let lastParseAction = null;
```

- [ ] **Step 3: Wire seekTo onto the bridge**

Find (the end of the `seekTo` function definition):

```javascript
    // YouTube Player API
    else if (iframe.src.includes("youtube.com")) {
        iframe.contentWindow.postMessage(JSON.stringify({
            "event": "command",
            "func": "seekTo",
            "args": [seconds, true]
        }), "*");
    }
};
```

Replace with:

```javascript
    // YouTube Player API
    else if (iframe.src.includes("youtube.com")) {
        iframe.contentWindow.postMessage(JSON.stringify({
            "event": "command",
            "func": "seekTo",
            "args": [seconds, true]
        }), "*");
    }
};

readingBridge.seekTo = seekTo;
```

- [ ] **Step 4: Update switchWorkbenchTab to write activeTab, and remove renderReadingMode**

Find:

```javascript
function switchWorkbenchTab(tabId) {
    const tabs = document.querySelectorAll("#workbench-tabs .vs-tab");
    tabs.forEach(t => t.classList.toggle("active", t.getAttribute("data-tab") === tabId));
    debugLog("[Workbench] Switch to tab:", tabId);
    
    const summaryCol = $("wb-summary-col");
    const readingCol = $("wb-reading-col");
```

Replace with:

```javascript
function switchWorkbenchTab(tabId) {
    const tabs = document.querySelectorAll("#workbench-tabs .vs-tab");
    tabs.forEach(t => t.classList.toggle("active", t.getAttribute("data-tab") === tabId));
    debugLog("[Workbench] Switch to tab:", tabId);
    readingBridge.activeTab = tabId;

    const summaryCol = $("wb-summary-col");
    const readingCol = $("wb-reading-col");
```

Now delete the entire `renderReadingMode` function and the `createCarousel` helper it alone used. Find the whole block from `function renderReadingMode(transcript) {` through the end of `createCarousel`'s closing brace (check the function immediately after `createCarousel` to find where it ends — it is the function whose body was shown in Task 4's Step 3 port, now duplicated as Vue template logic) and delete it in full. Locate it with:

Run: `grep -n "^function renderReadingMode\|^function createCarousel\|^function " frontend/src/legacy-app.js | grep -A1 renderReadingMode`

This prints the line range from `renderReadingMode`'s start to the next top-level `function` after `createCarousel` — delete every line from `function renderReadingMode(transcript) {` up to (but not including) that next function's declaration line.

- [ ] **Step 5: Update renderWorkbench to write the bridge instead of rendering**

Find:

```javascript
  // Render Reading view
  if (transcript) renderReadingMode(transcript);
```

Replace with:

```javascript
  // Render Reading view
  readingBridge.transcript = transcript || null;
  readingBridge.videoId = currentVideoId;
```

Find both local-video playback-sync wirings and update them. First occurrence:

```javascript
      const lv = $("local-video");
      lv.ontimeupdate = () => updateProgress(lv.currentTime);
```

Replace with:

```javascript
      const lv = $("local-video");
      lv.ontimeupdate = () => window.__vidsightApp?.updatePlaybackTime?.(lv.currentTime);
```

Second occurrence:

```javascript
              const lv = $("local-video");
              if (lv) lv.ontimeupdate = () => updateProgress(lv.currentTime);
```

Replace with:

```javascript
              const lv = $("local-video");
              if (lv) lv.ontimeupdate = () => window.__vidsightApp?.updatePlaybackTime?.(lv.currentTime);
```

- [ ] **Step 6: Update the postMessage listener and remove updateProgress**

Find:

```javascript
        // Handle YouTube progress updates
        if (data.event === 'infoDelivery' && data.info && data.info.currentTime) {
            updateProgress(data.info.currentTime);
        }
        // Handle Bilibili progress updates
        else if (data.type === 'timeupdate' && typeof data.data === 'number') {
            updateProgress(data.data);
        }
```

Replace with:

```javascript
        // Handle YouTube progress updates
        if (data.event === 'infoDelivery' && data.info && data.info.currentTime) {
            window.__vidsightApp?.updatePlaybackTime?.(data.info.currentTime);
        }
        // Handle Bilibili progress updates
        else if (data.type === 'timeupdate' && typeof data.data === 'number') {
            window.__vidsightApp?.updatePlaybackTime?.(data.data);
        }
```

Delete the entire `updateProgress` function that follows (from `function updateProgress(currentTime) {` through its closing `}` — the last line of the function is `}` immediately followed by a blank line and `function resetChat() {`).

- [ ] **Step 7: Simplify the proofread button handler and viewDetail guard**

Find:

```javascript
async function viewDetail(id) {
    if (isProofreading && id !== proofreadingVideoId) {
        notify("AI 字幕校对进行中，请稍候再切换", "info");
        return;
    }
    try {
```

Replace with:

```javascript
async function viewDetail(id) {
    if (window.__vidsightApp?.isProofreading && id !== window.__vidsightApp?.proofreadingVideoId) {
        notify("AI 字幕校对进行中，请稍候再切换", "info");
        return;
    }
    try {
```

Find the entire proofread button handler:

```javascript
  if ($("btn-wb-proofread")) $("btn-wb-proofread").onclick = async () => {
      if (!currentVideoId || isProofreading) return;
      $("wb-more-menu")?.classList.add("hidden");

      const ok = await confirmDialog({
          title: "AI 字幕校对",
          message: "确定开始 AI 字幕校对吗？这会使用大模型对当前识别的字幕做纠错和润色，可能需要 10-30 秒时间。",
          okText: "开始校对",
          danger: false,
      });
      if (!ok) return;

      isProofreading = true;
      proofreadingVideoId = currentVideoId;
      const btn = $("btn-wb-proofread");
      if (btn) btn.disabled = true;

      notify("正在进行 AI 字幕校对，请稍候...", "info");

      // Fixed to the viewport (not scoped to wb-reading-col) so it stays visible
      // regardless of which workbench tab is active when the operation starts.
      const overlay = document.createElement("div");
      overlay.id = "proofread-loading-overlay";
      overlay.style.cssText = "position:fixed; top:0; left:0; right:0; bottom:0; background:rgba(11, 13, 17, 0.85); -webkit-backdrop-filter:blur(4px); backdrop-filter:blur(4px); display:flex; align-items:center; justify-content:center; flex-direction:column; gap:16px; z-index:9999;";
      overlay.innerHTML = `
          <span class="vs-spin" style="width: 32px; height: 32px; border-width: 3px;"></span>
          <span style="font-size: 14px; font-weight: 600; color: var(--fg);">AI 正在智能校对字幕...</span>
          <span class="vs-mono" style="font-size: 11px; color: var(--fg-muted);">这大约需要 10-30 秒，完成后将自动刷新页面</span>
      `;
      document.body.appendChild(overlay);

      try {
          const res = await proofreadSubtitles(currentVideoId);
          if (res.status === "ok") {
              notify("字幕校对完成", "success");
              await viewDetail(currentVideoId);
          } else {
              notify("字幕校对失败", "error");
          }
      } catch (err) {
          notify(`字幕校对错误: ${err.message}`, "error");
      } finally {
          overlay.remove();
          isProofreading = false;
          proofreadingVideoId = null;
          if (btn) btn.disabled = false;
      }
  };
```

Replace with:

```javascript
  if ($("btn-wb-proofread")) $("btn-wb-proofread").onclick = async () => {
      if (!currentVideoId) return;
      $("wb-more-menu")?.classList.add("hidden");
      await window.__vidsightApp?.requestProofread?.();
      // requestProofread() only mutates the transcript server-side; reload
      // so the panel picks up the corrected subtitles.
      if (currentVideoId) await viewDetail(currentVideoId);
  };
```

Note: this always re-fetches after `requestProofread()` resolves, including when the user cancelled the confirm dialog inside the component (a harmless extra `viewDetail` re-fetch of the same video — acceptable simplicity trade-off; if this proves wasteful in manual testing (Task 11), a future change can have `requestProofread()` return a boolean indicating whether it actually ran).

`proofreadSubtitles` is no longer called directly from `legacy-app.js` — remove it from the `lib/api.js` import list. Find:

```javascript
import {
    askQuestion,
    clearAllAnalyses,
    createAnalyzePayload,
    deleteAnalyses,
    fetchAnalysisStream,
    getAnalysisDetail,
    listAnalyses,
    uploadLocalAnalysis,
    syncAnalysis,
    rewriteSummary,
    proofreadSubtitles,
    getAnalysisConfig,
} from "./lib/api.js";
```

Replace with:

```javascript
import {
    askQuestion,
    clearAllAnalyses,
    createAnalyzePayload,
    deleteAnalyses,
    fetchAnalysisStream,
    getAnalysisDetail,
    listAnalyses,
    uploadLocalAnalysis,
    syncAnalysis,
    rewriteSummary,
    getAnalysisConfig,
} from "./lib/api.js";
```

- [ ] **Step 8: Remove the old search input and auto-scroll checkbox wiring**

Find:

```javascript
  const chkAutoScroll = $("chk-auto-scroll");
  if (chkAutoScroll) {
      chkAutoScroll.onchange = () => { autoScrollEnabled = chkAutoScroll.checked; };
  }

  const readingSearchInput = $("reading-search-input");
  if (readingSearchInput) {
      const applySearchState = (el, textEl, query) => {
          el.classList.remove("vs-search-match", "vs-search-dim");
          if (!query || !textEl) return;
          const matches = textEl.textContent.toLowerCase().includes(query);
          el.classList.add(matches ? "vs-search-match" : "vs-search-dim");
      };

      readingSearchInput.oninput = debounce(() => {
          const query = readingSearchInput.value.trim().toLowerCase();
          // readingParagraphs is already cached by renderReadingMode, so the
          // per-line-transcript case avoids a fresh DOM query on every keystroke.
          readingParagraphs.forEach(({ el }) => applySearchState(el, el.querySelector(".content"), query));
          document.querySelectorAll("#wb-reading-content .vs-searchable-block").forEach(el => applySearchState(el, el, query));
      }, 150);
  }
```

Delete this entire block (both the checkbox and the search-input wiring — both now live inside `ReadingPanel.vue`).

- [ ] **Step 9: Verify no dangling references remain**

Run: `grep -n "renderReadingMode\|updateProgress\|readingParagraphs\|readingLines\|activeLineEl\|lastActiveLineIndex\|autoScrollEnabled\b\|\bisProofreading\b\|\bproofreadingVideoId\b\|reading-search-input\|chk-auto-scroll" frontend/src/legacy-app.js`

Expected: no output (every one of these identifiers/ids should be gone from `legacy-app.js` — they now live only in `readingBridge.js`, `ReadingPanel.vue`, or as `window.__vidsightApp` accesses).

Run: `node -c frontend/src/legacy-app.js`
Expected: no output (valid syntax).

Run: `npm run test`
Expected: all test files still pass — this task only removed/rewired orchestration code, no test from Tasks 1-8 exercises the removed functions directly.

- [ ] **Step 10: Commit**

```bash
git add frontend/src/legacy-app.js
git commit -m "refactor: rewire legacy-app.js reading-panel orchestration through readingBridge"
```

---

### Task 10: CI — run the new test suite

**Files:**
- Modify: `.github/workflows/tests.yml`

**Interfaces:** none (CI infra only).

- [ ] **Step 1: Add the test step**

Find (in `.github/workflows/tests.yml`):

```yaml
    - name: Build frontend
      run: npm run build
```

Replace with:

```yaml
    - name: Run frontend tests
      run: npm run test

    - name: Build frontend
      run: npm run build
```

- [ ] **Step 2: Verify locally**

Run: `npm run test`
Expected: all test files pass, matching what CI will run.

Run: `npm run build`
Expected: build succeeds (this task doesn't change any source the build depends on beyond what Tasks 1-9 already built and are expected to build cleanly).

- [ ] **Step 3: Commit**

```bash
git add .github/workflows/tests.yml
git commit -m "ci: run frontend test suite before build"
```

---

### Task 11: Manual end-to-end verification

**Files:** none (verification only).

- [ ] **Step 1: Start the dev server and rebuild the committed bundle**

Run: `npm run dev` (or use the project's `/run`-style workflow) and separately `npm run build` once satisfied, to refresh `web/static` for the "Verify committed build is up to date" CI check.

- [ ] **Step 2: Manual checklist in a real browser**

- [ ] Open a lines-based video (e.g. Bilibili/YouTube import) → transcript paragraphs render, grouped 5 lines per paragraph.
- [ ] Open a blocks-based document (e.g. 小红书/微信 note) → headings/paragraphs/image carousel render, search still works on this content type.
- [ ] Type in the search box → matching paragraphs highlighted, non-matching dimmed, debounced (no visible per-keystroke lag on a long transcript).
- [ ] Click a timestamp or a sentence span → video/iframe seeks to that time.
- [ ] Let the video play → current paragraph gets `.active`, current sentence gets `.line-active`, and the panel auto-scrolls only while the reading/subs tab is visible.
- [ ] While a sentence is actively highlighted, type a search query that sentence doesn't match → confirm it is **not** dimmed (regression test for the bug fixed earlier this session).
- [ ] Switch away to the summary tab and back to reading — panel state (search query, highlight) survives correctly (component isn't destroyed by the tab's `display:none` toggle, since it's still mounted, just hidden).
- [ ] Trigger "AI 字幕校对" from the summary tab (not the reading tab) → confirm the loading overlay is visible (this was the original bug: the overlay used to be invisible unless the reading tab was active).
- [ ] While proofreading is in progress, try switching to a different video in the sidebar → confirm it's blocked with a toast, not silently allowed.
- [ ] Click "AI 字幕校对" twice quickly → confirm only one request fires.

- [ ] **Step 3: Fix forward**

If any checklist item fails, use the `systematic-debugging` skill to diagnose before patching — do not guess-and-check on this list.
