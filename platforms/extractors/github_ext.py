from __future__ import annotations

import base64
import binascii
import html as html_module
import http.client
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from core import SubtitleLine, VideoSummaryError, clean_text
from core.net import (
    MAX_TEXT_FETCH_BYTES,
    check_url_safety,
    decode_text_bytes,
    read_limited_response_bytes,
    url_has_domain,
)

from ..base import ContentInfo, ContentItem
from ..htmlblocks import blocks_to_sections, html_to_blocks, images_from_blocks

logger = logging.getLogger(__name__)

_GITHUB_UA = "Vidsight/1.0 (https://github.com/chuanyue98/vidsight)"
_RESERVED_OWNERS = frozenset({
    "about", "apps", "collections", "contact", "customer-stories", "enterprise",
    "events", "explore", "features", "issues", "login", "marketplace", "new",
    "notifications", "orgs", "organizations", "pricing", "pulls", "search",
    "security", "settings", "signup", "site", "sponsors", "topics", "trending",
    "users", "watching",
})
_RESERVED_GIST_SEGMENTS = frozenset({"discover", "forked", "starred", "mine", "login", "join"})
_RESERVED_GIST_SUBPATHS = frozenset({"starred", "followers", "following", "forks", "starring"})
_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".ico", ".avif"})
_MARKDOWN_EXTS = frozenset({".md", ".markdown", ".mdx", ".mkd"})

_MD_LINK_RE = re.compile(r'(!?\[[^\]]*\]\()([^)\s<>]+)((?:\s+"[^"]*")?\))')
_HTML_IMG_SRC_RE = re.compile(r'(<img\b[^>]*?\bsrc=["\'])([^"\']+)(["\'])', re.I)
_HTML_A_HREF_RE = re.compile(r'(<a\b[^>]*?\bhref=["\'])([^"\']+)(["\'])', re.I)
_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_MD_IMAGE_RE = re.compile(r"\[!\[[^\]]*\]\((https?://[^)\s]+)\)\]\([^)]+\)|!\[[^\]]*\]\((https?://[^)\s]+)\)")
_MD_FENCE_RE = re.compile(r"^(`{3,}|~{3,})(.*)$")


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        next_url = urllib.parse.urljoin(req.full_url, newurl)
        check_url_safety(next_url)
        return super().redirect_request(req, fp, code, msg, headers, next_url)


class _GitHubRateLimitError(VideoSummaryError):
    pass


def _parse_route(url: str) -> tuple[str, tuple[str, ...]] | None:
    if not url_has_domain(url, "github.com", "gist.github.com"):
        return None
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    segments = [seg for seg in parsed.path.split("/") if seg]
    if not segments:
        return None

    if host == "gist.github.com":
        if len(segments) == 1:
            if segments[0].lower() in _RESERVED_GIST_SEGMENTS:
                return None
            return ("gist", (segments[0],))
        if segments[1].lower() in _RESERVED_GIST_SUBPATHS:
            return None
        return ("gist", (segments[1],))

    if host != "github.com":
        return None

    owner = segments[0]
    if owner.lower() in _RESERVED_OWNERS or len(segments) < 2:
        return None
    repo = segments[1]
    if repo.endswith(".git") and len(repo) > 4:
        repo = repo[:-4]

    if len(segments) == 2:
        return ("repo", (owner, repo, ""))
    sub = segments[2]
    if sub == "tree" and len(segments) == 4:
        return ("repo", (owner, repo, segments[3]))
    if sub == "issues" and len(segments) >= 4 and segments[3].isdigit():
        return ("issue", (owner, repo, segments[3]))
    if sub == "pull" and len(segments) >= 4 and segments[3].isdigit():
        return ("pr", (owner, repo, segments[3]))
    if sub == "discussions" and len(segments) >= 4 and segments[3].isdigit():
        return ("discussion", (owner, repo, segments[3]))
    if sub == "blob" and len(segments) >= 5:
        return ("blob", (owner, repo, "/".join(segments[3:])))
    return None


def match(url: str) -> bool:
    return _parse_route(url) is not None


def _fetch_text_safe(
    url: str,
    *,
    accept: str = "text/html,application/xhtml+xml,*/*;q=0.8",
    max_bytes: int = MAX_TEXT_FETCH_BYTES,
) -> tuple[str, str]:
    check_url_safety(url)
    headers = {
        "User-Agent": _GITHUB_UA,
        "Accept": accept,
        "Accept-Language": "en-US,en;q=0.9",
    }
    if "api.github.com" in urllib.parse.urlparse(url).netloc.lower():
        headers["X-GitHub-Api-Version"] = "2022-11-28"
    opener = urllib.request.build_opener(_SafeRedirectHandler)
    req = urllib.request.Request(url, headers=headers)
    try:
        with opener.open(req, timeout=20) as response:
            final_url = response.geturl()
            check_url_safety(final_url)
            raw = read_limited_response_bytes(response, final_url, max_bytes=max_bytes)
            charset = response.headers.get_content_charset() or "utf-8"
            return decode_text_bytes(raw, charset), final_url
    except VideoSummaryError:
        raise
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            raise _GitHubRateLimitError(f"GitHub 限流或拒绝访问: HTTP {exc.code} ({url})") from exc
        raise VideoSummaryError(f"抓取 GitHub 失败: HTTP {exc.code} ({url})") from exc
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"抓取 GitHub 失败: {exc.reason} ({url})") from exc
    except Exception as exc:
        raise VideoSummaryError(f"抓取 GitHub 失败: {exc}") from exc


def _fetch_bytes_safe(url: str, *, max_bytes: int = MAX_TEXT_FETCH_BYTES) -> bytes:
    check_url_safety(url)
    opener = urllib.request.build_opener(_SafeRedirectHandler)
    req = urllib.request.Request(url, headers={"User-Agent": _GITHUB_UA, "Accept": "*/*"})
    try:
        with opener.open(req, timeout=20) as response:
            final_url = response.geturl()
            check_url_safety(final_url)
            return read_limited_response_bytes(response, final_url, max_bytes=max_bytes)
    except VideoSummaryError:
        raise
    except urllib.error.HTTPError as exc:
        raise VideoSummaryError(f"抓取 GitHub 文件失败: HTTP {exc.code} ({url})") from exc
    except urllib.error.URLError as exc:
        raise VideoSummaryError(f"抓取 GitHub 文件失败: {exc.reason} ({url})") from exc
    except (TimeoutError, http.client.HTTPException, OSError) as exc:
        raise VideoSummaryError(f"抓取 GitHub 文件失败: {exc} ({url})") from exc


def _fetch_api_json(url: str) -> Any:
    raw, _ = _fetch_text_safe(url, accept="application/vnd.github+json")
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise VideoSummaryError(f"GitHub API 返回了无效 JSON: {url}") from exc


def _rewrite_relative_urls(md_text: str, raw_root_base: str, raw_dir_base: str | None = None) -> str:
    dir_base = raw_dir_base or raw_root_base

    def _resolve(target: str) -> str:
        cleaned = target.strip()
        if not cleaned or cleaned.startswith(("#", "http://", "https://", "mailto:", "tel:", "data:", "javascript:")):
            return target
        if cleaned.startswith("//"):
            return "https:" + cleaned
        if cleaned.startswith("/"):
            return urllib.parse.urljoin(raw_root_base, cleaned.lstrip("/"))
        return urllib.parse.urljoin(dir_base, cleaned)

    text = _MD_LINK_RE.sub(lambda m: f"{m.group(1)}{_resolve(m.group(2))}{m.group(3)}", md_text)
    text = _HTML_IMG_SRC_RE.sub(lambda m: f"{m.group(1)}{_resolve(m.group(2))}{m.group(3)}", text)
    text = _HTML_A_HREF_RE.sub(lambda m: f"{m.group(1)}{_resolve(m.group(2))}{m.group(3)}", text)
    return text


def _markdown_to_blocks(md_text: str) -> list[dict[str, Any]]:
    if not md_text or not md_text.strip():
        return []

    blocks: list[dict[str, Any]] = []
    para_lines: list[str] = []
    quote_lines: list[str] = []
    code_lines: list[str] = []
    fence_char: str | None = None
    fence_len = 0

    def _flush_para() -> None:
        if not para_lines:
            return
        chunk = "\n".join(para_lines).strip()
        para_lines.clear()
        if not chunk:
            return
        # Extract inline standalone markdown/html images in reading order
        pos = 0
        for img_m in _MD_IMAGE_RE.finditer(chunk):
            before = clean_text(chunk[pos:img_m.start()])
            if before:
                blocks.append({"type": "text", "text": before})
            img_src = img_m.group(1) or img_m.group(2)
            if img_src:
                blocks.append({"type": "image", "src": img_src})
            pos = img_m.end()
        tail = chunk[pos:]
        if "<img" in tail.lower():
            for blk in html_to_blocks(tail):
                blocks.append(blk)
        else:
            cleaned = clean_text(tail)
            if cleaned:
                blocks.append({"type": "text", "text": cleaned})

    def _flush_quote() -> None:
        if not quote_lines:
            return
        q_text = clean_text("\n".join(quote_lines))
        quote_lines.clear()
        if q_text:
            blocks.append({"type": "quote", "text": q_text})

    for raw_line in md_text.replace("\r\n", "\n").replace("\r", "\n").splitlines():
        if fence_char is not None:
            close_m = _MD_FENCE_RE.match(raw_line.strip())
            if close_m and close_m.group(1)[0] == fence_char and len(close_m.group(1)) >= fence_len and not close_m.group(2).strip():
                code_text = "\n".join(code_lines).strip("\n")
                code_lines.clear()
                fence_char = None
                if code_text.strip():
                    blocks.append({"type": "code", "text": code_text})
                continue
            code_lines.append(raw_line)
            continue

        stripped = raw_line.strip()
        fence_m = _MD_FENCE_RE.match(stripped)
        if fence_m:
            _flush_para()
            _flush_quote()
            fence_char = fence_m.group(1)[0]
            fence_len = len(fence_m.group(1))
            code_lines.clear()
            continue

        if not stripped:
            _flush_para()
            _flush_quote()
            continue

        head_m = _MD_HEADING_RE.match(stripped)
        if head_m:
            _flush_para()
            _flush_quote()
            heading_text = clean_text(head_m.group(2))
            if heading_text:
                blocks.append({"type": "heading", "level": len(head_m.group(1)), "text": heading_text})
            continue

        if stripped.startswith(">"):
            _flush_para()
            quote_lines.append(stripped.lstrip(">").strip())
            continue

        _flush_quote()
        para_lines.append(raw_line)

    if fence_char is not None and code_lines:
        code_text = "\n".join(code_lines).strip("\n")
        if code_text.strip():
            blocks.append({"type": "code", "text": code_text})
    _flush_quote()
    _flush_para()
    return blocks


def _blocks_plain_text(blocks: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for block in blocks:
        if block.get("type") in ("heading", "text", "code", "quote"):
            text = (block.get("text") or "").strip()
            if text:
                parts.append(text)
    return "\n\n".join(parts).strip()


def _build_item(
    *,
    title: str,
    content_type: str,
    external_id: str,
    source_url: str,
    blocks: list[dict[str, Any]],
    author: str | None = None,
    owner_pic: str | None = None,
    description: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> ContentItem:
    images = images_from_blocks(blocks)
    sections = blocks_to_sections(blocks)
    body_text = _blocks_plain_text(blocks)
    transcript_text = f"{title}\n\n{body_text}".strip() if body_text else title
    merged_meta = dict(metadata or {})
    merged_meta["sections"] = sections
    info = ContentInfo(
        title=title,
        content_type=content_type,
        external_id=external_id,
        author=author,
        owner=author,
        owner_pic=owner_pic,
        description=description,
        pic=images[0] if images else None,
        embed_url=source_url,
        metadata=merged_meta,
    )
    return ContentItem(
        platform="github",
        info=info,
        source_url=source_url,
        media_url=source_url,
        embed_url=source_url,
        images=images or None,
        blocks=blocks or None,
        transcript=[SubtitleLine(start=0, end=0, text=transcript_text)] if transcript_text else None,
        transcript_source="text" if transcript_text else None,
        requires_asr=False,
    )


def _meta_content(page_html: str, name: str) -> str | None:
    target = name.lower()
    for tag in re.finditer(r"<meta\b([^>]*)>", page_html, re.I):
        attrs = tag.group(1)
        prop_m = re.search(r"""(?:property|name)\s*=\s*(?:["']([^"']+)["']|([^\s>]+))""", attrs, re.I)
        if not prop_m:
            continue
        prop_val = (prop_m.group(1) or prop_m.group(2) or "").strip().lower()
        if prop_val != target:
            continue
        content_m = re.search(r"""content\s*=\s*(?:["']([^"']*)["']|([^\s>]+))""", attrs, re.I)
        if content_m:
            raw = content_m.group(1) if content_m.group(1) is not None else content_m.group(2)
            cleaned = clean_text(raw or "")
            if cleaned:
                return cleaned
    return None


def _find_balanced_tag_spans(page_html: str, open_pattern: str, tag_name: str, limit: int = 30) -> list[tuple[int, int, str]]:
    results: list[tuple[int, int, str]] = []
    token_re = re.compile(rf"<(/?){tag_name}\b", re.I)
    for open_m in re.finditer(open_pattern, page_html, re.I):
        start = open_m.end()
        depth = 1
        end = len(page_html)
        for tok in token_re.finditer(page_html, start):
            depth += -1 if tok.group(1) else 1
            if depth == 0:
                end = tok.start()
                break
        results.append((open_m.start(), end, page_html[start:end]))
        if len(results) >= limit:
            break
    return results


def _slice_balanced_tag(page_html: str, start_pattern: str, tag_name: str) -> str | None:
    hits = _find_balanced_tag_spans(page_html, start_pattern, tag_name, limit=1)
    return hits[0][2] if hits else None


def _extract_repo_html_fallback(owner: str, repo: str, branch: str, source_url: str) -> ContentItem:
    page_html, final_url = _fetch_text_safe(source_url)
    title = _meta_content(page_html, "og:title") or f"{owner}/{repo}"
    desc = _meta_content(page_html, "og:description")
    article_html = _slice_balanced_tag(page_html, r'<article[^>]*class="[^"]*markdown-body[^"]*"[^>]*>', "article") or ""
    effective_branch = branch or "HEAD"
    raw_base = f"https://raw.githubusercontent.com/{owner}/{repo}/{effective_branch}/"
    article_html = _rewrite_relative_urls(article_html, raw_base)
    blocks: list[dict[str, Any]] = []
    if desc:
        blocks.append({"type": "text", "text": desc})
    if article_html:
        blocks.extend(html_to_blocks(article_html))
    if not blocks and not desc:
        raise VideoSummaryError(f"未能从 GitHub 仓库页面提取内容: {owner}/{repo}")
    return _build_item(
        title=title,
        content_type="article",
        external_id=f"{owner}/{repo}",
        source_url=final_url,
        blocks=blocks,
        author=owner,
        description=desc,
        metadata={"owner": owner, "repo": repo, "branch": effective_branch, "source": "html_fallback"},
    )


def _extract_repo(owner: str, repo: str, branch_hint: str, source_url: str) -> ContentItem:
    repo_api_url = f"https://api.github.com/repos/{owner}/{repo}"
    try:
        repo_data = _fetch_api_json(repo_api_url)
    except VideoSummaryError as exc:
        logger.info("GitHub repo API fallback to HTML (%s)", exc)
        return _extract_repo_html_fallback(owner, repo, branch_hint, source_url)

    if not isinstance(repo_data, dict):
        return _extract_repo_html_fallback(owner, repo, branch_hint, source_url)

    default_branch = branch_hint or str(repo_data.get("default_branch") or "main")
    full_name = str(repo_data.get("full_name") or f"{owner}/{repo}")
    description = clean_text(str(repo_data.get("description") or "")) or None
    stars = repo_data.get("stargazers_count")
    language = repo_data.get("language")
    topics = repo_data.get("topics") if isinstance(repo_data.get("topics"), list) else []
    owner_obj = repo_data.get("owner") if isinstance(repo_data.get("owner"), dict) else {}
    owner_pic = owner_obj.get("avatar_url")

    readme_md = ""
    raw_base = f"https://raw.githubusercontent.com/{owner}/{repo}/{default_branch}/"
    readme_api_url = f"https://api.github.com/repos/{owner}/{repo}/readme"
    if branch_hint:
        readme_api_url += f"?ref={urllib.parse.quote(branch_hint)}"

    try:
        readme_data = _fetch_api_json(readme_api_url)
        if isinstance(readme_data, dict):
            if readme_data.get("content") and readme_data.get("encoding") == "base64":
                try:
                    readme_md = base64.b64decode(readme_data["content"]).decode("utf-8", errors="replace")
                except (binascii.Error, ValueError):
                    readme_md = ""
            if not readme_md and readme_data.get("download_url"):
                readme_md, _ = _fetch_text_safe(str(readme_data["download_url"]), accept="text/plain,*/*")
    except VideoSummaryError:
        try:
            readme_md, _ = _fetch_text_safe(f"{raw_base}README.md", accept="text/plain,*/*")
        except VideoSummaryError:
            readme_md = ""

    meta_parts = []
    if stars is not None:
        meta_parts.append(f"Stars: {stars}")
    if language:
        meta_parts.append(f"Language: {language}")
    if topics:
        meta_parts.append(f"Topics: {', '.join(str(t) for t in topics[:10])}")

    blocks: list[dict[str, Any]] = []
    if description:
        blocks.append({"type": "text", "text": description})
    if meta_parts:
        blocks.append({"type": "text", "text": " | ".join(meta_parts)})
    if readme_md:
        rewritten = _rewrite_relative_urls(readme_md, raw_base)
        blocks.extend(_markdown_to_blocks(rewritten))

    return _build_item(
        title=full_name,
        content_type="article",
        external_id=full_name,
        source_url=str(repo_data.get("html_url") or source_url),
        blocks=blocks,
        author=owner,
        owner_pic=owner_pic if isinstance(owner_pic, str) else None,
        description=description,
        metadata={
            "owner": owner,
            "repo": repo,
            "branch": default_branch,
            "stars": stars,
            "language": language,
            "topics": topics,
        },
    )


def _extract_thread_html_fallback(source_url: str, external_id: str, kind_label: str) -> ContentItem:
    page_html, final_url = _fetch_text_safe(source_url)
    title_m = re.search(r'<bdi[^>]*class="[^"]*js-issue-title[^"]*"[^>]*>(.*?)</bdi>', page_html, re.I | re.S)
    if not title_m:
        title_m = re.search(r"<h1[^>]*>(.*?)</h1>", page_html, re.I | re.S)
    title = clean_text(title_m.group(1)) if title_m else (_meta_content(page_html, "og:title") or f"GitHub {kind_label}")

    state_m = re.search(r'<span[^>]*class="[^"]*\bState\b[^"]*"[^>]*>(.*?)</span>', page_html, re.I | re.S)
    state = clean_text(state_m.group(1)) if state_m else ""

    blocks: list[dict[str, Any]] = []
    if state:
        blocks.append({"type": "text", "text": f"State: {state}"})

    # Extract timeline comment bodies in order (balanced tag slicing + nearest preceding author)
    spans = _find_balanced_tag_spans(page_html, r'<td[^>]*class="[^"]*comment-body[^"]*"[^>]*>', "td")
    if not spans:
        spans = _find_balanced_tag_spans(
            page_html,
            r'<div[^>]*class="[^"]*(?:comment-body|js-comment-body)[^"]*"[^>]*>',
            "div",
        )

    author_re = re.compile(r'<a[^>]*class="[^"]*\bauthor\b[^"]*"[^>]*>(.*?)</a>', re.I | re.S)
    op_author: str | None = None
    prev_end = 0

    for idx, (open_start, body_end, body_html) in enumerate(spans[:30]):
        parsed_blocks = html_to_blocks(body_html)
        preceding_authors = author_re.findall(page_html[prev_end:open_start])
        prev_end = body_end
        c_author = clean_text(preceding_authors[-1]) if preceding_authors else ""
        if idx == 0 and c_author:
            op_author = c_author
        if not parsed_blocks:
            continue
        if idx > 0:
            header = f"Comment by @{c_author}" if c_author else f"Comment #{idx}"
            blocks.append({"type": "heading", "level": 3, "text": header})
        blocks.extend(parsed_blocks)

    if not blocks:
        desc = _meta_content(page_html, "og:description")
        if desc:
            blocks.append({"type": "text", "text": desc})
    if not blocks:
        raise VideoSummaryError(f"未能从 GitHub {kind_label} 页面提取到公开内容。")

    return _build_item(
        title=title,
        content_type="post",
        external_id=external_id,
        source_url=final_url,
        blocks=blocks,
        author=op_author,
        description=_meta_content(page_html, "og:description"),
        metadata={"state": state or None, "source": "html_fallback"},
    )


def _extract_issue(owner: str, repo: str, num: str, source_url: str) -> ContentItem:
    issue_api = f"https://api.github.com/repos/{owner}/{repo}/issues/{num}"
    try:
        issue = _fetch_api_json(issue_api)
    except VideoSummaryError:
        return _extract_thread_html_fallback(source_url, f"{owner}/{repo}#issue-{num}", "Issue")

    if not isinstance(issue, dict):
        return _extract_thread_html_fallback(source_url, f"{owner}/{repo}#issue-{num}", "Issue")

    title = clean_text(str(issue.get("title") or "")) or f"{owner}/{repo} #{num}"
    state = str(issue.get("state") or "")
    labels = [str(lbl.get("name")) for lbl in (issue.get("labels") or []) if isinstance(lbl, dict) and lbl.get("name")]
    user = issue.get("user") if isinstance(issue.get("user"), dict) else {}
    author = user.get("login")
    owner_pic = user.get("avatar_url")

    meta_parts = [f"Issue #{num}"]
    if state:
        meta_parts.append(f"State: {state}")
    if labels:
        meta_parts.append(f"Labels: {', '.join(labels)}")
    if author:
        meta_parts.append(f"Author: @{author}")

    blocks: list[dict[str, Any]] = [{"type": "text", "text": " | ".join(meta_parts)}]
    body = str(issue.get("body") or "").strip()
    if body:
        blocks.extend(_markdown_to_blocks(body))

    try:
        comments = _fetch_api_json(f"https://api.github.com/repos/{owner}/{repo}/issues/{num}/comments?per_page=30")
    except VideoSummaryError:
        comments = []

    if isinstance(comments, list) and comments:
        blocks.append({"type": "heading", "level": 2, "text": f"Comments ({len(comments)})"})
        for comment in comments[:30]:
            if not isinstance(comment, dict):
                continue
            c_user = (comment.get("user") or {}).get("login") if isinstance(comment.get("user"), dict) else None
            c_body = str(comment.get("body") or "").strip()
            if not c_body:
                continue
            blocks.append({"type": "heading", "level": 3, "text": f"@{c_user or 'unknown'}"})
            blocks.extend(_markdown_to_blocks(c_body))

    return _build_item(
        title=title,
        content_type="post",
        external_id=f"{owner}/{repo}#issue-{num}",
        source_url=str(issue.get("html_url") or source_url),
        blocks=blocks,
        author=author if isinstance(author, str) else None,
        owner_pic=owner_pic if isinstance(owner_pic, str) else None,
        description=" | ".join(meta_parts),
        metadata={"owner": owner, "repo": repo, "issue_number": num, "state": state, "labels": labels},
    )


def _extract_pr(owner: str, repo: str, num: str, source_url: str) -> ContentItem:
    pr_api = f"https://api.github.com/repos/{owner}/{repo}/pulls/{num}"
    try:
        pr = _fetch_api_json(pr_api)
    except VideoSummaryError:
        return _extract_thread_html_fallback(source_url, f"{owner}/{repo}#pr-{num}", "PR")

    if not isinstance(pr, dict):
        return _extract_thread_html_fallback(source_url, f"{owner}/{repo}#pr-{num}", "PR")

    title = clean_text(str(pr.get("title") or "")) or f"{owner}/{repo} PR #{num}"
    state = "merged" if pr.get("merged") else str(pr.get("state") or "")
    base_ref = (pr.get("base") or {}).get("ref") if isinstance(pr.get("base"), dict) else None
    head_ref = (pr.get("head") or {}).get("ref") if isinstance(pr.get("head"), dict) else None
    changed_files = pr.get("changed_files")
    additions = pr.get("additions")
    deletions = pr.get("deletions")
    user = pr.get("user") if isinstance(pr.get("user"), dict) else {}
    author = user.get("login")
    owner_pic = user.get("avatar_url")

    meta_parts = [f"PR #{num}"]
    if state:
        meta_parts.append(f"State: {state}")
    if base_ref and head_ref:
        meta_parts.append(f"{base_ref} <- {head_ref}")
    if changed_files is not None:
        diff_stat = f"{changed_files} files"
        if additions is not None and deletions is not None:
            diff_stat += f" (+{additions}/-{deletions})"
        meta_parts.append(diff_stat)
    if author:
        meta_parts.append(f"Author: @{author}")

    blocks: list[dict[str, Any]] = [{"type": "text", "text": " | ".join(meta_parts)}]
    body = str(pr.get("body") or "").strip()
    if body:
        blocks.extend(_markdown_to_blocks(body))

    issue_comments: list[Any] = []
    review_comments: list[Any] = []
    try:
        res = _fetch_api_json(f"https://api.github.com/repos/{owner}/{repo}/issues/{num}/comments?per_page=30")
        if isinstance(res, list):
            issue_comments = res
    except VideoSummaryError:
        pass
    try:
        res = _fetch_api_json(f"https://api.github.com/repos/{owner}/{repo}/pulls/{num}/comments?per_page=30")
        if isinstance(res, list):
            review_comments = res
    except VideoSummaryError:
        pass

    if issue_comments:
        blocks.append({"type": "heading", "level": 2, "text": f"Comments ({len(issue_comments)})"})
        for comment in issue_comments[:25]:
            if not isinstance(comment, dict):
                continue
            c_user = (comment.get("user") or {}).get("login") if isinstance(comment.get("user"), dict) else None
            c_body = str(comment.get("body") or "").strip()
            if not c_body:
                continue
            blocks.append({"type": "heading", "level": 3, "text": f"@{c_user or 'unknown'}"})
            blocks.extend(_markdown_to_blocks(c_body))

    if review_comments:
        blocks.append({"type": "heading", "level": 2, "text": f"Review Comments ({len(review_comments)})"})
        for rc in review_comments[:25]:
            if not isinstance(rc, dict):
                continue
            c_user = (rc.get("user") or {}).get("login") if isinstance(rc.get("user"), dict) else None
            path_ctx = rc.get("path") or ""
            c_body = str(rc.get("body") or "").strip()
            if not c_body:
                continue
            hdr = f"@{c_user or 'unknown'}" + (f" ({path_ctx})" if path_ctx else "")
            blocks.append({"type": "heading", "level": 3, "text": hdr})
            blocks.extend(_markdown_to_blocks(c_body))

    return _build_item(
        title=title,
        content_type="post",
        external_id=f"{owner}/{repo}#pr-{num}",
        source_url=str(pr.get("html_url") or source_url),
        blocks=blocks,
        author=author if isinstance(author, str) else None,
        owner_pic=owner_pic if isinstance(owner_pic, str) else None,
        description=" | ".join(meta_parts),
        metadata={
            "owner": owner,
            "repo": repo,
            "pr_number": num,
            "state": state,
            "base": base_ref,
            "head": head_ref,
            "changed_files": changed_files,
        },
    )


def _extract_blob(owner: str, repo: str, ref_and_path: str, source_url: str) -> ContentItem:
    raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{ref_and_path}"
    filename = ref_and_path.rsplit("/", 1)[-1]
    ext = ("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else ""

    if ext in _IMAGE_EXTS:
        blocks = [{"type": "image", "src": raw_url}]
        return _build_item(
            title=f"{filename} ({owner}/{repo})",
            content_type="article",
            external_id=f"{owner}/{repo}:{ref_and_path}",
            source_url=source_url,
            blocks=blocks,
            author=owner,
            metadata={"owner": owner, "repo": repo, "path": ref_and_path, "raw_url": raw_url},
        )

    raw_bytes = _fetch_bytes_safe(raw_url, max_bytes=MAX_TEXT_FETCH_BYTES)
    if b"\x00" in raw_bytes:
        raise VideoSummaryError(f"GitHub 文件是二进制文件，不支持文本总结: {filename}")
    text = decode_text_bytes(raw_bytes, "utf-8")

    if ext in _MARKDOWN_EXTS:
        ref = ref_and_path.split("/", 1)[0]
        raw_root = f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/"
        dir_part = ref_and_path.rsplit("/", 1)[0] if "/" in ref_and_path else ref
        raw_dir = f"https://raw.githubusercontent.com/{owner}/{repo}/{dir_part}/"
        blocks = _markdown_to_blocks(_rewrite_relative_urls(text, raw_root, raw_dir))
    else:
        blocks = [{"type": "heading", "level": 2, "text": filename}]
        if text.strip():
            blocks.append({"type": "code", "text": text.strip("\n")})

    return _build_item(
        title=f"{filename} ({owner}/{repo})",
        content_type="article",
        external_id=f"{owner}/{repo}:{ref_and_path}",
        source_url=source_url,
        blocks=blocks,
        author=owner,
        description=f"{owner}/{repo}/{ref_and_path}",
        metadata={"owner": owner, "repo": repo, "path": ref_and_path, "raw_url": raw_url},
    )


def _extract_gist_html_fallback(gist_id: str, source_url: str) -> ContentItem:
    page_html, final_url = _fetch_text_safe(f"https://gist.github.com/{gist_id}")
    title = _meta_content(page_html, "og:title") or f"Gist {gist_id}"
    desc = _meta_content(page_html, "og:description")
    blocks: list[dict[str, Any]] = []
    if desc:
        blocks.append({"type": "text", "text": desc})

    file_containers = _find_balanced_tag_spans(page_html, r'<div[^>]*class="[^"]*\bfile\b[^"]*"[^>]*>', "div", limit=20)
    if file_containers:
        for idx, (_, _, box_html) in enumerate(file_containers):
            name_m = re.search(r'<strong[^>]*class="[^"]*gist-blob-name[^"]*"[^>]*>(.*?)</strong>', box_html, re.I | re.S)
            fname = clean_text(name_m.group(1)) if name_m else f"File {idx + 1}"
            md_m = re.search(r'<article[^>]*class="[^"]*markdown-body[^"]*"[^>]*>(.*?)</article>', box_html, re.I | re.S)
            if md_m:
                blocks.append({"type": "heading", "level": 3, "text": fname})
                blocks.extend(html_to_blocks(md_m.group(1)))
                continue
            table_m = re.search(r'<table[^>]*class="[^"]*highlight[^"]*"[^>]*>(.*?)</table>', box_html, re.I | re.S)
            if table_m:
                lines = re.findall(r'<td[^>]*class="[^"]*blob-code-inner[^"]*"[^>]*>(.*?)</td>', table_m.group(1), re.I | re.S)
                code_text = "\n".join(html_module.unescape(re.sub(r"<[^>]+>", "", ln)) for ln in lines)
                if code_text.strip():
                    blocks.append({"type": "heading", "level": 3, "text": fname})
                    blocks.append({"type": "code", "text": code_text.rstrip()})
    else:
        for md_html in re.findall(r'<article[^>]*class="[^"]*markdown-body[^"]*"[^>]*>(.*?)</article>', page_html, re.I | re.S):
            blocks.extend(html_to_blocks(md_html))

        file_names = re.findall(r'<strong[^>]*class="[^"]*gist-blob-name[^"]*"[^>]*>(.*?)</strong>', page_html, re.I | re.S)
        code_tables = re.findall(r'<table[^>]*class="[^"]*highlight[^"]*"[^>]*>(.*?)</table>', page_html, re.I | re.S)
        for idx, table_html in enumerate(code_tables):
            fname = clean_text(file_names[idx]) if idx < len(file_names) else f"File {idx + 1}"
            lines = re.findall(r'<td[^>]*class="[^"]*blob-code-inner[^"]*"[^>]*>(.*?)</td>', table_html, re.I | re.S)
            code_text = "\n".join(html_module.unescape(re.sub(r"<[^>]+>", "", ln)) for ln in lines)
            if code_text.strip():
                blocks.append({"type": "heading", "level": 3, "text": fname})
                blocks.append({"type": "code", "text": code_text.rstrip()})

    if not blocks:
        raise VideoSummaryError(f"未能从 Gist 页面提取到内容: {gist_id}")
    return _build_item(
        title=title,
        content_type="article",
        external_id=f"gist-{gist_id}",
        source_url=final_url,
        blocks=blocks,
        description=desc,
        metadata={"gist_id": gist_id, "source": "html_fallback"},
    )


def _extract_gist(gist_id: str, source_url: str) -> ContentItem:
    api_url = f"https://api.github.com/gists/{urllib.parse.quote(gist_id)}"
    try:
        gist = _fetch_api_json(api_url)
    except VideoSummaryError:
        return _extract_gist_html_fallback(gist_id, source_url)

    if not isinstance(gist, dict):
        return _extract_gist_html_fallback(gist_id, source_url)

    description = clean_text(str(gist.get("description") or "")) or None
    owner_obj = gist.get("owner") if isinstance(gist.get("owner"), dict) else {}
    author = owner_obj.get("login")
    owner_pic = owner_obj.get("avatar_url")
    files = gist.get("files") if isinstance(gist.get("files"), dict) else {}

    blocks: list[dict[str, Any]] = []
    if description:
        blocks.append({"type": "text", "text": description})

    file_names: list[str] = []
    for fname, file_obj in files.items():
        if not isinstance(file_obj, dict):
            continue
        file_names.append(str(fname))
        content = file_obj.get("content")
        if (file_obj.get("truncated") or not content) and file_obj.get("raw_url"):
            try:
                content, _ = _fetch_text_safe(str(file_obj["raw_url"]), accept="text/plain,*/*")
            except VideoSummaryError:
                content = content or ""
        if not isinstance(content, str) or not content.strip():
            continue

        blocks.append({"type": "heading", "level": 3, "text": str(fname)})
        ext = ("." + str(fname).rsplit(".", 1)[-1].lower()) if "." in str(fname) else ""
        if ext in _MARKDOWN_EXTS:
            blocks.extend(_markdown_to_blocks(content))
        else:
            blocks.append({"type": "code", "text": content.strip("\n")})

    title = description or (file_names[0] if file_names else f"Gist {gist_id}")
    return _build_item(
        title=title,
        content_type="article",
        external_id=f"gist-{gist_id}",
        source_url=str(gist.get("html_url") or source_url),
        blocks=blocks,
        author=author if isinstance(author, str) else None,
        owner_pic=owner_pic if isinstance(owner_pic, str) else None,
        description=description,
        metadata={"gist_id": gist_id, "files": file_names},
    )


def extract(url: str) -> ContentItem:
    check_url_safety(url)
    route = _parse_route(url)
    if route is None:
        raise VideoSummaryError("未能识别的 GitHub/Gist 链接格式。")
    kind, parts = route
    if kind == "repo":
        return _extract_repo(parts[0], parts[1], parts[2], url)
    if kind == "issue":
        return _extract_issue(parts[0], parts[1], parts[2], url)
    if kind == "pr":
        return _extract_pr(parts[0], parts[1], parts[2], url)
    if kind == "discussion":
        owner, repo, num = parts
        return _extract_thread_html_fallback(
            f"https://github.com/{owner}/{repo}/discussions/{num}",
            f"{owner}/{repo}#discussion-{num}",
            "Discussion",
        )
    if kind == "blob":
        return _extract_blob(parts[0], parts[1], parts[2], url)
    if kind == "gist":
        return _extract_gist(parts[0], url)
    raise VideoSummaryError("暂不支持该 GitHub 链接类型。")
