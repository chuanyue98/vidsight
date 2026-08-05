import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { useAppStore } from "../stores/app.js";
import { router } from "../router.js";

vi.mock("../lib/ui.js", () => ({
  notify: vi.fn(),
  confirmDialog: vi.fn().mockResolvedValue(false),
}));
import { notify, confirmDialog } from "../lib/ui.js";

describe("Router Module", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
  });

  afterEach(async () => {
    await router.push("/").catch(() => {});
  });

  it("defines all application routes and redirects unknown paths home", async () => {
    expect(router.hasRoute("home")).toBe(true);
    expect(router.hasRoute("workbench")).toBe(true);
    expect(router.hasRoute("settings")).toBe(true);
    await router.push("/not-a-route");
    expect(router.currentRoute.value.name).toBe("home");
  });

  it("blocks navigation to a different record while proofreading", async () => {
    const store = useAppStore();
    store.isProofreading = true;
    store.proofreadingTargetId = "123";
    await router.push("/workbench/123");
    await router.push("/workbench/456").catch(() => {});
    expect(router.currentRoute.value.params.id).toBe("123");
    expect(notify).toHaveBeenCalledWith("AI 字幕校对进行中，请稍候再切换", "info");
  });

  it("clears settingsDirty when entering settings without prompting", async () => {
    const store = useAppStore();
    store.settingsDirty = true;
    store.isProofreading = false;
    confirmDialog.mockClear();
    await router.push("/settings");
    expect(router.currentRoute.value.name).toBe("settings");
    expect(store.settingsDirty).toBe(false);
    expect(confirmDialog).not.toHaveBeenCalled();
  });

  it("prompts via confirmDialog when leaving settings with unsaved changes", async () => {
    const store = useAppStore();
    store.isProofreading = false;
    await router.push("/settings");
    store.settingsDirty = true;
    confirmDialog.mockReset();
    confirmDialog.mockResolvedValueOnce(false);
    await router.push("/");
    expect(confirmDialog).toHaveBeenCalled();
    expect(store.settingsDirty).toBe(true);
  });

  it("clears settingsDirty and navigates when confirmDialog is accepted", async () => {
    const store = useAppStore();
    store.isProofreading = false;
    store.settingsDirty = true;
    confirmDialog.mockReset();
    confirmDialog.mockResolvedValueOnce(true);
    await router.push("/library");
    expect(confirmDialog).toHaveBeenCalled();
    expect(store.settingsDirty).toBe(false);
    expect(router.currentRoute.value.name).toBe("library");
  });
});
