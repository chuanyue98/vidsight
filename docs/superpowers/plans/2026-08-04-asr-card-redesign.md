# ASR 卡片重设计 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 重构 SettingsPanel「转写 (ASR)」卡片——本地/云端两大块互斥显示,模型下拉带安装状态标记,选中项下方有状态行(安装/删除/进度/错误)。

**Architecture:** 纯前端改动,只碰 `frontend/src/components/SettingsPanel.vue` 与 `frontend/src/components/__tests__/SettingsPanel.spec.js`。后端零改动。复用现有 `storeModels`(组件级 ref,全局轮询)、`fetchStoreModels`、`startStorePolling`/`stopStorePolling`、`onInstallModel`/`onRemoveModel`、`MODEL_STATUS_LABELS`、`modelStatusColor`、`fmtBytes`。`form.asr_backend` 取值语义不变(`faster-whisper`/`funasr`/`cloud`),localStorage 旧设置不迁移。

**Tech Stack:** Vue 3 (`<script setup>` SFC + 内联样式,不引新依赖),Vitest + @vue/test-utils,`npm test` 在仓库根目录运行。

## Global Constraints

- 后端文件一律不改:`web/app.py`、`web/schemas.py`、`core/models_store.py`、`core/asr.py`、`cli/*`。
- `form.asr_backend` 值域保持 `faster-whisper` / `funasr` / `cloud`;`form.asr_model` 值域保持 `tiny|base|small|medium|large|large-v3-turbo`、`paraformer-zh`、`SenseVoiceSmall`、云端任意文本。
- `#sec-models`(模型管理)卡片与 7 个锚点断言保持不变。
- 每任务提交前必须跑全量 `npm test`(当前基线 381 passed)与 `npx eslint frontend/src`,不得新增 lint error(既有 warning 除外)。
- 现有 `watch(() => form.asr_backend, …)` 的重置语义必须保留(见 Task 1 实现)。
- 代码不新增注释(遵循仓库风格)。

## 任务间共享的脚本辅助(最终形态,Task 1/2 分步落地)

以下函数/计算属性最终都要存在于 `SettingsPanel.vue` 的 `<script setup>` 中。Task 1 只落地前两组(mode/engine 相关),Task 2 落地后两组(label/status 相关)。

```js
const lastLocalAsrBackend = ref(
  form.asr_backend && form.asr_backend !== "cloud" ? form.asr_backend : "faster-whisper"
);

const isCloud = computed(() => form.asr_backend === "cloud");
const asrEngine = computed(() => (form.asr_backend === "funasr" ? "funasr" : "faster-whisper"));

function segStyle(active) {
  return {
    padding: "6px 14px",
    fontSize: "13px",
    borderRadius: "8px",
    cursor: "pointer",
    border: active ? "1px solid var(--accent)" : "1px solid var(--line)",
    color: active ? "var(--accent)" : "var(--fg-dim)",
    background: active ? "var(--accent-tint)" : "var(--ink-2)",
  };
}

function setAsrMode(mode) {
  if (mode === "cloud") {
    if (!isCloud.value) lastLocalAsrBackend.value = form.asr_backend;
    form.asr_backend = "cloud";
  } else {
    form.asr_backend = lastLocalAsrBackend.value;
  }
}

function setAsrEngine(engine) {
  if (engine !== form.asr_backend) {
    lastLocalAsrBackend.value = engine;
    form.asr_backend = engine;
  }
}

function storeModelIdFor(backend, model) {
  if (backend === "faster-whisper") return `whisper-${model}`;
  if (backend === "funasr") {
    if (model === "paraformer-zh") return "funasr-paraformer-zh";
    if (model === "SenseVoiceSmall") return "funasr-sensevoice-small";
    return `funasr-${model}`;
  }
  return null;
}

const selectedStoreModel = computed(() => {
  if (isCloud.value) return null;
  const id = storeModelIdFor(form.asr_backend, form.asr_model);
  if (!id) return null;
  return storeModels.value.find((m) => m.id === id) || null;
});

function asrOptionLabel(backend, option) {
  const m = storeModels.value.find((x) => x.id === storeModelIdFor(backend, option.value));
  if (!m) return option.label;
  const statusLabel = MODEL_STATUS_LABELS[m.status] || m.status;
  if (m.status === "installing") {
    return `${option.label} · 安装中 ${Math.round((m.progress || 0) * 100)}%`;
  }
  const size = m.status === "installed" ? fmtBytes(m.installed_bytes) : fmtBytes(m.expected_bytes);
  return `${option.label} · ${statusLabel} (${size})`;
}
```

---

### Task 1: 本地/云端分段 + 引擎分段结构

**Files:**
- Modify: `frontend/src/components/SettingsPanel.vue`(script 加 mode/engine 辅助,替换 `#sec-asr` 模板结构)
- Test: `frontend/src/components/__tests__/SettingsPanel.spec.js`

**Interfaces:**
- Consumes: 现有 `form.asr_backend`/`form.asr_model`/`form.asr_language`/`form.asr_api_base`/`form.asr_api_key`、`ASR_BACKENDS`、`ASR_BACKEND_DEFAULTS`、`KNOWN_LOCAL_ASR_MODELS`、`watch(() => form.asr_backend, …)`(保留原样,不动)。
- Produces: `isCloud`/`asrEngine`/`lastLocalAsrBackend`/`segStyle`/`setAsrMode`/`setAsrEngine`;模板新增 `btn-asr-mode-local`、`btn-asr-mode-cloud`、`btn-asr-engine-whisper`、`btn-asr-engine-funasr`、`asr-local-fields`、`asr-cloud-fields`。Task 2 复用 `isCloud` 与 `asr-local-fields` 内的模型下拉。

- [ ] **Step 1: 写失败测试**

在 `frontend/src/components/__tests__/SettingsPanel.spec.js` 末尾追加 describe(`import { flushPromises }` 已存在):

```js
describe("SettingsPanel ASR 卡片结构", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    Element.prototype.scrollIntoView = vi.fn();
    getProviders.mockReturnValue([MOCK_PROVIDER]);
    getActiveProvider.mockReturnValue(MOCK_PROVIDER);
    listStoreModels.mockResolvedValue({ models: [], total_bytes: 0, models_dir: "" });
  });

  it("默认(本地)显示引擎/模型/语言,隐藏云端字段", async () => {
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    expect(wrapper.find("#asr-local-fields").exists()).toBe(true);
    expect(wrapper.find("#asr-cloud-fields").exists()).toBe(false);
    expect(wrapper.find("#asr_language").exists()).toBe(true);
  });

  it("切到云端显示云端字段并把本地预设模型重置为 whisper-1", async () => {
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    await wrapper.find("#btn-asr-mode-cloud").trigger("click");
    await flushPromises();
    expect(wrapper.find("#asr-cloud-fields").exists()).toBe(true);
    expect(wrapper.find("#asr-local-fields").exists()).toBe(false);
    expect(wrapper.find("#asr_model").element.value).toBe("whisper-1");
    expect(wrapper.find("#asr_api_base").exists()).toBe(true);
  });

  it("从云端切回本地恢复本地字段", async () => {
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    await wrapper.find("#btn-asr-mode-cloud").trigger("click");
    await flushPromises();
    await wrapper.find("#btn-asr-mode-local").trigger("click");
    await flushPromises();
    expect(wrapper.find("#asr-local-fields").exists()).toBe(true);
    expect(wrapper.find("#asr-cloud-fields").exists()).toBe(false);
  });

  it("引擎分段切换模型列表并重置不允许的模型", async () => {
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    expect(wrapper.find("#asr_model").element.value).toBe("base");
    await wrapper.find("#btn-asr-engine-funasr").trigger("click");
    await flushPromises();
    const options = wrapper.find("#asr_model").findAll("option").map((o) => o.element.value);
    expect(options).toEqual(["paraformer-zh", "SenseVoiceSmall"]);
    expect(wrapper.find("#asr_model").element.value).toBe("paraformer-zh");
  });
});
```

- [ ] **Step 2: 跑测试确认失败**

Run: `npx vitest run frontend/src/components/__tests__/SettingsPanel.spec.js -t "ASR 卡片结构"`
Expected: 失败(找不到 `#asr-local-fields` / `#btn-asr-mode-cloud`)。

- [ ] **Step 3: 实现 script 辅助**

在 `SettingsPanel.vue` `<script setup>` 中(建议放在 `storePollTimer` 定义之后、`watch(() => props.active, …)` 之前)添加:

```js
const lastLocalAsrBackend = ref(
  form.asr_backend && form.asr_backend !== "cloud" ? form.asr_backend : "faster-whisper"
);

const isCloud = computed(() => form.asr_backend === "cloud");
const asrEngine = computed(() => (form.asr_backend === "funasr" ? "funasr" : "faster-whisper"));

function segStyle(active) {
  return {
    padding: "6px 14px",
    fontSize: "13px",
    borderRadius: "8px",
    cursor: "pointer",
    border: active ? "1px solid var(--accent)" : "1px solid var(--line)",
    color: active ? "var(--accent)" : "var(--fg-dim)",
    background: active ? "var(--accent-tint)" : "var(--ink-2)",
  };
}

function setAsrMode(mode) {
  if (mode === "cloud") {
    if (!isCloud.value) lastLocalAsrBackend.value = form.asr_backend;
    form.asr_backend = "cloud";
  } else {
    form.asr_backend = lastLocalAsrBackend.value;
  }
}

function setAsrEngine(engine) {
  if (engine !== form.asr_backend) {
    lastLocalAsrBackend.value = engine;
    form.asr_backend = engine;
  }
}
```

- [ ] **Step 4: 替换 `#sec-asr` 模板结构**

把 `#sec-asr` 卡片中「ASR 后端」下拉(含 `id="asr_backend"` 的 `<select>`)及其后全部内容(直到 `</div>` 卡片结尾)替换为以下结构(保留卡片头 `allow_asr` 开关与 `<h3>转写 (ASR)</h3>`,它们在替换前保持不变):

```html
        <div style="display: flex; gap: 8px;">
          <button
            id="btn-asr-mode-local"
            type="button"
            :style="segStyle(!isCloud)"
            @click="setAsrMode('local')"
          >本地转写</button>
          <button
            id="btn-asr-mode-cloud"
            type="button"
            :style="segStyle(isCloud)"
            @click="setAsrMode('cloud')"
          >云端 ASR</button>
        </div>

        <div
          id="asr-local-fields"
          v-if="!isCloud"
          style="display: flex; flex-direction: column; gap: 12px;"
        >
          <div style="display: flex; gap: 8px;">
            <button
              id="btn-asr-engine-whisper"
              type="button"
              :style="segStyle(asrEngine === 'faster-whisper')"
              @click="setAsrEngine('faster-whisper')"
            >Whisper</button>
            <button
              id="btn-asr-engine-funasr"
              type="button"
              :style="segStyle(asrEngine === 'funasr')"
              @click="setAsrEngine('funasr')"
            >funasr</button>
          </div>
          <div>
            <label
              class="vs-eyebrow"
              style="display: block; margin-bottom: 6px;"
            >ASR 模型</label>
            <select
              id="asr_model"
              v-model="form.asr_model"
              class="vs-url"
              style="width: 100%; padding: 8px 12px; background: var(--ink-2); color: var(--fg);"
            >
              <option
                v-for="option in ASR_BACKENDS[form.asr_backend] || []"
                :key="option.value"
                :value="option.value"
              >
                {{ option.label }}
              </option>
            </select>
          </div>
          <div>
            <label
              class="vs-eyebrow"
              style="display: block; margin-bottom: 6px;"
            >ASR 语言</label>
            <input
              id="asr_language"
              v-model="form.asr_language"
              type="text"
              class="vs-url"
              style="width: 100%; padding: 8px 12px;"
              placeholder="Chinese"
            >
          </div>
        </div>

        <div
          id="asr-cloud-fields"
          v-else
          style="display: flex; flex-direction: column; gap: 12px;"
        >
          <div>
            <label
              class="vs-eyebrow"
              style="display: block; margin-bottom: 6px;"
            >云端 ASR 模型</label>
            <input
              id="asr_model"
              v-model="form.asr_model"
              type="text"
              class="vs-url"
              style="width: 100%; padding: 8px 12px;"
              placeholder="whisper-1"
            >
          </div>
          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px;">
            <div>
              <label
                class="vs-eyebrow"
                style="display: block; margin-bottom: 6px;"
              >云端 ASR API Base</label>
              <input
                id="asr_api_base"
                v-model="form.asr_api_base"
                type="text"
                class="vs-url"
                style="width: 100%; padding: 8px 12px;"
                placeholder="https://api.openai.com/v1"
              >
            </div>
            <div>
              <label
                class="vs-eyebrow"
                style="display: block; margin-bottom: 6px;"
              >云端 ASR API Key</label>
              <div style="display: flex; align-items: center; gap: 8px;">
                <input
                  id="asr_api_key"
                  v-model="form.asr_api_key"
                  type="password"
                  class="vs-url"
                  style="flex: 1; padding: 8px 12px;"
                  placeholder="保存在浏览器本地"
                >
                <span
                  v-if="form.asr_api_key"
                  style="font-size: 11px; color: var(--accent); white-space: nowrap;"
                >✓ 已配置</span>
              </div>
            </div>
          </div>
        </div>
```

保留现有 `watch(() => form.asr_backend, …)` 不动——它已处理:切 cloud 且当前模型是本地预设 → 重置 `whisper-1`;切本地引擎且模型不在允许集合 → 重置引擎默认值。

- [ ] **Step 5: 跑测试确认通过**

Run: `npx vitest run frontend/src/components/__tests__/SettingsPanel.spec.js -t "ASR 卡片结构"`
Expected: 4 个用例全过。

- [ ] **Step 6: 全量 + lint + commit**

```bash
npm test
npx eslint frontend/src
git add frontend/src/components/SettingsPanel.vue frontend/src/components/__tests__/SettingsPanel.spec.js
git commit -m "feat(settings): ASR card local/cloud segmented structure"
```

Expected: `npm test` 全绿(385 passed = 381 + 4 新增)。

---

### Task 2: 模型下拉状态标记 + 选中项状态行

**Files:**
- Modify: `frontend/src/components/SettingsPanel.vue`(加 label/status 辅助;模型下拉用 `asrOptionLabel`;本地块内加状态行)
- Test: `frontend/src/components/__tests__/SettingsPanel.spec.js`

**Interfaces:**
- Consumes: Task 1 的 `isCloud`/`asr-local-fields`/`#asr_model` 下拉;现有 `storeModels`/`MODEL_STATUS_LABELS`/`modelStatusColor`/`fmtBytes`/`onInstallModel(id)`/`onRemoveModel(id)`。
- Produces: `storeModelIdFor(backend, model)`、`selectedStoreModel`(computed)、`asrOptionLabel(backend, option)`;模板 `.asr-model-status` 状态行。

- [ ] **Step 1: 写失败测试**

在 `frontend/src/components/__tests__/SettingsPanel.spec.js` 末尾追加 describe:

```js
describe("SettingsPanel ASR 模型状态行", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    Element.prototype.scrollIntoView = vi.fn();
    getProviders.mockReturnValue([MOCK_PROVIDER]);
    getActiveProvider.mockReturnValue(MOCK_PROVIDER);
    listStoreModels.mockResolvedValue({ models: [], total_bytes: 0, models_dir: "" });
  });

  it("模型下拉选项带状态标记", async () => {
    listStoreModels.mockResolvedValue({
      models: [
        { id: "whisper-tiny", backend: "faster-whisper", status: "not_installed", installed_bytes: 0, expected_bytes: 78207087, progress: null, error: null },
        { id: "whisper-base", backend: "faster-whisper", status: "installed", installed_bytes: 147887230, expected_bytes: 147886409, progress: null, error: null },
        { id: "whisper-small", backend: "faster-whisper", status: "installing", installed_bytes: 100, expected_bytes: 486215847, progress: 0.42, error: null },
      ],
      total_bytes: 0,
      models_dir: "",
    });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    const labels = wrapper.findAll("#asr_model option").map((o) => o.element.textContent);
    expect(labels[0]).toContain("tiny");
    expect(labels[0]).toContain("未安装");
    expect(labels[1]).toContain("已安装");
    expect(labels[2]).toContain("安装中 42%");
  });

  it("选中已安装模型显示状态行与删除按钮", async () => {
    listStoreModels.mockResolvedValue({
      models: [
        { id: "whisper-base", backend: "faster-whisper", status: "installed", installed_bytes: 147887230, expected_bytes: 147886409, progress: null, error: null },
      ],
      total_bytes: 0,
      models_dir: "",
    });
    removeStoreModel.mockResolvedValue({ status: "ok" });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    const status = wrapper.find(".asr-model-status");
    expect(status.exists()).toBe(true);
    expect(status.text()).toContain("已安装");
    const btn = status.findAll("button").find((b) => b.text() === "删除");
    expect(btn).toBeDefined();
    await btn.trigger("click");
    await flushPromises();
    expect(removeStoreModel).toHaveBeenCalledWith("whisper-base");
  });

  it("选中未安装模型显示安装按钮并触发安装", async () => {
    listStoreModels.mockResolvedValue({
      models: [
        { id: "whisper-base", backend: "faster-whisper", status: "not_installed", installed_bytes: 0, expected_bytes: 147886409, progress: null, error: null },
      ],
      total_bytes: 0,
      models_dir: "",
    });
    installStoreModel.mockResolvedValue({ status: "started" });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    const status = wrapper.find(".asr-model-status");
    expect(status.exists()).toBe(true);
    const btn = status.findAll("button").find((b) => b.text() === "安装");
    expect(btn).toBeDefined();
    await btn.trigger("click");
    await flushPromises();
    expect(installStoreModel).toHaveBeenCalledWith("whisper-base");
    expect(listStoreModels).toHaveBeenCalled();
  });

  it("安装中显示进度百分比且无按钮", async () => {
    listStoreModels.mockResolvedValue({
      models: [
        { id: "whisper-base", backend: "faster-whisper", status: "installing", installed_bytes: 50, expected_bytes: 147886409, progress: 0.42, error: null },
      ],
      total_bytes: 0,
      models_dir: "",
    });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    const status = wrapper.find(".asr-model-status");
    expect(status.text()).toContain("42%");
    expect(status.findAll("button")).toHaveLength(0);
  });

  it("已损坏显示错误文案与重新安装按钮", async () => {
    listStoreModels.mockResolvedValue({
      models: [
        { id: "whisper-base", backend: "faster-whisper", status: "corrupt", installed_bytes: 100, expected_bytes: 147886409, progress: null, error: "下载后校验失败" },
      ],
      total_bytes: 0,
      models_dir: "",
    });
    const wrapper = mountSettingsPanel({ props: { active: true } });
    await flushPromises();
    const status = wrapper.find(".asr-model-status");
    expect(status.text()).toContain("已损坏");
    expect(status.text()).toContain("下载后校验失败");
    const btn = status.findAll("button").find((b) => b.text() === "重新安装");
    expect(btn).toBeDefined();
  });
});
```

- [ ] **Step 2: 跑测试确认失败**

Run: `npx vitest run frontend/src/components/__tests__/SettingsPanel.spec.js -t "ASR 模型状态行"`
Expected: 失败(option 文案没有状态标记;无 `.asr-model-status`)。

- [ ] **Step 3: 实现 script 辅助**

在 Task 1 已加的辅助之后(`setAsrEngine` 之后)追加:

```js
function storeModelIdFor(backend, model) {
  if (backend === "faster-whisper") return `whisper-${model}`;
  if (backend === "funasr") {
    if (model === "paraformer-zh") return "funasr-paraformer-zh";
    if (model === "SenseVoiceSmall") return "funasr-sensevoice-small";
    return `funasr-${model}`;
  }
  return null;
}

const selectedStoreModel = computed(() => {
  if (isCloud.value) return null;
  const id = storeModelIdFor(form.asr_backend, form.asr_model);
  if (!id) return null;
  return storeModels.value.find((m) => m.id === id) || null;
});

function asrOptionLabel(backend, option) {
  const m = storeModels.value.find((x) => x.id === storeModelIdFor(backend, option.value));
  if (!m) return option.label;
  const statusLabel = MODEL_STATUS_LABELS[m.status] || m.status;
  if (m.status === "installing") {
    return `${option.label} · 安装中 ${Math.round((m.progress || 0) * 100)}%`;
  }
  const size = m.status === "installed" ? fmtBytes(m.installed_bytes) : fmtBytes(m.expected_bytes);
  return `${option.label} · ${statusLabel} (${size})`;
}
```

- [ ] **Step 4: 模板接入状态标记与状态行**

在 `#asr-local-fields` 内的模型 `<option>` 处,把 `{{ option.label }}` 改为:

```html
                {{ asrOptionLabel(form.asr_backend, option) }}
```

在 `#asr-local-fields` 内、`ASR 语言` 的 `<div>` 之后、该容器 `</div>` 之前插入状态行:

```html
          <div
            v-if="selectedStoreModel"
            class="asr-model-status"
            style="display: flex; align-items: center; gap: 10px; flex-wrap: wrap;"
          >
            <span :style="{ color: modelStatusColor(selectedStoreModel.status) }">
              {{ MODEL_STATUS_LABELS[selectedStoreModel.status] || selectedStoreModel.status }}
            </span>
            <span style="color: var(--fg-dim); font-size: 12px;">
              {{ fmtBytes(selectedStoreModel.installed_bytes) }} / {{ fmtBytes(selectedStoreModel.expected_bytes) }}
            </span>
            <template v-if="selectedStoreModel.status === 'installing'">
              <div style="flex: 1; min-width: 80px; height: 6px; background: var(--ink-2); border-radius: 3px; overflow: hidden;">
                <div
                  :style="{
                    width: (selectedStoreModel.progress || 0) * 100 + '%',
                    height: '100%',
                    background: 'var(--accent)',
                  }"
                ></div>
              </div>
              <span style="color: var(--accent); font-size: 12px;">
                {{ Math.round((selectedStoreModel.progress || 0) * 100) }}%
              </span>
            </template>
            <button
              v-else-if="selectedStoreModel.status === 'installed'"
              style="padding: 4px 10px; font-size: 12px; border: 1px solid var(--err); color: var(--err); background: transparent; border-radius: 6px; cursor: pointer;"
              @click="onRemoveModel(selectedStoreModel.id)"
            >删除</button>
            <button
              v-else-if="selectedStoreModel.status === 'not_installed'"
              style="padding: 4px 10px; font-size: 12px; border: 1px solid var(--accent); color: var(--accent); background: transparent; border-radius: 6px; cursor: pointer;"
              @click="onInstallModel(selectedStoreModel.id)"
            >安装</button>
            <button
              v-else
              style="padding: 4px 10px; font-size: 12px; border: 1px solid var(--accent); color: var(--accent); background: transparent; border-radius: 6px; cursor: pointer;"
              @click="onInstallModel(selectedStoreModel.id)"
            >重新安装</button>
            <span
              v-if="selectedStoreModel.error"
              style="color: var(--err); font-size: 12px;"
            >{{ selectedStoreModel.error }}</span>
          </div>
```

- [ ] **Step 5: 跑测试确认通过**

Run: `npx vitest run frontend/src/components/__tests__/SettingsPanel.spec.js -t "ASR 模型状态行"`
Expected: 5 个用例全过。

- [ ] **Step 6: 全量 + lint + commit**

```bash
npm test
npx eslint frontend/src
git add frontend/src/components/SettingsPanel.vue frontend/src/components/__tests__/SettingsPanel.spec.js
git commit -m "feat(settings): ASR model picker status labels and install status line"
```

Expected: `npm test` 全绿(390 passed = 385 + 5 新增)。

---

## Self-Review

**Spec coverage 对照:**
- S1 本地/云端两块互斥 + 引擎分段 + 语言/云端字段重排 → Task 1。
- S2 模型下拉状态标记 + 选中项状态行(徽标/大小/安装/删除/进度条/错误/重新安装) → Task 2。
- 兼容性:后端零改动、`form.*` 值域不变、`watch` 语义保留 → Global Constraints + Task 1 Step 4 说明。
- 测试:结构 4 例 + 状态行 5 例 → Task 1/2;锚点 7 个与 `#sec-models` 不动 → 全量回归覆盖。

**Placeholder scan:** 无 TBD/TODO;每步含完整代码与命令。

**Type consistency:** `storeModelIdFor`/`selectedStoreModel`/`asrOptionLabel` 在共享辅助块与 Task 2 Step 3 定义一致;Task 1 先定义了 `isCloud`/`asrEngine`/`segStyle`/`setAsrMode`/`setAsrEngine`,Task 2 全部复用,签名一致。
