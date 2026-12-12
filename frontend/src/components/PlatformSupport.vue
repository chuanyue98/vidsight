<script setup>
import { computed, ref, watch } from "vue";
import { fetchJson } from "../lib/api.js";
import { platforms, sampleDate } from "../lib/platforms.js";

const props = defineProps({ active: Boolean });
const query = ref("");
const filter = ref("全部");
const page = ref(0);
const size = 6;
const checking = ref(false);
const runtime = ref(null);
const filters = ["全部", "图文", "字幕", "音视频", "需浏览器", "受限"];
const normalize = value => value.toLowerCase().replace(/\s/g, "");
const matches = computed(() => {
  const term = normalize(query.value);
  return platforms.filter(row => {
    if (filter.value === "需浏览器" ? !row.browser : filter.value !== "全部" && row.type !== filter.value) return false;
    return !term || normalize(`${row.name} ${row.aliases}`).includes(term);
  });
});
const rows = computed(() => matches.value.slice(page.value * size, (page.value + 1) * size));
watch([query, filter], () => { page.value = 0; });
async function checkBrowser() {
  if (checking.value) return;
  checking.value = true;
  try {
    runtime.value = await fetchJson("/api/platforms/browser", {}, "无法检查浏览器", 5000);
  } catch {
    runtime.value = null;
  } finally {
    checking.value = false;
  }
}
watch(() => props.active, active => { if (active) checkBrowser(); }, { immediate: true });
</script>

<template>
  <section
    class="vs-card support"
    aria-label="平台支持"
  >
    <header>
      <h3>平台支持</h3>
      <small>{{ sampleDate }} 免登录抽测</small>
    </header>
    <p>优先选择可公开阅读全文的链接。下列结果仅限抽测样本，音视频只检查了片段，生成逐字稿可能需要转写。</p>
    <div class="tools">
      <input
        v-model="query"
        class="vs-url"
        type="search"
        aria-label="搜索平台"
        placeholder="搜索平台，如 B 站"
      >
      <select
        v-model="filter"
        class="vs-url"
        aria-label="筛选提取结果"
      >
        <option
          v-for="item in filters"
          :key="item"
          :value="item"
        >
          {{ item === '全部' ? '全部结果' : item === '字幕' ? '字幕或歌词' : item }}
        </option>
      </select>
    </div>
    <ul v-if="rows.length">
      <li
        v-for="row in rows"
        :key="row.name"
      >
        <strong>{{ row.name }}</strong>
        <span :class="{ limited: row.type === '受限' }">{{ row.type }}</span>
        <div>{{ row.note }}<em v-if="row.browser">需浏览器</em></div>
      </li>
    </ul>
    <p
      v-else
      class="empty"
      role="status"
    >
      没有匹配的平台
      <button
        type="button"
        class="vs-btn ghost sm"
        @click="query = ''; filter = '全部'"
      >
        清除筛选
      </button>
    </p>
    <footer v-if="rows.length">
      <small role="status">第 {{ page * size + 1 }}–{{ page * size + rows.length }} 项，共 {{ matches.length }} 项</small>
      <div v-if="matches.length > size">
        <button
          class="vs-btn ghost sm"
          type="button"
          :disabled="!page"
          @click="page--"
        >
          上一页
        </button>
        <button
          class="vs-btn ghost sm"
          type="button"
          :disabled="(page + 1) * size >= matches.length"
          @click="page++"
        >
          下一页
        </button>
      </div>
    </footer>
    <div class="runtime">
      <div aria-live="polite">
        <strong>本机浏览器</strong> {{ checking ? '正在检查…' : runtime?.message || '暂时无法读取状态。' }}
        <small v-if="runtime?.available === false">可安装 Playwright 和配套 Chromium 后再检查。</small>
        <small v-else>仅检查本地依赖，不访问平台或读取浏览器账号。</small>
      </div>
      <button
        type="button"
        class="vs-btn sm"
        :disabled="checking"
        @click="checkBrowser"
      >
        重新检查
      </button>
    </div>
  </section>
</template>

<style scoped>
.support { padding: 18px 20px; color: var(--fg-2); font-size: 13px; line-height: 1.6; flex-shrink: 0; container-type: inline-size; }
header, .tools, footer, .runtime { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; }
h3 { font-size: 14px; color: var(--fg); font-weight: 600; }
p, small { color: var(--fg-3); font-size: 12px; }
p { margin: 6px 0 14px; }
.tools input, .tools select { background: var(--bg); min-width: 0; height: 36px; color: var(--fg); font: inherit; padding: 6px 10px; }
.tools input { flex: 1; width: 0; }
.tools select { max-width: 48%; }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
ul { list-style: none; margin: 12px 0 6px; padding: 0; }
li { display: grid; align-items: baseline; grid-template-columns: 25% 48px 1fr; column-gap: 12px; padding: 9px 0; border-bottom: 1px solid var(--line); overflow-wrap: anywhere; }
li span { font-size: 12px; color: var(--accent-hi); }
li div, .limited { color: var(--fg-3); }
strong { font-weight: 550; color: var(--fg); }
em { display: inline-block; font-size: 11px; margin-left: 6px; padding: 0 5px; font-style: normal; border: 1px solid var(--accent-line); border-radius: 4px; color: var(--fg-2); }
footer { min-height: 32px; }
.empty { margin: 16px 0; }
.runtime { margin-top: 12px; padding: 12px; background: var(--bg); border-radius: 6px; }
.runtime div { flex: 1 1 190px; }
.runtime small { display: block; }
@container (max-width: 470px) {
  li { grid-template-columns: 1fr auto; padding: 7px 0; }
  li div { grid-column: 1 / -1; font-size: 12px; }
  footer button { padding-inline: 5px; }
}
@media (max-width: 550px) { .support { padding: 14px; } }
</style>
