<script setup>
import { ref, watch, nextTick, computed, onMounted, onUnmounted } from "vue";
import { askQuestion } from "../lib/api.js";
import { escapeHtml, renderInlineMarkdown } from "../lib/content.js";
import { reportError } from "../lib/debug.js";
import { confirmDialog, notify } from "../lib/ui.js";

const props = defineProps({
  videoId: { type: [String, Number], default: null },
  open: { type: Boolean, default: false },
});
const emit = defineEmits(["close"]);

const GREETING_HTML = "嗨！关于这条记录，你想深入了解什么？";

// Allowlist-based HTML sanitizer used when restoring chat history from
// localStorage. The stored message format is pre-rendered HTML, so we cannot
// re-run the markdown renderer on it; instead we parse with DOMParser and
// keep only the tags/attributes our own renderer (renderInlineMarkdown) and
// UI wrappers actually emit. Anything else is removed along with its subtree,
// which closes the usual XSS bypass paths (iframe/srcdoc, <svg>, <style>,
// javascript:/data: URLs, CSS expression(), etc.).
const SANITIZE_ALLOWED_TAGS = new Set(["p", "br", "strong", "em", "code", "span", "div"]);
const SANITIZE_ALLOWED_ATTRS = new Set(["style", "class"]);
const SANITIZE_DANGEROUS_URL = /^\s*(javascript|vbscript|data|file):/i;
const SANITIZE_DANGEROUS_CSS = /(expression\s*\(|url\s*\(\s*['"]?\s*(javascript|vbscript|data):|@import|behavior\s*:)/i;
function sanitizeHtml(html) {
  if (typeof html !== "string") return "";
  const doc = new DOMParser().parseFromString(html, "text/html");
  const toRemove = [];
  const walk = (node) => {
    if (node.nodeType !== 1) return;
    const tag = node.tagName.toLowerCase();
    if (!SANITIZE_ALLOWED_TAGS.has(tag)) {
      toRemove.push(node);
      return;
    }
    [...node.attributes].forEach((attr) => {
      const name = attr.name.toLowerCase();
      if (!SANITIZE_ALLOWED_ATTRS.has(name)) {
        node.removeAttribute(attr.name);
        return;
      }
      const value = attr.value;
      if ((name === "href" || name === "src") && SANITIZE_DANGEROUS_URL.test(value)) {
        node.removeAttribute(attr.name);
      } else if (name === "style" && SANITIZE_DANGEROUS_CSS.test(value)) {
        node.removeAttribute(attr.name);
      }
    });
    [...node.childNodes].forEach(walk);
  };
  // Walk the body's children, not the body itself: `body` is not in the
  // allowlist, so passing it to `walk` would queue `body` for removal and skip
  // the entire subtree, leaving `doc.body` null on the read below.
  [...doc.body.childNodes].forEach(walk);
  toRemove.forEach((el) => el.remove());
  return doc.body.innerHTML;
}

function freshGreeting() {
  return [{ role: "assistant", who: "VIDSIGHT · 刚刚", html: GREETING_HTML }];
}

const messages = ref(freshGreeting());
let chatHistory = [];
const chatBusy = ref(false);
const question = ref("");
const messagesBoxRef = ref(null);
const inputRef = ref(null);
const chatAbortController = ref(null);

// Conversation generation counter — bumped every time the user clears the
// chat. Captured at request start and checked after each await so an in-flight
// reply that resolves after the user cleared (and may have started a new
// question) doesn't pollute the new conversation or wipe a freshly-set
// chatBusy. Mirrors how the existing `props.videoId !== activeId` check guards
// against cross-video races.
let chatGen = 0;

// Whether there's anything beyond the default greeting worth clearing. We
// surface the "清空会话" button only when this is true so the user isn't
// offered a destructive no-op.
const canClear = computed(() => messages.value.length > 1 || chatBusy.value);

function resetChat() {
  chatHistory = [];
  messages.value = freshGreeting();
  chatBusy.value = false;
}

// P1-23: explicit "clear conversation" entry point. Confirms, aborts any
// in-flight request, invalidates it via the generation counter so its
// catch/finally can't touch the new state, then wipes in-memory history and
// the persisted localStorage entry. Re-opening the drawer will start fresh.
async function clearConversation() {
  if (!canClear.value) return;

  const ok = await confirmDialog({
    title: "清空当前会话",
    message: "确定要清空当前记录的对话历史吗？此操作不可撤销。",
    okText: "清空",
    danger: true,
  });
  if (!ok) return;

  // Bump generation first so the in-flight request's tail (catch/finally)
  // becomes a no-op for this conversation.
  chatGen++;
  if (chatAbortController.value) {
    chatAbortController.value.abort();
    chatAbortController.value = null;
  }
  chatHistory = [];
  chatBusy.value = false;
  messages.value = freshGreeting();
  // Persist the cleared (greeting-only) state so a re-open doesn't bring
  // back the old conversation. If videoId is missing we never persisted
  // anyway, so skip the write.
  saveMessages();
  nextTick(() => inputRef.value?.focus());
  notify("已清空当前会话", "success");
}

// 展示用消息（HTML）和发给模型的纯文本历史分开持久化：展示消息是渲染后的 HTML，
// 无法可靠还原出原始问答文本，所以历史单独存一个 key，同样按记录 id 隔离。
function historyKey(id) {
  return `chat_history_${id}`;
}

function saveMessages() {
  if (!props.videoId) return;
  try {
    localStorage.setItem(`chat_${props.videoId}`, JSON.stringify(messages.value));
  } catch { /* quota exceeded — silent */ }
  try {
    localStorage.setItem(historyKey(props.videoId), JSON.stringify(chatHistory));
  } catch { /* quota exceeded — silent */ }
}

function restoreHistory(id) {
  try {
    const raw = localStorage.getItem(historyKey(id));
    const parsed = raw ? JSON.parse(raw) : [];
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (h) =>
        h &&
        (h.role === "user" || h.role === "assistant") &&
        typeof h.content === "string"
    ).map((h) => ({ role: h.role, content: h.content }));
  } catch {
    return [];
  }
}

function loadMessages() {
  if (!props.videoId) {
    resetChat();
    return;
  }
  if (chatAbortController.value) {
    chatAbortController.value.abort();
    chatAbortController.value = null;
  }
  chatHistory = restoreHistory(props.videoId);
  chatBusy.value = false;
  try {
    const saved = localStorage.getItem(`chat_${props.videoId}`);
    if (saved) {
      const parsed = JSON.parse(saved);
      // Re-sanitize stored HTML on load to defend against tampered
      // localStorage being rendered via v-html.
      if (Array.isArray(parsed)) {
        const restored = parsed.map((m) => ({ ...m, html: sanitizeHtml(m.html) }));
        messages.value = restored.filter((m, i) =>
          !(m.role === "assistant" && i === restored.length - 1 && /思考中/.test(m.html || ""))
        );
      } else {
        messages.value = freshGreeting();
      }
      return;
    }
  } catch { /* corrupt data — fall through to fresh */ }
  messages.value = freshGreeting();
}

watch(() => props.videoId, loadMessages);

loadMessages();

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
  saveMessages();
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

  if (chatAbortController.value) {
    chatAbortController.value.abort();
  }
  const myController = new AbortController();
  chatAbortController.value = myController;

  // Capture the conversation generation at request start so we can detect
  // that the user has cleared (and possibly started a new question) while
  // this request was in flight. Combined with the existing videoId check,
  // this lets us discard the stale reply without touching the new state.
  const myGen = chatGen;

  const signal = myController.signal;
  try {
    const { answer, truncated } = await Promise.race([
      askQuestion(activeId, q, [...chatHistory]),
      new Promise((_, reject) => {
        if (signal.aborted) {
          const err = new Error("The operation was aborted");
          err.name = "AbortError";
          reject(err);
          return;
        }
        signal.addEventListener("abort", () => {
          const err = new Error("The operation was aborted");
          err.name = "AbortError";
          reject(err);
        });
      }),
    ]);
    // The user may have switched to a different record or cleared the
    // conversation while this request was in flight — discard the stale
    // result instead of polluting the new conversation.
    if (props.videoId !== activeId || chatGen !== myGen) return;
    const text = (answer || "").trim() || "(模型未返回内容)";
    const truncatedNote = truncated
      ? '<div style="margin-top:6px;font-size:11px;color:var(--warn);">⚠️ 内容较长，本次回答只依据前面一部分内容，如果问题涉及后续内容，回答可能不准确。</div>'
      : "";
    pending.html = renderInlineMarkdown(text) + truncatedNote;
    chatHistory.push({ role: "user", content: q });
    chatHistory.push({ role: "assistant", content: text });
    saveMessages();
  } catch (err) {
    if (err.name === "AbortError") {
      if (props.videoId === activeId && chatGen === myGen) {
        pending.html = '<span style="color:var(--fg-muted);">已取消</span>';
        saveMessages();
      }
      return;
    }
    if (props.videoId !== activeId || chatGen !== myGen) return;
    reportError("[Chat] ask failed", err);
    pending.html = `<span style="color:var(--err);">${escapeHtml(err.message || "问答失败")}</span>`;
  } finally {
    // Only null the controller if it's still ours — a newer request may
    // have already swapped in its own controller while we were awaiting.
    if (chatAbortController.value === myController) {
      chatAbortController.value = null;
    }
    if (props.videoId === activeId && chatGen === myGen) {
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

function onEscape(e) {
  if (e.key === "Escape" && props.open) emit("close");
}
onMounted(() => window.addEventListener("keydown", onEscape));
onUnmounted(() => window.removeEventListener("keydown", onEscape));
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
        v-if="canClear"
        id="btn-chat-clear"
        class="vs-btn ghost icon"
        type="button"
        title="清空当前会话"
        aria-label="清空当前会话"
        @click="clearConversation"
      >
        <span class="material-symbols-outlined mi-sm">cleaning_services</span>
      </button>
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
          <!-- m.html comes from renderInlineMarkdown, and history restored from
               localStorage is re-run through the sanitizeHtml allowlist above. -->
          <!-- eslint-disable vue/no-v-html -->
          <div
            class="txt"
            v-html="m.html"
          />
          <!-- eslint-enable vue/no-v-html -->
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
          <div class="right">
            <button
              v-if="chatBusy"
              id="btn-chat-stop"
              class="vs-btn sm"
              @click="chatAbortController?.abort()"
            >
              停止
            </button>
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
