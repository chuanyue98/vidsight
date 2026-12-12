import { describe, it, expect, beforeEach, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { fetchJson } from "../../lib/api.js";
import { platforms } from "../../lib/platforms.js";
import PlatformSupport from "../PlatformSupport.vue";

vi.mock("../../lib/api.js", () => ({ fetchJson: vi.fn() }));
const mountSupport = () => mount(PlatformSupport, { props: { active: true } });

describe("平台支持", () => {
  beforeEach(() => {
    fetchJson.mockReset().mockResolvedValue({ available: true, message: "已检测到 Google Chrome。" });
  });
  it("覆盖抽测清单，搜索别名和翻页不向服务端发送输入", async () => {
    expect(new Set(platforms.map(p => p.name)).size).toBe(68);
    const wrapper = mountSupport();
    await flushPromises();
    expect(wrapper.text()).toContain("Google Chrome");
    expect(wrapper.text()).toContain("共 68 项");
    await wrapper.findAll("footer button")[1].trigger("click");
    expect(wrapper.text()).toContain("第 7–12 项");
    await wrapper.get("input").setValue("BiLiBiLi");
    expect(wrapper.get("li").text()).toContain("Opus 直链");
    await wrapper.get("select").setValue("受限");
    expect(wrapper.text()).toContain("没有匹配的平台");
    await wrapper.get(".empty button").trigger("click");
    await wrapper.get("select").setValue("需浏览器");
    expect(wrapper.findAll("li")).toHaveLength(4);
    expect(wrapper.text()).toContain("需转写");
    expect(wrapper.text()).toContain("Reel 未取得视频");
    expect(fetchJson).toHaveBeenCalledTimes(1);
    expect(fetchJson.mock.calls[0][0]).toBe("/api/platforms/browser");
  });
  it("未打开时不检测，状态接口失效后可重试且仍可查平台", async () => {
    const wrapper = mount(PlatformSupport);
    expect(fetchJson).not.toHaveBeenCalled();
    fetchJson.mockRejectedValueOnce(new Error("private details"));
    await wrapper.setProps({ active: true });
    await flushPromises();
    expect(wrapper.text()).toContain("暂时无法读取状态");
    expect(wrapper.text()).not.toContain("private details");
    await wrapper.get("input").setValue("36kr");
    expect(wrapper.get("li").text()).toContain("安全检测页");
    fetchJson.mockResolvedValueOnce({ available: false, message: "未安装浏览器" });
    await wrapper.get(".runtime button").trigger("click");
    await flushPromises();
    expect(wrapper.text()).toContain("未安装浏览器");
    expect(wrapper.text()).toContain("Playwright");
  });
});
