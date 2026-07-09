import { describe, it, expect, beforeEach } from "vitest";
import { getAnalysisConfig, createLocalAnalysisFormData, getConfigBool } from "../api.js";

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

describe("getAnalysisConfig 空值回落", () => {
  beforeEach(() => localStorage.clear());

  it("localStorage 中的空串视为未设置，回落默认值", () => {
    localStorage.setItem("api_base", "");
    localStorage.setItem("model", "");
    localStorage.setItem("temperature", "");
    const config = getAnalysisConfig();
    expect(config.api_base).toBe("https://api.deepseek.com/v1");
    expect(config.model).toBe("deepseek-chat");
    expect(config.temperature).toBe(0.2);
  });

  it("temperature 非法值回落 0.2，合法 0 保留", () => {
    localStorage.setItem("temperature", "abc");
    expect(getAnalysisConfig().temperature).toBe(0.2);
    localStorage.setItem("temperature", "0");
    expect(getAnalysisConfig().temperature).toBe(0);
  });
});

describe("createLocalAnalysisFormData field exclusions", () => {
  beforeEach(() => localStorage.clear());

  it("excludes zhihu_cookies/allow_asr/allow_archive (not applicable to local uploads)", () => {
    const fd = createLocalAnalysisFormData(new File(["x"], "a.mp3"));
    expect(fd.has("zhihu_cookies")).toBe(false);
    expect(fd.has("allow_asr")).toBe(false);
    expect(fd.has("allow_archive")).toBe(false);
    expect(fd.has("api_base")).toBe(true);
  });
});

describe("getConfigBool", () => {
  beforeEach(() => localStorage.clear());

  it("未设置时返回默认值", () => {
    expect(getConfigBool("use_llm", true)).toBe(true);
    expect(getConfigBool("allow_archive", false)).toBe(false);
  });

  it("默认 true 的字段：仅显式存 'false' 时才为 false", () => {
    localStorage.setItem("use_llm", "false");
    expect(getConfigBool("use_llm", true)).toBe(false);
    localStorage.setItem("use_llm", "true");
    expect(getConfigBool("use_llm", true)).toBe(true);
  });

  it("默认 false 的字段：仅显式存 'true' 时才为 true", () => {
    localStorage.setItem("allow_archive", "true");
    expect(getConfigBool("allow_archive", false)).toBe(true);
    localStorage.setItem("allow_archive", "false");
    expect(getConfigBool("allow_archive", false)).toBe(false);
  });
});
