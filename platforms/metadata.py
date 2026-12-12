"""Platform identities for URL inference and library display.

Domain membership identifies a site, not a supported URL or a successful sample.
Keep more specific sites before their parent domains (notably Hugging Face).
"""

from __future__ import annotations

from dataclasses import dataclass

from core.net import url_has_domain


@dataclass(frozen=True)
class PlatformMetadata:
    label: str
    domains: tuple[str, ...] = ()


PLATFORMS = {
    "bilibili": PlatformMetadata("B站", ("bilibili.com", "b23.tv")),
    "youtube": PlatformMetadata("YouTube", ("youtube.com", "youtu.be")),
    "douyin": PlatformMetadata("抖音", ("douyin.com", "iesdouyin.com")),
    "xiaohongshu": PlatformMetadata("小红书", ("xiaohongshu.com", "xhslink.com", "xhslink.cn")),
    "twitter": PlatformMetadata("X", ("twitter.com", "x.com", "vxtwitter.com", "fixupx.com", "fxtwitter.com")),
    "zhihu": PlatformMetadata("知乎", ("zhihu.com",)),
    "weixin": PlatformMetadata("微信", ("weixin.qq.com",)),
    "netease": PlatformMetadata("网易云", ("music.163.com", "163cn.tv")),
    "weibo": PlatformMetadata("微博", ("weibo.com", "weibo.cn")),
    "xiaoyuzhou": PlatformMetadata("小宇宙", ("xiaoyuzhoufm.com",)),
    "kuaishou": PlatformMetadata("快手", ("kuaishou.com",)),
    "sspai": PlatformMetadata("少数派", ("sspai.com",)),
    "juejin": PlatformMetadata("掘金", ("juejin.cn",)),
    "csdn": PlatformMetadata("CSDN", ("csdn.net",)),
    "cnblogs": PlatformMetadata("博客园", ("cnblogs.com",)),
    "oschina": PlatformMetadata("开源中国", ("oschina.net",)),
    "segmentfault": PlatformMetadata("思否", ("segmentfault.com",)),
    "infoq": PlatformMetadata("InfoQ", ("infoq.cn",)),
    "36kr": PlatformMetadata("36氪", ("36kr.com",)),
    "huxiu": PlatformMetadata("虎嗅", ("huxiu.com",)),
    "thepaper": PlatformMetadata("澎湃", ("thepaper.cn",)),
    "toutiao": PlatformMetadata("头条", ("toutiao.com",)),
    "v2ex": PlatformMetadata("V2EX", ("v2ex.com",)),
    "douban": PlatformMetadata("豆瓣", ("douban.com",)),
    "tieba": PlatformMetadata("贴吧", ("tieba.baidu.com",)),
    "hupu": PlatformMetadata("虎扑", ("hupu.com",)),
    "acfun": PlatformMetadata("AcFun", ("acfun.cn",)),
    "ximalaya": PlatformMetadata("喜马拉雅", ("ximalaya.com",)),
    "ixigua": PlatformMetadata("西瓜视频", ("ixigua.com",)),
    "reddit": PlatformMetadata("Reddit", ("reddit.com", "redd.it", "v.redd.it", "i.redd.it")),
    "github": PlatformMetadata("GitHub", ("github.com", "gist.github.com")),
    "hackernews": PlatformMetadata("Hacker News", ("news.ycombinator.com",)),
    "bluesky": PlatformMetadata("Bluesky", ("bsky.app",)),
    "mastodon": PlatformMetadata("Mastodon", (
        "mastodon.social", "mstdn.social", "fosstodon.org", "hachyderm.io", "mas.to",
        "techhub.social", "infosec.exchange", "chaos.social", "fediscience.org", "pawoo.net",
        "bgme.me", "cmx.im", "mastodon.online", "mastodon.world", "mastodon.cloud",
        "universeodon.com", "social.coop", "c.im", "kolektiva.social", "defcon.social", "journa.host",
    )),
    "threads": PlatformMetadata("Threads", ("threads.net", "threads.com")),
    "instagram": PlatformMetadata("Instagram", ("instagram.com", "instagr.am")),
    "tiktok": PlatformMetadata("TikTok", ("tiktok.com",)),
    "vimeo": PlatformMetadata("Vimeo", ("vimeo.com",)),
    "twitch": PlatformMetadata("Twitch", ("twitch.tv",)),
    "dailymotion": PlatformMetadata("Dailymotion", ("dailymotion.com", "dai.ly")),
    "ted": PlatformMetadata("TED", ("ted.com",)),
    "soundcloud": PlatformMetadata("SoundCloud", ("soundcloud.com",)),
    "bandcamp": PlatformMetadata("Bandcamp", ("bandcamp.com",)),
    "niconico": PlatformMetadata("Niconico", ("nicovideo.jp",)),
    "rumble": PlatformMetadata("Rumble", ("rumble.com",)),
    "odysee": PlatformMetadata("Odysee", ("odysee.com",)),
    "vqqvideo": PlatformMetadata("腾讯视频", ("v.qq.com",)),
    "iqiyi": PlatformMetadata("爱奇艺", ("iqiyi.com",)),
    "youku": PlatformMetadata("优酷", ("youku.com",)),
    "apple_podcasts": PlatformMetadata("Apple 播客", ("podcasts.apple.com",)),
    "substack": PlatformMetadata("Substack", ("substack.com",)),
    "medium": PlatformMetadata("Medium", (
        "medium.com", "towardsdatascience.com", "betterprogramming.pub", "levelup.gitconnected.com",
        "javascript.plainenglish.io", "uxdesign.cc", "writingcooperative.com", "entrepreneurshandbook.co",
    )),
    "devto": PlatformMetadata("DEV", ("dev.to",)),
    "hashnode": PlatformMetadata("Hashnode", ("hashnode.dev", "hashnode.com")),
    "telegraph": PlatformMetadata("Telegraph", ("telegra.ph", "graph.org")),
    "telegram": PlatformMetadata("Telegram", ("t.me", "telegram.me", "telegram.dog")),
    "wikipedia": PlatformMetadata("维基百科", ("wikipedia.org",)),
    "stackoverflow": PlatformMetadata("Stack Overflow", (
        "stackoverflow.com", "stackexchange.com", "serverfault.com", "superuser.com",
        "askubuntu.com", "mathoverflow.net", "stackapps.com",
    )),
    "arxiv": PlatformMetadata("arXiv", ("arxiv.org",)),
    "discourse": PlatformMetadata("Discourse", (
        "linux.do", "discuss.huggingface.co", "community.openai.com", "meta.discourse.org",
        "discuss.python.org", "forums.swift.org", "discourse.julialang.org", "discuss.pytorch.org",
        "forum.obsidian.md", "community.cloudflare.com",
    )),
    "huggingface": PlatformMetadata("Hugging Face", ("huggingface.co",)),
    "pixiv": PlatformMetadata("Pixiv", ("pixiv.net",)),
    "artstation": PlatformMetadata("ArtStation", ("artstation.com",)),
    "flickr": PlatformMetadata("Flickr", ("flickr.com", "flic.kr")),
    "pinterest": PlatformMetadata("Pinterest", ("pinterest.com", "pin.it")),
    "tumblr": PlatformMetadata("Tumblr", ("tumblr.com",)),
    "imgur": PlatformMetadata("Imgur", ("imgur.com",)),
    "lofter": PlatformMetadata("LOFTER", ("lofter.com",)),
    "deviantart": PlatformMetadata("DeviantArt", ("deviantart.com",)),
    "rss": PlatformMetadata("RSS", ("feeds.feedburner.com", "feeds2.feedburner.com")),
    "gallery": PlatformMetadata("图集"),
    "webpage": PlatformMetadata("网页"),
    "ytdlp": PlatformMetadata("网页视频"),
    "local": PlatformMetadata("本地"),
    "unknown": PlatformMetadata("未知"),
}

# Older records and yt-dlp may use extractor keys instead of library keys.
_ALIASES = {
    "Youtube": "youtube",
    "yt-dlp": "ytdlp",
    "twitchvod": "twitch",
    "twitchclips": "twitch",
    "tedtalk": "ted",
    "applepodcasts": "apple_podcasts",
    "bilibiliaudio": "bilibili",
    "asr": "local",
}

# Keep the ordered list-of-lists interface used by library SQL filters.
PLATFORM_DOMAINS = [(key, list(site.domains)) for key, site in PLATFORMS.items() if site.domains]
PLATFORM_LABELS = {key: site.label for key, site in PLATFORMS.items()}
PLATFORM_LABELS.update({alias: PLATFORMS[key].label for alias, key in _ALIASES.items()})


def infer_platform(source_url: str | None, stored_source: str | None = None) -> str:
    for key, domains in PLATFORM_DOMAINS:
        if url_has_domain(source_url or "", *domains):
            return key
    return "local" if stored_source == "asr" else stored_source or "unknown"


def platform_label_for(key: str | None) -> str:
    base = (key or "unknown").lower().split(":", 1)[0]
    return PLATFORM_LABELS.get(base, key or "未知")
