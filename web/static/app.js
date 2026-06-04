// --- Vidsight App JS V2 ---
const $ = (id) => document.getElementById(id);

// --- State ---
let libraryItems = [];
let libraryTotal = 0;
let procStartTime = 0;
let procInterval = null;

// --- Config Keys ---
const CONFIG_KEYS = ["api_base", "api_key", "model", "temperature", "asr_model", "asr_language", "use_llm", "allow_asr"];

// --- Helpers ---
const escapeHtml = (t) => !t ? "" : String(t).replace(/[&<>"']/g, m => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
const formatDuration = (s) => {
  if (!s) return "0:00";
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}` : `${m}:${String(sec).padStart(2, '0')}`;
};

// --- View Mgmt ---
const showScreen = (name) => {
  console.log("[View] Switching to:", name);
  ['home', 'processing', 'workbench'].forEach(s => {
    const el = $(`screen-${s}`);
    if (el) el.classList.toggle('hidden', s !== name);
  });
  if (name === 'home') loadLibrary();
};

// --- Data ---
async function loadLibrary() {
  try {
    const response = await fetch(`/api/analyses?limit=20`);
    if (!response.ok) return;
    const data = await response.json();
    libraryItems = data.items || [];
    libraryTotal = data.total || 0;
    
    const countEl = $("history-count");
    if (countEl) countEl.textContent = libraryTotal;
    
    const list = $("history-list");
    if (list) {
        list.innerHTML = libraryItems.slice(0, 15).map(item => `
          <div class="vs-history-item" onclick="viewDetail('${item.id}')">
            <div class="thumb">
                <div style="width:100%; height:100%; display:flex; align-items:center; justify-content:center; font-family:var(--font-mono); font-size:10px; color:var(--fg-disabled);">${item.source.charAt(0).toUpperCase()}</div>
                ${item.duration ? `<span class="pill">${formatDuration(item.duration)}</span>` : ""}
            </div>
            <div style="flex:1; min-width:0;">
                <div class="ti">${escapeHtml(item.title)}</div>
                <div class="meta">${new Date(item.created_at).toLocaleDateString('zh-CN', {month:'numeric', day:'numeric'})}</div>
            </div>
          </div>
        `).join("");
    }

    const grid = $("recent-grid");
    if (grid) {
        grid.innerHTML = libraryItems.slice(0, 3).map(item => `
          <button class="vs-recent-card" onclick="viewDetail('${item.id}')">
            <div class="thumb">
                ${item.pic ? `<img src="${item.pic}" style="width:100%; height:100%; object-fit:cover; opacity:0.8;" />` : `<div style="font-family:var(--font-mono); color:var(--fg-disabled); font-size:12px;">${item.source.charAt(0).toUpperCase()}</div>`}
                <span class="pill">${formatDuration(item.duration)}</span>
            </div>
            <div class="rt">${escapeHtml(item.title)}</div>
            <div class="rm">${new Date(item.created_at).toLocaleDateString()} · 已总结</div>
          </button>
        `).join("");
    }
  } catch (e) { console.error("Library sync failed", e); }
}

// --- Parse ---
async function startParse() {
  const input = $("home-url-input");
  const url = input ? input.value.trim() : "";
  if (!url) return alert("请输入 URL");
  
  showScreen('processing');
  const logBox = $("proc-log");
  if (logBox) logBox.innerHTML = `<span class="pl">$ vidsight parse ${url}</span><br>`;
  
  procStartTime = Date.now();
  if (procInterval) clearInterval(procInterval);
  procInterval = setInterval(() => {
    const elapsed = ((Date.now() - procStartTime) / 1000).toFixed(1);
    const el = $("proc-elapsed");
    if (el) el.textContent = elapsed;
  }, 100);
  
  const payload = {
    url,
    api_base: localStorage.getItem("api_base") || "https://api.deepseek.com/v1",
    api_key: localStorage.getItem("api_key") || "",
    model: localStorage.getItem("model") || "deepseek-chat",
    temperature: parseFloat(localStorage.getItem("temperature") || "0.2"),
    asr_model: localStorage.getItem("asr_model") || "base",
    asr_language: localStorage.getItem("asr_language") || "Chinese",
    use_llm: localStorage.getItem("use_llm") !== "false",
    allow_asr: localStorage.getItem("allow_asr") !== "false",
  };

  try {
    const res = await fetch("/api/analyze", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "API Error");
    
    clearInterval(procInterval);
    const doneBtn = $("proc-done-btn");
    if (doneBtn) {
        doneBtn.disabled = false; doneBtn.style.opacity = "1";
        const btnText = $("proc-btn-text"); if (btnText) btnText.textContent = "查看结果";
        const btnSpin = $("proc-btn-spinner"); if (btnSpin) btnSpin.style.display = "none";
        doneBtn.onclick = () => { renderWorkbench(data); showScreen('workbench'); };
    }
  } catch (e) {
    clearInterval(procInterval);
    alert("解析失败: " + e.message);
    showScreen('home');
  }
}

function renderWorkbench(data) {
    const { video, summary } = data;
    if ($("wb-player")) $("wb-player").src = video.embed_url;
    if ($("wb-title")) $("wb-title").textContent = video.title;
    if ($("wb-overview")) $("wb-overview").textContent = summary.overview;
    // ... Simplified for core fix ...
}

async function viewDetail(id) {
    try {
        const res = await fetch(`/api/analyses/${id}`);
        const data = await res.json();
        renderWorkbench(data);
        showScreen('workbench');
    } catch(e) { console.error(e); }
}

// --- Init ---
try {
    window.addEventListener("load", () => {
      console.log("[App] Load Complete");
      loadLibrary();
      
      const btnHomeParse = $("btn-home-parse");
      if (btnHomeParse) btnHomeParse.onclick = startParse;
      
      const btnSidebarNew = $("btn-sidebar-new");
      if (btnSidebarNew) btnSidebarNew.onclick = () => showScreen('home');
      
      const btnBrandHome = $("btn-brand-home");
      if (btnBrandHome) btnBrandHome.onclick = () => showScreen('home');

      document.querySelectorAll(".vs-srcchip").forEach(chip => {
        chip.onclick = () => {
            const url = chip.getAttribute("data-url");
            if ($("home-url-input")) $("home-url-input").value = url;
        };
      });

      showScreen('home');
    });
} catch(e) { console.error("Critical Init Error", e); }

// Global exports
window.viewDetail = viewDetail;
window.showScreen = showScreen;
window.startParse = startParse;
