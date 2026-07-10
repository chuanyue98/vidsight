<script setup>
import { ref, watch, nextTick } from "vue";
import { askQuestion } from "../lib/api.js";
import { escapeHtml, renderInlineMarkdown } from "../lib/content.js";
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
  chatBusy.value = false;
}

watch(() => props.videoId, resetChat);

function scrollToBottom() {
  nextTick(() => {
    const el = messagesBoxRef.value;
    if (el) el.scrollTop = el.scrollHeight;
  });
}

function appendBubble(role, html, who = "VIDSIGHT") {
  const idx = messages.value.length;
  messages.value.push({ role, who, html });
  scrollToBottom();
  // Return the reactive array element (not the raw object literal above) so
  // later mutations like `pending.html = ...` go through Vue's reactive
  // proxy and actually trigger a re-render.
  return messages.value[idx];
}

async function sendChatMessage() {
  if (chatBusy.value) return;
  const q = question.value.trim();
  if (!q) return;
  const activeId = props.videoId;
  if (!activeId) {
    appendBubble("assistant", "请先打开一条记录再开始提问。");
    return;
  }

  chatBusy.value = true;
  question.value = "";
  appendBubble("user", escapeHtml(q));
  const pending = appendBubble("assistant", '<span style="color:var(--fg-muted);">思考中…</span>');

  try {
    const { answer } = await askQuestion(activeId, q, [...chatHistory]);
    // The user may have switched to a different record while this request
    // was in flight (resetChat already cleared chatHistory/chatBusy for the
    // new one) — discard the stale result instead of polluting the new
    // conversation.
    if (props.videoId !== activeId) return;
    const text = (answer || "").trim() || "(模型未返回内容)";
    pending.html = renderInlineMarkdown(text);
    chatHistory.push({ role: "user", content: q });
    chatHistory.push({ role: "assistant", content: text });
  } catch (err) {
    if (props.videoId !== activeId) return;
    reportError("[Chat] ask failed", err);
    pending.html = `<span style="color:var(--danger, #e5534b);">${escapeHtml(err.message || "问答失败")}</span>`;
  } finally {
    if (props.videoId === activeId) {
      chatBusy.value = false;
      inputRef.value?.focus();
    }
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
  <aside
    id="chat-drawer"
    class="vs-chat"
    style="width: 356px;"
    :style="{ display: open ? 'flex' : 'none' }"
  >
    <div class="hd">
      <span
        class="material-symbols-outlined mi-md"
        style="color: var(--accent);"
      >bolt</span>
      <div style="flex: 1;">
        <div class="ti">
          智能问答
        </div>
        <div class="sub">
          AI CHAT ASSISTANT
        </div>
      </div>
      <button
        id="btn-chat-close"
        class="vs-btn ghost icon"
        @click="emit('close')"
      >
        <span class="material-symbols-outlined mi-sm">close</span>
      </button>
    </div>
    <div
      id="chat-messages"
      ref="messagesBoxRef"
      class="body"
    >
      <div
        v-for="(m, i) in messages"
        :key="i"
        class="msg"
        :class="{ user: m.role === 'user' }"
      >
        <div
          v-if="m.role !== 'user'"
          class="av"
        >
          <span
            class="material-symbols-outlined"
            style="font-size: 14px;"
          >bolt</span>
        </div>
        <div class="bubble">
          <div class="who">
            {{ m.role === 'user' ? '你' : m.who }}
          </div>
          <div
            class="txt"
            v-html="m.html"
          />
        </div>
      </div>
    </div>
    <div class="compose">
      <div class="row">
        <textarea
          id="chat-input"
          ref="inputRef"
          v-model="question"
          placeholder="输入问题，按回车发送..."
          @keydown="onKeydown"
        />
        <div class="bar">
          <span class="toggle"><span class="material-symbols-outlined mi-sm">video_library</span> 关联视频</span>
          <div class="right">
            <button
              id="btn-chat-send"
              class="vs-btn sm primary"
              :disabled="chatBusy"
              @click="sendChatMessage"
            >
              {{ chatBusy ? '发送中…' : '发送' }}
            </button>
          </div>
        </div>
      </div>
    </div>
  </aside>
</template>
