"""Extractors for knowledge & Q&A sites: Wikipedia, Stack Overflow/Exchange, arXiv/HF Papers, Discourse."""

from __future__ import annotations

import re
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Any

from bs4 import BeautifulSoup

from core import VideoSummaryError, clean_text
from core.net import check_url_safety, url_has_domain

from ..base import ContentInfo, ContentItem
from ..htmlblocks import html_to_blocks as rich_html_to_blocks
from ..media_helpers import (
    blocks_to_full_text,
    extract_page_metadata,
    fetch_html_page,
    fetch_json_api,
    fetch_response,
    upgrade_https,
)
from .webpage import build_document_item

_WIKI_VARIANT_PATH_RE = re.compile(
    r"^/(wiki|zh-cn|zh-hans|zh-hant|zh-tw|zh-hk|zh-sg|zh-mo)/(.+?)/?$",
    re.I,
)
_WIKI_HEADING_RE = re.compile(r"^(=+)\s*(.+?)\s*\1$")
_WIKI_USER_AGENT = "Vidsight/1.0 (https://github.com/chuanyue98/vidsight)"

_STACK_HOSTS = (
    "stackoverflow.com",
    "stackexchange.com",
    "serverfault.com",
    "superuser.com",
    "askubuntu.com",
    "mathoverflow.net",
    "stackapps.com",
)
_STACK_QID_RE = re.compile(r"/(?:questions|q)/(\d+)")

_ARXIV_ID_RE = re.compile(
    r"/(?:abs|html|pdf|src)/([0-9]{4}\.[0-9]{4,5}(?:v\d+)?|[a-z-]+(?:\.[A-Z]{2})?/[0-9]{7}(?:v\d+)?)",
    re.I,
)
_HF_PAPER_ID_RE = re.compile(r"^/papers/([0-9]{4}\.[0-9]{4,5}(?:v\d+)?)/?$", re.I)

_DISCOURSE_HOSTS = (
    "linux.do",
    "discuss.huggingface.co",
    "community.openai.com",
    "meta.discourse.org",
    "discuss.python.org",
    "forums.swift.org",
    "discourse.julialang.org",
    "discuss.pytorch.org",
    "forum.obsidian.md",
    "community.cloudflare.com",
)
_DISCOURSE_TOPIC_RE = re.compile(r"^/t/(?:[^/]+/)?(\d+)(?:/\d+)?/?$")

_ATOM_NS = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}


def _match_wikipedia(url: str) -> bool:
    if not url_has_domain(url, "wikipedia.org"):
        return False
    parsed = urllib.parse.urlparse(url)
    if _WIKI_VARIANT_PATH_RE.match(parsed.path or ""):
        return True
    if parsed.path.rstrip("/") == "/w/index.php":
        qs = urllib.parse.parse_qs(parsed.query)
        return bool((qs.get("title") or [""])[0].strip())
    return False


def _match_stackoverflow(url: str) -> bool:
    if not url_has_domain(url, *_STACK_HOSTS):
        return False
    parsed = urllib.parse.urlparse(url)
    return _STACK_QID_RE.search(parsed.path or "") is not None


def _match_arxiv_or_hf(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    if url_has_domain(url, "arxiv.org", "ar5iv.labs.arxiv.org"):
        return _ARXIV_ID_RE.search(parsed.path or "") is not None
    if url_has_domain(url, "huggingface.co"):
        return _HF_PAPER_ID_RE.match(parsed.path or "") is not None
    return False


def _match_discourse(url: str) -> bool:
    if not url_has_domain(url, *_DISCOURSE_HOSTS):
        return False
    parsed = urllib.parse.urlparse(url)
    return _DISCOURSE_TOPIC_RE.match(parsed.path or "") is not None


def match(url: str) -> bool:
    return any((
        _match_wikipedia(url),
        _match_stackoverflow(url),
        _match_arxiv_or_hf(url),
        _match_discourse(url),
    ))


def extract(url: str, raw_cookies: str | None = None) -> ContentItem:
    if _match_wikipedia(url):
        return _extract_wikipedia(url)
    if _match_stackoverflow(url):
        return _extract_stackoverflow(url)
    if _match_arxiv_or_hf(url):
        return _extract_arxiv_or_hf(url)
    if _match_discourse(url):
        return _extract_discourse(url, raw_cookies=raw_cookies)
    raise VideoSummaryError(f"暂不支持该链接: {url}")


# ── Wikipedia ────────────────────────────────────────────────────────────────

def _parse_wikipedia_target(url: str) -> tuple[str, str | None, str]:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "en.wikipedia.org").lower()
    sub = host.split(".")[0] if "." in host else "en"
    lang = "en" if sub in ("www", "m", "wikipedia") else sub

    variant: str | None = None
    m = _WIKI_VARIANT_PATH_RE.match(parsed.path or "")
    if m:
        prefix = m.group(1).lower()
        if prefix != "wiki":
            variant = prefix
        raw_title = urllib.parse.unquote(m.group(2))
    else:
        qs = urllib.parse.parse_qs(parsed.query)
        raw_title = urllib.parse.unquote((qs.get("title") or [""])[0])
    title = raw_title.strip().replace(" ", "_")
    if not title:
        raise VideoSummaryError("未能从维基百科链接中解析词条标题。")
    return lang, variant, title


def _wikipedia_extract_text_to_blocks(extract_text: str) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for chunk in re.split(r"\n{2,}", extract_text.replace("\r\n", "\n")):
        for raw_line in chunk.split("\n"):
            line = raw_line.strip()
            if not line:
                continue
            hm = _WIKI_HEADING_RE.match(line)
            if hm:
                level = min(max(len(hm.group(1)), 1), 6)
                heading_text = clean_text(hm.group(2))
                if heading_text:
                    blocks.append({"type": "heading", "level": level, "text": heading_text})
            else:
                cleaned = clean_text(line)
                if cleaned:
                    blocks.append({"type": "text", "text": cleaned})
    return blocks


def _extract_wikipedia(url: str) -> ContentItem:
    lang, variant, title_slug = _parse_wikipedia_target(url)
    encoded_title = urllib.parse.quote(title_slug, safe="")
    headers: dict[str, str] = {"User-Agent": _WIKI_USER_AGENT}
    if variant:
        headers["Accept-Language"] = variant

    summary: dict[str, Any] = {}
    summary_url = f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{encoded_title}"
    try:
        res = fetch_json_api(summary_url, headers=headers)
        if isinstance(res, dict):
            summary = res
    except VideoSummaryError:
        pass

    blocks: list[dict[str, Any]] = []
    page_thumb: str | None = None
    raw_canonical = (
        ((summary.get("content_urls") or {}).get("desktop") or {}).get("page")
        or url
    )
    canonical = upgrade_https(raw_canonical, safe_only=True) if isinstance(raw_canonical, str) else None
    if not canonical:
        canonical = url
    display_title = clean_text(str(summary.get("title") or title_slug.replace("_", " ")))

    query_url = (
        f"https://{lang}.wikipedia.org/w/api.php?action=query"
        f"&prop=extracts|pageimages&titles={encoded_title}"
        f"&explaintext=1&redirects=1&pithumbsize=1000&format=json"
    )
    try:
        q_payload = fetch_json_api(query_url, headers=headers)
        pages = ((q_payload.get("query") or {}).get("pages") or {}) if isinstance(q_payload, dict) else {}
        if isinstance(pages, dict):
            for page_id, page_data in pages.items():
                if not isinstance(page_data, dict) or page_id == "-1":
                    continue
                if page_data.get("title"):
                    display_title = clean_text(str(page_data["title"]))
                extract_text = str(page_data.get("extract") or "").strip()
                if extract_text:
                    blocks = _wikipedia_extract_text_to_blocks(extract_text)
                thumb_obj = page_data.get("thumbnail")
                if isinstance(thumb_obj, dict):
                    page_thumb = upgrade_https(thumb_obj.get("source"), safe_only=True)
                break
    except VideoSummaryError:
        pass

    if not blocks:
        rest_html_url = f"https://{lang}.wikipedia.org/api/rest_v1/page/html/{encoded_title}"
        try:
            rest_html, _ = fetch_html_page(rest_html_url, headers=headers)
            soup = BeautifulSoup(rest_html, "html.parser")
            for noise in soup.select(".mw-editsection, sup.reference, style, script, table.infobox, .navbox"):
                noise.decompose()
            body = soup.body or soup
            blocks = rich_html_to_blocks(str(body), base_url=f"https://{lang}.wikipedia.org/")
        except VideoSummaryError:
            pass

    if not blocks and summary.get("extract"):
        blocks = [{"type": "text", "text": clean_text(str(summary["extract"]))}]

    text = blocks_to_full_text(blocks)
    if not text:
        raise VideoSummaryError("未能从维基百科提取到该词条的正文内容。")

    thumb_summary = (summary.get("originalimage") or summary.get("thumbnail") or {}) if isinstance(summary, dict) else {}
    pic = page_thumb or upgrade_https(thumb_summary.get("source"), safe_only=True)
    desc = clean_text(str(summary.get("description") or summary.get("extract") or ""))[:300] or None
    ext_id = str(summary.get("pageid") or title_slug)

    info = ContentInfo(
        title=display_title or "Wikipedia 词条",
        content_type="article",
        external_id=ext_id,
        author=f"Wikipedia ({lang})",
        owner=f"Wikipedia ({lang})",
        description=desc,
        pic=pic,
        embed_url=canonical,
        metadata={"lang": lang, "pageid": summary.get("pageid")},
    )
    return build_document_item("wikipedia", info, canonical, blocks=blocks, text=text)


# ── Stack Overflow & Stack Exchange ──────────────────────────────────────────

def _stackexchange_site(url: str) -> tuple[str, str]:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "stackoverflow.com").lower()
    origin = f"{parsed.scheme}://{parsed.netloc}"
    if host.endswith(".stackexchange.com"):
        sub = host[: -len(".stackexchange.com")]
        return sub or "stackexchange", origin
    for domain, site in (
        ("meta.stackoverflow.com", "meta.stackoverflow"),
        ("stackoverflow.com", "stackoverflow"),
        ("serverfault.com", "serverfault"),
        ("superuser.com", "superuser"),
        ("askubuntu.com", "askubuntu"),
        ("mathoverflow.net", "mathoverflow"),
        ("stackapps.com", "stackapps"),
    ):
        if host == domain or host.endswith("." + domain):
            return site, origin
    return "stackoverflow", origin


def _extract_stackoverflow(url: str) -> ContentItem:
    parsed = urllib.parse.urlparse(url)
    m = _STACK_QID_RE.search(parsed.path or "")
    if not m:
        raise VideoSummaryError("未能从 Stack Overflow 链接中解析问题 ID。")
    qid = m.group(1)
    site, origin = _stackexchange_site(url)

    q_api = f"https://api.stackexchange.com/2.3/questions/{qid}?order=desc&sort=votes&site={site}&filter=withbody"
    a_api = f"https://api.stackexchange.com/2.3/questions/{qid}/answers?order=desc&sort=votes&site={site}&filter=withbody&pagesize=5"

    try:
        q_payload = fetch_json_api(q_api)
        q_items = q_payload.get("items") if isinstance(q_payload, dict) else None
        if isinstance(q_items, list) and q_items:
            q_obj = q_items[0]
            try:
                a_payload = fetch_json_api(a_api)
                a_items = a_payload.get("items") if isinstance(a_payload, dict) else []
            except VideoSummaryError:
                a_items = []
            if not isinstance(a_items, list):
                a_items = []

            title = clean_text(str(q_obj.get("title") or "")) or f"Stack Overflow #{qid}"
            q_owner = q_obj.get("owner") if isinstance(q_obj.get("owner"), dict) else {}
            author = clean_text(str(q_owner.get("display_name") or "")) or None
            owner_pic = upgrade_https(q_owner.get("profile_image"), safe_only=True)
            canonical = upgrade_https(q_obj.get("link"), safe_only=True) or url
            tags = q_obj.get("tags") or []

            blocks: list[dict[str, Any]] = []
            q_meta_parts = [f"提问者: {author}" if author else "", f"赞同: {q_obj.get('score', 0)}"]
            if tags:
                q_meta_parts.append("标签: " + ", ".join(str(t) for t in tags))
            blocks.append({"type": "heading", "level": 2, "text": "问题"})
            blocks.append({"type": "text", "text": " · ".join(p for p in q_meta_parts if p)})
            blocks.extend(rich_html_to_blocks(str(q_obj.get("body") or ""), base_url=origin))

            sorted_answers = sorted(
                (a for a in a_items if isinstance(a, dict)),
                key=lambda a: (bool(a.get("is_accepted")), int(a.get("score") or 0)),
                reverse=True,
            )[:5]
            for idx, ans in enumerate(sorted_answers, 1):
                ans_owner = ans.get("owner") if isinstance(ans.get("owner"), dict) else {}
                ans_author = clean_text(str(ans_owner.get("display_name") or "匿名用户"))
                ans_score = ans.get("score", 0)
                label = "已采纳回答" if ans.get("is_accepted") else f"高票回答 #{idx}"
                blocks.append({"type": "heading", "level": 2, "text": f"{label} · {ans_author} (赞同 {ans_score})"})
                blocks.extend(rich_html_to_blocks(str(ans.get("body") or ""), base_url=origin))

            text = blocks_to_full_text(blocks)
            if text:
                info = ContentInfo(
                    title=title,
                    content_type="answer",
                    external_id=qid,
                    author=author,
                    owner=author,
                    owner_pic=owner_pic,
                    description=clean_text(str(q_obj.get("body") or ""))[:300] or None,
                    embed_url=canonical,
                    metadata={"site": site, "tags": tags, "answer_count": len(sorted_answers)},
                )
                return build_document_item("stackoverflow", info, canonical, blocks=blocks, text=text)
    except VideoSummaryError:
        pass

    html_text, final_url = fetch_html_page(url)
    soup = BeautifulSoup(html_text, "html.parser")
    meta = extract_page_metadata(html_text, final_url)
    blocks = []
    q_prose = soup.select_one("#question .s-prose") or soup.select_one("#question .post-text")
    if q_prose:
        blocks.append({"type": "heading", "level": 2, "text": "问题"})
        blocks.extend(rich_html_to_blocks(str(q_prose), base_url=origin))
    for idx, ans_node in enumerate(soup.select(".answer")[:5], 1):
        prose = ans_node.select_one(".s-prose") or ans_node.select_one(".post-text")
        if prose:
            is_accepted = "accepted-answer" in (ans_node.get("class") or [])
            label = "已采纳回答" if is_accepted else f"回答 #{idx}"
            blocks.append({"type": "heading", "level": 2, "text": label})
            blocks.extend(rich_html_to_blocks(str(prose), base_url=origin))
    text = blocks_to_full_text(blocks)
    if not text:
        raise VideoSummaryError("未能从 Stack Overflow 页面提取问答内容。")
    info = ContentInfo(
        title=meta.get("title") or f"Stack Overflow #{qid}",
        content_type="answer",
        external_id=qid,
        author=meta.get("author") or None,
        owner=meta.get("author") or None,
        description=meta.get("description") or None,
        embed_url=final_url,
        metadata={"site": site},
    )
    return build_document_item("stackoverflow", info, final_url, blocks=blocks, text=text)


# ── arXiv & HuggingFace Papers ───────────────────────────────────────────────

_MAX_PAPER_HTML_BLOCKS = 180


def _parse_arxiv_id(url: str) -> tuple[str, str]:
    parsed = urllib.parse.urlparse(url)
    if url_has_domain(url, "huggingface.co"):
        m = _HF_PAPER_ID_RE.match(parsed.path or "")
        if not m:
            raise VideoSummaryError("未能从 HuggingFace Papers 链接中解析论文 ID。")
        return "huggingface", m.group(1)
    m = _ARXIV_ID_RE.search(parsed.path or "")
    if not m:
        raise VideoSummaryError("未能从 arXiv 链接中解析论文 ID。")
    return "arxiv", m.group(1)


def _fetch_arxiv_html_sections(arxiv_id: str) -> list[dict[str, Any]]:
    base_id = re.sub(r"v\d+$", "", arxiv_id)
    for html_url in (
        f"https://arxiv.org/html/{arxiv_id}",
        f"https://ar5iv.labs.arxiv.org/html/{base_id}",
    ):
        try:
            html_text, final_url = fetch_html_page(html_url, timeout=10)
        except VideoSummaryError:
            continue
        soup = BeautifulSoup(html_text, "html.parser")
        doc = soup.select_one("article.ltx_document") or soup.select_one(".ltx_page_content") or soup.find("article")
        if doc is None:
            continue
        for noise in doc.select("nav, .ltx_page_navbar, .ltx_bibliography, .ltx_authors, .ltx_abstract, h1.ltx_title, script, style"):
            noise.decompose()
        blocks = rich_html_to_blocks(str(doc), base_url=final_url)
        if len(blocks_to_full_text(blocks)) >= 120:
            return blocks[:_MAX_PAPER_HTML_BLOCKS]
    return []


def _fetch_arxiv_from_atom(arxiv_id: str) -> dict[str, Any]:
    atom_url = f"https://export.arxiv.org/api/query?id_list={urllib.parse.quote(arxiv_id)}"
    raw_bytes, _, _, _ = fetch_response(atom_url)
    xml_text = raw_bytes.decode("utf-8", errors="replace")
    xml_upper = xml_text.upper()
    if "<!ENTITY" in xml_upper or ("<!DOCTYPE" in xml_upper and not xml_upper.lstrip().startswith("<!DOCTYPE HTML")):
        raise VideoSummaryError("arXiv Atom XML 包含不安全的 DTD 声明。")
    if "<!DOCTYPE HTML" in xml_upper:
        raise VideoSummaryError("arXiv Atom API 返回了 HTML 页面而非 Atom XML。")

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise VideoSummaryError("arXiv Atom API 返回的不是有效 XML。") from exc

    entry = root.find("atom:entry", _ATOM_NS)
    if entry is None:
        raise VideoSummaryError(f"未在 arXiv 找到论文 {arxiv_id}。")

    title = clean_text(entry.findtext("atom:title", default="", namespaces=_ATOM_NS))
    abstract = clean_text(entry.findtext("atom:summary", default="", namespaces=_ATOM_NS))
    published = (entry.findtext("atom:published", default="", namespaces=_ATOM_NS) or "")[:10]
    authors = [
        clean_text(a.findtext("atom:name", default="", namespaces=_ATOM_NS))
        for a in entry.findall("atom:author", _ATOM_NS)
    ]
    authors = [a for a in authors if a]
    categories = [
        str(c.attrib.get("term") or "").strip()
        for c in entry.findall("atom:category", _ATOM_NS)
        if c.attrib.get("term")
    ]
    pdf_url = f"https://arxiv.org/pdf/{arxiv_id}"
    abs_url = f"https://arxiv.org/abs/{arxiv_id}"
    for link in entry.findall("atom:link", _ATOM_NS):
        href = link.attrib.get("href")
        if link.attrib.get("title") == "pdf" and href:
            safe_pdf = upgrade_https(href, safe_only=True)
            if safe_pdf:
                pdf_url = safe_pdf
        elif link.attrib.get("rel") == "alternate" and href:
            safe_abs = upgrade_https(href, safe_only=True)
            if safe_abs:
                abs_url = safe_abs

    return {
        "title": title,
        "abstract": abstract,
        "published": published,
        "authors": authors,
        "categories": categories,
        "pdf_url": pdf_url,
        "abs_url": abs_url,
    }


def _fetch_arxiv_from_abs_html(arxiv_id: str) -> dict[str, Any] | None:
    abs_url = f"https://arxiv.org/abs/{arxiv_id}"
    try:
        html_text, final_url = fetch_html_page(abs_url, timeout=12)
    except VideoSummaryError:
        return None
    soup = BeautifulSoup(html_text, "html.parser")

    def _meta_vals(name: str) -> list[str]:
        return [
            clean_text(str(tag.get("content") or ""))
            for tag in soup.find_all("meta", attrs={"name": name})
            if clean_text(str(tag.get("content") or ""))
        ]

    titles = _meta_vals("citation_title")
    title = titles[0] if titles else ""
    if not title:
        h1 = soup.select_one("h1.title")
        if h1:
            title = clean_text(re.sub(r"^Title:\s*", "", h1.get_text(" ", strip=True), flags=re.I))

    authors = _meta_vals("citation_author")
    if not authors:
        authors = [clean_text(a.get_text(" ", strip=True)) for a in soup.select(".authors a") if a.get_text(strip=True)]

    dates = _meta_vals("citation_date") or _meta_vals("citation_online_date")
    published = dates[0].replace("/", "-")[:10] if dates else ""
    pdfs = _meta_vals("citation_pdf_url")
    pdf_url = upgrade_https(pdfs[0], safe_only=True) if pdfs else None
    pdf_url = pdf_url or f"https://arxiv.org/pdf/{arxiv_id}"

    abstract_el = soup.select_one("blockquote.abstract")
    abstract = ""
    if abstract_el:
        raw_abs = clean_text(abstract_el.get_text(" ", strip=True))
        abstract = re.sub(r"^Abstract:\s*", "", raw_abs, flags=re.I)

    categories: list[str] = []
    subj = soup.select_one("td.tablecell.subjects")
    if subj:
        categories = [c.strip() for c in re.findall(r"\(([a-z-]+(?:\.[A-Za-z-]+)?)\)", subj.get_text())]

    if not title and not abstract:
        return None
    return {
        "title": title,
        "abstract": abstract,
        "published": published,
        "authors": authors,
        "categories": categories,
        "pdf_url": pdf_url,
        "abs_url": final_url or abs_url,
    }


def _fetch_arxiv_from_hf_api(arxiv_id: str) -> dict[str, Any] | None:
    base_id = re.sub(r"v\d+$", "", arxiv_id)
    api_url = f"https://huggingface.co/api/papers/{urllib.parse.quote(base_id)}"
    try:
        payload = fetch_json_api(api_url, timeout=12)
    except VideoSummaryError:
        return None
    if not isinstance(payload, dict):
        return None
    title = clean_text(str(payload.get("title") or ""))
    abstract = clean_text(str(payload.get("summary") or ""))
    if not title and not abstract:
        return None
    published = str(payload.get("publishedAt") or "")[:10]
    authors = [
        clean_text(str(a.get("name") or ""))
        for a in (payload.get("authors") or [])
        if isinstance(a, dict) and clean_text(str(a.get("name") or ""))
    ]
    return {
        "title": title,
        "abstract": abstract,
        "published": published,
        "authors": authors,
        "categories": [],
        "pdf_url": f"https://arxiv.org/pdf/{arxiv_id}",
        "abs_url": f"https://arxiv.org/abs/{arxiv_id}",
    }


def _extract_arxiv_or_hf(url: str) -> ContentItem:
    platform, arxiv_id = _parse_arxiv_id(url)
    paper: dict[str, Any] | None = None
    atom_error: VideoSummaryError | None = None

    try:
        paper = _fetch_arxiv_from_atom(arxiv_id)
    except VideoSummaryError as exc:
        if "DTD" in str(exc) or "无效 XML" in str(exc) or "未在 arXiv 找到" in str(exc):
            raise
        atom_error = exc

    if paper is None:
        fetchers = (
            (_fetch_arxiv_from_hf_api, _fetch_arxiv_from_abs_html)
            if platform == "huggingface"
            else (_fetch_arxiv_from_abs_html, _fetch_arxiv_from_hf_api)
        )
        for fetcher in fetchers:
            paper = fetcher(arxiv_id)
            if paper is not None:
                break

    if paper is None:
        raise atom_error or VideoSummaryError(f"未能获取 arXiv 论文 {arxiv_id} 信息。")

    title = str(paper.get("title") or "")
    abstract = str(paper.get("abstract") or "")
    published = str(paper.get("published") or "")
    authors: list[str] = list(paper.get("authors") or [])
    categories: list[str] = list(paper.get("categories") or [])
    pdf_url = str(paper.get("pdf_url") or f"https://arxiv.org/pdf/{arxiv_id}")
    abs_url = str(paper.get("abs_url") or f"https://arxiv.org/abs/{arxiv_id}")

    if not title and not abstract:
        raise VideoSummaryError(f"arXiv 论文 {arxiv_id} 返回内容为空。")

    blocks: list[dict[str, Any]] = []
    meta_lines: list[str] = []
    if authors:
        meta_lines.append("作者: " + ", ".join(authors[:10]) + (" 等" if len(authors) > 10 else ""))
    if published:
        meta_lines.append(f"发布日期: {published}")
    if categories:
        meta_lines.append("分类: " + ", ".join(categories))
    meta_lines.append(f"PDF: {pdf_url}")
    blocks.append({"type": "text", "text": " | ".join(meta_lines)})

    if abstract:
        blocks.append({"type": "heading", "level": 2, "text": "Abstract"})
        blocks.append({"type": "text", "text": abstract})

    html_sections = _fetch_arxiv_html_sections(arxiv_id)
    if html_sections:
        blocks.extend(html_sections)

    source_url = url if platform == "huggingface" else abs_url
    author_str = ", ".join(authors[:3]) + (" et al." if len(authors) > 3 else "") if authors else None
    info = ContentInfo(
        title=title or f"arXiv:{arxiv_id}",
        content_type="article",
        external_id=arxiv_id,
        author=author_str,
        owner=author_str,
        description=abstract[:300] if abstract else None,
        embed_url=source_url,
        metadata={
            "arxiv_id": arxiv_id,
            "authors": authors,
            "published": published,
            "categories": categories,
            "pdf_url": pdf_url,
            "has_full_html": bool(html_sections),
        },
    )
    return build_document_item(platform, info, source_url, blocks=blocks, text=blocks_to_full_text(blocks))


# ── Discourse Forums ─────────────────────────────────────────────────────────

def _extract_discourse(url: str, raw_cookies: str | None = None) -> ContentItem:
    parsed = urllib.parse.urlparse(url)
    m = _DISCOURSE_TOPIC_RE.match(parsed.path or "")
    if not m:
        raise VideoSummaryError("未能从 Discourse 链接中解析主题 ID。")
    topic_id = m.group(1)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    json_url = f"{origin}/t/{topic_id}.json"

    try:
        payload = fetch_json_api(json_url, referer=origin, cookies=raw_cookies)
        if isinstance(payload, dict) and isinstance(payload.get("post_stream"), dict):
            posts = payload["post_stream"].get("posts") or []
            valid_posts = [p for p in posts if isinstance(p, dict) and (p.get("cooked") or "").strip()]
            if valid_posts:
                title = clean_text(str(payload.get("title") or "")) or f"Discourse #{topic_id}"
                op = valid_posts[0]
                op_author = clean_text(str(op.get("name") or op.get("username") or "")) or None
                avatar_tmpl = str(op.get("avatar_template") or "").replace("{size}", "120")
                raw_owner_pic = urllib.parse.urljoin(origin, avatar_tmpl) if avatar_tmpl else None
                owner_pic = None
                if raw_owner_pic and raw_owner_pic.startswith(("http://", "https://")):
                    try:
                        check_url_safety(raw_owner_pic)
                        owner_pic = raw_owner_pic
                    except VideoSummaryError:
                        owner_pic = None

                op_blocks = rich_html_to_blocks(str(op.get("cooked") or ""), base_url=origin)
                op_desc = blocks_to_full_text(op_blocks)[:300] or None
                blocks: list[dict[str, Any]] = list(op_blocks)

                for reply in valid_posts[1:16]:
                    post_no = reply.get("post_number") or ""
                    r_user = clean_text(str(reply.get("name") or reply.get("username") or "用户"))
                    blocks.append({"type": "heading", "level": 2, "text": f"回复 #{post_no} · {r_user}"})
                    blocks.extend(rich_html_to_blocks(str(reply.get("cooked") or ""), base_url=origin))

                text = blocks_to_full_text(blocks)
                if text:
                    canonical = f"{origin}/t/{payload.get('slug') or 'topic'}/{topic_id}"
                    info = ContentInfo(
                        title=title,
                        content_type="post",
                        external_id=topic_id,
                        author=op_author,
                        owner=op_author,
                        owner_pic=owner_pic,
                        description=op_desc,
                        embed_url=canonical,
                        metadata={"host": parsed.netloc, "topic_id": topic_id, "posts_count": payload.get("posts_count")},
                    )
                    return build_document_item("discourse", info, canonical, blocks=blocks, text=text)
    except VideoSummaryError:
        pass

    html_text, final_url = fetch_html_page(url, cookies=raw_cookies)
    soup = BeautifulSoup(html_text, "html.parser")
    meta = extract_page_metadata(html_text, final_url)
    posts_el = soup.select(".topic-body .cooked, .post .post-body, article[itemtype*='DiscussionForumPosting']")
    blocks = []
    for idx, node in enumerate(posts_el[:16]):
        if idx > 0:
            blocks.append({"type": "heading", "level": 2, "text": f"回复 #{idx + 1}"})
        blocks.extend(rich_html_to_blocks(str(node), base_url=origin))
    text = blocks_to_full_text(blocks)
    if not text:
        raise VideoSummaryError("未能从 Discourse 论坛页面提取帖子内容。")
    info = ContentInfo(
        title=meta.get("title") or f"Discourse #{topic_id}",
        content_type="post",
        external_id=topic_id,
        author=meta.get("author") or None,
        owner=meta.get("author") or None,
        description=meta.get("description") or None,
        embed_url=final_url,
        metadata={"host": parsed.netloc, "topic_id": topic_id},
    )
    return build_document_item("discourse", info, final_url, blocks=blocks, text=text)
