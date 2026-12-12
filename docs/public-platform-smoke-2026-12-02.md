# 公开平台匿名实测 · 2026-12-02

在 Windows / Python 3.12 下实测 `35bbfde`，使用 yt-dlp `2026.10.26` 和 gallery-dl `1.32.20`。覆盖 README 点名的平台及解析器明确列出的媒体域名。结果适用于本机网络及所列样例。所有样例均以匿名方式访问，使用隔离的临时浏览器、数据库和下载目录。

共执行 **150 次 CLI 提取**，含更换样例和复测。以下 **68 项**覆盖平台及通用入口，其中 **44 项**至少有一个样例取得目标内容，**3 项**只取得部分信息，**21 项**未取得目标内容。另有 **5 个**公开合集通过了 Web API 列表验证。表格保留首次实测结果，修复后的结果见文末。

## 怎么判断

- **通过**表示取得样例对应的正文、字幕、歌词、图像字节或音视频字节。每行标明实际取得的内容。
- **部分**表示只取得标题、介绍、时长、装饰图或媒体容器头等信息。
- **未通过**表示本机匿名实测未取得目标内容。表中记录了 403、验证页、超时等实际结果。

单条用 CLI 命令 `uv run --no-sync python -m cli extract '<URL>' --format json -o result.json`，核对 `native_transcript`、`blocks`、`images` 及 `media_url`。文本长度是近似字符数，可能含标题、评论和换行。YouTube 和直链 MP4 用 CLI `download` 下载完整文件，并用 `ffprobe` 验证音视频流。其他媒体用 HTTP Range 或 yt-dlp `--test` 做字节抽查。字幕和歌词均来自平台，播客文本是节目说明。

## 国内视频、图文及播客

| 平台 | 实测 | 样例与结果 |
| --- | --- | --- |
| B 站 | 通过 | [视频](https://www.bilibili.com/video/BV1GJ411x7h7)：47 条带时间戳字幕，读取 MP4 样本；[分 P](https://www.bilibili.com/video/BV1GJ411x7h7?p=1)、[b23](https://b23.tv/BV1GJ411x7h7) 同样拿到 47 条。[专栏](https://www.bilibili.com/read/cv1)约 1,200 字；[动态](https://t.bilibili.com/998134289197432852)有正文及图片地址；[音频](https://www.bilibili.com/audio/au1003142)有 M4A 字节；[番剧](https://www.bilibili.com/bangumi/play/ep267851)只拿到标题、时长，无字幕，未测视频读取。另有公开视频样例返回「稿件不可见」。 |
| 抖音 | 通过 | [央视新闻样例](https://www.douyin.com/video/7477530780223180089)：匿名 Chromium 正常提取标题和媒体 URL，HTTP 206 读取 8 KiB MP4。另一条[视频](https://www.douyin.com/video/7454543581336833291)也返回媒体 URL。未拿到原生字幕。缺少与 Playwright 配套的浏览器时，同样例失败。 |
| 小红书 | 未通过 | [直链](https://www.xiaohongshu.com/discovery/item/69d9a58b0000000023012b56)没拿到笔记内容，[短链](https://xhslink.com/A/JVqtpY)和[另一短链](https://xhslink.com/6fYuSw)均提示链接失效或需登录，不能区分。未证实当前新鲜分享链接也会失败。 |
| 快手 | 未通过 | [作品直链](https://www.kuaishou.com/short-video/3x2q25eu8t7p8ig)、[另一作品](https://www.kuaishou.com/short-video/3x5pf8ia4zc76tc)、[短链](https://v.kuaishou.com/8cuNtZ)等均未提取出视频或图文。 |
| 微信公众号 | 通过 | [复旦课题组文章](https://mp.weixin.qq.com/s/1qERml0Fhb_vp6ihtNDqqA)、[微言教育文章](https://mp.weixin.qq.com/s/3R1ylE5MpL4x6W1k7zrdHA)均拿到正文，各返回 8 张图的地址。 |
| 知乎 | 未通过 | [回答](https://www.zhihu.com/question/19550691/answer/12210027)和两篇专栏样例（如[这篇](https://zhuanlan.zhihu.com/p/19528558)）均返回 HTTP 403／JS 验证。未继续走登录或验证。 |
| 网易云音乐 | 通过（歌曲歌词、播客音频） | [歌曲](https://music.163.com/song?id=186016)取得 61 行歌词，其中 60 行有时间戳，`media_url` 指向歌曲页。[不丹足球背后的故事](https://music.163.com/program?id=10109055)和[另一单集](https://music.163.com/#/dj?id=3706179315)均返回音频直链，HTTP 206 各读到 8 KiB MP3 字节。另一个播客样例找不到节目。 |
| 微博 | 通过（移动入口） | [移动版帖子](https://m.weibo.cn/detail/5345241785959974)返回 106 字帖子正文；两个 PC 样例（如[这条](https://www.weibo.com/2656274875/meziz0xkn)）触发 Sina Visitor System 验证。视频、长文未证实。 |
| 小宇宙 | 通过 | [硅谷101 E260](https://www.xiaoyuzhoufm.com/episode/6b061e841a0c5c4465c74c12)：约 3,117 字节目说明；音频地址 HTTP 206，读到 MP3 字节。节目主页列表见下。 |

## 国内技术媒体与社区

| 平台 | 实测 | 样例与结果 |
| --- | --- | --- |
| 少数派 | 通过 | [文章](https://sspai.com/post/84574)约 7,296 字及 4 个图片地址。 |
| 掘金 | 通过 | [文章](https://juejin.cn/post/7392444932964843556)约 24,888 字。 |
| CSDN | 未通过 | [官方博客文章](https://blog.csdn.net/blogdevteam/article/details/126135357)等三个样例均返回 HTTP 521。 |
| 博客园 | 通过 | [Java 线程池随笔](https://www.cnblogs.com/dolphin0520/p/3932921.html)约 17,832 字，另一篇也成功。 |
| 开源中国 | 未通过 | [新闻](https://www.oschina.net/news/504003)等三篇均进入专用适配器但没有提取到正文。 |
| SegmentFault | 通过 | [文章](https://segmentfault.com/a/1190000047736045)约 5,797 字及 9 个图片地址。 |
| InfoQ | 通过 | [文章](https://www.infoq.cn/article/AMagQR0OG5ktWENMNg1R)约 7,362 字。 |
| 36氪 | 通过 | [文章](https://www.36kr.com/p/3379953677788677)约 4,620 字。 |
| 虎嗅 | 未通过 | [文章](https://www.huxiu.com/article/4625732.html)等三个样例（含[移动版](https://m.huxiu.com/article/3879973.html?type=text)）均没有抽到正文。 |
| 澎湃新闻 | 通过 | [短讯](https://www.thepaper.cn/newsDetail_forward_34608429)返回约 104 字正文。 |
| 今日头条 | 未通过 | [样例一](https://www.toutiao.com/article/7476020957476438582/)、[样例二](https://www.toutiao.com/article/7581297159736197672/)均没有抽到正文。 |
| V2EX | 通过 | [帖子](https://www.v2ex.com/t/1000000)有正文和 20 条热门回复。 |
| 豆瓣 | 未通过 | [影评](https://movie.douban.com/review/1075691/)跳转 `sec.douban.com` 安全验证。 |
| 百度贴吧 | 未通过 | [帖子](https://tieba.baidu.com/p/6266205346)返回 HTTP 403。 |
| 虎扑 | 通过 | [普通链接](https://bbs.hupu.com/637778605.html)命中专用提取器，返回正文及图片地址；[带页码后缀](https://bbs.hupu.com/636205353-1.html)走通用网页，也拿到正文。 |
| AcFun | 通过 | [文章](https://www.acfun.cn/a/ac48981134)约 539 字和 34 个图片地址，另一篇也成功。 |

## 国际社交、出版、知识库及图集

| 平台 | 实测 | 样例与结果 |
| --- | --- | --- |
| X / Twitter | 通过（文本） | [原帖](https://x.com/BarackObama/status/896523232098078720)和 [fxtwitter](https://fxtwitter.com/BarackObama/status/896523232098078720) 返回 108 字及图片地址；另两个样例和一个 vxtwitter 链接未抽到内容。视频仍未证实。 |
| Reddit | 未通过 | [公开 AMA](https://www.reddit.com/r/IAmA/comments/z1c9z/i_am_barack_obama_president_of_the_united_states/)等三条：JSON HTTP 403，HTML 回退无内容。 |
| GitHub | 通过 | [仓库 README](https://github.com/psf/requests)、[Issue](https://github.com/psf/requests/issues/1)、[PR](https://github.com/python/cpython/pull/1)、[文件](https://github.com/psf/requests/blob/main/README.md)、[仓库 Discussion](https://github.com/vercel/next.js/discussions/12510)均返回正文。[组织级 Discussion](https://github.com/orgs/community/discussions/16925)走通用网页，拿到正文。 |
| GitHub Gist | 通过 | [Hello world](https://gist.github.com/octocat/6cad326836d38bd3a7ae)返回代码块。 |
| Hacker News | 通过 | [Dropbox 帖](https://news.ycombinator.com/item?id=8863)返回题目及 40 条评论。 |
| Bluesky | 通过 | [公开帖子](https://bsky.app/profile/bsky.app/post/3n3fbpqxoj227)返回文本及讨论，早先另一条 ID 返回 400。 |
| Mastodon | 通过 | [官方账号公开帖子](https://mastodon.social/@Mastodon/117711469137782691)返回文本及讨论。 |
| Threads | 未通过 | [公开帖链接](https://www.threads.net/@quiverquantitative/post/CzcB-Gsgqow)的当前链路最终报 `Unsupported URL`；另一条相同。 |
| Instagram | 未通过 | [图片帖](https://www.instagram.com/p/BsOGulcndj-/)无公开图片输出；[Reel](https://www.instagram.com/reel/CtO7M4MPbAT/)的公开 API 与嵌入回退都没拿到媒体。 |
| Substack | 通过 | [One Useful Thing 文章](https://www.oneusefulthing.org/p/centaurs-and-cyborgs-on-the-jagged)命中 Substack 适配器，约 11,856 字。另有样例 404。 |
| DEV Community | 通过 | [官方公告](https://dev.to/devteam/a-new-chapter-dev-is-joining-forces-with-major-league-hacking-mlh-3kfd)约 7,911 字。 |
| Hashnode | 通过 | [公开博客文章](https://nomadiq.hashnode.dev/reimagining-front-end-web-development-with-htmx-and-hyperscript)约 11,717 字；旧的主域样例返回 404。 |
| Medium | 未通过 | [公开文章链接](https://medium.com/@jeffreypbezos/no-thank-you-mr-pecker-146e3922310f)等两个样例均 HTTP 403。 |
| Telegraph | 通过 | [Telegraph API 页面](https://telegra.ph/api)约 13,000 字。 |
| Telegram | 通过 | [公开频道贴文](https://t.me/telegram/239)返回 169 字及可读的 MP4 字节。 |
| Wikipedia | 通过 | Python 条目[英文](https://en.wikipedia.org/wiki/Python_(programming_language))与[中文](https://zh.wikipedia.org/wiki/Python)均提取到正文。 |
| Stack Overflow | 通过 | [经典问答](https://stackoverflow.com/questions/11227809/why-is-processing-a-sorted-array-faster-than-processing-an-unsorted-array)取得问题、回答及代码。 |
| Stack Exchange | 通过 | [Super User #1](https://superuser.com/questions/1)取得问题及回答。 |
| arXiv | 通过 | [Attention Is All You Need](https://arxiv.org/abs/1706.03762)取得论文元数据与可读文本，约 25,561 字。 |
| Hugging Face Papers | 通过 | [同一论文](https://huggingface.co/papers/1706.03762)约 25,534 字。 |
| Discourse | 通过 | [公开主题](https://meta.discourse.org/t/discourse-new-user-guide/96331)有正文及讨论。 |
| Pixiv | 部分 | [一个样例](https://www.pixiv.net/en/artworks/46324488) 403；[另一个](https://www.pixiv.net/en/artworks/12000859)虽然返回标题和一个 `images` 项，但该地址是 `embed.pixiv.net/decorate.php`，不能算取得作品原图。 |
| ArtStation | 通过 | [项目](https://www.artstation.com/artwork/dOqA8K)有 20 个图片地址，第一张 JPEG 的 Range 请求返回真实图片字节。 |

## 视频站、音频站与通用兜底

| 平台 | 实测 | 样例与结果 |
| --- | --- | --- |
| YouTube | 通过 | [Me at the zoo](https://www.youtube.com/watch?v=jNQXAC9IVRw)取得 6 条带时间戳字幕；CLI 实际下载 475,989 字节，`ffprobe` 识别到视频、音频及 19.014 秒时长。 |
| Vimeo | 未通过 | 两条主站[样例](https://vimeo.com/56015672)提示当前客户端要登录；[播放器样例](https://player.vimeo.com/video/54469442)报 TLS 指纹拦截；未更改指纹或禁用 TLS。 |
| TikTok | 未通过 | [公开视频链接](https://www.tiktok.com/@tiktok/video/6790115005517466885)提示本机出口 IP 被拦。 |
| Twitch | 通过 | [公开 Clip](https://clips.twitch.tv/FaintLightGullWholeWheat)取得元数据和 MP4 样本；早期另一 Clip 已不可用。未测直播。 |
| Dailymotion | 通过 | [演示视频](https://www.dailymotion.com/video/x84sh87)取得标题和 MP4 样本。 |
| TED | 未通过 | [系鞋带](https://www.ted.com/talks/terry_moore_how_to_tie_your_shoes)、[学校是否扼杀创造力](https://www.ted.com/talks/ken_robinson_do_schools_kill_creativity)均在 70 秒测试上限内无结果。 |
| SoundCloud | 部分 | [样例](https://soundcloud.com/ethmusic/lostin-powers-she-so-heavy)能拿到曲目资料；试下载只产生 257 字节 MP4 系封装，未证实有可播放音频。另一首遇到 TLS 连接中断。 |
| Bandcamp | 通过 | [C418 - Sweden](https://c418.bandcamp.com/track/sweden)取得曲目资料和 MP3 样本。 |
| 喜马拉雅 | 通过 | [单集](https://www.ximalaya.com/sound/562111701)取得元数据和 M4A 样本，无原生字幕。 |
| 西瓜视频 | 未通过 | [两个样例之一](https://www.ixigua.com/6996881461559165471)提示需要 Cookie（yt-dlp 明确说明不一定是登录 Cookie），此轮未加 Cookie。 |
| Niconico | 部分 | [sm9](https://www.nicovideo.jp/watch/sm9)取得标题和时长；媒体读取未证实，采样尝试超时。 |
| Rumble | 未通过 | [公开样例](https://rumble.com/vdmum1-moose-the-dog-helps-girls-dig-a-snow-fort.html) HTTP 403。 |
| Odysee | 未通过 | [两个公开视频之一](https://odysee.com/@gardeningincanada:b/plants-i-will-never-grow-again.-the:e)解析依赖的 `api.lbry.tv` 超时。 |
| 腾讯视频 | 通过（媒体） | [样例](https://v.qq.com/x/page/q326831cny0.html)拿到 MP4 样本，但 CLI 只返回占位标题 `vqq-video video #q326831cny0`；另一有效样例也是占位标题。 |
| 爱奇艺 | 未通过 | [两个样例之一](https://www.iqiyi.com/v_19rrojlavg.html)均报 `Can't find any video`。未证实是样例下架还是上游适配问题。 |
| 优酷 | 未通过 | [两个样例之一](https://v.youku.com/v_show/id_XNjA1NzA2Njgw.html)均遇到 TLS 连接中断。 |
| Apple Podcasts | 通过（节目主页，单集结果不一） | [The Daily 主页](https://podcasts.apple.com/us/podcast/the-daily/id1200361736)拿到一期节目说明及 MP3 字节，合集有 46 项。用 Vidsight 返回的[单集链接](https://podcasts.apple.com/podcast/id1200361736?i=1000805240385)复测，标题和音频地址一致。Apple 网页上的[这期](https://podcasts.apple.com/us/podcast/the-daily/id1200361736?i=1000805147212)和[另一期](https://podcasts.apple.com/us/podcast/the-daily/id1200361736?i=1000804955547)，以及另一个节目的单集，均报「RSS 中未找到指定单集」。 |
| RSS / Atom | 通过 | [BBC RSS](https://feeds.bbci.co.uk/news/rss.xml)、[GitHub Releases Atom](https://github.com/psf/requests/releases.atom)拿到条目文本；另有样例握手或读取超时。 |
| 普通网页 | 通过 | [PEP 8](https://peps.python.org/pep-0008/)约 41,361 字；[Python.org About](https://www.python.org/about/)也返回非空数据，但混入站点导航与无脚本提示，不把它当成干净正文。 |
| 直链视频 | 通过 | [公开演示 MP4](https://www.w3schools.com/html/mov_bbb.mp4)通过真实 CLI 下载，`ffprobe` 识别视频、音频及约 10 秒时长。 |

## 真实 Web 合集入口

临时启动本机 FastAPI，向 `/api/playlist/resolve` 提交公开 URL：小宇宙《硅谷101》 **15** 项、Apple Podcasts《The Daily》 **46** 项、BBC RSS **34** 项、GitHub Releases Atom **10** 项、[YouTube 播放列表](https://www.youtube.com/playlist?list=PLillGF-RfqbbJYRaNqeUzAb7QY-IqBKRx) **17** 项，均 HTTP 200。未测试需要登录或确认匿名可见性的知乎收藏夹、小红书主页笔记列表；抖音主页列表未纳入这五个样例。

## 匿名浏览器复测

选取首轮失败、只返回部分内容或结果不稳定的 22 个样例，用新的 Chromium 会话和 Vidsight CLI 对照。同一页面返回 200 时也核对正文，Reddit 和虎嗅就曾用 200 返回验证或拦截页。

| 样例 | 新浏览器会话 | 修复后真实 CLI |
| --- | --- | --- |
| [Threads 帖子](https://www.threads.net/@quiverquantitative/post/CzcB-Gsgqow) | 跳转至 `threads.com`，正文直接可读 | 229 字符及 1 张图，读取 8 KiB JPEG 字节 |
| [Instagram 图片帖](https://www.instagram.com/p/BsOGulcndj-/) | 登录提示下方显示公开图片和帖文 | 191 字符及 1 张图，读取 8 KiB JPEG 字节 |
| [今日头条文章](https://www.toutiao.com/article/7476020957476438582/) | 同一文章重新加载后出现正文 | 962 字符、10 个正文块 |
| [Pixiv 作品](https://www.pixiv.net/en/artworks/12000859) | 安全验证页 | 普通 HTTP 回退提取到 23 字符的作品说明，装饰图已排除，作品原图未取得 |

Threads、Instagram、今日头条三个修复样例也通过了本机 Web `/api/extract` 复测，返回的正文长度与 CLI 一致。

知乎回答及专栏、豆瓣、百度贴吧、虎嗅、Medium、Vimeo、Rumble 在新浏览器会话中也显示安全验证。CSDN 返回 WAF 403，Reddit 显示网络安全拦截，小红书显示当前网络存在风险。虎嗅的 CLI 现在识别验证页，知乎的提示按实际响应报告 403 或安全验证。

西瓜视频的浏览器页面可见标题和播放量，页面提示在 App 中查看，未验证媒体。快手返回接口错误，TikTok 显示视频不可用，开源中国样例浏览器加载超时。微博桌面样例跳至账号页，移动样例本轮浏览器超时，首轮移动样例成功记录保留。
