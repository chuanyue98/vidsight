# 设置页（独立屏幕）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把设置从 `SettingsModal` 弹窗升级为独立 `/settings` 屏幕（左侧锚点导航 + 分组卡片），补充暴露 `custom_prompt` / `key_point_count` / `show_emoji` 三个总结参数并打通前后端数据流，删除弹窗。

**Architecture:** 复用现有 `activeScreen` 多屏模式（App.vue 的 `v-show` section + vue-router 空渲染路由同步 URL）。新组件 `SettingsPanel.vue` 通过 `active` prop 感知激活并重读 localStorage；配置的消费方 `frontend/src/lib/api.js` 的 `getAnalysisConfig()` 增加三个新字段；后端仅 `analyze_local` 增加 3 个 Form 参数（URL 分析的 `AnalyzeRequest` 已支持）。

**Tech Stack:** Vue 3 `<script setup>` + vue-router（hash 模式）、vitest + @vue/test-utils（jsdom）、FastAPI + pytest（httpx ASGI）。

**Spec:** `docs/superpowers/specs/2026-07-08-settings-page-design.md`

## Global Constraints

- UI 文案一律中文；代码注释遵循现有风格（少而精，中文可）
- 表单字段的元素 id 与旧弹窗保持一致（`#api_base`、`#use_llm` 等），新字段 id 为 `#custom_prompt`、`#key_point_count`、`#show_emoji`
- 组件不写 `<style>` 块，沿用内联样式 + `style.css` 全局类（`vs-card`、`vs-eyebrow`、`vs-url`、`vs-btn`）的现有约定
- localStorage key 与字段名一一对应（现状如此，不引入前缀）
- 前端命令在仓库根目录运行：`npx vitest run <path>`（全量 `npm test`）；后端 `uv run pytest <path>`
- 最后必须 `npm run build` 并提交 `web/static/` 产物（CI 强制）
- 当前分支 `feature/settings-page`，每个 Task 一个 commit

---

### Task 1: api.js 增加三个总结参数

**Files:**
- Modify: `frontend/src/lib/api.js:1-67`
- Test: `frontend/src/lib/__tests__/api.spec.js`（新建）

**Interfaces:**
- Produces: `getAnalysisConfig()` 返回对象新增 `custom_prompt: string`、`key_point_count: number`、`show_emoji: boolean`；`createLocalAnalysisFormData(file)` 的 FormData 新增同名三项（`key_point_count`/`show_emoji` 为字符串）。Task 2 的后端 Form 参数名与此对齐。

- [ ] **Step 1: 写失败测试**

新建 `frontend/src/lib/__tests__/api.spec.js`：

```js
import { describe, it, expect, beforeEach } from "vitest";
import { getAnalysisConfig, createLocalAnalysisFormData } from "../api.js";

describe("getAnalysisConfig 总结参数", () => {
  beforeEach(() => localStorage.clear());

  it("默认值：custom_prompt 空、key_point_count 0、show_emoji false", () => {
    const config = getAnalysisConfig();
    expect(config.custom_prompt).toBe("");
    expect(config.key_point_count).toBe(0);
    expect(config.show_emoji).toBe(false);
  });

  it("从 localStorage 读取三个总结参数", () => {
    localStorage.setItem("custom_prompt", "突出技术细节");
    localStorage.setItem("key_point_count", "6");
    localStorage.setItem("show_emoji", "true");
    const config = getAnalysisConfig();
    expect(config.custom_prompt).toBe("突出技术细节");
    expect(config.key_point_count).toBe(6);
    expect(config.show_emoji).toBe(true);
  });

  it("key_point_count 非法值回落为 0", () => {
    localStorage.setItem("key_point_count", "abc");
    expect(getAnalysisConfig().key_point_count).toBe(0);
  });

  it("createLocalAnalysisFormData 携带三个总结参数", () => {
    localStorage.setItem("custom_prompt", "要点加粗");
    localStorage.setItem("key_point_count", "8");
    localStorage.setItem("show_emoji", "true");
    const fd = createLocalAnalysisFormData(new File(["x"], "a.mp3"));
    expect(fd.get("custom_prompt")).toBe("要点加粗");
    expect(fd.get("key_point_count")).toBe("8");
    expect(fd.get("show_emoji")).toBe("true");
  });
});
```

- [ ] **Step 2: 跑测试确认失败**

Run: `npx vitest run frontend/src/lib/__tests__/api.spec.js`
Expected: FAIL——`custom_prompt` 为 `undefined`（字段尚不存在）

- [ ] **Step 3: 最小实现**

`frontend/src/lib/api.js` 三处修改。

`DEFAULT_CONFIG` 中 `zhihu_cookies: ""` 之后插入：

```js
  custom_prompt: "",
  key_point_count: 0,
  show_emoji: false,
```

`getAnalysisConfig()` 中 `zhihu_cookies` 行之后插入（`parseInt` 非法回落 0）：

```js
  custom_prompt: stored("custom_prompt", DEFAULT_CONFIG.custom_prompt),
  key_point_count: parseInt(stored("key_point_count", String(DEFAULT_CONFIG.key_point_count)), 10) || 0,
  show_emoji: localStorage.getItem("show_emoji") === "true",
```

`createLocalAnalysisFormData` 中 `formData.append("use_llm", ...)` 行之后插入：

```js
  formData.append("custom_prompt", config.custom_prompt);
  formData.append("key_point_count", String(config.key_point_count));
  formData.append("show_emoji", String(config.show_emoji));
```

- [ ] **Step 4: 跑测试确认通过**

Run: `npx vitest run frontend/src/lib/__tests__/api.spec.js`
Expected: PASS（4 个用例）

- [ ] **Step 5: 回归全量前端测试**

Run: `npm test`
Expected: 全部 PASS（`createAnalyzePayload` 是 spread，自动携带新字段，不破坏现有用例）

- [ ] **Step 6: Commit**

```bash
git add frontend/src/lib/api.js frontend/src/lib/__tests__/api.spec.js
git commit -m "feat(frontend): expose summary params in analysis config"
```

---

### Task 2: 后端 analyze_local 接收三个总结参数

**Files:**
- Modify: `web/app.py:339-376`（`analyze_local` 函数）
- Test: `tests/test_api.py`（追加用例）

**Interfaces:**
- Consumes: Task 1 的 FormData 字段名 `custom_prompt` / `key_point_count` / `show_emoji`
- Produces: `analyze_local` 构造的 `AnalyzeRequest` 携带这三个字段（`web/schemas.py` 的 `AnalyzeRequest` 已有定义，无需改 schema）

- [ ] **Step 1: 写失败测试**

在 `tests/test_api.py` 文件末尾追加：

```python
@pytest.mark.anyio
async def test_analyze_local_passes_summary_params(client):
    captured = {}

    def fake_build_service():
        service = MagicMock()

        async def fake_analyze_local_file(**kwargs):
            captured.update(kwargs)
            yield {"done": True, "payload": {"video": {"id": "local-1"}}}

        service.analyze_local_file = fake_analyze_local_file
        return service

    with patch("web.app.build_analysis_service", side_effect=fake_build_service):
        response = await client.post(
            "/api/analyze/local",
            files={"file": ("a.mp3", b"fake-audio", "audio/mpeg")},
            data={
                "custom_prompt": "突出结论",
                "key_point_count": "6",
                "show_emoji": "true",
            },
        )
        assert response.status_code == 200
        await response.aread()

    config = captured["config"]
    assert config.custom_prompt == "突出结论"
    assert config.key_point_count == 6
    assert config.show_emoji is True
```

- [ ] **Step 2: 跑测试确认失败**

Run: `uv run pytest tests/test_api.py::test_analyze_local_passes_summary_params -v`
Expected: FAIL——`config.custom_prompt == "突出结论"` 断言失败（收到默认空串，Form 参数未定义）

- [ ] **Step 3: 最小实现**

`web/app.py` 的 `analyze_local` 签名中，`temperature: float = Form(0.2),` 之后插入：

```python
    custom_prompt: str = Form(""),
    key_point_count: int = Form(0),
    show_emoji: bool = Form(False),
```

同函数内构造 `AnalyzeRequest` 的 `config = AnalyzeRequest(` 调用中，`temperature=temperature,` 之后插入：

```python
        custom_prompt=custom_prompt,
        key_point_count=key_point_count,
        show_emoji=show_emoji,
```

- [ ] **Step 4: 跑测试确认通过**

Run: `uv run pytest tests/test_api.py::test_analyze_local_passes_summary_params -v`
Expected: PASS

- [ ] **Step 5: 回归后端测试**

Run: `uv run pytest tests/test_api.py -q`
Expected: 全部 PASS

- [ ] **Step 6: Commit**

```bash
git add web/app.py tests/test_api.py
git commit -m "feat(api): accept summary params on local file analysis"
```

---

### Task 3: SettingsPanel 组件（左侧锚点导航 + 分组卡片）

**Files:**
- Create: `frontend/src/components/SettingsPanel.vue`
- Modify: `frontend/src/style.css`（文件末尾追加设置屏样式类）
- Test: `frontend/src/components/__tests__/SettingsPanel.spec.js`（新建）

**Interfaces:**
- Consumes: `notify` from `frontend/src/lib/ui.js`（与旧弹窗相同）
- Produces: 组件 `SettingsPanel`，props `{ active: Boolean }`；`active` 变 true 时从 localStorage 重读；`#btn-settings-save` 点击保存全部字段。Task 5 在 App.vue 以 `<SettingsPanel :active="activeScreen === 'settings'" />` 挂载。

- [ ] **Step 1: 写失败测试**

新建 `frontend/src/components/__tests__/SettingsPanel.spec.js`（迁移原 SettingsModal 测试语义 + 新字段 + 锚点导航）：

```js
import { describe, it, expect, beforeEach, vi } from "vitest";
import { mount } from "@vue/test-utils";
import SettingsPanel from "../SettingsPanel.vue";

vi.mock("../../lib/ui.js", () => ({ notify: vi.fn() }));
import { notify } from "../../lib/ui.js";

describe("SettingsPanel", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    Element.prototype.scrollIntoView = vi.fn();
  });

  it("开关默认值：use_llm/allow_asr 勾选，allow_archive/show_emoji/sync_on_complete 不勾选", () => {
    const wrapper = mount(SettingsPanel, { props: { active: true } });
    expect(wrapper.get("#use_llm").element.checked).toBe(true);
    expect(wrapper.get("#allow_asr").element.checked).toBe(true);
    expect(wrapper.get("#allow_archive").element.checked).toBe(false);
    expect(wrapper.get("#show_emoji").element.checked).toBe(false);
    expect(wrapper.get("#sync_on_complete").element.checked).toBe(false);
  });

  it("激活时从 localStorage 加载已存值（含新字段）", () => {
    localStorage.setItem("api_base", "https://custom.example/v1");
    localStorage.setItem("custom_prompt", "突出要点");
    localStorage.setItem("key_point_count", "6");
    localStorage.setItem("show_emoji", "true");
    const wrapper = mount(SettingsPanel, { props: { active: true } });
    expect(wrapper.get("#api_base").element.value).toBe("https://custom.example/v1");
    expect(wrapper.get("#custom_prompt").element.value).toBe("突出要点");
    expect(wrapper.get("#key_point_count").element.value).toBe("6");
    expect(wrapper.get("#show_emoji").element.checked).toBe(true);
  });

  it("active 由 false 变 true 时重新读取 localStorage", async () => {
    const wrapper = mount(SettingsPanel, { props: { active: false } });
    localStorage.setItem("model", "gpt-x");
    await wrapper.setProps({ active: true });
    expect(wrapper.get("#model").element.value).toBe("gpt-x");
  });

  it("保存把全部字段写回 localStorage 并 notify", async () => {
    const wrapper = mount(SettingsPanel, { props: { active: true } });
    await wrapper.get("#api_base").setValue("https://new.example/v1");
    await wrapper.get("#custom_prompt").setValue("使用表格");
    await wrapper.get("#key_point_count").setValue("8");
    await wrapper.get("#show_emoji").setValue(true);
    await wrapper.get("#btn-settings-save").trigger("click");

    expect(localStorage.getItem("api_base")).toBe("https://new.example/v1");
    expect(localStorage.getItem("custom_prompt")).toBe("使用表格");
    expect(localStorage.getItem("key_point_count")).toBe("8");
    expect(localStorage.getItem("show_emoji")).toBe("true");
    expect(notify).toHaveBeenCalledWith("配置已保存", "success");
  });

  it("渲染 5 个分组卡片和对应锚点", () => {
    const wrapper = mount(SettingsPanel, { props: { active: true } });
    const anchors = wrapper.findAll(".vs-settings-anchor");
    expect(anchors).toHaveLength(5);
    expect(wrapper.find("#sec-llm").exists()).toBe(true);
    expect(wrapper.find("#sec-asr").exists()).toBe(true);
    expect(wrapper.find("#sec-summary").exists()).toBe(true);
    expect(wrapper.find("#sec-cookies").exists()).toBe(true);
    expect(wrapper.find("#sec-sync").exists()).toBe(true);
  });

  it("点击锚点滚动到对应分组并高亮", async () => {
    const wrapper = mount(SettingsPanel, {
      props: { active: true },
      attachTo: document.body,
    });
    const anchors = wrapper.findAll(".vs-settings-anchor");
    await anchors[2].trigger("click");
    expect(anchors[2].classes()).toContain("active");
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled();
    wrapper.unmount();
  });
});
```

- [ ] **Step 2: 跑测试确认失败**

Run: `npx vitest run frontend/src/components/__tests__/SettingsPanel.spec.js`
Expected: FAIL——无法解析 `../SettingsPanel.vue`（文件不存在）

- [ ] **Step 3: 实现组件**

新建 `frontend/src/components/SettingsPanel.vue`：

```vue
<script setup>
import { reactive, ref, watch, onMounted, onBeforeUnmount } from "vue";
import { notify } from "../lib/ui.js";

const props = defineProps({
  active: { type: Boolean, default: false },
});

const FIELD_DEFAULTS = {
  api_base: "", api_key: "", model: "", temperature: "",
  asr_model: "base", asr_language: "",
  use_llm: true, custom_prompt: "", key_point_count: "0", show_emoji: false,
  zhihu_cookies: "",
  allow_asr: true, allow_archive: false,
  notion_api_key: "", notion_parent_id: "", obsidian_vault_path: "",
  feishu_app_id: "", feishu_app_secret: "", feishu_folder_token: "",
  sync_on_complete: false,
};
const CHECKBOX_KEYS = ["use_llm", "allow_asr", "allow_archive", "show_emoji", "sync_on_complete"];
const DEFAULT_FALSE_CHECKBOXES = ["allow_archive", "show_emoji", "sync_on_complete"];

const SECTIONS = [
  { id: "sec-llm", label: "模型服务" },
  { id: "sec-asr", label: "转写 (ASR)" },
  { id: "sec-summary", label: "总结偏好" },
  { id: "sec-cookies", label: "平台 Cookie" },
  { id: "sec-sync", label: "归档与同步" },
];

const form = reactive({ ...FIELD_DEFAULTS });
const activeSection = ref(SECTIONS[0].id);
const contentRef = ref(null);
let observer = null;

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

watch(() => props.active, (v) => { if (v) load(); }, { immediate: true });

function onSave() {
  for (const k of Object.keys(FIELD_DEFAULTS)) {
    localStorage.setItem(k, CHECKBOX_KEYS.includes(k) ? String(form[k]) : form[k]);
  }
  notify("配置已保存", "success");
}

function goTo(id) {
  activeSection.value = id;
  document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
}

// 滚动联动高亮为纯增强：测试环境（jsdom）无 IntersectionObserver 时跳过
onMounted(() => {
  if (typeof IntersectionObserver === "undefined") return;
  observer = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (entry.isIntersecting) {
        activeSection.value = entry.target.id;
        break;
      }
    }
  }, { root: contentRef.value, rootMargin: "0px 0px -70% 0px", threshold: 0 });
  for (const s of SECTIONS) {
    const el = document.getElementById(s.id);
    if (el) observer.observe(el);
  }
});
onBeforeUnmount(() => observer?.disconnect());
</script>

<template>
  <div class="vs-settings-layout">
    <!-- 左侧锚点导航 -->
    <nav class="vs-settings-nav">
      <div class="vs-settings-nav-inner">
        <button
          v-for="s in SECTIONS"
          :key="s.id"
          type="button"
          class="vs-btn ghost vs-settings-anchor"
          :class="{ active: activeSection === s.id }"
          style="justify-content: flex-start; font-size: 13px;"
          @click="goTo(s.id)"
        >{{ s.label }}</button>
      </div>
    </nav>

    <!-- 右侧内容区 -->
    <div ref="contentRef" style="flex: 1; min-width: 0; overflow-y: auto; display: flex; flex-direction: column; gap: 16px; padding: 8px 6px 0 0;">

      <div id="sec-llm" class="vs-card" style="padding: 20px; display: flex; flex-direction: column; gap: 14px;">
        <h3 style="font-size: 14px; font-weight: 600;">模型服务</h3>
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
      </div>

      <div id="sec-asr" class="vs-card" style="padding: 20px; display: flex; flex-direction: column; gap: 14px;">
        <h3 style="font-size: 14px; font-weight: 600;">转写 (ASR)</h3>
        <label style="display: flex; align-items: center; gap: 10px; cursor: pointer;">
          <input type="checkbox" id="allow_asr" v-model="form.allow_asr" style="accent-color: var(--accent);" />
          <span style="font-size: 13px; color: var(--fg);">允许本地转写 (ASR)</span>
        </label>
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
      </div>

      <div id="sec-summary" class="vs-card" style="padding: 20px; display: flex; flex-direction: column; gap: 14px;">
        <h3 style="font-size: 14px; font-weight: 600;">总结偏好</h3>
        <label style="display: flex; align-items: center; gap: 10px; cursor: pointer;">
          <input type="checkbox" id="use_llm" v-model="form.use_llm" style="accent-color: var(--accent);" />
          <span style="font-size: 13px; color: var(--fg);">启用 LLM 智能总结</span>
        </label>
        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px; align-items: end;">
          <div>
            <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">要点条数（0 = 自动 5-10 条）</label>
            <input id="key_point_count" v-model="form.key_point_count" type="number" min="0" step="1" class="vs-url" style="width: 100%; padding: 8px 12px;" placeholder="0" />
          </div>
          <label style="display: flex; align-items: center; gap: 10px; cursor: pointer; padding-bottom: 8px;">
            <input type="checkbox" id="show_emoji" v-model="form.show_emoji" style="accent-color: var(--accent);" />
            <span style="font-size: 13px; color: var(--fg);">要点中加入 emoji</span>
          </label>
        </div>
        <div>
          <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">自定义总结要求 (可选)</label>
          <textarea id="custom_prompt" v-model="form.custom_prompt" class="vs-url" rows="3" style="width: 100%; padding: 8px 12px; resize: vertical; font-size: 12px;" placeholder="例如: 突出技术架构细节，使用 Markdown 表格..."></textarea>
        </div>
      </div>

      <div id="sec-cookies" class="vs-card" style="padding: 20px; display: flex; flex-direction: column; gap: 14px;">
        <h3 style="font-size: 14px; font-weight: 600;">平台 Cookie</h3>
        <div>
          <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">Zhihu Cookies (可选)</label>
          <textarea id="zhihu_cookies" v-model="form.zhihu_cookies" class="vs-url" rows="4" style="width: 100%; padding: 8px 12px; resize: vertical; font-family: monospace; font-size: 12px;" placeholder="粘贴浏览器导出的 Cookie：支持 Netscape 文件格式，或 name=value; name2=value2 字符串"></textarea>
        </div>
      </div>

      <div id="sec-sync" class="vs-card" style="padding: 20px; display: flex; flex-direction: column; gap: 14px;">
        <h3 style="font-size: 14px; font-weight: 600;">归档与同步</h3>
        <label style="display: flex; align-items: center; gap: 10px; cursor: pointer;">
          <input type="checkbox" id="allow_archive" v-model="form.allow_archive" style="accent-color: var(--accent);" />
          <span style="font-size: 13px; font-weight: 600; color: var(--accent);">开启原始数据归档 (视频/图片/弹幕)</span>
        </label>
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
        <label style="display: flex; align-items: center; gap: 10px; cursor: pointer;">
          <input type="checkbox" id="sync_on_complete" v-model="form.sync_on_complete" style="accent-color: var(--accent);" />
          <span style="font-size: 13px; color: var(--accent); font-weight: 600;">解析完成后自动同步笔记</span>
        </label>
      </div>

      <!-- 底部固定保存栏 -->
      <div style="position: sticky; bottom: 0; padding: 12px 0; background: var(--ink-1); border-top: 1px solid var(--line);">
        <button class="vs-btn primary" style="width: 100%; justify-content: center;" id="btn-settings-save" @click="onSave">
          保存配置
        </button>
      </div>
    </div>
  </div>
</template>
```

同时在 `frontend/src/style.css` 文件末尾追加（布局、锚点高亮、窄屏折叠——内联样式做不了媒体查询，故用类）：

```css
/* ===== 设置屏：左锚点导航 + 分组卡片 ===== */
.vs-settings-layout { display: flex; gap: 24px; flex: 1; min-height: 0; width: 100%; max-width: 960px; margin: 0 auto; }
.vs-settings-nav { width: 160px; flex-shrink: 0; padding-top: 8px; }
.vs-settings-nav-inner { position: sticky; top: 0; display: flex; flex-direction: column; gap: 4px; }
.vs-settings-anchor.active { background: var(--ink-2); color: var(--ink-11); }
@media (max-width: 720px) {
  .vs-settings-layout { flex-direction: column; }
  .vs-settings-nav { width: 100%; padding-top: 0; }
  .vs-settings-nav-inner { position: static; flex-direction: row; overflow-x: auto; }
}
```

- [ ] **Step 4: 跑测试确认通过**

Run: `npx vitest run frontend/src/components/__tests__/SettingsPanel.spec.js`
Expected: PASS（7 个用例）

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/SettingsPanel.vue frontend/src/style.css frontend/src/components/__tests__/SettingsPanel.spec.js
git commit -m "feat(frontend): add SettingsPanel screen component"
```

---

### Task 4: 注册 /settings 路由

**Files:**
- Modify: `frontend/src/router.js:6-31`（routes 数组）
- Test: `frontend/src/__tests__/router.spec.js`（改 2 处）

**Interfaces:**
- Produces: 命名路由 `settings`（path `/settings`）；现有 `router.afterEach` 会对非 workbench 路由调用 `showScreen(to.name)`，`settings` 自动获得同步行为，无需新增守卫逻辑

- [ ] **Step 1: 写失败测试**

`frontend/src/__tests__/router.spec.js` 中，用例 `"exports a configured vue-router instance"` 内追加一行断言：

```js
    expect(router.hasRoute("settings")).toBe(true);
```

用例 `"calls window.__vidsightApp.showScreen when navigating to non-workbench routes"` 末尾追加：

```js
    await router.push("/settings");
    expect(showScreenSpy).toHaveBeenCalledWith("settings");
```

- [ ] **Step 2: 跑测试确认失败**

Run: `npx vitest run frontend/src/__tests__/router.spec.js`
Expected: FAIL——`hasRoute("settings")` 为 false

- [ ] **Step 3: 最小实现**

`frontend/src/router.js` 的 routes 数组中，`processing` 路由对象之后插入：

```js
  {
    path: '/settings',
    name: 'settings',
    component: { render: () => null }
  },
```

- [ ] **Step 4: 跑测试确认通过**

Run: `npx vitest run frontend/src/__tests__/router.spec.js`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add frontend/src/router.js frontend/src/__tests__/router.spec.js
git commit -m "feat(frontend): add /settings route"
```

---

### Task 5: App.vue 接入设置屏，删除 SettingsModal

**Files:**
- Modify: `frontend/src/App.vue`（script 头部 import、状态、sidebar 按钮、screens 容器、SettingsModal 挂载点）
- Delete: `frontend/src/components/SettingsModal.vue`、`frontend/src/components/__tests__/SettingsModal.spec.js`
- Test: `frontend/src/__tests__/App.spec.js`（追加用例）

**Interfaces:**
- Consumes: Task 3 的 `SettingsPanel`（props `{ active }`）、Task 4 的 `settings` 路由

- [ ] **Step 1: 写失败测试**

`frontend/src/__tests__/App.spec.js` 顶部 import 区追加：

```js
import SettingsPanel from "../components/SettingsPanel.vue";
```

describe 块末尾（`postMessage youtube progress` 用例之后）追加两个用例：

```js
  it("点击侧边栏设置按钮切换到设置屏并高亮按钮", async () => {
    const wrapper = mountApp();
    await flushPromises();

    await wrapper.get("#btn-sidebar-settings").trigger("click");
    await flushPromises();

    expect(wrapper.find("#screen-settings").isVisible()).toBe(true);
    expect(wrapper.find("#screen-home").isVisible()).toBe(false);
    expect(wrapper.get("#btn-sidebar-settings").classes()).toContain("active");
    expect(wrapper.find("#screen-settings").findComponent(SettingsPanel).exists()).toBe(true);
    expect(router.currentRoute.value.path).toBe("/settings");
  });

  it("设置屏不再以弹窗形式存在", () => {
    const wrapper = mountApp();
    expect(wrapper.find("#settings-modal").exists()).toBe(false);
  });
```

- [ ] **Step 2: 跑测试确认失败**

Run: `npx vitest run frontend/src/__tests__/App.spec.js`
Expected: FAIL——`#screen-settings` 不存在

- [ ] **Step 3: 修改 App.vue**

四处修改：

1. import 区：`import SettingsModal from "./components/SettingsModal.vue";` 替换为

```js
import SettingsPanel from "./components/SettingsPanel.vue";
```

2. 状态区：删除 `const settingsOpen = ref(false);` 一行

3. sidebar 底栏按钮（原 `id="btn-sidebar-settings"` 行）替换为：

```html
<button class="vs-btn ghost icon vs-side-tool" id="btn-sidebar-settings" :class="{ active: activeScreen === 'settings' }" type="button" aria-label="设置" data-tip="设置" @click="showScreen('settings')"><span class="material-symbols-outlined mi-md">settings</span></button>
```

4. screens 容器内，`<!-- WORKBENCH SCREEN -->` section 之后追加：

```html
        <!-- SETTINGS SCREEN -->
        <section id="screen-settings" class="vs-screen" v-show="activeScreen === 'settings'" style="flex-direction: column; padding: 24px 32px; overflow: hidden;">
            <div style="margin-bottom: 16px; display: flex; align-items: center; gap: 12px; width: 100%; max-width: 960px; margin-left: auto; margin-right: auto;">
                <span class="material-symbols-outlined" style="color: var(--accent);">settings</span>
                <h2 style="font-size: 18px; font-weight: 600;">系统设置</h2>
            </div>
            <SettingsPanel :active="activeScreen === 'settings'" />
        </section>
```

同时删除模板尾部的：

```html
    <!-- Settings Modal -->
    <SettingsModal :open="settingsOpen" @close="settingsOpen = false" />
```

- [ ] **Step 4: 删除旧组件**

```bash
git rm frontend/src/components/SettingsModal.vue frontend/src/components/__tests__/SettingsModal.spec.js
```

- [ ] **Step 5: 跑测试确认通过**

Run: `npx vitest run frontend/src/__tests__/App.spec.js`
Expected: PASS（原有用例 + 新增 2 个）

- [ ] **Step 6: 回归全量前端测试**

Run: `npm test`
Expected: 全部 PASS（SettingsModal.spec 已随组件删除）

- [ ] **Step 7: Commit**

```bash
git add frontend/src/App.vue frontend/src/__tests__/App.spec.js
git commit -m "feat(frontend): replace settings modal with settings screen"
```

---

### Task 6: README 更新 + 前端构建产物

**Files:**
- Modify: `README.md:84-86`（「配置」一节）
- Modify: `web/static/`（`npm run build` 产物）

**Interfaces:**
- Consumes: 前 5 个 Task 全部完成

- [ ] **Step 1: 更新 README**

`README.md` 「配置」一节中，替换以下两段：

原文：

```markdown
Web 设置页可以配置 LLM API Base、API Key、模型、ASR 模型、ASR 语言、知乎 Cookie、是否启用本地转写和是否开启本地归档。

`/api/analyze` 还支持三个总结参数（暂未在设置页暴露）：`custom_prompt`（自定义总结要求）、`key_point_count`（固定要点条数，`0` 表示由模型自选 5-10 条）、`show_emoji`（要点中加入 emoji）。
```

替换为：

```markdown
Web 设置页（侧边栏 ⚙，独立 `/settings` 屏）按分组配置：模型服务（API Base/Key、模型、温度）、转写 ASR（开关、模型、语言）、总结偏好（LLM 总结开关、要点条数 `0`=自动 5-10 条、emoji、自定义总结要求）、平台 Cookie（知乎）、归档与笔记同步（原始数据归档、Notion/Obsidian/飞书、完成后自动同步）。所有配置保存在浏览器 localStorage，随请求携带。
```

- [ ] **Step 2: 构建前端**

Run: `npm run build`
Expected: 构建成功，`web/static/` 产物更新

- [ ] **Step 3: 全量回归**

Run: `npm test && ./run_tests.sh`
Expected: 前后端全部 PASS

- [ ] **Step 4: Commit**

```bash
git add README.md web/static
git commit -m "docs: describe settings screen groups; build frontend assets"
```
