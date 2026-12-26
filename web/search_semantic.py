"""Offline retrieval over original passages, never generated summaries.

VIDSIGHT_EMBEDDING_DIR optionally points to a user-supplied tokenizer.json and
model.onnx (BERT inputs, sentence embeddings or mean-pooled token embeddings).
No hub clients, remote model identifiers, downloads or DB writes. Without a
working model the same excerpts are ranked by literal/word/Han-bigram overlap.
"""

from __future__ import annotations

import heapq
import os
import re
import sqlite3
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path
from typing import Any

from web import citation_location, library

# Bound CPU inference per request, not the local text scan. Keep a representative
# passage per record first, then use spare slots for more passages in small DBs.
_MAX_PASSAGES = 128
_HAN = re.compile(r"[㐀-鿿\U00020000-\U000323af]+")
_STOP = {"如何", "什么", "哪些", "怎么", "请问", "有关", "是否", "介绍", "区别", "记录"}


def _terms(q: str) -> set[str]:
    terms = set(re.findall(r"\w+", _HAN.sub(" ", q)))
    for word in _HAN.findall(q):
        terms.update(word[i : i + 2] for i in range(len(word) - 1))
    return terms - _STOP


def _passages(
    rows: Iterator[sqlite3.Row], q: str, *, include_extra: bool
) -> Iterator[tuple[bool, dict[str, Any]]]:
    query = q.casefold()
    terms = _terms(query)
    for row in rows:
        best = None
        for field in ("plain_text", "description", "title"):
            text = row[field] or ""
            for start in range(0, len(text), 240):
                window = text[start : start + 300]
                excerpt = window.strip()
                if not excerpt:
                    continue
                folded = excerpt.casefold()
                score = (
                    1.0
                    if query in folded
                    else (0.9 * sum(t in folded for t in terms) / max(1, len(terms)))
                )
                if not include_extra and best is not None and best["score"] >= score:
                    continue
                item = {
                    "id": row["id"],
                    "title": row["title"] or "",
                    "source_url": row["source_url"] or "",
                    "field": field,
                    "excerpt": excerpt,
                    "offset": start + len(window) - len(window.lstrip()),
                    "score": score,
                }
                if best is None or score > best["score"]:
                    best, item = item, best
                if include_extra and item is not None:
                    yield False, item
                if start + 300 >= len(text):
                    break
        if best is not None:
            yield True, best


def _shortlist(
    db_path: Path,
    q: str,
    source: str,
    date_range: str,
    category: str,
    ids: list[str] | None,
    semantic: bool,
    limit: int,
) -> list[dict[str, Any]]:
    source_sql, params = library._source_filter("a", source)
    category_sql, category_params = library._category_filter("a", category)
    params.extend(category_params)
    filters = [source_sql, category_sql, library._date_range_filter("a", date_range),
               "a.content_type IS NOT 'bookmark'"]
    if ids is not None:
        if not ids:
            return []
        filters.append(f"a.id IN ({','.join('?' for _ in ids)})")
        params.extend(ids)
    where = " AND ".join(filter(None, filters)) or "1"
    with library._connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('BEGIN')
        rows = conn.execute(
            f"SELECT a.id, a.title, a.source_url, a.description, a.plain_text FROM analyses a "
            f"WHERE {where} ORDER BY a.created_at DESC, a.rowid DESC",
            params,
        )
        ranked = heapq.nlargest(
            _MAX_PASSAGES + 1 if semantic else limit,
            _passages(rows, q, include_extra=semantic),
            key=lambda pair: (pair[0], pair[1]["score"]),
        )
        items = [item for _, item in ranked]
        # Fetch line JSON only for shortlisted records, in the same read snapshot.
        ids = {item['id'] for item in items if item['field'] == 'plain_text'}
        if ids:
            marks = ','.join('?' for _ in ids)
            evidence = {}
            for row in conn.execute(f'SELECT id, plain_text, lines_json FROM analyses WHERE id IN ({marks})', tuple(ids)):
                text, lines = row['plain_text'], row['lines_json']
                evidence[row['id']] = (citation_location.revision(text, lines), citation_location.anchors(text, lines))
            for item in items:
                if item['field'] == 'plain_text':
                    item['location'] = citation_location.locate(item, q, *evidence[item['id']])
        for item in items:
            del item['offset']
        return items


@lru_cache(maxsize=1)
def _model(directory: str):
    import onnxruntime as ort
    from tokenizers import Tokenizer

    path = Path(directory)
    tokenizer = Tokenizer.from_file(str(path / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=320)
    tokenizer.enable_padding(pad_id=tokenizer.token_to_id("[PAD]") or 0)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    session = ort.InferenceSession(
        str(path / "model.onnx"), options, providers=["CPUExecutionProvider"]
    )
    return tokenizer, session


def _similarities(directory: str, texts: list[str]) -> list[float]:
    import numpy as np

    tokenizer, session = _model(directory)
    batches = []
    for i in range(0, len(texts), 8):
        encoded = tokenizer.encode_batch(texts[i : i + 8])
        inputs = {
            "input_ids": [t.ids for t in encoded],
            "attention_mask": [t.attention_mask for t in encoded],
            "token_type_ids": [t.type_ids for t in encoded],
        }
        feed = {
            arg.name: np.asarray(
                inputs[arg.name], dtype=np.int32 if arg.type == "tensor(int32)" else np.int64
            )
            for arg in session.get_inputs()
        }
        output = np.asarray(session.run(None, feed)[0], dtype=np.float32)
        if output.ndim == 3:
            mask = np.asarray(inputs["attention_mask"], dtype=np.float32)[:, :, None]
            output = (output * mask).sum(axis=1) / mask.sum(axis=1).clip(min=1)
        if output.ndim != 2 or output.shape[0] != len(encoded):
            raise ValueError("Invalid embedding shape")
        batches.append(output)
    vectors = np.concatenate(batches)
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    if not np.all(np.isfinite(norms) & (norms > 0)):
        raise ValueError("Invalid embedding values")
    vectors /= norms
    return (vectors[1:] @ vectors[0]).clip(-1, 1).tolist()


def retrieve(
    db_path: Path,
    q: str,
    *,
    source: str = "",
    date_range: str = "",
    category: str = "",
    ids: list[str] | None = None,
    limit: int = 6,
) -> dict[str, Any]:
    directory = os.getenv("VIDSIGHT_EMBEDDING_DIR", "").strip()
    items = _shortlist(db_path, q, source, date_range, category, ids, bool(directory), limit)
    mode = "keyword"
    reason = "未配置本地向量模型，使用关键词检索。"
    if directory and items:
        truncated = len(items) > _MAX_PASSAGES
        items = items[:_MAX_PASSAGES]
        try:
            scores = _similarities(directory, [q, *(item["excerpt"] for item in items)])
        except Exception:
            # Optional native runtimes can fail on import, model loading or inference.
            # Do not expose private paths or runtime diagnostics through the API.
            reason = "本地向量模型不可用，已降级为关键词检索。"
        else:
            mode = "semantic"
            reason = f"仅对前 {_MAX_PASSAGES} 个候选片段进行向量排序。" if truncated else None
            for item, score in zip(items, scores):
                item["score"] = score
    elif directory:
        reason = None
    unique = {}
    for item in sorted(items, key=lambda item: item["score"], reverse=True):
        if item["score"] > 0:
            unique.setdefault(item["id"], item)
        if len(unique) == limit:
            break
    return {"mode": mode, "items": list(unique.values()), "fallback_reason": reason}
