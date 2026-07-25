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

let currentDialogPromise = null;
function setInertExcept(except, on) {
    for (const node of Array.from(document.body.children)) {
        if (node === except) continue;
        const tag = (node.tagName || "").toLowerCase();
        if (tag === "script" || tag === "style" || tag === "link") continue;
        if (on) { if (!node.hasAttribute("inert")) node.setAttribute("inert", ""); }
        else { node.removeAttribute("inert"); }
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
    modal.classList.remove("hidden");
    setInertExcept(modal, true);    const promise = new Promise(resolve => {
        const finish = (value) => {
            modal.classList.add("hidden");
            setInertExcept(modal, false);
            cancelBtn?.removeEventListener("click", onCancel);
            okBtn?.removeEventListener("click", onOk);
            modal.removeEventListener("click", onBackdrop);
            document.removeEventListener("keydown", onKeydown, true);
            if (currentDialogPromise === promise) currentDialogPromise = null;
            resolve(value);
        };
        const onCancel = () => finish(false);
        const onOk = () => finish(true);
        const onBackdrop = (e) => { if (e.target === modal) finish(false); };
        const onKeydown = (e) => {
            if (e.key === "Escape") { finish(false); return; }
            if (e.key === "Enter" || e.key === " ") { e.preventDefault(); e.stopPropagation(); }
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
