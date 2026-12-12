import { ref, watch } from "vue";
import { syncAnalysis, getAnalysisConfig } from "../lib/api.js";
import { notify } from "../lib/ui.js";

const names = { notion: "Notion", feishu: "飞书", obsidian: "Obsidian" };
function badge(status, error, platforms) {
  const targets = platforms?.split(",").map((p) => names[p] || p).join("/") || "";
  if (status === "syncing") return { visible: true, spinning: true, cls: status, text: "同步中..." };
  if (status === "success") return { visible: true, cls: status, icon: "check_circle", text: `已同步 ${targets || '笔记'}` };
  if (status === "stale") return { visible: true, cls: "stale", icon: "sync", text: "内容已更新，待同步" };
  if (status === "failed") return { visible: true, cls: status, icon: "error",
    text: targets ? `仅已同步 ${targets}` : "同步失败 (悬停看详情)", title: error || "未知错误" };
  return { visible: false };
}

export function useNoteSync(video) {
  const syncing = ref(false);
  const syncBadge = ref(null);
  let generation = 0;
  watch(video, (value) => {
    generation++;
    syncing.value = false;
    syncBadge.value = badge(value?.sync_status, value?.sync_error, value?.sync_platforms);
  }, { immediate: true });

  async function sync(id) {
    if (!id || syncing.value) return;
    const current = generation;
    syncing.value = true;
    syncBadge.value = badge("syncing");
    try {
      const config = getAnalysisConfig();
      const results = await syncAnalysis(id, {
        notion_api_key: config.notion_api_key,
        notion_parent_id: config.notion_parent_id,
        obsidian_vault_path: config.obsidian_vault_path,
        feishu_app_id: config.feishu_app_id,
        feishu_app_secret: config.feishu_app_secret,
        feishu_folder_token: config.feishu_folder_token,
      });
      if (current !== generation) return;
      const targets = Object.keys(names).filter((key) => results[key]);
      const problem = results.errors || (!targets.length && "未检测到有效的同步目标");
      syncBadge.value = badge(problem ? "failed" : "success", problem, targets.join(","));
      if (problem) notify(`${targets.length ? "部分同步失败" : "同步失败"}: ${problem}`, "error");
      else notify(targets.map((key) => `${names[key]} 同步成功`).join(" / "), "success");
    } catch (err) {
      if (current !== generation) return;
      syncBadge.value = badge("failed", err.message);
      notify(`同步失败: ${err.message}`, "error");
    } finally {
      if (current === generation) syncing.value = false;
    }
  }
  return { sync, syncBadge, syncing };
}
