import { describe, it, expect } from "vitest";
import {
  renderInlineMarkdown, escapeHtml, formatDuration, formatDate,
  platformLabel, contentTypeLabel, computeCategory, isDocument, isDocumentItem,
  firstImage, displayTitle, extractFirstUrl, isCollectionUrl,
} from "../content.js";

describe("renderInlineMarkdown", () => {
  it("converts **bold** to <strong>", () => {
    expect(renderInlineMarkdown("**important**")).toContain("<strong>important</strong>");
  });

  it("converts *italic* to <em>", () => {
    expect(renderInlineMarkdown("*note*")).toContain("<em>note</em>");
  });

  it("converts `code` to <code>", () => {
    expect(renderInlineMarkdown("run `npm test`")).toContain("<code>npm test</code>");
  });

  it("does not let underscores inside code spans be reprocessed as italics", () => {
    const html = renderInlineMarkdown("`chat_history_list`");
    expect(html).toContain("<code>chat_history_list</code>");
    expect(html).not.toContain("<em>");
  });

  it("does not let asterisks inside code spans be reprocessed as bold", () => {
    const html = renderInlineMarkdown("`a**b**c`");
    expect(html).toContain("<code>a**b**c</code>");
    expect(html).not.toContain("<strong>");
  });

  it("escapes raw HTML so it cannot execute", () => {
    const html = renderInlineMarkdown("<script>alert(1)</script>");
    expect(html).not.toContain("<script>alert(1)</script>");
    expect(html).toContain("&lt;script&gt;");
  });

  it("wraps blank-line-separated text in paragraphs and keeps single newlines as <br>", () => {
    const html = renderInlineMarkdown("line one\nline two\n\nsecond paragraph");
    expect(html).toContain("line one<br>line two");
    expect(html).toMatch(/<p>.*<\/p>\s*<p>.*<\/p>/s);
  });

  it("resolves nested formatting instead of leaving raw asterisks", () => {
    const html = renderInlineMarkdown("**bold *italic* bold**");
    expect(html).toContain("<strong>bold <em>italic</em> bold</strong>");
  });

  it("does not italicize underscores inside a snake_case identifier outside code spans", () => {
    const html = renderInlineMarkdown("check some_snake_case_variable here");
    expect(html).not.toContain("<em>");
    expect(html).toContain("some_snake_case_variable");
  });

  it("still applies underscore-italic when not touching alphanumeric characters", () => {
    expect(renderInlineMarkdown("_hello_ world")).toContain("<em>hello</em>");
  });

  it("does not render empty paragraphs for multiple consecutive blank lines", () => {
    const html = renderInlineMarkdown("first\n\n\n\nsecond");
    expect(html).not.toContain("<p></p>");
  });

  it("strips pre-existing NUL characters before placeholder substitution", () => {
    const html = renderInlineMarkdown("weird\u0000input `code`");
    expect(html).toContain("<code>code</code>");
    expect(html).not.toContain("\u0000");
  });

  it("returns empty string for null input", () => {
    expect(renderInlineMarkdown(null)).toBe("");
  });

  it("returns empty string for undefined input", () => {
    expect(renderInlineMarkdown(undefined)).toBe("");
  });
});

describe("escapeHtml", () => {
  it("escapes & < > \" '", () => {
    expect(escapeHtml("&<>'\"")).toBe("&amp;&lt;&gt;&#39;&quot;");
  });

  it("returns empty string for falsy values", () => {
    expect(escapeHtml(null)).toBe("");
    expect(escapeHtml(undefined)).toBe("");
    expect(escapeHtml("")).toBe("");
  });

  it("passes through safe strings unchanged", () => {
    expect(escapeHtml("hello world")).toBe("hello world");
  });

  it("converts input to string", () => {
    expect(escapeHtml(42)).toBe("42");
  });
});

describe("formatDuration", () => {
  it("returns 0:00 for 0 seconds", () => {
    expect(formatDuration(0)).toBe("0:00");
  });

  it("returns m:ss for durations under an hour", () => {
    expect(formatDuration(65)).toBe("1:05");
    expect(formatDuration(3661)).toBe("1:01:01");
  });

  it("returns h:mm:ss for durations with hours", () => {
    expect(formatDuration(3661)).toBe("1:01:01");
    expect(formatDuration(7322)).toBe("2:02:02");
  });

  it("floors fractional seconds", () => {
    expect(formatDuration(90.7)).toBe("1:30");
  });
});

describe("formatDate", () => {
  it("formats a valid date string", () => {
    const result = formatDate("2024-01-15T10:30:00Z");
    expect(result).toContain("1月");
    expect(result).toContain("15");
  });

  it("returns the input string for invalid dates", () => {
    expect(formatDate("not-a-date")).toBe("not-a-date");
    expect(formatDate("")).toBe("");
  });
});

describe("platformLabel", () => {
  it("returns the label for a known platform", () => {
    expect(platformLabel({ platform: "bilibili" })).toBe("B站");
    expect(platformLabel({ platform: "twitter" })).toBe("X");
  });

  it("falls back to source when platform is missing", () => {
    expect(platformLabel({ source: "bilibili" })).toBe("B站");
  });

  it("returns label for youtube, netease, and new CN/global platforms (case-insensitive)", () => {
    expect(platformLabel({ platform: "youtube" })).toBe("YouTube");
    expect(platformLabel({ platform: "Youtube" })).toBe("YouTube");
    expect(platformLabel({ platform: "netease" })).toBe("网易云");
    expect(platformLabel({ platform: "weibo" })).toBe("微博");
    expect(platformLabel({ platform: "xiaoyuzhou" })).toBe("小宇宙");
    expect(platformLabel({ platform: "github" })).toBe("GitHub");
    expect(platformLabel({ platform: "reddit" })).toBe("Reddit");
    expect(platformLabel({ platform: "dailymotion" })).toBe("Dailymotion");
    expect(platformLabel({ platform: "Vimeo" })).toBe("Vimeo");
  });

  it("returns platform value as fallback if not in labels", () => {
    expect(platformLabel({ platform: "unknown_platform_xyz" })).toBe("unknown_platform_xyz");
  });

  it("returns source value as fallback if platform not in labels", () => {
    expect(platformLabel({ source: "unknown_source_xyz" })).toBe("unknown_source_xyz");
  });

  it("returns 未知 when nothing matches", () => {
    expect(platformLabel({})).toBe("未知");
    expect(platformLabel(null)).toBe("未知");
  });
});

describe("contentTypeLabel", () => {
  it("returns label for known types", () => {
    expect(contentTypeLabel({ content_type: "article" })).toBe("文章");
    expect(contentTypeLabel({ content_type: "video" })).toBe("视频");
    expect(contentTypeLabel({ content_type: "audio" })).toBe("音频");
  });

  it("returns 视频 for unknown types", () => {
    expect(contentTypeLabel({ content_type: "podcast" })).toBe("视频");
    expect(contentTypeLabel({})).toBe("视频");
    expect(contentTypeLabel(null)).toBe("视频");
  });
});

describe("computeCategory", () => {
  it("computes audio and multi-platform categories", () => {
    expect(computeCategory("xiaoyuzhou", "audio", "")).toBe("小宇宙音频");
    expect(computeCategory("netease", "audio", "")).toBe("网易云音乐");
    expect(computeCategory("netease", "video", "")).toBe("网易云音乐");
    expect(computeCategory("github", "article", "")).toBe("GitHub文章");
    expect(computeCategory("Youtube", "video", "")).toBe("YouTube视频");
  });
});

describe("isDocument / isDocumentItem", () => {
  it("returns true for document types", () => {
    expect(isDocument({ content_type: "article" })).toBe(true);
    expect(isDocumentItem({ content_type: "post" })).toBe(true);
  });

  it("returns false for non-document types", () => {
    expect(isDocument({ content_type: "video" })).toBe(false);
  });

  it("returns false for null/undefined", () => {
    expect(isDocument(null)).toBe(false);
    expect(isDocumentItem(undefined)).toBe(false);
  });
});

describe("firstImage", () => {
  it("returns pic if present", () => {
    expect(firstImage({ pic: "pic.jpg", images: ["img1.jpg"] })).toBe("pic.jpg");
  });

  it("returns first image from images array if no pic", () => {
    expect(firstImage({ images: ["img1.jpg", "img2.jpg"] })).toBe("img1.jpg");
  });

  it("returns empty string when no images", () => {
    expect(firstImage({})).toBe("");
    expect(firstImage(null)).toBe("");
  });

  it("returns empty string for empty images array", () => {
    expect(firstImage({ images: [] })).toBe("");
  });
});

describe("displayTitle", () => {
  it("returns the title if present", () => {
    expect(displayTitle({ title: "My Title", description: "desc" })).toBe("My Title");
  });

  it("falls back to description when no title", () => {
    expect(displayTitle({ description: "a description" })).toBe("a description");
  });

  it("returns 未命名记录 when no title or description", () => {
    expect(displayTitle({})).toBe("未命名记录");
    expect(displayTitle(null)).toBe("未命名记录");
  });
});

describe("isCollectionUrl", () => {
  it("detects douyin user homepages but excludes modal_id/aweme_id video URLs", () => {
    expect(isCollectionUrl("https://www.douyin.com/user/MS4wLjABAAAAabc")).toBe(true);
    expect(isCollectionUrl("https://www.douyin.com/user/MS4wLjABAAAAabc?from_tab_name=main")).toBe(true);
    expect(isCollectionUrl("https://www.douyin.com/user/MS4wLjABAAAAabc?modal_id=7300000")).toBe(false);
    expect(isCollectionUrl("https://www.douyin.com/user/MS4wLjABAAAAabc?aweme_id=7300000")).toBe(false);
  });

  it("detects zhihu collections", () => {
    expect(isCollectionUrl("https://www.zhihu.com/collection/123456")).toBe(true);
    expect(isCollectionUrl("https://zhuanlan.zhihu.com/collection/42")).toBe(true);
  });

  it("detects xiaohongshu user profile pages", () => {
    expect(isCollectionUrl("https://www.xiaohongshu.com/user/profile/68935df100000000280349f4")).toBe(true);
    expect(isCollectionUrl("https://www.xiaohongshu.com/user/profile/68935df100000000280349f4/")).toBe(true);
    expect(isCollectionUrl("https://www.xiaohongshu.com/user/profile/abc?xsec_token=xyz")).toBe(true);
  });

  it("treats profile-style note links as single notes, not collections", () => {
    // 从主页复制的单条笔记链接：/user/profile/{userId}/{noteId}
    expect(isCollectionUrl("https://www.xiaohongshu.com/user/profile/6959e9a3000000000300d3d9/6a7b08d400000000280091d8?xsec_token=abc")).toBe(false);
    expect(isCollectionUrl("https://www.xiaohongshu.com/user/profile/abc/def/extra")).toBe(false);
  });

  it("detects xiaoyuzhou podcasts, apple podcast shows, and RSS feeds", () => {
    expect(isCollectionUrl("https://www.xiaoyuzhoufm.com/podcast/6022a1b2")).toBe(true);
    expect(isCollectionUrl("https://www.xiaoyuzhoufm.com/episode/ep123")).toBe(false);
    expect(isCollectionUrl("https://podcasts.apple.com/us/podcast/show/id123456")).toBe(true);
    expect(isCollectionUrl("https://podcasts.apple.com/podcast/id123456")).toBe(true);
    expect(isCollectionUrl("https://podcasts.apple.com/us/podcast/show/id123456?i=10001")).toBe(false);
    expect(isCollectionUrl("https://example.com/feed.xml")).toBe(true);
    expect(isCollectionUrl("https://example.com/sitemap.xml")).toBe(false);
    expect(isCollectionUrl("https://github.com/org/repo/blob/main/pom.xml")).toBe(false);
    expect(isCollectionUrl("https://example.com/atom")).toBe(false);
    expect(isCollectionUrl("feed:https://example.com/custom")).toBe(true);
    expect(isCollectionUrl("https://example.com/blog/rss")).toBe(true);
    expect(isCollectionUrl("https://example.com/blog/post-1")).toBe(false);
    expect(platformLabel({ platform: "gallery" })).toBe("图集");
  });

  it("rejects single-video and other URLs", () => {
    expect(isCollectionUrl("https://www.douyin.com/video/123456")).toBe(false);
    expect(isCollectionUrl("https://v.douyin.com/4Xu6wTOnia4/")).toBe(false);
    expect(isCollectionUrl("https://www.bilibili.com/video/BV1xx411c7mD")).toBe(false);
    expect(isCollectionUrl("https://www.zhihu.com/question/1")).toBe(false);
    // 笔记 / 分享短链不是列表页，前端无法预知短链跳转目标
    expect(isCollectionUrl("https://www.xiaohongshu.com/explore/6512abcdef0123")).toBe(false);
    expect(isCollectionUrl("https://www.xiaohongshu.com/item/6512abcdef0123")).toBe(false);
    expect(isCollectionUrl("http://xhslink.com/a/xyz")).toBe(false);
    expect(isCollectionUrl("not a url")).toBe(false);
    expect(isCollectionUrl("")).toBe(false);
    expect(isCollectionUrl(null)).toBe(false);
  });
});

describe("formatDate UTC regression", () => {
  it("parses naive SQLite UTC timestamps identically to explicit Z suffix", () => {
    expect(formatDate("2026-07-07 10:00:00")).toBe(formatDate("2026-07-07T10:00:00Z"));
  });
});

describe("extractFirstUrl edge cases", () => {
  it("preserves balanced parentheses inside Wikipedia-style URLs", () => {
    expect(extractFirstUrl("see https://en.wikipedia.org/wiki/Python_(programming_language)")).toBe(
      "https://en.wikipedia.org/wiki/Python_(programming_language)",
    );
    expect(extractFirstUrl("参考(https://en.wikipedia.org/wiki/Python_(programming_language))。")).toBe(
      "https://en.wikipedia.org/wiki/Python_(programming_language)",
    );
  });

  it("stops before unspaced CJK text followed by digits", () => {
    expect(extractFirstUrl("分享 https://v.douyin.com/abc/看看123")).toBe("https://v.douyin.com/abc/");
  });
});
