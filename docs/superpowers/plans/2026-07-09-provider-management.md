# Provider 管理 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Allow saving multiple named provider profiles (name, api_base, api_key, model) in localStorage and switching between them.

**Architecture:** Pure frontend change (localStorage in the browser). Two files change: `api.js` (provider CRUD + config reading from active provider) and `SettingsPanel.vue` (provider selector dropdown + save/delete UI). No backend changes.

**Tech Stack:** Vue 3, localStorage, Vitest

## Global Constraints

- All provider data stored in localStorage keys `vidsight_providers` and `vidsight_active_provider`
- Old per-key localStorage values (`api_base`, `api_key`, `model`, `temperature`) migrated once into a default provider on first load
- Backend untouched; every consumer of `getAnalysisConfig()` picks up the change automatically

---

### Task 1: Provider functions in api.js

**Files:**
- Modify: `frontend/src/lib/api.js:1-55`

**Interfaces:**
- Produces: `getProviders()`, `getActiveProvider()`, `setActiveProvider(id)`, `saveProvider(provider)`, `deleteProvider(id)`, plus modified `getAnalysisConfig()`

- [ ] **Step 1: Add PROVIDERS_KEY and ACTIVE_KEY constants, helper functions, and migration logic**

Add after `const DEFAULT_CONFIG` block (after line 22):

```js
const PROVIDERS_KEY = "vidsight_providers";
const ACTIVE_KEY = "vidsight_active_provider";

function generateId() {
  return "prov_" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
}

function migrateOldConfig() {
  const oldBase = localStorage.getItem("api_base");
  if (oldBase && !localStorage.getItem(PROVIDERS_KEY)) {
    const provider = {
      id: generateId(),
      name: "默认",
      api_base: oldBase,
      api_key: localStorage.getItem("api_key") || "",
      model: localStorage.getItem("model") || DEFAULT_CONFIG.model,
      temperature: parseFloat(localStorage.getItem("temperature")) || DEFAULT_CONFIG.temperature,
    };
    localStorage.setItem(PROVIDERS_KEY, JSON.stringify([provider]));
    localStorage.setItem(ACTIVE_KEY, provider.id);
    localStorage.removeItem("api_base");
    localStorage.removeItem("api_key");
    localStorage.removeItem("model");
    localStorage.removeItem("temperature");
  }
}
```

- [ ] **Step 2: Write the provider CRUD functions and modify getAnalysisConfig**

Add after `migrateOldConfig` (before `getAnalysisConfig`):

```js
export function getProviders() {
  migrateOldConfig();
  try {
    return JSON.parse(localStorage.getItem(PROVIDERS_KEY)) || [];
  } catch {
    return [];
  }
}

export function getActiveProvider() {
  migrateOldConfig();
  const providers = getProviders();
  const activeId = localStorage.getItem(ACTIVE_KEY);
  return providers.find((p) => p.id === activeId) || providers[0] || null;
}

export function setActiveProvider(id) {
  localStorage.setItem(ACTIVE_KEY, id);
}

export function saveProvider(provider) {
  const providers = getProviders();
  if (provider.id) {
    const idx = providers.findIndex((p) => p.id === provider.id);
    if (idx >= 0) {
      providers[idx] = provider;
    } else {
      providers.push(provider);
    }
  } else {
    provider.id = generateId();
    providers.push(provider);
  }
  localStorage.setItem(PROVIDERS_KEY, JSON.stringify(providers));
  return provider;
}

export function deleteProvider(id) {
  let providers = getProviders();
  providers = providers.filter((p) => p.id !== id);
  localStorage.setItem(PROVIDERS_KEY, JSON.stringify(providers));
  const activeId = localStorage.getItem(ACTIVE_KEY);
  if (activeId === id) {
    const next = providers[0] || null;
    localStorage.setItem(ACTIVE_KEY, next ? next.id : "");
  }
}
```

Replace `getAnalysisConfig` (lines 34-55):

```js
export const getAnalysisConfig = () => {
  const active = getActiveProvider();
  return {
    api_base: active?.api_base ?? DEFAULT_CONFIG.api_base,
    api_key: active?.api_key ?? DEFAULT_CONFIG.api_key,
    model: active?.model ?? DEFAULT_CONFIG.model,
    temperature: active?.temperature ?? DEFAULT_CONFIG.temperature,
    asr_model: storedNonEmpty("asr_model", DEFAULT_CONFIG.asr_model),
    asr_language: storedNonEmpty("asr_language", DEFAULT_CONFIG.asr_language),
    zhihu_cookies: stored("zhihu_cookies", DEFAULT_CONFIG.zhihu_cookies),
    custom_prompt: stored("custom_prompt", DEFAULT_CONFIG.custom_prompt),
    key_point_count: parseInt(stored("key_point_count", String(DEFAULT_CONFIG.key_point_count)), 10) || 0,
    show_emoji: localStorage.getItem("show_emoji") === "true",
    use_llm: localStorage.getItem("use_llm") !== "false",
    allow_asr: localStorage.getItem("allow_asr") !== "false",
    allow_archive: localStorage.getItem("allow_archive") === "true",
    notion_api_key: stored("notion_api_key", DEFAULT_CONFIG.notion_api_key),
    notion_parent_id: stored("notion_parent_id", DEFAULT_CONFIG.notion_parent_id),
    obsidian_vault_path: stored("obsidian_vault_path", DEFAULT_CONFIG.obsidian_vault_path),
    feishu_app_id: stored("feishu_app_id", DEFAULT_CONFIG.feishu_app_id),
    feishu_app_secret: stored("feishu_app_secret", DEFAULT_CONFIG.feishu_app_secret),
    feishu_folder_token: stored("feishu_folder_token", DEFAULT_CONFIG.feishu_folder_token),
    sync_on_complete: localStorage.getItem("sync_on_complete") === "true",
  };
};
```

- [ ] **Step 3: Run existing tests to verify no regression**

Run: `cd frontend && npx vitest run --reporter verbose 2>&1 | tail -20`
Expected: All tests pass (190 tests).

- [ ] **Step 4: Commit**

```bash
git add frontend/src/lib/api.js
git commit -m "feat: add provider CRUD functions to api.js"
```

---

### Task 2: Update SettingsPanel.vue — provider selector UI

**Files:**
- Modify: `frontend/src/components/SettingsPanel.vue`

**Interfaces:**
- Consumes: `getProviders()`, `getActiveProvider()`, `setActiveProvider(id)`, `saveProvider(provider)`, `deleteProvider(id)` from `api.js`
- Produces: Updated settings panel with provider selector at the top

- [ ] **Step 1: Update imports**

Replace line 4:
```js
import { listAvailableModels } from "../lib/api.js";
```
with:
```js
import { listAvailableModels, getProviders, getActiveProvider, setActiveProvider, saveProvider, deleteProvider } from "../lib/api.js";
```

- [ ] **Step 2: Add provider state variables after `fetchingModels`**

After line 37, add:
```js
const providers = ref([]);
const activeProviderId = ref("");
```

- [ ] **Step 3: Add provider helper functions**

After `onFetchModels` (after line 50), add:
```js
function loadProviders() {
  providers.value = getProviders();
  const active = getActiveProvider();
  activeProviderId.value = active?.id || "";
  if (active) {
    form.api_base = active.api_base || "";
    form.api_key = active.api_key || "";
    form.model = active.model || "";
    form.temperature = String(active.temperature ?? "");
  }
}

function onSwitchProvider() {
  const provider = providers.value.find((p) => p.id === activeProviderId.value);
  if (provider) {
    setActiveProvider(provider.id);
    form.api_base = provider.api_base || "";
    form.api_key = provider.api_key || "";
    form.model = provider.model || "";
    form.temperature = String(provider.temperature ?? "");
  }
}

function onAddProvider() {
  const name = prompt("请输入新 provider 名称：");
  if (!name || !name.trim()) return;
  const provider = saveProvider({
    id: "",
    name: name.trim(),
    api_base: FIELD_DEFAULTS.api_base || "https://api.deepseek.com/v1",
    api_key: "",
    model: FIELD_DEFAULTS.model || "deepseek-chat",
    temperature: parseFloat(FIELD_DEFAULTS.temperature) || 0.2,
  });
  loadProviders();
  activeProviderId.value = provider.id;
  onSwitchProvider();
}

function onSaveProvider() {
  const provider = providers.value.find((p) => p.id === activeProviderId.value);
  if (!provider) return;
  saveProvider({
    ...provider,
    api_base: form.api_base,
    api_key: form.api_key,
    model: form.model,
    temperature: parseFloat(form.temperature) || DEFAULT_CONFIG.temperature,
  });
  notify(`Provider「${provider.name}」已保存`, "success");
}

function onDeleteProvider() {
  const provider = providers.value.find((p) => p.id === activeProviderId.value);
  if (!provider) return;
  if (providers.value.length <= 1) {
    notify("至少保留一个 provider", "error");
    return;
  }
  deleteProvider(provider.id);
  loadProviders();
  notify(`Provider「${provider.name}」已删除`, "success");
}
```

- [ ] **Step 4: Update `load()` function to skip provider fields and load from active provider**

Update `load()` (line 52-62) — skip provider fields, then call `loadProviders()`:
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

- [ ] **Step 5: Insert provider selector UI into the template**

In the template, inside `<div id="sec-llm" class="vs-card" ...>`, right after the `<h3>` line (line 124), add:

```html
<div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap;">
  <select
    v-model="activeProviderId"
    class="vs-url"
    style="flex: 1; min-width: 120px; padding: 6px 10px; background: var(--ink-2); color: var(--fg);"
    @change="onSwitchProvider"
  >
    <option value="" disabled>选择 provider</option>
    <option v-for="p in providers" :key="p.id" :value="p.id">{{ p.name }}</option>
  </select>
  <button type="button" class="vs-btn sm" @click="onAddProvider">新增</button>
  <button type="button" class="vs-btn sm" @click="onSaveProvider">保存</button>
  <button type="button" class="vs-btn sm" @click="onDeleteProvider" style="color: var(--danger, #e74c3c);">删除</button>
</div>
```

Keep the bottom "保存配置" button for non-provider settings. Update `onSave` to skip provider fields, since those are saved per-provider via the inline "保存" button:

```js
function onSave() {
  const skipKeys = ["api_base", "api_key", "model", "temperature"];
  for (const k of Object.keys(FIELD_DEFAULTS)) {
    if (skipKeys.includes(k)) continue;
    if (CHECKBOX_KEYS.includes(k)) {
      localStorage.setItem(k, String(form[k]));
    } else if (String(form[k]).trim() === "") {
      localStorage.removeItem(k);
    } else {
      localStorage.setItem(k, form[k]);
    }
  }
  notify("配置已保存", "success");
}
```

- [ ] **Step 6: Run tests to verify**

Run: `cd frontend && npx vitest run --reporter verbose 2>&1 | tail -30`
Expected: All tests pass. If SettingsPanel tests reference the old form fields, adjust accordingly.

- [ ] **Step 7: Commit**

```bash
git add frontend/src/components/SettingsPanel.vue
git commit -m "feat: add provider selector UI to SettingsPanel"
```

---

### Task 3: Tests for provider functions

**Files:**
- Create: `frontend/src/__tests__/api.spec.js`

- [ ] **Step 1: Write the test file**

```js
import { describe, it, expect, beforeEach } from "vitest";

// We test the provider functions by importing the actual module.
// localStorage is available in jsdom environment.
import {
  getProviders,
  getActiveProvider,
  setActiveProvider,
  saveProvider,
  deleteProvider,
  getAnalysisConfig,
} from "../lib/api.js";

beforeEach(() => {
  localStorage.clear();
});

describe("provider CRUD", () => {
  it("getProviders returns empty array when no providers stored", () => {
    expect(getProviders()).toEqual([]);
  });

  it("saveProvider creates a new provider with generated id", () => {
    const p = saveProvider({ name: "Test", api_base: "https://test.com/v1", api_key: "key", model: "m", temperature: 0.5 });
    expect(p.id).toBeTruthy();
    expect(p.name).toBe("Test");
    const list = getProviders();
    expect(list).toHaveLength(1);
    expect(list[0].id).toBe(p.id);
  });

  it("saveProvider updates existing provider when id matches", () => {
    const p = saveProvider({ name: "Test", api_base: "https://test.com/v1", api_key: "key", model: "m", temperature: 0.5 });
    saveProvider({ ...p, name: "Updated" });
    const list = getProviders();
    expect(list).toHaveLength(1);
    expect(list[0].name).toBe("Updated");
  });

  it("deleteProvider removes provider and switches active if needed", () => {
    const p1 = saveProvider({ name: "P1", api_base: "a", api_key: "", model: "m", temperature: 0.5 });
    const p2 = saveProvider({ name: "P2", api_base: "b", api_key: "", model: "m", temperature: 0.5 });
    setActiveProvider(p1.id);
    deleteProvider(p1.id);
    const list = getProviders();
    expect(list).toHaveLength(1);
    expect(list[0].id).toBe(p2.id);
    expect(getActiveProvider().id).toBe(p2.id);
  });

  it("deleteProvider removes even the last provider (UI guards against this)", () => {
    const p = saveProvider({ name: "Only", api_base: "a", api_key: "", model: "m", temperature: 0.5 });
    deleteProvider(p.id);
    // The actual deleteProvider function doesn't have a guard — it always deletes.
    // The guard is in SettingsPanel UI. So expect 0 providers after deletion.
    expect(getProviders()).toHaveLength(0);
  });
});

describe("getActiveProvider", () => {
  it("returns first provider when none is set active", () => {
    const p = saveProvider({ name: "First", api_base: "a", api_key: "", model: "m", temperature: 0.5 });
    saveProvider({ name: "Second", api_base: "b", api_key: "", model: "m", temperature: 0.5 });
    const active = getActiveProvider();
    expect(active.id).toBe(p.id);
  });

  it("returns null when no providers exist", () => {
    expect(getActiveProvider()).toBeNull();
  });
});

describe("getAnalysisConfig", () => {
  it("returns default config when no provider exists", () => {
    const config = getAnalysisConfig();
    expect(config.api_base).toBe("https://api.deepseek.com/v1");
    expect(config.model).toBe("deepseek-chat");
  });

  it("returns active provider values", () => {
    const p = saveProvider({ name: "Custom", api_base: "https://custom.com/v1", api_key: "sk-custom", model: "custom-model", temperature: 0.8 });
    setActiveProvider(p.id);
    const config = getAnalysisConfig();
    expect(config.api_base).toBe("https://custom.com/v1");
    expect(config.api_key).toBe("sk-custom");
    expect(config.model).toBe("custom-model");
    expect(config.temperature).toBe(0.8);
  });
});

describe("migration", () => {
  it("migrates old single-key config into a default provider", () => {
    localStorage.setItem("api_base", "https://old.com/v1");
    localStorage.setItem("api_key", "sk-old");
    localStorage.setItem("model", "old-model");
    localStorage.setItem("temperature", "0.3");
    const providers = getProviders();
    expect(providers).toHaveLength(1);
    expect(providers[0].name).toBe("默认");
    expect(providers[0].api_base).toBe("https://old.com/v1");
    expect(providers[0].api_key).toBe("sk-old");
    expect(providers[0].model).toBe("old-model");
    expect(providers[0].temperature).toBe(0.3);
    expect(localStorage.getItem("api_base")).toBeNull();
  });
});
```

- [ ] **Step 2: Run the new tests**

Run: `cd frontend && npx vitest run --reporter verbose frontend/src/__tests__/api.spec.js 2>&1 | tail -30`
Expected: All new tests pass.

- [ ] **Step 3: Commit**

```bash
git add frontend/src/__tests__/api.spec.js
git commit -m "test: add unit tests for provider CRUD and migration"
```

---

### Task 4: Build & verify

- [ ] **Step 1: Run full test suite**

```bash
cd frontend && npx vitest run --reporter verbose 2>&1 | tail -30
```

Expected: All tests pass.

- [ ] **Step 2: Build frontend**

```bash
cd /home/cy/github/chuanyue98/vidsight && npm run build
```

Expected: Build succeeds, output in `web/static/`.

- [ ] **Step 3: Commit**

```bash
git add -A
git commit -m "chore: rebuild frontend after provider management changes"
```
