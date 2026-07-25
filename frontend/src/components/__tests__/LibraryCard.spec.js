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

  it("renders category pill for document items", () => {
    const wrapper = mount(LibraryCard, {
      props: { item: { ...baseItem, content_type: "article" } },
    });
    expect(wrapper.find(".pill").text()).toBe("B站文章");
    expect(wrapper.classes()).toContain("is-document");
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
    expect(openSpy).toHaveBeenCalledWith("/api/analyses/id-1/export/markdown", "_blank", "noopener,noreferrer");
    expect(wrapper.emitted("open")).toBeUndefined();
  });

  it("source button opens original URL and does not emit open", async () => {
    const openSpy = vi.spyOn(window, "open").mockImplementation(() => null);
    const wrapper = mount(LibraryCard, {
      props: { item: { ...baseItem, source_url: "https://example.com/original" } },
    });
    await wrapper.find('button[title="原文"]').trigger("click");
    expect(openSpy).toHaveBeenCalledWith("https://example.com/original", "_blank", "noopener,noreferrer");
    expect(wrapper.emitted("open")).toBeUndefined();
  });

  it("renders overview preview when present", () => {
    const wrapper = mount(LibraryCard, {
      props: { item: { ...baseItem, overview: "这是一段摘要预览文字" } },
    });
    expect(wrapper.find(".rp").exists()).toBe(true);
    expect(wrapper.find(".rp").text()).toBe("这是一段摘要预览文字");
  });

  it("does not render the overview row when overview is empty/missing", () => {
    const wrapper = mount(LibraryCard, { props: { item: baseItem } });
    expect(wrapper.find(".rp").exists()).toBe(false);
  });

  it("renders at most 3 tags even when keywords has more", () => {
    const wrapper = mount(LibraryCard, {
      props: { item: { ...baseItem, keywords: ["a", "b", "c", "d", "e"] } },
    });
    const chips = wrapper.findAll(".rk .vs-tag-inline");
    expect(chips).toHaveLength(3);
    expect(chips.map((c) => c.text())).toEqual(["#a", "#b", "#c"]);
  });

  it("does not render the tags row when keywords is empty/missing", () => {
    const wrapper = mount(LibraryCard, { props: { item: baseItem } });
    expect(wrapper.find(".rk").exists()).toBe(false);
  });

  it("clicking a keyword tag emits filter-keyword with that keyword, without opening the card", async () => {
    const wrapper = mount(LibraryCard, {
      props: { item: { ...baseItem, keywords: ["AI", "教程"] } },
    });
    await wrapper.findAll(".rk .vs-tag-inline").at(0).trigger("click");
    expect(wrapper.emitted("filter-keyword")).toEqual([["AI"]]);
    expect(wrapper.emitted("open")).toBeUndefined();
  });

  it("clicking a keyword tag in batch mode does not filter or clear the in-progress selection", async () => {
    const wrapper = mount(LibraryCard, {
      props: { item: { ...baseItem, keywords: ["AI"] }, batchMode: true },
    });
    await wrapper.findAll(".rk .vs-tag-inline").at(0).trigger("click");
    expect(wrapper.emitted("filter-keyword")).toBeUndefined();
    expect(wrapper.emitted("toggle-select")).toBeUndefined();
  });

  it("delete button emits delete with the item id and does not emit open", async () => {
    const wrapper = mount(LibraryCard, { props: { item: baseItem } });
    await wrapper.find('button[title="删除"]').trigger("click");
    expect(wrapper.emitted("delete")).toEqual([["id-1"]]);
    expect(wrapper.emitted("open")).toBeUndefined();
  });
});
