import {
    askQuestion,
    clearAllAnalyses,
    createAnalyzePayload,
    deleteAnalyses,
    fetchAnalysisStream,
    getAnalysisDetail,
    listAnalyses,
    uploadLocalAnalysis,
    syncAnalysis,
    rewriteSummary,
    proofreadSubtitles,
    getAnalysisConfig,
} from "./lib/api.js";
import {
    contentTypeLabel,
    displayTitle,
    escapeHtml,
    firstImage,
    formatDate,
    formatDuration,
    isDocument,
    isDocumentItem,
    platformLabel,
} from "./lib/content.js";
import { debugLog, debugWarn, reportError } from "./lib/debug.js";

// --- Vidsight App JS ---
const $ = (id) => document.getElementById(id);

// --- Global State ---
let libraryItems = [];
let libraryTotal = 0;
let procStartTime = 0;
let procInterval = null;
let readingParagraphs = []; // Cached references for performance
let readingLines = []; // Per-line {el, start} for fine-grained seek/highlight
let activeLineEl = null; // Currently highlighted transcript line element
let lastActiveLineIndex = -1; // Cursor into readingLines for incremental scan
let autoScrollEnabled = true;
let isBatchMode = false;
let selectedIds = new Set();
let currentVideoId = null;
let procAbortController = null;
let chatHistory = []; // {role, content} turns for the current record's QA
let chatBusy = false;
let isProofreading = false;
let proofreadingVideoId = null;
let lastParseAction = null;
let procRunId = 0;

// --- Config Keys ---
const CONFIG_KEYS = [
    "api_base", "api_key", "model", "temperature", "asr_model", "asr_language", "zhihu_cookies", "use_llm", "allow_asr", "allow_archive",
    "notion_api_key", "notion_parent_id", "obsidian_vault_path", "feishu_app_id", "feishu_app_secret", "feishu_folder_token", "sync_on_complete"
];

// --- Formatting & Helpers ---
const debounce = (fn, delay) => {
    let timeout;
    return (...args) => {
        clearTimeout(timeout);
        timeout = setTimeout(() => fn(...args), delay);
    };
};

// --- UI Feedback ---
function notify(msg, type = "info") {
    debugLog(`[Notify] ${type}: ${msg}`);
    const root = $("toast-root");
    if (!root) return;
    const toast = document.createElement("div");
    const icon = type === "success" ? "check_circle" : type === "error" ? "error" : type === "warning" ? "warning" : "info";
    toast.className = `vs-toast ${type}`;
    toast.innerHTML = `
      <span class="material-symbols-outlined">${icon}</span>
      <div class="msg">${escapeHtml(msg)}</div>
      <button class="close" type="button" aria-label="关闭通知"><span class="material-symbols-outlined" style="font-size:16px;">close</span></button>
    `;
    const close = () => toast.remove();
    toast.querySelector(".close").onclick = close;
    root.appendChild(toast);
    setTimeout(close, type === "error" ? 7000 : 3600);
}

function confirmDialog({ title = "确认操作", message = "此操作不可撤销。", okText = "确认", danger = true } = {}) {
    const modal = $("confirm-modal");
    if (!modal) return Promise.resolve(false);
    const titleEl = $("confirm-title");
    const msgEl = $("confirm-message");
    const cancelBtn = $("confirm-cancel");
    const okBtn = $("confirm-ok");
    if (titleEl) titleEl.textContent = title;
    if (msgEl) msgEl.textContent = message;
    if (okBtn) {
        okBtn.textContent = okText;
        okBtn.classList.toggle("danger", danger);
    }
    modal.classList.remove("hidden");

    return new Promise(resolve => {
        const finish = (value) => {
            modal.classList.add("hidden");
            cancelBtn?.removeEventListener("click", onCancel);
            okBtn?.removeEventListener("click", onOk);
            modal.removeEventListener("click", onBackdrop);
            document.removeEventListener("keydown", onKeydown);
            resolve(value);
        };
        const onCancel = () => finish(false);
        const onOk = () => finish(true);
        const onBackdrop = (e) => { if (e.target === modal) finish(false); };
        const onKeydown = (e) => {
            if (e.key === "Escape") finish(false);
        };
        cancelBtn?.addEventListener("click", onCancel);
        okBtn?.addEventListener("click", onOk);
        modal.addEventListener("click", onBackdrop);
        document.addEventListener("keydown", onKeydown);
        okBtn?.focus();
    });
}

// --- View Management ---
const showScreen = (name) => {
  debugLog("[View] Switching to:", name);
  ['home', 'processing', 'workbench', 'library'].forEach(s => {
    const el = $(`screen-${s}`);
    if (el) el.classList.toggle('hidden', s !== name);
  });
  $("btn-sidebar-lib")?.classList.toggle("active", name === "library");
  $("btn-sidebar-settings")?.classList.remove("active");
  if (name === 'home') loadLibrary();
  if (name === 'library') loadLibraryFull();
};

const toggleSettings = (show) => {
    const el = $("settings-modal");
    if (el) el.classList.toggle("hidden", !show);
    $("btn-sidebar-settings")?.classList.toggle("active", !!show);
};

// --- Data Layer ---
async function loadLibrary() {
  try {
    const data = await listAnalyses({ limit: 20 });
    libraryItems = data.items || [];
    libraryTotal = data.total || 0;
    
    const countEl = $("history-count");
    if (countEl) countEl.textContent = libraryTotal;
    
    const list = $("history-list");
    if (list) {
        list.innerHTML = "";
        libraryItems.slice(0, 15).forEach(item => {
            const div = document.createElement("div");
            div.className = "vs-history-item";
            const plat = platformLabel(item).slice(0, 2);
            div.innerHTML = `
              <div class="thumb">
                <div style="width:100%; height:100%; display:flex; align-items:center; justify-content:center; font-family:var(--font-mono); font-size:10px; color:var(--fg-disabled);">${plat}</div>
                ${!isDocumentItem(item) && item.duration ? `<span class="pill">${formatDuration(item.duration)}</span>` : ""}
              </div>
              <div style="flex:1; min-width:0;">
                <div class="ti">${escapeHtml(displayTitle(item))}</div>
                <div class="meta">${new Date(item.created_at).toLocaleDateString('zh-CN', {month:'numeric', day:'numeric'})}</div>
              </div>
            `;
            div.addEventListener("click", () => viewDetail(item.id));
            list.appendChild(div);
        });
    }

    const countLabel = $("recent-count-label");
    if (countLabel) countLabel.textContent = `共 ${libraryTotal} 条`;

    const grid = $("recent-grid");
    if (grid) {
        grid.innerHTML = "";
        if (libraryItems.length === 0) {
            grid.innerHTML = '<div style="grid-column: 1/-1; padding: 20px; color:var(--fg-muted); font-size:12px; border:1px dashed var(--line); border-radius:8px; text-align:center;">暂无历史记录</div>';
        } else {
            libraryItems.slice(0, 3).forEach(item => {
                const btn = document.createElement("button");
                btn.className = "vs-recent-card";
                const imageUrl = firstImage(item);
                btn.innerHTML = `
                  <div class="thumb">
                    ${imageUrl ? `<img src="${escapeHtml(imageUrl)}" style="width:100%; height:100%; object-fit:cover; opacity:0.8;" />` : `<div style="font-family:var(--font-mono); color:var(--fg-disabled); font-size:12px;">${escapeHtml(platformLabel(item))}</div>`}
                    <span class="pill">${escapeHtml(isDocumentItem(item) ? contentTypeLabel(item) : formatDuration(item.duration))}</span>
                  </div>
                  <div class="rt">${escapeHtml(displayTitle(item))}</div>
                  <div class="rm">${formatDate(item.created_at)} · ${escapeHtml(platformLabel(item))}</div>
                `;
                btn.addEventListener("click", () => viewDetail(item.id));
                grid.appendChild(btn);
            });
        }
    }
  } catch (e) { reportError("Library sync failed", e); }
}

// --- Analysis Workflow ---
function addLog(k, s) {
  const logBox = $("proc-log");
  if (!logBox) return;
  const div = document.createElement("div");
  const span = document.createElement("span");
  span.className = k;
  span.textContent = s;
  div.appendChild(span);
  logBox.appendChild(div);
  logBox.scrollTop = logBox.scrollHeight;
}

const STEPS = [
    { label: '拉取视频信息', detail: '正在识别平台并读取标题、作者和封面。' },
    { label: '下载字幕轨', detail: '正在获取字幕；没有字幕时会按配置尝试本地转写。' },
    { label: '分段与章节', detail: '正在整理时间线、章节和可跳转片段。' },
    { label: '生成总结', detail: '正在调用模型生成摘要、关键词和结构化结果。' },
    { label: '提取亮点', detail: '正在提取关键观点和可复用片段。' }
];

function beginProcessingRequest() {
  if (procAbortController) {
      procAbortController.abort();
  }
  procAbortController = new AbortController();
  procRunId += 1;
  return { runId: procRunId, signal: procAbortController.signal };
}

function isActiveProcessingRun(runId) {
  return runId === procRunId;
}

function resetProcessingUi(commandLabel) {
  showScreen('processing');
  const logBox = $("proc-log");
  if (logBox) logBox.innerHTML = "";
  addLog('pl', commandLabel);

  const doneBtn = $("proc-done-btn");
  if (doneBtn) {
      doneBtn.disabled = true;
      doneBtn.style.opacity = "0.55";
      doneBtn.onclick = null;
  }
  const btnText = $("proc-btn-text");
  if (btnText) btnText.textContent = "解析中…";
  const btnSpin = $("proc-btn-spinner");
  if (btnSpin) btnSpin.style.display = "";
  $("proc-copy-log-btn")?.classList.add("hidden");
  $("proc-retry-btn")?.classList.add("hidden");
  if ($("proc-footer-msg")) $("proc-footer-msg").textContent = STEPS[0].detail;
  if ($("proc-status-title")) $("proc-status-title").textContent = "解析中";
  if ($("proc-status-tag")) $("proc-status-tag").textContent = "RUNNING";
  if ($("proc-percent")) $("proc-percent").textContent = "0%";
  if ($("proc-steps-done")) $("proc-steps-done").textContent = "0";
  if ($("proc-tokens")) $("proc-tokens").textContent = "—";
  if ($("proc-title")) $("proc-title").textContent = "...";
  if ($("proc-platform-label")) $("proc-platform-label").textContent = "...";
  if ($("proc-source-label")) $("proc-source-label").textContent = "...";
  if ($("proc-duration-label")) $("proc-duration-label").textContent = "--:--";

  procStartTime = Date.now();
  if (procInterval) clearInterval(procInterval);
  procInterval = setInterval(() => {
    const elapsed = ((Date.now() - procStartTime) / 1000).toFixed(1);
    const el = $("proc-elapsed");
    if (el) el.textContent = elapsed;
  }, 100);

  renderSteps(0, 0);
  const pb = $("proc-progress-bar");
  if (pb) pb.style.width = "5%";
}

function finishProcessingUi(state, message, finalData, finalDuration) {
  clearInterval(procInterval);
  procAbortController = null;
  const doneBtn = $("proc-done-btn");
  const btnText = $("proc-btn-text");
  const btnSpin = $("proc-btn-spinner");
  if (btnSpin) btnSpin.style.display = "none";
  if (doneBtn) {
      doneBtn.disabled = false;
      doneBtn.style.opacity = "1";
  }
  if ($("proc-footer-msg")) $("proc-footer-msg").textContent = message;
  if ($("proc-status-title")) $("proc-status-title").textContent = state === "done" ? "解析完成" : state === "cancelled" ? "已取消" : "解析失败";
  if ($("proc-status-tag")) $("proc-status-tag").textContent = state === "done" ? "DONE" : state === "cancelled" ? "CANCELLED" : "ERROR";

  if (state === "done") {
      if (btnText) btnText.textContent = "查看结果";
      if (doneBtn) doneBtn.onclick = () => { renderWorkbench(finalData, finalDuration); showScreen('workbench'); };
      return;
  }

  $("proc-copy-log-btn")?.classList.remove("hidden");
  $("proc-retry-btn")?.classList.toggle("hidden", !lastParseAction);
  if (btnText) btnText.textContent = "返回首页";
  if (doneBtn) doneBtn.onclick = () => showScreen('home');
}

function renderSteps(activeIdx, doneCount) {
  const container = $("proc-stepper");
  if (!container) return;
  container.innerHTML = STEPS.map((st, i) => {
    const state = i < doneCount ? 'done' : (i === activeIdx ? 'active' : 'pending');
    return `
      <div class="vs-step ${state}">
        <span class="${state === 'active' ? 'vs-spin' : 'chk'}">
            ${state === 'done' ? '<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3.4" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5" /></svg>' : ''}
        </span>
        <div>
            <div class="lbl">${st.label}</div>
            <div class="dt">${i < doneCount ? '已完成' : (i === activeIdx ? '处理中...' : '等待中')}</div>
        </div>
        <span class="tm">${i < doneCount ? '✓' : ''}</span>
      </div>
    `;
  }).join("");
}

async function readStream(res, runId) {
    if (!res.body) {
        throw new Error("未收到有效的响应流");
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let finalData = null;
    let buffer = "";
    const pb = $("proc-progress-bar");

    try {
        while (true) {
            if (!isActiveProcessingRun(runId)) {
                const err = new Error("请求已被新的解析替换");
                err.name = "AbortError";
                throw err;
            }
            const { value, done } = await reader.read();
            if (done) break;
            
            buffer += decoder.decode(value, { stream: true });
            const lines = buffer.split("\n");
            buffer = lines.pop(); // Keep the last (potentially partial) line in the buffer
            
            for (const line of lines) {
                const trimmed = line.trim();
                if (!trimmed || !trimmed.startsWith("data: ")) continue;
                
                let data;
                try {
                    data = JSON.parse(trimmed.slice(6));
                } catch(e) {
                    debugWarn("[Stream] Failed to parse JSON line:", trimmed);
                    continue;
                }
                
                if (data.error) throw new Error(data.error);
                
                if (data.msg) {
                    addLog('ar', `→ ${data.msg}`);
                }
                
                if (typeof data.step === 'number') {
                    renderSteps(data.step, data.step);
                    if (pb) pb.style.width = `${(data.step + 1) * 20}%`;
                    const stepCount = $("proc-steps-done");
                    if (stepCount) stepCount.textContent = Math.min(data.step + 1, STEPS.length);
                    if ($("proc-percent")) $("proc-percent").textContent = `${Math.min((data.step + 1) * 20, 95)}%`;
                    if ($("proc-footer-msg")) $("proc-footer-msg").textContent = STEPS[data.step]?.detail || "正在处理解析结果。";
                    if ($("proc-status-title")) $("proc-status-title").textContent = STEPS[data.step]?.label || "解析中";
                    if ($("proc-status-tag")) $("proc-status-tag").textContent = `STEP ${Math.min(data.step + 1, STEPS.length)}/${STEPS.length}`;
                }

                if (data.video) {
                    if ($("proc-title")) $("proc-title").textContent = data.video.title;
                    if ($("proc-platform-label")) $("proc-platform-label").textContent = data.video.platform || "VIDEO";
                    if ($("proc-source-label")) $("proc-source-label").textContent = data.video.owner || data.video.source || data.video.id || "";
                    if ($("proc-duration-label")) $("proc-duration-label").textContent = formatDuration(data.video.duration);
                }

                if (data.done) {
                    finalData = data.payload;
                }
            }
        }
    } finally {
        reader.releaseLock();
    }
    return finalData;
}

async function startParse() {
  const input = $("home-url-input");
  const url = input ? input.value.trim() : "";
  if (!url) return notify("请输入 URL", "warning");

  lastParseAction = () => {
    const currentInput = $("home-url-input");
    if (currentInput) currentInput.value = url;
    startParse();
  };
  const procRequest = beginProcessingRequest();
  resetProcessingUi(`$ vidsight parse ${url}`);
  
  const payload = createAnalyzePayload(url);

  try {
    addLog('ar', '→ opening analysis stream...');
    const res = await fetchAnalysisStream(payload, procRequest.signal);

    const finalData = await readStream(res, procRequest.runId);
    if (!isActiveProcessingRun(procRequest.runId)) return;
    if (!finalData) throw new Error("未收到有效解析结果");

    const finalDuration = ((Date.now() - procStartTime) / 1000).toFixed(1);
    clearInterval(procInterval);
    
    addLog('ok', `✓ analysis complete in ${finalDuration}s`);
    renderSteps(-1, 5);
    const pb = $("proc-progress-bar");
    if (pb) pb.style.width = "100%";
    if ($("proc-percent")) $("proc-percent").textContent = "100%";
    finishProcessingUi("done", "解析完成，可以查看结果。", finalData, finalDuration);
  } catch (e) {
    if (!isActiveProcessingRun(procRequest.runId)) return;
    const aborted = e.name === "AbortError";
    addLog('err', `Error: ${e.message}`);
    notify(aborted ? "已取消解析" : "解析失败: " + e.message, aborted ? "warning" : "error");
    finishProcessingUi(aborted ? "cancelled" : "error", aborted ? "解析已取消，可返回首页或重试。" : "解析失败，日志已保留，可复制排查或重试。");
  }
}

async function handleFileUpload(file) {
    if (!file) return;

    lastParseAction = () => handleFileUpload(file);
    const procRequest = beginProcessingRequest();
    resetProcessingUi(`$ vidsight upload ${file.name}`);

    try {
        addLog('ar', '→ uploading and starting analysis...');
        const res = await uploadLocalAnalysis(file, procRequest.signal);

        const finalData = await readStream(res, procRequest.runId);
        if (!isActiveProcessingRun(procRequest.runId)) return;
        if (!finalData) throw new Error("未收到有效解析结果");

        const finalDuration = ((Date.now() - procStartTime) / 1000).toFixed(1);
        clearInterval(procInterval);
        
        addLog('ok', `✓ upload analysis complete in ${finalDuration}s`);
        renderSteps(-1, 5);
        const pb = $("proc-progress-bar");
        if (pb) pb.style.width = "100%";
        if ($("proc-percent")) $("proc-percent").textContent = "100%";
        finishProcessingUi("done", "解析完成，可以查看结果。", finalData, finalDuration);
    } catch (e) {
        if (!isActiveProcessingRun(procRequest.runId)) return;
        const aborted = e.name === "AbortError";
        addLog('err', `Error: ${e.message}`);
        notify(aborted ? "已取消解析" : "解析失败: " + e.message, aborted ? "warning" : "error");
        finishProcessingUi(aborted ? "cancelled" : "error", aborted ? "解析已取消，可返回首页或重试。" : "解析失败，日志已保留，可复制排查或重试。");
    }
}

// --- Video Player Controls ---
const seekTo = (seconds) => {
    const iframe = $("wb-player");
    const localVideo = $("local-video");

    debugLog("[Player] Seeking to:", seconds);

    // 优先处理本地播放器
    if (localVideo && localVideo.offsetParent !== null) {
        localVideo.currentTime = seconds;
        localVideo.play().catch(() => {});
        return;
    }

    if (!iframe || !iframe.src || iframe.src === "about:blank") return;

    // Bilibili Player API (via postMessage)
    if (iframe.src.includes("bilibili.com")) {
        iframe.contentWindow.postMessage({
            "type": "seek",
            "data": seconds
        }, "*");
    }
    // YouTube Player API
    else if (iframe.src.includes("youtube.com")) {
        iframe.contentWindow.postMessage(JSON.stringify({
            "event": "command",
            "func": "seekTo",
            "args": [seconds, true]
        }), "*");
    }
};

const parseTimestamp = (ts) => {
    if (!ts) return 0;
    const parts = ts.split(':').map(Number);
    if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
    if (parts.length === 2) return parts[0] * 60 + parts[1];
    return parts[0] || 0;
};

// --- Workbench Rendering ---
function switchWorkbenchTab(tabId) {
    const tabs = document.querySelectorAll("#workbench-tabs .vs-tab");
    tabs.forEach(t => t.classList.toggle("active", t.getAttribute("data-tab") === tabId));
    debugLog("[Workbench] Switch to tab:", tabId);
    
    const summaryCol = $("wb-summary-col");
    const readingCol = $("wb-reading-col");
    
    // Reset visibility
    if (summaryCol) summaryCol.style.display = 'none';
    if (readingCol) readingCol.style.display = 'none';

    switch(tabId) {
        case 'summary':
        case 'chapter':
        case 'thinking':
            if (summaryCol) summaryCol.style.display = 'block';
            if (tabId !== 'summary') {
                const target = tabId === 'chapter' ? 'wb-chapters-list' : 'wb-thoughts-list';
                const el = $(target);
                if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
            }
            break;
        case 'reading':
        case 'subs':
            if (readingCol) readingCol.style.display = 'block';
            break;
    }
}

function renderReadingMode(transcript) {
    const container = $("wb-reading-content");
    if (!container) return;

    const searchInput = $("reading-search-input");
    if (searchInput) searchInput.value = "";

    container.innerHTML = "";
    readingParagraphs = [];
    readingLines = [];
    activeLineEl = null;
    lastActiveLineIndex = -1;

    // Documents carry ordered blocks (text/heading/image) — render them in place
    // so images stay next to the text they belong with.
    const blocks = transcript.blocks || [];
    if (blocks.length > 0) {
        for (let i = 0; i < blocks.length; i++) {
            const b = blocks[i];
            if (!b || !b.type) continue;
            if (b.type === "image") {
                // Group consecutive images into one swipeable carousel (small-image
                // notes like 小红书 show a photo deck you flip left/right, not a stack).
                const srcs = [];
                while (i < blocks.length && blocks[i] && blocks[i].type === "image") {
                    if (blocks[i].src) srcs.push(blocks[i].src);
                    i++;
                }
                i--;
                if (srcs.length > 0) container.appendChild(createCarousel(srcs));
                continue;
            }
            let el;
            if (b.type === "heading") {
                const level = Math.min(Math.max(b.level || 2, 1), 4);
                el = document.createElement("h" + level);
                el.textContent = b.text;
                el.style.cssText = "font-weight:600; color:var(--fg); margin:20px 0 8px; line-height:1.4;";
            } else {
                el = document.createElement("p");
                el.textContent = b.text;
                el.style.cssText = "color:var(--fg-2); line-height:1.8; margin:0 0 14px;";
            }
            el.classList.add("vs-searchable-block");
            container.appendChild(el);
        }
        return;
    }

    const lines = transcript.lines || [];
    if (lines.length === 0) {
        container.innerHTML = '<div style="padding:40px; text-align:center; color:var(--fg-muted);">无转写数据</div>';
        return;
    }

    // Group lines into paragraphs (e.g., every 5 lines or by semantic gaps if available)
    const paragraphs = [];
    let currentPara = [];
    lines.forEach((line, i) => {
        currentPara.push(line);
        if (currentPara.length >= 5 || i === lines.length - 1) {
            paragraphs.push([...currentPara]);
            currentPara = [];
        }
    });

    paragraphs.forEach(para => {
        const div = document.createElement("div");
        div.className = "vs-paragraph";
        const startTime = para[0].start;
        const ts = formatDuration(Math.floor(startTime));
        
        // Each line becomes its own clickable span so the user can jump to any
        // sentence (finer than the paragraph anchor) and the currently-playing
        // line can be highlighted as playback advances.
        const lineHtml = para.map((l) => {
            const start = typeof l.start === "number" ? l.start : 0;
            return `<span class="rline" data-start="${start}" title="跳转到 ${formatDuration(Math.floor(start))}">${escapeHtml(l.text)}</span>`;
        }).join(" ");

        div.innerHTML = `
            <div class="time-anchor" data-time="${startTime}">
                <span class="material-symbols-outlined" style="font-size:14px;">play_circle</span>
                ${ts}
            </div>
            <div class="content">${lineHtml}</div>
        `;

        div.querySelector(".time-anchor").onclick = () => seekTo(startTime);
        div.querySelectorAll(".rline").forEach((span) => {
            const start = Number(span.dataset.start) || 0;
            span.onclick = () => seekTo(start);
            readingLines.push({ el: span, start });
        });
        container.appendChild(div);

        readingParagraphs.push({
            el: div,
            start: startTime
        });
    });
}

// Build a single-image-at-a-time carousel with left/right navigation, matching
// the native photo-deck feel of 小红书 / image-text notes.
function createCarousel(srcs) {
    const wrap = document.createElement("div");
    if (srcs.length === 1) {
        const img = document.createElement("img");
        img.src = srcs[0];
        img.loading = "lazy";
        // WeChat (mmbiz.qpic.cn) returns a tiny placeholder when a cross-origin
        // referer is sent; suppress it so the real image loads.
        img.referrerPolicy = "no-referrer";
        img.style.cssText = "max-width:100%; border-radius:8px; margin:14px 0; display:block;";
        wrap.appendChild(img);
        return wrap;
    }

    wrap.style.cssText = "position:relative; margin:14px 0; border-radius:8px; overflow:hidden; background:var(--bg-2, #1a1a1a);";

    const track = document.createElement("div");
    track.style.cssText = "display:flex; transition:transform .25s ease;";
    srcs.forEach(src => {
        const slide = document.createElement("div");
        slide.style.cssText = "flex:0 0 100%; display:flex; align-items:center; justify-content:center;";
        const img = document.createElement("img");
        img.src = src;
        img.loading = "lazy";
        img.referrerPolicy = "no-referrer";
        img.style.cssText = "max-width:100%; max-height:70vh; display:block; object-fit:contain;";
        slide.appendChild(img);
        track.appendChild(slide);
    });
    wrap.appendChild(track);

    let idx = 0;
    const counter = document.createElement("div");
    counter.style.cssText = "position:absolute; top:10px; right:12px; padding:2px 9px; border-radius:11px; background:rgba(0,0,0,.55); color:#fff; font-size:12px; pointer-events:none;";

    const dots = document.createElement("div");
    dots.style.cssText = "position:absolute; bottom:10px; left:0; right:0; display:flex; gap:6px; justify-content:center; pointer-events:none;";
    const dotEls = srcs.map(() => {
        const d = document.createElement("span");
        d.style.cssText = "width:6px; height:6px; border-radius:50%; background:rgba(255,255,255,.45); transition:background .2s;";
        dots.appendChild(d);
        return d;
    });

    function update() {
        track.style.transform = `translateX(-${idx * 100}%)`;
        counter.textContent = `${idx + 1} / ${srcs.length}`;
        dotEls.forEach((d, i) => d.style.background = i === idx ? "#fff" : "rgba(255,255,255,.45)");
    }

    function makeArrow(side) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.textContent = side === "prev" ? "‹" : "›";
        btn.style.cssText = `position:absolute; top:50%; ${side === "prev" ? "left" : "right"}:8px; transform:translateY(-50%); width:34px; height:34px; border:none; border-radius:50%; background:rgba(0,0,0,.45); color:#fff; font-size:22px; line-height:1; cursor:pointer; display:flex; align-items:center; justify-content:center;`;
        btn.onclick = () => {
            idx = (idx + (side === "prev" ? -1 : 1) + srcs.length) % srcs.length;
            update();
        };
        return btn;
    }

    wrap.appendChild(makeArrow("prev"));
    wrap.appendChild(makeArrow("next"));
    wrap.appendChild(counter);
    wrap.appendChild(dots);
    update();
    return wrap;
}

function renderWorkbench(data, procTime = "0.0") {
  const { video, summary, transcript, archive } = data;
  if (!video || !summary) {
      notify("数据加载异常", "error");
      return;
  }
  
  currentVideoId = video.bvid || video.id;
  resetChat(); // QA is scoped to the open record; clear prior conversation.

  // Documents (articles/notes) have no player or timeline — hide media chrome.
  const docMode = isDocument(video);
  const playerWrap = $("wb-player-wrap");
  if (playerWrap) playerWrap.style.display = docMode ? "none" : "block";
  if ($("wb-duration-wrap")) $("wb-duration-wrap").style.display = docMode ? "none" : "inline";
  if ($("wb-stat-duration-wrap")) $("wb-stat-duration-wrap").style.display = docMode ? "none" : "";
  if ($("wb-chap-label")) $("wb-chap-label").textContent = docMode ? "目录" : "章节";

  // Handle local archive if present
  let embedUrl = video.embed_url || "about:blank";
  const player = $("wb-player");
  const localPlayerContainer = $("wb-local-player-container") || createLocalPlayerContainer();

  if (docMode) {
      player.src = "about:blank";
      if (localPlayerContainer) localPlayerContainer.style.display = "none";
  } else if (archive && archive.files && archive.files.some(f => f.type === "video")) {
      const videoFile = archive.files.find(f => f.type === "video");
      debugLog("[Archive] Loading local video:", videoFile.path);
      player.style.display = "none";
      localPlayerContainer.style.display = "block";
      // Use escapeHtml for the path just in case
      const safePath = escapeHtml(videoFile.path);
      localPlayerContainer.innerHTML = `<video id="local-video" controls src="${safePath}" style="width:100%; height:100%; border-radius:8px; background:#000;"></video>`;
      const lv = $("local-video");
      lv.ontimeupdate = () => updateProgress(lv.currentTime);
  } else {
      player.style.display = "block";
      localPlayerContainer.style.display = "none";
      
      // 小红书 blocks iframe embedding (the page just renders an error), so never
      // use the iframe. With a direct mp4 we play it in a <video> tag; otherwise
      // (e.g. an old library record whose signed URL has expired) show a hint.
      if (video.platform === "xiaohongshu") {
          player.style.display = "none";
          localPlayerContainer.style.display = "block";
          if (video.media_url) {
              // Reset any leftover styles from the douyin/no-media_url branch
              // (flex layout, background, border) so they don't pollute the player.
              localPlayerContainer.style.cssText = "display:block; width:100%; height:100%;";
              const safeSrc = escapeHtml(video.media_url);
              localPlayerContainer.innerHTML = `<video id="local-video" controls src="${safeSrc}" style="width:100%; height:100%; border-radius:8px; background:#000;"></video>`;
              const lv = $("local-video");
              if (lv) lv.ontimeupdate = () => updateProgress(lv.currentTime);
          } else {
              localPlayerContainer.style.cssText = "display:flex; align-items:center; justify-content:center; flex-direction:column; background:var(--ink-2); border-radius:8px; border:1px solid var(--line); height:100%;";
              localPlayerContainer.innerHTML = `
                <span class="material-symbols-outlined mi-lg" style="color: var(--fg-muted); margin-bottom: 12px;">videocam_off</span>
                <div style="color: var(--fg-2); font-size: 13px; text-align: center; max-width: 80%;">
                    小红书视频链接已过期或不可直接播放。<br>
                    <span style="color: var(--fg-muted); font-size: 12px; margin-top: 6px; display: inline-block;">
                        请在左侧设置中开启 <strong>“本地归档”</strong> 后重新解析，即可在 Vidsight 内永久观看。
                    </span>
                </div>
              `;
          }
      } else if (video.platform === "douyin") {
          player.style.display = "none";
          localPlayerContainer.style.display = "flex";
          localPlayerContainer.style.alignItems = "center";
          localPlayerContainer.style.justifyContent = "center";
          localPlayerContainer.style.flexDirection = "column";
          localPlayerContainer.style.background = "var(--ink-2)";
          localPlayerContainer.style.borderRadius = "8px";
          localPlayerContainer.style.border = "1px solid var(--line)";
          localPlayerContainer.innerHTML = `
            <span class="material-symbols-outlined mi-lg" style="color: var(--fg-muted); margin-bottom: 12px;">videocam_off</span>
            <div style="color: var(--fg-2); font-size: 13px; text-align: center; max-width: 80%;">
                抖音已限制第三方网页直接播放。<br>
                <span style="color: var(--fg-muted); font-size: 12px; margin-top: 6px; display: inline-block;">
                    若需在 Vidsight 内直接观看此视频，请在左侧设置中开启 <strong>“本地归档”</strong>，然后重新解析。
                </span>
            </div>
          `;
      } else {
          // Ensure YouTube embed has API enabled
          if (embedUrl.includes("youtube.com") && !embedUrl.includes("enablejsapi=1")) {
              embedUrl += (embedUrl.includes("?") ? "&" : "?") + "enablejsapi=1";
          }
          player.src = embedUrl;
      }
  }

  // Render Images from Archive or Video object.
  // Documents show images inline in the reading view, so skip the flat gallery.
  if (!docMode && archive && archive.images && archive.images.length > 0) {
      renderImages(archive.images);
  } else if (!docMode && video.images && video.images.length > 0) {
      renderImages(video.images);
  } else {
      const imgCont = $("wb-images-container");
      if (imgCont) imgCont.style.display = "none";
  }

  if ($("wb-tab-chap-count")) $("wb-tab-chap-count").textContent = summary.chapter_outline ? summary.chapter_outline.length : 0;
  if ($("wb-author")) $("wb-author").textContent = video.owner || "作者";
  if ($("wb-author-handle")) $("wb-author-handle").textContent = `@${video.source || 'unknown'}`;
  if ($("wb-title")) $("wb-title").textContent = video.title || '未命名视频';
  if ($("wb-duration")) $("wb-duration").textContent = formatDuration(video.duration);

  // Render Summary view
  renderSummaryView(summary, video, procTime, transcript);

  // Render Reading view
  if (transcript) renderReadingMode(transcript);

  // Default to summary tab
  switchWorkbenchTab('summary');
  updateSyncStatusBadge(video);
}

function updateSyncStatusBadge(video) {
  const badge = $("wb-sync-status-badge");
  if (!badge) return;
  
  const status = video.sync_status;
  const error = video.sync_error;
  const platforms = video.sync_platforms;
  
  if (!status) {
    badge.style.display = "none";
    return;
  }
  
  badge.style.display = "inline-flex";
  badge.title = "";
  
  if (status === "syncing") {
    badge.style.background = "var(--accent-tint)";
    badge.style.color = "var(--accent-hi)";
    badge.style.border = "1px solid var(--accent-line)";
    badge.innerHTML = `<span class="vs-spin" style="border-top-color: currentColor; width: 10px; height: 10px;"></span>同步中...`;
  } else if (status === "success") {
    badge.style.background = "rgba(127, 184, 154, 0.12)";
    badge.style.color = "var(--ok)";
    badge.style.border = "1px solid rgba(127, 184, 154, 0.28)";
    const platLabels = platforms ? platforms.split(",").map(p => {
        if (p === "notion") return "Notion";
        if (p === "obsidian") return "Obsidian";
        if (p === "feishu") return "飞书";
        return p;
    }).join("/") : "笔记";
    badge.innerHTML = `<span class="material-symbols-outlined mi-sm">check_circle</span>已同步 ${platLabels}`;
  } else if (status === "failed") {
    badge.style.background = "rgba(219, 122, 106, 0.12)";
    badge.style.color = "var(--err)";
    badge.style.border = "1px solid rgba(219, 122, 106, 0.28)";
    badge.title = error || "未知错误";
    badge.innerHTML = `<span class="material-symbols-outlined mi-sm">error</span>同步失败 (悬停看详情)`;
  }
}

function createLocalPlayerContainer() {
    const player = $("wb-player");
    const container = document.createElement("div");
    container.id = "wb-local-player-container";
    container.style.cssText = "width:100%; height:100%; display:none;";
    player.parentNode.insertBefore(container, player);
    return container;
}

function renderImages(images) {
    const container = $("wb-images-container") || createImagesContainer();
    container.style.display = "flex";
    container.innerHTML = images.map(src => `<img src="${escapeHtml(src)}" class="vs-archive-img" />`).join("");
}

function createImagesContainer() {
    const col = $("wb-summary-col");
    const container = document.createElement("div");
    container.id = "wb-images-container";
    container.className = "vs-archive-images";
    col.insertBefore(container, col.firstChild);
    return container;
}

function renderSummaryView(summary, video, procTime, transcript) {
  const chapList = $("wb-chapters-list");
  if (chapList) {
    chapList.innerHTML = "";
    const chapters = summary.chapter_outline || [];
    const docMode = isDocument(video);
    if (chapters.length === 0) {
        chapList.innerHTML = `<div style="padding:10px; color:var(--fg-subtle); font-style:italic;">${docMode ? '无目录信息' : '无章节信息'}</div>`;
    } else {
        chapters.forEach((c, i) => {
            const div = document.createElement("div");
            div.className = "vs-chap";
            // Documents anchor by section number; timed media anchor by timestamp (clickable seek).
            const anchor = docMode ? String(i + 1).padStart(2, '0') : (c.timestamp || '00:00');
            div.innerHTML = `
                <span class="t">${anchor}</span>
                <div>
                    <div class="ti">${escapeHtml(c.title || (docMode ? "小节" : "章节"))}</div>
                    <div class="desc">${escapeHtml(c.summary || "")}</div>
                </div>
                <span class="dur">${docMode ? '' : '+'}</span>
            `;
            if (!docMode) {
                div.addEventListener("click", () => seekTo(parseTimestamp(c.timestamp)));
            } else {
                div.style.cursor = "default";
            }
            chapList.appendChild(div);
        });
    }
  }

  if ($("wb-parsed-at")) $("wb-parsed-at").textContent = formatDate(summary.created_at || new Date());
  if ($("wb-proc-time")) $("wb-proc-time").textContent = procTime;
  if ($("wb-tokens")) $("wb-tokens").textContent = transcript ? (transcript.line_count * 12).toLocaleString() : "--";
  
  if ($("wb-stat-duration")) $("wb-stat-duration").textContent = formatDuration(video.duration);
  if ($("wb-stat-chap")) $("wb-stat-chap").innerHTML = `${summary.chapter_outline ? summary.chapter_outline.length : 0}<span class="u">段</span>`;
  if ($("wb-stat-hl")) $("wb-stat-hl").innerHTML = `${summary.key_points ? summary.key_points.length : 0}<span class="u">条</span>`;

  if ($("wb-overview")) $("wb-overview").textContent = summary.overview || "无摘要内容";
  
  const hlList = $("wb-highlights-list");
  if (hlList) {
    hlList.innerHTML = "";
    const highlights = summary.key_points || [];
    if (highlights.length === 0) {
        hlList.innerHTML = '<div style="padding:10px; color:var(--fg-subtle); font-style:italic;">无亮点信息</div>';
    } else {
        highlights.forEach((p, i) => {
            const div = document.createElement("div");
            div.className = "vs-hl";
            const tsMatch = p.match(/^\[(\d{1,2}:\d{2}(?::\d{2})?)\]/);
            const ts = tsMatch ? tsMatch[1] : null;
            const content = ts ? p.replace(tsMatch[0], "").trim() : p;

            div.innerHTML = `
              <span class="idx">${ts || String(i+1).padStart(2, '0')}</span>
              <div class="body">${escapeHtml(content)}</div>
            `;
            if (ts) {
                div.style.cursor = 'pointer';
                div.addEventListener("click", () => seekTo(parseTimestamp(ts)));
            }
            hlList.appendChild(div);
        });
    }
  }
  if ($("wb-hl-count")) $("wb-hl-count").textContent = summary.key_points ? summary.key_points.length : 0;

  const tagsList = $("wb-tags-list");
  if (tagsList) {
    const keywords = summary.keywords || [];
    tagsList.innerHTML = keywords.length ? keywords.map(k => `<span class="vs-tag-inline"><span class="hash">#</span>${escapeHtml(k)}</span>`).join("") : "";
  }

  const thoughtList = $("wb-thoughts-list");
  if (thoughtList) {
    const thoughts = summary.action_items || summary.thoughts || [];
    thoughtList.innerHTML = thoughts.map(t => {
        if (typeof t === 'string') return `<div class="vs-hl" style="background:var(--ink-2); border-color:var(--line);"><span class="n" style="background:var(--accent-lo); color:white;">●</span><span class="txt">${escapeHtml(t)}</span></div>`;
        return `<div class="vs-qa"><div class="q">${escapeHtml(t.q || "")}</div><div class="a">${escapeHtml(t.a || "")}</div></div>`;
    }).join("");
  }
}

// --- Player Sync ---
window.addEventListener("message", (event) => {
    try {
        const data = typeof event.data === 'string' ? JSON.parse(event.data) : event.data;
        
        // Handle YouTube progress updates
        if (data.event === 'infoDelivery' && data.info && data.info.currentTime) {
            updateProgress(data.info.currentTime);
        }
        // Handle Bilibili progress updates
        else if (data.type === 'timeupdate' && typeof data.data === 'number') {
            updateProgress(data.data);
        }
    } catch(e) {}
});

function updateProgress(currentTime) {
    if (readingParagraphs.length === 0) return;

    let activeParaObj = null;
    for (let i = 0; i < readingParagraphs.length; i++) {
        if (currentTime >= readingParagraphs[i].start) {
            activeParaObj = readingParagraphs[i];
        } else {
            break;
        }
    }

    if (activeParaObj && !activeParaObj.el.classList.contains("active")) {
        readingParagraphs.forEach(p => p.el.classList.remove("active"));
        activeParaObj.el.classList.add("active");

        if (autoScrollEnabled) {
            const tabs = document.querySelectorAll("#workbench-tabs .vs-tab");
            const activeTab = Array.from(tabs).find(t => t.classList.contains("active"));
            const currentTabId = activeTab ? activeTab.getAttribute("data-tab") : '';

            if (currentTabId === 'reading' || currentTabId === 'subs') {
                activeParaObj.el.scrollIntoView({ behavior: 'smooth', block: 'center' });
            }
        }
    }

    // Highlight the exact line currently being spoken (finer than the paragraph).
    // Scan incrementally from the last position so the per-tick cost is amortized
    // O(1) for normal playback and bounded for seeks (forward or backward).
    if (readingLines.length > 0) {
        let idx = lastActiveLineIndex;
        while (idx + 1 < readingLines.length && currentTime >= readingLines[idx + 1].start) idx++;
        while (idx >= 0 && currentTime < readingLines[idx].start) idx--;
        lastActiveLineIndex = idx;

        const nextEl = idx >= 0 ? readingLines[idx].el : null;
        if (nextEl !== activeLineEl) {
            if (activeLineEl) activeLineEl.classList.remove("line-active");
            if (nextEl) nextEl.classList.add("line-active");
            activeLineEl = nextEl; // null when seeked before the first line: clears highlight
        }
    }
}


// --- Record QA (single-record context chat) ---
function resetChat() {
    chatHistory = [];
    const box = $("chat-messages");
    if (box) {
        box.innerHTML = `<div class="msg"><div class="av"><span class="material-symbols-outlined" style="font-size: 14px;">bolt</span></div><div class="bubble"><div class="who">VIDSIGHT · 刚刚</div><div class="txt">嗨！关于这条记录，你想深入了解什么？</div></div></div>`;
    }
}

function appendChatBubble(role, html) {
    const box = $("chat-messages");
    if (!box) return null;
    const msg = document.createElement("div");
    if (role === "user") {
        msg.className = "msg user";
        msg.innerHTML = `<div class="bubble"><div class="who">你</div><div class="txt">${html}</div></div>`;
    } else {
        msg.className = "msg";
        msg.innerHTML = `<div class="av"><span class="material-symbols-outlined" style="font-size: 14px;">bolt</span></div><div class="bubble"><div class="who">VIDSIGHT</div><div class="txt">${html}</div></div>`;
    }
    box.appendChild(msg);
    box.scrollTop = box.scrollHeight;
    return msg;
}

async function sendChatMessage() {
    if (chatBusy) return;
    const input = $("chat-input");
    const question = (input?.value || "").trim();
    if (!question) return;
    if (!currentVideoId) {
        appendChatBubble("assistant", "请先打开一条记录再开始提问。");
        return;
    }

    chatBusy = true;
    input.value = "";
    appendChatBubble("user", escapeHtml(question));
    const pending = appendChatBubble("assistant", '<span style="color:var(--fg-muted);">思考中…</span>');

    try {
        const { answer } = await askQuestion(currentVideoId, question, chatHistory);
        const text = (answer || "").trim() || "(模型未返回内容)";
        if (pending) pending.querySelector(".txt").innerHTML = escapeHtml(text).replace(/\n/g, "<br>");
        chatHistory.push({ role: "user", content: question });
        chatHistory.push({ role: "assistant", content: text });
    } catch (err) {
        reportError("[Chat] ask failed", err);
        if (pending) pending.querySelector(".txt").innerHTML = `<span style="color:var(--danger, #e5534b);">${escapeHtml(err.message || "问答失败")}</span>`;
    } finally {
        chatBusy = false;
        input?.focus();
    }
}

async function viewDetail(id) {
    if (isProofreading && id !== proofreadingVideoId) {
        notify("AI 字幕校对进行中，请稍候再切换", "info");
        return;
    }
    try {
        debugLog("[Data] Fetching detail for:", id);
        const data = await getAnalysisDetail(id);
        renderWorkbench(data);
        showScreen('workbench');
    } catch(e) {
        reportError("View detail failed:", e);
        notify("无法加载记录: " + e.message, "error");
    }
}

// --- Library Management ---
async function loadLibraryFull() {
    const q = $("lib-search-input").value;
    const platform = $("lib-filter-platform").value;
    const date = $("lib-filter-date").value;

    try {
        const data = await listAnalyses({
            q,
            source: platform,
            date_range: date,
            limit: 100,
        });
        renderLibraryGrid(data.items);
    } catch(e) {
        reportError("Load library full failed:", e);
        notify("无法加载内容库", "error");
    }
}

function renderLibraryGrid(items) {
    const grid = $("lib-grid");
    const empty = $("lib-empty");
    if (!grid) return;

    grid.innerHTML = "";
    if (!items || items.length === 0) {
        empty.classList.remove("hidden");
        return;
    }
    empty.classList.add("hidden");

    items.forEach(item => {
        if (!item) return;
        const card = document.createElement("div");
        card.className = "vs-recent-card lib-card";
        card.style.cursor = "pointer";
        card.style.position = "relative";

        const isSelected = selectedIds.has(item.id);
        const imageUrl = firstImage(item);
        const picUrl = imageUrl ? escapeHtml(imageUrl) : null;
        const sourceLabel = escapeHtml(platformLabel(item));
        const ownerLabel = escapeHtml(item.owner || platformLabel(item));
        const pillLabel = isDocumentItem(item) ? contentTypeLabel(item) : formatDuration(item.duration);

        card.innerHTML = `
            <div class="thumb">
                ${picUrl ? `<img class="lib-thumb-img" src="${picUrl}" alt="" loading="lazy" />` : `<div class="lib-thumb-placeholder">${sourceLabel}</div>`}
                <span class="pill">${escapeHtml(pillLabel)}</span>
                <div class="lib-checkbox-wrapper ${isBatchMode ? '' : 'hidden'}" style="position:absolute; top:8px; left:8px; z-index:10;">
                    <input type="checkbox" class="lib-item-check" data-id="${escapeHtml(item.id)}" ${isSelected ? 'checked' : ''} style="width:18px; height:18px; cursor:pointer;" />
                </div>
                <div class="lib-card-actions ${isBatchMode ? 'hidden' : ''}">
                    <button class="lib-action-btn" title="导出 Markdown" onclick="event.stopPropagation(); window.open('/api/analyses/${encodeURIComponent(item.id)}/export/markdown', '_blank')">
                        <span class="material-symbols-outlined" style="font-size:16px;">description</span>
                    </button>
                    <button class="lib-action-btn" title="导出字幕" onclick="event.stopPropagation(); window.open('/api/analyses/${encodeURIComponent(item.id)}/export/srt', '_blank')">
                        <span class="material-symbols-outlined" style="font-size:16px;">subtitles</span>
                    </button>
                    <button class="lib-action-btn" title="导出文本" onclick="event.stopPropagation(); window.open('/api/analyses/${encodeURIComponent(item.id)}/export/text', '_blank')">
                        <span class="material-symbols-outlined" style="font-size:16px;">article</span>
                    </button>
                </div>
            </div>
            <div class="rt">${escapeHtml(displayTitle(item))}</div>
            <div class="rm">${escapeHtml(formatDate(item.created_at))} · ${sourceLabel} · @${ownerLabel}</div>
        `;

        card.onclick = (e) => {
            if (isBatchMode || e.target.classList.contains('lib-item-check')) {
                toggleSelectItem(item.id);
                return;
            }
            viewDetail(item.id);
        };

        grid.appendChild(card);
    });
}

function toggleSelectItem(id) {
    if (selectedIds.has(id)) selectedIds.delete(id);
    else selectedIds.add(id);
    updateSelectedCount();
    updateBatchCheckboxes();
}

function updateBatchCheckboxes() {
    document.querySelectorAll(".lib-item-check").forEach(cb => {
        const id = cb.getAttribute("data-id");
        cb.checked = selectedIds.has(id);
    });
}

function updateSelectedCount() {
    const count = selectedIds.size;
    const countEl = $("lib-selected-count");
    if (countEl) countEl.textContent = count;

    const delBtn = $("btn-lib-batch-delete");
    if (delBtn) delBtn.classList.toggle("hidden", count === 0);
}

function toggleBatchMode() {
    isBatchMode = !isBatchMode;
    const btn = $("btn-lib-batch-toggle");
    if (btn) {
        btn.classList.toggle("primary", isBatchMode);
        btn.innerHTML = isBatchMode ? '<span class="material-symbols-outlined mi-sm">close</span> 取消选择' : '<span class="material-symbols-outlined mi-sm">checklist</span> 批量管理';
    }
    if (!isBatchMode) {
        selectedIds.clear();
        updateSelectedCount();
    }
    loadLibraryFull();
}

async function deleteSelected() {
    if (selectedIds.size === 0) return;
    const confirmed = await confirmDialog({
        title: "删除选中记录",
        message: `将永久删除选中的 ${selectedIds.size} 项分析记录，此操作不可撤销。`,
        okText: "删除"
    });
    if (!confirmed) return;
    
    try {
        await deleteAnalyses(Array.from(selectedIds));
        notify("删除成功", "success");
        selectedIds.clear();
        updateSelectedCount();
        loadLibraryFull();
        loadLibrary(); // Update sidebar too
    } catch(e) {
        reportError("Delete selected failed:", e);
        notify("删除失败: " + e.message, "error");
    }
}

async function clearAll() {
    const confirmed = await confirmDialog({
        title: "清空所有记录",
        message: "将永久删除所有分析结果，此操作不可撤销。",
        okText: "清空"
    });
    if (!confirmed) return;
    try {
        await clearAllAnalyses();
        notify("记录已清空", "success");
        loadLibraryFull();
        loadLibrary();
    } catch(e) {
        reportError("Clear all failed:", e);
        notify("操作失败: " + e.message, "error");
    }
}

async function copyToClipboard(text) {
    try {
        await navigator.clipboard.writeText(text);
        notify("已复制到剪贴板", "success");
    } catch (err) {
        reportError('Failed to copy: ', err);
        notify("复制失败，请手动选择文字复制", "error");
    }
}

// --- Init ---
let appInitialized = false;

function initApp() {
  if (appInitialized) return;
  appInitialized = true;

  debugLog("[App] Load Complete");
  loadLibrary();
  
  // Navigation
  if ($("btn-home-parse")) $("btn-home-parse").onclick = startParse;
  if ($("btn-sidebar-new")) $("btn-sidebar-new").onclick = () => showScreen('home');
  if ($("btn-sidebar-lib")) $("btn-sidebar-lib").onclick = () => showScreen('library');
  if ($("btn-brand-home")) $("btn-brand-home").onclick = () => showScreen('home');
  if ($("btn-wordmark-home")) $("btn-wordmark-home").onclick = () => showScreen('home');
  if ($("btn-proc-cancel")) $("btn-proc-cancel").onclick = () => {
      if (procAbortController) {
          addLog('ar', '→ cancelling analysis...');
          procAbortController.abort();
      } else {
          showScreen('home');
      }
  };
  if ($("proc-copy-log-btn")) $("proc-copy-log-btn").onclick = () => {
      const text = $("proc-log")?.textContent?.trim() || "";
      if (!text) return notify("暂无日志可复制", "warning");
      copyToClipboard(text);
  };
  if ($("proc-retry-btn")) $("proc-retry-btn").onclick = () => {
      if (lastParseAction) lastParseAction();
  };
  if ($("btn-chat-close")) $("btn-chat-close").onclick = () => $("chat-drawer").style.display = 'none';
  if ($("btn-chat-send")) $("btn-chat-send").onclick = sendChatMessage;
  if ($("chat-input")) $("chat-input").onkeydown = (e) => {
      // Enter sends; Shift+Enter inserts a newline.
      if (e.key === "Enter" && !e.shiftKey) {
          e.preventDefault();
          sendChatMessage();
      }
  };

  // Library Actions
  if ($("lib-search-input")) $("lib-search-input").oninput = debounce(loadLibraryFull, 300);
  if ($("lib-filter-platform")) $("lib-filter-platform").onchange = loadLibraryFull;
  if ($("lib-filter-date")) $("lib-filter-date").onchange = loadLibraryFull;
  if ($("btn-lib-batch-toggle")) $("btn-lib-batch-toggle").onclick = toggleBatchMode;
  if ($("btn-lib-batch-delete")) $("btn-lib-batch-delete").onclick = deleteSelected;
  if ($("btn-lib-clear-all")) $("btn-lib-clear-all").onclick = clearAll;

  // Workbench Actions
  if ($("btn-wb-copy")) $("btn-wb-copy").onclick = () => {
      const overview = $("wb-overview").textContent;
      copyToClipboard(overview);
  };

  if ($("btn-wb-chat")) $("btn-wb-chat").onclick = () => {
      const drawer = $("chat-drawer");
      if (drawer) drawer.style.display = 'flex';
      $("chat-input")?.focus();
  };

  if ($("btn-wb-more")) $("btn-wb-more").onclick = (e) => {
      e.stopPropagation();
      const menu = $("wb-more-menu");
      const isHidden = menu?.classList.contains("hidden");
      menu?.classList.toggle("hidden", !isHidden);
      $("btn-wb-more")?.setAttribute("aria-expanded", isHidden ? "true" : "false");
  };

  document.addEventListener("click", (e) => {
      if (!$("wb-action-menu")?.contains(e.target)) {
          $("wb-more-menu")?.classList.add("hidden");
          $("btn-wb-more")?.setAttribute("aria-expanded", "false");
      }
  });
  
  const wbExport = (format) => () => {
      $("wb-more-menu")?.classList.add("hidden");
      $("btn-wb-more")?.setAttribute("aria-expanded", "false");
      if (currentVideoId) window.open(`/api/analyses/${currentVideoId}/export/${format}`, '_blank');
  };
  if ($("btn-wb-export-md")) $("btn-wb-export-md").onclick = wbExport("markdown");
  if ($("btn-wb-export-srt")) $("btn-wb-export-srt").onclick = wbExport("srt");
  if ($("btn-wb-export-vtt")) $("btn-wb-export-vtt").onclick = wbExport("vtt");
  if ($("btn-wb-export-txt")) $("btn-wb-export-txt").onclick = wbExport("text");

  if ($("btn-wb-sync")) $("btn-wb-sync").onclick = async () => {
      if (!currentVideoId) return;
      const btn = $("btn-wb-sync");
      const origText = btn.innerHTML;
      btn.disabled = true;
      btn.innerHTML = `<span class="vs-spin" style="border-top-color: currentColor; width: 12px; height: 12px; margin-right: 4px;"></span>同步中...`;
      updateSyncStatusBadge({ sync_status: "syncing" });
      
      try {
          const config = getAnalysisConfig();
          const results = await syncAnalysis(currentVideoId, {
              notion_api_key: config.notion_api_key,
              notion_parent_id: config.notion_parent_id,
              obsidian_vault_path: config.obsidian_vault_path,
              feishu_app_id: config.feishu_app_id,
              feishu_app_secret: config.feishu_app_secret,
              feishu_folder_token: config.feishu_folder_token,
          });
          
          let successMsgs = [];
          const syncedPlats = [];
          if (results.notion) {
              successMsgs.push("Notion 同步成功");
              syncedPlats.push("notion");
          }
          if (results.obsidian) {
              successMsgs.push("Obsidian 同步成功");
              syncedPlats.push("obsidian");
          }
          if (results.feishu) {
              successMsgs.push("飞书同步成功");
              syncedPlats.push("feishu");
          }
          
          updateSyncStatusBadge({
              sync_status: results.errors ? "failed" : "success",
              sync_error: results.errors || null,
              sync_platforms: syncedPlats.join(",") || null
          });
          
          if (results.errors) {
              notify(`部分同步失败: ${results.errors}`, "error");
          } else if (successMsgs.length > 0) {
              notify(successMsgs.join(" / "), "success");
          } else {
              notify("同步完成，但未检测到有效的配置", "info");
          }
      } catch (err) {
          updateSyncStatusBadge({ sync_status: "failed", sync_error: err.message });
          notify(`同步失败: ${err.message}`, "error");
      } finally {
          btn.disabled = false;
          btn.innerHTML = origText;
      }
  };

  const toggleRewriteModal = (show) => {
      const modal = $("rewrite-modal");
      if (modal) {
          modal.classList.toggle("hidden", !show);
          modal.style.display = show ? 'flex' : 'none';
      }
  };
  if ($("btn-wb-rewrite-menu")) $("btn-wb-rewrite-menu").onclick = () => {
      $("wb-more-menu")?.classList.add("hidden");
      toggleRewriteModal(true);
  };
  if ($("btn-rewrite-close")) $("btn-rewrite-close").onclick = () => toggleRewriteModal(false);
  
  if ($("btn-rewrite-submit")) $("btn-rewrite-submit").onclick = async () => {
      if (!currentVideoId) return;
      const style = $("rewrite_style").value;
      const customPrompt = $("rewrite_custom_prompt").value;
      
      const btn = $("btn-rewrite-submit");
      const spinner = $("rewrite-spinner");
      btn.disabled = true;
      spinner?.classList.remove("hidden");
      
      try {
          const res = await rewriteSummary(currentVideoId, { style, custom_prompt: customPrompt });
          if (res.status === "ok") {
              notify("改写成功", "success");
              toggleRewriteModal(false);
              viewDetail(currentVideoId);
          } else {
              notify("改写失败", "error");
          }
      } catch (err) {
          notify(`改写错误: ${err.message}`, "error");
      } finally {
          btn.disabled = false;
          spinner?.classList.add("hidden");
      }
  };

  if ($("btn-wb-proofread")) $("btn-wb-proofread").onclick = async () => {
      if (!currentVideoId || isProofreading) return;
      $("wb-more-menu")?.classList.add("hidden");

      const ok = await confirmDialog({
          title: "AI 字幕校对",
          message: "确定开始 AI 字幕校对吗？这会使用大模型对当前识别的字幕做纠错和润色，可能需要 10-30 秒时间。",
          okText: "开始校对",
          danger: false,
      });
      if (!ok) return;

      isProofreading = true;
      proofreadingVideoId = currentVideoId;
      const btn = $("btn-wb-proofread");
      if (btn) btn.disabled = true;

      notify("正在进行 AI 字幕校对，请稍候...", "info");

      // Fixed to the viewport (not scoped to wb-reading-col) so it stays visible
      // regardless of which workbench tab is active when the operation starts.
      const overlay = document.createElement("div");
      overlay.id = "proofread-loading-overlay";
      overlay.style.cssText = "position:fixed; top:0; left:0; right:0; bottom:0; background:rgba(11, 13, 17, 0.85); -webkit-backdrop-filter:blur(4px); backdrop-filter:blur(4px); display:flex; align-items:center; justify-content:center; flex-direction:column; gap:16px; z-index:9999;";
      overlay.innerHTML = `
          <span class="vs-spin" style="width: 32px; height: 32px; border-width: 3px;"></span>
          <span style="font-size: 14px; font-weight: 600; color: var(--fg);">AI 正在智能校对字幕...</span>
          <span class="vs-mono" style="font-size: 11px; color: var(--fg-muted);">这大约需要 10-30 秒，完成后将自动刷新页面</span>
      `;
      document.body.appendChild(overlay);

      try {
          const res = await proofreadSubtitles(currentVideoId);
          if (res.status === "ok") {
              notify("字幕校对完成", "success");
              await viewDetail(currentVideoId);
          } else {
              notify("字幕校对失败", "error");
          }
      } catch (err) {
          notify(`字幕校对错误: ${err.message}`, "error");
      } finally {
          overlay.remove();
          isProofreading = false;
          proofreadingVideoId = null;
          if (btn) btn.disabled = false;
      }
  };

  // Settings Modal
  if ($("btn-sidebar-settings")) $("btn-sidebar-settings").onclick = () => toggleSettings(true);
  if ($("btn-settings-close")) $("btn-settings-close").onclick = () => toggleSettings(false);
  if ($("btn-settings-save")) $("btn-settings-save").onclick = () => {
      CONFIG_KEYS.forEach(k => {
          const el = $(k);
          if (el) localStorage.setItem(k, el.type === 'checkbox' ? el.checked : el.value);
      });
      toggleSettings(false);
      notify("配置已保存", "success");
  };

  // Source Chips
  document.querySelectorAll(".vs-srcchip").forEach(chip => {
    chip.onclick = () => {
        const url = chip.getAttribute("data-url");
        if ($("home-url-input")) $("home-url-input").value = url;
    };
  });

  // Workbench Tabs
  document.querySelectorAll("#workbench-tabs .vs-tab").forEach(tab => {
    tab.onclick = () => switchWorkbenchTab(tab.getAttribute("data-tab"));
  });

  // Settings Sync on load
  CONFIG_KEYS.forEach(k => {
    const el = $(k);
    if (el) {
        if (el.type === 'checkbox') {
            if (k === 'allow_archive' || k === 'sync_on_complete') {
                el.checked = localStorage.getItem(k) === 'true';
            } else {
                el.checked = localStorage.getItem(k) !== 'false';
            }
        }
        else el.value = localStorage.getItem(k) || el.value;
    }
  });

  const urlInput = $("home-url-input");
  if (urlInput) {
    urlInput.onfocus = () => $("home-url-box").classList.add("focus");
    urlInput.onblur = () => $("home-url-box").classList.remove("focus");
    urlInput.onkeydown = (e) => { if(e.key === 'Enter') startParse(); };
  }

  const chkAutoScroll = $("chk-auto-scroll");
  if (chkAutoScroll) {
      chkAutoScroll.onchange = () => { autoScrollEnabled = chkAutoScroll.checked; };
  }

  const readingSearchInput = $("reading-search-input");
  if (readingSearchInput) {
      const applySearchState = (el, textEl, query) => {
          el.classList.remove("vs-search-match", "vs-search-dim");
          if (!query || !textEl) return;
          const matches = textEl.textContent.toLowerCase().includes(query);
          el.classList.add(matches ? "vs-search-match" : "vs-search-dim");
      };

      readingSearchInput.oninput = debounce(() => {
          const query = readingSearchInput.value.trim().toLowerCase();
          // readingParagraphs is already cached by renderReadingMode, so the
          // per-line-transcript case avoids a fresh DOM query on every keystroke.
          readingParagraphs.forEach(({ el }) => applySearchState(el, el.querySelector(".content"), query));
          document.querySelectorAll("#wb-reading-content .vs-searchable-block").forEach(el => applySearchState(el, el, query));
      }, 150);
  }

  // Drag & Drop / Upload
  const dropZone = $("home-drop-zone");
  const fileInput = $("local-file-input");
  
  if (dropZone && fileInput) {
      dropZone.onclick = () => fileInput.click();
      
      dropZone.ondragover = (e) => {
          e.preventDefault();
          dropZone.classList.add("hover");
      };
      dropZone.ondragleave = () => dropZone.classList.remove("hover");
      dropZone.ondrop = (e) => {
          e.preventDefault();
          dropZone.classList.remove("hover");
          if (e.dataTransfer.files.length) handleFileUpload(e.dataTransfer.files[0]);
      };
      
      fileInput.onchange = () => {
          if (fileInput.files.length) handleFileUpload(fileInput.files[0]);
      };
  }

  showScreen('home');
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initApp, { once: true });
} else {
  initApp();
}

// Global exports
window.viewDetail = viewDetail;
window.showScreen = showScreen;
window.startParse = startParse;
