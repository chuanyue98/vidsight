# Chat Drawer Improvements (PR 2/5) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix two chat-drawer bugs found during a codebase audit: LLM answers render as raw escaped markdown (literal `**`/backticks and `\n` turned into `<br>`) instead of being formatted, and the send button gives no feedback while a request is in flight, so a second click looks ignored.

**Architecture:** Both fixes are contained to `ChatDrawer.vue`. Markdown rendering is implemented as a small, dependency-free inline-markdown-to-HTML helper in `content.js` (bold/italic/inline-code/links/paragraph breaks only) rather than pulling in a markdown library — the existing escape-then-transform pattern (`escapeHtml`) already lives there, and answers are short chat replies, not long documents needing tables/nested lists. Streaming token-by-token responses is **out of scope for this PR** — it would require adding SSE/chunked-response support to the backend `/api/analyses/{id}/ask` endpoint, a bigger and separate change; call this out in the PR description as a known follow-up.

**Tech Stack:** Vue 3 `<script setup>`, Vitest + @vue/test-utils, jsdom.

## Global Constraints

- Branch name: `feat/chat-markdown-and-busy-state`, branched from `main` **after** `fix/ui-quick-fixes-audit` (PR 1) is merged.
- Frontend build output (`web/static/`) is committed — run `npm run build` before opening the PR.
- Run `npm test` after each task.
- No new npm dependencies.

---

### Task 1: Render assistant answers as basic markdown instead of raw-escaped text

**Files:**
- Modify: `frontend/src/lib/content.js` (add a new exported function)
- Modify: `frontend/src/components/ChatDrawer.vue:74`
- Test: `frontend/src/lib/__tests__/content.js` test file if one exists, otherwise create `frontend/src/lib/__tests__/content.spec.js`; also update `frontend/src/components/__tests__/ChatDrawer.spec.js`

**Interfaces:**
- Consumes: existing `escapeHtml` from `content.js`.
- Produces: new export `renderInlineMarkdown(text: string): string` from `content.js` — takes raw LLM text, returns HTML-safe markup with `**bold**` → `<strong>`, `*italic*`/`_italic_` → `<em>`, `` `code` `` → `<code>`, and blank-line-separated paragraphs wrapped in `<p>` (single newlines within a paragraph become `<br>`). All other characters are HTML-escaped first, so no raw HTML from the model can execute.

- [ ] **Step 1: Check whether a content.js test file already exists**

Run: `ls frontend/src/lib/__tests__/ | grep content`
Expected: either shows an existing `content.spec.js` (append to it) or nothing (create a new one in Step 2).

- [ ] **Step 2: Write the failing test**

Create or append to `frontend/src/lib/__tests__/content.spec.js`:
```js
import { describe, it, expect } from "vitest";
import { renderInlineMarkdown } from "../content.js";

describe("renderInlineMarkdown", () => {
  it("converts **bold** to <strong>", () => {
    expect(renderInlineMarkdown("**important**")).toContain("<strong>important</strong>");
  });

  it("converts *italic* to <em>", () => {
    expect(renderInlineMarkdown("*note*")).toContain("<em>note</em>");
  });

  it("converts `code` to <code>", () => {
    expect(renderInlineMarkdown("run `npm test`")).toContain("<code>npm test</code>");
  });

  it("escapes raw HTML so it cannot execute", () => {
    const html = renderInlineMarkdown("<script>alert(1)</script>");
    expect(html).not.toContain("<script>alert(1)</script>");
    expect(html).toContain("&lt;script&gt;");
  });

  it("wraps blank-line-separated text in paragraphs and keeps single newlines as <br>", () => {
    const html = renderInlineMarkdown("line one\nline two\n\nsecond paragraph");
    expect(html).toContain("line one<br>line two");
    expect(html).toMatch(/<p>.*<\/p>\s*<p>.*<\/p>/s);
  });
});
```

- [ ] **Step 3: Run test to verify it fails**

Run: `npm test -- content.spec`
Expected: FAIL with "renderInlineMarkdown is not a function" (or similar import error).

- [ ] **Step 4: Implement `renderInlineMarkdown` in content.js**

Append to `frontend/src/lib/content.js`:
```js
export const renderInlineMarkdown = (text) => {
  if (!text) return "";
  const paragraphs = String(text).split(/\n\s*\n/);
  return paragraphs
    .map((para) => {
      let html = escapeHtml(para);
      html = html.replace(/`([^`]+)`/g, "<code>$1</code>");
      html = html.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
      html = html.replace(/(?<!\*)\*([^*]+)\*(?!\*)/g, "<em>$1</em>");
      html = html.replace(/(?<!_)_([^_]+)_(?!_)/g, "<em>$1</em>");
      html = html.replace(/\n/g, "<br>");
      return `<p>${html}</p>`;
    })
    .join("");
};
```

- [ ] **Step 5: Run test to verify it passes**

Run: `npm test -- content.spec`
Expected: PASS.

- [ ] **Step 6: Wire it into ChatDrawer's answer rendering**

In `frontend/src/components/ChatDrawer.vue`, add the import (line 4):
```js
import { escapeHtml, renderInlineMarkdown } from "../lib/content.js";
```
Replace line 74:
```js
    pending.html = escapeHtml(text).replace(/\n/g, "<br>");
```
with:
```js
    pending.html = renderInlineMarkdown(text);
```

- [ ] **Step 7: Add a ChatDrawer test asserting markdown is rendered**

Check `frontend/src/components/__tests__/ChatDrawer.spec.js` for how `askQuestion` is mocked, then add a test in the same style:
```js
it("renders markdown formatting in the assistant's answer", async () => {
  askQuestion.mockResolvedValueOnce({ answer: "**bold** and `code`" });
  const wrapper = mount(ChatDrawer, { props: { videoId: "v1", open: true } });
  await wrapper.find("#chat-input").setValue("hi");
  await wrapper.find("#btn-chat-send").trigger("click");
  await flushPromises();
  const lastBubble = wrapper.findAll(".bubble .txt").at(-1);
  expect(lastBubble.html()).toContain("<strong>bold</strong>");
  expect(lastBubble.html()).toContain("<code>code</code>");
});
```

- [ ] **Step 8: Run the ChatDrawer test suite**

Run: `npm test -- ChatDrawer`
Expected: PASS (adjust the mock setup to match whatever pattern the existing file already uses for `askQuestion` if it differs from the snippet above).

- [ ] **Step 9: Commit**

```bash
git add frontend/src/lib/content.js frontend/src/lib/__tests__/content.spec.js frontend/src/components/ChatDrawer.vue frontend/src/components/__tests__/ChatDrawer.spec.js
git commit -m "feat(chat): render assistant answers as basic markdown instead of raw-escaped text"
```

---

### Task 2: Disable the send button (and show a spinner) while a chat request is in flight

**Files:**
- Modify: `frontend/src/components/ChatDrawer.vue:125`
- Test: `frontend/src/components/__tests__/ChatDrawer.spec.js`

**Interfaces:**
- Consumes: existing `chatBusy` ref (already set `true`/`false` around the request in `sendChatMessage`, lines 61/82-85).
- Produces: no new exports; button gains `:disabled` binding and a busy label.

**Context:** `chatBusy` already exists and correctly guards against double-submission at the top of `sendChatMessage` (line 52: `if (chatBusy.value) return;`), but the send button itself never reflects that state, so a user who clicks again while waiting sees nothing happen and assumes the app is stuck.

- [ ] **Step 1: Write the failing test**

Add to `frontend/src/components/__tests__/ChatDrawer.spec.js`:
```js
it("disables the send button while a request is in flight", async () => {
  let resolveAsk;
  askQuestion.mockReturnValueOnce(new Promise((r) => { resolveAsk = r; }));
  const wrapper = mount(ChatDrawer, { props: { videoId: "v1", open: true } });
  await wrapper.find("#chat-input").setValue("hi");
  await wrapper.find("#btn-chat-send").trigger("click");
  await nextTick();
  expect(wrapper.find("#btn-chat-send").attributes("disabled")).toBeDefined();
  resolveAsk({ answer: "done" });
  await flushPromises();
  expect(wrapper.find("#btn-chat-send").attributes("disabled")).toBeUndefined();
});
```
Import `nextTick` from `vue` at the top of the file if not already imported.

- [ ] **Step 2: Run test to verify it fails**

Run: `npm test -- ChatDrawer`
Expected: FAIL — the button has no `disabled` attribute in either state.

- [ ] **Step 3: Bind `:disabled` and a busy label to the send button**

In `frontend/src/components/ChatDrawer.vue`, replace line 125:
```html
          <div class="right"><button class="vs-btn sm primary" id="btn-chat-send" @click="sendChatMessage">发送</button></div>
```
with:
```html
          <div class="right"><button class="vs-btn sm primary" id="btn-chat-send" :disabled="chatBusy" @click="sendChatMessage">{{ chatBusy ? '发送中…' : '发送' }}</button></div>
```

- [ ] **Step 4: Run test to verify it passes**

Run: `npm test -- ChatDrawer`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/ChatDrawer.vue frontend/src/components/__tests__/ChatDrawer.spec.js
git commit -m "fix(chat): disable send button and show busy label while a question is in flight"
```

---

### Task 3: Build frontend and final verification

- [ ] **Step 1: Run full frontend test suite**

Run: `npm test`
Expected: All tests PASS.

- [ ] **Step 2: Rebuild committed frontend assets**

Run: `npm run build`
Expected: build succeeds.

- [ ] **Step 3: Commit the build output**

```bash
git add web/static/
git commit -m "build: rebuild frontend assets for chat improvements"
```

- [ ] **Step 4: Request code review**

Use the `superpowers:requesting-code-review` skill on the full diff of this branch before opening the PR. Note in the PR description that token-streaming was scoped out (backend `/ask` endpoint would need SSE support) and is a suggested follow-up.
