<script setup>
import { computed, onMounted, ref } from "vue";
import { displayTitle } from "../lib/content.js";

const props = defineProps({
  items: { type: Array, required: true },
  options: { type: Object, required: true },
  batch: Boolean,
  saving: Boolean,
  error: { type: String, default: "" },
});
const emit = defineEmits(["save", "cancel"]);
const dialog = ref(null);
const single = props.batch ? null : props.items[0];
const folder = ref(single?.folder || "");
const clearFolder = ref(false);
const tagAction = ref(single ? "tags" : "add_tags");
const tags = ref([...(single?.tags || [])]);
const draft = ref("");
const favorite = ref("");
const pinned = ref("");
const pendingTags = computed(() => [...new Set([
  ...tags.value, ...draft.value.split(/[,，]/).map((s) => s.trim()).filter(Boolean),
])]);
const validation = computed(() => {
  if (pendingTags.value.length > 32) return "每条记录最多可添加 32 个标签";
  if (pendingTags.value.some((t) => [...t].length > 40)) return "每个标签最多 40 个字符";
  return "";
});
const changes = computed(() => {
  const patch = {};
  const target = clearFolder.value ? "" : folder.value.trim();
  if (single ? target !== (single.folder || "") : clearFolder.value || target) patch.folder = target;
  if (single ? JSON.stringify(pendingTags.value) !== JSON.stringify(single.tags || []) : pendingTags.value.length) {
    patch[tagAction.value] = pendingTags.value;
  }
  if (favorite.value !== "") patch.favorite = favorite.value;
  if (pinned.value !== "") patch.pinned = pinned.value;
  return patch;
});
const canSave = computed(() => !props.saving && !validation.value && Object.keys(changes.value).length);

function addTags(event) {
  if (event.isComposing || validation.value) return;
  tags.value = pendingTags.value;
  draft.value = "";
}

onMounted(() => {
  if (dialog.value.showModal) dialog.value.showModal();
  else dialog.value.open = true;
});
</script>

<template>
  <dialog
    ref="dialog"
    aria-labelledby="organize-title"
    @cancel.prevent="!saving && emit('cancel')"
  >
    <form @submit.prevent="canSave && emit('save', changes)">
      <div>
        <h2 id="organize-title">
          {{ single ? '编辑分类' : `批量分类（${items.length} 项）` }}
        </h2>
        <p>{{ single ? displayTitle(single) : '未修改的项目保留各自原有的设置。' }}</p>
      </div>
      <label>
        文件夹
        <input
          v-model="folder"
          class="vs-url"
          list="library-folders"
          :disabled="saving || clearFolder"
          maxlength="80"
          :placeholder="single ? '选择或输入新文件夹，留空移出' : '选择或输入新文件夹，留空不改'"
        >
        <datalist id="library-folders">
          <option
            v-for="name in options.folders"
            :key="name"
            :value="name"
          />
        </datalist>
      </label>
      <label
        v-if="!single"
        class="check"
      >
        <input
          v-model="clearFolder"
          type="checkbox"
          :disabled="saving"
        >移出原文件夹
      </label>
      <div class="tag-input">
        <label
          v-if="single"
          for="library-tag-input"
        >标签</label>
        <select
          v-else
          v-model="tagAction"
          class="vs-select"
          aria-label="标签操作"
          :disabled="saving"
        >
          <option value="add_tags">
            添加标签
          </option>
          <option value="remove_tags">
            移除标签
          </option>
          <option value="tags">
            替换全部标签
          </option>
        </select>
        <input
          id="library-tag-input"
          v-model="draft"
          list="library-tags"
          aria-label="标签"
          class="vs-url"
          :disabled="saving"
          placeholder="选择或输入标签，回车或逗号分隔"
          @keydown.enter.prevent="addTags"
        >
        <datalist id="library-tags">
          <option
            v-for="name in options.tags"
            :key="name"
            :value="name"
          />
        </datalist>
        <div
          v-if="tags.length"
          class="chips"
        >
          <button
            v-for="(tag, index) in tags"
            :key="tag"
            type="button"
            class="vs-btn sm"
            :aria-label="`移除 ${tag}`"
            :disabled="saving"
            @click="tags.splice(index, 1)"
          >
            {{ tag }} <span class="material-symbols-outlined mi-sm">close</span>
          </button>
        </div>
      </div>
      <div
        v-if="!single"
        class="flags"
      >
        <select
          v-model="favorite"
          class="vs-select"
          aria-label="收藏状态"
          :disabled="saving"
        >
          <option value="">
            收藏不变
          </option>
          <option :value="true">
            全部收藏
          </option>
          <option :value="false">
            取消收藏
          </option>
        </select>
        <select
          v-model="pinned"
          class="vs-select"
          aria-label="置顶状态"
          :disabled="saving"
        >
          <option value="">
            置顶不变
          </option>
          <option :value="true">
            全部置顶
          </option>
          <option :value="false">
            取消置顶
          </option>
        </select>
      </div>
      <p
        v-if="validation || error"
        role="alert"
      >
        {{ validation || error }}
      </p>
      <footer>
        <button
          type="button"
          class="vs-btn ghost"
          :disabled="saving"
          @click="emit('cancel')"
        >
          取消
        </button>
        <button
          type="submit"
          class="vs-btn primary"
          :disabled="!canSave"
        >
          {{ saving ? '保存中…' : '保存分类' }}
        </button>
      </footer>
    </form>
  </dialog>
</template>

<style scoped>
dialog {
  width: min(420px, calc(100vw - 32px)); padding: 20px; border-radius: 12px;
  background: var(--bg-elev); color: var(--fg); border: 1px solid var(--line-strong);
  box-shadow: var(--sh-3); font: 13px var(--font-sans);
}
dialog::backdrop { background: rgb(0 0 0 / 55%); }
form, label, .tag-input { display: grid; gap: 8px; grid-template-columns: minmax(0, 1fr); }
form { gap: 16px; }
h2 { font-size: 17px; margin: 0; }
p { margin: 6px 0 0; color: var(--fg-3); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
p[role="alert"] { white-space: normal; color: var(--err); }
.vs-url, .vs-select { color: var(--fg); font: inherit; padding: 9px; min-width: 0; }
.check, .chips, .flags, footer { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.check { margin-top: -10px; }
.chips button { white-space: normal; overflow-wrap: anywhere; max-width: 100%; }
.flags select { flex: 1; }
footer { justify-content: flex-end; }
</style>
