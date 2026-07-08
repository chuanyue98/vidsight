import { describe, it, expect, beforeEach } from "vitest";
import { getAnalysisConfig, createLocalAnalysisFormData } from "../api.js";

describe("getAnalysisConfig 总结参数", () => {
  beforeEach(() => localStorage.clear());

  it("默认值：custom_prompt 空、key_point_count 0、show_emoji false", () => {
    const config = getAnalysisConfig();
    expect(config.custom_prompt).toBe("");
    expect(config.key_point_count).toBe(0);
    expect(config.show_emoji).toBe(false);
  });

  it("从 localStorage 读取三个总结参数", () => {
    localStorage.setItem("custom_prompt", "突出技术细节");
    localStorage.setItem("key_point_count", "6");
    localStorage.setItem("show_emoji", "true");
    const config = getAnalysisConfig();
    expect(config.custom_prompt).toBe("突出技术细节");
    expect(config.key_point_count).toBe(6);
    expect(config.show_emoji).toBe(true);
  });

  it("key_point_count 非法值回落为 0", () => {
    localStorage.setItem("key_point_count", "abc");
    expect(getAnalysisConfig().key_point_count).toBe(0);
  });

  it("createLocalAnalysisFormData 携带三个总结参数", () => {
    localStorage.setItem("custom_prompt", "要点加粗");
    localStorage.setItem("key_point_count", "8");
    localStorage.setItem("show_emoji", "true");
    const fd = createLocalAnalysisFormData(new File(["x"], "a.mp3"));
    expect(fd.get("custom_prompt")).toBe("要点加粗");
    expect(fd.get("key_point_count")).toBe("8");
    expect(fd.get("show_emoji")).toBe("true");
  });
});
