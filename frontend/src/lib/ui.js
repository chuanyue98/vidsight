import { escapeHtml } from "./content.js";
import { debugLog, reportError } from "./debug.js";

const $ = (id) => document.getElementById(id);

export function notify(msg, type = "info") {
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

// 封面真·懒加载指令：浏览器原生 loading="lazy" 的预取阈值很宽（视口下方
// 1~3 屏就提前下载），一屏几十张的列表仍会一次性拉起大量封面，让列表
// 体感像“等图片一起出来”。这里用 IntersectionObserver 在图片真正接近
// 视口时才设置 src：列表数据先秒出（缩略位是占位背景），图片滚到才加载。
// 同时附加 decoding/fetchpriority 提示，避免解码阻塞主线程、降低图片与
// 主任务的竞争。jsdom / 无 IO 环境回退为立即设置 src（与 SettingsPanel
// 的既有约定一致），保证测试与老浏览器兼容。
let sharedLazyIO = null;
const lazyCallbacks = new WeakMap();

function getSharedLazyObserver() {
    if (!sharedLazyIO && typeof IntersectionObserver !== "undefined") {
        sharedLazyIO = new IntersectionObserver(
            (entries) => {
                for (const entry of entries) {
                    if (entry.isIntersecting) {
                        const el = entry.target;
                        const src = lazyCallbacks.get(el);
                        if (src) el.setAttribute("src", src);
                        sharedLazyIO.unobserve(el);
                        lazyCallbacks.delete(el);
                    }
                }
            },
            { rootMargin: "200px 0px" },
        );
    }
    return sharedLazyIO;
}

export const vLazyImg = {
    mounted(el, binding) {
        el.setAttribute("loading", "lazy");
        el.setAttribute("decoding", "async");
        el.setAttribute("fetchpriority", "low");
        const src = binding.value;
        const io = getSharedLazyObserver();
        if (!io) {
            if (src) el.setAttribute("src", src);
            return;
        }
        el._lazySrc = src;
        if (src) {
            lazyCallbacks.set(el, src);
            io.observe(el);
        }
    },
    updated(el, binding) {
        if (binding.value === el._lazySrc) return;
        el._lazySrc = binding.value;
        const io = getSharedLazyObserver();
        if (!io) {
            if (binding.value) el.setAttribute("src", binding.value);
            else el.removeAttribute("src");
            return;
        }
        if (lazyCallbacks.has(el)) {
            if (binding.value) {
                lazyCallbacks.set(el, binding.value);
            } else {
                io.unobserve(el);
                lazyCallbacks.delete(el);
            }
        } else if (binding.value && !el.getAttribute("src")) {
            lazyCallbacks.set(el, binding.value);
            io.observe(el);
        } else if (el.getAttribute("src")) {
            if (binding.value) el.setAttribute("src", binding.value);
            else el.removeAttribute("src");
        }
    },
    unmounted(el) {
        if (sharedLazyIO) sharedLazyIO.unobserve(el);
        lazyCallbacks.delete(el);
    },
};

// 图片/封面加载失败时的轻提示。同一时间窗口（600ms）内的多次失败会合并成
// 一条带计数的 toast——一屏多张裂图时只弹一条，而不是几十条刷屏。
// 单条失败时可用 message 定制文案（如归档图片是“已隐藏”而非“占位图”）。
let imgFailCount = 0;
let imgFailTimer = null;

export function notifyImageLoadFailed(message) {
    imgFailCount += 1;
    // 尾沿去抖：每次失败都重置窗口，同一批（含懒加载陆续到达的）失败
    // 最终合并成一条计数 toast，避免慢速到达的失败被拆成多条。
    if (imgFailTimer) clearTimeout(imgFailTimer);
    imgFailTimer = setTimeout(() => {
        imgFailTimer = null;
        const n = imgFailCount;
        imgFailCount = 0;
        notify(
            n > 1 ? `${n} 张图片加载失败` : (message || "封面加载失败，已显示占位图"),
            "warning"
        );
    }, 600);
}

let currentDialogPromise = null;
const dialogInertNodes = new Set();
function setInertExcept(except, on) {
    if (!on) {
        for (const node of dialogInertNodes) node.removeAttribute("inert");
        dialogInertNodes.clear();
        return;
    }
    for (let current = except; current && current !== document.body; current = current.parentElement) {
        const parent = current.parentElement;
        if (!parent) break;
        for (const node of parent.children) {
            if (node === current || ["SCRIPT", "STYLE", "LINK"].includes(node.tagName)) continue;
            if (!node.hasAttribute("inert")) {
                node.setAttribute("inert", "");
                dialogInertNodes.add(node);
            }
        }
    }
}
export function confirmDialog({ title = "确认操作", message = "此操作不可撤销。", okText = "确认", danger = true } = {}) {
    const modal = $("confirm-modal");
    if (!modal) return Promise.resolve(false);
    if (currentDialogPromise) return currentDialogPromise;
    const titleEl = $("confirm-title");
    const msgEl = $("confirm-message");
    const cancelBtn = $("confirm-cancel");
    const okBtn = $("confirm-ok");
    if (titleEl) titleEl.textContent = title;
    if (msgEl) msgEl.textContent = message;
    if (okBtn) { okBtn.textContent = okText; okBtn.classList.toggle("danger", danger); }
    const prevFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    modal.classList.remove("hidden");
    setInertExcept(modal, true);
    const promise = new Promise(resolve => {
        const finish = (value) => {
            modal.classList.add("hidden");
            setInertExcept(modal, false);
            cancelBtn?.removeEventListener("click", onCancel);
            okBtn?.removeEventListener("click", onOk);
            modal.removeEventListener("click", onBackdrop);
            document.removeEventListener("keydown", onKeydown, true);
            if (currentDialogPromise === promise) currentDialogPromise = null;
            if (prevFocus && document.contains(prevFocus)) prevFocus.focus();
            resolve(value);
        };
        const onCancel = () => finish(false);
        const onOk = () => finish(true);
        const onBackdrop = (e) => { if (e.target === modal) finish(false); };
        const onKeydown = (e) => {
            if (e.key === "Escape") {
                e.preventDefault();
                e.stopImmediatePropagation();
                finish(false);
                return;
            }
        };
        cancelBtn?.addEventListener("click", onCancel);
        okBtn?.addEventListener("click", onOk);
        modal.addEventListener("click", onBackdrop);
        document.addEventListener("keydown", onKeydown, true);
        cancelBtn?.focus();
    });
    currentDialogPromise = promise;
    return promise;
}

// P1-6: self-hosted input dialog to replace native prompt()
export function promptDialog({ title = "请输入", message = "", placeholder = "", defaultValue = "", okText = "确认" } = {}) {
    if (currentDialogPromise) return currentDialogPromise;
    const modal = document.createElement("div");
    modal.className = "vs-confirm";
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");
    modal.setAttribute("aria-labelledby", "prompt-title");
    modal.innerHTML = `
      <div class="vs-confirm-card">
        <div class="vs-confirm-icon"><span class="material-symbols-outlined">edit</span></div>
        <div class="vs-confirm-body">
          <h2 id="prompt-title">${escapeHtml(title)}</h2>
          ${message ? `<p>${escapeHtml(message)}</p>` : ""}
          <input id="prompt-input" type="text" class="vs-url" style="width:100%;padding:8px 12px;margin-top:8px;" placeholder="${escapeHtml(placeholder)}" />
          <div class="vs-confirm-actions">
            <button id="prompt-cancel" class="vs-btn" type="button">取消</button>
            <button id="prompt-ok" class="vs-btn primary" type="button">${escapeHtml(okText)}</button>
          </div>
        </div>
      </div>
    `;
    document.body.appendChild(modal);
    setInertExcept(modal, true);
    const inputEl = modal.querySelector("#prompt-input");
    const cancelBtn = modal.querySelector("#prompt-cancel");
    const okBtn = modal.querySelector("#prompt-ok");
    if (defaultValue) inputEl.value = defaultValue;
    let resolved = false;
    const promise = new Promise((resolve) => {
        const finish = (value) => {
            if (resolved) return;
            resolved = true;
            modal.remove();
            setInertExcept(modal, false);
            document.removeEventListener("keydown", onKeydown, true);
            if (currentDialogPromise === promise) currentDialogPromise = null;
            resolve(value);
        };
        const onCancel = () => finish(null);
        const onOk = () => { const v = (inputEl.value || "").trim(); finish(v || null); };
        const onKeydown = (e) => {
            if (e.key === "Escape") { finish(null); return; }
            if (e.key === "Enter" && document.activeElement === inputEl) { onOk(); }
        };
        cancelBtn.addEventListener("click", onCancel);
        okBtn.addEventListener("click", onOk);
        modal.addEventListener("click", (e) => { if (e.target === modal) finish(null); });
        document.addEventListener("keydown", onKeydown, true);
        inputEl.focus();
        inputEl.select();
    });
    currentDialogPromise = promise;
    return promise;
}

function fallbackCopy(text) {
    const textarea = document.createElement("textarea");
    textarea.value = text;
    textarea.style.position = "fixed";
    textarea.style.opacity = "0";
    document.body.appendChild(textarea);
    textarea.focus();
    textarea.select();
    try {
        const ok = document.execCommand("copy");
        if (!ok) throw new Error("execCommand copy returned false");
    } finally {
        document.body.removeChild(textarea);
    }
}

// Allow only http(s) URLs to be opened in a new tab. Without this guard,
// a tampered record could pass `javascript:` or `data:` URLs through openUrl,
// which window.open happily executes in the new browsing context (XSS).
export function openUrl(url) {
    if (!url) return;
    try {
        const u = new URL(url, window.location.href);
        if (u.protocol !== "http:" && u.protocol !== "https:") return;
    } catch {
        return;
    }
    // noopener/noreferrer prevents the opened page from reaching back into
    // VidSight via window.opener (reverse tabnabbing).
    const w = window.open(url, "_blank", "noopener,noreferrer");
    if (w) w.opener = null;
}

export async function copyToClipboard(text) {
    try {
        if (navigator.clipboard?.writeText) {
            await navigator.clipboard.writeText(text);
        } else {
            fallbackCopy(text);
        }
        notify("已复制到剪贴板", "success");
    } catch (err) {
        reportError('Failed to copy: ', err);
        notify("复制失败，请手动选择文字复制", "error");
    }
}
