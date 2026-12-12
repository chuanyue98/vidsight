<script setup>
import { computed, onMounted, onBeforeUnmount, ref } from "vue";
import { fetchJson } from "../lib/api.js";
import { formatDate } from "../lib/content.js";

const props = defineProps({ recordId: { type: [String, Number], required: true } });
const emit = defineEmits(["close", "restored"]);
const dialog = ref(null);
const items = ref([]);
const error = ref("");
const selected = ref(null);
const pending = ref(true);
const restoring = computed(() => pending.value && !!selected.value);
const controller = new AbortController();
const recordId = props.recordId;
const url = `/api/analyses/${encodeURIComponent(recordId)}/versions`;
function onCancel(event) {
  if (restoring.value) event.preventDefault();
}
onMounted(async () => {
  dialog.value.showModal();
  try {
    items.value = (await fetchJson(url, { signal: controller.signal })).items;
  } catch (e) {
    error.value = e.message;
  } finally {
    pending.value = false;
  }
});
onBeforeUnmount(() => controller.abort());
async function restore() {
  if (pending.value || !selected.value) return;
  pending.value = true;
  error.value = "";
  try {
    await fetchJson(`${url}/${selected.value.id}/restore`, { method: "POST" });
    if (controller.signal.aborted || recordId !== props.recordId) return;
    emit("restored", recordId);
    emit("close");
  } catch (e) {
    error.value = e.message;
  } finally {
    pending.value = false;
  }
}
</script>

<template>
  <dialog
    ref="dialog"
    aria-labelledby="version-title"
    class="vs-notebook"
    @cancel="onCancel"
    @close="!restoring && emit('close')"
  >
    <header>
      <h2 id="version-title">
        摘要历史
      </h2>
      <button
        type="button"
        aria-label="关闭"
        class="vs-btn ghost icon"
        :disabled="restoring"
        @click="dialog.close()"
      >
        <span class="material-symbols-outlined">close</span>
      </button>
    </header>
    <div class="notebook-body">
      <p
        v-if="error"
        role="alert"
      >
        {{ error }}
      </p>
      <p
        v-if="pending"
        role="status"
      >
        {{ selected ? '正在恢复…' : '读取中…' }}
      </p>
      <p v-else-if="!items.length && !error">
        重新总结或保存改写后，这里会保留最近 20 个旧版本。
      </p>
      <template v-if="!selected">
        <article
          v-for="item in items"
          :key="item.id"
        >
          <strong>{{ formatDate(item.saved_at) }} 存档</strong>
          <p>{{ item.summary.overview }}</p>
          <button
            class="vs-btn sm"
            type="button"
            @click="selected = item"
          >
            查看并恢复
          </button>
        </article>
      </template>
      <template v-else>
        <strong>{{ formatDate(selected.saved_at) }} 存档</strong>
        <p>{{ selected.summary.overview }}</p>
        <p
          v-for="(text, i) in selected.summary.key_points"
          :key="i"
        >
          {{ text }}
        </p>
        <article
          v-for="(chapter, i) in selected.summary.chapter_outline"
          :key="i"
        >
          <strong>{{ chapter.timestamp }} {{ chapter.title }}</strong>
          <p>{{ chapter.summary }}</p>
        </article>
        <p>仅替换当前摘要，不会改动原文、字幕和归档。同步到外部的文档不会自动更新。</p>
      </template>
    </div>
    <footer v-if="selected">
      <button
        class="vs-btn"
        type="button"
        :disabled="pending"
        @click="selected = null"
      >
        返回列表
      </button>
      <button
        class="vs-btn primary"
        type="button"
        :disabled="pending"
        @click="restore"
      >
        确认恢复此版本
      </button>
    </footer>
  </dialog>
</template>
