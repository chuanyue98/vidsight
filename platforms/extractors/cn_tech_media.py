from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request  # Kept for test monkeypatching (urllib.request.build_opener)
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any, Callable

from core import SubtitleLine, VideoSummaryError, clean_text
from core.net import check_url_safety, decode_text_bytes, url_has_domain
from core.platform_errors import PlatformError

from ..base import ContentInfo, ContentItem
from ..browser_html import fetch_public_browser_html
from ..htmlblocks import (
    blocks_to_sections,
    blocks_to_text,
    html_to_blocks,
    images_from_blocks,
    markdown_to_blocks,
)
from ..media_helpers import (
    detect_html_charset,
    extract_meta_content,
    fetch_html_page,
    fetch_response,
    resolve_relative_images,
    upgrade_https,
)
from . import extract_script_json, webpage

_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_VOID_TAGS = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
)

_upgrade_https = upgrade_https
_detect_charset = detect_html_charset
_meta_content = extract_meta_content
_resolve_relative_images = resolve_relative_images


class _SelectorExtractor(HTMLParser):
    """Extract inner HTML for a simple selector: `#id`, `.class`, or `tag`."""

    def __init__(self, selector: str) -> None:
        super().__init__(convert_charrefs=False)
        self._mode = "tag"
        self._target = selector.lower()
        if selector.startswith("#"):
            self._mode = "id"
            self._target = selector[1:]
        elif selector.startswith("."):
            self._mode = "class"
            self._target = selector[1:]
        self._depth = 0
        self._skip_depth = 0
        self._found = False
        self._parts: list[str] = []

    def _matches(self, tag: str, attrs: list[tuple[str, str | None]]) -> bool:
        if self._mode == "tag":
            return tag.lower() == self._target
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if self._mode == "id":
            return attr_map.get("id") == self._target
        return self._target in attr_map.get("class", "").split()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if self._depth > 0:
            if lower in ("script", "style", "noscript"):
                self._skip_depth += 1
                return
            if self._skip_depth > 0:
                return
            self._parts.append(self.get_starttag_text() or f"<{tag}>")
            if lower not in _VOID_TAGS:
                self._depth += 1
            return
        if not self._found and self._matches(lower, attrs):
            self._found = True
            self._depth = 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._depth > 0 and self._skip_depth == 0:
            self._parts.append(self.get_starttag_text() or f"<{tag}/>")

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if self._depth <= 0 or lower in _VOID_TAGS:
            return
        if self._skip_depth > 0:
            if lower in ("script", "style", "noscript"):
                self._skip_depth -= 1
            return
        self._depth -= 1
        if self._depth > 0:
            self._parts.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if self._depth > 0 and self._skip_depth == 0:
            self._parts.append(data)

    def handle_entityref(self, name: str) -> None:
        if self._depth > 0 and self._skip_depth == 0:
            self._parts.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self._depth > 0 and self._skip_depth == 0:
            self._parts.append(f"&#{name};")

    def html(self) -> str:
        return "".join(self._parts).strip()


def _extract_by_selector(page_html: str, selector: str) -> str:
    parser = _SelectorExtractor(selector)
    parser.feed(page_html)
    parser.close()
    return parser.html()


def _http_fetch(
    url: str,
    *,
    referer: str,
    platform: str,
    raw_cookies: str | None = None,
    data: bytes | None = None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[str, str]:
    if data is not None:
        raw_bytes, final_url, _, resp_headers = fetch_response(
            url,
            referer=referer,
            headers=extra_headers,
            cookies=raw_cookies,
            cookie_platform=platform,
            data=data,
        )
        return decode_text_bytes(raw_bytes, detect_html_charset(raw_bytes, resp_headers)), final_url
    return fetch_html_page(
        url,
        referer=referer,
        headers=extra_headers,
        cookies=raw_cookies,
        cookie_platform=platform,
    )


def _nested_get(data: object, *path: str) -> Any:
    cur = data
    for key in path:
        if isinstance(cur, dict):
            cur = cur.get(key)
        else:
            return None
    return cur


@dataclass
class _ExtractedArticle:
    title: str = ""
    author: str | None = None
    owner_pic: str | None = None
    cover: str | None = None
    description: str | None = None
    content_html: str = ""
    markdown: str = ""
    external_id: str | None = None


def _extract_sspai(
    article_id: str, url: str, raw_cookies: str | None
) -> tuple[_ExtractedArticle, str] | None:
    api_url = f"https://sspai.com/api/v1/article/info/get?id={urllib.parse.quote(article_id)}&view=second"
    try:
        raw, _ = _http_fetch(api_url, referer="https://sspai.com/", platform="sspai", raw_cookies=raw_cookies)
        payload = json.loads(raw)
    except (VideoSummaryError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or payload.get("error") not in (0, None):
        return None
    data = payload.get("data")
    if not isinstance(data, dict) or not str(data.get("body") or "").strip():
        return None
    author_obj = data.get("author") if isinstance(data.get("author"), dict) else {}
    return _ExtractedArticle(
        title=clean_text(str(data.get("title") or "")),
        author=clean_text(str(author_obj.get("nickname") or "")) or None,
        owner_pic=_upgrade_https(author_obj.get("avatar")),
        cover=_upgrade_https(data.get("banner")),
        description=clean_text(str(data.get("summary") or "")) or None,
        content_html=str(data.get("body") or ""),
        external_id=str(data.get("id") or article_id),
    ), url


def _extract_infoq_api(
    article_id: str, url: str, raw_cookies: str | None
) -> _ExtractedArticle | None:
    api_url = "https://www.infoq.cn/public/v1/article/getDetail"
    try:
        raw, _ = _http_fetch(
            api_url,
            referer=url,
            platform="infoq",
            raw_cookies=raw_cookies,
            data=json.dumps({"uuid": article_id}).encode("utf-8"),
            extra_headers={"Content-Type": "application/json"},
        )
        payload = json.loads(raw)
    except (VideoSummaryError, json.JSONDecodeError):
        return None
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return None
    content_html = str(data.get("content") or "")
    if not content_html.strip():
        return None
    authors = data.get("author") if isinstance(data.get("author"), list) else []
    author_name = None
    if authors and isinstance(authors[0], dict):
        author_name = clean_text(str(authors[0].get("nickname") or "")) or None
    return _ExtractedArticle(
        title=clean_text(str(data.get("article_title") or "")),
        author=author_name,
        cover=_upgrade_https(data.get("article_cover")),
        description=clean_text(str(data.get("article_summary") or "")) or None,
        content_html=content_html,
        external_id=article_id,
    )


def _extract_state_from_html(platform: str, page_html: str) -> _ExtractedArticle:
    art = _ExtractedArticle()

    if platform == "toutiao":
        render_m = re.search(r'<script[^>]*\bid=["\']RENDER_DATA["\'][^>]*>(.*?)</script>', page_html, re.I | re.S)
        if render_m:
            try:
                decoded = urllib.parse.unquote(render_m.group(1).strip())
                payload = json.loads(decoded)
                data = payload.get("data") if isinstance(payload, dict) else None
                if isinstance(data, dict):
                    media_user = data.get("mediaUser") if isinstance(data.get("mediaUser"), dict) else {}
                    art.title = clean_text(str(data.get("title") or ""))
                    art.author = clean_text(str(media_user.get("screenName") or data.get("source") or "")) or None
                    art.cover = _upgrade_https(data.get("posterUrl"))
                    art.content_html = str(data.get("content") or "")
                    return art
            except (json.JSONDecodeError, TypeError):
                pass

    state_prefixes: dict[str, tuple[str, ...]] = {
        "juejin": (r"window\.__NUXT__\s*=\s*",),
        "36kr": (r"window\.initialState\s*=\s*", r"window\.__INITIAL_STATE__\s*=\s*"),
        "huxiu": (r"window\.__INITIAL_STATE__\s*=\s*",),
        "thepaper": (r'<script[^>]*\bid=["\']__NEXT_DATA__["\'][^>]*>',),
        "infoq": (r'<script[^>]*\bid=["\']__NEXT_DATA__["\'][^>]*>', r"window\.__INITIAL_STATE__\s*=\s*"),
        "toutiao": (r"window\.__INITIAL_STATE__\s*=\s*",),
    }
    for prefix in state_prefixes.get(platform, ()):
        state = extract_script_json(page_html, prefix)
        if not isinstance(state, dict):
            continue
        if platform == "36kr":
            data = _nested_get(state, "articleDetail", "articleDetailData", "data") or state.get("article")
            if isinstance(data, dict):
                user = data.get("user") or data.get("authorInfo") or {}
                art.title = clean_text(str(data.get("widgetTitle") or data.get("title") or ""))
                art.author = clean_text(str((user.get("name") if isinstance(user, dict) else "") or "")) or None
                art.cover = _upgrade_https(data.get("widgetImage") or data.get("cover"))
                art.description = clean_text(str(data.get("summary") or "")) or None
                art.content_html = str(data.get("widgetContent") or data.get("content") or "")
        elif platform == "huxiu":
            data = _nested_get(state, "articleDetail", "articleDetail") or state.get("articleDetail")
            if isinstance(data, dict):
                user = data.get("user_info") if isinstance(data.get("user_info"), dict) else {}
                art.title = clean_text(str(data.get("title") or ""))
                art.author = clean_text(str(user.get("username") or data.get("author") or "")) or None
                art.owner_pic = _upgrade_https(user.get("avatar"))
                art.cover = _upgrade_https(data.get("pic_path"))
                art.description = clean_text(str(data.get("summary") or "")) or None
                art.content_html = str(data.get("content") or "")
        elif platform == "thepaper":
            data = (
                _nested_get(state, "props", "pageProps", "detailData", "contentDetail")
                or _nested_get(state, "props", "pageProps", "contentDetail")
            )
            if isinstance(data, dict):
                author_info = data.get("authorInfo") if isinstance(data.get("authorInfo"), dict) else {}
                art.title = clean_text(str(data.get("name") or data.get("title") or ""))
                art.author = clean_text(str(author_info.get("sname") or data.get("author") or "")) or None
                art.cover = _upgrade_https(data.get("pic") or data.get("sharePic"))
                art.description = clean_text(str(data.get("summary") or "")) or None
                art.content_html = str(data.get("content") or "")
        elif platform == "juejin":
            data = _nested_get(state, "state", "article", "articleInfo") or _nested_get(state, "article_info")
            if isinstance(data, dict):
                info = data.get("article_info") if isinstance(data.get("article_info"), dict) else data
                author_info = data.get("author_user_info") if isinstance(data.get("author_user_info"), dict) else {}
                art.title = clean_text(str(info.get("title") or ""))
                art.author = clean_text(str(author_info.get("user_name") or "")) or None
                art.cover = _upgrade_https(info.get("cover_image"))
                art.description = clean_text(str(info.get("brief_content") or "")) or None
                art.content_html = str(info.get("content") or "")
                art.markdown = str(info.get("mark_content") or "")
        elif platform in ("infoq", "toutiao"):
            data = (
                _nested_get(state, "props", "pageProps", "article")
                or _nested_get(state, "article")
                or _nested_get(state, "data")
            )
            if isinstance(data, dict):
                art.title = clean_text(str(data.get("article_title") or data.get("title") or ""))
                art.author = clean_text(str(data.get("author") or data.get("source") or "")) or None
                art.cover = _upgrade_https(data.get("article_cover") or data.get("cover") or data.get("posterUrl"))
                art.content_html = str(data.get("content") or "")
        if art.content_html or art.markdown:
            break
    return art


@dataclass(frozen=True)
class SiteConfig:
    platform: str
    domains: tuple[str, ...]
    url_re: re.Pattern[str]
    referer: str
    default_title: str
    content_selectors: tuple[str, ...]
    title_selectors: tuple[str, ...] = ("h1",)
    author_selectors: tuple[str, ...] = ()
    api_fetcher: Callable[[str, str, str | None], tuple[_ExtractedArticle, str] | None] | None = None


SITES: tuple[SiteConfig, ...] = (
    SiteConfig(
        platform="sspai",
        domains=("sspai.com",),
        url_re=re.compile(r"/post/(\d+)"),
        referer="https://sspai.com/",
        default_title="少数派文章",
        content_selectors=(".wangEditor-txt", ".article-content", "article"),
        title_selectors=(".article-title", "h1"),
        author_selectors=(".nickname", ".author-name"),
        api_fetcher=_extract_sspai,
    ),
    SiteConfig(
        platform="juejin",
        domains=("juejin.cn",),
        url_re=re.compile(r"/post/(\d+)"),
        referer="https://juejin.cn/",
        default_title="掘金文章",
        content_selectors=("#article-root", ".markdown-body", "article"),
        title_selectors=(".article-title", "h1"),
        author_selectors=(".username", ".author-name"),
    ),
    SiteConfig(
        platform="csdn",
        domains=("blog.csdn.net",),
        url_re=re.compile(r"/article/details/(\d+)"),
        referer="https://blog.csdn.net/",
        default_title="CSDN 博客",
        content_selectors=("#content_views", "#article_content", "article"),
        title_selectors=("#articleContentId", ".title-article", "h1"),
        author_selectors=(".follow-nickName",),
    ),
    SiteConfig(
        platform="cnblogs",
        domains=("cnblogs.com",),
        url_re=re.compile(r"/(?:p|articles|archive/\d+/\d+/\d+)/([A-Za-z0-9_-]+)"),
        referer="https://www.cnblogs.com/",
        default_title="博客园随笔",
        content_selectors=("#cnblogs_post_body", ".postBody", "article"),
        title_selectors=("#cb_post_title_url", ".postTitle", "h1"),
        author_selectors=("#Header1_HeaderTitle",),
    ),
    SiteConfig(
        platform="oschina",
        domains=("oschina.net", "my.oschina.net"),
        url_re=re.compile(r"/(?:news|blog)/(\d+)"),
        referer="https://www.oschina.net/",
        default_title="开源中国文章",
        content_selectors=(".article-detail", "#articleContent", ".content", "article"),
        title_selectors=(".article-box__title", "h1"),
        author_selectors=(".article-box__meta", ".user-name"),
    ),
    SiteConfig(
        platform="segmentfault",
        domains=("segmentfault.com",),
        url_re=re.compile(r"/a/([A-Za-z0-9]+)"),
        referer="https://segmentfault.com/",
        default_title="思否文章",
        content_selectors=("article", ".article-content"),
        title_selectors=("h1",),
        author_selectors=(".author",),
    ),
    SiteConfig(
        platform="infoq",
        domains=("infoq.cn", "xie.infoq.cn"),
        url_re=re.compile(r"/article/([A-Za-z0-9_-]+)"),
        referer="https://www.infoq.cn/",
        default_title="InfoQ 文章",
        content_selectors=(".article-main", ".article-content", "article"),
        title_selectors=(".article-title", "h1"),
        author_selectors=(".author-name",),
    ),
    SiteConfig(
        platform="36kr",
        domains=("36kr.com",),
        url_re=re.compile(r"/p/(\d+)"),
        referer="https://36kr.com/",
        default_title="36氪文章",
        content_selectors=(".articleDetailContent", ".common-width", "article"),
        title_selectors=(".article-title", "h1"),
        author_selectors=(".article-author-name",),
    ),
    SiteConfig(
        platform="huxiu",
        domains=("huxiu.com",),
        url_re=re.compile(r"/article/(\d+)"),
        referer="https://www.huxiu.com/",
        default_title="虎嗅文章",
        content_selectors=(".article__content", "#article-content", "article"),
        title_selectors=(".article__title", "h1"),
        author_selectors=(".article__author",),
    ),
    SiteConfig(
        platform="thepaper",
        domains=("thepaper.cn",),
        url_re=re.compile(r"/newsDetail_forward_(\d+)"),
        referer="https://www.thepaper.cn/",
        default_title="澎湃新闻",
        content_selectors=(".news_txt", ".news_part", "article"),
        title_selectors=(".news_title", "h1"),
        author_selectors=(".news_about",),
    ),
    SiteConfig(
        platform="toutiao",
        domains=("toutiao.com",),
        url_re=re.compile(r"/(?:article/|i)(\d+)"),
        referer="https://www.toutiao.com/",
        default_title="今日头条文章",
        content_selectors=("article", ".article-content", ".syl-article-base"),
        title_selectors=("h1",),
        author_selectors=(".article-meta",),
    ),
)


def _match_site(url: str) -> tuple[SiteConfig, str] | None:
    try:
        path = urllib.parse.urlparse(url).path
    except ValueError:
        return None
    for cfg in SITES:
        if url_has_domain(url, *cfg.domains):
            m = cfg.url_re.search(path)
            if m:
                return cfg, m.group(1)
    return None


def match(url: str) -> bool:
    return _match_site(url) is not None


def _article_from_html(cfg: SiteConfig, page_html: str) -> _ExtractedArticle:
    art = _extract_state_from_html(cfg.platform, page_html)
    if not art.content_html.strip() and not art.markdown.strip():
        for selector in cfg.content_selectors:
            art.content_html = _extract_by_selector(page_html, selector)
            if art.content_html:
                break
    return art


def extract(url: str, raw_cookies: str | None = None) -> ContentItem:
    check_url_safety(url)
    matched = _match_site(url)
    if not matched:
        raise VideoSummaryError("未能识别的中文科技/资讯文章链接。")
    cfg, article_id = matched

    final_url = url
    art: _ExtractedArticle | None = None
    if cfg.api_fetcher is not None:
        api_res = cfg.api_fetcher(article_id, url, raw_cookies)
        if api_res is not None:
            art, final_url = api_res

    page_html = ""
    browser_error = None
    if art is None:
        page_html, final_url = _http_fetch(
            url, referer=cfg.referer, platform=cfg.platform, raw_cookies=raw_cookies
        )
        if cfg.platform == "huxiu" and _meta_content(page_html, "aliyun_waf_aa") and "滑动验证页面" in page_html:
            raise PlatformError("verification_required", "虎嗅返回了访问验证页面，当前请求没有取得文章正文。")
        art = _article_from_html(cfg, page_html)

        if not art.content_html.strip() and not art.markdown.strip() and cfg.platform == "toutiao":
            public_url = f"https://www.toutiao.com/article/{article_id}/"
            try:
                rendered_html, _ = fetch_public_browser_html(
                    public_url, hosts=("www.toutiao.com",), rendered_selector="article.syl-article-base"
                )
                rendered = _article_from_html(cfg, rendered_html)
                if rendered.content_html.strip() or rendered.markdown.strip():
                    art, page_html, final_url = rendered, rendered_html, public_url
            except VideoSummaryError as exc:
                browser_error = exc

        if not art.content_html.strip() and not art.markdown.strip() and cfg.platform == "infoq":
            infoq_art = _extract_infoq_api(article_id, final_url, raw_cookies)
            if infoq_art is not None:
                art = infoq_art

        if not art.title:
            for sel in cfg.title_selectors:
                raw_t = _extract_by_selector(page_html, sel)
                if raw_t:
                    art.title = clean_text(raw_t)
                    break
        if not art.title:
            art.title = clean_text(str(_meta_content(page_html, "og:title") or ""))
        if not art.title:
            title_m = _TITLE_RE.search(page_html)
            art.title = clean_text(title_m.group(1)) if title_m else ""

        if not art.author:
            art.author = clean_text(str(_meta_content(page_html, "author") or "")) or None
        if not art.author:
            for sel in cfg.author_selectors:
                raw_a = _extract_by_selector(page_html, sel)
                if raw_a:
                    art.author = clean_text(raw_a) or None
                    break
        if not art.author and cfg.platform == "cnblogs":
            segs = [s for s in urllib.parse.urlparse(final_url).path.split("/") if s]
            if segs:
                art.author = segs[0]

        if not art.cover:
            art.cover = _upgrade_https(_meta_content(page_html, "og:image"))
        if not art.description:
            art.description = clean_text(
                str(_meta_content(page_html, "og:description") or _meta_content(page_html, "description") or "")
            ) or None

    blocks: list[dict[str, Any]] = []
    if art.content_html.strip():
        resolved_html = _resolve_relative_images(art.content_html, final_url)
        blocks = html_to_blocks(resolved_html)
    elif art.markdown.strip():
        blocks = markdown_to_blocks(art.markdown, base_url=final_url)

    if page_html and not blocks:
        extracted = webpage._extract_with_trafilatura(page_html, final_url)
        if extracted:
            tr_blocks = html_to_blocks(_resolve_relative_images(extracted, final_url))
            tr_text = blocks_to_text(tr_blocks)
            if not webpage._is_empty_or_blocked(tr_text, page_html, {"title": art.title}):
                blocks = tr_blocks

    for block in blocks:
        if block.get("type") == "image" and isinstance(block.get("src"), str):
            block["src"] = _upgrade_https(block["src"]) or block["src"]

    content_text = blocks_to_text(blocks)
    webpage._raise_for_volcengine_check(content_text, art.title, page_html)
    images = images_from_blocks(blocks)
    if not content_text and not images:
        message = f"未能从 {cfg.platform} 页面提取到文章正文。"
        if browser_error is not None:
            raise VideoSummaryError(f"{message} 浏览器回退: {browser_error}") from browser_error
        raise VideoSummaryError(message)

    title = art.title or cfg.default_title
    ext_id = art.external_id or article_id
    sections = blocks_to_sections(blocks)

    info = ContentInfo(
        title=title,
        content_type="article",
        external_id=ext_id,
        author=art.author,
        owner=art.author,
        owner_pic=art.owner_pic,
        description=art.description,
        pic=art.cover or (images[0] if images else None),
        embed_url=final_url,
        metadata={"article_id": ext_id, "sections": sections},
    )
    return ContentItem(
        platform=cfg.platform,
        info=info,
        source_url=final_url,
        media_url=final_url,
        embed_url=final_url,
        images=images or None,
        blocks=blocks or None,
        transcript=[SubtitleLine(start=0, end=0, text=content_text or title)],
        transcript_source="text",
        requires_asr=False,
    )
