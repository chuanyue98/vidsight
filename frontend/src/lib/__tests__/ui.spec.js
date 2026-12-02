import { describe, it, expect, beforeEach, vi } from "vitest";
import { notify, confirmDialog, copyToClipboard, notifyImageLoadFailed } from "../ui.js";

function mountConfirmModalDom() {
  document.body.innerHTML = `
    <div id="toast-root"></div>
    <div id="confirm-modal" class="hidden">
      <h2 id="confirm-title"></h2>
      <p id="confirm-message"></p>
      <button id="confirm-cancel"></button>
      <button id="confirm-ok"></button>
    </div>
  `;
}

describe("notify", () => {
  beforeEach(() => mountConfirmModalDom());

  it("appends a toast with the message text", () => {
    notify("hello world", "success");
    const toast = document.querySelector("#toast-root .vs-toast");
    expect(toast).not.toBeNull();
    expect(toast.textContent).toContain("hello world");
    expect(toast.className).toContain("success");
  });

  it("does nothing when toast-root is missing", () => {
    document.body.innerHTML = "";
    expect(() => notify("msg")).not.toThrow();
    expect(document.querySelector(".vs-toast")).toBeNull();
  });

  it("uses warning icon for warning type", () => {
    notify("caution", "warning");
    const toast = document.querySelector("#toast-root .vs-toast");
    expect(toast.className).toContain("warning");
    expect(toast.innerHTML).toContain("warning");
  });

  it("uses info icon for unknown type", () => {
    notify("generic");
    const toast = document.querySelector("#toast-root .vs-toast");
    expect(toast.innerHTML).toContain("info");
  });

  it("uses error icon and longer timeout for error type", () => {
    vi.useFakeTimers();
    notify("error!", "error");
    const toast = document.querySelector("#toast-root .vs-toast");
    expect(toast.className).toContain("error");
    expect(toast.innerHTML).toContain("error");
    vi.useRealTimers();
  });
});

describe("notifyImageLoadFailed", () => {
  beforeEach(() => mountConfirmModalDom());

  it("shows a warning toast with the default message for a single failure", () => {
    vi.useFakeTimers();
    notifyImageLoadFailed();
    vi.advanceTimersByTime(600);
    const toast = document.querySelector("#toast-root .vs-toast");
    expect(toast).not.toBeNull();
    expect(toast.className).toContain("warning");
    expect(toast.textContent).toContain("封面加载失败，已显示占位图");
    vi.useRealTimers();
  });

  it("coalesces a burst of failures into a single counted toast", () => {
    vi.useFakeTimers();
    notifyImageLoadFailed();
    notifyImageLoadFailed();
    notifyImageLoadFailed();
    vi.advanceTimersByTime(600);
    const toasts = document.querySelectorAll("#toast-root .vs-toast");
    expect(toasts).toHaveLength(1);
    expect(toasts[0].textContent).toContain("3 张图片加载失败");
    vi.useRealTimers();
  });

  it("shows a custom message for a single failure", () => {
    vi.useFakeTimers();
    notifyImageLoadFailed("部分图片加载失败，已隐藏");
    vi.advanceTimersByTime(600);
    const toast = document.querySelector("#toast-root .vs-toast");
    expect(toast.textContent).toContain("部分图片加载失败，已隐藏");
    vi.useRealTimers();
  });

  it("keeps merging failures arriving within the window (trailing-edge)", () => {
    vi.useFakeTimers();
    notifyImageLoadFailed();
    vi.advanceTimersByTime(500);
    notifyImageLoadFailed();
    vi.advanceTimersByTime(500);
    notifyImageLoadFailed();
    vi.advanceTimersByTime(600);
    const toasts = document.querySelectorAll("#toast-root .vs-toast");
    expect(toasts).toHaveLength(1);
    expect(toasts[0].textContent).toContain("3 张图片加载失败");
    vi.useRealTimers();
  });

  it("resets the burst counter after the window closes", () => {
    vi.useFakeTimers();
    notifyImageLoadFailed();
    notifyImageLoadFailed();
    vi.advanceTimersByTime(600);
    notifyImageLoadFailed();
    vi.advanceTimersByTime(600);
    const toasts = document.querySelectorAll("#toast-root .vs-toast");
    expect(toasts).toHaveLength(2);
    expect(toasts[1].textContent).toContain("封面加载失败，已显示占位图");
    vi.useRealTimers();
  });
});

describe("confirmDialog", () => {
  beforeEach(() => mountConfirmModalDom());

  it("resolves true when OK is clicked", async () => {
    const promise = confirmDialog({ title: "t", message: "m", okText: "go" });
    expect(document.getElementById("confirm-modal").classList.contains("hidden")).toBe(false);
    document.getElementById("confirm-ok").click();
    await expect(promise).resolves.toBe(true);
    expect(document.getElementById("confirm-modal").classList.contains("hidden")).toBe(true);
  });

  it("resolves false when Cancel is clicked", async () => {
    const promise = confirmDialog({});
    document.getElementById("confirm-cancel").click();
    await expect(promise).resolves.toBe(false);
  });

  it("focuses the Cancel button by default, not the destructive OK button", async () => {
    const promise = confirmDialog({ title: "t", message: "m", okText: "清空" });
    expect(document.activeElement).toBe(document.getElementById("confirm-cancel"));
    document.getElementById("confirm-cancel").click();
    await promise;
  });

  it("cancels a second confirmation without sharing the first approval", async () => {
    const first = confirmDialog({ title: "t", message: "m" });
    const second = confirmDialog({ title: "t2", message: "m2" });
    await expect(second).resolves.toBe(false);
    document.getElementById("confirm-ok").click();
    await expect(first).resolves.toBe(true);
  });

  it("resolves false when no modal element exists", async () => {
    document.body.innerHTML = '<div id="toast-root"></div>';
    await expect(confirmDialog()).resolves.toBe(false);
  });

  it("resolves false when clicking the backdrop", async () => {
    const promise = confirmDialog({});
    document.getElementById("confirm-modal").click();
    await expect(promise).resolves.toBe(false);
  });

  it("resolves false when pressing Escape", async () => {
    const promise = confirmDialog({});
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    await expect(promise).resolves.toBe(false);
  });
});

describe("copyToClipboard", () => {
  beforeEach(() => {
    mountConfirmModalDom();
    Object.assign(navigator, { clipboard: { writeText: vi.fn(() => Promise.resolve()) } });
  });

  it("writes text to clipboard and notifies success", async () => {
    await copyToClipboard("hello");
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith("hello");
    const toast = document.querySelector("#toast-root .vs-toast.success");
    expect(toast).not.toBeNull();
  });

  it("notifies error when clipboard write rejects", async () => {
    navigator.clipboard.writeText = vi.fn(() => Promise.reject(new Error("denied")));
    await copyToClipboard("hello");
    const toast = document.querySelector("#toast-root .vs-toast.error");
    expect(toast).not.toBeNull();
  });

  it("falls back to execCommand when navigator.clipboard is unavailable", async () => {
    Object.assign(navigator, { clipboard: undefined });
    document.execCommand = vi.fn(() => true);
    await copyToClipboard("hello");
    expect(document.execCommand).toHaveBeenCalledWith("copy");
    const toast = document.querySelector("#toast-root .vs-toast.success");
    expect(toast).not.toBeNull();
  });

  it("notifies error when execCommand fails", async () => {
    Object.assign(navigator, { clipboard: undefined });
    document.execCommand = vi.fn(() => false);
    await copyToClipboard("hello");
    const toast = document.querySelector("#toast-root .vs-toast.error");
    expect(toast).not.toBeNull();
  });
});

describe("nested confirmation dialog isolation", () => {
  it("keeps the dialog interactive and restores pre-existing inert state", async () => {
    mountConfirmModalDom();
    const modal = document.getElementById("confirm-modal");
    const app = document.createElement("div");
    app.id = "app";
    document.body.appendChild(app);
    app.appendChild(modal);
    const sibling = document.createElement("div");
    sibling.id = "screens";
    app.appendChild(sibling);
    const existing = document.createElement("div");
    existing.setAttribute("inert", "");
    app.appendChild(existing);

    const pending = confirmDialog({});
    expect(modal.closest("[inert]")).toBeNull();
    expect(sibling.hasAttribute("inert")).toBe(true);
    document.getElementById("confirm-cancel").click();
    await pending;
    expect(sibling.hasAttribute("inert")).toBe(false);
    expect(existing.hasAttribute("inert")).toBe(true);
  });
});
