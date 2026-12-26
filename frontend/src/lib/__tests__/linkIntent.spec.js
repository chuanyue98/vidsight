import { expect, it } from "vitest";
import { extractFirstUrl, isCollectionUrl } from "../content.js";

it("routes playlists but not a video shared from inside one", () => {
  expect(isCollectionUrl("https://music.youtube.com/playlist?list=PLabc")).toBe(true);
  expect(isCollectionUrl("https://www.youtube.com/watch?v=abc&list=PLabc")).toBe(false);
  expect(isCollectionUrl("https://youtu.be/abc?list=PLabc")).toBe(false);
  expect(isCollectionUrl("https://www.youtube.com/playlist?list=")).toBe(false);
  expect(isCollectionUrl("https://notyoutube.com/playlist?list=PLabc")).toBe(false);
});

it("retains feed intent for URLs without a feed extension", () => {
  expect(extractFirstUrl("订阅 feed://example.org/podcast" )).toBe("feed://example.org/podcast");
  expect(extractFirstUrl("feed:https://example.org/channel?a=5")).toBe("feed:https://example.org/channel?a=5");
});

it("keeps episode IDs after Chinese Apple Podcasts titles and strips trailing share copy", () => {
  const raw = "https://podcasts.apple.com/cn/podcast/测试节目/id12345";
  expect(isCollectionUrl(extractFirstUrl(raw))).toBe(true);
  const url = extractFirstUrl(`分享 ${raw}?i=77。点击打开`);
  expect(url).toBe(encodeURI(raw) + "?i=77");
  expect(isCollectionUrl(url)).toBe(false);
  expect(extractFirstUrl("分享 https://v.douyin.com/abc/看看123")).toBe("https://v.douyin.com/abc/");
});
