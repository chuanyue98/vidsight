from __future__ import annotations

import html as html_module
import re
import urllib.error
import urllib.parse
import urllib.request

from core import SubtitleLine, VideoSummaryError, clean_text
from core.net import (
    MAX_TEXT_FETCH_BYTES,
    check_url_safety,
    decode_text_bytes,
    read_limited_response_bytes,
    url_has_domain,
)

from ..base import ContentInfo, ContentItem
from ..htmlblocks import (
    blocks_to_sections,
    blocks_to_text,
    html_to_blocks,
    images_from_blocks,
)

_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_SCRIPT_RE = re.compile(r"<script\b[^>]*>.*?</script>", re.I | re.S)
_STYLE_RE = re.compile(r"<style\b[^>]*>.*?</style>", re.I | re.S)
_JS_CONTENT_RE = re.compile(r"<div[^>]*\bid=(['\"]?)js_content\1[^>]*>", re.I)
_DIV_TOKEN_RE = re.compile(r"<(/?)div\b", re.I)
_ACTIVITY_NAME_RE = re.compile(r"<h1[^>]*\bid=(['\"]?)activity-name\1[^>]*>(.*?)</h1>", re.I | re.S)
_NICKNAME_RE = re.compile(r'var nickname\s*=\s*(?:htmlDecode\()?"((?:[^"\\]|\\.)*)"\)?')
_META_TAG_RE = re.compile(r"<meta\b([^>]*)>", re.I)
_META_PROP_RE = re.compile(r"""\bproperty\s*=\s*(?:["']([^"']+)["']|([^\s>]+))""", re.I)
_META_CONTENT_RE = re.compile(r"""content\s*=\s*(?:["']([^"']*)["']|([^\s>]+))""", re.I)


def match(url: str) -> bool:
    return url_has_domain(url, "mp.weixin.qq.com")


def extract(url: str) -> ContentItem:
    page_html, final_url = fetch_page(url)

    content_html = slice_js_content(page_html)
    if content_html is None:
        raise VideoSummaryError("未能从公众号页面中提取正文内容，文章可能已删除或需要验证。")

    blocks = html_to_blocks(content_html)
    if not blocks:
        raise VideoSummaryError("公众号正文为空，可能是纯图片/视频推文或需要登录查看。")

    content_text = blocks_to_text(blocks)
    sections = blocks_to_sections(blocks)
    images = images_from_blocks(blocks)

    title = clean_text(meta_content(page_html, "og:title") or article_title(page_html) or "") or "公众号文章"
    desc = clean_text(meta_content(page_html, "og:description") or "")
    author = account_name(page_html)
    article_id = parse_article_id(final_url) or "weixin"
    pic = meta_content(page_html, "og:image") or (images[0] if images else None)
    if isinstance(pic, str) and pic.startswith("http://"):
        pic = "https://" + pic[len("http://") :]

    info = ContentInfo(
        title=title,
        content_type="article",
        external_id=article_id,
        author=author,
        owner=author,
        description=desc or None,
        pic=pic,
        embed_url=final_url,
        metadata={"article_id": article_id, "sections": sections},
    )

    return ContentItem(
        platform="weixin",
        info=info,
        source_url=final_url,
        media_url=final_url,
        embed_url=final_url,
        images=images or None,
        blocks=blocks or None,
        transcript=[SubtitleLine(start=0, end=0, text=content_text)],
        transcript_source="text",
        requires_asr=False,
    )


def fetch_page(url: str) -> tuple[str, str]:
    check_url_safety(url)
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            final_url = response.geturl()
            check_url_safety(final_url)
            raw = read_limited_response_bytes(response, final_url, max_bytes=MAX_TEXT_FETCH_BYTES)
            return decode_text_bytes(raw, response.headers.get_content_charset()), final_url
    except VideoSummaryError:
        raise
    except urllib.error.HTTPError as exc:
        raise VideoSummaryError(f"抓取公众号页面失败: HTTP {exc.code}。") from exc
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"抓取公众号页面失败: {exc.reason}") from exc
    except Exception as exc:
        raise VideoSummaryError(f"抓取公众号页面失败: {exc}") from exc


def slice_js_content(page_html: str) -> str | None:
    """Return the inner HTML of the ``#js_content`` article body.

    WeChat wraps the whole article in a single ``<div id="js_content">``; isolate
    it by counting nested ``<div>`` depth so the block parser never picks up the
    surrounding page chrome (nav, comments, recommendation cards)."""
    # Strip comments / scripts / styles first: their bodies routinely contain
    # stray "<div" / "</div>" substrings (template literals, escaped markup) that
    # would otherwise corrupt the depth counter. The block parser ignores these
    # tags anyway, so dropping them here is harmless.
    cleaned = _COMMENT_RE.sub("", page_html)
    cleaned = _SCRIPT_RE.sub("", cleaned)
    cleaned = _STYLE_RE.sub("", cleaned)

    open_match = _JS_CONTENT_RE.search(cleaned)
    if not open_match:
        return None
    start = open_match.end()
    depth = 1
    for token in _DIV_TOKEN_RE.finditer(cleaned[start:]):
        depth += -1 if token.group(1) else 1
        if depth == 0:
            return cleaned[start:start + token.start()]
    return cleaned[start:]


def meta_content(page_html: str, prop: str) -> str | None:
    target = prop.lower()
    for match_obj in _META_TAG_RE.finditer(page_html):
        attrs = match_obj.group(1)
        prop_match = _META_PROP_RE.search(attrs)
        if not prop_match:
            continue
        prop_val = (prop_match.group(1) or prop_match.group(2) or "").strip().lower()
        if prop_val != target:
            continue
        content_match = _META_CONTENT_RE.search(attrs)
        if content_match:
            raw_content = content_match.group(1) if content_match.group(1) is not None else content_match.group(2)
            return html_module.unescape(raw_content or "")
    return None


def article_title(page_html: str) -> str | None:
    match_obj = _ACTIVITY_NAME_RE.search(page_html)
    return html_module.unescape(match_obj.group(2)) if match_obj else None


def account_name(page_html: str) -> str | None:
    """Read the official-account display name from the inline ``nickname`` var.

    Tolerate an optional ``htmlDecode(...)`` wrapper and backslash-escaped
    characters in the JS string literal (e.g. a quote inside the name)."""
    match_obj = _NICKNAME_RE.search(page_html)
    if not match_obj:
        return None
    # Unescape the JS string literal (\" \\ \/ ...) then HTML entities.
    raw = re.sub(r"\\(.)", r"\1", match_obj.group(1))
    return html_module.unescape(raw).strip() or None


def parse_article_id(url: str) -> str | None:
    """Build a stable id across both WeChat article URL shapes.

    Short links are ``/s/<token>``; long links are
    ``/s?__biz=...&mid=...&idx=...&sn=...``. Fall back through mid+idx (unique
    per article) then the ``sn`` signature so long links never collapse onto a
    shared default id."""
    parsed = urllib.parse.urlparse(url)
    match_obj = re.search(r"/s/([A-Za-z0-9_-]+)", parsed.path)
    if match_obj:
        return match_obj.group(1)
    query = urllib.parse.parse_qs(parsed.query)
    mid = (query.get("mid") or [None])[0]
    idx = (query.get("idx") or [None])[0]
    if mid and idx:
        return f"{mid}_{idx}"
    sn = (query.get("sn") or [None])[0]
    return sn or None
