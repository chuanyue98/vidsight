# Architecture Cleanup: Settings Schema, Shared Debounce, Sync Badge Styling (PR 5/5) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reduce three concrete pieces of duplicated/scattered logic found during a codebase audit, with **zero user-visible behavior change** (this is a refactor-only PR — every task is graded on "existing tests still pass unchanged," not new features).

**Architecture / scope decisions (read before starting):**
- **Settings config (in scope):** `DEFAULT_CONFIG` (`frontend/src/lib/api.js:1-22`), the 17 manual `formData.append` calls (`api.js:65-82`), and `SettingsPanel.vue`'s `CHECKBOX_KEYS`/`DEFAULT_FALSE_CHECKBOXES` arrays all independently re-encode "what are the ~20 config keys, their defaults, and which are booleans." Task 1 collapses these into one shared `CONFIG_FIELDS` schema. **`SettingsPanel.vue`'s `FIELD_DEFAULTS` is deliberately left alone** — it encodes a *different* concept (what the settings form shows before anything is ever saved: blank text inputs with placeholder hints, vs. a real pre-selected value for the `asr_model` `<select>`, which can't sensibly be blank) and collapsing it into `CONFIG_FIELDS` would need a second per-field flag that provides no real reduction in duplication.
- **Duplicate debounce logic (in scope, narrowly):** `LibraryPanel.vue`'s search-query debounce and `ReadingPanel.vue`'s transcript-search debounce each hand-roll the same "clear pending timeout, reschedule" idiom. Task 2 extracts a tiny shared `debounce()` helper.
- **App.vue/LibraryPanel dual library-fetch paths (out of scope):** the original audit also flagged that `App.vue`'s `loadLibrary` (top 20, for the sidebar/home) and `LibraryPanel`'s `load` (paginated 60, with filters) are two separate fetches coordinated via the `libraryBridge` singleton. They serve genuinely different UI needs (unfiltered top-N vs. filtered/paginated), and unifying them into one shared store is a bigger, higher-risk change disproportionate to the benefit — left as a follow-up, not attempted here.
- **App-wide inline-style sweep (out of scope, narrowed to one item):** `WorkbenchPanel.vue`/`App.vue` have dozens of inline `style="..."` attributes; a full sweep is large, high-diff, and low-value relative to risk. Task 3 fixes only the one instance the audit specifically called out as "CSS-in-JS" — the `syncBadgeStyle` *computed style object* (`WorkbenchPanel.vue:134-140`) — replacing it with static CSS classes, since a computed object rebuilding inline styles on every reactive change is a different (and more fixable) problem than a static `style="..."` attribute.

**Tech Stack:** Vue 3 `<script setup>`, Vitest + @vue/test-utils.

## Global Constraints

- Branch name: `refactor/settings-schema-and-shared-debounce`, branched from `main` **after** PR 4 (`feat/job-queue-refresh-resilience`) is merged.
- Frontend build output (`web/static/`) is committed — run `npm run build` before opening the PR.
- Run `npm test` after each task. **Every pre-existing test must pass unchanged** (that's the safety net proving this refactor didn't alter behavior) — if a task's steps say to add a new test, that's in addition to, not instead of, the existing suite passing.
- No new npm dependencies.

---

### Task 1: Consolidate the settings config schema

**Files:**
- Create: `frontend/src/lib/analysisConfigSchema.js`
- Modify: `frontend/src/lib/api.js:1-84`
- Modify: `frontend/src/components/SettingsPanel.vue:9,19-20`
- Test: `frontend/src/lib/__tests__/api.spec.js`, `frontend/src/components/__tests__/SettingsPanel.spec.js`, new `frontend/src/lib/__tests__/analysisConfigSchema.spec.js`

**Interfaces:**
- Produces: `CONFIG_FIELDS: Array<{ key: string, default: string|number|boolean, type: "string"|"int"|"float"|"bool", nonEmpty?: boolean, formField?: boolean }>` exported from the new module. `nonEmpty: true` marks string fields that fall back to `default` when the stored value is empty/whitespace (matches the old `storedNonEmpty` helper); its absence means the raw stored value is preserved even if empty (matches the old `stored` helper). `formField: false` marks fields excluded from `createLocalAnalysisFormData`'s `FormData` (fields that don't apply to local file uploads).
- Consumes: nothing new.

**Context:** Today, `DEFAULT_CONFIG` (`api.js:1-22`) lists all ~20 keys with defaults; `getAnalysisConfig()` (`api.js:34-55`) hand-writes a per-field read expression for each; `createLocalAnalysisFormData` (`api.js:62-84`) hand-writes 17 `formData.append` calls (deliberately omitting `zhihu_cookies`, `allow_asr`, and `allow_archive`, which don't apply to local uploads); and `SettingsPanel.vue`'s `CHECKBOX_KEYS`/`DEFAULT_FALSE_CHECKBOXES` (lines 19-20) re-encode which fields are booleans and which of those default to `false`. Adding one new setting today means touching four places; this task collapses three of them into one schema (the fourth, `FIELD_DEFAULTS`, stays separate per the Architecture note above).

- [ ] **Step 1: Create the shared schema**

Create `frontend/src/lib/analysisConfigSchema.js`:
```js
// Single source of truth for the ~20 LLM/ASR/sync settings persisted to
// localStorage. `nonEmpty: true` means an empty/whitespace stored value
// falls back to `default` (matches the old `storedNonEmpty` behavior);
// its absence preserves an explicit empty string (matches `stored`).
// `formField: false` excludes a key from the local-file-upload FormData
// (it doesn't apply there: no URL to resolve, ASR/archival semantics differ).
export const CONFIG_FIELDS = [
  { key: "api_base", default: "https://api.deepseek.com/v1", type: "string", nonEmpty: true },
  { key: "api_key", default: "", type: "string" },
  { key: "model", default: "deepseek-chat", type: "string", nonEmpty: true },
  { key: "temperature", default: 0.2, type: "float" },
  { key: "asr_model", default: "base", type: "string", nonEmpty: true },
  { key: "asr_language", default: "Chinese", type: "string", nonEmpty: true },
  { key: "zhihu_cookies", default: "", type: "string", formField: false },
  { key: "custom_prompt", default: "", type: "string" },
  { key: "key_point_count", default: 0, type: "int" },
  { key: "show_emoji", default: false, type: "bool" },
  { key: "use_llm", default: true, type: "bool" },
  { key: "allow_asr", default: true, type: "bool", formField: false },
  { key: "allow_archive", default: false, type: "bool", formField: false },
  { key: "notion_api_key", default: "", type: "string" },
  { key: "notion_parent_id", default: "", type: "string" },
  { key: "obsidian_vault_path", default: "", type: "string" },
  { key: "feishu_app_id", default: "", type: "string" },
  { key: "feishu_app_secret", default: "", type: "string" },
  { key: "feishu_folder_token", default: "", type: "string" },
  { key: "sync_on_complete", default: false, type: "bool" },
];
```

- [ ] **Step 2: Write a focused test for the schema's shape (guards against silently dropping a field during future edits)**

Create `frontend/src/lib/__tests__/analysisConfigSchema.spec.js`:
```js
import { describe, it, expect } from "vitest";
import { CONFIG_FIELDS } from "../analysisConfigSchema.js";

describe("CONFIG_FIELDS", () => {
  it("has exactly the 20 known settings keys, each with a valid type", () => {
    const keys = CONFIG_FIELDS.map((f) => f.key);
    expect(keys).toEqual([
      "api_base", "api_key", "model", "temperature", "asr_model", "asr_language",
      "zhihu_cookies", "custom_prompt", "key_point_count", "show_emoji", "use_llm",
      "allow_asr", "allow_archive", "notion_api_key", "notion_parent_id",
      "obsidian_vault_path", "feishu_app_id", "feishu_app_secret", "feishu_folder_token",
      "sync_on_complete",
    ]);
    for (const f of CONFIG_FIELDS) {
      expect(["string", "int", "float", "bool"]).toContain(f.type);
    }
  });

  it("excludes zhihu_cookies/allow_asr/allow_archive from form fields (not applicable to local uploads)", () => {
    const excluded = CONFIG_FIELDS.filter((f) => f.formField === false).map((f) => f.key);
    expect(excluded.sort()).toEqual(["allow_archive", "allow_asr", "zhihu_cookies"]);
  });
});
```

- [ ] **Step 3: Run the new test to verify it passes against the schema as written**

Run: `npm test -- analysisConfigSchema`
Expected: PASS (this test validates the schema file itself, not yet wired into `api.js`).

- [ ] **Step 4: Rewrite `getAnalysisConfig` and `createLocalAnalysisFormData` in api.js to loop over the schema**

Replace `frontend/src/lib/api.js` lines 1-84 (from the `DEFAULT_CONFIG` declaration through the end of `createLocalAnalysisFormData`):
```js
import { CONFIG_FIELDS } from "./analysisConfigSchema.js";

function readConfigField(field) {
  const raw = localStorage.getItem(field.key);
  if (field.type === "bool") {
    if (raw === null) return field.default;
    return field.default ? raw !== "false" : raw === "true";
  }
  if (field.type === "int") {
    if (raw === null || raw.trim() === "") return field.default;
    const v = parseInt(raw, 10);
    return Number.isFinite(v) ? v : field.default;
  }
  if (field.type === "float") {
    if (raw === null || raw.trim() === "") return field.default;
    const v = parseFloat(raw);
    return Number.isFinite(v) ? v : field.default;
  }
  // string
  if (raw === null) return field.default;
  if (field.nonEmpty && raw.trim() === "") return field.default;
  return raw;
}

export const getAnalysisConfig = () => {
  const config = {};
  for (const field of CONFIG_FIELDS) {
    config[field.key] = readConfigField(field);
  }
  return config;
};

export const createAnalyzePayload = (url) => ({
  url,
  ...getAnalysisConfig(),
});

export const createLocalAnalysisFormData = (file) => {
  const config = getAnalysisConfig();
  const formData = new FormData();
  formData.append("file", file);
  for (const field of CONFIG_FIELDS) {
    if (field.formField === false) continue;
    formData.append(field.key, String(config[field.key]));
  }
  return formData;
};
```
Leave everything below the old `createLocalAnalysisFormData` (starting at `async function errorMessage(...)`) untouched.

- [ ] **Step 5: Run the full existing api.js test suite to confirm no behavior changed**

Run: `npm test -- api.spec`
Expected: All pre-existing tests in `frontend/src/lib/__tests__/api.spec.js` PASS unchanged — this is the regression check proving the refactor preserved every documented edge case (empty-string fallback, invalid `key_point_count`/`temperature`, boolean defaults, etc).

- [ ] **Step 6: Add a regression test locking in the local-upload form-field exclusion**

Add to `frontend/src/lib/__tests__/api.spec.js`:
```js
it("createLocalAnalysisFormData excludes zhihu_cookies/allow_asr/allow_archive (not applicable to local uploads)", () => {
  const fd = createLocalAnalysisFormData(new File(["x"], "a.mp3"));
  expect(fd.has("zhihu_cookies")).toBe(false);
  expect(fd.has("allow_asr")).toBe(false);
  expect(fd.has("allow_archive")).toBe(false);
  expect(fd.has("api_base")).toBe(true);
});
```

- [ ] **Step 7: Run test to verify it passes**

Run: `npm test -- api.spec`
Expected: PASS.

- [ ] **Step 8: Derive SettingsPanel's boolean-field lists from the shared schema**

In `frontend/src/components/SettingsPanel.vue`, add the import (line 1-3):
```js
import { reactive, ref, watch, onMounted, onBeforeUnmount } from "vue";
import { notify } from "../lib/ui.js";
import { CONFIG_FIELDS } from "../lib/analysisConfigSchema.js";
```
Replace lines 19-20:
```js
const CHECKBOX_KEYS = ["use_llm", "allow_asr", "allow_archive", "show_emoji", "sync_on_complete"];
const DEFAULT_FALSE_CHECKBOXES = ["allow_archive", "show_emoji", "sync_on_complete"];
```
with:
```js
const CHECKBOX_KEYS = CONFIG_FIELDS.filter((f) => f.type === "bool").map((f) => f.key);
const DEFAULT_FALSE_CHECKBOXES = CONFIG_FIELDS.filter((f) => f.type === "bool" && f.default === false).map((f) => f.key);
```

- [ ] **Step 9: Run the SettingsPanel test suite to confirm no behavior changed**

Run: `npm test -- SettingsPanel`
Expected: All pre-existing tests PASS unchanged (in particular the "开关默认值" test at line 15 and the "保存把全部字段写回" test at line 43 — these pin the exact checkbox defaults and save behavior this step must not alter).

- [ ] **Step 10: Commit**

```bash
git add frontend/src/lib/analysisConfigSchema.js frontend/src/lib/api.js frontend/src/components/SettingsPanel.vue frontend/src/lib/__tests__/analysisConfigSchema.spec.js frontend/src/lib/__tests__/api.spec.js
git commit -m "refactor(settings): consolidate config field list/defaults/types into one shared schema"
```

---

### Task 2: Extract a shared debounce helper

**Files:**
- Create: `frontend/src/lib/debounce.js`
- Modify: `frontend/src/components/LibraryPanel.vue:78-82`
- Modify: `frontend/src/components/ReadingPanel.vue:20-29`
- Test: new `frontend/src/lib/__tests__/debounce.spec.js`

**Interfaces:**
- Produces: `debounce(fn: (...args) => void, delayMs: number): (...args) => void` — returns a wrapped function that, each time it's called, clears any pending scheduled call and reschedules `fn` after `delayMs`.

**Context:** `LibraryPanel.vue:78-82` and `ReadingPanel.vue:20-29` each hand-roll the identical "track a timeout handle in a closure variable, clear it, reschedule" idiom to debounce search input. Extracting it removes the duplication the audit flagged without changing either component's observable timing behavior (300ms and 150ms respectively, unchanged).

- [ ] **Step 1: Write the failing test**

Create `frontend/src/lib/__tests__/debounce.spec.js`:
```js
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { debounce } from "../debounce.js";

describe("debounce", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("calls the wrapped function once after the delay, using the last call's arguments", () => {
    const fn = vi.fn();
    const debounced = debounce(fn, 300);
    debounced("first");
    debounced("second");
    debounced("third");
    expect(fn).not.toHaveBeenCalled();
    vi.advanceTimersByTime(300);
    expect(fn).toHaveBeenCalledTimes(1);
    expect(fn).toHaveBeenCalledWith("third");
  });

  it("allows another call to fire after the delay elapses", () => {
    const fn = vi.fn();
    const debounced = debounce(fn, 300);
    debounced("a");
    vi.advanceTimersByTime(300);
    debounced("b");
    vi.advanceTimersByTime(300);
    expect(fn).toHaveBeenCalledTimes(2);
    expect(fn).toHaveBeenNthCalledWith(1, "a");
    expect(fn).toHaveBeenNthCalledWith(2, "b");
  });
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npm test -- debounce.spec`
Expected: FAIL — `debounce.js` doesn't exist yet.

- [ ] **Step 3: Implement `debounce`**

Create `frontend/src/lib/debounce.js`:
```js
export function debounce(fn, delayMs) {
  let handle = null;
  return (...args) => {
    clearTimeout(handle);
    handle = setTimeout(() => fn(...args), delayMs);
  };
}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `npm test -- debounce.spec`
Expected: PASS.

- [ ] **Step 5: Use it in LibraryPanel.vue**

In `frontend/src/components/LibraryPanel.vue`, add the import (near line 6):
```js
import { debounce } from "../lib/debounce.js";
```
Replace lines 78-82:
```js
let searchDebounceHandle = null;
watch(query, () => {
  clearTimeout(searchDebounceHandle);
  searchDebounceHandle = setTimeout(load, 300);
});
```
with:
```js
watch(query, debounce(load, 300));
```

- [ ] **Step 6: Run LibraryPanel's test suite to confirm no behavior changed**

Run: `npm test -- LibraryPanel`
Expected: All tests PASS unchanged (this includes the search-debounce test added in PR 1's Task 5, if that PR has already been merged — its 350ms `vi.advanceTimersByTime` wait must still pass against the new 300ms debounce implementation).

- [ ] **Step 7: Use it in ReadingPanel.vue**

In `frontend/src/components/ReadingPanel.vue`, add the import (near line 5):
```js
import { debounce } from "../lib/debounce.js";
```
Replace lines 20-29:
```js
const searchQuery = ref("");
const debouncedQuery = ref("");
let searchDebounceHandle = null;

function onSearchInput() {
  clearTimeout(searchDebounceHandle);
  searchDebounceHandle = setTimeout(() => {
    debouncedQuery.value = searchQuery.value.trim().toLowerCase();
  }, 150);
}
```
with:
```js
const searchQuery = ref("");
const debouncedQuery = ref("");

const onSearchInput = debounce(() => {
  debouncedQuery.value = searchQuery.value.trim().toLowerCase();
}, 150);
```

- [ ] **Step 8: Run ReadingPanel's test suite to confirm no behavior changed**

Run: `npm test -- ReadingPanel`
Expected: All tests PASS unchanged (the search-debounce tests at `ReadingPanel.spec.js:85-99` and the search-nav tests added in PR 3, if merged, must still pass against the shared implementation).

- [ ] **Step 9: Commit**

```bash
git add frontend/src/lib/debounce.js frontend/src/lib/__tests__/debounce.spec.js frontend/src/components/LibraryPanel.vue frontend/src/components/ReadingPanel.vue
git commit -m "refactor(search): extract a shared debounce helper used by library and transcript search"
```

---

### Task 3: Replace WorkbenchPanel's computed sync-badge style object with CSS classes

**Files:**
- Modify: `frontend/src/components/WorkbenchPanel.vue:134-140,264-268`
- Modify: `frontend/src/style.css`
- Test: `frontend/src/components/__tests__/WorkbenchPanel.spec.js`

**Interfaces:**
- Consumes: existing `syncBadge` ref (unchanged — still has `visible`, `spinning`, `cls`, `icon`, `text`, `title`).
- Produces: `syncBadgeStyle` computed is removed; the badge's visual states are driven by three new CSS classes (`.vs-sync-badge`, `.vs-sync-badge.syncing`, `.vs-sync-badge.success`, `.vs-sync-badge.failed`) instead of an inline style object rebuilt on every render.

**Context:** `syncBadgeStyle` (`WorkbenchPanel.vue:134-140`) computes a full inline `style` object (background/color/border) from `syncBadge.value.cls` on every reactive update — CSS-in-JS living alongside an already-populated `style.css`. This is the one instance the audit specifically flagged as CSS-in-JS (as opposed to plain static `style="..."` attributes, which are common throughout this codebase's existing convention and are not being swept in this PR).

- [ ] **Step 1: Write the failing test**

Add to `frontend/src/components/__tests__/WorkbenchPanel.spec.js` (check the file for how `video.sync_status` is set on a mounted instance's `data` prop, then mirror that setup):
```js
it("renders the sync badge with a state class instead of an inline style object", async () => {
  const wrapper = mount(WorkbenchPanel, {
    props: { videoId: "v1", data: { ...sampleData, video: { ...sampleData.video, sync_status: "success", sync_platforms: "notion" } } },
  });
  const badge = wrapper.find("#wb-sync-status-badge");
  expect(badge.classes()).toContain("success");
  expect(badge.attributes("style")).toBeUndefined();
});
```
(Use whatever the file's existing fixture/helper for a minimal valid `data` prop is named — search for `sampleData` or similar at the top of the file and reuse it rather than inventing a new shape.)

- [ ] **Step 2: Run test to verify it fails**

Run: `npm test -- WorkbenchPanel`
Expected: FAIL — the badge currently has an inline `style` attribute (from `:style="syncBadgeStyle"`), so `attributes("style")` is defined.

- [ ] **Step 3: Add the CSS classes**

Add to `frontend/src/style.css` (near the other `.lib-*`/`.vs-recent-card` additions from earlier PRs, or any sensible location alongside related component styles):
```css
.vs-sync-badge {
    font-size: 11.5px;
    padding: 3px 8px;
    border-radius: 4px;
    align-items: center;
    gap: 4px;
}
.vs-sync-badge.syncing {
    background: var(--accent-tint);
    color: var(--accent-hi);
    border: 1px solid var(--accent-line);
}
.vs-sync-badge.success {
    background: rgba(127, 184, 154, 0.12);
    color: var(--ok);
    border: 1px solid rgba(127, 184, 154, 0.28);
}
.vs-sync-badge.failed {
    background: rgba(219, 122, 106, 0.12);
    color: var(--err);
    border: 1px solid rgba(219, 122, 106, 0.28);
}
```

- [ ] **Step 4: Remove the computed style object and wire up the class instead**

In `frontend/src/components/WorkbenchPanel.vue`, delete the `syncBadgeStyle` computed (lines 134-140):
```js
const syncBadgeStyle = computed(() => {
  const base = { fontSize: "11.5px", padding: "3px 8px", borderRadius: "4px", alignItems: "center", gap: "4px" };
  if (syncBadge.value.cls === "syncing") return { ...base, background: "var(--accent-tint)", color: "var(--accent-hi)", border: "1px solid var(--accent-line)" };
  if (syncBadge.value.cls === "success") return { ...base, background: "rgba(127, 184, 154, 0.12)", color: "var(--ok)", border: "1px solid rgba(127, 184, 154, 0.28)" };
  if (syncBadge.value.cls === "failed") return { ...base, background: "rgba(219, 122, 106, 0.12)", color: "var(--err)", border: "1px solid rgba(219, 122, 106, 0.28)" };
  return base;
});
```
Replace the badge's template usage (around line 264):
```html
          <span id="wb-sync-status-badge" v-show="syncBadge.visible" :title="syncBadge.title" :style="syncBadgeStyle" style="display:inline-flex;">
```
with:
```html
          <span id="wb-sync-status-badge" v-show="syncBadge.visible" :title="syncBadge.title" class="vs-sync-badge" :class="syncBadge.cls" style="display:inline-flex;">
```

- [ ] **Step 5: Run test to verify it passes**

Run: `npm test -- WorkbenchPanel`
Expected: PASS.

- [ ] **Step 6: Manually verify all three badge states visually**

Run the dev server (`npm run dev` or `./serve`), open a record with `sync_status` in each of `syncing`/`success`/`failed` (or trigger a real sync), and confirm the badge's color/background matches what it looked like before this change (same colors, just class-driven now instead of inline-style-driven).

- [ ] **Step 7: Commit**

```bash
git add frontend/src/components/WorkbenchPanel.vue frontend/src/style.css frontend/src/components/__tests__/WorkbenchPanel.spec.js
git commit -m "refactor(workbench): replace computed sync-badge style object with static CSS classes"
```

---

### Task 4: Build and final verification

- [ ] **Step 1: Run the full frontend test suite**

Run: `npm test`
Expected: All tests PASS — every pre-existing test unchanged, plus the new schema/debounce/badge tests from this PR.

- [ ] **Step 2: Rebuild committed frontend assets**

Run: `npm run build`

- [ ] **Step 3: Commit the build output**

```bash
git add web/static/
git commit -m "build: rebuild frontend assets for architecture cleanup"
```

- [ ] **Step 4: Request code review**

Use the `superpowers:requesting-code-review` skill on the full diff before opening the PR. Note in the PR description that this is a behavior-preserving refactor (call out the three explicit scope exclusions from the Architecture section above as suggested follow-ups, not oversights).
