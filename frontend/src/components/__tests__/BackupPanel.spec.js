import { mount, flushPromises } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";
import BackupPanel from "../BackupPanel.vue";

const plan = {
  created_at: "2026-01-02T03:04:05+00:00", token: "preview-token", include_archives: true,
  records: 3, added: 2, skipped: 1, files: 4, skipped_files: 1,
};

async function choose(wrapper, file) {
  const input = wrapper.get("input[type=file]");
  Object.defineProperty(input.element, "files", { configurable: true, value: [file] });
  await input.trigger("change");
}

function response(data, ok = true) {
  return { ok, json: async () => data };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("BackupPanel", () => {
  it("downloads an optional archive and releases the object URL", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout"] });
    const blob = new Blob(["backup"]);
    const get = vi.fn(async () => ({ ok: true, blob: async () => blob }));
    vi.stubGlobal("fetch", get);
    vi.stubGlobal("URL", { createObjectURL: vi.fn(() => "blob:backup"), revokeObjectURL: vi.fn() });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    const wrapper = mount(BackupPanel);
    expect(wrapper.get("input[type=checkbox]").element.checked).toBe(false);
    await wrapper.get("input[type=checkbox]").setValue(true);
    await wrapper.get("button").trigger("click");
    await flushPromises();
    expect(get).toHaveBeenCalledWith("/api/backup/download?include_archives=true");
    expect(URL.createObjectURL).toHaveBeenCalledWith(blob);
    expect(click).toHaveBeenCalledOnce();
    vi.runAllTimers();
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:backup");
  });

  it("previews without writing, then confirms the exact file and token", async () => {
    const post = vi.fn().mockResolvedValueOnce(response(plan)).mockResolvedValueOnce(response(plan));
    vi.stubGlobal("fetch", post);
    const file = new File(["backup"], "library.zip");
    const wrapper = mount(BackupPanel);
    const preview = wrapper.findAll("button")[1];
    expect(preview.element.disabled).toBe(true);
    await choose(wrapper, file);
    await preview.trigger("click");
    await flushPromises();
    expect(post).toHaveBeenCalledWith("/api/backup/preview", expect.objectContaining({ method: "POST", body: file }));
    expect(wrapper.text()).toContain("将新增 2 条记录，跳过 1 条");
    expect(wrapper.text()).toContain("将写入 4 个归档文件");
    expect(wrapper.emitted("restored")).toBeUndefined();
    await wrapper.get("button.primary").trigger("click");
    await flushPromises();
    expect(post).toHaveBeenLastCalledWith("/api/backup/restore?confirm=true", {
      method: "POST", body: file,
      headers: { "Content-Type": "application/zip", "X-Backup-Token": plan.token },
    });
    expect(wrapper.emitted("restored")).toEqual([[plan]]);
    expect(wrapper.get('[role="status"]').text()).toContain("合并完成");
    expect(wrapper.find("button.primary").exists()).toBe(false);
  });

  it("discards stale confirmations on reselection, conflict and validation failure", async () => {
    const post = vi.fn().mockResolvedValueOnce(response(plan))
      .mockResolvedValueOnce(response({ ...plan, added: 0, skipped: 3 }))
      .mockResolvedValueOnce(response({ detail: "备份校验失败" }, false));
    vi.stubGlobal("fetch", post);
    const wrapper = mount(BackupPanel);
    const preview = wrapper.findAll("button")[1];
    await choose(wrapper, new File(["a"], "one.zip"));
    await preview.trigger("click");
    await flushPromises();
    expect(wrapper.find("button.primary").exists()).toBe(true);
    await choose(wrapper, new File(["b"], "two.zip"));
    expect(wrapper.find("button.primary").exists()).toBe(false);
    await preview.trigger("click");
    await flushPromises();
    expect(wrapper.find("button.primary").exists()).toBe(false);
    await preview.trigger("click");
    await flushPromises();
    expect(wrapper.get('[role="alert"]').text()).toContain("备份校验失败");
    expect(wrapper.text()).not.toContain("将新增");
    await choose(wrapper, { size: 1024 ** 3 + 1 });
    expect(preview.element.disabled).toBe(true);
    expect(wrapper.get('[role="alert"]').text()).toContain("1 GiB");
  });
});
