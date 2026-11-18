from __future__ import annotations

from html.parser import HTMLParser

from core import clean_text


class BlockHTMLParser(HTMLParser):
    """Parse article HTML into an ordered list of blocks, preserving the
    reading order of text, headings and images so they can be re-flowed inline.

    Each block is one of:
      {"type": "heading", "level": int, "text": str}
      {"type": "text", "text": str}
      {"type": "image", "src": str}
    """

    HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
    PARA_TAGS = {
        "address",
        "article",
        "blockquote",
        "div",
        "figcaption",
        "li",
        "p",
        "pre",
        "section",
        "td",
        "th",
        "tr",
    }
    SKIP_TAGS = {"noscript", "script", "style"}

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

    def _flush_heading(self) -> None:
        if not self.in_heading:
            return
        text = clean_text("".join(self.heading_buf)).strip()
        if text:
            self.blocks.append({"type": "heading", "level": self.heading_level, "text": text})
        self.in_heading = False
        self.heading_buf = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIP_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        if tag == "br":
            if self.in_heading:
                self.heading_buf.append("\n")
            else:
                self.text_buf.append("\n")
            return
        if tag in self.HEADING_TAGS:
            self._flush_heading()
            self._flush_text()
            self.in_heading = True
            self.heading_level = int(tag[1])
            self.heading_buf = []
            return
        if tag == "img":
            self._flush_heading()
            self._flush_text()
            attr = {k: v for k, v in attrs}
            # data-src / data-original cover lazy-loaded images (WeChat uses
            # data-src, Zhihu data-original); fall back to a real src.
            src = (
                attr.get("data-original")
                or attr.get("data-actualsrc")
                or attr.get("data-src")
                or attr.get("src")
                or ""
            ).strip()
            if src.startswith("//"):
                src = "https:" + src
            if src.startswith(("http://", "https://")):
                self.blocks.append({"type": "image", "src": src})
            return
        if tag in self.PARA_TAGS:
            self._flush_heading()
            self._flush_text()

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP_TAGS and self.skip_depth:
            self.skip_depth -= 1
            return
        if self.skip_depth:
            return
        if tag in self.HEADING_TAGS and self.in_heading:
            self._flush_heading()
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
        self._flush_heading()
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
