export const DOCUMENT_TYPES = ["article", "answer", "note", "post", "profile", "bookmark"];

export const PLATFORM_LABELS = {
  bilibili: "B站",
  youtube: "YouTube",
  Youtube: "YouTube",
  "yt-dlp": "网页视频",
  ytdlp: "网页视频",
  douyin: "抖音",
  xiaohongshu: "小红书",
  twitter: "X",
  zhihu: "知乎",
  weixin: "微信",
  netease: "网易云",
  weibo: "微博",
  xiaoyuzhou: "小宇宙",
  kuaishou: "快手",
  sspai: "少数派",
  juejin: "掘金",
  csdn: "CSDN",
  cnblogs: "博客园",
  oschina: "开源中国",
  segmentfault: "思否",
  infoq: "InfoQ",
  "36kr": "36氪",
  huxiu: "虎嗅",
  thepaper: "澎湃",
  toutiao: "头条",
  v2ex: "V2EX",
  douban: "豆瓣",
  tieba: "贴吧",
  hupu: "虎扑",
  acfun: "AcFun",
  ximalaya: "喜马拉雅",
  ixigua: "西瓜视频",
  reddit: "Reddit",
  github: "GitHub",
  hackernews: "Hacker News",
  bluesky: "Bluesky",
  mastodon: "Mastodon",
  threads: "Threads",
  instagram: "Instagram",
  tiktok: "TikTok",
  vimeo: "Vimeo",
  twitch: "Twitch",
  twitchvod: "Twitch",
  twitchclips: "Twitch",
  dailymotion: "Dailymotion",
  ted: "TED",
  tedtalk: "TED",
  soundcloud: "SoundCloud",
  bandcamp: "Bandcamp",
  apple_podcasts: "Apple 播客",
  applepodcasts: "Apple 播客",
  bilibiliaudio: "B站",
  substack: "Substack",
  medium: "Medium",
  devto: "DEV",
  hashnode: "Hashnode",
  telegraph: "Telegraph",
  telegram: "Telegram",
  wikipedia: "维基百科",
  stackoverflow: "Stack Overflow",
  arxiv: "arXiv",
  huggingface: "Hugging Face",
  discourse: "Discourse",
  pixiv: "Pixiv",
  artstation: "ArtStation",
  flickr: "Flickr",
  pinterest: "Pinterest",
  tumblr: "Tumblr",
  imgur: "Imgur",
  lofter: "LOFTER",
  deviantart: "DeviantArt",
  gallery: "图集",
  rss: "RSS",
  webpage: "网页",
  local: "本地",
  asr: "本地",
};

function lookupPlatformLabel(key) {
  if (!key) return "";
  const lowered = String(key).toLowerCase();
  const base = lowered.split(":")[0];
  return PLATFORM_LABELS[key] || PLATFORM_LABELS[lowered] || PLATFORM_LABELS[base] || "";
}

export const CONTENT_TYPE_LABELS = {
  bookmark: "待读链接",
  article: "文章",
  answer: "回答",
  note: "笔记",
  post: "动态",
  video: "视频",
  audio: "音频",
  profile: "笔记列表",
};

export const CATEGORY_OPTIONS = [
  "",
  "待读链接",
  "B站视频",
  "B站图文",
  "B站音频",
  "YouTube视频",
  "抖音视频",
  "抖音图文",
  "小红书视频",
  "小红书图文",
  "快手视频",
  "快手图文",
  "微博视频",
  "微博图文",
  "微博动态",
  "微博文章",
  "X视频",
  "X动态",
  "知乎文章",
  "知乎回答",
  "知乎动态",
  "微信文章",
  "微信动态",
  "网易云音乐",
  "小宇宙音频",
  "少数派文章",
  "掘金文章",
  "GitHub文章",
  "Reddit动态",
  "Hacker News动态",
  "Instagram视频",
  "Instagram图文",
  "TikTok视频",
  "Apple 播客音频",
  "RSS音频",
  "RSS文章",
  "网页文章",
  "本地视频",
  "本地图文",
  "本地文章",
];

export function computeCategory(platform, contentType, source) {
  const label = lookupPlatformLabel(platform) || lookupPlatformLabel(source) || platform || source || "未知";
  const ct = (contentType || "video").toLowerCase();
  const platLower = (platform || "").toLowerCase();
  if (platLower === "netease" && (ct === "video" || ct === "audio")) return "网易云音乐";
  if (ct === "bookmark") return "待读链接";
  if (ct === "video") return `${label}视频`;
  if (ct === "audio") return `${label}音频`;
  if (ct === "note") return `${label}图文`;
  if (ct === "article") return `${label}文章`;
  if (ct === "answer") return `${label}回答`;
  if (ct === "post") return `${label}动态`;
  if (ct === "profile") return label === "未知" ? "个人主页" : `${label}主页`;
  return `${label}内容`;
}

export function categoryLabel(item) {
  if (item?.category) return item.category;
  return computeCategory(item?.platform, item?.content_type, item?.source);
}

export const escapeHtml = (t) =>
  !t
    ? ""
    : String(t).replace(/[&<>"']/g, (m) => ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;",
      })[m]);

export const formatDuration = (s) => {
  s = Math.floor(s);
  if (!s) return "0:00";
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  return h > 0
    ? `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`
    : `${m}:${String(sec).padStart(2, "0")}`;
};

export const formatDate = (d) => {
  if (!d) return "";
  const normalized =
    typeof d === "string" && /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(d.trim())
      ? `${d.trim().replace(" ", "T")}Z`
      : d;
  const dt = new Date(normalized);
  if (isNaN(dt.getTime())) return d;
  return dt.toLocaleDateString("zh-CN", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
};

export const platformLabel = (item) =>
  lookupPlatformLabel(item?.platform) || lookupPlatformLabel(item?.source) || item?.platform || item?.source || "未知";

export const contentTypeLabel = (item) => CONTENT_TYPE_LABELS[item?.content_type] || "视频";

export const isDocument = (video) => !!video && DOCUMENT_TYPES.includes(video.content_type);

export const isDocumentItem = (item) => !!item && DOCUMENT_TYPES.includes(item.content_type);

export const firstImage = (item) =>
  item?.pic || (Array.isArray(item?.images) && item.images.length > 0 ? item.images[0] : "");

export const displayTitle = (item) => item?.title || item?.description || "未命名记录";

const URL_PATTERN = /(?:feed:(?:https?:)?|https?:)\/\/[^\s"'<>\u4e00-\u9fff]+/i;
const TRAILING_PUNCT = /[。、！!？?，,；;：:」』「『~～…\s\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]+$/;

export function extractFirstUrl(text) {
  const m = (text || "").trim().match(URL_PATTERN);
  if (!m) return null;
  let cleaned = m[0];
  // Apple embeds a localized show title in the path, before the numeric ID.
  // Keep that path intact without swallowing share copy after other URLs.
  if (/^https?:\/\/podcasts\.apple\.com\//i.test(cleaned)) {
    const apple = text.trim().slice(m.index).match(/^https?:\/\/podcasts\.apple\.com\/(?:[^\s"'<>/?#]+\/)*id\d+\/?(?:[?#][^\s"'<>\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]*)?/i);
    if (apple) cleaned = new URL(apple[0]).href;
  }
  while (true) {
    let next = cleaned.replace(TRAILING_PUNCT, "");
    const closeCount = (next.match(/\)/g) || []).length;
    const openCount = (next.match(/\(/g) || []).length;
    if (next.endsWith(")") && closeCount > openCount) {
      next = next.slice(0, -1);
    }
    if (next === cleaned) return next;
    cleaned = next;
  }
}

// Collection-listing URL shapes the backend's /api/playlist/resolve can
// handle (kept in sync with platforms/collections.py COLLECTION_EXTRACTORS):
//   - Douyin user homepage:  douyin.com/user/{sec_user_id}
//   - Zhihu collection:      zhihu.com/collection/{id}
//   - Xiaohongshu profile:   xiaohongshu.com/user/profile/{userId}
//   - Xiaoyuzhou podcast:    xiaoyuzhoufm.com/podcast/{id}
//   - Apple Podcasts show:   podcasts.apple.com/.../id{id} (without ?i=episode)
//   - RSS / Atom feeds:      *.rss / *.atom / *.xml (non-sitemap) / */feed / */rss / feed:
// Used to auto-route pasted links to the picker screen instead of forcing a
// manual playlist-mode switch.
export function isCollectionUrl(url) {
  if (!url) return false;
  const trimmed = String(url).trim();
  if (/^feed:(?:https?:)?\/\//i.test(trimmed)) return true;
  let parsed;
  try {
    parsed = new URL(trimmed);
  } catch {
    return false;
  }
  const host = parsed.hostname.toLowerCase();
  const path = parsed.pathname;
  if (host === "douyin.com" || host.endsWith(".douyin.com")) {
    return /^\/user\//.test(path) && !/(?:^|[?&])(?:modal_id|aweme_id|item_ids?)=\d+/.test(parsed.search);
  }
  if (host === "zhihu.com" || host.endsWith(".zhihu.com")) {
    // 与后端 match_collection 保持一致：link.zhihu.com 是跳转/分享域名，不识别为收藏夹
    if (host.startsWith("link.")) return false;
    return /^\/collection\//.test(path);
  }
  if (host === "xiaohongshu.com" || host.endsWith(".xiaohongshu.com")) {
    // 仅纯主页链接（/user/profile/{userId} 或带尾斜杠）是列表页；
    // /user/profile/{userId}/{noteId} 是从主页复制的单条笔记链接，走单条解析。
    return /^\/user\/profile\/[^/]+\/?$/.test(path);
  }
  if (host === "xiaoyuzhoufm.com" || host.endsWith(".xiaoyuzhoufm.com")) {
    return /^\/podcast\/[^/]+\/?$/.test(path);
  }
  if (host === "podcasts.apple.com") {
    return /\/id\d+\/?$/.test(path) && !parsed.searchParams.has("i");
  }
  if (host === "youtube.com" || host.endsWith(".youtube.com") || host === "youtu.be") {
    // watch?v=...&list=... is a share of one video, not a batch import.
    return /^\/playlist\/?$/.test(path) && !!parsed.searchParams.get("list") && host !== "youtu.be";
  }
  if ((host === "github.com" || host === "gitlab.com") && /\/blob\//.test(path)) {
    return false;
  }
  if (
    host === "feeds.feedburner.com" ||
    host === "feeds2.feedburner.com" ||
    (/\.(?:rss|atom|xml)$/i.test(path) && !/sitemap/i.test(path)) ||
    /\/(?:feed|rss)\/?$/i.test(path)
  ) {
    return true;
  }
  return false;
}

// Identification is purely local. It says what we are about to try, not
// whether the origin is accessible or whether it has subtitles or media.
export function identifyLink(url) {
  if (!url) return null;
  try {
    const parsed = new URL(url.replace(/^feed:(?=https?:\/\/)/i, "").replace(/^feed:\/\//i, "https://"));
    if (!/[a-z0-9]/i.test(parsed.hostname) || !["https:", "http:"].includes(parsed.protocol) || parsed.username || parsed.password) return null;
    const host = parsed.hostname;
    const on = (...domains) => domains.some(domain => host === domain || host.endsWith(`.${domain}`));
    let label = host;
    if (on("youtube.com", "youtu.be")) label = "YouTube";
    else if (on("bilibili.com", "b23.tv")) label = "B 站";
    else if (on("douyin.com", "iesdouyin.com")) label = "抖音";
    else if (on("xiaohongshu.com", "xhslink.com", "xhslink.cn")) label = "小红书";
    else if (on("xiaoyuzhoufm.com")) label = "小宇宙";
    else if (on("podcasts.apple.com")) label = "Apple 播客";
    else if (on("zhihu.com")) label = "知乎";
    else if (on("mp.weixin.qq.com")) label = "微信公众号";
    const collection = isCollectionUrl(url);
    const short = on("b23.tv", "xhslink.com", "xhslink.cn", "v.douyin.com");
    return { label, collection, short };
  } catch {
    return null;
  }
}

export const renderInlineMarkdown = (text) => {
  if (!text) return "";
  const paragraphs = String(text).split(/\n\s*\n/).filter((p) => p.trim() !== "");
  return paragraphs
    .map((para) => {
      // Strip any pre-existing NUL chars so untrusted input can't collide
      // with the code-span placeholder tokens below.
      // eslint-disable-next-line no-control-regex
      let html = escapeHtml(para).replace(/\u0000/g, "");
      // Extract code spans first so later bold/italic regexes never reprocess
      // their contents (e.g. `chat_history_list` or `a**b**c`).
      const codeSpans = [];
       
      html = html.replace(/`([^`]+)`/g, (_, code) => {
        codeSpans.push(code);
         
        return `\u0000${codeSpans.length - 1}\u0000`;
      });
      // Non-greedy so nested formatting (**bold *italic* bold**) resolves
      // instead of the outer match swallowing everything to the last `**`.
      html = html.replace(/\*\*([\s\S]+?)\*\*/g, "<strong>$1</strong>");
      html = html.replace(/(?<!\*)\*([\s\S]+?)\*(?!\*)/g, "<em>$1</em>");
      // Alphanumeric lookbehind/lookahead (not just `_`) so snake_case
      // identifiers outside code spans aren't mangled mid-word.
      html = html.replace(/(?<![a-zA-Z0-9])_([\s\S]+?)_(?![a-zA-Z0-9])/g, "<em>$1</em>");
      // eslint-disable-next-line no-control-regex
      html = html.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${codeSpans[Number(i)]}</code>`);
      html = html.replace(/\n/g, "<br>");
      return `<p>${html}</p>`;
    })
    .join("");
};
