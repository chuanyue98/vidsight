# Workbench Vue Migration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 `legacy-app.js` 剩余的全部职责（工作台内容区、聊天、同步、改写、字幕校对触发、设置弹窗、首页、`showScreen`/路由联动）迁进 Vue，批次结束时删除 `legacy-app.js`。

**Architecture:** 五个新组件（`WorkbenchPanel`/`ChatDrawer`/`RewriteModal`/`SettingsModal`/`HomeScreen`）+ `App.vue` 收编编排状态（`activeScreen`/`currentVideoId`/`libraryItems`/`workbenchData` 等）与函数（`showScreen`/`viewDetail`/`loadLibrary`），`router.js` 改用 `window.__vidsightApp.{showScreen,viewDetail,currentVideoId,isProofreading,proofreadingVideoId}` 而不是散落的 `window.*` 全局。

**Tech Stack:** Vue 3 `<script setup>`、Vitest + @vue/test-utils、现有 `lib/api.js`/`lib/ui.js`/`lib/content.js`/`lib/debug.js`、`readingBridge`/`libraryBridge`/`processingBridge`。

**Spec:** `docs/superpowers/specs/2026-07-08-workbench-vue-migration-design.md`

## Global Constraints

- 行为必须与现状逐字段一致：文案、状态判断、错误处理、checkbox 默认值规则等，除非本计划明确标注为"有意简化"。
- 播放器嵌入渲染改为声明式模板（`v-if`/`v-show` 按 `playerKind` 分支），不复刻原来手写 `createElement`/`innerHTML` 的命令式写法——Vue 的条件渲染本身就能安全达到同样效果，且更可测。
- 章节/亮点/标签/思考渲染同样改声明式 `v-for`，不再拼 `innerHTML` 字符串；`escapeHtml` 调用全部去掉（Vue 模板插值自动转义）。ChatDrawer 里两处历史上就用 `innerHTML` 展示的气泡（含"思考中..."的行内样式、多行答案的 `<br>` 换行）保留 `v-html` + 手动 `escapeHtml`，因为这是本批唯一一处删除 `escapeHtml` 会导致多行渲染真实回归的地方。
- `showScreen` 里原有的"任何屏幕切换都清除设置按钮 active 类"的逻辑不再保留——现在设置按钮的 `active` 直接绑定 `settingsOpen`（弹窗打开状态本身），这是一处小的有意简化：原代码从两个互不同步的地方（`showScreen` 清除、`toggleSettings` 设置）驱动同一个 class，属于搬迁时顺手清理的历史小噪声，不影响任何用户可见功能（设置弹窗自身的 z-index 已经盖住整个界面）。
- `readingBridge.activeTab` 字段整批删除：唯一的读写双方（`legacy-app.js` 写、`App.vue` 转发给 `ReadingPanel` 的 prop）都在本批消失——`WorkbenchPanel` 直接把自己的本地 `activeTab` ref 作为 prop 传给内嵌的 `ReadingPanel`，不再需要通过 bridge 中转。
- 所有 bridge 回调用可选链调用。
- 迁移后必须 `npm run build` 重建 `web/static` 并一并提交（CI 强制校验构建产物与源码一致）。
- 测试命令：前端 `npm run test`，后端 `./run_tests.sh`。
- 每个新组件一个 `__tests__/*.spec.js`；`App.spec.js`/`router.spec.js` 在本计划里整体重写对应部分。

---

### Task 1: HomeScreen 组件

**Files:**
- Create: `frontend/src/components/HomeScreen.vue`
- Test: `frontend/src/components/__tests__/HomeScreen.spec.js`

**Interfaces:**
- Consumes: `lib/content.js` 的 `contentTypeLabel`/`displayTitle`/`firstImage`/`formatDate`/`formatDuration`/`isDocumentItem`/`platformLabel`。
- Produces: `HomeScreen.vue`，props `items: Array`（完整历史列表）、`total: Number`（总数，用于"最近解析"计数文案）；emits `parse(url)`、`upload(file)`、`open(id)`。

- [ ] **Step 1: 写测试**

`frontend/src/components/__tests__/HomeScreen.spec.js`：

```js
import { describe, it, expect } from "vitest";
import { mount } from "@vue/test-utils";
import HomeScreen from "../HomeScreen.vue";

const ITEM = {
  id: "v1",
  title: "示例视频",
  platform: "bilibili",
  owner: "up主",
  duration: 125,
  created_at: "2026-01-01T00:00:00Z",
  images: [],
};

describe("HomeScreen", () => {
  it("shows the empty message when items is empty", () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    expect(wrapper.text()).toContain("暂无历史记录");
  });

  it("renders up to 3 recent cards and the total count label (not the loaded-batch length)", () => {
    const items = [ITEM, { ...ITEM, id: "v2" }, { ...ITEM, id: "v3" }, { ...ITEM, id: "v4" }];
    const wrapper = mount(HomeScreen, { props: { items, total: 42 } });
    expect(wrapper.findAll(".vs-recent-card")).toHaveLength(3);
    expect(wrapper.get("#recent-count-label").text()).toBe("共 42 条");
  });

  it("clicking a recent card emits open with the item id", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [ITEM], total: 1 } });
    await wrapper.get(".vs-recent-card").trigger("click");
    expect(wrapper.emitted("open")).toEqual([["v1"]]);
  });

  it("clicking a source chip fills the url input", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    await wrapper.get(".vs-srcchip").trigger("click");
    expect(wrapper.get("#home-url-input").element.value).toBe("https://www.bilibili.com/video/BV1xK4y1A7Wz");
  });

  it("pressing Enter in the url input emits parse with the trimmed value", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    const input = wrapper.get("#home-url-input");
    await input.setValue("  https://example.com/x  ");
    await input.trigger("keydown", { key: "Enter" });
    expect(wrapper.emitted("parse")).toEqual([["https://example.com/x"]]);
  });

  it("clicking the parse button emits parse", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    await wrapper.get("#home-url-input").setValue("https://example.com/y");
    await wrapper.get("#btn-home-parse").trigger("click");
    expect(wrapper.emitted("parse")).toEqual([["https://example.com/y"]]);
  });

  it("dropping a file emits upload with the file", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    const file = new File(["x"], "clip.mp4");
    await wrapper.get("#home-drop-zone").trigger("drop", { dataTransfer: { files: [file] } });
    expect(wrapper.emitted("upload")).toEqual([[file]]);
  });

  it("selecting a file via the hidden input emits upload with the file", async () => {
    const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
    const file = new File(["x"], "clip.mp4");
    const input = wrapper.get("#local-file-input").element;
    Object.defineProperty(input, "files", { value: [file], configurable: true });
    await wrapper.get("#local-file-input").trigger("change");
    expect(wrapper.emitted("upload")).toEqual([[file]]);
  });
});
```

- [ ] **Step 2: 跑测试确认失败**

Run: `npm run test -- frontend/src/components/__tests__/HomeScreen.spec.js`
Expected: FAIL（`HomeScreen.vue` 不存在）

- [ ] **Step 3: 写 HomeScreen.vue**

`frontend/src/components/HomeScreen.vue`：

```vue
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

const SOURCE_CHIPS = [
  { label: "B站", url: "https://www.bilibili.com/video/BV1xK4y1A7Wz" },
  { label: "YouTube", url: "https://youtu.be/8x3aT4xfH0w" },
  { label: "抖音", url: "https://www.tiktok.com/@vidsight/video/12345" },
  { label: "小红书", url: "https://www.xiaohongshu.com/explore/12345" },
];

const recentItems = computed(() => props.items.slice(0, 3));

function onParseClick() {
  emit("parse", url.value.trim());
}

function onUrlKeydown(e) {
  if (e.key === "Enter") emit("parse", url.value.trim());
}

function onDrop(e) {
  dropHover.value = false;
  if (e.dataTransfer.files.length) emit("upload", e.dataTransfer.files[0]);
}

function onFileChange() {
  if (fileInputRef.value.files.length) emit("upload", fileInputRef.value.files[0]);
}
</script>

<template>
  <div class="inner">
      <span class="vs-eyebrow">新建解析</span>
      <h1>把任意视频，<br />变成可检索的知识。</h1>
      <p class="lead">粘贴 B站 / YouTube / 抖音 / 小红书 链接，或上传本地文件。vidsight 会转写、分段，并生成可追问的结构化总结。</p>

      <div class="vs-url-lg" id="home-url-box" :class="{ focus: urlFocused }">
          <span class="pfx" id="home-url-pfx">▸</span>
          <input id="home-url-input" v-model="url" type="text" placeholder="https://www.bilibili.com/video/…" spellcheck="false" @focus="urlFocused = true" @blur="urlFocused = false" @keydown="onUrlKeydown" />
          <button class="vs-btn primary lg" id="btn-home-parse" @click="onParseClick">
              解析
              <span class="material-symbols-outlined mi-sm" style="margin-left: 4px;">arrow_forward</span>
          </button>
      </div>

      <div class="vs-srcrow">
          <span class="vs-eyebrow" style="font-size: 9.5px;">来源</span>
          <button v-for="chip in SOURCE_CHIPS" :key="chip.label" class="vs-srcchip" @click="url = chip.url">{{ chip.label }}</button>
      </div>

      <div class="vs-drop" id="home-drop-zone" :class="{ hover: dropHover }" @click="fileInputRef?.click()" @dragover.prevent="dropHover = true" @dragleave="dropHover = false" @drop.prevent="onDrop">
          <span class="material-symbols-outlined mi-md" style="color: var(--fg-muted);">upload</span>
          <span id="drop-text">拖拽本地视频 / 音频文件到此，或点击选择 · 支持 mp4 / mov / mp3</span>
          <input type="file" id="local-file-input" class="hidden" accept="video/*,audio/*" ref="fileInputRef" @change="onFileChange" />
      </div>

      <div class="vs-recent">
          <div style="display: flex; align-items: center; gap: 8px;">
              <span class="vs-eyebrow">最近解析</span>
              <span class="vs-mono" id="recent-count-label" style="font-size: 10px; color: var(--fg-subtle); marginLeft: auto;">共 {{ total }} 条</span>
          </div>
          <div class="grid" id="recent-grid">
              <div v-if="items.length === 0" style="grid-column: 1/-1; padding: 20px; color:var(--fg-muted); font-size:12px; border:1px dashed var(--line); border-radius:8px; text-align:center;">暂无历史记录</div>
              <button v-for="item in recentItems" :key="item.id" class="vs-recent-card" @click="emit('open', item.id)">
                  <div class="thumb">
                      <img v-if="firstImage(item)" :src="firstImage(item)" style="width:100%; height:100%; object-fit:cover; opacity:0.8;" />
                      <div v-else style="font-family:var(--font-mono); color:var(--fg-disabled); font-size:12px;">{{ platformLabel(item) }}</div>
                      <span class="pill">{{ isDocumentItem(item) ? contentTypeLabel(item) : formatDuration(item.duration) }}</span>
                  </div>
                  <div class="rt">{{ displayTitle(item) }}</div>
                  <div class="rm">{{ formatDate(item.created_at) }} · {{ platformLabel(item) }}</div>
              </button>
          </div>
      </div>
  </div>
</template>
```

- [ ] **Step 4: 跑测试确认通过**

Run: `npm run test -- frontend/src/components/__tests__/HomeScreen.spec.js`
Expected: PASS（8 tests）

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/HomeScreen.vue frontend/src/components/__tests__/HomeScreen.spec.js
git commit -m "feat: add HomeScreen component"
```

---

### Task 2: SettingsModal 组件

**Files:**
- Create: `frontend/src/components/SettingsModal.vue`
- Test: `frontend/src/components/__tests__/SettingsModal.spec.js`

**Interfaces:**
- Consumes: `lib/ui.js` 的 `notify`。
- Produces: `SettingsModal.vue`，props `open: Boolean`；emits `close`。纯 `localStorage` 表单绑定，不依赖 `currentVideoId`。

- [ ] **Step 1: 写测试**

`frontend/src/components/__tests__/SettingsModal.spec.js`：

```js
import { describe, it, expect, beforeEach, vi } from "vitest";
import { mount } from "@vue/test-utils";
import SettingsModal from "../SettingsModal.vue";

vi.mock("../../lib/ui.js", () => ({ notify: vi.fn() }));
import { notify } from "../../lib/ui.js";

describe("SettingsModal", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
  });

  it("does not render when closed", () => {
    const wrapper = mount(SettingsModal, { props: { open: false } });
    expect(wrapper.find("#settings-modal").exists()).toBe(false);
  });

  it("defaults use_llm/allow_asr to checked and allow_archive/sync_on_complete to unchecked when nothing is stored", () => {
    const wrapper = mount(SettingsModal, { props: { open: true } });
    expect(wrapper.get("#use_llm").element.checked).toBe(true);
    expect(wrapper.get("#allow_asr").element.checked).toBe(true);
    expect(wrapper.get("#allow_archive").element.checked).toBe(false);
    expect(wrapper.get("#sync_on_complete").element.checked).toBe(false);
  });

  it("loads stored values into the form when opened", () => {
    localStorage.setItem("api_base", "https://custom.example/v1");
    localStorage.setItem("allow_asr", "false");
    localStorage.setItem("allow_archive", "true");
    const wrapper = mount(SettingsModal, { props: { open: true } });
    expect(wrapper.get("#api_base").element.value).toBe("https://custom.example/v1");
    expect(wrapper.get("#allow_asr").element.checked).toBe(false);
    expect(wrapper.get("#allow_archive").element.checked).toBe(true);
  });

  it("reloads from localStorage every time it is re-opened", async () => {
    const wrapper = mount(SettingsModal, { props: { open: false } });
    localStorage.setItem("model", "gpt-x");
    await wrapper.setProps({ open: true });
    expect(wrapper.get("#model").element.value).toBe("gpt-x");
  });

  it("saving writes every field back to localStorage, notifies, and emits close", async () => {
    const wrapper = mount(SettingsModal, { props: { open: true } });
    await wrapper.get("#api_base").setValue("https://new.example/v1");
    await wrapper.get("#allow_archive").setValue(true);
    await wrapper.get("#btn-settings-save").trigger("click");

    expect(localStorage.getItem("api_base")).toBe("https://new.example/v1");
    expect(localStorage.getItem("allow_archive")).toBe("true");
    expect(notify).toHaveBeenCalledWith("配置已保存", "success");
    expect(wrapper.emitted("close")).toHaveLength(1);
  });

  it("close button emits close without saving", async () => {
    const wrapper = mount(SettingsModal, { props: { open: true } });
    await wrapper.get("#btn-settings-close").trigger("click");
    expect(wrapper.emitted("close")).toHaveLength(1);
    expect(localStorage.getItem("api_base")).toBeNull();
  });
});
```

- [ ] **Step 2: 跑测试确认失败**

Run: `npm run test -- frontend/src/components/__tests__/SettingsModal.spec.js`
Expected: FAIL（`SettingsModal.vue` 不存在）

- [ ] **Step 3: 写 SettingsModal.vue**

`frontend/src/components/SettingsModal.vue`：

```vue
<script setup>
import { reactive, watch } from "vue";
import { notify } from "../lib/ui.js";

const props = defineProps({
  open: { type: Boolean, default: false },
});
const emit = defineEmits(["close"]);

const FIELD_DEFAULTS = {
  api_base: "", api_key: "", model: "", temperature: "", asr_model: "base", asr_language: "", zhihu_cookies: "",
  use_llm: true, allow_asr: true, allow_archive: false,
  notion_api_key: "", notion_parent_id: "", obsidian_vault_path: "", feishu_app_id: "", feishu_app_secret: "", feishu_folder_token: "",
  sync_on_complete: false,
};
const CHECKBOX_KEYS = ["use_llm", "allow_asr", "allow_archive", "sync_on_complete"];
const DEFAULT_FALSE_CHECKBOXES = ["allow_archive", "sync_on_complete"];

const form = reactive({ ...FIELD_DEFAULTS });

function load() {
  for (const k of Object.keys(FIELD_DEFAULTS)) {
    if (CHECKBOX_KEYS.includes(k)) {
      form[k] = DEFAULT_FALSE_CHECKBOXES.includes(k)
        ? localStorage.getItem(k) === "true"
        : localStorage.getItem(k) !== "false";
    } else {
      form[k] = localStorage.getItem(k) || FIELD_DEFAULTS[k];
    }
  }
}

watch(() => props.open, (v) => { if (v) load(); }, { immediate: true });

function onSave() {
  for (const k of Object.keys(FIELD_DEFAULTS)) {
    localStorage.setItem(k, CHECKBOX_KEYS.includes(k) ? String(form[k]) : form[k]);
  }
  notify("配置已保存", "success");
  emit("close");
}
</script>

<template>
  <div v-if="open" id="settings-modal" class="vs-screen" style="position: absolute; inset: 0; background: rgba(0,0,0,0.8); z-index: 100; display: flex; align-items: center; justify-content: center; backdrop-filter: blur(4px);">
      <div class="vs-card" style="width: 100%; max-width: 480px; padding: 24px; display: flex; flex-direction: column; gap: 20px; box-shadow: var(--sh-4);">
          <div style="display: flex; align-items: center; gap: 12px; margin-bottom: 8px;">
              <span class="material-symbols-outlined" style="color: var(--accent);">settings</span>
              <h2 style="font-size: 18px; font-weight: 600;">系统配置</h2>
              <button class="vs-btn ghost icon" style="margin-left: auto;" id="btn-settings-close" @click="emit('close')"><span class="material-symbols-outlined mi-sm">close</span></button>
          </div>

          <div style="display: flex; flex-direction: column; gap: 14px; max-height: 50vh; overflow-y: auto; padding-right: 6px;">
              <div>
                  <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">LLM API Base</label>
                  <input id="api_base" v-model="form.api_base" type="text" class="vs-url" style="width: 100%; padding: 8px 12px;" placeholder="https://api.deepseek.com/v1" />
              </div>
              <div>
                  <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">LLM API Key</label>
                  <input id="api_key" v-model="form.api_key" type="password" class="vs-url" style="width: 100%; padding: 8px 12px;" placeholder="保存在浏览器本地" />
              </div>
              <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px;">
                  <div>
                      <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">模型名称</label>
                      <input id="model" v-model="form.model" type="text" class="vs-url" style="width: 100%; padding: 8px 12px;" placeholder="deepseek-chat" />
                  </div>
                  <div>
                      <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">温度 (Temp)</label>
                      <input id="temperature" v-model="form.temperature" type="number" step="0.1" class="vs-url" style="width: 100%; padding: 8px 12px;" placeholder="0.2" />
                  </div>
              </div>
              <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px;">
                  <div>
                      <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">ASR 模型 (Whisper)</label>
                      <select id="asr_model" v-model="form.asr_model" class="vs-url" style="width: 100%; padding: 8px 12px; background: var(--ink-2); color: var(--fg);">
                          <option value="tiny">tiny</option>
                          <option value="base">base</option>
                          <option value="small">small</option>
                          <option value="medium">medium</option>
                      </select>
                  </div>
                  <div>
                      <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">ASR 语言</label>
                      <input id="asr_language" v-model="form.asr_language" type="text" class="vs-url" style="width: 100%; padding: 8px 12px;" placeholder="Chinese" />
                  </div>
              </div>

              <div>
                  <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">Zhihu Cookies (可选)</label>
                  <textarea id="zhihu_cookies" v-model="form.zhihu_cookies" class="vs-url" rows="4" style="width: 100%; padding: 8px 12px; resize: vertical; font-family: monospace; font-size: 12px;" placeholder="粘贴浏览器导出的 Cookie：支持 Netscape 文件格式，或 name=value; name2=value2 字符串"></textarea>
              </div>

              <div style="display: flex; flex-direction: column; gap: 10px; margin-top: 4px;">
                  <label style="display: flex; align-items: center; gap: 10px; cursor: pointer;">
                      <input type="checkbox" id="use_llm" v-model="form.use_llm" style="accent-color: var(--accent);" />
                      <span style="font-size: 13px; color: var(--fg);">启用 LLM 智能总结</span>
                  </label>
                  <label style="display: flex; align-items: center; gap: 10px; cursor: pointer;">
                      <input type="checkbox" id="allow_asr" v-model="form.allow_asr" style="accent-color: var(--accent);" />
                      <span style="font-size: 13px; color: var(--fg);">允许本地转写 (ASR)</span>
                  </label>
                  <label style="display: flex; align-items: center; gap: 10px; cursor: pointer;">
                      <input type="checkbox" id="allow_archive" v-model="form.allow_archive" style="accent-color: var(--accent);" />
                      <span style="font-size: 13px; color: var(--fg); font-weight: 600; color: var(--accent);">开启原始数据归档 (视频/图片/弹幕)</span>
                  </label>
              </div>

              <div style="border-top: 1px solid var(--line); padding-top: 12px; margin-top: 6px;">
                  <h3 style="font-size: 13px; font-weight: 600; margin-bottom: 10px; color: var(--fg);">笔记自动同步</h3>
                  <div style="display: flex; flex-direction: column; gap: 10px;">
                      <div>
                          <label class="vs-eyebrow" style="display: block; margin-bottom: 4px;">Notion API Key</label>
                          <input id="notion_api_key" v-model="form.notion_api_key" type="password" class="vs-url" style="width: 100%; padding: 6px 10px;" placeholder="secret_..." />
                      </div>
                      <div>
                          <label class="vs-eyebrow" style="display: block; margin-bottom: 4px;">Notion Database/Page ID</label>
                          <input id="notion_parent_id" v-model="form.notion_parent_id" type="text" class="vs-url" style="width: 100%; padding: 6px 10px;" placeholder="输入 32 位 Notion ID" />
                      </div>
                      <div>
                          <label class="vs-eyebrow" style="display: block; margin-bottom: 4px;">Obsidian Vault 路径</label>
                          <input id="obsidian_vault_path" v-model="form.obsidian_vault_path" type="text" class="vs-url" style="width: 100%; padding: 6px 10px;" placeholder="例如: /Users/username/Obsidian/Vault" />
                      </div>
                      <div>
                          <label class="vs-eyebrow" style="display: block; margin-bottom: 4px;">飞书 App ID</label>
                          <input id="feishu_app_id" v-model="form.feishu_app_id" type="password" class="vs-url" style="width: 100%; padding: 6px 10px;" placeholder="cli_..." />
                      </div>
                      <div>
                          <label class="vs-eyebrow" style="display: block; margin-bottom: 4px;">飞书 App Secret</label>
                          <input id="feishu_app_secret" v-model="form.feishu_app_secret" type="password" class="vs-url" style="width: 100%; padding: 6px 10px;" placeholder="App 密钥" />
                      </div>
                      <div>
                          <label class="vs-eyebrow" style="display: block; margin-bottom: 4px;">飞书 文件夹 Token (可选)</label>
                          <input id="feishu_folder_token" v-model="form.feishu_folder_token" type="text" class="vs-url" style="width: 100%; padding: 6px 10px;" placeholder="新建文档所在的文件夹 Token" />
                      </div>
                      <label style="display: flex; align-items: center; gap: 10px; cursor: pointer; margin-top: 4px;">
                          <input type="checkbox" id="sync_on_complete" v-model="form.sync_on_complete" style="accent-color: var(--accent);" />
                          <span style="font-size: 13px; color: var(--accent); font-weight: 600;">解析完成后自动同步笔记</span>
                      </label>
                  </div>
              </div>
          </div>

          <div style="border-top: 1px solid var(--line); padding-top: 14px; margin-top: 6px;">
              <button class="vs-btn primary" style="width: 100%; justify-content: center;" id="btn-settings-save" @click="onSave">
                  保存配置
              </button>
          </div>
      </div>
  </div>
</template>
```

- [ ] **Step 4: 跑测试确认通过**

Run: `npm run test -- frontend/src/components/__tests__/SettingsModal.spec.js`
Expected: PASS（6 tests）

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/SettingsModal.vue frontend/src/components/__tests__/SettingsModal.spec.js
git commit -m "feat: add SettingsModal component"
```

---

### Task 3: RewriteModal 组件

**Files:**
- Create: `frontend/src/components/RewriteModal.vue`
- Test: `frontend/src/components/__tests__/RewriteModal.spec.js`

**Interfaces:**
- Consumes: `lib/api.js` 的 `rewriteSummary(id, payload)`；`lib/ui.js` 的 `notify`。
- Produces: `RewriteModal.vue`，props `videoId`、`open: Boolean`；emits `close`、`success`。

- [ ] **Step 1: 写测试**

`frontend/src/components/__tests__/RewriteModal.spec.js`：

```js
import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import RewriteModal from "../RewriteModal.vue";

vi.mock("../../lib/api.js", () => ({ rewriteSummary: vi.fn() }));
vi.mock("../../lib/ui.js", () => ({ notify: vi.fn() }));
import { rewriteSummary } from "../../lib/api.js";
import { notify } from "../../lib/ui.js";

describe("RewriteModal", () => {
  beforeEach(() => vi.clearAllMocks());

  it("does not render when closed", () => {
    const wrapper = mount(RewriteModal, { props: { open: false, videoId: "v1" } });
    expect(wrapper.find("#rewrite-modal").exists()).toBe(false);
  });

  it("submit does nothing without a videoId", async () => {
    const wrapper = mount(RewriteModal, { props: { open: true, videoId: null } });
    await wrapper.get("#btn-rewrite-submit").trigger("click");
    expect(rewriteSummary).not.toHaveBeenCalled();
  });

  it("submits style and custom prompt, notifies, and emits success on ok status", async () => {
    rewriteSummary.mockResolvedValue({ status: "ok" });
    const wrapper = mount(RewriteModal, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#rewrite_style").setValue("concise");
    await wrapper.get("#rewrite_custom_prompt").setValue("突出要点");
    await wrapper.get("#btn-rewrite-submit").trigger("click");
    await flushPromises();

    expect(rewriteSummary).toHaveBeenCalledWith("v1", { style: "concise", custom_prompt: "突出要点" });
    expect(notify).toHaveBeenCalledWith("改写成功", "success");
    expect(wrapper.emitted("success")).toHaveLength(1);
  });

  it("notifies failure and does not emit success when status is not ok", async () => {
    rewriteSummary.mockResolvedValue({ status: "error" });
    const wrapper = mount(RewriteModal, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#btn-rewrite-submit").trigger("click");
    await flushPromises();

    expect(notify).toHaveBeenCalledWith("改写失败", "error");
    expect(wrapper.emitted("success")).toBeUndefined();
  });

  it("notifies an error message when the request rejects", async () => {
    rewriteSummary.mockRejectedValue(new Error("网络错误"));
    const wrapper = mount(RewriteModal, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#btn-rewrite-submit").trigger("click");
    await flushPromises();

    expect(notify).toHaveBeenCalledWith("改写错误: 网络错误", "error");
  });

  it("close button emits close", async () => {
    const wrapper = mount(RewriteModal, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#btn-rewrite-close").trigger("click");
    expect(wrapper.emitted("close")).toHaveLength(1);
  });
});
```

- [ ] **Step 2: 跑测试确认失败**

Run: `npm run test -- frontend/src/components/__tests__/RewriteModal.spec.js`
Expected: FAIL（`RewriteModal.vue` 不存在）

- [ ] **Step 3: 写 RewriteModal.vue**

`frontend/src/components/RewriteModal.vue`：

```vue
<script setup>
import { ref } from "vue";
import { rewriteSummary } from "../lib/api.js";
import { notify } from "../lib/ui.js";

const props = defineProps({
  videoId: { type: [String, Number], default: null },
  open: { type: Boolean, default: false },
});
const emit = defineEmits(["close", "success"]);

const style = ref("professional");
const customPrompt = ref("");
const submitting = ref(false);

async function onSubmit() {
  if (!props.videoId) return;
  submitting.value = true;
  try {
    const res = await rewriteSummary(props.videoId, { style: style.value, custom_prompt: customPrompt.value });
    if (res.status === "ok") {
      notify("改写成功", "success");
      emit("success");
    } else {
      notify("改写失败", "error");
    }
  } catch (err) {
    notify(`改写错误: ${err.message}`, "error");
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <div v-if="open" id="rewrite-modal" class="vs-screen" style="position: absolute; inset: 0; background: rgba(0,0,0,0.8); z-index: 101; display: flex; align-items: center; justify-content: center; backdrop-filter: blur(4px);">
      <div class="vs-card" style="width: 100%; max-width: 400px; padding: 20px; display: flex; flex-direction: column; gap: 16px; box-shadow: var(--sh-4);">
          <div style="display: flex; align-items: center; gap: 10px;">
              <span class="material-symbols-outlined" style="color: var(--accent);">edit_note</span>
              <h2 style="font-size: 16px; font-weight: 600;">AI 总结改写</h2>
              <button class="vs-btn ghost icon" style="margin-left: auto;" id="btn-rewrite-close" @click="emit('close')"><span class="material-symbols-outlined mi-sm">close</span></button>
          </div>
          <div style="display: flex; flex-direction: column; gap: 12px;">
              <div>
                  <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">改写风格</label>
                  <select id="rewrite_style" v-model="style" class="vs-url" style="width: 100%; padding: 8px 12px; background: var(--ink-2); color: var(--fg);">
                      <option value="concise">极简要点 (Concise)</option>
                      <option value="professional">专业深入 (Professional)</option>
                      <option value="colloquial">通俗易懂 (Colloquial)</option>
                      <option value="detailed">详细全面 (Detailed)</option>
                  </select>
              </div>
              <div>
                  <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">自定义指令 (可选)</label>
                  <textarea id="rewrite_custom_prompt" v-model="customPrompt" class="vs-url" rows="3" style="width: 100%; padding: 8px 12px; resize: vertical; font-size: 12px;" placeholder="例如: 突出技术架构细节，使用 Markdown 表格..."></textarea>
              </div>
              <div style="border-top: 1px solid var(--line); padding-top: 12px; margin-top: 6px;">
                  <button class="vs-btn primary" style="width: 100%; justify-content: center;" id="btn-rewrite-submit" :disabled="submitting" @click="onSubmit">
                      <span class="vs-spin" id="rewrite-spinner" v-show="submitting" style="border-top-color: currentColor; margin-right: 6px;"></span>
                      开始改写
                  </button>
              </div>
          </div>
      </div>
  </div>
</template>
```

- [ ] **Step 4: 跑测试确认通过**

Run: `npm run test -- frontend/src/components/__tests__/RewriteModal.spec.js`
Expected: PASS（6 tests）

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/RewriteModal.vue frontend/src/components/__tests__/RewriteModal.spec.js
git commit -m "feat: add RewriteModal component"
```

---

### Task 4: ChatDrawer 组件

**Files:**
- Create: `frontend/src/components/ChatDrawer.vue`
- Test: `frontend/src/components/__tests__/ChatDrawer.spec.js`

**Interfaces:**
- Consumes: `lib/api.js` 的 `askQuestion(id, question, history)`；`lib/content.js` 的 `escapeHtml`；`lib/debug.js` 的 `reportError`。
- Produces: `ChatDrawer.vue`，props `videoId`、`open: Boolean`；emits `close`。

- [ ] **Step 1: 写测试**

`frontend/src/components/__tests__/ChatDrawer.spec.js`：

```js
import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import ChatDrawer from "../ChatDrawer.vue";

vi.mock("../../lib/api.js", () => ({ askQuestion: vi.fn() }));
import { askQuestion } from "../../lib/api.js";

describe("ChatDrawer", () => {
  beforeEach(() => vi.clearAllMocks());

  it("shows the greeting bubble on initial mount", () => {
    const wrapper = mount(ChatDrawer, { props: { open: false, videoId: null } });
    expect(wrapper.text()).toContain("嗨！关于这条记录，你想深入了解什么？");
  });

  it("does nothing when the question is empty", async () => {
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#btn-chat-send").trigger("click");
    expect(askQuestion).not.toHaveBeenCalled();
  });

  it("without a videoId, shows a prompt to open a record first instead of calling the API", async () => {
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: null } });
    await wrapper.get("#chat-input").setValue("你好");
    await wrapper.get("#btn-chat-send").trigger("click");
    expect(askQuestion).not.toHaveBeenCalled();
    expect(wrapper.text()).toContain("请先打开一条记录再开始提问。");
  });

  it("sends a question, renders the answer, and accumulates history for the next call", async () => {
    askQuestion.mockResolvedValue({ answer: "这是答案" });
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#chat-input").setValue("这是什么？");
    await wrapper.get("#btn-chat-send").trigger("click");
    await flushPromises();

    expect(askQuestion).toHaveBeenCalledWith("v1", "这是什么？", []);
    expect(wrapper.text()).toContain("这是答案");
    expect(wrapper.get("#chat-input").element.value).toBe("");

    askQuestion.mockResolvedValue({ answer: "第二个答案" });
    await wrapper.get("#chat-input").setValue("追问");
    await wrapper.get("#btn-chat-send").trigger("click");
    await flushPromises();

    expect(askQuestion).toHaveBeenLastCalledWith("v1", "追问", [
      { role: "user", content: "这是什么？" },
      { role: "assistant", content: "这是答案" },
    ]);
  });

  it("shows an error bubble when the request rejects", async () => {
    askQuestion.mockRejectedValue(new Error("问答失败了"));
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#chat-input").setValue("问题");
    await wrapper.get("#btn-chat-send").trigger("click");
    await flushPromises();

    expect(wrapper.text()).toContain("问答失败了");
  });

  it("resets the conversation when videoId changes", async () => {
    askQuestion.mockResolvedValue({ answer: "答案" });
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#chat-input").setValue("问题");
    await wrapper.get("#btn-chat-send").trigger("click");
    await flushPromises();
    expect(wrapper.text()).toContain("答案");

    await wrapper.setProps({ videoId: "v2" });
    expect(wrapper.text()).not.toContain("答案");
    expect(wrapper.text()).toContain("嗨！关于这条记录，你想深入了解什么？");
  });

  it("Enter sends the message, Shift+Enter does not", async () => {
    askQuestion.mockResolvedValue({ answer: "ok" });
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    const input = wrapper.get("#chat-input");
    await input.setValue("shift 测试");
    await input.trigger("keydown", { key: "Enter", shiftKey: true });
    expect(askQuestion).not.toHaveBeenCalled();

    await input.setValue("enter 测试");
    await input.trigger("keydown", { key: "Enter" });
    await flushPromises();
    expect(askQuestion).toHaveBeenCalledWith("v1", "enter 测试", []);
  });

  it("close button emits close", async () => {
    const wrapper = mount(ChatDrawer, { props: { open: true, videoId: "v1" } });
    await wrapper.get("#btn-chat-close").trigger("click");
    expect(wrapper.emitted("close")).toHaveLength(1);
  });
});
```

- [ ] **Step 2: 跑测试确认失败**

Run: `npm run test -- frontend/src/components/__tests__/ChatDrawer.spec.js`
Expected: FAIL（`ChatDrawer.vue` 不存在）

- [ ] **Step 3: 写 ChatDrawer.vue**

`frontend/src/components/ChatDrawer.vue`：

```vue
<script setup>
import { ref, watch, nextTick } from "vue";
import { askQuestion } from "../lib/api.js";
import { escapeHtml } from "../lib/content.js";
import { reportError } from "../lib/debug.js";

const props = defineProps({
  videoId: { type: [String, Number], default: null },
  open: { type: Boolean, default: false },
});
const emit = defineEmits(["close"]);

const GREETING_HTML = "嗨！关于这条记录，你想深入了解什么？";

function freshGreeting() {
  return [{ role: "assistant", who: "VIDSIGHT · 刚刚", html: GREETING_HTML }];
}

const messages = ref(freshGreeting());
let chatHistory = [];
const chatBusy = ref(false);
const question = ref("");
const messagesBoxRef = ref(null);
const inputRef = ref(null);

function resetChat() {
  chatHistory = [];
  messages.value = freshGreeting();
}

watch(() => props.videoId, resetChat);

function scrollToBottom() {
  nextTick(() => {
    const el = messagesBoxRef.value;
    if (el) el.scrollTop = el.scrollHeight;
  });
}

function appendBubble(role, html, who = "VIDSIGHT") {
  const msg = { role, who, html };
  messages.value.push(msg);
  scrollToBottom();
  return msg;
}

async function sendChatMessage() {
  if (chatBusy.value) return;
  const q = question.value.trim();
  if (!q) return;
  if (!props.videoId) {
    appendBubble("assistant", "请先打开一条记录再开始提问。");
    return;
  }

  chatBusy.value = true;
  question.value = "";
  appendBubble("user", escapeHtml(q));
  const pending = appendBubble("assistant", '<span style="color:var(--fg-muted);">思考中…</span>');

  try {
    const { answer } = await askQuestion(props.videoId, q, chatHistory);
    const text = (answer || "").trim() || "(模型未返回内容)";
    pending.html = escapeHtml(text).replace(/\n/g, "<br>");
    chatHistory.push({ role: "user", content: q });
    chatHistory.push({ role: "assistant", content: text });
  } catch (err) {
    reportError("[Chat] ask failed", err);
    pending.html = `<span style="color:var(--danger, #e5534b);">${escapeHtml(err.message || "问答失败")}</span>`;
  } finally {
    chatBusy.value = false;
    inputRef.value?.focus();
  }
}

function onKeydown(e) {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    sendChatMessage();
  }
}

watch(() => props.open, (v) => {
  if (v) nextTick(() => inputRef.value?.focus());
});
</script>

<template>
  <aside id="chat-drawer" class="vs-chat" style="width: 356px;" :style="{ display: open ? 'flex' : 'none' }">
    <div class="hd">
      <span class="material-symbols-outlined mi-md" style="color: var(--accent);">bolt</span>
      <div style="flex: 1;">
        <div class="ti">智能问答</div>
        <div class="sub">AI CHAT ASSISTANT</div>
      </div>
      <button class="vs-btn ghost icon" id="btn-chat-close" @click="emit('close')"><span class="material-symbols-outlined mi-sm">close</span></button>
    </div>
    <div class="body" id="chat-messages" ref="messagesBoxRef">
      <div v-for="(m, i) in messages" :key="i" class="msg" :class="{ user: m.role === 'user' }">
        <div v-if="m.role !== 'user'" class="av"><span class="material-symbols-outlined" style="font-size: 14px;">bolt</span></div>
        <div class="bubble">
          <div class="who">{{ m.role === 'user' ? '你' : m.who }}</div>
          <div class="txt" v-html="m.html"></div>
        </div>
      </div>
    </div>
    <div class="compose">
      <div class="row">
        <textarea id="chat-input" ref="inputRef" v-model="question" @keydown="onKeydown" placeholder="输入问题，按回车发送..."></textarea>
        <div class="bar">
          <span class="toggle"><span class="material-symbols-outlined mi-sm">video_library</span> 关联视频</span>
          <div class="right"><button class="vs-btn sm primary" id="btn-chat-send" @click="sendChatMessage">发送</button></div>
        </div>
      </div>
    </div>
  </aside>
</template>
```

- [ ] **Step 4: 跑测试确认通过**

Run: `npm run test -- frontend/src/components/__tests__/ChatDrawer.spec.js`
Expected: PASS（8 tests）

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/ChatDrawer.vue frontend/src/components/__tests__/ChatDrawer.spec.js
git commit -m "feat: add ChatDrawer component"
```

---

### Task 5: WorkbenchPanel 组件（composes ReadingPanel）

**Files:**
- Modify: `frontend/src/lib/readingBridge.js`
- Modify: `frontend/src/lib/__tests__/readingBridge.spec.js`
- Create: `frontend/src/components/WorkbenchPanel.vue`
- Test: `frontend/src/components/__tests__/WorkbenchPanel.spec.js`

**Interfaces:**
- Consumes: `lib/content.js` 的 `formatDate`/`formatDuration`/`isDocument`；`lib/debug.js` 的 `debugLog`；`lib/ui.js` 的 `notify`/`copyToClipboard`/`confirmDialog`（经由内嵌的 `ReadingPanel`）；`lib/api.js` 的 `syncAnalysis`/`getAnalysisConfig`/`proofreadSubtitles`（经由 `ReadingPanel`）；`lib/readingBridge.js`；`ReadingPanel.vue`。
- Produces: `WorkbenchPanel.vue`，props `videoId`、`data: Object|null`（`{video, summary, transcript, archive, procTime}`）；emits `open-chat`、`open-rewrite`、`refresh`；`defineExpose({ requestProofread, updatePlaybackTime, isProofreading, proofreadingVideoId })` 转发给内部 `ReadingPanel`。

- [ ] **Step 1: 从 readingBridge 移除不再需要的 activeTab 字段（先改测试）**

打开 `frontend/src/lib/__tests__/readingBridge.spec.js`，把：

```js
  it("has the expected initial shape", () => {
    expect(readingBridge.transcript).toBeNull();
    expect(readingBridge.videoId).toBeNull();
    expect(readingBridge.activeTab).toBe("summary");
    expect(readingBridge.seekTo).toBeNull();
  });
```

改为：

```js
  it("has the expected initial shape", () => {
    expect(readingBridge.transcript).toBeNull();
    expect(readingBridge.videoId).toBeNull();
    expect(readingBridge.seekTo).toBeNull();
  });
```

- [ ] **Step 2: 跑测试确认这一处失败原因是字段还没删**

Run: `npm run test -- frontend/src/lib/__tests__/readingBridge.spec.js`
Expected: PASS（测试本身没断言 activeTab 存在了，这一步应该已经是绿的——这一步只是先落测试，验证没有引入语法错误）

- [ ] **Step 3: 从 readingBridge.js 删除 activeTab 字段**

打开 `frontend/src/lib/readingBridge.js`，把：

```js
export const readingBridge = reactive({
  transcript: null,
  videoId: null,
  activeTab: "summary",
  seekTo: null,
});
```

改为：

```js
export const readingBridge = reactive({
  transcript: null,
  videoId: null,
  seekTo: null,
});
```

- [ ] **Step 4: 跑测试确认通过**

Run: `npm run test -- frontend/src/lib/__tests__/readingBridge.spec.js`
Expected: PASS（2 tests）

- [ ] **Step 5: 写 WorkbenchPanel 测试**

`frontend/src/components/__tests__/WorkbenchPanel.spec.js`：

```js
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import WorkbenchPanel from "../WorkbenchPanel.vue";
import { readingBridge } from "../../lib/readingBridge.js";

vi.mock("../../lib/ui.js", () => ({
  notify: vi.fn(),
  copyToClipboard: vi.fn(),
  confirmDialog: vi.fn(() => Promise.resolve(true)),
}));
vi.mock("../../lib/api.js", () => ({
  syncAnalysis: vi.fn(),
  getAnalysisConfig: vi.fn(() => ({
    notion_api_key: "", notion_parent_id: "", obsidian_vault_path: "",
    feishu_app_id: "", feishu_app_secret: "", feishu_folder_token: "",
  })),
  proofreadSubtitles: vi.fn(() => Promise.resolve({ status: "ok" })),
}));

import { notify, copyToClipboard, confirmDialog } from "../../lib/ui.js";
import { syncAnalysis, getAnalysisConfig, proofreadSubtitles } from "../../lib/api.js";

const VIDEO_BASE = {
  id: "v1",
  title: "示例标题",
  owner: "up主",
  source: "uploader",
  platform: "bilibili",
  duration: 125,
  embed_url: "https://player.bilibili.com/x.html",
};

const SUMMARY_BASE = {
  overview: "这是摘要内容",
  chapter_outline: [{ timestamp: "00:10", title: "开场", summary: "介绍" }],
  key_points: ["[00:05] 第一个亮点", "没有时间戳的亮点"],
  keywords: ["标签一", "标签二"],
  action_items: ["行动项一"],
  created_at: "2026-01-01T00:00:00Z",
};

function makeData(overrides = {}) {
  return {
    video: { ...VIDEO_BASE, ...(overrides.video || {}) },
    summary: { ...SUMMARY_BASE, ...(overrides.summary || {}) },
    transcript: "transcript" in overrides ? overrides.transcript : { lines: [], line_count: 10 },
    archive: overrides.archive ?? null,
    procTime: overrides.procTime ?? "3.2",
  };
}

let mounted = [];
function mountPanel(props) {
  const wrapper = mount(WorkbenchPanel, { props, attachTo: document.body });
  mounted.push(wrapper);
  return wrapper;
}

describe("WorkbenchPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getAnalysisConfig.mockReturnValue({
      notion_api_key: "", notion_parent_id: "", obsidian_vault_path: "",
      feishu_app_id: "", feishu_app_secret: "", feishu_folder_token: "",
    });
    Element.prototype.scrollIntoView = vi.fn();
    readingBridge.seekTo = null;
    window.open = vi.fn();
  });

  afterEach(() => {
    mounted.forEach((w) => w.unmount());
    mounted = [];
  });

  it("shows placeholder title/duration when data is null", () => {
    const wrapper = mountPanel({ videoId: null, data: null });
    expect(wrapper.get("#wb-title").text()).toBe("未命名视频");
    expect(wrapper.get("#wb-duration").text()).toBe("--:--");
  });

  it("renders video fields and defaults to the summary tab", () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    expect(wrapper.get("#wb-title").text()).toBe("示例标题");
    expect(wrapper.get("#wb-author").text()).toBe("up主");
    expect(wrapper.get(".vs-tab.active").text()).toContain("全文总结");
    expect(wrapper.get("#wb-overview").text()).toBe("这是摘要内容");
  });

  it("switching tabs updates the active tab and toggles summary/reading columns", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get('[data-tab="reading"]').trigger("click");
    expect(wrapper.get('[data-tab="reading"]').classes()).toContain("active");
    expect(wrapper.get("#wb-summary-col").isVisible()).toBe(false);
    expect(wrapper.get("#wb-reading-col").isVisible()).toBe(true);
  });

  it("clicking the chapter tab scrolls the chapters list into view", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get('[data-tab="chapter"]').trigger("click");
    await flushPromises();
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled();
  });

  it("document mode hides the player wrap and duration, and labels the chapter list 目录", () => {
    const wrapper = mountPanel({
      videoId: "v1",
      data: makeData({ video: { content_type: "article" } }),
    });
    expect(wrapper.get("#wb-player-wrap").isVisible()).toBe(false);
    expect(wrapper.get("#wb-duration-wrap").isVisible()).toBe(false);
    expect(wrapper.get("#wb-chap-label").text()).toBe("目录");
  });

  it("renders a local <video> for archived files", () => {
    const wrapper = mountPanel({
      videoId: "v1",
      data: makeData({ archive: { files: [{ type: "video", path: "/archive/v1.mp4" }] } }),
    });
    expect(wrapper.get("#local-video").attributes("src")).toBe("/archive/v1.mp4");
  });

  it("renders a local <video> for xiaohongshu when media_url is present", () => {
    const wrapper = mountPanel({
      videoId: "v1",
      data: makeData({ video: { platform: "xiaohongshu", media_url: "/xhs/v1.mp4" } }),
    });
    expect(wrapper.get("#local-video").attributes("src")).toBe("/xhs/v1.mp4");
  });

  it("shows a blocked-playback message for xiaohongshu without media_url", () => {
    const wrapper = mountPanel({
      videoId: "v1",
      data: makeData({ video: { platform: "xiaohongshu", media_url: null } }),
    });
    expect(wrapper.text()).toContain("小红书视频链接已过期或不可直接播放");
  });

  it("shows a blocked-playback message for douyin", () => {
    const wrapper = mountPanel({
      videoId: "v1",
      data: makeData({ video: { platform: "douyin" } }),
    });
    expect(wrapper.text()).toContain("抖音已限制第三方网页直接播放");
  });

  it("appends enablejsapi=1 to youtube embed URLs", () => {
    const wrapper = mountPanel({
      videoId: "v1",
      data: makeData({ video: { platform: "youtube", embed_url: "https://www.youtube.com/embed/abc" } }),
    });
    expect(wrapper.get("#wb-player").attributes("src")).toBe("https://www.youtube.com/embed/abc?enablejsapi=1");
  });

  it("clicking a chapter with a timestamp seeks via postMessage on the iframe", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    const iframe = wrapper.get("#wb-player").element;
    Object.defineProperty(iframe, "src", { value: "https://player.bilibili.com/x.html", configurable: true });
    iframe.contentWindow = { postMessage: vi.fn() };

    await wrapper.get(".vs-chap").trigger("click");
    expect(iframe.contentWindow.postMessage).toHaveBeenCalledWith({ type: "seek", data: 10 }, "*");
  });

  it("renders highlights, parsing a leading timestamp out of the text", () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    const highlights = wrapper.findAll(".vs-hl");
    expect(highlights[0].find(".idx").text()).toBe("00:05");
    expect(highlights[0].text()).toContain("第一个亮点");
    expect(highlights[1].find(".idx").text()).toBe("02");
    expect(highlights[1].text()).toContain("没有时间戳的亮点");
  });

  it("sync success updates the badge and notifies per-platform success messages", async () => {
    syncAnalysis.mockResolvedValue({ notion: true, obsidian: false, feishu: false });
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-sync").trigger("click");
    await flushPromises();

    expect(notify).toHaveBeenCalledWith("Notion 同步成功", "success");
    expect(wrapper.get("#wb-sync-status-badge").text()).toContain("已同步 Notion");
  });

  it("sync with no matching platforms notifies a neutral message", async () => {
    syncAnalysis.mockResolvedValue({});
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-sync").trigger("click");
    await flushPromises();
    expect(notify).toHaveBeenCalledWith("同步完成，但未检测到有效的配置", "info");
  });

  it("sync failure notifies and marks the badge failed", async () => {
    syncAnalysis.mockRejectedValue(new Error("网络错误"));
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-sync").trigger("click");
    await flushPromises();
    expect(notify).toHaveBeenCalledWith("同步失败: 网络错误", "error");
    expect(wrapper.get("#wb-sync-status-badge").text()).toContain("同步失败");
  });

  it("export buttons open the correct export URL", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-more").trigger("click");
    await wrapper.get("#btn-wb-export-srt").trigger("click");
    expect(window.open).toHaveBeenCalledWith("/api/analyses/v1/export/srt", "_blank");
  });

  it("more-menu closes when clicking outside of it", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-more").trigger("click");
    expect(wrapper.get("#wb-more-menu").classes()).not.toContain("hidden");

    document.body.click();
    await flushPromises();
    expect(wrapper.get("#wb-more-menu").classes()).toContain("hidden");
  });

  it("copy button copies the overview text", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-copy").trigger("click");
    expect(copyToClipboard).toHaveBeenCalledWith("这是摘要内容");
  });

  it("emits open-chat and open-rewrite", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-chat").trigger("click");
    expect(wrapper.emitted("open-chat")).toHaveLength(1);

    await wrapper.get("#btn-wb-more").trigger("click");
    await wrapper.get("#btn-wb-rewrite-menu").trigger("click");
    expect(wrapper.emitted("open-rewrite")).toHaveLength(1);
  });

  it("proofread button calls the nested ReadingPanel's requestProofread and emits refresh", async () => {
    const wrapper = mountPanel({ videoId: "v1", data: makeData() });
    await wrapper.get("#btn-wb-more").trigger("click");
    await wrapper.get("#btn-wb-proofread").trigger("click");
    await flushPromises();

    expect(confirmDialog).toHaveBeenCalledTimes(1);
    expect(proofreadSubtitles).toHaveBeenCalledWith("v1");
    expect(wrapper.emitted("refresh")).toHaveLength(1);
  });

  it("forwards requestProofread/isProofreading/proofreadingVideoId/updatePlaybackTime to the nested ReadingPanel", async () => {
    const wrapper = mountPanel({
      videoId: "v1",
      data: makeData({ transcript: { lines: [{ start: 0, text: "a" }, { start: 5, text: "b" }] } }),
    });
    await wrapper.get('[data-tab="reading"]').trigger("click");

    wrapper.vm.updatePlaybackTime(5);
    await wrapper.vm.$nextTick();
    expect(wrapper.findAll(".vs-paragraph.active")).toHaveLength(1);

    expect(wrapper.vm.isProofreading).toBe(false);
    await wrapper.vm.requestProofread();
    expect(proofreadSubtitles).toHaveBeenCalledWith("v1");
  });
});
```

- [ ] **Step 6: 跑测试确认失败**

Run: `npm run test -- frontend/src/components/__tests__/WorkbenchPanel.spec.js`
Expected: FAIL（`WorkbenchPanel.vue` 不存在）

- [ ] **Step 7: 写 WorkbenchPanel.vue**

`frontend/src/components/WorkbenchPanel.vue`：

```vue
<script setup>
import { ref, computed, watch, onMounted, onUnmounted, nextTick } from "vue";
import { formatDate, formatDuration, isDocument } from "../lib/content.js";
import { debugLog } from "../lib/debug.js";
import { notify, copyToClipboard } from "../lib/ui.js";
import { syncAnalysis, getAnalysisConfig } from "../lib/api.js";
import { readingBridge } from "../lib/readingBridge.js";
import ReadingPanel from "./ReadingPanel.vue";

const props = defineProps({
  videoId: { type: [String, Number], default: null },
  data: { type: Object, default: null },
});
const emit = defineEmits(["open-chat", "open-rewrite", "refresh"]);

const activeTab = ref("summary");
const readingPanelRef = ref(null);
const chaptersListRef = ref(null);
const thoughtsListRef = ref(null);

const video = computed(() => props.data?.video || null);
const summary = computed(() => props.data?.summary || null);
const transcript = computed(() => props.data?.transcript || null);
const archive = computed(() => props.data?.archive || null);
const procTime = computed(() => props.data?.procTime ?? "0.0");
const docMode = computed(() => (video.value ? isDocument(video.value) : false));

function switchTab(tabId) {
  activeTab.value = tabId;
  debugLog("[Workbench] Switch to tab:", tabId);
  if (tabId === "chapter" || tabId === "thinking") {
    nextTick(() => {
      const el = tabId === "chapter" ? chaptersListRef.value : thoughtsListRef.value;
      el?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  }
}

const showSummaryCol = computed(() => ["summary", "chapter", "thinking"].includes(activeTab.value));
const showReadingCol = computed(() => ["reading", "subs"].includes(activeTab.value));

watch(() => props.data, () => { activeTab.value = "summary"; }, { immediate: true });
watch(() => transcript.value, (t) => { readingBridge.transcript = t; }, { immediate: true });
watch(() => props.videoId, (id) => { readingBridge.videoId = id; }, { immediate: true });

// --- Player ---
const playerRef = ref(null);
const embedSrc = ref("about:blank");

function seekTo(seconds) {
  const iframe = playerRef.value;
  const localVideo = document.getElementById("local-video");

  debugLog("[Player] Seeking to:", seconds);

  if (localVideo && localVideo.offsetParent !== null) {
    localVideo.currentTime = seconds;
    localVideo.play().catch(() => {});
    return;
  }

  if (!iframe || !iframe.src || iframe.src === "about:blank") return;

  if (iframe.src.includes("bilibili.com")) {
    iframe.contentWindow.postMessage({ type: "seek", data: seconds }, "*");
  } else if (iframe.src.includes("youtube.com")) {
    iframe.contentWindow.postMessage(JSON.stringify({ event: "command", func: "seekTo", args: [seconds, true] }), "*");
  }
}

readingBridge.seekTo = seekTo;

function parseTimestamp(ts) {
  if (!ts) return 0;
  const parts = ts.split(":").map(Number);
  if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
  if (parts.length === 2) return parts[0] * 60 + parts[1];
  return parts[0] || 0;
}

function onLocalVideoTimeUpdate(e) {
  readingPanelRef.value?.updatePlaybackTime?.(e.target.currentTime);
}

const playerKind = computed(() => {
  if (!video.value) return "iframe";
  if (docMode.value) return "none";
  if (archive.value?.files?.some((f) => f.type === "video")) return "archive-video";
  if (video.value.platform === "xiaohongshu") return video.value.media_url ? "xhs-video" : "xhs-blocked";
  if (video.value.platform === "douyin") return "douyin-blocked";
  return "iframe";
});

const archiveVideoPath = computed(() => archive.value?.files?.find((f) => f.type === "video")?.path || "");

watch(playerKind, (kind) => {
  if (kind !== "iframe") return;
  let url = video.value?.embed_url || "about:blank";
  if (url.includes("youtube.com") && !url.includes("enablejsapi=1")) {
    url += (url.includes("?") ? "&" : "?") + "enablejsapi=1";
  }
  embedSrc.value = url;
}, { immediate: true });

const galleryImages = computed(() => {
  if (docMode.value) return [];
  if (archive.value?.images?.length) return archive.value.images;
  if (video.value?.images?.length) return video.value.images;
  return [];
});

// --- Sync status badge ---
function computeBadge(status, error, platforms) {
  if (!status) return { visible: false };
  if (status === "syncing") return { visible: true, spinning: true, cls: "syncing", text: "同步中...", title: "" };
  if (status === "success") {
    const platLabels = platforms
      ? platforms.split(",").map((p) => (p === "notion" ? "Notion" : p === "obsidian" ? "Obsidian" : p === "feishu" ? "飞书" : p)).join("/")
      : "笔记";
    return { visible: true, spinning: false, cls: "success", icon: "check_circle", text: `已同步 ${platLabels}`, title: "" };
  }
  if (status === "failed") {
    return { visible: true, spinning: false, cls: "failed", icon: "error", text: "同步失败 (悬停看详情)", title: error || "未知错误" };
  }
  return { visible: false };
}

const syncBadge = ref({ visible: false });
watch(() => video.value, (v) => {
  syncBadge.value = v ? computeBadge(v.sync_status, v.sync_error, v.sync_platforms) : { visible: false };
}, { immediate: true });

const syncBadgeStyle = computed(() => {
  const base = { fontSize: "11.5px", padding: "3px 8px", borderRadius: "4px", alignItems: "center", gap: "4px" };
  if (syncBadge.value.cls === "syncing") return { ...base, background: "var(--accent-tint)", color: "var(--accent-hi)", border: "1px solid var(--accent-line)" };
  if (syncBadge.value.cls === "success") return { ...base, background: "rgba(127, 184, 154, 0.12)", color: "var(--ok)", border: "1px solid rgba(127, 184, 154, 0.28)" };
  if (syncBadge.value.cls === "failed") return { ...base, background: "rgba(219, 122, 106, 0.12)", color: "var(--err)", border: "1px solid rgba(219, 122, 106, 0.28)" };
  return base;
});

const syncing = ref(false);
async function onSync() {
  if (!props.videoId) return;
  syncing.value = true;
  syncBadge.value = computeBadge("syncing");
  try {
    const config = getAnalysisConfig();
    const results = await syncAnalysis(props.videoId, {
      notion_api_key: config.notion_api_key,
      notion_parent_id: config.notion_parent_id,
      obsidian_vault_path: config.obsidian_vault_path,
      feishu_app_id: config.feishu_app_id,
      feishu_app_secret: config.feishu_app_secret,
      feishu_folder_token: config.feishu_folder_token,
    });

    let successMsgs = [];
    const syncedPlats = [];
    if (results.notion) { successMsgs.push("Notion 同步成功"); syncedPlats.push("notion"); }
    if (results.obsidian) { successMsgs.push("Obsidian 同步成功"); syncedPlats.push("obsidian"); }
    if (results.feishu) { successMsgs.push("飞书同步成功"); syncedPlats.push("feishu"); }

    syncBadge.value = computeBadge(results.errors ? "failed" : "success", results.errors || null, syncedPlats.join(",") || null);

    if (results.errors) {
      notify(`部分同步失败: ${results.errors}`, "error");
    } else if (successMsgs.length > 0) {
      notify(successMsgs.join(" / "), "success");
    } else {
      notify("同步完成，但未检测到有效的配置", "info");
    }
  } catch (err) {
    syncBadge.value = computeBadge("failed", err.message);
    notify(`同步失败: ${err.message}`, "error");
  } finally {
    syncing.value = false;
  }
}

// --- Export / more menu ---
const moreMenuOpen = ref(false);
const actionMenuRef = ref(null);

function onDocClick(e) {
  if (actionMenuRef.value && !actionMenuRef.value.contains(e.target)) {
    moreMenuOpen.value = false;
  }
}
onMounted(() => document.addEventListener("click", onDocClick));
onUnmounted(() => document.removeEventListener("click", onDocClick));

function wbExport(format) {
  moreMenuOpen.value = false;
  if (props.videoId) window.open(`/api/analyses/${props.videoId}/export/${format}`, "_blank");
}

function onCopyOverview() {
  copyToClipboard(summary.value?.overview || "");
}

async function onProofread() {
  if (!props.videoId) return;
  moreMenuOpen.value = false;
  await readingPanelRef.value?.requestProofread?.();
  emit("refresh");
}

function onOpenRewrite() {
  moreMenuOpen.value = false;
  emit("open-rewrite");
}

// --- Chapters / highlights / tags / thoughts ---
const chapterLabel = computed(() => (docMode.value ? "目录" : "章节"));
const chapterCount = computed(() => (summary.value?.chapter_outline ? summary.value.chapter_outline.length : 0));
const chapters = computed(() => {
  const list = summary.value?.chapter_outline || [];
  return list.map((c, i) => ({
    anchor: docMode.value ? String(i + 1).padStart(2, "0") : c.timestamp || "00:00",
    title: c.title || (docMode.value ? "小节" : "章节"),
    summary: c.summary || "",
    seekSeconds: docMode.value ? null : parseTimestamp(c.timestamp),
  }));
});

const highlights = computed(() => {
  const list = summary.value?.key_points || [];
  return list.map((p, i) => {
    const tsMatch = p.match(/^\[(\d{1,2}:\d{2}(?::\d{2})?)\]/);
    const ts = tsMatch ? tsMatch[1] : null;
    return {
      idx: ts || String(i + 1).padStart(2, "0"),
      content: ts ? p.replace(tsMatch[0], "").trim() : p,
      seekSeconds: ts ? parseTimestamp(ts) : null,
    };
  });
});

const keywords = computed(() => summary.value?.keywords || []);
const thoughts = computed(() => summary.value?.action_items || summary.value?.thoughts || []);
const parsedAtLabel = computed(() => formatDate(summary.value?.created_at || new Date()));
const tokensLabel = computed(() => (transcript.value ? (transcript.value.line_count * 12).toLocaleString() : "--"));

defineExpose({
  requestProofread: () => readingPanelRef.value?.requestProofread(),
  updatePlaybackTime: (t) => readingPanelRef.value?.updatePlaybackTime(t),
  get isProofreading() { return readingPanelRef.value?.isProofreading ?? false; },
  get proofreadingVideoId() { return readingPanelRef.value?.proofreadingVideoId ?? null; },
});
</script>

<template>
<div style="display:flex; flex-direction:column; height:100%;">
  <div class="vs-top">
      <div class="vs-tabs" id="workbench-tabs">
          <button class="vs-tab" :class="{ active: activeTab === 'summary' }" data-tab="summary" @click="switchTab('summary')">全文总结</button>
          <button class="vs-tab" :class="{ active: activeTab === 'reading' }" data-tab="reading" @click="switchTab('reading')">原文细读</button>
          <button class="vs-tab" :class="{ active: activeTab === 'chapter' }" data-tab="chapter" @click="switchTab('chapter')">章节 <span class="count" id="wb-tab-chap-count">{{ chapterCount }}</span></button>
          <button class="vs-tab" :class="{ active: activeTab === 'subs' }" data-tab="subs" @click="switchTab('subs')">字幕</button>
          <button class="vs-tab" :class="{ active: activeTab === 'thinking' }" data-tab="thinking" @click="switchTab('thinking')">思考</button>
      </div>
      <div style="margin-left: auto; display: flex; gap: 6px; align-items: center;">
          <span id="wb-sync-status-badge" v-show="syncBadge.visible" :title="syncBadge.title" :style="syncBadgeStyle" style="display:inline-flex;">
            <span v-if="syncBadge.spinning" class="vs-spin" style="border-top-color: currentColor; width: 10px; height: 10px;"></span>
            <span v-else-if="syncBadge.icon" class="material-symbols-outlined mi-sm">{{ syncBadge.icon }}</span>
            {{ syncBadge.text }}
          </span>
          <button class="vs-btn" id="btn-wb-sync" :disabled="syncing" @click="onSync">
            <span v-if="syncing" class="vs-spin" style="border-top-color: currentColor; width: 12px; height: 12px; margin-right: 4px;"></span>
            <span v-else class="material-symbols-outlined mi-sm">sync</span>
            {{ syncing ? '同步中...' : '同步笔记' }}
          </button>
          <button class="vs-btn" id="btn-wb-copy" @click="onCopyOverview"><span class="material-symbols-outlined mi-sm">content_copy</span>复制</button>
          <button class="vs-btn primary" id="btn-wb-chat" @click="emit('open-chat')"><span class="material-symbols-outlined mi-sm">bolt</span>问答</button>
          <div style="width: 1px; height: 20px; background: var(--line); margin: 0 4px;"></div>
          <div class="vs-action-menu" id="wb-action-menu" ref="actionMenuRef">
              <button class="vs-btn ghost icon" id="btn-wb-more" type="button" aria-label="更多操作" :aria-expanded="String(moreMenuOpen)" @click.stop="moreMenuOpen = !moreMenuOpen"><span class="material-symbols-outlined">more_vert</span></button>
              <div class="vs-menu-pop" :class="{ hidden: !moreMenuOpen }" id="wb-more-menu">
                  <button type="button" id="btn-wb-export-md" @click="wbExport('markdown')"><span class="material-symbols-outlined mi-sm">description</span>导出 Markdown</button>
                  <button type="button" id="btn-wb-export-srt" @click="wbExport('srt')"><span class="material-symbols-outlined mi-sm">subtitles</span>导出字幕 (SRT)</button>
                  <button type="button" id="btn-wb-export-vtt" @click="wbExport('vtt')"><span class="material-symbols-outlined mi-sm">closed_caption</span>导出字幕 (VTT)</button>
                  <button type="button" id="btn-wb-export-txt" @click="wbExport('text')"><span class="material-symbols-outlined mi-sm">article</span>导出文本</button>
                  <div style="height: 1px; background: var(--line); margin: 4px 0;"></div>
                  <button type="button" id="btn-wb-rewrite-menu" @click="onOpenRewrite"><span class="material-symbols-outlined mi-sm">edit_note</span>AI 总结改写</button>
                  <button type="button" id="btn-wb-proofread" @click="onProofread"><span class="material-symbols-outlined mi-sm">spellcheck</span>AI 字幕校对</button>
              </div>
          </div>
      </div>
  </div>

  <div class="workbench-grid">
      <div class="col-scroll">
          <div class="vs-player" id="wb-player-wrap" v-show="!docMode">
            <iframe v-if="playerKind === 'iframe'" id="wb-player" ref="playerRef" style="position:absolute; inset:0; width:100%; height:100%; border:0;" :src="embedSrc" allowfullscreen></iframe>
            <div v-else-if="playerKind === 'archive-video'" id="wb-local-player-container" style="width:100%; height:100%;">
              <video id="local-video" controls :src="archiveVideoPath" style="width:100%; height:100%; border-radius:8px; background:#000;" @timeupdate="onLocalVideoTimeUpdate"></video>
            </div>
            <div v-else-if="playerKind === 'xhs-video'" id="wb-local-player-container" style="width:100%; height:100%;">
              <video id="local-video" controls :src="video.media_url" style="width:100%; height:100%; border-radius:8px; background:#000;" @timeupdate="onLocalVideoTimeUpdate"></video>
            </div>
            <div v-else-if="playerKind === 'xhs-blocked'" id="wb-local-player-container" style="display:flex; align-items:center; justify-content:center; flex-direction:column; background:var(--ink-2); border-radius:8px; border:1px solid var(--line); height:100%;">
              <span class="material-symbols-outlined mi-lg" style="color: var(--fg-muted); margin-bottom: 12px;">videocam_off</span>
              <div style="color: var(--fg-2); font-size: 13px; text-align: center; max-width: 80%;">
                  小红书视频链接已过期或不可直接播放。<br>
                  <span style="color: var(--fg-muted); font-size: 12px; margin-top: 6px; display: inline-block;">
                      请在左侧设置中开启 <strong>“本地归档”</strong> 后重新解析，即可在 Vidsight 内永久观看。
                  </span>
              </div>
            </div>
            <div v-else-if="playerKind === 'douyin-blocked'" id="wb-local-player-container" style="display:flex; align-items:center; justify-content:center; flex-direction:column; background:var(--ink-2); border-radius:8px; border:1px solid var(--line);">
              <span class="material-symbols-outlined mi-lg" style="color: var(--fg-muted); margin-bottom: 12px;">videocam_off</span>
              <div style="color: var(--fg-2); font-size: 13px; text-align: center; max-width: 80%;">
                  抖音已限制第三方网页直接播放。<br>
                  <span style="color: var(--fg-muted); font-size: 12px; margin-top: 6px; display: inline-block;">
                      若需在 Vidsight 内直接观看此视频，请在左侧设置中开启 <strong>“本地归档”</strong>，然后重新解析。
                  </span>
              </div>
            </div>
            <iframe v-else id="wb-player" ref="playerRef" style="position:absolute; inset:0; width:100%; height:100%; border:0;" src="about:blank" allowfullscreen></iframe>
          </div>
          <div class="vs-card" style="padding: 16px; display: flex; flex-direction: column; gap: 12px; margin-top: 14px;">
              <div style="display: flex; align-items: center; gap: 10px;">
                  <div id="wb-author-avatar" style="width: 30px; height: 30px; border-radius: 50%; background: var(--ink-3); flex-shrink: 0;"></div>
                  <div style="flex: 1; min-width: 0;">
                      <div id="wb-author" style="font-size: 13px; font-weight: 600; color: var(--fg);">{{ video?.owner || '作者' }}</div>
                      <div id="wb-author-handle" class="vs-mono" style="font-size: 10.5px; color: var(--fg-subtle);">@{{ video?.source || 'unknown' }}</div>
                  </div>
                  <button class="vs-btn sm">+ 订阅</button>
              </div>
              <h1 id="wb-title" style="font-size: 16px; font-weight: 600; letter-spacing: -0.01em; color: var(--fg); line-height: 1.35; margin: 0;">{{ video?.title || '未命名视频' }}</h1>
              <div style="display: flex; gap: 14px; flex-wrap: wrap;">
                  <span class="vs-mono" id="wb-duration-wrap" v-show="!docMode" style="font-size: 11px; color: var(--fg-muted);">
                      <span class="material-symbols-outlined mi-sm" style="vertical-align: -2px;">schedule</span>
                      <span id="wb-duration">{{ formatDuration(video?.duration) }}</span>
                  </span>
                  <span class="vs-mono" style="font-size: 11px; color: var(--fg-muted);">
                      <span class="material-symbols-outlined mi-sm" style="vertical-align: -2px;">visibility</span>
                      <span id="wb-views">--</span>
                  </span>
                  <span style="margin-left: auto;" class="vs-tag dot ok">已总结</span>
              </div>
          </div>
          <div class="vs-card" style="padding: 14px 14px 10px; margin-top: 14px;">
              <div style="display: flex; align-items: center; gap: 10px; margin-bottom: 10px;">
                  <span class="material-symbols-outlined mi-sm" style="color: var(--fg-muted);">list</span>
                  <span class="vs-eyebrow"><span id="wb-chap-label">{{ chapterLabel }}</span> · <span id="wb-chap-count">{{ chapterCount }}</span></span>
              </div>
              <div id="wb-chapters-list" ref="chaptersListRef" style="display: flex; flex-direction: column; gap: 2px;">
                <div v-if="chapters.length === 0" style="padding:10px; color:var(--fg-subtle); font-style:italic;">{{ docMode ? '无目录信息' : '无章节信息' }}</div>
                <div v-for="(c, i) in chapters" :key="i" class="vs-chap" :style="{ cursor: c.seekSeconds === null ? 'default' : 'pointer' }" @click="c.seekSeconds !== null && seekTo(c.seekSeconds)">
                    <span class="t">{{ c.anchor }}</span>
                    <div>
                        <div class="ti">{{ c.title }}</div>
                        <div class="desc">{{ c.summary }}</div>
                    </div>
                    <span class="dur">{{ docMode ? '' : '+' }}</span>
                </div>
              </div>
          </div>
      </div>
      <div class="col-scroll col-right">
          <div id="wb-summary-col" v-show="showSummaryCol">
              <div v-if="galleryImages.length > 0" id="wb-images-container" class="vs-archive-images" style="display:flex;">
                <img v-for="(src, i) in galleryImages" :key="i" :src="src" class="vs-archive-img" />
              </div>
              <div style="display: flex; flex-direction: column; gap: 26px; padding-bottom: 32px;">
                  <div class="vs-receipt">
                      <span class="vs-tag ok dot">总结完成</span>
                      <span class="seq">
                          <b id="wb-parsed-at">{{ parsedAtLabel }}</b> · 用时 <span id="wb-proc-time">{{ procTime }}</span>s · <span id="wb-tokens">{{ tokensLabel }}</span> tok
                      </span>
                  </div>
                  <div class="vs-statstrip" style="margin-top: 26px;">
                      <div class="vs-stat" id="wb-stat-duration-wrap" v-show="!docMode"><span class="lbl"><span class="material-symbols-outlined mi-sm">schedule</span>时长</span><span class="val" id="wb-stat-duration">{{ formatDuration(video?.duration) }}</span></div>
                      <div class="vs-stat"><span class="lbl"><span class="material-symbols-outlined mi-sm">list</span>章节</span><span class="val" id="wb-stat-chap">{{ chapterCount }}<span class="u">段</span></span></div>
                      <div class="vs-stat"><span class="lbl"><span class="material-symbols-outlined mi-sm">bolt</span>高亮</span><span class="val" id="wb-stat-hl">{{ highlights.length }}<span class="u">条</span></span></div>
                      <div class="vs-stat"><span class="lbl"><span class="material-symbols-outlined mi-sm">language</span>语言</span><span class="val" id="wb-stat-lang" style="font-size: 15px;">ZH</span></div>
                  </div>
                  <section class="vs-block" style="margin-top: 26px;">
                      <header class="h"><span class="ix">01</span><h2>摘要</h2><span class="rule"></span></header>
                      <p id="wb-overview">{{ summary?.overview || '无摘要内容' }}</p>
                  </section>
                  <section class="vs-block" style="margin-top: 26px;">
                      <header class="h"><span class="ix">02</span><h2>亮点</h2><span class="rule"></span><span class="meta"><span id="wb-hl-count">{{ highlights.length }}</span> 条</span></header>
                      <div id="wb-highlights-list">
                        <div v-if="highlights.length === 0" style="padding:10px; color:var(--fg-subtle); font-style:italic;">无亮点信息</div>
                        <div v-for="(h, i) in highlights" :key="i" class="vs-hl" :style="{ cursor: h.seekSeconds !== null ? 'pointer' : '' }" @click="h.seekSeconds !== null && seekTo(h.seekSeconds)">
                            <span class="idx">{{ h.idx }}</span>
                            <div class="body">{{ h.content }}</div>
                        </div>
                      </div>
                  </section>
                  <div id="wb-tags-list" class="vs-tags-inline" style="margin-top: 26px;">
                    <span v-for="(k, i) in keywords" :key="i" class="vs-tag-inline"><span class="hash">#</span>{{ k }}</span>
                  </div>
                  <section class="vs-block" style="margin-top: 26px;">
                      <header class="h"><span class="ix">03</span><h2>思考</h2><span class="rule"></span></header>
                      <div id="wb-thoughts-list" ref="thoughtsListRef" style="display: flex; flex-direction: column; gap: 10px;">
                        <template v-for="(t, i) in thoughts" :key="i">
                          <div v-if="typeof t === 'string'" class="vs-hl" style="background:var(--ink-2); border-color:var(--line);"><span class="n" style="background:var(--accent-lo); color:white;">●</span><span class="txt">{{ t }}</span></div>
                          <div v-else class="vs-qa"><div class="q">{{ t.q || '' }}</div><div class="a">{{ t.a || '' }}</div></div>
                        </template>
                      </div>
                  </section>
              </div>
          </div>

          <div id="wb-reading-col" class="vs-reading" v-show="showReadingCol">
              <span class="vs-eyebrow" style="display: block; margin-bottom: 12px;">全文字幕转写</span>
              <ReadingPanel ref="readingPanelRef" :transcript="transcript" :active-tab="activeTab" />
          </div>
      </div>
  </div>
</div>
</template>
```

- [ ] **Step 8: 跑测试确认通过**

Run: `npm run test -- frontend/src/components/__tests__/WorkbenchPanel.spec.js`
Expected: PASS（21 tests）

- [ ] **Step 9: Commit**

```bash
git add frontend/src/lib/readingBridge.js frontend/src/lib/__tests__/readingBridge.spec.js frontend/src/components/WorkbenchPanel.vue frontend/src/components/__tests__/WorkbenchPanel.spec.js
git commit -m "feat: add WorkbenchPanel component, drop unused readingBridge.activeTab"
```

---

### Task 6: App.vue 收编编排状态并组装五个新组件

**Files:**
- Modify: `frontend/src/App.vue`
- Modify: `frontend/src/__tests__/App.spec.js`

**Interfaces:**
- Consumes: Task 1-5 的五个新组件；`lib/api.js` 的 `listAnalyses`/`getAnalysisDetail`；`lib/content.js` 的 `displayTitle`/`formatDuration`/`isDocumentItem`/`platformLabel`；`router.js` 的 `router`。
- Produces: `App.vue` 的 `defineExpose` 新增 `showScreen`/`viewDetail`/`currentVideoId` getter；`requestProofread`/`updatePlaybackTime`/`isProofreading`/`proofreadingVideoId` 改为经 `workbenchPanelRef` 转发。

- [ ] **Step 1: 重写 App.spec.js**

`frontend/src/__tests__/App.spec.js`（整个文件替换为）：

```js
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import App from "../App.vue";
import { readingBridge } from "../lib/readingBridge.js";
import { libraryBridge } from "../lib/libraryBridge.js";
import { processingBridge } from "../lib/processingBridge.js";
import { router } from "../router.js";

vi.mock("../lib/ui.js", () => ({
  notify: vi.fn(),
  confirmDialog: vi.fn(() => Promise.resolve(true)),
  copyToClipboard: vi.fn(),
}));
vi.mock("../lib/api.js", () => ({
  proofreadSubtitles: vi.fn(() => Promise.resolve({ status: "ok" })),
  listAnalyses: vi.fn(() => Promise.resolve({ items: [], total: 0 })),
  deleteAnalyses: vi.fn(() => Promise.resolve({})),
  clearAllAnalyses: vi.fn(() => Promise.resolve({})),
  createAnalyzePayload: vi.fn((url) => ({ url })),
  fetchAnalysisStream: vi.fn(() => Promise.resolve({ body: null })),
  uploadLocalAnalysis: vi.fn(() => Promise.resolve({ body: null })),
  getAnalysisDetail: vi.fn(),
  syncAnalysis: vi.fn(),
  getAnalysisConfig: vi.fn(() => ({})),
  rewriteSummary: vi.fn(),
  askQuestion: vi.fn(),
}));

import LibraryPanel from "../components/LibraryPanel.vue";
import ProcessingPanel from "../components/ProcessingPanel.vue";
import HomeScreen from "../components/HomeScreen.vue";
import WorkbenchPanel from "../components/WorkbenchPanel.vue";
import RewriteModal from "../components/RewriteModal.vue";
import { confirmDialog } from "../lib/ui.js";
import { proofreadSubtitles, listAnalyses, createAnalyzePayload, fetchAnalysisStream, getAnalysisDetail } from "../lib/api.js";

const DETAIL_FIXTURE = {
  video: { id: "vid-1", title: "示例标题", owner: "up主", platform: "bilibili", duration: 10 },
  summary: { overview: "摘要", chapter_outline: [], key_points: [], keywords: [], action_items: [] },
  transcript: { lines: [{ start: 0, text: "a" }, { start: 5, text: "b" }] },
  archive: null,
};

let mounted = [];
function mountApp() {
  const wrapper = mount(App, { attachTo: document.body, global: { plugins: [router] } });
  mounted.push(wrapper);
  return wrapper;
}

describe("App.vue", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    readingBridge.transcript = null;
    readingBridge.videoId = null;
    getAnalysisDetail.mockResolvedValue(DETAIL_FIXTURE);
  });

  afterEach(async () => {
    mounted.forEach((w) => w.unmount());
    mounted = [];
    await router.push("/").catch(() => {});
  });

  it("mounts with the router and shows the home screen by default", async () => {
    const wrapper = mountApp();
    await flushPromises();
    expect(wrapper.vm.$route).toBeDefined();
    expect(wrapper.find("#screen-home").isVisible()).toBe(true);
    expect(wrapper.find("#screen-home").findComponent(HomeScreen).exists()).toBe(true);
  });

  it("mounts LibraryPanel inside #screen-library and it responds to refreshTick", async () => {
    const wrapper = mountApp();
    expect(wrapper.find("#screen-library").findComponent(LibraryPanel).exists()).toBe(true);
    libraryBridge.refreshTick++;
    await flushPromises();
    expect(listAnalyses).toHaveBeenCalled();
  });

  it("mounts ProcessingPanel inside #screen-processing", () => {
    const wrapper = mountApp();
    expect(wrapper.find("#screen-processing").findComponent(ProcessingPanel).exists()).toBe(true);
  });

  it("mounts WorkbenchPanel inside #screen-workbench", () => {
    const wrapper = mountApp();
    expect(wrapper.find("#screen-workbench").findComponent(WorkbenchPanel).exists()).toBe(true);
  });

  it("startParse delegates to the mounted ProcessingPanel, not a no-op stub", async () => {
    const wrapper = mountApp();
    wrapper.vm.startParse("https://example.com/video");
    await flushPromises();
    expect(createAnalyzePayload).toHaveBeenCalledWith("https://example.com/video");
    expect(fetchAnalysisStream).toHaveBeenCalled();
  });

  it("viewDetail fetches the record, stores it, and switches to the workbench screen", async () => {
    const wrapper = mountApp();
    await wrapper.vm.viewDetail("vid-1");
    await flushPromises();

    expect(getAnalysisDetail).toHaveBeenCalledWith("vid-1");
    expect(wrapper.vm.currentVideoId).toBe("vid-1");
    expect(wrapper.find("#screen-workbench").isVisible()).toBe(true);
    expect(wrapper.get("#wb-title").text()).toBe("示例标题");
  });

  it("HomeScreen's open event delegates to viewDetail", async () => {
    const wrapper = mountApp();
    wrapper.find("#screen-home").findComponent(HomeScreen).vm.$emit("open", "vid-1");
    await flushPromises();
    expect(getAnalysisDetail).toHaveBeenCalledWith("vid-1");
  });

  it("updatePlaybackTime delegates through WorkbenchPanel to the nested ReadingPanel, not a no-op stub", async () => {
    const wrapper = mountApp();
    await wrapper.vm.viewDetail("vid-1");
    await flushPromises();
    await wrapper.find('[data-tab="reading"]').trigger("click");

    wrapper.vm.updatePlaybackTime(5);
    await wrapper.vm.$nextTick();
    expect(wrapper.findAll(".vs-paragraph.active")).toHaveLength(1);
  });

  it("requestProofread delegates through WorkbenchPanel to the nested ReadingPanel's confirm/API flow", async () => {
    const wrapper = mountApp();
    await wrapper.vm.viewDetail("vid-1");
    await flushPromises();

    const promise = wrapper.vm.requestProofread();
    expect(wrapper.vm.isProofreading).toBe(false);
    await promise;

    expect(confirmDialog).toHaveBeenCalledTimes(1);
    expect(proofreadSubtitles).toHaveBeenCalledWith("vid-1");
  });

  it("processingBridge.onStart switches to the processing screen", () => {
    const wrapper = mountApp();
    processingBridge.onStart();
    expect(wrapper.find("#screen-processing").isVisible()).toBe(true);
  });

  it("processingBridge.onComplete stores the data and switches to the workbench screen", async () => {
    const wrapper = mountApp();
    processingBridge.onComplete({ video: { id: "vid-2", title: "解析完成的标题" }, summary: {} }, "4.5");
    await flushPromises();
    expect(wrapper.vm.currentVideoId).toBe("vid-2");
    expect(wrapper.find("#screen-workbench").isVisible()).toBe(true);
    expect(wrapper.get("#wb-title").text()).toBe("解析完成的标题");
  });

  it("processingBridge.onExit switches back to the home screen", () => {
    const wrapper = mountApp();
    processingBridge.onStart();
    processingBridge.onExit();
    expect(wrapper.find("#screen-home").isVisible()).toBe(true);
  });

  it("opening rewrite from WorkbenchPanel shows RewriteModal, and success closes it and refetches the record", async () => {
    const wrapper = mountApp();
    await wrapper.vm.viewDetail("vid-1");
    await flushPromises();

    wrapper.find("#screen-workbench").findComponent(WorkbenchPanel).vm.$emit("open-rewrite");
    await flushPromises();
    expect(wrapper.find("#rewrite-modal").exists()).toBe(true);

    getAnalysisDetail.mockResolvedValueOnce({ ...DETAIL_FIXTURE, video: { ...DETAIL_FIXTURE.video, title: "改写后的标题" } });
    wrapper.findComponent(RewriteModal).vm.$emit("success");
    await flushPromises();

    expect(wrapper.find("#rewrite-modal").exists()).toBe(false);
    expect(wrapper.get("#wb-title").text()).toBe("改写后的标题");
  });

  it("the refresh event from WorkbenchPanel (proofread done) re-fetches the current record", async () => {
    const wrapper = mountApp();
    await wrapper.vm.viewDetail("vid-1");
    await flushPromises();

    getAnalysisDetail.mockResolvedValueOnce({ ...DETAIL_FIXTURE, video: { ...DETAIL_FIXTURE.video, title: "校对后的标题" } });
    wrapper.find("#screen-workbench").findComponent(WorkbenchPanel).vm.$emit("refresh");
    await flushPromises();

    expect(wrapper.get("#wb-title").text()).toBe("校对后的标题");
  });

  it("open-chat from WorkbenchPanel opens the ChatDrawer", async () => {
    const wrapper = mountApp();
    await wrapper.vm.viewDetail("vid-1");
    await flushPromises();

    wrapper.find("#screen-workbench").findComponent(WorkbenchPanel).vm.$emit("open-chat");
    await flushPromises();
    expect(wrapper.get("#chat-drawer").attributes("style")).toContain("display: flex");
  });

  it("postMessage youtube progress events update the workbench's playback time", async () => {
    const wrapper = mountApp();
    await wrapper.vm.viewDetail("vid-1");
    await flushPromises();
    await wrapper.find('[data-tab="reading"]').trigger("click");

    window.dispatchEvent(new MessageEvent("message", {
      data: JSON.stringify({ event: "infoDelivery", info: { currentTime: 5 } }),
    }));
    await wrapper.vm.$nextTick();
    expect(wrapper.findAll(".vs-paragraph.active")).toHaveLength(1);
  });
});
```

- [ ] **Step 2: 跑测试确认失败**

Run: `npm run test -- frontend/src/__tests__/App.spec.js`
Expected: FAIL（`App.vue` 还没有这些新组件/状态/`defineExpose` 成员）

- [ ] **Step 3: 重写 App.vue**

`frontend/src/App.vue` 的 `<script setup>` 整段替换为：

```js
<script setup>
import { ref, onMounted, onUnmounted } from "vue";
import { router } from "./router.js";
import HomeScreen from "./components/HomeScreen.vue";
import LibraryPanel from "./components/LibraryPanel.vue";
import ProcessingPanel from "./components/ProcessingPanel.vue";
import WorkbenchPanel from "./components/WorkbenchPanel.vue";
import ChatDrawer from "./components/ChatDrawer.vue";
import RewriteModal from "./components/RewriteModal.vue";
import SettingsModal from "./components/SettingsModal.vue";
import { listAnalyses, getAnalysisDetail } from "./lib/api.js";
import { displayTitle, formatDuration, isDocumentItem, platformLabel } from "./lib/content.js";
import { debugLog, reportError } from "./lib/debug.js";
import { notify } from "./lib/ui.js";
import { libraryBridge } from "./lib/libraryBridge.js";
import { processingBridge } from "./lib/processingBridge.js";

const appIconUrl = `${import.meta.env.BASE_URL}vidsight-icon.svg`;

const processingPanelRef = ref(null);
const workbenchPanelRef = ref(null);

const activeScreen = ref(null);
const currentVideoId = ref(null);
const libraryItems = ref([]);
const libraryTotal = ref(0);
const workbenchData = ref(null);
const currentlyLoadingId = ref(null);
const chatOpen = ref(false);
const rewriteOpen = ref(false);
const settingsOpen = ref(false);

async function loadLibrary() {
  try {
    const data = await listAnalyses({ limit: 20 });
    libraryItems.value = data.items || [];
    libraryTotal.value = data.total || 0;
  } catch (e) {
    reportError("Library sync failed", e);
  }
}

function showScreen(name) {
  if (activeScreen.value === name) return;
  activeScreen.value = name;
  debugLog("[View] Switching to:", name);
  const currentRoute = router.currentRoute.value;
  if (currentRoute && currentRoute.name !== name) {
    if (name === "workbench") {
      if (currentVideoId.value) {
        router.push({ name, params: { id: currentVideoId.value } }).catch(() => {});
      } else {
        router.push({ name: "home" }).catch(() => {});
      }
    } else {
      router.push({ name }).catch(() => {});
    }
  }
  if (name === "home") loadLibrary();
  if (name === "library") libraryBridge.refreshTick++;
}

async function viewDetail(id) {
  if (workbenchPanelRef.value?.isProofreading && id !== workbenchPanelRef.value?.proofreadingVideoId) {
    notify("AI 字幕校对进行中，请稍候再切换", "info");
    return;
  }
  if (currentlyLoadingId.value === id) return;
  currentlyLoadingId.value = id;
  const currentRoute = router.currentRoute.value;
  if (currentRoute && (currentRoute.name !== "workbench" || String(currentRoute.params.id) !== String(id))) {
    router.push({ name: "workbench", params: { id } }).catch(() => {});
  }
  try {
    debugLog("[Data] Fetching detail for:", id);
    const data = await getAnalysisDetail(id);
    const activeRoute = router.currentRoute.value;
    if (activeRoute && (activeRoute.name !== "workbench" || String(activeRoute.params.id) !== String(id))) {
      debugLog("[Data] Discarding stale fetch or navigated away for:", id);
      return;
    }
    workbenchData.value = data;
    currentVideoId.value = id;
    showScreen("workbench");
  } catch (e) {
    reportError("View detail failed:", e);
    notify("无法加载记录: " + e.message, "error");
    const fallbackScreen = ["home", "processing", "library"].find((s) => activeScreen.value === s) || "home";
    router.push({ name: fallbackScreen }).catch(() => {});
  } finally {
    if (currentlyLoadingId.value === id) currentlyLoadingId.value = null;
  }
}

function onWorkbenchRefresh() {
  if (currentVideoId.value) viewDetail(currentVideoId.value);
}

function onRewriteSuccess() {
  rewriteOpen.value = false;
  if (currentVideoId.value) viewDetail(currentVideoId.value);
}

function onMessage(event) {
  try {
    const data = typeof event.data === "string" ? JSON.parse(event.data) : event.data;
    if (data.event === "infoDelivery" && data.info && data.info.currentTime) {
      workbenchPanelRef.value?.updatePlaybackTime?.(data.info.currentTime);
    } else if (data.type === "timeupdate" && typeof data.data === "number") {
      workbenchPanelRef.value?.updatePlaybackTime?.(data.data);
    }
  } catch (e) {}
}

onMounted(() => {
  window.addEventListener("message", onMessage);

  const currentRoute = router.currentRoute.value;
  if (currentRoute && currentRoute.name === "workbench" && currentRoute.params.id) {
    viewDetail(currentRoute.params.id);
  } else if (currentRoute && currentRoute.name && currentRoute.name !== "home") {
    showScreen(currentRoute.name);
  } else {
    showScreen("home");
  }
});

onUnmounted(() => {
  window.removeEventListener("message", onMessage);
});

// Bridge callbacks: LibraryPanel 点卡片打开详情、删改后刷新侧边栏
libraryBridge.viewDetail = viewDetail;
libraryBridge.onLibraryChanged = loadLibrary;

// Bridge callbacks: ProcessingPanel 开始时切到解析屏幕，完成后渲染工作台，取消/失败态退出返回首页
processingBridge.onStart = () => showScreen("processing");
processingBridge.onComplete = (finalData, finalDuration) => {
  workbenchData.value = { ...finalData, procTime: finalDuration };
  currentVideoId.value = finalData.video?.id || finalData.video?.bvid;
  showScreen("workbench");
};
processingBridge.onExit = () => showScreen("home");

defineExpose({
  requestProofread: () => workbenchPanelRef.value?.requestProofread(),
  updatePlaybackTime: (t) => workbenchPanelRef.value?.updatePlaybackTime(t),
  get isProofreading() { return workbenchPanelRef.value?.isProofreading ?? false; },
  get proofreadingVideoId() { return workbenchPanelRef.value?.proofreadingVideoId ?? null; },
  startParse: (url) => processingPanelRef.value?.startParse(url),
  handleFileUpload: (file) => processingPanelRef.value?.handleFileUpload(file),
  showScreen,
  viewDetail,
  get currentVideoId() { return currentVideoId.value; },
});
</script>
```

`<template>` 整段替换为：

```html
<template>
<div class="app-root">

    <!-- Sidebar History -->
    <aside id="sidebar" class="vs-side" style="width: 244px; flex-shrink: 0;">
        <div class="brand-row">
            <div class="vs-mark" id="btn-brand-home" @click="showScreen('home')">
                <img :src="appIconUrl" alt="" class="vs-app-icon" />
            </div>
            <div class="vs-wordmark" id="btn-wordmark-home" @click="showScreen('home')">vidsight<span class="dot">.</span><span class="frag">lib</span></div>
        </div>

        <div style="padding: 12px 12px 0;">
            <button class="vs-btn primary" id="btn-sidebar-new" style="width: 100%; justify-content: center;" @click="showScreen('home')">
                <span class="material-symbols-outlined mi-sm">add</span>
                新建解析
            </button>
        </div>

        <div class="scroll">
            <div class="group-label">
                <span>浏览历史</span>
                <span class="ct" id="history-count">{{ libraryTotal }}</span>
            </div>
            <div id="history-list">
                <div v-for="item in libraryItems.slice(0, 15)" :key="item.id" class="vs-history-item" @click="viewDetail(item.id)">
                    <div class="thumb">
                        <div style="width:100%; height:100%; display:flex; align-items:center; justify-content:center; font-family:var(--font-mono); font-size:10px; color:var(--fg-disabled);">{{ platformLabel(item).slice(0, 2) }}</div>
                        <span v-if="!isDocumentItem(item) && item.duration" class="pill">{{ formatDuration(item.duration) }}</span>
                    </div>
                    <div style="flex:1; min-width:0;">
                        <div class="ti">{{ displayTitle(item) }}</div>
                        <div class="meta">{{ new Date(item.created_at).toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' }) }}</div>
                    </div>
                </div>
            </div>
        </div>

        <div style="padding: 10px 14px; border-top: 1px solid var(--line); display: flex; align-items: center; gap: 10px; flex-shrink: 0;">
            <button class="vs-btn ghost icon vs-side-tool" id="btn-sidebar-lib" :class="{ active: activeScreen === 'library' }" type="button" aria-label="内容库" data-tip="内容库" @click="showScreen('library')"><span class="material-symbols-outlined mi-md">video_library</span></button>
            <button class="vs-btn ghost icon vs-side-tool" id="btn-sidebar-settings" :class="{ active: settingsOpen }" type="button" aria-label="设置" data-tip="设置" @click="settingsOpen = true"><span class="material-symbols-outlined mi-md">settings</span></button>
            <div style="flex: 1;"></div>
            <div class="vs-mono" style="font-size: 10px; color: var(--fg-disabled);">V2.4.2</div>
        </div>
    </aside>

    <!-- Main Screens Container -->
    <div id="screens" style="flex: 1; min-width: 0; display: flex; flex-direction: column;">

        <!-- HOME SCREEN -->
        <section id="screen-home" class="vs-home vs-screen" v-show="activeScreen === 'home'">
            <HomeScreen
              :items="libraryItems"
              :total="libraryTotal"
              @parse="processingPanelRef?.startParse($event)"
              @upload="processingPanelRef?.handleFileUpload($event)"
              @open="viewDetail"
            />
        </section>

        <!-- LIBRARY SCREEN -->
        <section id="screen-library" class="vs-screen" v-show="activeScreen === 'library'" style="flex-direction: column; padding: 24px 32px;">
            <LibraryPanel />
        </section>

        <!-- PROCESSING SCREEN -->
        <section id="screen-processing" class="vs-proc vs-screen" v-show="activeScreen === 'processing'">
            <ProcessingPanel ref="processingPanelRef" />
        </section>

        <!-- WORKBENCH SCREEN -->
        <section id="screen-workbench" class="vs-screen" v-show="activeScreen === 'workbench'" style="flex-direction: column;">
            <WorkbenchPanel
              ref="workbenchPanelRef"
              :video-id="currentVideoId"
              :data="workbenchData"
              @open-chat="chatOpen = true"
              @open-rewrite="rewriteOpen = true"
              @refresh="onWorkbenchRefresh"
            />
        </section>
    </div>

    <!-- Chat Drawer -->
    <ChatDrawer :video-id="currentVideoId" :open="chatOpen" @close="chatOpen = false" />

    <!-- Settings Modal -->
    <SettingsModal :open="settingsOpen" @close="settingsOpen = false" />

    <!-- AI Rewrite Modal -->
    <RewriteModal :video-id="currentVideoId" :open="rewriteOpen" @close="rewriteOpen = false" @success="onRewriteSuccess" />

    <div id="toast-root" class="vs-toast-root" aria-live="polite" aria-atomic="true"></div>

    <div id="confirm-modal" class="vs-confirm hidden" role="dialog" aria-modal="true" aria-labelledby="confirm-title">
        <div class="vs-confirm-card">
            <div class="vs-confirm-icon">
                <span class="material-symbols-outlined">warning</span>
            </div>
            <div class="vs-confirm-body">
                <h2 id="confirm-title">确认操作</h2>
                <p id="confirm-message">此操作不可撤销。</p>
                <div class="vs-confirm-actions">
                    <button class="vs-btn" id="confirm-cancel" type="button">取消</button>
                    <button class="vs-btn danger" id="confirm-ok" type="button">确认</button>
                </div>
            </div>
        </div>
    </div>
</div>
</template>
```

- [ ] **Step 4: 跑测试确认通过**

Run: `npm run test -- frontend/src/__tests__/App.spec.js`
Expected: PASS（16 tests）

- [ ] **Step 5: 跑前端全量测试**

Run: `npm run test`
Expected: PASS（含所有既有组件测试 + 本批新增的 6 个测试文件）

- [ ] **Step 6: Commit**

```bash
git add frontend/src/App.vue frontend/src/__tests__/App.spec.js
git commit -m "feat: App.vue owns screen/videoId/library state and assembles all workbench-era components"
```

---

### Task 7: router.js 改用 window.__vidsightApp

**Files:**
- Modify: `frontend/src/router.js`
- Modify: `frontend/src/__tests__/router.spec.js`

**Interfaces:**
- Consumes: `lib/ui.js` 的 `notify`；`App.vue`（Task 6）新增的 `showScreen`/`viewDetail`/`currentVideoId`/`isProofreading`/`proofreadingVideoId` 这五个 `defineExpose` 成员（通过 `window.__vidsightApp` 访问，main.js 里 `window.__vidsightApp = mountedApp` 不变）。

- [ ] **Step 1: 重写 router.spec.js**

`frontend/src/__tests__/router.spec.js`（整个文件替换为）：

```js
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { router } from "../router.js";

vi.mock("../lib/ui.js", () => ({ notify: vi.fn() }));
import { notify } from "../lib/ui.js";

describe("Router Module", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    delete window.__vidsightApp;
  });

  afterEach(async () => {
    vi.restoreAllMocks();
    await router.push("/").catch(() => {});
  });

  it("exports a configured vue-router instance", () => {
    expect(router).toBeDefined();
    expect(router.hasRoute("home")).toBe(true);
    expect(router.hasRoute("library")).toBe(true);
    expect(router.hasRoute("processing")).toBe(true);
    expect(router.hasRoute("workbench")).toBe(true);
  });

  it("calls window.__vidsightApp.showScreen when navigating to non-workbench routes", async () => {
    const showScreenSpy = vi.fn();
    window.__vidsightApp = { showScreen: showScreenSpy, viewDetail: vi.fn() };

    await router.push("/library");
    expect(showScreenSpy).toHaveBeenCalledWith("library");

    await router.push("/processing");
    expect(showScreenSpy).toHaveBeenCalledWith("processing");
  });

  it("calls window.__vidsightApp.viewDetail when navigating to a new workbench ID", async () => {
    const viewDetailSpy = vi.fn().mockResolvedValue(undefined);
    window.__vidsightApp = { showScreen: vi.fn(), viewDetail: viewDetailSpy, currentVideoId: null };

    await router.push("/workbench/123");
    expect(viewDetailSpy).toHaveBeenCalledWith("123");
  });

  it("calls showScreen('workbench') and does not call viewDetail if video is already loaded", async () => {
    const showScreenSpy = vi.fn();
    const viewDetailSpy = vi.fn().mockResolvedValue(undefined);
    window.__vidsightApp = { showScreen: showScreenSpy, viewDetail: viewDetailSpy, currentVideoId: "123" };

    await router.push("/workbench/123");
    expect(viewDetailSpy).not.toHaveBeenCalled();
    expect(showScreenSpy).toHaveBeenCalledWith("workbench");
  });

  it("cancels navigation if AI proofreading is in progress for a different video ID", async () => {
    window.__vidsightApp = {
      showScreen: vi.fn(),
      viewDetail: vi.fn().mockResolvedValue(undefined),
      isProofreading: true,
      proofreadingVideoId: "123",
    };

    await router.push("/workbench/123");
    await router.push("/workbench/456").catch(() => {});

    expect(router.currentRoute.value.path).toBe("/workbench/123");
    expect(notify).toHaveBeenCalledWith("AI 字幕校对进行中，请稍候再切换", "info");
  });

  it("handles string vs number comparisons correctly", async () => {
    const showScreenSpy = vi.fn();
    const viewDetailSpy = vi.fn().mockResolvedValue(undefined);
    window.__vidsightApp = { showScreen: showScreenSpy, viewDetail: viewDetailSpy, currentVideoId: 123 };

    await router.push("/workbench/123");
    expect(viewDetailSpy).not.toHaveBeenCalled();
    expect(showScreenSpy).toHaveBeenCalledWith("workbench");

    window.__vidsightApp.isProofreading = true;
    window.__vidsightApp.proofreadingVideoId = 123;

    await expect(router.push("/workbench/123")).resolves.toBeDefined();

    await router.push("/workbench/456").catch(() => {});
    expect(router.currentRoute.value.path).toBe("/workbench/123");
    expect(notify).toHaveBeenCalledWith("AI 字幕校对进行中，请稍候再切换", "info");
  });

  it("does not throw if window.__vidsightApp is undefined", async () => {
    await expect(router.push("/library")).resolves.toBeUndefined();
  });

  it("redirects unmatched routes to the home route", async () => {
    await router.push("/non-existent-route");
    expect(router.currentRoute.value.path).toBe("/");
  });

  it("does not result in duplicate viewDetail calls when navigating via viewDetail", async () => {
    let callCount = 0;
    let currentlyLoadingId = null;
    const viewDetailSpy = vi.fn().mockImplementation(async (id) => {
      if (currentlyLoadingId === id) return;
      currentlyLoadingId = id;
      callCount++;
      const currentRoute = router.currentRoute.value;
      if (currentRoute.name !== 'workbench' || String(currentRoute.params.id) !== String(id)) {
        await router.push({ name: 'workbench', params: { id } });
      }
      currentlyLoadingId = null;
    });
    window.__vidsightApp = { showScreen: vi.fn(), viewDetail: viewDetailSpy };

    await window.__vidsightApp.viewDetail("789");
    expect(callCount).toBe(1);
  });
});
```

- [ ] **Step 2: 跑测试确认失败**

Run: `npm run test -- frontend/src/__tests__/router.spec.js`
Expected: FAIL（`router.js` 还在读散落的 `window.showScreen` 等）

- [ ] **Step 3: 重写 router.js**

`frontend/src/router.js`：

```js
import { createRouter, createWebHashHistory } from 'vue-router';
import { notify } from './lib/ui.js';

// Vue Router 主要用来同步多屏布局的 URL；具体屏幕的显隐由 App.vue 的
// activeScreen 状态驱动。组件模板留空避免生产构建下的运行时编译警告。
const routes = [
  {
    path: '/',
    name: 'home',
    component: { render: () => null }
  },
  {
    path: '/library',
    name: 'library',
    component: { render: () => null }
  },
  {
    path: '/processing',
    name: 'processing',
    component: { render: () => null }
  },
  {
    path: '/workbench/:id',
    name: 'workbench',
    component: { render: () => null }
  },
  {
    path: '/:pathMatch(.*)*',
    redirect: '/'
  }
];

export const router = createRouter({
  history: createWebHashHistory(),
  routes
});

// Guard route transitions during active tasks (e.g. proofreading)
router.beforeEach((to) => {
  const app = window.__vidsightApp;
  if (to.name === 'workbench' && app?.isProofreading) {
    const newId = to.params.id;
    if (newId && String(newId) !== String(app.proofreadingVideoId)) {
      notify("AI 字幕校对进行中，请稍候再切换", "info");
      return false; // Aborts the navigation and keeps the current URL
    }
  }
});

// Sync router transitions to App.vue's screen state
router.afterEach((to) => {
  const app = window.__vidsightApp;
  if (!app?.showScreen || !app?.viewDetail) {
    return;
  }

  if (to.name === 'workbench') {
    const id = to.params.id;
    if (id) {
      if (app.currentVideoId === null || app.currentVideoId === undefined || String(app.currentVideoId) !== String(id)) {
        app.viewDetail(id).catch((err) => {
          console.error("Failed to load workbench video detail:", err);
        });
      } else {
        app.showScreen('workbench');
      }
    }
  } else if (to.name) {
    app.showScreen(to.name);
  }
});
```

- [ ] **Step 4: 跑测试确认通过**

Run: `npm run test -- frontend/src/__tests__/router.spec.js`
Expected: PASS（9 tests）

- [ ] **Step 5: Commit**

```bash
git add frontend/src/router.js frontend/src/__tests__/router.spec.js
git commit -m "refactor: router.js reads window.__vidsightApp instead of separate window.* globals"
```

---

### Task 8: 删除 legacy-app.js

**Files:**
- Delete: `frontend/src/legacy-app.js`
- Modify: `frontend/src/main.js`

**Interfaces:**
- Consumes: 无（本任务只做删除/清理）。

- [ ] **Step 1: 从 main.js 移除 legacy-app.js 的引入和不再需要的 __vidsightRouter 全局**

打开 `frontend/src/main.js`，把：

```js
import { createApp, nextTick } from "vue";
import App from "./App.vue";
import { router } from "./router.js";
import "./style.css";

document.body.classList.add("theme-light");

const app = createApp(App);
app.use(router);
const mountedApp = app.mount("#app");

window.__vidsightApp = mountedApp;
window.__vidsightRouter = router;

nextTick(async () => {
  await import("./legacy-app.js");
});
```

改为：

```js
import { createApp } from "vue";
import App from "./App.vue";
import { router } from "./router.js";
import "./style.css";

document.body.classList.add("theme-light");

const app = createApp(App);
app.use(router);
const mountedApp = app.mount("#app");

window.__vidsightApp = mountedApp;
```

（`window.__vidsightRouter` 只被 `legacy-app.js` 读取，现在 `App.vue` 直接 `import { router } from "./router.js"`，不再需要这个全局；`nextTick` 也一并删除，不再需要。）

- [ ] **Step 2: 删除 legacy-app.js**

```bash
git rm frontend/src/legacy-app.js
```

- [ ] **Step 3: 确认没有孤儿引用**

Run: `grep -rln "legacy-app" frontend/src frontend/index.html 2>/dev/null`
Expected: 无输出

- [ ] **Step 4: 跑前端全量测试**

Run: `npm run test`
Expected: PASS 全部（无任何测试依赖 `legacy-app.js`）

- [ ] **Step 5: Commit**

```bash
git add frontend/src/main.js
git commit -m "refactor: delete legacy-app.js, App.vue is now the sole orchestrator"
```

---

### Task 9: 端到端验证 + 构建产物

**Files:**
- Modify: `web/static/`（`npm run build` 产物）

- [ ] **Step 1: 后端测试**

Run: `./run_tests.sh`
Expected: 全部 PASS

- [ ] **Step 2: 前端全量测试**

Run: `npm run test`
Expected: 全部 PASS

- [ ] **Step 3: 重建构建产物**

Run: `npm run build`
Expected: 构建成功，`web/static/` 更新

- [ ] **Step 4: 真实运行验证（superpowers:verification-before-completion）**

启动 `./serve`，用 Playwright 驱动真实服务器验证完整链路（本批范围最大，尤其是这条链路曾在上一批因为遗漏一个屏幕切换触发点而出过真实 bug，这次要覆盖到底）：

1. 首页 → 输入一个会成功或会失败的 URL 并回车 → 解析屏幕日志滚动 → 完成后自动切到工作台，标题/作者/章节/摘要/亮点/标签/思考都渲染出来
2. 点 5 个 tab（全文总结/原文细读/章节/字幕/思考）都能正确切换，页面不报错
3. 点"问答"打开聊天抽屉，输入问题发送，看到"思考中..."气泡后被替换成回复（或错误提示，取决于是否配置了真实 LLM key）
4. 点"更多" → "AI 总结改写"打开弹窗，取消关闭；再打开一次，提交后（若无 LLM key 会报错通知，属预期）确认弹窗行为正确
5. 点侧栏"内容库"、"设置"都能正常打开；设置弹窗保存后 localStorage 确实写入
6. 返回首页，从侧栏"浏览历史"或首页"最近解析"点开一条已有记录，工作台正确渲染
7. 用浏览器前进/后退按钮在 首页 ↔ 工作台 之间跳转，URL hash 和界面保持同步
8. 全程检查浏览器控制台无 `pageerror`/`console.error`

- [ ] **Step 5: Commit 构建产物**

```bash
git add web/static
git commit -m "build: rebuild frontend bundle for Workbench Vue migration"
```

---

## Self-Review Notes

- **Spec coverage**：spec 列出的"in scope"11 项（工作台内容区各子项、聊天、同步、改写、校对触发、设置弹窗、首页、侧栏历史、`showScreen`/路由联动、`viewDetail`/`loadLibrary`、`initApp` 按钮绑定）均能对应到 Task 1-8 中的具体改动。
- **Placeholder scan**：全文无 TBD/TODO；每个 Step 的代码块都是可直接落盘的完整文件内容或明确的查找替换片段。
- **Type consistency**：`WorkbenchPanel` 的 `defineExpose` 成员名（`requestProofread`/`updatePlaybackTime`/`isProofreading`/`proofreadingVideoId`）在 Task 5 定义、Task 6 的 `App.vue` 转发处使用，命名一致；`processingBridge`/`libraryBridge` 字段名与既有 `ProcessingPanel.vue`/`LibraryPanel.vue` 的既有契约不变，未在本批修改其内部实现。
