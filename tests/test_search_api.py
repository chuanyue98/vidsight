"""Standalone router tests, using synthetic data and no network or model files."""

from __future__ import annotations

import json
import urllib.request

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from web import library, search_api, search_semantic
from web.schemas import DEFAULT_API_BASE


@pytest.fixture
def client(tmp_path, monkeypatch):
    for name in (
        "VIDSIGHT_EMBEDDING_DIR",
        "VIDSIGHT_ALLOWED_API_BASES",
        "DEEPSEEK_API_KEY",
        "DeepSeek-API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(urllib.request, "urlopen", lambda *_a, **_kw: pytest.fail("Network access"))
    db = tmp_path / "qa.db"
    library.init_db(db)
    with library._connect(db) as conn:
        conn.executemany(
            "INSERT INTO analyses (id, title, plain_text, platform, category) VALUES (?,?,?,?,?)",
            [
                ("r1", "技术讲座", "背景" * 149 + "量子通信使用纠缠。", "bilibili", "视频"),
                ("r2", "读书笔记", "量子计算依赖量子比特。", "local", "文章"),
                ("r3", "出行", "新能源汽车提升续航。", "local", "文章"),
            ],
        )
        conn.execute("UPDATE analyses SET created_at='2001-01-01' WHERE id='r1'")
        conn.execute(
            "UPDATE analyses SET summary = ?",
            (json.dumps({"overview": "外部总结"}, ensure_ascii=False),),
        )
    app = FastAPI()
    app.include_router(search_api.create_search_router(lambda: db))
    with TestClient(app) as test_client:
        yield test_client


def test_local_retrieval_filters_and_verbatim_boundaries(client, monkeypatch, tmp_path):
    def search(**kwargs):
        response = client.post("/api/search/semantic", json={"q": "量子", **kwargs})
        assert response.status_code == 200
        return response.json()

    result = search()
    assert result["mode"] == "keyword" and result["fallback_reason"]
    assert [item["id"] for item in result["items"]] == ["r2", "r1"]
    assert all(
        "量子" in item["excerpt"] and item["field"] == "plain_text" for item in result["items"]
    )
    assert search(source="bilibili", category="视频")["items"][0]["id"] == "r1"
    assert search(date_range="today")["items"] == search(limit=1)["items"]
    assert search(q="外部总结")["items"] == []
    monkeypatch.setenv("VIDSIGHT_EMBEDDING_DIR", str(tmp_path / "not-a-model"))
    degraded = search()
    assert degraded["mode"] == "keyword" and degraded["items"] == result["items"]
    assert "不可用" in degraded["fallback_reason"]


def test_quote_anchors_second_occurrence_and_detects_timing_edit(client, tmp_path):
    db = tmp_path / 'qa.db'
    lines = [{'start': 10, 'end': 11, 'text': '重复句'},
             {'start': 20, 'end': 21, 'text': '前文。' * 120},
             {'start': 200, 'end': 201, 'text': '重复句：第二处有专属证据'}]
    plain = '\n'.join(line['text'] for line in lines)
    library.update_analysis_transcript('r1', plain, '', lines, db)
    response = client.post('/api/search/ask', json={'question': '第二处有专属证据'})
    item, = response.json()['citations']
    loc = item['location']
    assert plain[loc['start']:loc['end']] == item['excerpt']
    assert loc['time_seconds'] == 200 and loc['line_index'] == 2
    assert loc['revision'] == library.load_analysis_detail('r1', db)['transcript']['revision']
    lines[-1]['start'] += .5
    library.update_analysis_transcript('r1', plain, '', lines, db)
    assert loc['revision'] != library.load_analysis_detail('r1', db)['transcript']['revision']
    doc, = client.post('/api/search/semantic', json={'q': '量子计算依赖'}).json()['items']
    assert 'time_seconds' not in doc['location']


def test_semantic_rerank_masked_mean_and_dedup(client, monkeypatch):
    np = pytest.importorskip("numpy")
    from types import SimpleNamespace

    class Tokenizer:
        def encode_batch(self, texts):
            return [
                SimpleNamespace(
                    ids=[int("电动车" in t or "新能源汽车" in t), 9],
                    attention_mask=[1, 0],
                    type_ids=[0, 0],
                )
                for t in texts
            ]

    class Session:
        def get_inputs(self):
            return [SimpleNamespace(name="input_ids", type="tensor(int64)")]

        def run(self, _, feed):
            return [np.array([[[x, 1 - x], [10, 10]] for x, _ in feed["input_ids"]])]

    monkeypatch.setenv("VIDSIGHT_EMBEDDING_DIR", "local")
    monkeypatch.setattr(search_semantic, "_model", lambda _: (Tokenizer(), Session()))
    result = client.post("/api/search/semantic", json={"q": "电动车"}).json()
    assert result["mode"] == "semantic" and result["fallback_reason"] is None
    assert [item["id"] for item in result["items"]] == ["r3"]
    assert result["items"][0]["excerpt"] == "新能源汽车提升续航。"


def test_no_key_no_consent_and_selection(client, monkeypatch):
    monkeypatch.setattr(search_api.summarization, "call_llm", lambda **kw: pytest.fail("LLM call"))

    def ask(**kwargs):
        return client.post("/api/search/ask", json={"question": "量子", **kwargs}).json()

    result = ask(use_llm=True)
    assert not result["used_llm"] and "API Key" in result["fallback_reason"]
    assert result["citations"] == result["items"] and len(result["items"]) == 2
    assert "[1] 量子计算" in result["answer"] and "[2]" in result["answer"]
    monkeypatch.setenv("DEEPSEEK_API_KEY", "server-secret")
    assert not ask(api_key="client-key")["used_llm"]
    assert not ask(api_base="https://example.org/v1", use_llm=True)["used_llm"]
    assert ask(ids=[], use_llm=True)["items"] == []
    assert [i["id"] for i in ask(ids=["r1"])["items"]] == ["r1"]
    assert ask(ids=["unknown"], use_llm=True)["items"] == []


def test_model_context_settings_and_verified_references(client, monkeypatch):
    calls = []

    def invoke(**kwargs):
        calls.append(kwargs)
        return "比较如下 [1][2]"

    monkeypatch.setattr(search_api.summarization, "call_llm", invoke)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "server-secret")
    config = {
        "question": "量子",
        "use_llm": True,
        "model": "fake",
        "temperature": 0.1,
        "max_tokens": 200,
    }
    result = client.post("/api/search/ask", json=config).json()
    assert result["used_llm"] and result["citations"] == result["items"]
    assert "server-secret" not in str(result)
    (call,) = calls
    assert call["api_base"] == DEFAULT_API_BASE and call["api_key"] == "server-secret"
    assert call["model"] == "fake" and call["temperature"] == 0.1 and call["max_tokens"] == 200
    content = call["messages"][-1]["content"]
    assert "r3" not in content and "外部总结" not in content
    for i, item in enumerate(result["citations"], 1):
        assert item["id"] not in content and item["excerpt"] in content
        assert f'"n": {i}' in content
    bad = client.post("/api/search/ask", json={**config, "ids": ["r1"]}).json()
    assert not bad["used_llm"] and "有效引用" in bad["fallback_reason"]
    assert "r2" not in calls[-1]["messages"][-1]["content"]

    def fail(**kwargs):
        raise RuntimeError("private diagnostic")

    monkeypatch.setattr(search_api.summarization, "call_llm", fail)
    failed = client.post("/api/search/ask", json=config).json()
    assert not failed["used_llm"] and failed["items"] and "private" not in str(failed)


def test_answer_distinguishes_retrieved_sent_and_referenced_records(client, monkeypatch):
    items = [
        {"id": str(i), "field": "plain_text", "excerpt": f"第{i}条课程说明"}
        for i in range(1, 4)
    ]
    monkeypatch.setattr(search_api, "retrieve", lambda *a, **kw: {"items": items, "fallback_reason": ""})
    monkeypatch.setenv("DEEPSEEK_API_KEY", "server-secret")
    replies = iter(["第二条[2]，仍是第二条[2]", "第三条[3]"])

    def invoke(**kwargs):
        context = kwargs["messages"][-1]["content"].splitlines()[2:]
        assert [json.loads(line)["excerpt"] for line in context] == [i["excerpt"] for i in items[:2]]
        return next(replies)

    monkeypatch.setattr(search_api.summarization, "call_llm", invoke)
    payload = {"question": "课程说明", "use_llm": True, "max_input_chars": 125}
    result = client.post("/api/search/ask", json=payload).json()
    assert result["items"] == items
    assert result["context_count"] == 2
    assert result["citations"] == [items[1]]
    fallback = client.post("/api/search/ask", json=payload).json()
    assert not fallback["used_llm"] and fallback["citations"] == items


def test_validation(client, monkeypatch):
    monkeypatch.setenv("VIDSIGHT_ALLOWED_API_BASES", DEFAULT_API_BASE)
    for payload in (
        {"question": "   "},
        {"use_llm": "true"},
        {"limit": 21},
        {"ids": ["a"] * 21},
        {"api_base": "https://example.org/v1"},
    ):
        assert (
            client.post("/api/search/ask", json={"question": "量子", **payload}).status_code == 422
        )
    for query in (" ", "a" * 501):
        assert client.post("/api/search/semantic", json={"q": query}).status_code == 422
