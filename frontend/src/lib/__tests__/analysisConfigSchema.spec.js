import { describe, it, expect } from "vitest";
import { CONFIG_FIELDS } from "../analysisConfigSchema.js";

describe("CONFIG_FIELDS", () => {
  it("has exactly the 25 known settings keys, each with a valid type", () => {
    const keys = CONFIG_FIELDS.map((f) => f.key);
    expect(keys).toEqual([
      "api_base", "api_key", "model", "temperature", "model_modality", "asr_model", "asr_language", "asr_backend",
      "asr_api_base", "asr_api_key",
      "zhihu_cookies", "custom_prompt", "key_point_count", "show_emoji", "use_llm",
      "allow_asr", "allow_archive", "enable_ocr", "notion_api_key", "notion_parent_id",
      "obsidian_vault_path", "feishu_app_id", "feishu_app_secret", "feishu_folder_token",
      "sync_on_complete",
    ]);
    for (const f of CONFIG_FIELDS) {
      expect(["string", "int", "float", "bool"]).toContain(f.type);
    }
  });

  it("excludes zhihu_cookies/allow_asr/allow_archive/enable_ocr from form fields (not applicable to local uploads)", () => {
    const excluded = CONFIG_FIELDS.filter((f) => f.formField === false).map((f) => f.key);
    expect(excluded.sort()).toEqual(["allow_archive", "allow_asr", "enable_ocr", "zhihu_cookies"]);
  });
});
