from __future__ import annotations

import json
import os
import re
import zlib
import urllib.parse
import urllib.error
import urllib.request
import http.cookiejar
from html.parser import HTMLParser

from .base import ContentInfo, ContentItem
from core import SubtitleLine, VideoSummaryError, clean_text


COOKIE_FILE_ENV = "VIDSIGHT_COOKIE_FILE"


class BlockHTMLParser(HTMLParser):
    """Parse article HTML into an ordered list of blocks, preserving the
    reading order of text, headings and images so they can be re-flowed inline.

    Each block is one of:
      {"type": "heading", "level": int, "text": str}
      {"type": "text", "text": str}
      {"type": "image", "src": str}
    """

    HEADING_TAGS = {"h1", "h2", "h3", "h4"}
    PARA_TAGS = {"address", "article", "blockquote", "div", "li", "p", "section"}

    def __init__(self) -> None:
        super().__init__()
        self.blocks: list[dict] = []
        self.text_buf: list[str] = []
        self.heading_buf: list[str] = []
        self.skip_depth = 0
        self.in_heading = False
        self.heading_level = 0

    def _flush_text(self) -> None:
        # Join with "" — HTMLParser splits a paragraph into chunks around inline
        # tags, and " " would insert spurious spaces in CJK text. clean_text
        # collapses the runs of whitespace that the HTML itself provides.
        text = clean_text("".join(self.text_buf))
        if text:
            self.blocks.append({"type": "text", "text": text})
        self.text_buf = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        if tag in self.HEADING_TAGS:
            self._flush_text()
            self.in_heading = True
            self.heading_level = int(tag[1])
            self.heading_buf = []
            return
        if tag == "img":
            self._flush_text()
            attr = {k: v for k, v in attrs}
            src = (attr.get("data-original") or attr.get("src") or "").strip()
            if src.startswith("http"):
                self.blocks.append({"type": "image", "src": src})
            return
        if tag in self.PARA_TAGS:
            self._flush_text()

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"} and self.skip_depth:
            self.skip_depth -= 1
            return
        if self.skip_depth:
            return
        if tag in self.HEADING_TAGS and self.in_heading:
            text = clean_text("".join(self.heading_buf)).strip()
            if text:
                self.blocks.append({"type": "heading", "level": self.heading_level, "text": text})
            self.in_heading = False
            return
        if tag in self.PARA_TAGS:
            self._flush_text()

    def handle_data(self, data: str) -> None:
        if self.skip_depth:
            return
        if self.in_heading:
            self.heading_buf.append(data)
        else:
            self.text_buf.append(data)

    def result(self) -> list[dict]:
        self._flush_text()
        return self.blocks


def html_to_blocks(content_html: str) -> list[dict]:
    parser = BlockHTMLParser()
    parser.feed(content_html)
    return parser.result()


def blocks_to_text(blocks: list[dict]) -> str:
    """Flatten text and heading blocks into a plain-text body for summarization."""
    return clean_text("\n".join(b["text"] for b in blocks if b["type"] in ("text", "heading")))


def blocks_to_sections(blocks: list[dict]) -> list[dict[str, str]]:
    """Group blocks under their preceding heading for outline generation."""
    sections: list[dict[str, str]] = []
    current_title = ""
    current_parts: list[str] = []

    def flush() -> None:
        text = clean_text("\n".join(current_parts))
        if current_title or text:
            sections.append({"title": current_title, "text": text})

    for block in blocks:
        if block["type"] == "heading":
            flush()
            current_title = block["text"]
            current_parts = []
        elif block["type"] == "text":
            current_parts.append(block["text"])
    flush()
    return sections


def images_from_blocks(blocks: list[dict]) -> list[str]:
    seen: set[str] = set()
    images: list[str] = []
    for block in blocks:
        if block["type"] == "image" and block["src"] not in seen:
            seen.add(block["src"])
            images.append(block["src"])
    return images


def match(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    return (
        parsed.netloc.endswith("zhihu.com")
        and not parsed.netloc.startswith("link.")
    )


def extract(url: str, raw_cookies: str | None = None) -> ContentItem:
    html_content, final_url = fetch_page(url, raw_cookies)
    state = extract_initial_state(html_content)
    entities = state.get("entities") or {}

    # Try to extract Answer first, then Article (Column)
    if entities.get("answers"):
        return extract_answer(state, final_url)
    if entities.get("articles"):
        return extract_article(state, final_url)
    
    raise VideoSummaryError("未能从知乎页面中提取到有效内容。目前仅支持回答（Answer）和专栏文章（Article）。")


def fetch_page(url: str, raw_cookies: str | None = None) -> tuple[str, str]:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Accept-Encoding": "gzip, deflate",
        "Referer": "https://www.zhihu.com/",
        "Upgrade-Insecure-Requests": "1",
    }
    
    # Inject cookies directly into headers if provided.
    # Accepts either a Netscape cookie file or a "name=value; name2=value2" string.
    if raw_cookies:
        cookie_str = parse_cookie_header(raw_cookies)
        if cookie_str:
            headers["Cookie"] = cookie_str

    # Also load from env-configured cookie file if set
    cookie_file = os.environ.get(COOKIE_FILE_ENV, "").strip()
    cj = http.cookiejar.CookieJar()
    if cookie_file and os.path.exists(cookie_file):
        try:
            cj = http.cookiejar.MozillaCookieJar()
            cj.load(cookie_file, ignore_discard=True, ignore_expires=True)
        except Exception:
            pass

    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

    # Step 1: Get d_c0 from /udid
    try:
        udid_req = urllib.request.Request("https://www.zhihu.com/udid", headers=headers, method="POST")
        opener.open(udid_req, timeout=10)
    except Exception:
        pass

    # Step 2: Fetch target URL
    request = urllib.request.Request(url, headers=headers)
    try:
        with opener.open(request, timeout=20) as response:
            data = decode_response_body(response.read(), response.headers.get("Content-Encoding"))
            charset = response.headers.get_content_charset() or "utf-8"
            return data.decode(charset, errors="replace"), response.geturl()
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(exc.headers.get_content_charset() or "utf-8", errors="replace")
        if exc.code == 403 and "zh-zse-ck" in body:
            raise VideoSummaryError("抓取知乎页面失败: HTTP 403。当前网络触发了知乎 JS 反爬挑战，需要浏览器登录态或换网络后再试。") from exc
        raise VideoSummaryError(f"抓取知乎页面失败: HTTP {exc.code}。知乎可能需要登录态或触发了反爬验证。") from exc
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"抓取知乎页面失败: {exc.reason}") from exc
    except Exception as exc:
        raise VideoSummaryError(f"抓取知乎页面失败: {exc}") from exc


def decode_response_body(data: bytes, encoding: str | None) -> bytes:
    if not encoding:
        return data
    encoding = encoding.lower()
    if encoding == "gzip":
        import gzip

        return gzip.decompress(data)
    if encoding == "deflate":
        return zlib.decompress(data)
    return data


def extract_initial_state(page_html: str) -> dict:
    # Match id="js-initialData" with various type attributes
    match_obj = re.search(r'id="js-initialData" type="[^"]+">(.*?)</script>', page_html, re.S)
    if not match_obj:
        # Fallback to window.__INITIAL_STATE__
        match_obj = re.search(r'window\.__INITIAL_STATE__\s*=\s*(.*?);</script>', page_html, re.S)
        
    if not match_obj:
        raise VideoSummaryError("未能解析知乎页面信息，未找到 initialData 或 INITIAL_STATE。")
    
    raw = match_obj.group(1).strip()
    try:
        return json.loads(raw).get("initialState", {})
    except json.JSONDecodeError as exc:
        try:
            return json.loads(raw)
        except Exception:
            raise VideoSummaryError("知乎页面状态不是有效 JSON。") from exc


def extract_answer(state: dict, url: str) -> ContentItem:
    answers = state.get("entities", {}).get("answers", {})
    if not answers:
        raise VideoSummaryError("知乎页面中未找到回答实体。")
    
    answer_id = parse_answer_id(url) or next(iter(answers))
    if answer_id not in answers:
        answer_id = next(iter(answers))
    answer = answers[answer_id]
    
    title = clean_text(answer.get("question", {}).get("title") or "知乎回答")
    content_html = answer.get("content") or ""
    blocks = html_to_blocks(content_html)
    content_text = blocks_to_text(blocks)
    sections = blocks_to_sections(blocks)
    images = images_from_blocks(blocks)

    author = answer.get("author", {}).get("name")

    info = ContentInfo(
        title=title,
        content_type="answer",
        external_id=str(answer_id),
        author=author,
        owner=author,
        description=None,
        embed_url=url,
        metadata={"answer_id": answer_id, "sections": sections},
    )

    return ContentItem(
        platform="zhihu",
        info=info,
        source_url=url,
        media_url=url,
        embed_url=url,
        images=images or None,
        blocks=blocks or None,
        transcript=[SubtitleLine(start=0, end=0, text=content_text)],
        transcript_source="text",
    )


def extract_article(state: dict, url: str) -> ContentItem:
    articles = state.get("entities", {}).get("articles", {})
    if not articles:
        raise VideoSummaryError("知乎页面中未找到文章实体。")
    
    article_id = parse_article_id(url) or next(iter(articles))
    if article_id not in articles:
        article_id = next(iter(articles))
    article = articles[article_id]
    
    title = clean_text(article.get("title") or "知乎专栏")
    content_html = article.get("content") or ""
    blocks = html_to_blocks(content_html)
    content_text = blocks_to_text(blocks)
    sections = blocks_to_sections(blocks)
    images = images_from_blocks(blocks)

    author = article.get("author", {}).get("name")

    info = ContentInfo(
        title=title,
        content_type="article",
        external_id=str(article_id),
        author=author,
        owner=author,
        description=None,
        embed_url=url,
        metadata={"article_id": article_id, "sections": sections},
    )

    return ContentItem(
        platform="zhihu",
        info=info,
        source_url=url,
        media_url=url,
        embed_url=url,
        images=images or None,
        blocks=blocks or None,
        transcript=[SubtitleLine(start=0, end=0, text=content_text)],
        transcript_source="text",
    )


def parse_cookie_header(raw_cookies: str) -> str:
    """Build a "name=value; ..." Cookie header from a Netscape cookie file or
    an already-flat cookie string."""
    pairs: dict[str, str] = {}
    for line in raw_cookies.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t") if "\t" in line else line.split()
        # Netscape format: domain, flag, path, secure, expires, name, value.
        # Columns 2 (include-subdomains) and 4 (secure) are always TRUE/FALSE —
        # check them so a spaced flat cookie string isn't misread as Netscape.
        if len(parts) >= 7 and parts[1].upper() in ("TRUE", "FALSE") and parts[3].upper() in ("TRUE", "FALSE"):
            name, value = parts[5], parts[6]
            pairs[name] = value
            continue
        # Fall back to flat "name=value; name2=value2" form on this line
        for chunk in line.split(";"):
            chunk = chunk.strip()
            if "=" in chunk:
                name, _, value = chunk.partition("=")
                name = name.strip()
                if name:
                    pairs[name] = value.strip()
    return "; ".join(f"{name}={value}" for name, value in pairs.items())


def parse_answer_id(url: str) -> str | None:
    match_obj = re.search(r"/answer/(\d+)", urllib.parse.urlparse(url).path)
    return match_obj.group(1) if match_obj else None


def parse_article_id(url: str) -> str | None:
    match_obj = re.search(r"/p/(\d+)", urllib.parse.urlparse(url).path)
    return match_obj.group(1) if match_obj else None
