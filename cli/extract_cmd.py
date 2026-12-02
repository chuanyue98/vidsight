"""vidsight extract — raw platform content extraction without ASR or LLM.

Usage:
  vidsight extract <url> [--format json|markdown|text|srt] [--ocr]
                         [--cookies STR] [--save] [--db-path PATH]
                         [-o/--output FILE]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from core.export import to_srt
from core.models import VideoSummaryError
from core.textproc import normalize_url, transcript_lines_to_text

if TYPE_CHECKING:
    from platforms.base import ContentItem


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


def _build_entry_id(item: ContentItem) -> str:
    from web.analysis import build_entry_id

    return build_entry_id(item.platform, item.info, item.source_url)


def _item_to_markdown(item: ContentItem) -> str:
    """Format raw content while keeping the source article's block order."""
    info = item.info
    title = info.title
    author = info.author or info.owner
    platform = item.platform
    source_url = item.source_url
    media_url = item.media_url
    images = item.images or []
    transcript = item.transcript or []
    blocks = item.blocks or []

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

    # Untimed article transcripts can be flattened copies of the original blocks.
    has_timed_transcript = any(line.start or line.end for line in transcript)
    has_body_blocks = any(block.get("type") != "ocr_text" and block.get("text") for block in blocks)
    if blocks and (not transcript or (has_body_blocks and not has_timed_transcript)):
        lines.append("## 内容\n")
        for block in blocks:
            btype = block.get("type", "")
            text = block.get("text", "")
            if btype == "heading" and text:
                level = block.get("level", 2)
                lines.extend([f"{'#' * level} {text}", ""])
            elif btype in ("text", "ocr_text") and text:
                lines.extend([text, ""])
            elif btype == "quote" and text:
                lines.extend([*(f"> {line}" for line in text.splitlines()), ""])
            elif btype == "code" and text:
                lang = block.get("lang", "")
                fence = "```"
                while fence in text:
                    fence += "`"
                lines.extend([f"{fence}{lang}\n{text}\n{fence}", ""])
            elif btype == "image" and (src := block.get("src")):
                lines.extend([f"![]({src})", ""])
    elif transcript:
        lines.append("## 内容\n")
        lines.extend(line.text for line in transcript if line.text)
        lines.append("")
        # OCR is merged into untimed lines but kept separate from timed subtitles.
        if has_timed_transcript:
            ocr_parts = [b["text"] for b in blocks if b.get("type") == "ocr_text" and b.get("text")]
            if ocr_parts:
                lines.extend(["## 图片文字识别\n", "\n\n".join(ocr_parts), ""])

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

        entry_id = _build_entry_id(item)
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
        cues = [
            {"start": line.start, "end": line.end, "text": line.text}
            for line in item.transcript or [] if line.end > line.start
        ]
        if not cues:
            print("提示: 该内容没有带时间戳的字幕，无法输出 SRT 格式。", file=sys.stderr)
            return 1
        output_content = to_srt(cues)

    else:
        print(f"错误: 不支持的输出格式: {fmt!r}", file=sys.stderr)
        return 1

    # Save to library if requested
    if args.save:
        try:
            from core.perception import build_raw_payload
            from web.library import init_db, save_analysis

            db_path = Path(args.db_path or os.environ.get("VIDSIGHT_DB_PATH") or "library.db")
            init_db(db_path)
            payload = build_raw_payload(item, _build_entry_id(item))
            save_analysis(payload, db_path, replace_raw_only=True)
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
        # Keep redirected output UTF-8 without replacing (or closing) stdout.
        stdout = sys.stdout
        encoding = getattr(stdout, "encoding", None)
        buffer = getattr(stdout, "buffer", None)
        if buffer is not None and encoding and encoding.lower() not in ("utf-8", "utf8"):
            stdout.flush()
            buffer.write((output_content + "\n").encode("utf-8", errors="replace"))
            buffer.flush()
        else:
            print(output_content)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
