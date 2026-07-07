import { describe, it, expect, beforeEach } from "vitest";
import { notify, confirmDialog } from "../ui.js";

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
});
