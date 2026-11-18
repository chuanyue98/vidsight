"""vidsight extract — raw platform content extraction without ASR or LLM.

Usage:
  vidsight extract <url> [--format json|markdown|text|srt] [--ocr]
                         [--cookies STR] [--save] [--db-path PATH]
                         [-o/--output FILE]
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
from pathlib import Path

from core.export import to_srt
from core.models import VideoSummaryError
from core.textproc import normalize_url, transcript_lines_to_text


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vidsight extract",
        description="Extract raw platform content (no ASR, no LLM)",
    )
    parser.add_argument("url", help="Supported URL to extract")
    parser.add_argument(
        "--format",
        default="text",
        choices=["json", "markdown", "text", "srt"],
        help="Output format: json, markdown, text, or srt (default: text)",
    )
    parser.add_argument(
        "--ocr",
        action="store_true",
        help="Run OCR on images after extraction",
    )
    parser.add_argument(
        "--cookies",
        default="",
        metavar="STR",
        help="Raw cookie string to pass to the extractor",
    )
    parser.add_argument(
        "--save",
        action="store_true",
        help="Save extracted content to library database",
    )
    parser.add_argument(
        "--db-path",
        metavar="PATH",
        help="Path to SQLite library database (default: library.db)",
    )
    parser.add_argument(
        "--output",
        "-o",
        metavar="FILE",
        help="Write output to file instead of stdout",
    )
    return parser


def _build_entry_id_simple(item: object) -> str:
    """Build a simple entry ID from platform + source_url."""
    platform = getattr(item, "platform", "unknown") or "unknown"
    source_url = getattr(item, "source_url", "") or ""
    info = getattr(item, "info", None)
    external_id = getattr(info, "external_id", None) if info else None
    if external_id:
        return f"{platform}:{external_id}"
    # Fallback: hash the URL
    import hashlib
    url_hash = hashlib.sha256(source_url.encode()).hexdigest()[:16]
    return f"{platform}:{url_hash}"


def _item_to_markdown(item: object) -> str:
    """Format a ContentItem as clean Markdown."""
    info = getattr(item, "info", None)
    title = (getattr(info, "title", None) or "") if info else ""
    author = (getattr(info, "author", None) or getattr(info, "owner", None) or "") if info else ""
    platform = getattr(item, "platform", "") or ""
    source_url = getattr(item, "source_url", "") or ""
    media_url = getattr(item, "media_url", None) or ""
    images = getattr(item, "images", None) or []
    transcript = getattr(item, "transcript", None) or []
    blocks = getattr(item, "blocks", None) or []

    lines = []
    if title:
        lines.append(f"# {title}\n")
    if author:
        lines.append(f"**作者**: {author}")
    if platform:
        lines.append(f"**平台**: {platform}")
    if source_url:
        lines.append(f"**来源**: {source_url}")
    if lines:
        lines.append("")

    # Transcript / body content
    if transcript:
        lines.append("## 内容\n")
        for line in transcript:
            text = getattr(line, "text", "") or ""
            if text:
                lines.append(text)
        lines.append("")
    elif blocks:
        lines.append("## 内容\n")
        for block in blocks:
            btype = block.get("type", "")
            text = block.get("text", "")
            if btype == "heading" and text:
                level = block.get("level", 2)
                lines.append(f"{'#' * level} {text}\n")
            elif btype in ("text", "quote", "ocr_text") and text:
                lines.append(text)
            elif btype == "code" and text:
                lang = block.get("lang", "")
                lines.append(f"```{lang}\n{text}\n```")
            elif btype == "image":
                src = block.get("src", "")
                if src:
                    lines.append(f"![]({src})")
        lines.append("")

    # Images
    if images:
        lines.append("## 图片\n")
        for img_url in images:
            lines.append(f"- {img_url}")
        lines.append("")

    # Media link
    if media_url and media_url != source_url:
        lines.append(f"**媒体直链**: {media_url}")

    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(args_list)

    try:
        normalized_url = normalize_url(args.url)
    except Exception as exc:
        print(f"错误: 无效的 URL: {exc}", file=sys.stderr)
        return 1

    # Import lazily to keep startup fast
    try:
        from platforms import extract_raw
    except ImportError as exc:
        print(f"错误: 无法导入平台模块: {exc}", file=sys.stderr)
        return 1

    try:
        item = extract_raw(normalized_url, raw_cookies=args.cookies or None)
    except VideoSummaryError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1

    # Apply OCR if requested
    if args.ocr and getattr(item, "images", None):
        try:
            from core.perception import apply_ocr_to_blocks_and_lines, enrich_with_ocr

            ocr_text = enrich_with_ocr(item.images)
            if ocr_text:
                new_blocks, new_lines = apply_ocr_to_blocks_and_lines(
                    item.blocks,
                    item.transcript,
                    ocr_text,
                    fallback_title=item.info.title if item.info else "",
                )
                item.blocks = new_blocks or None
                item.transcript = new_lines or None
        except Exception as exc:
            print(f"警告: OCR 处理失败: {exc}", file=sys.stderr)

    # Format output
    fmt = args.format.lower()
    output_content: str

    if fmt == "json":
        from core.perception import serialize_raw_content

        entry_id = _build_entry_id_simple(item)
        raw_dict = serialize_raw_content(item, entry_id=entry_id)
        output_content = json.dumps(raw_dict, ensure_ascii=False, indent=2)

    elif fmt == "markdown":
        output_content = _item_to_markdown(item)

    elif fmt == "text":
        transcript = getattr(item, "transcript", None) or []
        if transcript:
            output_content = transcript_lines_to_text(transcript)
        elif getattr(item, "blocks", None):
            from platforms.media_helpers import blocks_to_full_text

            output_content = blocks_to_full_text(item.blocks or [])
        else:
            info = getattr(item, "info", None)
            output_content = getattr(info, "title", "") or ""

    elif fmt == "srt":
        transcript = getattr(item, "transcript", None) or []
        if not transcript:
            print("提示: 该内容没有字幕/转写文本，无法输出 SRT 格式。", file=sys.stderr)
            return 1
        lines_dicts = [
            {
                "start": getattr(ln, "start", 0),
                "end": getattr(ln, "end", 0),
                "text": getattr(ln, "text", ""),
            }
            for ln in transcript
        ]
        output_content = to_srt(lines_dicts)

    else:
        print(f"错误: 不支持的输出格式: {fmt!r}", file=sys.stderr)
        return 1

    # Save to library if requested
    if args.save:
        try:
            from web.library import init_db, save_analysis

            db_path = Path(args.db_path or os.environ.get("VIDSIGHT_DB_PATH") or "library.db")
            db_path.parent.mkdir(parents=True, exist_ok=True)
            init_db(db_path)

            info = getattr(item, "info", None)
            transcript_obj = getattr(item, "transcript", None) or []
            plain_text = transcript_lines_to_text(transcript_obj)
            from core.textproc import transcript_lines_to_timestamped_text

            timestamped_text = transcript_lines_to_timestamped_text(transcript_obj)
            lines_dicts_save = [
                {
                    "start": getattr(ln, "start", 0),
                    "end": getattr(ln, "end", 0),
                    "text": getattr(ln, "text", ""),
                }
                for ln in transcript_obj
            ]
            entry_id = _build_entry_id_simple(item)
            summary = {
                "title": getattr(info, "title", "") if info else "",
                "overview": "",
                "key_points": [],
                "chapter_outline": [],
                "keywords": [],
                "action_items": [],
                "mode": "raw",
            }
            payload = {
                "video": {
                    "id": entry_id,
                    "title": getattr(info, "title", "") if info else "",
                    "owner": (
                        getattr(info, "author", None) or getattr(info, "owner", None) or ""
                    ) if info else "",
                    "owner_pic": getattr(info, "owner_pic", None) if info else None,
                    "description": getattr(info, "description", None) or "" if info else "",
                    "pic": getattr(info, "pic", None) if info else None,
                    "duration": getattr(info, "duration", None) if info else None,
                    "source_url": item.source_url,
                    "embed_url": item.embed_url or item.source_url or "",
                    "source": getattr(item, "transcript_source", None) or "raw",
                    "platform": item.platform,
                    "external_id": getattr(info, "external_id", None) if info else None,
                    "media_url": item.media_url,
                    "images": list(item.images or []),
                    "content_type": getattr(info, "content_type", "note") if info else "note",
                },
                "transcript": {
                    "plain_text": plain_text,
                    "timestamped_text": timestamped_text,
                    "lines": lines_dicts_save,
                    "line_count": len(lines_dicts_save),
                    "blocks": item.blocks,
                },
                "summary": summary,
            }
            save_analysis(payload, db_path)
        except Exception as exc:
            print(f"警告: 无法保存到知识库: {exc}", file=sys.stderr)

    # Output
    if args.output:
        try:
            out_path = Path(args.output)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(output_content, encoding="utf-8")
        except OSError as exc:
            print(f"错误: 无法写入输出文件: {exc}", file=sys.stderr)
            return 1
    else:
        # Windows stdout UTF-8 handling
        try:
            if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
                sys.stdout = io.TextIOWrapper(
                    sys.stdout.buffer, encoding="utf-8", errors="replace"
                )
        except (AttributeError, OSError):
            pass
        print(output_content)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
