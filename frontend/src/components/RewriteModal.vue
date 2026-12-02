<script setup>
import { ref, computed, watch, nextTick, onMounted, onBeforeUnmount } from "vue";
import { commitRewriteSummary, rewriteSummary } from "../lib/api.js";
import { notify } from "../lib/ui.js";

const props = defineProps({
  videoId: { type: [String, Number], default: null },
  open: { type: Boolean, default: false },
  // Overview is for the comparison preview; undo restores the full summary.
  originalOverview: { type: String, default: "" },
  originalSummary: { type: Object, default: null },
});
const emit = defineEmits(["close", "success"]);

const style = ref("professional");
const customPrompt = ref("");
const submitting = ref(false);
const undoing = ref(false);
const previewContent = ref(null);
const previewSummary = ref(null);
const showPreview = ref(false);
// 改写已提交后进入"已保存 · 可撤销"状态，原 summary 在此时被冻结下来，
// 供撤销使用。这之前用户随时可以用"取消"按钮放弃，无需走撤销。
const savedWithUndo = ref(false);
const frozenOriginalSummary = ref(null);
const overlayRef = ref(null);
let generation = 0;
let previousFocus = null;

watch([() => props.open, () => props.videoId], () => {
  generation += 1;
  submitting.value = false;
  undoing.value = false;
  previewContent.value = null;
  previewSummary.value = null;
  showPreview.value = false;
  savedWithUndo.value = false;
  frozenOriginalSummary.value = null;
});

watch(
  () => props.open,
  async (open, wasOpen) => {
    if (open) {
      if (!previousFocus && document.activeElement instanceof HTMLElement) {
        previousFocus = document.activeElement;
      }
      await nextTick();
      if (props.open) overlayRef.value?.focus();
    } else if (wasOpen) {
      previousFocus?.focus?.();
      previousFocus = null;
    }
  },
  { immediate: true },
);

const previewOriginalText = computed(() => props.originalOverview || "（无原总结）");

onMounted(() => {
  window.addEventListener("keydown", onEscape);
});
onBeforeUnmount(() => {
  window.removeEventListener("keydown", onEscape);
  previousFocus?.focus?.();
  previousFocus = null;
});

function onEscape(e) {
  if (props.open && e.key === "Escape" && !submitting.value && !undoing.value) onCloseFromSaved();
}

async function onApprove() {
  if (!props.videoId || !previewSummary.value) return;
  const recordId = props.videoId;
  const currentGeneration = generation;
  submitting.value = true;
  try {
    // Freeze the full summary before saving so undo also restores its
    // highlights, chapters, keywords and provenance after a parent reload.
    if (props.originalSummary && !frozenOriginalSummary.value) {
      frozenOriginalSummary.value = JSON.parse(JSON.stringify(props.originalSummary));
    }
    await commitRewriteSummary(recordId, previewSummary.value);
    if (generation !== currentGeneration) return;
    showPreview.value = false;
    previewSummary.value = null;
    previewContent.value = null;
    savedWithUndo.value = true;
    notify("改写成功", "success");
  } catch (err) {
    if (generation === currentGeneration) notify(`保存改写失败: ${err.message}`, "error");
  } finally {
    if (generation === currentGeneration) submitting.value = false;
  }
}

function onCancel() {
  showPreview.value = false;
  previewContent.value = null;
  previewSummary.value = null;
}

async function onSubmit() {
  if (!props.videoId) return;
  const recordId = props.videoId;
  const currentGeneration = generation;
  submitting.value = true;
  try {
    const res = await rewriteSummary(recordId, { style: style.value, custom_prompt: customPrompt.value });
    if (generation !== currentGeneration) return;
    if (res.status === "ok" && res.summary != null && (typeof res.summary !== "string" || res.summary.trim() !== "")) {
      previewSummary.value = res.summary;
      previewContent.value = typeof res.summary === "string"
        ? res.summary
        : (res.summary?.overview || JSON.stringify(res.summary, null, 2));
      showPreview.value = true;
    } else {
      notify("改写失败", "error");
    }
  } catch (err) {
    if (generation === currentGeneration) notify(`改写错误: ${err.message}`, "error");
  } finally {
    if (generation === currentGeneration) submitting.value = false;
  }
}

async function onUndo() {
  if (!props.videoId) {
    emit("success");
    return;
  }
  // 没有冻结过的原 summary 就直接关闭，避免对空数据调用 commit。
  if (!frozenOriginalSummary.value) {
    emit("success");
    return;
  }
  const recordId = props.videoId;
  const currentGeneration = generation;
  undoing.value = true;
  try {
    await commitRewriteSummary(recordId, frozenOriginalSummary.value);
    if (generation !== currentGeneration) return;
    notify("已恢复原总结", "success");
    emit("success");
  } catch (err) {
    if (generation === currentGeneration) notify(`撤销失败: ${err.message}`, "error");
  } finally {
    if (generation === currentGeneration) undoing.value = false;
  }
}

function onDone() {
  emit("success");
}

function onCloseFromSaved() {
  if (submitting.value || undoing.value) return;
  if (savedWithUndo.value) {
    frozenOriginalSummary.value = null;
    savedWithUndo.value = false;
    emit("success");
    return;
  }
  onCancel();
  // 关闭时清掉冻结状态，下次打开时重新捕获。
  frozenOriginalSummary.value = null;
  savedWithUndo.value = false;
  emit("close");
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
      style="width: 100%; max-width: 480px; padding: 20px; display: flex; flex-direction: column; gap: 16px; box-shadow: var(--sh-4);"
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
          @click="onCloseFromSaved"
        >
          <span class="material-symbols-outlined mi-sm">close</span>
        </button>
      </div>

      <!-- 已保存状态：展示撤销入口，不再渲染改写表单 -->
      <div
        v-if="savedWithUndo"
        id="rewrite-saved-state"
        style="display: flex; flex-direction: column; gap: 14px;"
      >
        <div style="display: flex; align-items: center; gap: 10px; padding: 12px; border: 1px solid var(--accent-line); border-radius: var(--r-3); background: var(--accent-tint);">
          <span
            class="material-symbols-outlined"
            style="color: var(--ok); flex-shrink: 0;"
          >check_circle</span>
          <div style="flex: 1; min-width: 0;">
            <div style="font-size: 13px; font-weight: 600; color: var(--fg);">
              已保存
            </div>
            <div style="font-size: 11.5px; color: var(--fg-muted); margin-top: 2px;">
              改写已应用。如需恢复原总结，可点击撤销。
            </div>
          </div>
        </div>
        <div style="display: flex; gap: 8px;">
          <button
            id="btn-rewrite-undo"
            class="vs-btn"
            style="flex: 1; justify-content: center;"
            :disabled="undoing"
            @click="onUndo"
          >
            <span
              v-if="undoing"
              class="vs-spin"
              style="border-top-color: currentColor; margin-right: 6px;"
            />
            撤销
          </button>
          <button
            id="btn-rewrite-done"
            class="vs-btn primary"
            style="flex: 1; justify-content: center;"
            :disabled="undoing"
            @click="onDone"
          >
            完成
          </button>
        </div>
      </div>

      <!-- 默认改写表单 -->
      <div
        v-else
        style="display: flex; flex-direction: column; gap: 12px;"
      >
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

      <!-- diff 预览：原文 vs 改写后 -->
      <div
        v-if="showPreview"
        id="rewrite-preview"
        style="border-top: 1px solid var(--line); padding-top: 12px; margin-top: 6px;"
      >
        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-bottom: 12px;">
          <div>
            <div
              class="vs-eyebrow"
              style="margin-bottom: 6px;"
            >
              原文
            </div>
            <div
              id="rewrite-preview-original"
              style="background: var(--ink-1); border: 1px solid var(--line); border-radius: var(--r-3); padding: 10px; font-size: 12px; line-height: 1.55; max-height: 220px; overflow-y: auto; white-space: pre-wrap; color: var(--fg-muted);"
            >
              {{ previewOriginalText }}
            </div>
          </div>
          <div>
            <div
              class="vs-eyebrow"
              style="margin-bottom: 6px; color: var(--accent);"
            >
              改写后
            </div>
            <div
              id="rewrite-preview-new"
              style="background: var(--accent-tint); border: 1px solid var(--accent-line); border-radius: var(--r-3); padding: 10px; font-size: 12.5px; line-height: 1.6; max-height: 220px; overflow-y: auto; white-space: pre-wrap; color: var(--fg);"
            >
              {{ previewContent }}
            </div>
          </div>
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
