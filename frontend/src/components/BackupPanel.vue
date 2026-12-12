<script setup>
import { ref } from "vue";

const emit = defineEmits(["restored"]);
const includeArchives = ref(false);
const picker = ref(null);
const file = ref(null);
const preview = ref(null);
const busy = ref("");
const message = ref("");
const error = ref("");
const omitted = ref(0);

function omissionWarning(count) {
  return `备份中有 ${count} 个归档引用未打包（文件缺失、归属不明或同名冲突）。部分媒体可能无法打开，请保留原归档。`;
}

function selectFile() {
  omitted.value = 0;
  file.value = picker.value.files[0] || null;
  preview.value = null;
  message.value = "";
  error.value = "";
  if (file.value && (!file.value.size || file.value.size > 1024 ** 3)) {
    error.value = "请选择非空且不超过 1 GiB 的备份包。";
    file.value = null;
  }
}

async function run(action) {
  if (busy.value || (action !== "download" && !file.value)) return;
  const restore = action === "restore";
  if (restore && !preview.value?.added) return;
  busy.value = action;
  omitted.value = 0;
  message.value = "";
  error.value = "";
  try {
    const response = action === "download"
      ? await fetch(`/api/backup/download?include_archives=${includeArchives.value}`)
      : await fetch(`/api/backup/${action}${restore ? "?confirm=true" : ""}`, {
        method: "POST",
        headers: {
          "Content-Type": "application/zip",
          ...(restore ? { "X-Backup-Token": preview.value.token } : {}),
        },
        body: file.value,
      });
    if (!response.ok) {
      const data = await response.json().catch(() => null);
      throw new Error(data?.detail || `请求失败（${response.status}），请重试。`);
    }
    if (action === "download") {
      const link = document.createElement("a");
      link.href = URL.createObjectURL(await response.blob());
      link.download = `vidsight-${new Date().toISOString().slice(0, 19).replace(/:/g, "-")}.zip`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 60000);
      omitted.value = Number(response.headers?.get("X-Backup-Omitted-Files")) || 0;
      message.value = "已开始下载，请妥善保管未加密的备份包。";
    } else if (restore) {
      const result = await response.json();
      omitted.value = result.omitted_files || 0;
      message.value = `合并完成：新增 ${result.added} 条记录、${result.files} 个文件，跳过 ${result.skipped} 条记录、${result.skipped_files} 个文件。`;
      picker.value.value = "";
      file.value = null;
      preview.value = null;
      emit("restored", result);
    } else {
      preview.value = await response.json();
    }
  } catch (err) {
    if (action !== "download") preview.value = null;
    error.value = err instanceof TypeError ? "无法连接本地服务，请检查服务后重试。" : err.message;
  } finally {
    busy.value = "";
  }
}
</script>

<template>
  <section
    id="sec-backup"
    class="vs-card backup"
    aria-labelledby="backup-title"
    :aria-busy="!!busy"
  >
    <h3 id="backup-title">
      内容库备份与恢复
    </h3>
    <p>备份记录、转写、摘要及历史版本、收藏、置顶、文件夹和标签。不含设置、任务和远端同步状态。</p>
    <div class="actions">
      <label>
        <input
          v-model="includeArchives"
          type="checkbox"
          :disabled="!!busy"
        >
        包含本地归档（音视频、图片和弹幕）
      </label>
      <button
        type="button"
        class="vs-btn"
        :disabled="!!busy"
        @click="run('download')"
      >
        {{ busy === "download" ? "正在打包…" : "下载备份包" }}
      </button>
    </div>
    <p>整包上限 1 GiB。未包含归档时，本地媒体链接可能无法打开。备份包未加密，请妥善保管。</p>
    <h4>从备份包合并</h4>
    <p>仅选择可信的原始 ZIP。相同 ID 的记录及其归档全部跳过，新记录的同名文件也不会覆盖。</p>
    <div class="actions">
      <input
        ref="picker"
        type="file"
        accept=".zip,application/zip"
        aria-label="选择内容库备份包"
        :disabled="!!busy"
        @change="selectFile"
      >
      <button
        type="button"
        class="vs-btn"
        :disabled="!!busy || !file"
        @click="run('preview')"
      >
        {{ busy === "preview" ? "正在校验…" : "验证并预览" }}
      </button>
    </div>
    <div
      v-if="preview"
      class="plan"
      aria-live="polite"
    >
      <p>{{ new Date(preview.created_at).toLocaleString() }} 的备份，共 {{ preview.records }} 条记录。尚未写入。</p>
      <div class="actions">
        <div>
          <strong>将新增 {{ preview.added }} 条记录，跳过 {{ preview.skipped }} 条</strong>
          <p v-if="preview.include_archives">
            将写入 {{ preview.files }} 个归档文件，跳过 {{ preview.skipped_files }} 个。
          </p>
          <p v-else>
            此备份不含归档文件。
          </p>
          <p
            v-if="preview.omitted_files"
            role="alert"
          >
            {{ omissionWarning(preview.omitted_files) }}
          </p>
        </div>
        <button
          v-if="preview.added"
          type="button"
          class="vs-btn primary"
          :disabled="!!busy"
          @click="run('restore')"
        >
          {{ busy === "restore" ? "正在合并…" : "确认合并" }}
        </button>
      </div>
    </div>
    <p
      v-if="error"
      role="alert"
    >
      {{ error }}
    </p>
    <p
      v-if="message"
      role="status"
    >
      {{ message }}
    </p>
    <p
      v-if="omitted"
      role="alert"
    >
      {{ omissionWarning(omitted) }}
    </p>
  </section>
</template>

<style scoped>
.backup { display: grid; gap: 12px; min-width: 0; padding: 20px; font-size: 13px; line-height: 1.55; }
h3, h4, p { margin: 0; }
h3 { font-size: 14px; font-weight: 600; }
h4 { padding-top: 16px; border-top: 1px solid var(--line); }
p { color: var(--fg-muted); overflow-wrap: anywhere; }
.actions { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; min-width: 0; }
label { display: flex; gap: 8px; align-items: center; cursor: pointer; }
input { max-width: 100%; min-width: 0; accent-color: var(--accent); }
input::file-selector-button { margin-right: 8px; padding: 6px 10px; border: 1px solid var(--line-strong); border-radius: var(--r-2); color: var(--fg); background: var(--bg-elev); cursor: pointer; }
.plan { display: grid; gap: 8px; padding: 12px 16px; border-left: 3px solid var(--accent); background: var(--accent-tint); }
[role="alert"] { color: var(--err); }
[role="status"] { color: var(--ok); }
</style>
