from __future__ import annotations

import hashlib
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest

import web.agent as agent_module
import web.app
import web.summarization as summarization
from core.models import SubtitleLine, VideoSummaryError
from platforms.base import ContentInfo, ContentItem
from platforms.options import is_ocr_enabled
from web.analysis import AnalysisDependencies, AnalysisService
from web.library import init_db, load_analysis_detail, load_analysis_record, save_analysis
from web.schemas import AnalyzeRequest

VALID_SUMMARY_JSON = json.dumps(
    {
        "title": "多模态总结标题",
        "overview": "基于画面与文本生成的完整综述。",
        "key_points": ["要点1", "要点2"],
        "chapter_outline": [{"timestamp": "", "title": "章节一", "summary": "画面细节"}],
        "keywords": ["多模态", "测试"],
        "action_items": ["行动建议1"],
    },
    ensure_ascii=False,
)

# Minimal valid 1x1 PNG bytes for real image perception tests
TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("VIDSIGHT_AGENT_TOKEN", raising=False)
    db_file = tmp_path / "test.db"
    archive_dir = tmp_path / "archives"
    archive_dir.mkdir(parents=True, exist_ok=True)
    init_db(db_file)
    old_db = agent_module.job_manager._db_path
    agent_module.job_manager.configure_persistence(db_file)
    try:
        with patch("web.app.DB_PATH", db_file), patch("web.app.ARCHIVE_DIR", archive_dir):
            yield db_file, archive_dir
    finally:
        agent_module.job_manager._jobs.clear()
        agent_module.job_manager.configure_persistence(old_db)


@pytest.fixture
async def client(isolated_env):
    transport = httpx.ASGITransport(app=web.app.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        yield c


def _make_note_item(
    *,
    external_id: str = "note123",
    images: list[str] | None = None,
    lines: list[SubtitleLine] | None = None,
    blocks: list[dict] | None = None,
    source_url: str = "https://www.xiaohongshu.com/explore/note123",
) -> ContentItem:
    return ContentItem(
        platform="xiaohongshu",
        info=ContentInfo(
            title="图文笔记标题",
            content_type="note",
            external_id=external_id,
            author="笔记作者",
            owner="笔记作者",
            description="笔记简介",
        ),
        source_url=source_url,
        media_url=source_url,
        embed_url=source_url,
        images=images,
        blocks=blocks,
        transcript=lines,
        transcript_source="text" if lines else None,
        requires_asr=False,
    )


def _save_archived_image(archive_dir: Path, entry_id: str, name: str = "image_0.png") -> str:
    from core.archive import safe_archive_id

    safe_id = safe_archive_id(entry_id)
    subdir = archive_dir / safe_id
    subdir.mkdir(parents=True, exist_ok=True)
    (subdir / name).write_bytes(TINY_PNG)
    return f"/static/archives/{safe_id}/{name}"


# ---------------------------------------------------------------------------
# 1. POST /api/extract & POST /api/agent/extract
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_extract_endpoints_skip_ocr_asr_llm_and_handle_library(
    client: httpx.AsyncClient, isolated_env, monkeypatch
):
    db_file, archive_dir = isolated_env
    ocr_flags_seen: list[bool] = []

    def fake_resolve(url: str, cookies: str | None = None, *, include_ocr: bool = True):
        ocr_flags_seen.append(is_ocr_enabled())
        return _make_note_item(
            external_id="raw001",
            images=["https://sns.example.com/1.jpg"],
            lines=[SubtitleLine(0.0, 0.0, "原生正文段落")],
            blocks=[
                {"type": "text", "text": "原生正文段落"},
                {"type": "image", "src": "https://sns.example.com/1.jpg"},
            ],
            source_url="https://www.xiaohongshu.com/explore/raw001",
        )

    with (
        patch("web.app.resolve_content", side_effect=fake_resolve),
        patch("web.app.summarize_with_llm") as mock_llm,
        patch("web.app.summarize_locally") as mock_local,
        patch("web.analysis.transcribe_audio") as mock_asr,
        patch("core.ocr.ocr_images") as mock_ocr,
    ):
        # A. Pure extract without saving to library
        resp = await client.post(
            "/api/extract",
            json={
                "url": "https://www.xiaohongshu.com/explore/raw001",
                "include_ocr": False,
                "save_to_library": False,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["saved_id"] is None
        assert body["reused"] is False
        assert body["extracted"]["platform"] == "xiaohongshu"
        assert body["extracted"]["native_transcript"]["plain_text"] == "原生正文段落"
        assert body["extracted"]["capabilities_needed"]["has_images"] is True
        assert ocr_flags_seen == [False]
        mock_llm.assert_not_called()
        mock_local.assert_not_called()
        mock_asr.assert_not_called()
        mock_ocr.assert_not_called()

        # B. Agent extract with save_to_library=True writes mode="raw"
        resp_save = await client.post(
            "/api/agent/extract",
            json={
                "url": "https://www.xiaohongshu.com/explore/raw001",
                "include_ocr": False,
                "save_to_library": True,
            },
        )
        assert resp_save.status_code == 200
        saved_body = resp_save.json()
        assert saved_body["saved_id"] == "xiaohongshu:raw001"
        assert saved_body["reused"] is False
        assert saved_body["record"]["summary"]["mode"] == "raw"

    detail = load_analysis_detail("xiaohongshu:raw001", db_file, archive_dir)
    assert detail["summary"]["mode"] == "raw"
    assert detail["summary"]["overview"] == ""

    # C. Subsequent POST /api/agent/analyze (force=False) MUST NOT reuse mode="raw"
    with patch("web.agent.job_manager.submit_job", return_value="job-full-ai") as mock_submit:
        resp_analyze = await client.post(
            "/api/agent/analyze",
            json={"url": "https://www.xiaohongshu.com/explore/raw001", "force": False},
        )
    assert resp_analyze.status_code == 202
    assert resp_analyze.json()["reused"] is False
    assert resp_analyze.json()["job_id"] == "job-full-ai"
    mock_submit.assert_called_once()

    # D. Subsequent /api/agent/analyze with extract_only=True reuses existing raw record
    resp_analyze_raw = await client.post(
        "/api/agent/analyze",
        json={
            "url": "https://www.xiaohongshu.com/explore/raw001",
            "extract_only": True,
            "force": False,
        },
    )
    assert resp_analyze_raw.status_code == 202
    assert resp_analyze_raw.json()["reused"] is True
    assert resp_analyze_raw.json()["record_id"] == "xiaohongshu:raw001"


@pytest.mark.anyio
@pytest.mark.parametrize("force", [False, True])
async def test_extract_does_not_overwrite_existing_ai_summary(
    client: httpx.AsyncClient, isolated_env, force
):
    db_file, _ = isolated_env
    save_analysis(
        {
            "video": {
                "id": "xiaohongshu:ai001",
                "title": "已有AI摘要的笔记",
                "owner": "作者",
                "description": "",
                "source_url": "https://www.xiaohongshu.com/explore/ai001",
                "embed_url": "",
                "source": "text",
                "platform": "xiaohongshu",
                "content_type": "note",
            },
            "transcript": {
                "plain_text": "正文",
                "timestamped_text": "正文",
                "lines": [{"start": 0, "end": 0, "text": "正文"}],
            },
            "summary": {
                "title": "已有AI摘要的笔记",
                "overview": "这是已经生成的 AI 核心综述。",
                "key_points": ["要点A"],
                "chapter_outline": [],
                "keywords": ["AI"],
                "action_items": [],
                "mode": "llm",
            },
        },
        db_file,
    )

    url = "https://www.xiaohongshu.com/explore/ai001"
    fresh_item = _make_note_item(external_id="ai001", source_url=url)
    with patch("web.app.resolve_content", return_value=fresh_item) as mock_resolve:
        resp = await client.post(
            "/api/extract", json={"url": url, "save_to_library": True, "force": force}
        )
    assert resp.status_code == 200
    data = resp.json()
    assert data["reused"] is True
    assert data["saved_id"] == "xiaohongshu:ai001"
    assert data["record"]["summary"]["mode"] == "llm"
    assert data["record"]["summary"]["overview"] == "这是已经生成的 AI 核心综述。"
    assert load_analysis_detail(data["saved_id"], db_file)["summary"] == data["record"]["summary"]
    if force:
        mock_resolve.assert_called_once()
    else:
        mock_resolve.assert_not_called()


@pytest.mark.anyio
async def test_agent_extract_auth_and_error_handling(
    client: httpx.AsyncClient, isolated_env, monkeypatch
):
    monkeypatch.setenv("VIDSIGHT_AGENT_TOKEN", "agent-secret")

    # Missing token -> 401
    r_missing = await client.post(
        "/api/agent/extract",
        json={"url": "https://example.com/post"},
    )
    assert r_missing.status_code == 401

    # Wrong token -> 401
    r_wrong = await client.post(
        "/api/agent/extract",
        json={"url": "https://example.com/post"},
        headers={"Authorization": "Bearer wrong-token"},
    )
    assert r_wrong.status_code == 401

    # Valid token + VideoSummaryError -> 400
    with patch("web.app.resolve_content", side_effect=VideoSummaryError("不支持的链接")):
        r_err = await client.post(
            "/api/agent/extract",
            json={"url": "https://example.com/bad"},
            headers={"Authorization": "Bearer agent-secret"},
        )
    assert r_err.status_code == 400
    assert "不支持的链接" in r_err.json()["detail"]


# ---------------------------------------------------------------------------
# 2. POST /api/analyses/{id}/ocr (standalone OCR + idempotency)
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_ocr_record_endpoint_updates_raw_record_idempotently(
    client: httpx.AsyncClient, isolated_env
):
    db_file, archive_dir = isolated_env
    entry_id = "xiaohongshu:imgonly1"
    img_url = _save_archived_image(archive_dir, entry_id, "image_0.png")

    save_analysis(
        {
            "video": {
                "id": entry_id,
                "title": "纯图笔记",
                "owner": "作者",
                "description": "",
                "source_url": "https://www.xiaohongshu.com/explore/imgonly1",
                "embed_url": "",
                "source": "raw",
                "platform": "xiaohongshu",
                "images": [img_url],
                "content_type": "note",
            },
            "transcript": {
                "plain_text": "",
                "timestamped_text": "",
                "lines": [],
                "blocks": [{"type": "image", "src": img_url}],
            },
            "summary": {"title": "纯图笔记", "overview": "", "mode": "raw"},
        },
        db_file,
    )

    with patch("core.perception.ocr_images", return_value="图片识别第一行"):
        resp1 = await client.post(f"/api/analyses/{entry_id}/ocr", json={"max_images": 5})
        assert resp1.status_code == 200
        body1 = resp1.json()
        assert body1["status"] == "ok"
        assert body1["ocr_text"] == "图片识别第一行"
        assert "图片识别第一行" in body1["transcript"]["plain_text"]
        ocr_blocks_1 = [b for b in body1["blocks"] if b.get("type") == "ocr_text"]
        assert len(ocr_blocks_1) == 1

        # Second OCR call must be idempotent (no duplicate OCR block or text)
        resp2 = await client.post(f"/api/analyses/{entry_id}/ocr", json={"max_images": 5})
        assert resp2.status_code == 200
        body2 = resp2.json()
        ocr_blocks_2 = [b for b in body2["blocks"] if b.get("type") == "ocr_text"]
        assert len(ocr_blocks_2) == 1
        assert body2["transcript"]["plain_text"] == body1["transcript"]["plain_text"]
        assert body2["transcript"]["plain_text"].count("图片识别第一行") == 1

    detail = load_analysis_detail(entry_id, db_file, archive_dir)
    assert detail["transcript"]["plain_text"].count("图片识别第一行") == 1
    assert len([b for b in detail["transcript"]["blocks"] if b.get("type") == "ocr_text"]) == 1


@pytest.mark.anyio
async def test_ocr_record_not_found_and_no_images(client: httpx.AsyncClient, isolated_env):
    db_file, _ = isolated_env
    resp_404 = await client.post("/api/analyses/missing-id/ocr", json={})
    assert resp_404.status_code == 404

    save_analysis(
        {
            "video": {
                "id": "plain-no-img",
                "title": "无图记录",
                "owner": "作者",
                "description": "",
                "source_url": "https://example.com/plain",
                "embed_url": "",
                "source": "text",
                "platform": "webpage",
                "images": [],
                "content_type": "article",
            },
            "transcript": {"plain_text": "hello", "timestamped_text": "hello", "lines": []},
            "summary": {"title": "无图记录", "overview": "", "mode": "raw"},
        },
        db_file,
    )
    resp_400 = await client.post("/api/analyses/plain-no-img/ocr", json={})
    assert resp_400.status_code == 400
    assert "图片" in resp_400.json()["detail"]


# ---------------------------------------------------------------------------
# 3. POST /api/analyses/{id}/resummarize (multimodal + timestamps + query compat)
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_resummarize_multimodal_note_images_and_metadata(
    client: httpx.AsyncClient, isolated_env
):
    db_file, archive_dir = isolated_env
    entry_id = "xiaohongshu:vision01"
    img_url = _save_archived_image(archive_dir, entry_id, "image_0.png")

    save_analysis(
        {
            "video": {
                "id": entry_id,
                "title": "纯图美食笔记",
                "owner": "探店达人",
                "description": "周末打卡",
                "source_url": "https://www.xiaohongshu.com/explore/vision01",
                "embed_url": "",
                "source": "raw",
                "platform": "xiaohongshu",
                "images": [img_url],
                "content_type": "note",
            },
            "transcript": {
                "plain_text": "",
                "timestamped_text": "",
                "lines": [],
                "blocks": [{"type": "image", "src": img_url}],
            },
            "summary": {"title": "纯图美食笔记", "overview": "", "mode": "raw"},
        },
        db_file,
    )

    captured_calls: list[dict] = []

    def fake_completion(**kwargs):
        captured_calls.append(kwargs)
        return VALID_SUMMARY_JSON

    with patch("web.summarization.openai_chat_completion", side_effect=fake_completion):
        resp = await client.post(
            f"/api/analyses/{entry_id}/resummarize",
            json={
                "api_key": "vision-key",
                "model": "gpt-4o",
                "model_modality": "vision",
            },
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["summary"]["input_modalities"] == ["image"]
    assert len(captured_calls) == 1

    messages = captured_calls[0]["messages"]
    assert "图文内容" in messages[0]["content"]
    user_content = messages[1]["content"]
    assert isinstance(user_content, list)
    assert user_content[0]["type"] == "text"
    assert "作者：探店达人" in user_content[0]["text"]
    assert user_content[1]["type"] == "image_url"
    assert user_content[1]["image_url"]["url"].startswith("data:image/png;base64,")

    row = load_analysis_record(entry_id, db_file)
    persisted = json.loads(row["summary"])
    assert persisted["mode"] == "llm"
    assert persisted["llm_model"] == "gpt-4o"
    assert persisted["input_modalities"] == ["image"]


@pytest.mark.anyio
async def test_resummarize_preserves_timestamps_and_legacy_query_params(
    client: httpx.AsyncClient, isolated_env
):
    db_file, _ = isolated_env
    entry_id = "bilibili:BVts01"
    save_analysis(
        {
            "video": {
                "id": entry_id,
                "title": "带时间戳视频",
                "owner": "UP主",
                "description": "",
                "duration": 120,
                "source_url": "https://www.bilibili.com/video/BVts01",
                "embed_url": "",
                "source": "subtitle",
                "platform": "bilibili",
                "content_type": "video",
            },
            "transcript": {
                "plain_text": "第一句\n第二句",
                "timestamped_text": "[00:05-00:10] 第一句\n[01:05-01:10] 第二句",
                "lines": [
                    {"start": 5.0, "end": 10.0, "text": "第一句"},
                    {"start": 65.0, "end": 70.0, "text": "第二句"},
                ],
            },
            "summary": {"title": "带时间戳视频", "overview": "旧总结", "mode": "llm"},
        },
        db_file,
    )

    captured_prompts: list[str] = []

    def fake_completion(**kwargs):
        captured_prompts.append(kwargs["messages"][1]["content"])
        return VALID_SUMMARY_JSON

    with patch("web.summarization.openai_chat_completion", side_effect=fake_completion):
        resp = await client.post(
            f"/api/analyses/{entry_id}/resummarize?api_key=query-key&model=deepseek-chat&temperature=0.4",
        )

    assert resp.status_code == 200
    assert "[00:05] 第一句" in captured_prompts[0]
    assert "[01:05] 第二句" in captured_prompts[0]


# ---------------------------------------------------------------------------
# 4. POST /api/analyses/{id}/ask (multimodal QA on image-only / video records)
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_ask_question_vision_model_on_image_only_record(
    client: httpx.AsyncClient, isolated_env
):
    db_file, archive_dir = isolated_env
    entry_id = "xiaohongshu:askimg1"
    img_url = _save_archived_image(archive_dir, entry_id, "image_0.png")

    save_analysis(
        {
            "video": {
                "id": entry_id,
                "title": "纯图问答记录",
                "owner": "作者",
                "description": "",
                "source_url": "https://www.xiaohongshu.com/explore/askimg1",
                "embed_url": "",
                "source": "raw",
                "platform": "xiaohongshu",
                "images": [img_url],
                "content_type": "note",
            },
            "transcript": {
                "plain_text": "",
                "timestamped_text": "",
                "lines": [],
                "blocks": [{"type": "image", "src": img_url}],
            },
            "summary": {"title": "纯图问答记录", "overview": "", "mode": "raw"},
        },
        db_file,
    )

    # Text-only model still fails with 400 because no text and not vision-capable
    resp_text = await client.post(
        f"/api/analyses/{entry_id}/ask",
        json={"question": "图里有什么？", "api_key": "k", "model": "deepseek-chat"},
    )
    assert resp_text.status_code == 400
    assert "没有可用于问答的文本内容" in resp_text.json()["detail"]

    # Vision model succeeds without text by attaching image_url
    captured: list[dict] = []

    def fake_completion(**kwargs):
        captured.append(kwargs)
        return "图片中包含测试图案。"

    with patch("web.summarization.openai_chat_completion", side_effect=fake_completion):
        resp_vision = await client.post(
            f"/api/analyses/{entry_id}/ask",
            json={
                "question": "图里有什么？",
                "api_key": "k",
                "model": "gpt-4o",
                "model_modality": "vision",
            },
        )

    assert resp_vision.status_code == 200
    assert resp_vision.json() == {"answer": "图片中包含测试图案。", "truncated": False}
    user_ctx = captured[0]["messages"][1]["content"]
    assert isinstance(user_ctx, list)
    assert user_ctx[1]["type"] == "image_url"
    assert user_ctx[1]["image_url"]["url"].startswith("data:image/png;base64,")


@pytest.mark.anyio
async def test_ask_question_archived_video_keyframes_when_no_text(
    client: httpx.AsyncClient, isolated_env
):
    db_file, archive_dir = isolated_env
    entry_id = "bilibili:BVaskvid"
    from core.archive import safe_archive_id

    vid_dir = archive_dir / safe_archive_id(entry_id)
    vid_dir.mkdir(parents=True, exist_ok=True)
    (vid_dir / "video.mp4").write_bytes(b"fake-video-bytes")

    save_analysis(
        {
            "video": {
                "id": entry_id,
                "title": "无字幕视频问答",
                "owner": "UP主",
                "description": "",
                "source_url": "https://www.bilibili.com/video/BVaskvid",
                "embed_url": "",
                "source": "raw",
                "platform": "bilibili",
                "content_type": "video",
            },
            "transcript": {"plain_text": "", "timestamped_text": "", "lines": []},
            "summary": {"title": "无字幕视频问答", "overview": "", "mode": "raw"},
        },
        db_file,
    )

    fake_frames = [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,ZmFrZQ=="}}]
    with (
        patch("web.app.sample_video_keyframes", return_value=fake_frames) as mock_kf,
        patch("web.summarization.openai_chat_completion", return_value="视频画面展示了一只猫。") as mock_llm,
    ):
        resp = await client.post(
            f"/api/analyses/{entry_id}/ask",
            json={"question": "视频里有什么？", "api_key": "k", "model": "gpt-4o"},
        )

    assert resp.status_code == 200
    assert resp.json() == {"answer": "视频画面展示了一只猫。", "truncated": False}
    mock_kf.assert_called_once()
    assert mock_llm.call_args.kwargs["messages"][1]["content"][1] == fake_frames[0]


@pytest.mark.anyio
async def test_analyze_url_extract_only_saves_raw_even_with_empty_lines(tmp_path: Path):
    db_file = tmp_path / "extract_only.db"
    archive_dir = tmp_path / "archives"
    archive_dir.mkdir()
    init_db(db_file)

    deps = AnalysisDependencies(
        resolve_content=lambda url, cookies=None, include_ocr=True: ContentItem(
            platform="bilibili",
            info=ContentInfo(
                title="空字幕视频原文",
                content_type="video",
                external_id="BVrawonly",
                owner="UP",
                description="",
            ),
            source_url=url,
            media_url=url,
            embed_url="",
            transcript=None,
            transcript_source=None,
            requires_asr=True,
        ),
        summarize_with_llm=MagicMock(),
        summarize_locally=MagicMock(),
        save_analysis=lambda payload: save_analysis(payload, db_file),
        update_archive=lambda *a, **kw: None,
        update_analysis_pic=lambda *a, **kw: None,
    )
    service = AnalysisService(db_path=db_file, archive_dir=archive_dir, dependencies=deps)

    cfg = AnalyzeRequest(
        url="https://www.bilibili.com/video/BVrawonly",
        extract_only=True,
        allow_asr=False,
    )
    events = [e async for e in service.analyze_url(cfg)]
    assert events[-1]["done"] is True
    assert events[-1]["payload"]["summary"]["mode"] == "raw"
    deps.summarize_with_llm.assert_not_called()
    deps.summarize_locally.assert_not_called()
    record_id = "bilibili:BVrawonly"
    saved = load_analysis_detail(record_id, db_file, archive_dir)
    assert saved["summary"]["mode"] == "raw"
    assert saved["summary"]["elapsed_seconds"] >= 0

    from web.library import update_analysis_summary

    summary = {"mode": "llm", "overview": "已有摘要"}
    update_analysis_summary(record_id, summary, db_file)
    events = [e async for e in service.analyze_url(cfg.model_copy(update={"force": True}))]
    assert events[-2]["reused"] is True
    assert events[-1]["payload"]["summary"] == summary
    assert load_analysis_detail(record_id, db_file, archive_dir)["summary"] == summary


# ---------------------------------------------------------------------------
# 5. AnalysisService.analyze_url & analyze_local_file (allow_asr=False & multimodal)
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_analyze_url_allow_asr_false_multimodal_paths(tmp_path: Path):
    db_file = tmp_path / "pipeline.db"
    archive_dir = tmp_path / "archives"
    archive_dir.mkdir()
    init_db(db_file)

    deps = AnalysisDependencies(
        resolve_content=lambda url, cookies=None, include_ocr=True: ContentItem(
            platform="bilibili",
            info=ContentInfo(
                title="无字幕视频",
                content_type="video",
                external_id="BVnoasr",
                owner="UP",
                description="",
            ),
            source_url=url,
            media_url=url,
            embed_url="",
            transcript=None,
            transcript_source=None,
            requires_asr=True,
        ),
        summarize_with_llm=summarization.summarize_with_llm,
        summarize_locally=summarization.summarize_locally,
        save_analysis=lambda payload: save_analysis(payload, db_file),
        update_archive=lambda *a, **kw: None,
        update_analysis_pic=lambda *a, **kw: None,
    )
    service = AnalysisService(db_path=db_file, archive_dir=archive_dir, dependencies=deps)

    # 1. Text-only model with allow_asr=False -> error
    cfg_text = AnalyzeRequest(
        url="https://www.bilibili.com/video/BVnoasr",
        allow_asr=False,
        api_key="k",
        model="deepseek-chat",
        force=True,
    )
    events_text = [e async for e in service.analyze_url(cfg_text)]
    assert "ASR 已关闭" in events_text[-1]["error"]

    # 2. Vision model (gpt-4o) with allow_asr=False -> downloads video, samples keyframes, cleans temp
    dl_dir = tmp_path / "vidsight-asr-fake"
    dl_dir.mkdir()
    fake_video = dl_dir / "video.mp4"
    fake_video.write_bytes(b"fake-mp4-bytes")

    captured_vision: list[dict] = []

    def fake_completion(**kwargs):
        captured_vision.append(kwargs)
        return VALID_SUMMARY_JSON

    fake_frame = [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,ZmFrZQ=="}}]

    with (
        patch("web.analysis.tempfile.mkdtemp", return_value=str(dl_dir)),
        patch("web.analysis.download_video_and_audio", return_value=(fake_video, fake_video)),
        patch("web.analysis.sample_video_keyframes", return_value=fake_frame) as mock_kf,
        patch("web.summarization.openai_chat_completion", side_effect=fake_completion),
    ):
        cfg_vision = AnalyzeRequest(
            url="https://www.bilibili.com/video/BVnoasr",
            allow_asr=False,
            allow_archive=False,
            api_key="k",
            model="gpt-4o",
            force=True,
        )
        events_vision = [e async for e in service.analyze_url(cfg_vision)]

    assert events_vision[-1]["done"] is True
    payload_v = events_vision[-1]["payload"]
    assert payload_v["video"]["source"] == "multimodal"
    assert payload_v["summary"]["input_modalities"] == ["image"]
    mock_kf.assert_called_once_with(fake_video)
    assert not dl_dir.exists()  # temp dir cleaned up!

    # 3. Native video model (gemini-2.5-flash) with allow_asr=False -> encodes video_url & hands off to archive
    dl_dir2 = tmp_path / "vidsight-asr-fake2"
    dl_dir2.mkdir()
    fake_video2 = dl_dir2 / "video.mp4"
    fake_video2.write_bytes(b"fake-mp4-native")
    bg = MagicMock()

    with (
        patch("web.analysis.tempfile.mkdtemp", return_value=str(dl_dir2)),
        patch("web.analysis.download_video_and_audio", return_value=(fake_video2, fake_video2)),
        patch("web.summarization.openai_chat_completion", side_effect=fake_completion),
    ):
        cfg_video = AnalyzeRequest(
            url="https://www.bilibili.com/video/BVnoasr",
            allow_asr=False,
            allow_archive=True,
            api_key="k",
            model="gemini-2.5-flash",
            force=True,
        )
        events_video = [e async for e in service.analyze_url(cfg_video, background_tasks=bg)]

    assert events_video[-1]["done"] is True
    payload_vid = events_video[-1]["payload"]
    assert payload_vid["video"]["source"] == "multimodal"
    assert payload_vid["summary"]["input_modalities"] == ["video"]
    assert captured_vision[-1]["messages"][1]["content"][1]["type"] == "video_url"
    assert bg.add_task.call_count == 1
    assert bg.add_task.call_args.kwargs['existing_video_path'] == str(fake_video2)


@pytest.mark.anyio
async def test_analyze_url_image_note_without_ocr_uses_vision_directly(tmp_path: Path):
    db_file = tmp_path / "note_vision.db"
    archive_dir = tmp_path / "archives"
    archive_dir.mkdir()
    init_db(db_file)

    img_url = _save_archived_image(archive_dir, "xiaohongshu:directvis", "image_0.png")

    deps = AnalysisDependencies(
        resolve_content=lambda url, cookies=None, include_ocr=True: _make_note_item(
            external_id="directvis",
            images=[img_url],
            lines=[],
            blocks=[{"type": "image", "src": img_url}],
            source_url=url,
        ),
        summarize_with_llm=summarization.summarize_with_llm,
        summarize_locally=summarization.summarize_locally,
        save_analysis=lambda payload: save_analysis(payload, db_file),
        update_archive=lambda *a, **kw: None,
        update_analysis_pic=lambda *a, **kw: None,
    )
    service = AnalysisService(db_path=db_file, archive_dir=archive_dir, dependencies=deps)

    with (
        patch("core.ocr.ocr_images") as mock_ocr,
        patch("web.summarization.openai_chat_completion", return_value=VALID_SUMMARY_JSON),
    ):
        cfg = AnalyzeRequest(
            url="https://www.xiaohongshu.com/explore/directvis",
            enable_ocr=False,
            api_key="k",
            model="gpt-4o",
        )
        events = [e async for e in service.analyze_url(cfg)]

    mock_ocr.assert_not_called()
    assert events[-1]["done"] is True
    payload = events[-1]["payload"]
    assert payload["video"]["source"] == "multimodal"
    assert payload["summary"]["input_modalities"] == ["image"]


@pytest.mark.anyio
async def test_analyze_local_file_multimodal_without_asr_and_form_modality(
    client: httpx.AsyncClient, isolated_env, tmp_path: Path
):
    db_file, archive_dir = isolated_env
    local_mp4 = tmp_path / "clip.mp4"
    local_mp4.write_bytes(b"local-mp4-bytes")
    digest = hashlib.sha256(b"local-mp4-bytes")

    deps = AnalysisDependencies(
        resolve_content=MagicMock(),
        summarize_with_llm=summarization.summarize_with_llm,
        summarize_locally=summarization.summarize_locally,
        save_analysis=lambda payload: save_analysis(payload, db_file),
        update_archive=lambda *a, **kw: None,
        update_analysis_pic=lambda *a, **kw: None,
    )
    service = AnalysisService(db_path=db_file, archive_dir=archive_dir, dependencies=deps)

    # 1. allow_asr=False with text-only model -> error
    cfg_text = AnalyzeRequest(
        url="clip.mp4",
        allow_asr=False,
        api_key="k",
        model="deepseek-chat",
        force=True,
    )
    events_err = [
        e
        async for e in service.analyze_local_file(
            file_path=local_mp4,
            filename="clip.mp4",
            config=cfg_text,
            digest=digest,
            background_tasks=MagicMock(),
        )
    ]
    assert "ASR 已关闭" in events_err[-1]["error"]

    # 2. allow_asr=False with native video modality -> multimodal success without ASR
    with (
        patch("web.analysis.transcribe_local_file") as mock_asr,
        patch("web.summarization.openai_chat_completion", return_value=VALID_SUMMARY_JSON),
    ):
        cfg_video = AnalyzeRequest(
            url="clip.mp4",
            allow_asr=False,
            api_key="k",
            model="custom-model",
            model_modality="video",
            force=True,
        )
        events_ok = [
            e
            async for e in service.analyze_local_file(
                file_path=local_mp4,
                filename="clip.mp4",
                config=cfg_video,
                digest=digest,
                background_tasks=MagicMock(),
            )
        ]

    mock_asr.assert_not_called()
    assert events_ok[-1]["done"] is True
    assert events_ok[-1]["payload"]["video"]["source"] == "multimodal"
    assert events_ok[-1]["payload"]["summary"]["input_modalities"] == ["video"]

    # 3. Verify /api/analyze/local & /api/agent/analyze/local forward model_modality
    captured_configs: list[AnalyzeRequest] = []

    def fake_build():
        svc = MagicMock()

        async def fake_local(**kwargs):
            captured_configs.append(kwargs["config"])
            yield {"done": True, "payload": {"video": {"id": "local-test"}}}

        svc.analyze_local_file = fake_local
        return svc

    with patch("web.app.build_analysis_service", side_effect=fake_build):
        resp_web = await client.post(
            "/api/analyze/local",
            files={"file": ("clip.mp4", b"fake", "video/mp4")},
            data={"model_modality": "vision", "allow_asr": "false"},
        )
        assert resp_web.status_code == 200
        await resp_web.aread()
    assert captured_configs[0].model_modality == "vision"
    assert captured_configs[0].allow_asr is False

    with patch("web.agent.job_manager.submit_job", return_value="job-local-mod") as mock_sub:
        resp_agent = await client.post(
            "/api/agent/analyze/local",
            files={"file": ("clip2.mp4", b"fake2", "video/mp4")},
            data={"model_modality": "video", "allow_asr": "false"},
        )
    assert resp_agent.status_code == 202
    submitted_cfg = mock_sub.call_args.args[0]
    assert submitted_cfg.model_modality == "video"
    assert submitted_cfg.allow_asr is False


@pytest.mark.anyio
async def test_extract_variant_url_does_not_overwrite_existing_ai_by_entry_id(
    client: httpx.AsyncClient, isolated_env
):
    db_file, _ = isolated_env
    save_analysis(
        {
            "video": {
                "id": "bilibili:BVkeepai",
                "title": "已有AI记录",
                "owner": "UP",
                "description": "",
                "source_url": "https://www.bilibili.com/video/BVkeepai",
                "embed_url": "",
                "source": "subtitle",
                "platform": "bilibili",
                "content_type": "video",
            },
            "transcript": {
                "plain_text": "字幕正文",
                "timestamped_text": "[00:00-00:01] 字幕正文",
                "lines": [{"start": 0, "end": 1, "text": "字幕正文"}],
            },
            "summary": {
                "title": "已有AI记录",
                "overview": "完整 AI 摘要不可覆盖",
                "key_points": [],
                "chapter_outline": [],
                "keywords": [],
                "action_items": [],
                "mode": "llm",
            },
        },
        db_file,
    )

    resolved_item = ContentItem(
        platform="bilibili",
        info=ContentInfo(title="短链解析", external_id="BVkeepai", owner="UP"),
        source_url="https://www.bilibili.com/video/BVkeepai",
        transcript=[SubtitleLine(0, 1, "字幕正文")],
        transcript_source="subtitle",
    )
    with patch("web.app.resolve_content", return_value=resolved_item):
        resp = await client.post(
            "/api/extract",
            json={
                "url": "https://b23.tv/shortKeepAI",
                "save_to_library": True,
                "force": False,
            },
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["reused"] is True
    assert body["saved_id"] == "bilibili:BVkeepai"
    assert body["record"]["summary"]["overview"] == "完整 AI 摘要不可覆盖"
    persisted = json.loads(load_analysis_record("bilibili:BVkeepai", db_file)["summary"])
    assert persisted["mode"] == "llm"
    assert persisted["overview"] == "完整 AI 摘要不可覆盖"


@pytest.mark.anyio
async def test_ocr_empty_result_preserves_existing_transcript_and_resummarize_edge_cases(
    client: httpx.AsyncClient, isolated_env
):
    db_file, archive_dir = isolated_env
    entry_id = "bilibili:BVarchresum"
    from core.archive import safe_archive_id

    vid_dir = archive_dir / safe_archive_id(entry_id)
    vid_dir.mkdir(parents=True, exist_ok=True)
    (vid_dir / "video.mp4").write_bytes(b"fake-video-bytes")
    img_url = _save_archived_image(archive_dir, entry_id, "cover_extra.png")

    save_analysis(
        {
            "video": {
                "id": entry_id,
                "title": "归档视频重总结",
                "owner": "UP主",
                "description": "",
                "source_url": "https://www.bilibili.com/video/BVarchresum",
                "embed_url": "",
                "source": "raw",
                "platform": "bilibili",
                "images": [img_url],
                "content_type": "video",
            },
            "transcript": {
                "plain_text": "保留既有文本",
                "timestamped_text": "保留既有文本",
                "lines": [],
                "blocks": [{"type": "image", "src": img_url}],
            },
            "summary": {"title": "归档视频重总结", "overview": "", "mode": "raw"},
        },
        db_file,
    )

    # 1. Empty OCR output does not wipe existing plain_text/blocks
    with patch("core.perception.ocr_images", return_value=""):
        r_ocr = await client.post(f"/api/analyses/{entry_id}/ocr", json={})
    assert r_ocr.status_code == 200
    assert r_ocr.json()["ocr_text"] == ""
    assert r_ocr.json()["transcript"]["plain_text"] == "保留既有文本"

    # 2. Invalid query param (?model=%20%20) returns 422, not 500
    r_bad_query = await client.post(f"/api/analyses/{entry_id}/resummarize?model=%20%20")
    assert r_bad_query.status_code == 422

    # 3. Archived video resummarize with native video model encodes video_url & updates DB
    with patch("web.summarization.openai_chat_completion", return_value=VALID_SUMMARY_JSON) as mock_llm:
        r_resum = await client.post(
            f"/api/analyses/{entry_id}/resummarize",
            json={"api_key": "k", "model": "gemini-2.5-flash"},
        )
    assert r_resum.status_code == 200
    assert "video" in r_resum.json()["summary"]["input_modalities"]
    assert "image" in r_resum.json()["summary"]["input_modalities"]
    content_items = mock_llm.call_args.kwargs["messages"][1]["content"]
    assert any(item.get("type") == "video_url" for item in content_items if isinstance(item, dict))
