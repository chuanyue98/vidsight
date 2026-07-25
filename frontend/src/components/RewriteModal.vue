<script setup>
import { ref, onMounted, onBeforeUnmount } from "vue";
import { commitRewriteSummary, rewriteSummary } from "../lib/api.js";
import { notify } from "../lib/ui.js";

const props = defineProps({
  videoId: { type: [String, Number], default: null },
  open: { type: Boolean, default: false },
});
const emit = defineEmits(["close", "success"]);

const style = ref("professional");
const customPrompt = ref("");
const submitting = ref(false);
const previewContent = ref(null);
const previewSummary = ref(null);
const showPreview = ref(false);
const overlayRef = ref(null);

onMounted(() => {
  overlayRef.value?.focus();
  window.addEventListener("keydown", onEscape);
});
onBeforeUnmount(() => {
  window.removeEventListener("keydown", onEscape);
});

function onEscape(e) {
  if (e.key === "Escape" && !submitting.value) emit("close");
}

async function onApprove() {
  if (!props.videoId || !previewSummary.value) return;
  submitting.value = true;
  try {
    await commitRewriteSummary(props.videoId, previewSummary.value);
    showPreview.value = false;
    previewSummary.value = null;
    notify("改写成功", "success");
    emit("success");
  } catch (err) {
    notify(`保存改写失败: ${err.message}`, "error");
  } finally {
    submitting.value = false;
  }
}

function onCancel() {
  showPreview.value = false;
  previewContent.value = null;
  previewSummary.value = null;
}

async function onSubmit() {
  if (!props.videoId) return;
  submitting.value = true;
  try {
    const res = await rewriteSummary(props.videoId, { style: style.value, custom_prompt: customPrompt.value });
    if (res.status === "ok") {
      previewSummary.value = res.summary;
      previewContent.value = typeof res.summary === "string"
        ? res.summary
        : (res.summary?.overview || JSON.stringify(res.summary, null, 2));
      showPreview.value = true;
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
  <div
    v-if="open"
    id="rewrite-modal"
    ref="overlayRef"
    tabindex="-1"
    role="dialog"
    aria-modal="true"
    aria-labelledby="rewrite-title"
    class="vs-screen"
    style="position: fixed; inset: 0; background: rgba(0,0,0,0.8); z-index: 101; display: flex; align-items: center; justify-content: center; backdrop-filter: blur(4px);"
  >
    <div
      class="vs-card"
      style="width: 100%; max-width: 400px; padding: 20px; display: flex; flex-direction: column; gap: 16px; box-shadow: var(--sh-4);"
    >
      <div style="display: flex; align-items: center; gap: 10px;">
        <span
          class="material-symbols-outlined"
          style="color: var(--accent);"
        >edit_note</span>
        <h2
          id="rewrite-title"
          style="font-size: 16px; font-weight: 600;"
        >
          AI 总结改写
        </h2>
        <button
          id="btn-rewrite-close"
          class="vs-btn ghost icon"
          style="margin-left: auto;"
          @click="emit('close')"
        >
          <span class="material-symbols-outlined mi-sm">close</span>
        </button>
      </div>
      <div style="display: flex; flex-direction: column; gap: 12px;">
        <div>
          <label
            class="vs-eyebrow"
            style="display: block; margin-bottom: 6px;"
          >改写风格</label>
          <select
            id="rewrite_style"
            v-model="style"
            class="vs-url"
            style="width: 100%; padding: 8px 12px; background: var(--ink-2); color: var(--fg);"
          >
            <option value="concise">
              极简要点 (Concise)
            </option>
            <option value="professional">
              专业深入 (Professional)
            </option>
            <option value="colloquial">
              通俗易懂 (Colloquial)
            </option>
            <option value="detailed">
              详细全面 (Detailed)
            </option>
          </select>
        </div>
        <div>
          <label
            class="vs-eyebrow"
            style="display: block; margin-bottom: 6px;"
          >自定义指令 (可选)</label>
          <textarea
            id="rewrite_custom_prompt"
            v-model="customPrompt"
            class="vs-url"
            rows="3"
            style="width: 100%; padding: 8px 12px; resize: vertical; font-size: 12px;"
            placeholder="例如: 突出技术架构细节，使用 Markdown 表格..."
          />
        </div>
        <div style="border-top: 1px solid var(--line); padding-top: 12px; margin-top: 6px;">
          <button
            id="btn-rewrite-submit"
            class="vs-btn primary"
            style="width: 100%; justify-content: center;"
            :disabled="submitting || showPreview"
            @click="onSubmit"
          >
            <span
              v-show="submitting"
              id="rewrite-spinner"
              class="vs-spin"
              style="border-top-color: currentColor; margin-right: 6px;"
            />
            开始改写
          </button>
        </div>
      </div>
      <div
        v-if="showPreview"
        style="border-top: 1px solid var(--line); padding-top: 12px; margin-top: 6px;"
      >
        <label
          class="vs-eyebrow"
          style="display: block; margin-bottom: 6px;"
        >预览</label>
        <div style="background: var(--ink-1); border-radius: 8px; padding: 12px; font-size: 13px; line-height: 1.6; max-height: 240px; overflow-y: auto; white-space: pre-wrap; margin-bottom: 12px;">
          {{ previewContent }}
        </div>
        <div style="display: flex; gap: 8px;">
          <button
            class="vs-btn"
            style="flex: 1; justify-content: center;"
            @click="onCancel"
          >
            取消
          </button>
          <button
            id="btn-rewrite-approve"
            class="vs-btn primary"
            style="flex: 1; justify-content: center;"
            :disabled="submitting"
            @click="onApprove"
          >
            确认保存
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
