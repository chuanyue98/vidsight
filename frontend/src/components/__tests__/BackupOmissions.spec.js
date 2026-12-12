import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, expect, it, vi } from "vitest";
import BackupPanel from "../BackupPanel.vue";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

it("warns about missing archive links on download, preview and restore", async () => {
  vi.useFakeTimers({ toFake: ["setTimeout"] });
  const plan = {
    created_at: "2026-01-01T00:00:00Z", token: "token", include_archives: true,
    records: 1, added: 1, skipped: 0, files: 1, skipped_files: 0, omitted_files: 2,
  };
  const fetch = vi.fn().mockResolvedValueOnce({
    ok: true, headers: new Headers({ "X-Backup-Omitted-Files": "3" }), blob: async () => new Blob(),
  }).mockResolvedValue({ ok: true, json: async () => plan });
  vi.stubGlobal("fetch", fetch);
  vi.stubGlobal("URL", { createObjectURL: () => "blob:backup", revokeObjectURL: vi.fn() });
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  const wrapper = mount(BackupPanel);
  await wrapper.get("input[type=checkbox]").setValue(true);
  await wrapper.get("button").trigger("click");
  await flushPromises();
  expect(wrapper.get('[role="alert"]').text()).toContain("3 个归档引用未打包");
  vi.runAllTimers();
  const input = wrapper.get("input[type=file]");
  Object.defineProperty(input.element, "files", { value: [new File(["zip"], "library.zip")] });
  await input.trigger("change");
  expect(wrapper.find('[role="alert"]').exists()).toBe(false);
  await wrapper.findAll("button")[1].trigger("click");
  await flushPromises();
  expect(wrapper.get('.plan [role="alert"]').text()).toContain("2 个归档引用未打包");
  await wrapper.get("button.primary").trigger("click");
  await flushPromises();
  expect(wrapper.get('[role="alert"]').text()).toContain("2 个归档引用未打包");
  expect(wrapper.get('[role="status"]').text()).toContain("合并完成");
});
