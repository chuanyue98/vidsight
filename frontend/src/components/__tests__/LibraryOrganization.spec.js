import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia } from "pinia";
import { flushPromises, mount } from "@vue/test-utils";
import LibraryCard from "../LibraryCard.vue";
import LibraryPanel from "../LibraryPanel.vue";
import { fetchJson, listAnalyses } from "../../lib/api.js";

vi.mock("../../lib/api.js", () => ({ fetchJson: vi.fn(), listAnalyses: vi.fn() }));
vi.mock("../../lib/ui.js", () => ({ notify: vi.fn() }));

const record = { id: "a", title: "标题", folder: "论文", tags: ["学习"], favorite: false };
let wrapper;

async function mountPanel() {
  wrapper = mount(LibraryPanel, {
    props: { active: true },
    global: { plugins: [createPinia()] },
    slots: { knowledge: "<div id='knowledge'>语义检索</div>" },
  });
  await flushPromises();
  return wrapper;
}

function button(text) {
  return wrapper.findAll("button").find((b) => b.text().includes(text));
}

function patches() {
  return fetchJson.mock.calls.filter(([, options]) => options?.method === "PATCH")
    .map(([, options]) => JSON.parse(options.body));
}

beforeEach(() => {
  vi.resetAllMocks();
  listAnalyses.mockResolvedValue({
    items: [{ ...record }, { id: "b", title: "另一条", tags: ["摄影"] }], total: 2,
  });
  fetchJson.mockResolvedValue({ folders: ["论文", "视频"], tags: ["学习", "摄影"] });
});

afterEach(() => {
  wrapper?.unmount();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("Library organization", () => {
  it("combines the library-wide selectors and resets all filters in one request", async () => {
    vi.useFakeTimers();
    await mountPanel();
    expect(wrapper.get(".library-actions > :first-child").attributes("id")).toBe("knowledge");
    expect(wrapper.get(".lib-header h1").text()).toBe("内容库");
    expect(fetchJson).toHaveBeenCalledWith("/api/organization");
    await wrapper.get('[aria-label="搜索内容库"]').setValue("测试");
    await button("只看收藏").trigger("click");
    await wrapper.get('[aria-label="筛选文件夹"]').setValue("视频");
    await wrapper.get('[aria-label="筛选标签"]').setValue("摄影");
    await flushPromises();
    expect(listAnalyses).toHaveBeenLastCalledWith(expect.objectContaining({
      q: "测试", favorite: true, folder: "视频", tag: "摄影", offset: 0,
    }));
    listAnalyses.mockClear();
    await button("清除筛选").trigger("click");
    await vi.advanceTimersByTimeAsync(500);
    expect(listAnalyses).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      q: "", favorite: undefined, folder: "", tag: "",
    }));
  });

  it("updates favorite locally and reloads pinned ordering without opening detail", async () => {
    await mountPanel();
    await wrapper.get('button[title="收藏"]').trigger("click");
    await flushPromises();
    expect(wrapper.get('[aria-label="收藏"]').attributes("aria-pressed")).toBe("true");
    expect(listAnalyses).toHaveBeenCalledTimes(1);
    await wrapper.get('button[title="置顶"]').trigger("click");
    await flushPromises();
    expect(patches()).toEqual([{ ids: ["a"], favorite: true }, { ids: ["a"], pinned: true }]);
    expect(listAnalyses).toHaveBeenCalledTimes(2);
    expect(wrapper.emitted("changed")).toEqual([[[]]]);
    expect(wrapper.emitted("open")).toBeUndefined();
  });

  it("retains edits on failure and clears folder and tags explicitly on retry", async () => {
    await mountPanel();
    await wrapper.get('button[title="编辑文件夹和标签"]').trigger("click");
    await wrapper.get('input[list="library-folders"]').setValue("");
    await wrapper.get('[aria-label="移除 学习"]').trigger("click");
    fetchJson.mockRejectedValueOnce(new Error("连接失败"));
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(wrapper.get('[role="alert"]').text()).toBe("连接失败");
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(wrapper.find("dialog").exists()).toBe(false);
    expect(patches()[1]).toEqual({ ids: ["a"], folder: "", tags: [] });
  });

  it("adds batch tags by default without replacing existing tags or folders", async () => {
    await mountPanel();
    await button("批量管理").trigger("click");
    expect(wrapper.find("#knowledge").exists()).toBe(false);
    await button("全选本页").trigger("click");
    await button("批量分类").trigger("click");
    await wrapper.get("#library-tag-input").setValue(" Python，笔记, Python ");
    await wrapper.get('[aria-label="收藏状态"]').setValue(true);
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(patches()).toEqual([{ ids: ["a", "b"], add_tags: ["Python", "笔记"], favorite: true }]);
    expect(wrapper.text()).not.toContain("批量分类");
  });

  it("filters by personal tag and folder without triggering the keyword search", async () => {
    await mountPanel();
    await wrapper.get('[title="标签：学习"]').trigger("click");
    await flushPromises();
    await wrapper.get('[title="文件夹：论文"]').trigger("click");
    await flushPromises();
    expect(listAnalyses).toHaveBeenLastCalledWith(expect.objectContaining({ q: "", folder: "论文", tag: "学习" }));
    expect(wrapper.emitted("open")).toBeUndefined();
  });

  it("highlights literal case-insensitive matches as text and reveals hidden matches", async () => {
    const item = {
      ...record, title: "<img src=x> C++ c++", owner: "c++", overview: "开头".repeat(100) + "C++",
      keywords: ["a", "b", "c", "C++"],
    };
    wrapper = mount(LibraryCard, { props: { item, query: " c++ " } });
    expect(wrapper.find(".rt img").exists()).toBe(false);
    expect(wrapper.findAll(".rt mark").map((m) => m.text())).toEqual(["C++", "c++"]);
    expect(wrapper.get(".rp mark").text()).toBe("C++");
    expect(wrapper.get(".rk mark").text()).toBe("C++");
    expect(wrapper.get(".rm mark").text()).toBe("c++");
    await wrapper.setProps({ query: "正文", item: { ...item, snippet: "<script>正文</script>" } });
    expect(wrapper.get(".rp mark").text()).toBe("正文");
    expect(wrapper.find("script").exists()).toBe(false);
    await wrapper.setProps({ query: "" });
    expect(wrapper.find("mark").exists()).toBe(false);
  });
});
