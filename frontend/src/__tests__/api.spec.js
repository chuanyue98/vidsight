import { describe, it, expect, beforeEach } from "vitest";

// We test the provider functions by importing the actual module.
// localStorage is available in jsdom environment.
import {
  getProviders,
  getActiveProvider,
  setActiveProvider,
  saveProvider,
  deleteProvider,
  getAnalysisConfig,
} from "../lib/api.js";

beforeEach(() => {
  localStorage.clear();
});

describe("provider CRUD", () => {
  it("getProviders returns empty array when no providers stored", () => {
    expect(getProviders()).toEqual([]);
  });

  it("saveProvider creates a new provider with generated id", () => {
    const p = saveProvider({ name: "Test", api_base: "https://test.com/v1", api_key: "key", model: "m", temperature: 0.5 });
    expect(p.id).toBeTruthy();
    expect(p.name).toBe("Test");
    const list = getProviders();
    expect(list).toHaveLength(1);
    expect(list[0].id).toBe(p.id);
  });

  it("saveProvider updates existing provider when id matches", () => {
    const p = saveProvider({ name: "Test", api_base: "https://test.com/v1", api_key: "key", model: "m", temperature: 0.5 });
    saveProvider({ ...p, name: "Updated" });
    const list = getProviders();
    expect(list).toHaveLength(1);
    expect(list[0].name).toBe("Updated");
  });

  it("deleteProvider removes provider and switches active if needed", () => {
    const p1 = saveProvider({ name: "P1", api_base: "a", api_key: "", model: "m", temperature: 0.5 });
    const p2 = saveProvider({ name: "P2", api_base: "b", api_key: "", model: "m", temperature: 0.5 });
    setActiveProvider(p1.id);
    deleteProvider(p1.id);
    const list = getProviders();
    expect(list).toHaveLength(1);
    expect(list[0].id).toBe(p2.id);
    expect(getActiveProvider().id).toBe(p2.id);
  });

  it("deleteProvider removes even the last provider (UI guards against this)", () => {
    const p = saveProvider({ name: "Only", api_base: "a", api_key: "", model: "m", temperature: 0.5 });
    deleteProvider(p.id);
    // The actual deleteProvider function doesn't have a guard — it always deletes.
    // The guard is in SettingsPanel UI. So expect 0 providers after deletion.
    expect(getProviders()).toHaveLength(0);
  });
});

describe("getActiveProvider", () => {
  it("returns first provider when none is set active", () => {
    const p = saveProvider({ name: "First", api_base: "a", api_key: "", model: "m", temperature: 0.5 });
    saveProvider({ name: "Second", api_base: "b", api_key: "", model: "m", temperature: 0.5 });
    const active = getActiveProvider();
    expect(active.id).toBe(p.id);
  });

  it("returns null when no providers exist", () => {
    expect(getActiveProvider()).toBeNull();
  });
});

describe("getAnalysisConfig", () => {
  it("returns default config when no provider exists", () => {
    const config = getAnalysisConfig();
    expect(config.api_base).toBe("https://api.deepseek.com/v1");
    expect(config.model).toBe("deepseek-chat");
  });

  it("returns active provider values", () => {
    const p = saveProvider({ name: "Custom", api_base: "https://custom.com/v1", api_key: "sk-custom", model: "custom-model", temperature: 0.8 });
    setActiveProvider(p.id);
    const config = getAnalysisConfig();
    expect(config.api_base).toBe("https://custom.com/v1");
    expect(config.api_key).toBe("sk-custom");
    expect(config.model).toBe("custom-model");
    expect(config.temperature).toBe(0.8);
  });
});

describe("migration", () => {
  it("migrates old single-key config into a default provider", () => {
    localStorage.setItem("api_base", "https://old.com/v1");
    localStorage.setItem("api_key", "sk-old");
    localStorage.setItem("model", "old-model");
    localStorage.setItem("temperature", "0.3");
    const providers = getProviders();
    expect(providers).toHaveLength(1);
    expect(providers[0].name).toBe("默认");
    expect(providers[0].api_base).toBe("https://old.com/v1");
    expect(providers[0].api_key).toBe("sk-old");
    expect(providers[0].model).toBe("old-model");
    expect(providers[0].temperature).toBe(0.3);
    expect(localStorage.getItem("api_base")).toBeNull();
  });

  it("sanitizes deepseek-v4-flash to deepseek-chat during migration", () => {
    localStorage.setItem("api_base", "https://api.deepseek.com/v1");
    localStorage.setItem("model", "deepseek-v4-flash");
    const providers = getProviders();
    expect(providers[0].model).toBe("deepseek-chat");
  });

  it("sanitizes deepseek-v4-flash in existing providers list", () => {
    localStorage.setItem("vidsight_providers", JSON.stringify([{ id: "p1", name: "P1", model: "deepseek-v4-flash" }]));
    const providers = getProviders();
    expect(providers[0].model).toBe("deepseek-chat");
  });
});
