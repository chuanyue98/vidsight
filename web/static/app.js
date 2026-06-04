const $ = (id) => document.getElementById(id);
const stateKeys = [
  "api_base", "api_key", "custom_prompt", "model", "temperature", "max_tokens", "chunk_chars",
  "asr_model", "asr_language", "work_dir", "max_input_chars",
  "use_llm", "allow_asr", "keep_files"
];

// --- View State & Filtering ---
let libraryItems = [];
let libraryTotal = 0;
let libraryLimit = 12;
let libraryOffset = 0;
let currentSearch = "";
let currentSource = "";
let currentDateRange = "all";

// --- Settings Storage ---
function saveSettings() {
  try {
    for (const key of stateKeys) {
      const el = $(key);
      if (!el) continue;
      localStorage.setItem(key, el.type === "checkbox" ? String(el.checked) : el.value);
    }
  } catch (e) {
    console.warn("LocalStorage save failed:", e);
  }
}

function loadSettings() {
  try {
    for (const key of stateKeys) {
      const el = $(key);
      if (!el) continue;
      const value = localStorage.getItem(key);
      if (value === null) continue;
      if (el.type === "checkbox") {
        el.checked = value === "true";
      } else {
        if (key === "api_key" && !value) continue;
        el.value = value;
      }
    }
  } catch (e) {
    console.warn("LocalStorage load failed:", e);
  }
}

function escapeHtml(text) {
  return String(text)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

// --- View Switching ---
function showView(viewName, clearResults = false) {
  const libraryView = $("library-view");
  const analyzerView = $("analyzer-view");
  
  const navLib = $("nav-library-link");
  const sideLib = $("side-library-link");
  const sideDash = $("side-dashboard-link");
  
  if (viewName === "library") {
    libraryView.classList.remove("hidden");
    analyzerView.classList.add("hidden");
    
    // Header link highlighting
    if (navLib) navLib.classList.add("nav-link-active");
    
    // Sidebar active classes
    if (sideLib) sideLib.className = "w-full text-left bg-primary-fixed text-on-primary-fixed-variant border-l-4 border-primary font-bold px-md py-sm flex items-center gap-sm rounded-r-lg";
    if (sideDash) sideDash.className = "w-full text-left text-on-surface-variant px-md py-sm flex items-center gap-sm hover:bg-surface-container-high transition-all rounded-lg";
    
    loadLibrary();
  } else {
    libraryView.classList.add("hidden");
    analyzerView.classList.remove("hidden");
    
    if (navLib) navLib.classList.remove("nav-link-active");
    
    if (sideLib) sideLib.className = "w-full text-left text-on-surface-variant px-md py-sm flex items-center gap-sm hover:bg-surface-container-high transition-all rounded-lg";
    if (sideDash) sideDash.className = "w-full text-left bg-primary-fixed text-on-primary-fixed-variant border-l-4 border-primary font-bold px-md py-sm flex items-center gap-sm rounded-r-lg";
    
    if (clearResults) {
      clearAnalysisResults();
    }
  }
}

function clearAnalysisResults() {
  $("url").value = "";
  $("summary_mode").textContent = "Summary";
  $("summary_title").textContent = "等待分析";
  $("summary_box").innerHTML = '<div class="italic text-slate-400 py-lg text-center border-2 border-dashed border-outline-variant rounded-lg">这里会显示 LLM 全文总结或本地摘要。</div>';
  $("keywords").innerHTML = '<div class="italic text-slate-400 w-full py-lg text-center border-2 border-dashed border-outline-variant rounded-lg">暂无数据</div>';
  $("chapters").innerHTML = '<div class="italic text-slate-400 py-lg text-center border-2 border-dashed border-outline-variant rounded-lg">暂无数据</div>';
  $("transcript").textContent = "这里会显示完整转写文本。";
  $("video_meta").innerHTML = '<div class="italic text-slate-400 py-lg text-center border-2 border-dashed border-outline-variant rounded-lg">输入链接并点击"开始分析"。</div>';
  $("player").src = "about:blank";
  setStatus("");
}

// --- Library Load & Render ---
async function loadLibrary(append = false) {
  if (!append) {
    libraryOffset = 0;
  }
  
  const queryParams = new URLSearchParams({
    q: currentSearch,
    source: currentSource,
    date_range: currentDateRange,
    limit: libraryLimit,
    offset: libraryOffset
  });
  
  try {
    const response = await fetch(`/api/analyses?${queryParams.toString()}`);
    if (!response.ok) {
      throw new Error("Failed to load library items");
    }
    const data = await response.json();
    libraryTotal = data.total;
    
    if (append) {
      libraryItems = libraryItems.concat(data.items);
    } else {
      libraryItems = data.items;
    }
    
    renderLibraryGrid(append);
  } catch (error) {
    console.error("Library load error:", error);
  }
}

function renderLibraryGrid(append = false) {
  const grid = $("library-grid");
  if (!grid) return;
  
  if (!append) {
    grid.innerHTML = "";
  }
  
  if (libraryItems.length === 0) {
    grid.innerHTML = `
      <div class="col-span-full flex flex-col items-center justify-center p-12 text-center border border-dashed border-white/5 rounded-2xl bg-white/5">
        <span class="material-symbols-outlined text-4xl text-slate-400 mb-2">video_library</span>
        <p class="text-slate-300 font-medium">未找到分析记录</p>
        <p class="text-xs text-slate-500">进行一次新的视频分析来填充您的库！</p>
      </div>
    `;
    $("library-counter").textContent = "Showing 0 of 0 analyzed videos";
    $("load-more-btn").classList.add("hidden");
    return;
  }
  
  // Render cards
  const startIdx = append ? libraryItems.length - (libraryTotal % libraryLimit || libraryLimit) : 0;
  libraryItems.slice(startIdx).forEach(item => {
    const card = document.createElement("div");
    card.className = "glass-panel rounded-2xl overflow-hidden group hover:-translate-y-1 hover:border-slate-700/60 hover:shadow-2xl hover:shadow-indigo-500/5 transition-all duration-300 flex flex-col relative";
    
    const coverImg = item.pic 
      ? `<img class="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500" src="${escapeHtml(item.pic)}" alt="${escapeHtml(item.title)}"/>`
      : `<div class="w-full h-full bg-gradient-to-br from-violet-600/30 to-indigo-600/30 border border-indigo-500/30 flex items-center justify-center text-indigo-300">
            <span class="material-symbols-outlined text-4xl">video_library</span>
         </div>`;
         
    const durationOverlay = item.duration 
      ? `<div class="absolute top-2 right-2 flex gap-xs">
            <span class="bg-black/75 backdrop-blur-md px-1.5 py-0.5 rounded text-[10px] font-bold border border-white/5 text-white">${formatDuration(item.duration)}</span>
         </div>`
      : "";
      
    const platform = getPlatformName(item.source_url, item.source);
    const displayDate = formatDate(item.created_at);
    
    const tagsHtml = (item.keywords || []).slice(0, 3).map(tag => 
      `<span class="text-label-sm bg-primary-fixed/50 text-indigo-300 px-2 py-0.5 rounded-full text-[10px] font-medium">#${escapeHtml(tag)}</span>`
    ).join("");
    
    card.innerHTML = `
      <div class="relative h-48 overflow-hidden bg-[#0c0d14] flex-shrink-0">
        ${coverImg}
        <!-- Play Overlay -->
        <div class="absolute inset-0 bg-gradient-to-t from-black/80 to-transparent opacity-0 group-hover:opacity-100 transition-opacity flex items-end p-4">
          <button onclick="viewAnalysisDetail('${item.id}')" class="bg-gradient-to-r from-violet-600 to-indigo-600 hover:from-violet-500 hover:to-indigo-500 text-white w-full py-2 rounded-lg font-bold flex items-center justify-center gap-1.5 transition-transform active:scale-95 text-xs shadow-lg shadow-indigo-500/25">
            <span class="material-symbols-outlined text-[18px]">play_circle</span>
            查看分析
          </button>
        </div>
        ${durationOverlay}
        <!-- Delete Button (Top Left, Hover only) -->
        <button onclick="deleteAnalysisItem(event, '${item.id}')" class="absolute top-2 left-2 w-8 h-8 rounded-full bg-black/60 hover:bg-red-600 text-white flex items-center justify-center opacity-0 group-hover:opacity-100 transition-all duration-200" title="删除记录">
          <span class="material-symbols-outlined text-[18px]">delete</span>
        </button>
      </div>
      
      <div class="p-5 flex flex-col flex-grow">
        <div class="flex items-center gap-xs mb-2 text-xs">
          <span class="bg-secondary-container text-on-secondary-container px-2 py-0.5 rounded text-[10px] font-bold">${escapeHtml(platform)}</span>
          <span class="text-slate-400 font-medium ml-auto">${escapeHtml(displayDate)}</span>
        </div>
        <h3 class="font-bold text-sm text-white mb-2 line-clamp-1 group-hover:text-indigo-400 transition-colors cursor-pointer" onclick="viewAnalysisDetail('${item.id}')">${escapeHtml(item.title)}</h3>
        <p class="text-slate-400 text-xs line-clamp-2 mb-4 flex-grow">${escapeHtml(item.description || "暂无描述。")}</p>
        <div class="flex flex-wrap gap-xs pt-2 border-t border-white/5">
          ${tagsHtml}
        </div>
      </div>
    `;
    grid.appendChild(card);
  });
  
  $("library-counter").textContent = `Showing ${libraryItems.length} of ${libraryTotal} analyzed videos`;
  if (libraryItems.length >= libraryTotal) {
    $("load-more-btn").classList.add("hidden");
  } else {
    $("load-more-btn").classList.remove("hidden");
  }
}

// --- Detail & Delete Handlers ---
async function viewAnalysisDetail(id) {
  setStatus("正在读取分析记录...", "");
  try {
    const response = await fetch(`/api/analyses/${id}`);
    if (!response.ok) {
      throw new Error("读取分析记录失败");
    }
    const data = await response.json();
    
    // Switch to workspace
    showView("analyzer");
    
    // Load metadata and settings
    $("url").value = data.video.source_url || "";
    
    renderMeta(data.video, data.transcript);
    renderSummary(data.summary);
    renderKeywords(data.summary.keywords || []);
    renderChapters(data.summary.chapter_outline || []);
    renderTranscript(data.transcript.timestamped_text || data.transcript.plain_text || "");
    
    setStatus("分析加载完毕（来自历史记录）。", "good");
  } catch (error) {
    setStatus(error.message || String(error), "error");
  }
}

async function deleteAnalysisItem(event, id) {
  event.stopPropagation();
  if (!confirm("您确定要从历史记录中删除该分析结果吗？")) {
    return;
  }
  
  try {
    const response = await fetch(`/api/analyses/${id}`, {
      method: "DELETE"
    });
    if (!response.ok) {
      throw new Error("删除失败");
    }
    loadLibrary();
  } catch (error) {
    alert("删除失败: " + error.message);
  }
}

// --- Formatting Helpers ---
function formatDuration(sec) {
  if (!sec) return "";
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  if (h > 0) {
    return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  }
  return `${m}:${String(s).padStart(2, '0')}`;
}

function getPlatformName(url, source) {
  if (!url) return source === "asr" ? "本地转写" : "网络视频";
  if (url.includes("bilibili.com") || url.includes("b23.tv")) return "Bilibili";
  if (url.includes("douyin.com")) return "抖音";
  if (source === "asr") return "本地转写";
  return "网络视频";
}

function formatDate(dateStr) {
  if (!dateStr) return "";
  const date = new Date(dateStr);
  if (isNaN(date.getTime())) return dateStr;
  return date.toLocaleDateString('zh-CN', { year: 'numeric', month: 'short', day: 'numeric' });
}

// --- Search & Filter Logic ---
function debounce(func, wait) {
  let timeout;
  return function(...args) {
    clearTimeout(timeout);
    timeout = setTimeout(() => func.apply(this, args), wait);
  };
}

function resetFilters() {
  $("filter-date").value = "all";
  $("filter-source").value = "";
  $("header-search").value = "";
  currentSearch = "";
  currentSource = "";
  currentDateRange = "all";
  loadLibrary();
}

// --- Output Rendering ---
function renderSummary(summary) {
  $("summary_mode").textContent = summary.mode === "llm" ? "LLM Summary" : "Local Summary";
  $("summary_title").textContent = summary.title || "未命名视频";
  const box = $("summary_box");
  const overview = summary.overview ? summary.overview.split(/\n+/).filter(Boolean) : [];
  const bullets = summary.key_points || [];
  box.innerHTML = "";
  
  for (const paragraph of overview) {
    const p = document.createElement("p");
    p.textContent = paragraph;
    p.className = "text-on-surface-variant mb-3 leading-relaxed text-sm";
    box.appendChild(p);
  }
  
  if (bullets.length) {
    const title = document.createElement("div");
    title.className = "font-bold text-primary text-sm mt-4 mb-2";
    title.textContent = "关键点";
    box.appendChild(title);
    
    const ul = document.createElement("ul");
    ul.className = "list-disc pl-5 space-y-1 text-sm text-on-surface-variant";
    for (const item of bullets) {
      const li = document.createElement("li");
      li.textContent = item;
      ul.appendChild(li);
    }
    box.appendChild(ul);
  }
  
  if (!overview.length && !bullets.length && summary.summary_text) {
    const pre = document.createElement("pre");
    pre.className = "whitespace-pre-wrap font-sans text-sm text-on-surface-variant leading-relaxed";
    pre.textContent = summary.summary_text;
    box.appendChild(pre);
  }
}

function renderKeywords(keywords) {
  const node = $("keywords");
  if (!keywords || !keywords.length) {
    node.innerHTML = '<div class="italic text-slate-400 w-full py-lg text-center border-2 border-dashed border-outline-variant rounded-lg">暂无数据</div>';
    return;
  }
  node.innerHTML = keywords.map((item) => 
    `<span class="bg-primary-fixed text-on-primary-fixed-variant px-sm py-[2px] rounded-full text-xs font-bold mr-sm mb-sm inline-block">#${escapeHtml(item)}</span>`
  ).join("");
}

function renderChapters(chapters) {
  const node = $("chapters");
  node.innerHTML = "";
  if (!chapters || !chapters.length) {
    node.innerHTML = '<div class="italic text-slate-400 py-lg text-center border-2 border-dashed border-outline-variant rounded-lg">暂无数据</div>';
    return;
  }
  
  for (const chapter of chapters) {
    const div = document.createElement("div");
    div.className = "chapter-item p-3 rounded-lg border border-outline-variant flex flex-col gap-1 mb-2";
    
    const title = document.createElement("b");
    title.className = "text-primary text-sm font-bold";
    title.textContent = chapter.title || "章节";
    
    const summary = document.createElement("div");
    summary.className = "text-on-surface-variant text-xs leading-relaxed";
    summary.textContent = chapter.summary || "";
    
    div.appendChild(title);
    div.appendChild(summary);
    node.appendChild(div);
  }
}

function renderTranscript(text) {
  const node = $("transcript");
  node.textContent = text || "暂无原文。";
}

function renderMeta(video, transcript) {
  const meta = $("video_meta");
  meta.innerHTML = "";
  const items = [
    ["标题", video.title],
    ["UP 主", video.owner],
    ["分 P", video.page_title || video.page_no],
    ["来源", getPlatformName(video.source_url, video.source)],
    ["字幕/转写行数", transcript.line_count],
  ];
  
  const listContainer = document.createElement("div");
  listContainer.className = "space-y-sm flex-grow";
  for (const [k, v] of items) {
    const line = document.createElement("div");
    line.className = "flex justify-between items-center text-sm border-b border-slate-100 pb-1";
    line.innerHTML = `<span class="font-bold text-on-surface">${escapeHtml(String(k))}</span><span class="text-on-surface-variant font-medium text-right truncate max-w-[200px]" title="${escapeHtml(String(v ?? ''))}">${escapeHtml(String(v ?? ""))}</span>`;
    listContainer.appendChild(line);
  }
  
  const link = document.createElement("div");
  link.className = "mt-md";
  link.innerHTML = `<a href="${escapeHtml(video.source_url)}" target="_blank" rel="noreferrer" class="inline-flex items-center gap-sm bg-primary-fixed text-on-primary-fixed-variant px-md py-sm rounded-lg font-bold text-xs hover:brightness-95 transition-all w-full justify-center">
      <span class="material-symbols-outlined text-[16px]">open_in_new</span>
      打开原视频页面
  </a>`;
  
  meta.appendChild(listContainer);
  meta.appendChild(link);
  $("player").src = video.embed_url;
}

function setStatus(text, kind = "") {
  const node = $("status");
  if (!node) return;
  if (!text) {
    node.classList.add("hidden");
    return;
  }
  node.classList.remove("hidden");
  node.textContent = text;
  if (kind === "error") {
    node.className = "status p-3 rounded-lg text-sm font-bold bg-error-container text-on-error-container border border-error mb-4 block";
  } else if (kind === "good") {
    node.className = "status p-3 rounded-lg text-sm font-bold bg-secondary-container text-on-secondary-container border border-secondary mb-4 block";
  } else {
    node.className = "status p-3 rounded-lg text-sm font-bold bg-surface-container text-on-surface-variant border border-outline mb-4 block";
  }
}

function copyTranscript() {
  const text = $("transcript").textContent;
  if (!text || text === "这里会显示完整转写文本。") return;
  navigator.clipboard.writeText(text).then(() => {
    setStatus("原文已复制到剪贴板。", "good");
  }).catch(() => {
    setStatus("复制失败，请手动选择文本复制。", "error");
  });
}

// --- Video Analysis Trigger ---
async function analyze() {
  saveSettings();
  const payload = {
    url: $("url").value.trim(),
    api_base: $("api_base").value.trim(),
    api_key: $("api_key").value,
    model: $("model").value.trim(),
    temperature: parseFloat($("temperature").value || "0.2"),
    max_tokens: parseInt($("max_tokens").value || "1800", 10),
    max_input_chars: parseInt($("max_input_chars").value || "20000", 10),
    chunk_chars: parseInt($("chunk_chars").value || "7000", 10),
    asr_model: $("asr_model").value,
    asr_language: $("asr_language").value.trim(),
    work_dir: $("work_dir").value.trim(),
    use_llm: $("use_llm").checked,
    allow_asr: $("allow_asr").checked,
    keep_files: $("keep_files").checked,
    custom_prompt: $("custom_prompt").value,
  };

  if (!payload.url) {
    setStatus("请先输入视频链接。", "error");
    return;
  }

  setStatus("正在分析，请稍候...", "");
  $("analyze").disabled = true;
  try {
    const response = await fetch("/api/analyze", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.detail || "分析失败");
    }
    renderMeta(data.video, data.transcript);
    renderSummary(data.summary);
    renderKeywords(data.summary.keywords || []);
    renderChapters(data.summary.chapter_outline || []);
    renderTranscript(data.transcript.timestamped_text || data.transcript.plain_text || "");
    setStatus(
      data.summary.mode === "llm"
        ? "分析完成，已使用 LLM 总结并保存到库。"
        : "分析完成，当前使用本地摘要并保存到库。",
      "good"
    );
    localStorage.setItem("last_url", payload.url);
  } catch (error) {
    setStatus(error.message || String(error), "error");
  } finally {
    $("analyze").disabled = false;
  }
}

async function loadConfig() {
  try {
    const resp = await fetch("/api/config");
    const config = await resp.json();
    if (config.env_api_key && !$("api_key").value) {
      $("api_key").value = config.env_api_key;
    }
  } catch (e) {
    console.warn("Failed to load config:", e);
  }
}

// --- Event Listeners ---
window.addEventListener("DOMContentLoaded", () => {
  $("analyze").addEventListener("click", analyze);
  $("clear").addEventListener("click", () => clearAnalysisResults());
  
  // Settings change saving
  for (const key of stateKeys) {
    const el = $(key);
    if (el) {
      el.addEventListener("change", saveSettings);
      el.addEventListener("input", saveSettings);
    }
  }
  
  // Library filters
  $("filter-date").addEventListener("change", (e) => {
    currentDateRange = e.target.value;
    loadLibrary();
  });
  
  $("filter-source").addEventListener("change", (e) => {
    currentSource = e.target.value;
    loadLibrary();
  });
  
  $("header-search").addEventListener("input", debounce((e) => {
    currentSearch = e.target.value.trim();
    loadLibrary();
  }, 300));
  
  $("load-more-btn").addEventListener("click", () => {
    libraryOffset += libraryLimit;
    loadLibrary(true);
  });
  
  // Init
  loadConfig();
  loadSettings();
  const lastUrl = localStorage.getItem("last_url");
  if (lastUrl) $("url").value = lastUrl;
  
  // Start on library view
  showView("library");
});
