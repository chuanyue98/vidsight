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
  <div
    v-if="open"
    id="rewrite-modal"
    class="vs-screen"
    style="position: absolute; inset: 0; background: rgba(0,0,0,0.8); z-index: 101; display: flex; align-items: center; justify-content: center; backdrop-filter: blur(4px);"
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
        <h2 style="font-size: 16px; font-weight: 600;">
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
            :disabled="submitting"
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
    </div>
  </div>
</template>
