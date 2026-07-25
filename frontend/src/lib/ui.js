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
