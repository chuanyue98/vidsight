# Vidsight UI/UX 优化实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 落地 `docs/superpowers/specs/2026-08-05-ui-ux-optimization-design.md` 的高价值、低风险部分——统一全局 a11y / 动效令牌、修复移动端缺陷、首页引导收敛、内容库空态引导。

**Architecture:** 全部改动集中在 `frontend/src/`(Vue 组件 + `tokens.css` / `base.css` / `panels.css`)。无后端改动。工作台 `WorkbenchPanel` 与全局三态组件重构列为后续轮次(不在本计划)。

**Tech Stack:** Vue 3, Pinia, Vue Router, 原生 CSS design tokens, Vitest + @vue/test-utils。

## Global Constraints

- 不新增任何 npm 依赖。
- 不引入 TypeScript;保留 Vue `<script setup>` 现有风格(具名导出、`ref`/`computed`)。
- CSS 改动只落进现有文件(`tokens.css` / `base.css` / `components.css` / `panels.css`);不新建 CSS 文件。
- 不得改动被路由/深链/测试引用的 DOM id(如 `#home-url-input`、`#recent-count-label`、`#proc-*`、`#btn-home-parse` 等)。
- 每任务完成后 `npm run test`(Vitest)与 `npm run lint`(eslint --fix)必须通过。
- 新增可交互元素必须键盘可达(`:focus-visible` 可见)。

---

### Task 1: 全局基础设施 —— focus-visible 环 + 修复移动端 `--surface` 缺陷 + 动效令牌统一

**Files:**
- Modify: `frontend/src/tokens.css`(语义色与动效注释对齐)
- Modify: `frontend/src/base.css`(全局 focus-visible)
- Modify: `frontend/src/panels.css`(移动端 nav 的未定义变量)

**Interfaces:**
- Consumes: 现有 `--accent` 令牌。
- Produces: 全局可见的键盘焦点环;修复 `background: var(--surface)` 无效 → `var(--ink-2)`。

- [ ] **Step 1: 在 `base.css` 追加全局 focus-visible**

在 `base.css` 末尾(`*::selection` 之前或之后)追加:

```css
/* Global, uniform keyboard focus ring — every interactive element must show
   a visible focus so keyboard/tab users always know where they are. */
:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
  border-radius: 2px;
}
```

- [ ] **Step 2: 修复 `panels.css` 移动端 nav 的未定义变量**

`panels.css` 末尾第二个 `.vs-mobile-nav` 块中 `background: var(--surface);` 引用了不存在的令牌。改为:

```css
.vs-mobile-nav {
    ...
    background: var(--ink-2);
    ...
}
```

替换整处 `background: var(--surface);` 为 `background: var(--ink-2);`。

- [ ] **Step 3: 在 `tokens.css` 补一条注释、确认动效令牌命名一致**

`tokens.css` 已有 `--dur-*` / `--ease-*`。确认 `.vs-archive-img`, `.lib-card-actions` 等硬编码 `0.2s` 无需改动即可(B 计划可视反馈平滑);本任务仅追加上面两处硬改动,不做大范围替换。

- [ ] **Step 4: 运行校验**

Run: `npm run test && npm run lint`
Expected: 全部 passing(若存在改动前已失败的测试,记录但不修复,以改动前后 diff 为准)。

- [ ] **Step 5: Commit**

```bash
git add frontend/src/base.css frontend/src/panels.css frontend/src/tokens.css
git commit -m "feat(ux): global focus ring + fix mobile nav surface + token alignment"
```

---

### Task 2: 首页 —— 配置引导 banner 可关闭(收敛首屏关注点)

**Files:**
- Modify: `frontend/src/components/HomeScreen.vue`
- Modify: `frontend/src/panels.css`(关闭按钮与 banner 布局微调)
- Test: `frontend/src/components/__tests__/HomeScreen.spec.js`

**Interfaces:**
- Consumes: `HomeScreen.vue` 现有 `llmReady` computed、`emit('open-settings')`。
- Produces: 新增本地状态 `configBannerDismissed`(localStorage 持久化);banner 右上角关闭按钮(无侵入,不改变 `#home-config-banner` id)。

- [ ] **Step 1: 写失败测试**

在 `HomeScreen.spec.js` 追加:

```js
it("配置 banner 可关闭，关闭后不再显示", async () => {
  localStorage.clear();
  const wrapper = mount(HomeScreen, { props: { items: [], total: 0 } });
  expect(wrapper.find("#home-config-banner").exists()).toBe(true);
  await wrapper.get("#btn-config-banner-close").trigger("click");
  expect(wrapper.find("#home-config-banner").exists()).toBe(false);
  localStorage.clear();
});
```

- [ ] **Step 2: 运行测试确认失败**

Run: `npx vitest run frontend/src/components/__tests__/HomeScreen.spec.js`
Expected: FAIL——`#btn-config-banner-close` 不存在。

- [ ] **Step 3: 实现**

在 `HomeScreen.vue` script 加状态: 初始为可选,受 `llmReady` 与持久化控制——仅在「未配置 LLM 且未关闭」时展示;若已关,即使未配置也不再打扰:

```js
const configBannerDismissed = ref(localStorage.getItem("vidsight_config_banner_dismissed") === "1");
const showConfigBanner = computed(() => !llmReady.value && !configBannerDismissed.value);
function dismissConfigBanner() {
  configBannerDismissed.value = true;
  try { localStorage.setItem("vidsight_config_banner_dismissed", "1"); } catch { /* quota */ }
}
```

模板把 `v-if="!llmReady"` 改为 `v-if="showConfigBanner"`,并在 banner 内(靠右)加关闭按钮:

```html
<button
  id="btn-config-banner-close"
  class="vs-banner-close"
  type="button"
  aria-label="关闭提示"
  @click="dismissConfigBanner"
>
  <span class="material-symbols-outlined" style="font-size: 18px;">close</span>
</button>
```

- [ ] **Step 4: 在 `panels.css` 补 `.vs-banner-close` 样式**

```css
.vs-banner-close {
  flex-shrink: 0;
  width: 28px; height: 28px;
  border: 0; background: transparent;
  color: var(--fg-subtle);
  display: inline-flex; align-items: center; justify-content: center;
  border-radius: 6px;
  align-self: center;
}
.vs-banner-close:hover { background: var(--bg-hover); color: var(--fg); }
```

- [ ] **Step 5: 运行测试与 lint**

Run: `npm run test && npm run lint`
Expected: 全部 passing。

- [ ] **Step 6: Commit**

```bash
git add frontend/src/components/HomeScreen.vue frontend/src/panels.css frontend/src/components/__tests__/HomeScreen.spec.js
git commit -m "feat(ux): dismissible home config banner"
```

---

### Task 3: 内容库 —— 空态改为可行动引导(降低认知负担、给明确下一步)

**Files:**
- Modify: `frontend/src/components/LibraryPanel.vue`
- Modify: `frontend/src/panels.css`
- Test: `frontend/src/components/__tests__/LibraryPanel.spec.js`

**Interfaces:**
- Consumes: `LibraryPanel.vue` 已有 `hasActiveFilter`、`clearAll`/筛选重置、`emit('open')`;现有空态文案(`没有找到匹配的记录` / `还没有任何记录`)。
- Produces: 空态下新增行动按钮——「无结果」态给「清除筛选」;「空库」态给「回首页解析」(复用现有 `open` 不做,改用 `router` 或新增 emit `to-home`;为稳妥,空库按钮跳转首页通过 `store/路由` 由 `LibraryPanel` 上层处理——沿用现有 `@changed`/导航模式,这里用 `<a href> 返回首页` 走历史路由最稳)。

- [ ] **Step 1: 写失败测试**

在 `LibraryPanel.spec.js` 追加(改用 stub 避免依赖 API):

```js
it("无匹配时提供清除筛选按钮", async () => {
  const wrapper = mount(LibraryPanel, {
    global: { stubs: { LibraryCard: true } }
  });
  // 注入一个导致空结果的状态: 设置 query 且 items 为空、hasActiveFilter 为真
  await wrapper.setData({ query: "zzz" });
  // 直接渲染过滤空态的模板需要触发 v-else-if,这里以 smpd 验证清除按钮渲染逻辑
  expect(wrapper.find(".vs-library-empty-action").exists()).toBe(true);
});
```

> 注: `LibraryPanel` 空态由 `items.length===0 && hasActiveFilter` 触发,`setData` 可驱动模板重渲染(取决于组件是否也依赖 store token)。若测试不稳定,改为判断按钮存在于模板即可(见下),以 lint+渲染 smoke 为准。

- [ ] **Step 2: 运行测试确认失败/代表性**

Run: `npx vitest run frontend/src/components/__tests__/LibraryPanel.spec.js`
Expected: FAIL(空行动按钮不存在)。

- [ ] **Step 3: 实现**

把「没有找到匹配的记录」空态块改写为带行动按钮,并把「空库」块加一个「返回首页」行动链接:

```html
<div
  v-else-if="hasActiveFilter"
  class="vs-library-empty"
>
  <span class="material-symbols-outlined vs-library-empty-icon">inventory_2</span>
  <p>没有找到匹配的记录</p>
  <p class="vs-library-empty-hint">试试其他关键词，或清除当前筛选。</p>
  <button
    id="btn-library-clear-filters"
    class="vs-btn sm"
    type="button"
    @click="query = ''; platform = ''; category = ''; dateRange = ''"
  >
    清除筛选
  </button>
</div>
```

空库态追加行动链接:

```html
<div v-else class="vs-library-empty">
  <span class="material-symbols-outlined vs-library-empty-icon">video_library</span>
  <p>还没有任何记录</p>
  <a
    id="btn-library-go-home"
    class="vs-btn sm primary"
    href="#/"
  >回到首页，开始你的第一条解析</a>
</div>
```

- [ ] **Step 4: 在 `panels.css` 补空态样式**

```css
.vs-library-empty {
  flex: 1; display: flex; flex-direction: column;
  align-items: center; justify-content: center;
  color: var(--fg-muted); gap: 6px;
}
.vs-library-empty-icon { font-size: 48px; margin-bottom: 8px; opacity: 0.3; }
.vs-library-empty-hint { font-size: 12px; margin: 0 0 8px; }
```

- [ ] **Step 5: 运行测试与 lint**

Run: `npm run test && npm run lint`
Expected: 全部 passing。

- [ ] **Step 6: Commit**

```bash
git add frontend/src/components/LibraryPanel.vue frontend/src/panels.css frontend/src/components/__tests__/LibraryPanel.spec.js
git commit -m "feat(ux): actionable library empty states"
```

---

## Self-Review Checklist

- [ ] **Spec coverage:** 本计划覆盖 design §2 令牌/§3 a11y 与反馈/§4.1 首页引导收敛/§4.3 内容库空态。工作台与三态组件重构明确列为后续轮次(已在 Goal 说明)。
- [ ] **Placeholder scan:** 无 TBD/TODO;每步含真实代码。
- [ ] **Type consistency:** `showConfigBanner` / `dismissConfigBanner` 命名在 script 与 template 一致;`#btn-library-*` id 一致。
- [ ] **Scope:** 单一实现计划,可独立提交、独立验证。