<script setup>
import { reactive, watch } from "vue";
import { notify } from "../lib/ui.js";

const props = defineProps({
  open: { type: Boolean, default: false },
});
const emit = defineEmits(["close"]);

const FIELD_DEFAULTS = {
  api_base: "", api_key: "", model: "", temperature: "", asr_model: "base", asr_language: "", zhihu_cookies: "",
  use_llm: true, allow_asr: true, allow_archive: false,
  notion_api_key: "", notion_parent_id: "", obsidian_vault_path: "", feishu_app_id: "", feishu_app_secret: "", feishu_folder_token: "",
  sync_on_complete: false,
};
const CHECKBOX_KEYS = ["use_llm", "allow_asr", "allow_archive", "sync_on_complete"];
const DEFAULT_FALSE_CHECKBOXES = ["allow_archive", "sync_on_complete"];

const form = reactive({ ...FIELD_DEFAULTS });

function load() {
  for (const k of Object.keys(FIELD_DEFAULTS)) {
    if (CHECKBOX_KEYS.includes(k)) {
      form[k] = DEFAULT_FALSE_CHECKBOXES.includes(k)
        ? localStorage.getItem(k) === "true"
        : localStorage.getItem(k) !== "false";
    } else {
      form[k] = localStorage.getItem(k) || FIELD_DEFAULTS[k];
    }
  }
}

watch(() => props.open, (v) => { if (v) load(); }, { immediate: true });

function onSave() {
  for (const k of Object.keys(FIELD_DEFAULTS)) {
    localStorage.setItem(k, CHECKBOX_KEYS.includes(k) ? String(form[k]) : form[k]);
  }
  notify("配置已保存", "success");
  emit("close");
}
</script>

<template>
  <div v-if="open" id="settings-modal" class="vs-screen" style="position: absolute; inset: 0; background: rgba(0,0,0,0.8); z-index: 100; display: flex; align-items: center; justify-content: center; backdrop-filter: blur(4px);">
      <div class="vs-card" style="width: 100%; max-width: 480px; padding: 24px; display: flex; flex-direction: column; gap: 20px; box-shadow: var(--sh-4);">
          <div style="display: flex; align-items: center; gap: 12px; margin-bottom: 8px;">
              <span class="material-symbols-outlined" style="color: var(--accent);">settings</span>
              <h2 style="font-size: 18px; font-weight: 600;">系统配置</h2>
              <button class="vs-btn ghost icon" style="margin-left: auto;" id="btn-settings-close" @click="emit('close')"><span class="material-symbols-outlined mi-sm">close</span></button>
          </div>

          <div style="display: flex; flex-direction: column; gap: 14px; max-height: 50vh; overflow-y: auto; padding-right: 6px;">
              <div>
                  <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">LLM API Base</label>
                  <input id="api_base" v-model="form.api_base" type="text" class="vs-url" style="width: 100%; padding: 8px 12px;" placeholder="https://api.deepseek.com/v1" />
              </div>
              <div>
                  <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">LLM API Key</label>
                  <input id="api_key" v-model="form.api_key" type="password" class="vs-url" style="width: 100%; padding: 8px 12px;" placeholder="保存在浏览器本地" />
              </div>
              <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px;">
                  <div>
                      <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">模型名称</label>
                      <input id="model" v-model="form.model" type="text" class="vs-url" style="width: 100%; padding: 8px 12px;" placeholder="deepseek-chat" />
                  </div>
                  <div>
                      <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">温度 (Temp)</label>
                      <input id="temperature" v-model="form.temperature" type="number" step="0.1" class="vs-url" style="width: 100%; padding: 8px 12px;" placeholder="0.2" />
                  </div>
              </div>
              <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px;">
                  <div>
                      <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">ASR 模型 (Whisper)</label>
                      <select id="asr_model" v-model="form.asr_model" class="vs-url" style="width: 100%; padding: 8px 12px; background: var(--ink-2); color: var(--fg);">
                          <option value="tiny">tiny</option>
                          <option value="base">base</option>
                          <option value="small">small</option>
                          <option value="medium">medium</option>
                      </select>
                  </div>
                  <div>
                      <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">ASR 语言</label>
                      <input id="asr_language" v-model="form.asr_language" type="text" class="vs-url" style="width: 100%; padding: 8px 12px;" placeholder="Chinese" />
                  </div>
              </div>

              <div>
                  <label class="vs-eyebrow" style="display: block; margin-bottom: 6px;">Zhihu Cookies (可选)</label>
                  <textarea id="zhihu_cookies" v-model="form.zhihu_cookies" class="vs-url" rows="4" style="width: 100%; padding: 8px 12px; resize: vertical; font-family: monospace; font-size: 12px;" placeholder="粘贴浏览器导出的 Cookie：支持 Netscape 文件格式，或 name=value; name2=value2 字符串"></textarea>
              </div>

              <div style="display: flex; flex-direction: column; gap: 10px; margin-top: 4px;">
                  <label style="display: flex; align-items: center; gap: 10px; cursor: pointer;">
                      <input type="checkbox" id="use_llm" v-model="form.use_llm" style="accent-color: var(--accent);" />
                      <span style="font-size: 13px; color: var(--fg);">启用 LLM 智能总结</span>
                  </label>
                  <label style="display: flex; align-items: center; gap: 10px; cursor: pointer;">
                      <input type="checkbox" id="allow_asr" v-model="form.allow_asr" style="accent-color: var(--accent);" />
                      <span style="font-size: 13px; color: var(--fg);">允许本地转写 (ASR)</span>
                  </label>
                  <label style="display: flex; align-items: center; gap: 10px; cursor: pointer;">
                      <input type="checkbox" id="allow_archive" v-model="form.allow_archive" style="accent-color: var(--accent);" />
                      <span style="font-size: 13px; color: var(--fg); font-weight: 600; color: var(--accent);">开启原始数据归档 (视频/图片/弹幕)</span>
                  </label>
              </div>

              <div style="border-top: 1px solid var(--line); padding-top: 12px; margin-top: 6px;">
                  <h3 style="font-size: 13px; font-weight: 600; margin-bottom: 10px; color: var(--fg);">笔记自动同步</h3>
                  <div style="display: flex; flex-direction: column; gap: 10px;">
                      <div>
                          <label class="vs-eyebrow" style="display: block; margin-bottom: 4px;">Notion API Key</label>
                          <input id="notion_api_key" v-model="form.notion_api_key" type="password" class="vs-url" style="width: 100%; padding: 6px 10px;" placeholder="secret_..." />
                      </div>
                      <div>
                          <label class="vs-eyebrow" style="display: block; margin-bottom: 4px;">Notion Database/Page ID</label>
                          <input id="notion_parent_id" v-model="form.notion_parent_id" type="text" class="vs-url" style="width: 100%; padding: 6px 10px;" placeholder="输入 32 位 Notion ID" />
                      </div>
                      <div>
                          <label class="vs-eyebrow" style="display: block; margin-bottom: 4px;">Obsidian Vault 路径</label>
                          <input id="obsidian_vault_path" v-model="form.obsidian_vault_path" type="text" class="vs-url" style="width: 100%; padding: 6px 10px;" placeholder="例如: /Users/username/Obsidian/Vault" />
                      </div>
                      <div>
                          <label class="vs-eyebrow" style="display: block; margin-bottom: 4px;">飞书 App ID</label>
                          <input id="feishu_app_id" v-model="form.feishu_app_id" type="password" class="vs-url" style="width: 100%; padding: 6px 10px;" placeholder="cli_..." />
                      </div>
                      <div>
                          <label class="vs-eyebrow" style="display: block; margin-bottom: 4px;">飞书 App Secret</label>
                          <input id="feishu_app_secret" v-model="form.feishu_app_secret" type="password" class="vs-url" style="width: 100%; padding: 6px 10px;" placeholder="App 密钥" />
                      </div>
                      <div>
                          <label class="vs-eyebrow" style="display: block; margin-bottom: 4px;">飞书 文件夹 Token (可选)</label>
                          <input id="feishu_folder_token" v-model="form.feishu_folder_token" type="text" class="vs-url" style="width: 100%; padding: 6px 10px;" placeholder="新建文档所在的文件夹 Token" />
                      </div>
                      <label style="display: flex; align-items: center; gap: 10px; cursor: pointer; margin-top: 4px;">
                          <input type="checkbox" id="sync_on_complete" v-model="form.sync_on_complete" style="accent-color: var(--accent);" />
                          <span style="font-size: 13px; color: var(--accent); font-weight: 600;">解析完成后自动同步笔记</span>
                      </label>
                  </div>
              </div>
          </div>

          <div style="border-top: 1px solid var(--line); padding-top: 14px; margin-top: 6px;">
              <button class="vs-btn primary" style="width: 100%; justify-content: center;" id="btn-settings-save" @click="onSave">
                  保存配置
              </button>
          </div>
      </div>
  </div>
</template>
