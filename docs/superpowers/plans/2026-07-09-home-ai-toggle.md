# Home AI Toggle Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an inline "AI 总结: 开/关" toggle to the new-analysis page (`HomeScreen.vue`) next to the URL input, wired directly to the existing `use_llm` localStorage-backed setting, so users can skip LLM token spend per-run without opening Settings.

**Architecture:** `use_llm` is already a fully-implemented backend flag (`web/schemas.py` `AnalyzeRequest.use_llm`, consumed in `web/analysis.py:289` to choose `summarize_with_llm` vs `summarize_locally`) and an existing frontend config field (`frontend/src/lib/analysisConfigSchema.js`) persisted to `localStorage["use_llm"]`. Today the only UI for it is a checkbox buried in `SettingsPanel.vue` that requires an explicit "保存" click. This plan adds a second, always-visible entry point on `HomeScreen.vue` that reads/writes the same localStorage key immediately (no save step), and extracts the boolean-parsing convention duplicated between `frontend/src/lib/api.js` and `SettingsPanel.vue` into one shared helper so the new toggle doesn't become a third copy.

**Tech Stack:** Vue 3 `<script setup>`, Vitest + @vue/test-utils, localStorage for client-side settings persistence. No backend changes.

## Global Constraints

- No backend changes — `use_llm` semantics are already correct and complete server-side.
- Boolean localStorage convention (must match exactly, do not invent a new one): a field with `default: true` reads as `true` unless the stored string is exactly `"false"`; a field with `default: false` reads as `true` only if the stored string is exactly `"true"`.
- The new toggle persists to localStorage **immediately on click** — it must NOT require a separate save step (this is the whole point vs. the existing Settings checkbox).
- Match existing code style in touched files: plain `<input type="checkbox">` with `accent-color: var(--accent)` inline style (as `SettingsPanel.vue`'s `#use_llm` checkbox already does) — do not introduce a new pill/switch CSS component, since none exists in the codebase today and building one is out of scope for this change.
- Frontend build (`web/static/`) must be rebuilt via `npm run build` after the Vue changes, per this repo's committed-build convention, and the rebuilt assets committed.

---

### Task 1: Shared `getConfigBool` helper in `api.js`

**Files:**
- Modify: `frontend/src/lib/api.js:88-92` (the `readConfigField` bool branch)
- Test: `frontend/src/lib/__tests__/api.spec.js`

**Interfaces:**
- Produces: `export function getConfigBool(key: string, defaultValue: boolean): boolean` — reads `localStorage[key]`; if unset, returns `defaultValue`; otherwise applies the Global Constraints convention above. Used by Task 2 (`SettingsPanel.vue`) and Task 3 (`HomeScreen.vue`).

- [ ] **Step 1: Write the failing test**

Add to `frontend/src/lib/__tests__/api.spec.js` (new `describe` block, e.g. after the existing `createLocalAnalysisFormData field exclusions` block at the end of the file):

```js
import { getAnalysisConfig, createLocalAnalysisFormData, getConfigBool } from "../api.js";
```

(update the existing top import line to add `getConfigBool`), then append:

```js
describe("getConfigBool", () => {
  beforeEach(() => localStorage.clear());

  it("未设置时返回默认值", () => {
    expect(getConfigBool("use_llm", true)).toBe(true);
    expect(getConfigBool("allow_archive", false)).toBe(false);
  });

  it("默认 true 的字段：仅显式存 'false' 时才为 false", () => {
    localStorage.setItem("use_llm", "false");
    expect(getConfigBool("use_llm", true)).toBe(false);
    localStorage.setItem("use_llm", "true");
    expect(getConfigBool("use_llm", true)).toBe(true);
  });

  it("默认 false 的字段：仅显式存 'true' 时才为 true", () => {
    localStorage.setItem("allow_archive", "true");
    expect(getConfigBool("allow_archive", false)).toBe(true);
    localStorage.setItem("allow_archive", "false");
    expect(getConfigBool("allow_archive", false)).toBe(false);
  });
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npx vitest run frontend/src/lib/__tests__/api.spec.js`
Expected: FAIL — `getConfigBool is not a function` (not yet exported from `api.js`).

- [ ] **Step 3: Implement `getConfigBool` and refactor `readConfigField` to use it**

In `frontend/src/lib/api.js`, the current `readConfigField` function (around line 88) is:

```js
function readConfigField(field) {
  const raw = localStorage.getItem(field.key);
  if (field.type === "bool") {
    if (raw === null) return field.default;
    return field.default ? raw !== "false" : raw === "true";
  }
  if (field.type === "int") {
```

Replace the bool branch and add the new exported helper directly above `readConfigField`:

```js
export function getConfigBool(key, defaultValue) {
  const raw = localStorage.getItem(key);
  if (raw === null) return defaultValue;
  return defaultValue ? raw !== "false" : raw === "true";
}

function readConfigField(field) {
  const raw = localStorage.getItem(field.key);
  if (field.type === "bool") {
    return getConfigBool(field.key, field.default);
  }
  if (field.type === "int") {
```

- [ ] **Step 4: Run test to verify it passes**

Run: `npx vitest run frontend/src/lib/__tests__/api.spec.js`
Expected: PASS, all tests in the file (including the pre-existing `getAnalysisConfig` ones, which exercise the same bool branch indirectly via `show_emoji`).

- [ ] **Step 5: Commit**

```bash
git add frontend/src/lib/api.js frontend/src/lib/__tests__/api.spec.js
git commit -m "refactor: extract getConfigBool helper for localStorage bool fields"
```

---

### Task 2: Reuse `getConfigBool` in `SettingsPanel.vue`

**Files:**
- Modify: `frontend/src/components/SettingsPanel.vue:5` (import line), `:16` (delete `DEFAULT_FALSE_CHECKBOXES`), `:126-139` (`load()` function)
- Test: `frontend/src/components/__tests__/SettingsPanel.spec.js:9-16` (mock factory)

**Interfaces:**
- Consumes: `getConfigBool(key, defaultValue)` from Task 1.

- [ ] **Step 1: Update the mock in the existing spec so it doesn't break**

`SettingsPanel.spec.js` fully replaces `../../lib/api.js` via `vi.mock` with a hand-written factory (lines 9-16) that does not include `getConfigBool`. Once `SettingsPanel.vue` imports `getConfigBool`, every test in this file would fail with "getConfigBool is not a function" unless the mock provides a real (not dummy) implementation — a dummy stub would break the existing test at line 47 (`show_emoji` read from localStorage), because that assertion depends on `getConfigBool` actually reading `localStorage`.

In `frontend/src/components/__tests__/SettingsPanel.spec.js`, replace:

```js
vi.mock("../../lib/api.js", () => ({
  listAvailableModels: vi.fn(),
  getProviders: vi.fn(() => []),
  getActiveProvider: vi.fn(() => null),
  setActiveProvider: vi.fn(),
  saveProvider: vi.fn((p) => ({ ...p, id: "mock-id" })),
  deleteProvider: vi.fn(),
  DEFAULT_CONFIG: { api_base: "https://api.deepseek.com/v1", model: "deepseek-chat", temperature: 0.2 },
}));
```

with:

```js
vi.mock("../../lib/api.js", async (importOriginal) => {
  const actual = await importOriginal();
  return {
    listAvailableModels: vi.fn(),
    getProviders: vi.fn(() => []),
    getActiveProvider: vi.fn(() => null),
    setActiveProvider: vi.fn(),
    saveProvider: vi.fn((p) => ({ ...p, id: "mock-id" })),
    deleteProvider: vi.fn(),
    DEFAULT_CONFIG: { api_base: "https://api.deepseek.com/v1", model: "deepseek-chat", temperature: 0.2 },
    getConfigBool: actual.getConfigBool,
  };
});
```

This keeps every other export mocked exactly as before, but lets `getConfigBool` run its real (already-tested in Task 1) implementation.

- [ ] **Step 2: Run the existing SettingsPanel tests to confirm they still fail for the *expected* reason (not yet refactored)**

Run: `npx vitest run frontend/src/components/__tests__/SettingsPanel.spec.js`
Expected: PASS — this step only touches the mock, `SettingsPanel.vue` itself hasn't changed yet, so nothing should be broken. This step is a checkpoint, not a TDD red step (the component code isn't changing here yet).

- [ ] **Step 3: Refactor `SettingsPanel.vue` to use `getConfigBool`**

In `frontend/src/components/SettingsPanel.vue`, update the import (line 5):

```js
import { listAvailableModels, getProviders, getActiveProvider, setActiveProvider, saveProvider, deleteProvider, DEFAULT_CONFIG } from "../lib/api.js";
```

to:

```js
import { listAvailableModels, getProviders, getActiveProvider, setActiveProvider, saveProvider, deleteProvider, DEFAULT_CONFIG, getConfigBool } from "../lib/api.js";
```

Delete the now-unused line 16:

```js
const DEFAULT_FALSE_CHECKBOXES = CONFIG_FIELDS.filter((f) => f.type === "bool" && f.default === false).map((f) => f.key);
```

In the `load()` function (currently lines 126-139):

```js
function load() {
  const skipKeys = ["api_base", "api_key", "model", "temperature"];
  for (const k of Object.keys(FIELD_DEFAULTS)) {
    if (skipKeys.includes(k)) continue;
    if (CHECKBOX_KEYS.includes(k)) {
      form[k] = DEFAULT_FALSE_CHECKBOXES.includes(k)
        ? localStorage.getItem(k) === "true"
        : localStorage.getItem(k) !== "false";
    } else {
      form[k] = localStorage.getItem(k) || FIELD_DEFAULTS[k];
    }
  }
  loadProviders();
}
```

replace the `CHECKBOX_KEYS` branch body with:

```js
function load() {
  const skipKeys = ["api_base", "api_key", "model", "temperature"];
  for (const k of Object.keys(FIELD_DEFAULTS)) {
    if (skipKeys.includes(k)) continue;
    if (CHECKBOX_KEYS.includes(k)) {
      form[k] = getConfigBool(k, FIELD_DEFAULTS[k]);
    } else {
      form[k] = localStorage.getItem(k) || FIELD_DEFAULTS[k];
    }
  }
  loadProviders();
}
```

(`FIELD_DEFAULTS[k]` is already the boolean default for bool-typed keys — see line 11-13's `FIELD_DEFAULTS` construction — so it's the correct `defaultValue` argument.)

- [ ] **Step 4: Run tests to verify no regression**

Run: `npx vitest run frontend/src/components/__tests__/SettingsPanel.spec.js`
Expected: PASS — same behavior as before, now backed by the shared helper. Specifically check the two boolean-sensitive tests: `开关默认值：use_llm/allow_asr 勾选，allow_archive/show_emoji/sync_on_complete 不勾选` and `激活时从 localStorage 加载已存值（含新字段）`.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/SettingsPanel.vue frontend/src/components/__tests__/SettingsPanel.spec.js
git commit -m "refactor: SettingsPanel reuses shared getConfigBool helper"
```

---

### Task 3: Add the AI toggle to `HomeScreen.vue`

**Files:**
- Modify: `frontend/src/components/HomeScreen.vue`
- Test: `frontend/src/components/__tests__/HomeScreen.spec.js`

**Interfaces:**
- Consumes: `getConfigBool(key, defaultValue)` and `DEFAULT_CONFIG` (both already exported) from `frontend/src/lib/api.js`.

- [ ] **Step 1: Write the failing tests**

Add `beforeEach` to the imports and a new `describe` block at the end of `frontend/src/components/__tests__/HomeScreen.spec.js`:

```js
import { describe, it, expect, beforeEach } from "vitest";
```

(replacing the current `import { describe, it, expect } from "vitest";` at line 1), then append at the end of the file, after the existing `describe("HomeScreen", ...)` block closes:

```js
describe("HomeScreen AI toggle", () => {
  beforeEach(() => localStorage.clear());

  it("默认开启 AI 总结", () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    expect(wrapper.get("#home-ai-toggle").element.checked).toBe(true);
    expect(wrapper.text()).toContain("AI 总结：开");
  });

  it("localStorage 中 use_llm=false 时开关初始为关闭，并显示提示", () => {
    localStorage.setItem("use_llm", "false");
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    expect(wrapper.get("#home-ai-toggle").element.checked).toBe(false);
    expect(wrapper.get("#home-ai-toggle-hint").text()).toContain("本地算法生成");
  });

  it("点击开关立即切换并持久化到 localStorage", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    await wrapper.get("#home-ai-toggle").setValue(false);
    expect(localStorage.getItem("use_llm")).toBe("false");
    expect(wrapper.text()).toContain("AI 总结：关");
    expect(wrapper.get("#home-ai-toggle-hint").exists()).toBe(true);
  });
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npx vitest run frontend/src/components/__tests__/HomeScreen.spec.js`
Expected: FAIL — `#home-ai-toggle` does not exist yet in the rendered output.

- [ ] **Step 3: Implement the toggle in `HomeScreen.vue`**

Current script block:

```js
<script setup>
import { ref, computed } from "vue";
import { contentTypeLabel, displayTitle, firstImage, formatDate, formatDuration, isDocumentItem, platformLabel } from "../lib/content.js";

const props = defineProps({
  items: { type: Array, default: () => [] },
  total: { type: Number, default: 0 },
});
const emit = defineEmits(["parse", "upload", "open"]);

const url = ref("");
const urlFocused = ref(false);
const dropHover = ref(false);
const fileInputRef = ref(null);
```

Replace with:

```js
<script setup>
import { ref, computed, watch } from "vue";
import { contentTypeLabel, displayTitle, firstImage, formatDate, formatDuration, isDocumentItem, platformLabel } from "../lib/content.js";
import { getConfigBool, DEFAULT_CONFIG } from "../lib/api.js";

const props = defineProps({
  items: { type: Array, default: () => [] },
  total: { type: Number, default: 0 },
});
const emit = defineEmits(["parse", "upload", "open"]);

const url = ref("");
const urlFocused = ref(false);
const dropHover = ref(false);
const fileInputRef = ref(null);
const useLlm = ref(getConfigBool("use_llm", DEFAULT_CONFIG.use_llm));
watch(useLlm, (v) => localStorage.setItem("use_llm", String(v)));
```

In the `<template>`, the current markup is:

```html
      <div class="vs-url-lg" id="home-url-box" :class="{ focus: urlFocused }">
          <span class="pfx" id="home-url-pfx">▸</span>
          <input id="home-url-input" v-model="url" type="text" placeholder="https://www.bilibili.com/video/…" spellcheck="false" @focus="urlFocused = true" @blur="urlFocused = false" @keydown="onUrlKeydown" />
          <button class="vs-btn primary lg" id="btn-home-parse" @click="onParseClick">
              解析
              <span class="material-symbols-outlined mi-sm" style="margin-left: 4px;">arrow_forward</span>
          </button>
      </div>

      <div class="vs-srcrow">
```

Insert a new toggle row between the `.vs-url-lg` div and the `.vs-srcrow` div:

```html
      <div class="vs-url-lg" id="home-url-box" :class="{ focus: urlFocused }">
          <span class="pfx" id="home-url-pfx">▸</span>
          <input id="home-url-input" v-model="url" type="text" placeholder="https://www.bilibili.com/video/…" spellcheck="false" @focus="urlFocused = true" @blur="urlFocused = false" @keydown="onUrlKeydown" />
          <button class="vs-btn primary lg" id="btn-home-parse" @click="onParseClick">
              解析
              <span class="material-symbols-outlined mi-sm" style="margin-left: 4px;">arrow_forward</span>
          </button>
      </div>

      <div style="display: flex; align-items: center; gap: 8px; margin-top: 10px; font-size: 11px; color: var(--fg-subtle);">
          <label style="display: flex; align-items: center; gap: 6px; cursor: pointer;">
              <input type="checkbox" id="home-ai-toggle" v-model="useLlm" style="accent-color: var(--accent);" />
              <span class="vs-mono">AI 总结：{{ useLlm ? '开' : '关' }}</span>
          </label>
          <span v-if="!useLlm" id="home-ai-toggle-hint">关闭后仅转写并保存，摘要由本地算法生成，不调用 AI</span>
      </div>

      <div class="vs-srcrow">
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `npx vitest run frontend/src/components/__tests__/HomeScreen.spec.js`
Expected: PASS, all tests including the pre-existing ones (unaffected by this change).

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/HomeScreen.vue frontend/src/components/__tests__/HomeScreen.spec.js
git commit -m "feat: add AI on/off toggle to the new-analysis page"
```

---

### Task 4: Full verification and frontend rebuild

**Files:**
- Modify: `web/static/index.html`, `web/static/assets/*` (regenerated by build)

- [ ] **Step 1: Run the full frontend test suite**

Run: `npm test -- --run`
Expected: all test files pass (208+ tests, plus the ~8 new ones added in Tasks 1 and 3).

- [ ] **Step 2: Rebuild the frontend bundle**

Run: `npm run build`
Expected: Vite build succeeds; `web/static/assets/index-*.js` gets a new content hash, `web/static/index.html` is updated to reference it.

- [ ] **Step 3: Manual smoke check**

Run: `! npm run dev` (or however this repo's `run` skill/dev server is normally started) and open the home page. Confirm:
- The toggle shows "AI 总结：开" by default, checkbox checked.
- Clicking it switches to "AI 总结：关" immediately and shows the hint text, no save button needed.
- Reloading the page preserves the "关" state (localStorage persisted).
- Opening Settings afterward shows the `使用 AI 总结` checkbox (`#use_llm`) unchecked, confirming both surfaces read the same underlying value.

- [ ] **Step 4: Commit the rebuilt assets**

```bash
git add web/static/
git commit -m "chore: rebuild frontend bundle for AI toggle"
```
