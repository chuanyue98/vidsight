# 产品定位与外部参考资料

本文档记录团队做产品/技术决策时依赖的背景信息（定位判断、可参考/可复用的外部项目），
放在仓库里而不是个人笔记，是为了让任何协作者（不论用什么 AI 工具或模型）都能看到同样的上下文。

## 产品定位（2026-06-21 确认）

Vidsight 保持定位为 **本地优先的「内容 URL → 转写/提取 → LLM 总结 → 可搜索知识库」工具**。
解析 URL 只是流程中的一步，不是产品本身。

明确否决过的方向：转型做通用「万能解析」工具。那一层已经被 yt-dlp / cobalt / Jina Reader /
Firecrawl 等工具做烂了，是 Vidsight 护城河最浅的地方。

**真正的护城河在"解析之后"**，重点投入以下三点：

1. **本地优先 / 隐私** — 内容库保存在本机，本地 ASR 和抽取式摘要可离线运行；配置 LLM API 或云端 ASR 后，相应文本或媒体会发送给所选服务商。
2. **难啃的中文平台** — 抖音图文、小红书、知乎、微信公众号、网易云歌词：这些平台有登录态/签名/反爬门槛，
   正是 yt-dlp / Jina / Firecrawl 的盲区。目前已验证可以搞定。
3. **多模态统一入库** — 视频→ASR、图文→区块、文章→正文、歌曲→带时间戳歌词，最终都落成同一种记录结构，
   走同一套总结/搜索流程。

**已知最接近的竞品**：**ContentRemixAgent**（MediaCrawlerPro 组织 README 里提到）——多平台解析 →
视频转文字 →"爆款元素拆解" → 分析报告（FastAPI + LangGraph + React）。流程和我们很像，但是云端
Agent + 面向创作者"抄爆款"的定位。我们的差异化仍然是本地优先/隐私 + 面向个人可搜索知识库（不是
面向创作者的内容 remix）。

**应用方式**：新增平台适配器时，交付物应该是一条能直接喂给总结/知识库的规范化记录，而不只是一个媒体
URL。具体可参考/复用哪些开源项目见下节。

## 平台抓取参考工具

添加或修复 `platforms/` 下的平台适配器时，优先参考/复用这些项目，而不是从零逆向。

**用于查最新接口 / 签名 / 字段结构（读源码用）：**

- **yt-dlp** — https://github.com/yt-dlp/yt-dlp — 已经是依赖（`platforms/ytdlp.py` 兜底）。
  1800+ 站点，具体逻辑看 `yt_dlp/extractor/` 下对应平台文件。任何想转型"万能解析"的方向在覆盖率上
  都打不过它。
- **MediaCrawler** — https://github.com/NanmiCoder/MediaCrawler — 中文社交平台
  （抖音/小红书/B站/快手/微博/知乎），是签名算法（a_bogus 等）和 JSON 字段结构最新的参考来源。
  用这个开源版看代码。
- **MediaCrawlerPro** — https://github.com/MediaCrawlerPro — 付费/私有 Pro 分支（除 `.github`
  外源码不可读，只能借鉴架构思路）。仓库列表与相关度：
  - **CookieBridge**（浏览器扩展 + Server，自动同步浏览器 Cookie）——最相关：可以替代我们手动维护
    `*_cookies.txt` / 手工传 Cookie 的方式，思路值得抄到 `platforms/`（douyin/xhs/zhihu）里，
    解决登录态摩擦。
  - **SignSrv** —— 把签名逻辑（a_bogus/x-bogus）抽成独立底层服务，是 `platforms/signing.py` 里
    可插拔 `sign()` 步骤的参考模型。
  - **ContentRemixAgent** —— 最接近的竞品（见上节）。
  - 其余：**MediaCrawlerPro-Python**（重构版，无 playwright，多账号+代理）、**Downloader**
    （全栈）、**Golang**（xhs，WIP）、**PicTacticAgent**（AI 图片生成，不相关）。
- **lux**（iawia002）、**you-get** —— 其他值得交叉核对的中文多站点下载器。
- **BibiGPT-v1** — https://github.com/JimmyLv/BibiGPT-v1 — bibigpt.co 的开源 v1（v2 未开源）。
  验证于 2026-07：比宣传的窄很多，`lib/` 只有 B站 + YouTube 字幕获取（抖音/小红书/播客是 v2 专属）。
  它的 B站流程（`x/web-interface/view` → `x/player/v2?aid&cid` + SESSDATA）和
  `platforms/extractors/bilibili.py` 现在用的是同一套，没有新东西。仍值得看的是：prompt 模板
  （`lib/openai/prompt.ts` ——"## Summary / ## Highlights" 模板、`- seconds - [point]` 时间戳
  格式、emoji/大纲/详细度参数）和按 videoId 做 Upstash 缓存的模式。可以跳过它的转写压缩代码
  （`getSmallSizeTranscripts` 为了塞进 GPT-3.5 的 4k 上下文随机丢掉一半行，现代大上下文模型下已过时）。
- **bilibili-rag** — https://github.com/via007/bilibili-rag — B站收藏夹 → ASR → ChromaDB →
  RAG 对话问答（FastAPI + Next.js，1.2k★，记录于 2026-07-17）。整体是云端 DashScope ASR + 向量
  RAG，和本项目本地优先的定位不符，不整体照搬；但有两处可复用的技术点：
  - `app/services/wbi.py` —— WBI 签名（mixin-key + `w_rid`/`wts`）。目前用不上，留作备用。
    **字幕现状（验证于 2026-10-02）**：`x/player/v2` 和它的新版 `x/player/wbi/v2` 都只对登录用户
    返回字幕（匿名时 `need_login_subtitle: true` + 空列表，见
    [bilibili-API-collect #778](https://github.com/SocialSisterYi/bilibili-API-collect/issues/778)、
    yt-dlp PR #11708）。现在改走弹幕元数据接口
    `x/v2/dm/view?type=1&oid={cid}&pid={aid}`：匿名、无签名、无 Cookie，返回同样的
    `data.subtitle.subtitles` 结构（含 `ai-zh` AI 字幕），字幕 JSON 也能匿名下载。实测热门榜 8 个视频
    7 个拿到字幕（另 1 个本身无字幕）。这个接口没有官方文档；哪天它也要求登录，备选是 `wbi/v2` +
    `SESSDATA` Cookie（但产品上倾向不让用户配 Cookie）。`x/web-interface/view` 目前仍未签名可用。
  - `app/services/asr.py` 里的音频 403 兜底：cookie 下载 → ffmpeg 转码 → 上传转写，思路和下面
    抖音的无签名兜底一致，用于 B 站音频直链不可达的情况。

**可以直接当 fallback / 库用（不只是参考）：**

- **Jina Reader** — `https://r.jina.ai/<url>` → 干净的 Markdown；给我们没有特殊适配的文章/网站用，
  接入成本很低。
- **Firecrawl** — URL/站点 → LLM 友好的结构化内容（商业 API）；不支持的站点的 fallback。
- **trafilatura / Mozilla Readability / newspaper3k** — 本地正文提取库。
- **defuddle**（kepano，Obsidian 创始人）— https://github.com/kepano/defuddle —— Obsidian Web
  Clipper 背后的正文提取引擎，据称比 trafilatura 在现代页面上效果更好。**JS/npm 库** —— Python
  后端要调用的话得起一个小 node 脚本（前端本来就带 node 环境）。如果以后要做通用文章 fallback，这个
  是第一候选（但按上面的产品定位，通用文章永远只是 fallback，不是产品本身）。
- **cobalt.tools**、**gallery-dl** —— 媒体/图集下载器。

**说明：** Jina/Firecrawl/yt-dlp 在需要登录态的中文平台（抖音图文、小红书、微信公众号、网易云歌词）
上都比较弱——这个缺口正是 Vidsight 的优势所在，所以这些平台继续手写适配（见 `platforms/douyin.py`、
`netease.py`）。

**抖音现状（验证于 2026-07-05）：** web 详情接口（`/aweme/v1/web/aweme/detail/`）在没有有效
`a_bogus` 签名时会返回**空 body**——Cookie（新鲜 ttwid、合成的 verifyFp/msToken）都没用。可用的无签名
兜底：匿名分享页 `https://www.iesdouyin.com/share/video/{aweme_id}/`，在
`window._ROUTER_DATA` → `loaderData["video_(id)/page"].videoInfoRes.item_list[0]` 里能拿到
和 `aweme_detail` 兼容的数据结构；里面的 `playwm` URL 会 302 到可下载的 mp4。已经实现为
`platforms/extractors/douyin.py` 的兜底逻辑（PR #31）。如果分享页也收紧了，就得在
`platforms/signing.py` 那个 seam 里接一个真正的 a_bogus 签名器（MediaCrawler 有参考实现）。

**抖音单视频现状（验证于 2026-10-03）：** 上面两条无签名路径都已失效。分享页从 2026-08 起只回
空壳（没有 `videoInfoRes`）；匿名 ttwid 调详情接口从 2026-09 起被边缘网关 **ArgusSecurityPlugin**
直接 403：缺 uifid 时响应体是 `Blocked by ArgusSecurityPlugin Uifid Not Found`，补了 uifid 后变成
`... Signature Not Found`。后者容易误判成 a_bogus 问题，其实是缺 `x-tt-argus` 头。
MediaCrawler 的修法（`cf513e7` 补 `uifid`/`verifyFp`/`fp` 参数、`380b426` 补 `x-tt-argus: 1`
头，参考 f2 issue #443）是叠加在它**已有的 a_bogus 签名 + 真浏览器 Cookie** 之上的。我们这边匿名
ttwid 加上这些参数和头、甚至用旧的完整登录 Cookie，实测仍然 `Signature Not Found`，而且据反馈 UIFID
很快就过期，所以没走这条路。
现在的方案：`fetch_detail` 先走两条 HTTP 路径，都失败后用 Playwright 无头浏览器打开
`douyin.com/video/{id}`，直接截获页面自己发出的 detail 响应（`fetch_detail_from_browser`），
签名、uifid、Argus 头都由抖音自己的 JS 补齐，匿名即可，每次约 3–7 秒。**坑**：UA 必须和浏览器真实平台
一致。在 Linux Chromium 上伪装 Windows UA，detail 会返回 200 空体；所以用浏览器原生 UA，只把
`HeadlessChrome` 换成 `Chrome`。

**抖音用户主页视频列表（验证于 2026-08-09）：** 用户主页/用户分享页会返回 `_$jsvmprt` JS-VM
反爬壳，`/aweme/v1/web/aweme/post/` 无签名返回空体（需要 `a_bogus`），yt-dlp 也不支持
`/user/` 链接。已实现的方案：可选依赖 **Playwright 无头浏览器** —— 让 Chromium 运行抖音自己的
JS（自动算 a_bogus/msToken、过反爬壳），再从页面上下文内 `fetch` 翻页 `/aweme/v1/web/aweme/post/`
（`max_cursor` 循环直到 `has_more=false`）。实测匿名可拿全量列表；`platforms/cookies.py` 里的
登录 Cookie 会注入浏览器上下文，用于私密/超长列表。接进 `match_collection`/`extract_collection`
（`platforms/extractors/douyin.py`），首页「播放列表/收藏夹」模式可直接用。若哪天匿名接口开始拒
绝页面内请求，再考虑在 `platforms/signing.py` seam 里接真实 a_bogus 签名器（MediaCrawler 有参考实现）。

**为什么要留这些参考**：抖音/小红书这类平台的 web 接口和签名经常变，这些项目会持续跟进当前可用的
接口，省得我们每次都从零逆向。

**怎么用**：改平台适配器之前，先看 yt-dlp/MediaCrawler 对应平台的详情/播放地址接口是怎么处理的；
遇到我们没有专门适配的通用文章/网站，Jina Reader fallback 通常就够了。

## 收藏夹/播放列表批量导入（2026-07-21 新增）

`platforms/collections.py` 提供一个通用的"一个链接 → 一批 URL"注册表（`COLLECTION_EXTRACTORS`），
和 `resolver.py` 的 match/extract 单条模式并列。任一平台适配器只要实现
`match_collection(url)` + `extract_collection(url, raw_cookies=None) -> list[dict]`（返回形状同
`ytdlp.extract_playlist`：`{title, url, duration, thumbnail, platform}`），就能接入
`/api/playlist/resolve` → 首页"播放列表/收藏夹"模式那套现成的"解析列表 → 勾选 → 批量解析"UI
（`HomeScreen.vue` + `ProcessingPanel.startBatchParse`），不需要新写任何前端或 job 队列代码——
批量解析本质就是把选中的 URL 逐条丢回已有的单条解析流水线，天然带限速（顺序执行）和断点续传
（每条走独立 job）。

已实现：`platforms/extractors/zhihu.py` 的知乎收藏夹（`extract_collection`），走
`GET /api/v4/collections/{id}/items?offset&limit=20`，`paging.is_end` 翻页；每条 `content.type`
为 `answer`/`article` 才转成 URL 塞回现有的单条抓取逻辑，`pin`(想法)/`zvideo` 没有对应的正文
提取器，先跳过。**注意**：这个 JSON 字段形状是根据 RSSHub `lib/routes/zhihu/collection.ts` 和公开
知乎 API v4 资料推出来的，没有用真实登录态账号跑通验证过——如果字段名对不上（比如 `content.id`/
`content.question.id` 不是这个路径），第一步应该是拿真实 Cookie 抓一次
`https://www.zhihu.com/api/v4/collections/{id}/items?offset=0&limit=20` 的原始响应，照着调整
`zhihu.collection_entry_from_item()`。

后续加别的平台收藏夹（B站收藏夹、小红书收藏），照抄这个模式：在对应 extractor 里加
`match_collection`/`extract_collection`，然后把模块加进 `COLLECTION_EXTRACTORS` 列表即可，
UI 和批量解析管线不用动。

### X/Twitter 收藏（点赞/书签）—— 调研中，未实现（2026-07-21）

跟知乎/B站不一样，X 这边**没有公开的收藏夹概念**，只有两种私有列表：

- **书签（Bookmarks）**：永远私有，只能拿自己账号的，没法看别人的。
- **点赞（Likes）**：2023 年后 X 要求登录才能看任何内容，所以也得带自己的登录态。

两者都要走 X 内部 GraphQL 接口（`https://x.com/i/api/graphql/{queryId}/{Bookmarks|Likes}`），
需要真实的 `auth_token` + `ct0` Cookie，外加一个**会不定期轮换**的 `queryId` 哈希——这个值一变
接口就直接 404/失效，X 换它的频率明显比知乎折腾反爬更勤，属于专门针对爬虫的措施。

**参考项目**（都是 Python，都支持 cookie 认证）：
- **twscrape**（vladkens）—— pip 库，2.6k star，维护活跃（2026-06 仍有发版）。`api.bookmarks(limit=20)`
  是一等公民方法，点赞倒是没看到专门封装。queryId 怎么处理的没细查。
- **tweethoarder**（tfriedel）—— CLI 归档工具，`sync likes`/`sync bookmarks` 都是一等公民命令。
  最值钱的是它会解析 Twitter 前端 JS bundle **动态发现**当前 queryId，而不是硬编码——这个思路
  直接解决了"queryId 轮换导致接口失效"的问题，值得抄。项目本身小（issue 只有 2 条，都跟本话题
  无关），没法从 issue 数量判断风险高低。

**账号风险是真实存在的，不是猜的**：twscrape 的 [issue #175](https://github.com/vladkens/twscrape/issues/175)
里有用户反馈，账号密码登录 + 定时脚本跑了大概一个月，账号陆续被"de-authenticated"（登录态失效），
调低脚本频率也没用，社区没人给出确切解法。**结论：真要做，配一个不那么在乎的小号 Cookie 去跑，
别用主力账号**——这条比知乎/B站的 Cookie 风险高一档。

**怎么用**：如果以后要实现，优先照抄 tweethoarder 的 queryId 动态发现思路自己用 urllib 重写（跟
`platforms/` 下其它适配器一样零第三方爬虫依赖的风格一致），而不是直接依赖 twscrape——这样接口一变
不用等别人更新依赖库。按 `match_collection`/`extract_collection` 的模式接进
`platforms/extractors/twitter.py`。目前只做到调研这一步，接口细节（queryId 当前值、返回 JSON
形状、分页 cursor 字段名）都还没抓包验证过。
