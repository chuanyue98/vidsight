<script setup>
import { computed, onBeforeUnmount, ref } from "vue";
import { fetchJson, getAnalysisConfig } from "../lib/api.js";

const emit = defineEmits(["open"]);
const dialog = ref(null);
const question = ref("");
const selected = ref([]);
const result = ref(null);
const answer = ref(null);
const error = ref("");
const busy = ref("");
let active = null;
const sources = computed(() => answer.value?.items ?? result.value?.items ?? []);
const citedIds = computed(() => {
  const data = answer.value;
  if (!data?.used_llm || !Number.isInteger(data.context_count) || !data.citations) return null;
  return new Set(data.citations.map((item) => item.id));
});
const responseText = computed(() => (answer.value?.answer || "").split(/(\[\d+\])/g));
function sourceFor(part) {
  const match = /^\[(\d+)\]$/.exec(part);
  return match ? sources.value[Number(match[1]) - 1] : null;
}
let retainAnswer = false;
function openRecord(item) {
  retainAnswer = true;
  cancel();
  dialog.value.close();
  emit("open", item.id, item);
}
function onClose() {
  if (!retainAnswer) reset();
  retainAnswer = false;
}
function reopen() {
  if (dialog.value && !dialog.value.open) dialog.value.showModal();
}
defineExpose({ reopen });
function cancel() {
  active?.abort();
  active = null;
  busy.value = "";
}
function reset() {
  cancel();
  result.value = answer.value = null;
  selected.value = [];
  error.value = "";
}
onBeforeUnmount(cancel);
async function run(ask = false) {
  const q = question.value.trim();
  if (!q || busy.value || (ask && !selected.value.length)) return;
  if (!ask) reset();
  const request = new AbortController();
  active = request;
  busy.value = ask ? "正在整理回答…" : "正在检索本地内容库…";
  error.value = "";
  try {
    let payload = { q };
    if (ask) {
      const { api_base, api_key, model, temperature } = getAnalysisConfig();
      payload = { question: q, use_llm: true, ids: selected.value, limit: selected.value.length,
        api_base, api_key, model, temperature };
    }
    const data = await fetchJson(ask ? "/api/search/ask" : "/api/search/semantic", {
      method: "POST", headers: { "Content-Type": "application/json" },
      signal: request.signal, body: JSON.stringify(payload),
    }, "无法读取内容库", 120000);
    if (request !== active) return;
    if (ask) answer.value = data;
    else {
      result.value = data;
      selected.value = data.items.map((item) => item.id);
    }
  } catch (e) {
    if (request === active) error.value = e.message;
  } finally {
    if (request === active) cancel();
  }
}
</script>

<template>
  <button
    type="button"
    class="vs-btn"
    aria-label="跨记录问答"
    @click="dialog.showModal()"
  >
    <span class="material-symbols-outlined mi-sm">manage_search</span>跨记录问答
  </button>
  <dialog
    ref="dialog"
    class="vs-notebook"
    aria-labelledby="knowledge-title"
    @close="onClose"
  >
    <header>
      <h2 id="knowledge-title">
        跨记录问答
      </h2>
      <button
        class="vs-btn ghost icon"
        type="button"
        aria-label="关闭"
        @click="dialog.close()"
      >
        <span class="material-symbols-outlined">close</span>
      </button>
    </header>
    <div class="notebook-body">
      <p>先在整个内容库查找相关原文，再选择用于回答的记录。</p>
      <form @submit.prevent="run()">
        <input
          v-model="question"
          class="vs-url"
          maxlength="500"
          aria-label="检索问题"
          placeholder="这些访谈如何看待远程协作？"
          autofocus
          @input="reset"
        >
        <button
          type="submit"
          class="vs-btn primary"
          :disabled="!!busy || !question.trim()"
        >
          查找原文
        </button>
      </form>
      <p
        v-if="busy"
        role="status"
      >
        {{ busy }}
      </p>
      <p
        v-if="error"
        role="alert"
      >
        {{ error }}
      </p>
      <template v-if="result">
        <p>{{ answer?.fallback_reason || result.fallback_reason || (result.mode === 'semantic' ? '本地语义检索' : '本地关键词检索') }}</p>
        <p v-if="!sources.length">
          没有找到相关内容。试试人名、术语或更短的关键词。
        </p>
        <template v-else>
          <div
            v-if="answer"
            class="answer"
          >
            <strong>{{ answer.used_llm ? '回答' : '本地原文摘录' }}</strong>
            <p>
              <template
                v-for="(part, i) in responseText"
                :key="i"
              >
                <button
                  v-if="sourceFor(part)"
                  type="button"
                  class="cite"
                  :title="sourceFor(part).title"
                  @click="openRecord(sourceFor(part))"
                >
                  {{ part }}
                </button><template v-else>
                  {{ part }}
                </template>
              </template>
            </p>
            <div
              v-if="citedIds"
              class="evidence-note"
            >
              已选 {{ selected.length }} 条记录，请求包含 {{ answer.context_count }} 条，回答引用 {{ citedIds.size }} 条。请对照原文核实结论。
            </div>
            <button
              type="button"
              class="vs-btn sm"
              @click="answer = null"
            >
              重新选择出处
            </button>
          </div>
          <article
            v-for="(item, index) in sources"
            :key="item.id"
          >
            <input
              v-if="!answer"
              v-model="selected"
              type="checkbox"
              :disabled="!!busy"
              :value="item.id"
              :aria-label="`选取 ${item.title}`"
            >
            <div>
              <div
                v-if="citedIds"
                class="evidence-note"
              >
                <template v-if="citedIds.has(item.id)">
                  回答引用
                </template>
                <template v-else-if="index < answer.context_count">
                  已发送，未引用
                </template>
                <template v-else>
                  未发送，超出输入上限
                </template>
              </div>
              <button
                type="button"
                class="cite"
                @click="openRecord(item)"
              >
                [{{ index + 1 }}] {{ item.title || item.id }}
              </button>
              <p>{{ item.excerpt }}</p>
            </div>
          </article>
        </template>
      </template>
    </div>
    <footer v-if="!answer && sources.length">
      <small>提问会将问题和所选记录的相关片段发给配置的模型。未配置密钥时只展示本地摘录。</small>
      <button
        type="button"
        class="vs-btn primary"
        :disabled="!!busy || !selected.length"
        @click="run(true)"
      >
        根据 {{ selected.length }} 条记录回答
      </button>
    </footer>
  </dialog>
</template>

<style scoped>
form, article { display:flex; align-items:baseline; gap:10px; }
form input { flex:1; min-width:0; padding:9px 12px; }
article input { accent-color:var(--accent); }
.cite { text-align:left; color:var(--accent-hi); cursor:pointer; border:0; background:transparent; font:inherit; padding:0; overflow-wrap:anywhere; }
.cite:hover { text-decoration:underline; }
.evidence-note { font-size: 13px; line-height: 1.5; color: var(--fg-3); margin-bottom: 6px; }
.answer p { white-space:pre-wrap; color:var(--fg); }
</style>
