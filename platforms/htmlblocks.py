from __future__ import annotations

import re
import urllib.parse
from html.parser import HTMLParser
from typing import Any

from markdown_it import MarkdownIt

from core import clean_text

_SRCSET_WIDTH_RE = re.compile(r"^(\d+)w$", re.I)
_SRCSET_DENSITY_RE = re.compile(r"^([\d.]+)x$", re.I)
_MD_PARSER = MarkdownIt("commonmark")


def _strip_edge_blank_lines(raw: str) -> str:
    """Strip only leading and trailing blank lines, preserving indentation."""
    normalized = raw.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def _resolve_image_src(raw_src: str, base_url: str | None = None) -> str:
    src = (raw_src or "").strip()
    if not src:
        return ""
    if src.startswith("//"):
        src = "https:" + src
    elif base_url and not src.startswith(("http://", "https://", "data:", "javascript:", "blob:", "mailto:")):
        src = urllib.parse.urljoin(base_url, src)
    return src if src.startswith(("http://", "https://")) else ""


def _pick_srcset_url(srcset: str) -> str:
    """Pick the highest-resolution non-data URL from an HTML srcset attribute."""
    if not srcset:
        return ""
    best_url = ""
    best_score = -1.0
    for idx, entry in enumerate(re.split(r",\s+", srcset.strip())):
        parts = entry.strip().split()
        if not parts:
            continue
        candidate = parts[0]
        if not candidate or candidate.startswith("data:"):
            continue
        score = float(idx) * 0.001
        if len(parts) > 1:
            desc = parts[1]
            if w_match := _SRCSET_WIDTH_RE.match(desc):
                score = float(w_match.group(1))
            elif x_match := _SRCSET_DENSITY_RE.match(desc):
                score = float(x_match.group(1)) * 1000.0
        if score >= best_score:
            best_score = score
            best_url = candidate
    return best_url


class BlockHTMLParser(HTMLParser):
    """Parse article HTML into an ordered list of blocks, preserving the
    reading order of text, headings, quotes, code blocks and images.

    Each block is one of:
      {"type": "heading", "level": int, "text": str}
      {"type": "text", "text": str}
      {"type": "code", "text": str}
      {"type": "quote", "text": str}
      {"type": "image", "src": str}
    """

    HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
    PARA_TAGS = {
        "address",
        "article",
        "div",
        "figcaption",
        "li",
        "p",
        "section",
        "td",
        "th",
        "tr",
    }
    SKIP_TAGS = {"noscript", "script", "style"}

    def __init__(self, base_url: str | None = None) -> None:
        super().__init__()
        self.base_url = base_url
        self.blocks: list[dict] = []
        self.text_buf: list[str] = []
        self.heading_buf: list[str] = []
        self.pre_buf: list[str] = []
        self.quote_buf: list[str] = []
        self.quote_parts: list[str] = []
        self.skip_depth = 0
        self.in_heading = False
        self.heading_level = 0
        self.pre_depth = 0
        self.quote_depth = 0
        self.in_picture = False
        self.picture_srcset = ""

    def _flush_text(self) -> None:
        # Join with "" — HTMLParser splits a paragraph into chunks around inline
        # tags, and " " would insert spurious spaces in CJK text. clean_text
        # collapses the runs of whitespace that the HTML itself provides.
        text = clean_text("".join(self.text_buf))
        if text:
            self.blocks.append({"type": "text", "text": text})
        self.text_buf = []

    def _flush_heading(self) -> None:
        if not self.in_heading:
            return
        text = clean_text("".join(self.heading_buf)).strip()
        if text:
            self.blocks.append({"type": "heading", "level": self.heading_level, "text": text})
        self.in_heading = False
        self.heading_buf = []

    def _flush_pre(self) -> None:
        code_text = _strip_edge_blank_lines("".join(self.pre_buf))
        if code_text:
            self.blocks.append({"type": "code", "text": code_text})
        self.pre_buf = []

    def _flush_quote_segment(self) -> None:
        segment = clean_text("".join(self.quote_buf))
        if segment:
            self.quote_parts.append(segment)
        self.quote_buf = []

    def _flush_quote(self) -> None:
        self._flush_quote_segment()
        quote_text = "\n".join(self.quote_parts).strip()
        if quote_text:
            self.blocks.append({"type": "quote", "text": quote_text})
        self.quote_parts = []

    def _extract_image_src(self, attrs: list[tuple[str, str | None]]) -> str:
        attr = {k: v for k, v in attrs}
        # data-original / data-src cover lazy-loaded images (WeChat uses
        # data-src, Zhihu data-original); fall back to data-lazy-src, src, or srcset.
        raw_src = (
            attr.get("data-original")
            or attr.get("data-actualsrc")
            or attr.get("data-src")
            or attr.get("data-lazy-src")
            or ""
        ).strip()
        if not raw_src:
            src_attr = (attr.get("src") or "").strip()
            if src_attr and not src_attr.startswith("data:"):
                raw_src = src_attr
            else:
                raw_src = _pick_srcset_url(attr.get("srcset") or attr.get("data-srcset") or "")
        if not raw_src and self.in_picture and self.picture_srcset:
            raw_src = _pick_srcset_url(self.picture_srcset)
        return _resolve_image_src(raw_src, self.base_url)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in self.SKIP_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        if self.pre_depth:
            if tag == "pre":
                self.pre_depth += 1
            elif tag == "br":
                self.pre_buf.append("\n")
            return
        if tag == "pre":
            self._flush_heading()
            self._flush_text()
            if self.quote_depth:
                self._flush_quote()
            self.pre_depth = 1
            self.pre_buf = []
            return
        if tag == "blockquote":
            self._flush_heading()
            self._flush_text()
            if self.quote_depth:
                self._flush_quote_segment()
            else:
                self.quote_parts = []
                self.quote_buf = []
            self.quote_depth += 1
            return
        if tag == "br":
            if self.in_heading:
                self.heading_buf.append("\n")
            elif self.quote_depth:
                self._flush_quote_segment()
            else:
                self.text_buf.append("\n")
            return
        if tag in self.HEADING_TAGS:
            self._flush_heading()
            self._flush_text()
            if self.quote_depth:
                self._flush_quote()
            self.in_heading = True
            self.heading_level = int(tag[1])
            self.heading_buf = []
            return
        if tag == "picture":
            self.in_picture = True
            self.picture_srcset = ""
            return
        if tag == "source":
            if self.in_picture and not self.picture_srcset:
                attr = {k: v for k, v in attrs}
                self.picture_srcset = (attr.get("srcset") or attr.get("data-srcset") or "").strip()
            return
        if tag == "img":
            self._flush_heading()
            self._flush_text()
            if self.quote_depth:
                self._flush_quote()
            src = self._extract_image_src(attrs)
            if src:
                self.blocks.append({"type": "image", "src": src})
            return
        if tag in self.PARA_TAGS:
            self._flush_heading()
            if self.quote_depth:
                self._flush_quote_segment()
            else:
                self._flush_text()

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in self.SKIP_TAGS and self.skip_depth:
            self.skip_depth -= 1
            return
        if self.skip_depth:
            return
        if self.pre_depth:
            if tag == "pre":
                self.pre_depth -= 1
                if self.pre_depth == 0:
                    self._flush_pre()
            return
        if tag == "blockquote" and self.quote_depth:
            self.quote_depth -= 1
            if self.quote_depth == 0:
                self._flush_quote()
            else:
                self._flush_quote_segment()
            return
        if tag == "picture":
            self.in_picture = False
            self.picture_srcset = ""
            return
        if tag in self.HEADING_TAGS and self.in_heading:
            self._flush_heading()
            return
        if tag in self.PARA_TAGS:
            if self.quote_depth:
                self._flush_quote_segment()
            else:
                self._flush_text()

    def handle_data(self, data: str) -> None:
        if self.skip_depth:
            return
        if self.pre_depth:
            self.pre_buf.append(data)
        elif self.in_heading:
            self.heading_buf.append(data)
        elif self.quote_depth:
            self.quote_buf.append(data)
        else:
            self.text_buf.append(data)

    def result(self) -> list[dict]:
        if self.pre_depth:
            self._flush_pre()
            self.pre_depth = 0
        self._flush_heading()
        if self.quote_depth:
            self._flush_quote()
            self.quote_depth = 0
        self._flush_text()
        return self.blocks


def html_to_blocks(content_html: str, base_url: str | None = None) -> list[dict]:
    parser = BlockHTMLParser(base_url=base_url)
    parser.feed(content_html or "")
    parser.close()
    return parser.result()


def _inline_to_parts(
    inline_token: Any,
    base_url: str | None = None,
    *,
    preserve_links: bool = False,
) -> list[tuple[str, str]]:
    """Flatten an inline token into ordered ``('text', str) | ('image', str)`` parts."""
    parts: list[tuple[str, str]] = []
    text_buf: list[str] = []
    link_stack: list[list[Any]] = []

    def flush_text() -> None:
        text = clean_text("".join(text_buf))
        if text:
            parts.append(("text", text))
        text_buf.clear()

    for child in inline_token.children or []:
        ctype = child.type
        if ctype in ("text", "code_inline"):
            text_buf.append(child.content)
            if preserve_links and child.content.strip():
                for entry in link_stack:
                    entry[1] = True
        elif ctype == "link_open":
            if preserve_links:
                href = (child.attrGet("href") or "").strip()
                link_stack.append([href, False])
        elif ctype == "link_close":
            if preserve_links and link_stack:
                href, has_text = link_stack.pop()
                if href and has_text and href not in "".join(text_buf):
                    text_buf.append(f" ({href})")
        elif ctype == "softbreak":
            text_buf.append(" ")
        elif ctype == "hardbreak":
            text_buf.append("\n")
        elif ctype == "image":
            flush_text()
            src = _resolve_image_src(child.attrGet("src") or "", base_url)
            if src:
                parts.append(("image", src))
        elif ctype == "html_inline":
            raw = child.content or ""
            lower = raw.lower()
            if "<br" in lower:
                text_buf.append("\n")
            elif "<img" in lower:
                flush_text()
                for blk in html_to_blocks(raw, base_url=base_url):
                    if blk.get("type") == "image" and blk.get("src"):
                        parts.append(("image", blk["src"]))
                    elif blk.get("text"):
                        parts.append(("text", blk["text"]))

    flush_text()
    return parts


def markdown_to_blocks(
    md_text: str,
    base_url: str | None = None,
    *,
    preserve_links: bool = False,
) -> list[dict]:
    """Parse Markdown into the standard block schema using markdown-it-py."""
    if not md_text or not md_text.strip():
        return []

    tokens = _MD_PARSER.parse(md_text)
    blocks: list[dict] = []
    quote_depth = 0
    quote_parts: list[str] = []
    list_stack: list[dict[str, Any]] = []
    pending_list_prefix: str | None = None
    in_heading = False
    heading_level = 0

    def flush_quote() -> None:
        if quote_parts:
            quote_text = "\n".join(quote_parts).strip()
            if quote_text:
                blocks.append({"type": "quote", "text": quote_text})
            quote_parts.clear()

    for token in tokens:
        ttype = token.type
        if ttype == "blockquote_open":
            quote_depth += 1
        elif ttype == "blockquote_close":
            if quote_depth > 0:
                quote_depth -= 1
            if quote_depth == 0:
                flush_quote()
        elif ttype == "bullet_list_open":
            list_stack.append({"ordered": False, "next_num": 1})
        elif ttype == "ordered_list_open":
            start_attr = token.attrGet("start")
            start_num = int(start_attr) if start_attr and str(start_attr).isdigit() else 1
            list_stack.append({"ordered": True, "next_num": start_num})
        elif ttype in ("bullet_list_close", "ordered_list_close"):
            if list_stack:
                list_stack.pop()
        elif ttype == "list_item_open":
            if list_stack:
                top = list_stack[-1]
                indent = "  " * max(0, len(list_stack) - 1)
                if top["ordered"]:
                    pending_list_prefix = f"{indent}{top['next_num']}. "
                    top["next_num"] += 1
                else:
                    pending_list_prefix = f"{indent}- "
        elif ttype == "list_item_close":
            pending_list_prefix = None
        elif ttype == "heading_open":
            if quote_depth:
                flush_quote()
            in_heading = True
            heading_level = int(token.tag[1]) if len(token.tag) > 1 and token.tag[1].isdigit() else 2
        elif ttype == "heading_close":
            in_heading = False
            heading_level = 0
        elif ttype in ("fence", "code_block"):
            if quote_depth:
                flush_quote()
            code_text = _strip_edge_blank_lines(token.content)
            if code_text:
                blocks.append({"type": "code", "text": code_text})
        elif ttype == "html_block":
            if quote_depth:
                flush_quote()
            blocks.extend(html_to_blocks(token.content, base_url=base_url))
        elif ttype == "inline":
            parts = _inline_to_parts(token, base_url=base_url, preserve_links=preserve_links)
            for kind, value in parts:
                if kind == "image":
                    if quote_depth:
                        flush_quote()
                    blocks.append({"type": "image", "src": value})
                elif in_heading:
                    blocks.append({"type": "heading", "level": heading_level, "text": value})
                elif quote_depth:
                    text_val = f"{pending_list_prefix}{value}" if pending_list_prefix else value
                    pending_list_prefix = None
                    quote_parts.append(text_val)
                else:
                    text_val = f"{pending_list_prefix}{value}" if pending_list_prefix else value
                    pending_list_prefix = None
                    blocks.append({"type": "text", "text": text_val})

    if quote_depth:
        flush_quote()
    return blocks


def blocks_to_text(blocks: list[dict]) -> str:
    """Flatten text, heading, code and quote blocks into a plain-text body for summarization."""
    return clean_text(
        "\n".join(
            b["text"]
            for b in blocks
            if b.get("type") in ("text", "heading", "code", "quote") and b.get("text")
        )
    )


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
        btype = block.get("type")
        if btype == "heading":
            flush()
            current_title = block.get("text", "")
            current_parts = []
        elif btype in ("text", "code", "quote"):
            text_val = block.get("text", "")
            if text_val:
                current_parts.append(text_val)
    flush()
    return sections


def images_from_blocks(blocks: list[dict]) -> list[str]:
    seen: set[str] = set()
    images: list[str] = []
    for block in blocks:
        if block.get("type") == "image" and block.get("src") and block["src"] not in seen:
            seen.add(block["src"])
            images.append(block["src"])
    return images
