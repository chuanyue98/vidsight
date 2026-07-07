import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount } from "@vue/test-utils";
import LibraryCard from "../LibraryCard.vue";

const baseItem = {
  id: "id-1",
  title: "测试视频",
  created_at: "2026-07-07T10:00:00Z",
  duration: 90,
  source: "bilibili",
};

describe("LibraryCard", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("renders title, platform and duration pill", () => {
    const wrapper = mount(LibraryCard, { props: { item: baseItem } });
    expect(wrapper.find(".rt").text()).toBe("测试视频");
    expect(wrapper.find(".pill").text()).toBe("1:30");
    expect(wrapper.find(".rm").text()).toContain("B站");
  });

  it("renders content-type pill for document items", () => {
    const wrapper = mount(LibraryCard, {
      props: { item: { ...baseItem, content_type: "article" } },
    });
    expect(wrapper.find(".pill").text()).toBe("文章");
  });

  it("emits open on card click when not in batch mode", async () => {
    const wrapper = mount(LibraryCard, { props: { item: baseItem } });
    await wrapper.trigger("click");
    expect(wrapper.emitted("open")).toHaveLength(1);
    expect(wrapper.emitted("toggle-select")).toBeUndefined();
  });

  it("emits toggle-select instead of open in batch mode", async () => {
    const wrapper = mount(LibraryCard, {
      props: { item: baseItem, batchMode: true },
    });
    await wrapper.trigger("click");
    expect(wrapper.emitted("toggle-select")).toHaveLength(1);
    expect(wrapper.emitted("open")).toBeUndefined();
  });

  it("checkbox click emits toggle-select without bubbling to open", async () => {
    const wrapper = mount(LibraryCard, {
      props: { item: baseItem, batchMode: true, selected: true },
    });
    const checkbox = wrapper.find("input.lib-item-check");
    expect(checkbox.element.checked).toBe(true);
    await checkbox.trigger("click");
    expect(wrapper.emitted("toggle-select")).toHaveLength(1);
    expect(wrapper.emitted("open")).toBeUndefined();
  });

  it("export button opens export URL and does not emit open", async () => {
    const openSpy = vi.spyOn(window, "open").mockImplementation(() => null);
    const wrapper = mount(LibraryCard, { props: { item: baseItem } });
    await wrapper.find('button[title="导出 Markdown"]').trigger("click");
    expect(openSpy).toHaveBeenCalledWith("/api/analyses/id-1/export/markdown", "_blank");
    expect(wrapper.emitted("open")).toBeUndefined();
  });
});
