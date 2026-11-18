from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

import web.summarization as summarization
from core import VideoSummaryError
from core.llm_capabilities import ModelCapabilities, resolve_model_capabilities
from platforms.base import ContentInfo
from web.schemas import (
    DEFAULT_API_BASE,
    AnalyzeRequest,
    AskRequest,
    ExtractRequest,
    OcrRecordRequest,
    ReanalyzeRequest,
    SummarizeRecordRequest,
)


class FakeJSONResponse:
    def __init__(self, payload: dict):
        self._body = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


# ---------------------------------------------------------------------------
# core/llm_capabilities.py
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "model",
    [
        "gemini-1.5-pro",
        "gemini-1.5-flash",
        "gemini-2.0-flash",
        "gemini-2.5-flash",
        "google/gemini-2.5-pro",
        "gemini-3-pro",
        "gemini-exp-1206",
        "gemini-flash-latest",
        "gemini-pro-latest",
        "qwen2.5-omni-7b",
        "qwen/qwen-omni-turbo",
        "qwen3-omni-flash",
    ],
)
def test_resolve_video_models(model: str):
    caps = resolve_model_capabilities(model)
    assert caps == ModelCapabilities("video", True, True, True)
    assert caps.is_multimodal is True


@pytest.mark.parametrize(
    "model",
    [
        "gpt-4o",
        "openai/gpt-4o-mini",
        "chatgpt-4o-latest",
        "gpt-4.1-mini",
        "gpt-4-turbo",
        "gpt-4-vision-preview",
        "gpt-5",
        "o1",
        "openai/o1",
        "o1-2024-12-17",
        "o3",
        "o3-2025-04-16",
        "o4-mini",
        "claude-3-5-sonnet-20241022",
        "anthropic/claude-3.5-sonnet",
        "claude-sonnet-4-20250514",
        "claude-opus-4-6",
        "claude-haiku-4-5",
        "claude-4-sonnet",
        "qwen-vl-max",
        "qwen2-vl-7b-instruct",
        "qwen/qwen2.5-vl-72b-instruct",
        "qwen3-vl-30b",
        "qvq-72b-preview",
        "deepseek-vl2",
        "glm-4v-plus",
        "glm-4.1v-thinking",
        "glm-4.5v",
        "pixtral-12b-2409",
        "llava:13b",
        "minicpm-v-2.6",
        "internvl2.5-78b",
        "yi-vision",
        "step-1v-8k",
        "moonshot-v1-8k-vision-preview",
        "doubao-1.5-vision-pro-32k",
        "grok-2-vision-1212",
        "grok-vision-beta",
        "meta-llama/llama-3.2-11b-vision-instruct",
        "llama-3.2-90b-vision-instruct",
        "llama-4-scout",
    ],
)
def test_resolve_vision_models(model: str):
    caps = resolve_model_capabilities(model)
    assert caps == ModelCapabilities("vision", True, False, False)
    assert caps.is_multimodal is True


@pytest.mark.parametrize(
    "model",
    [
        "",
        "   ",
        "deepseek-chat",
        "deepseek/deepseek-reasoner",
        "deepseek-coder",
        "deepseek-v3",
        "deepseek-r1",
        "o1-mini",
        "o1-preview",
        "o3-mini",
        "whisper-1",
        "gpt-4o-mini-tts",
        "gpt-4o-transcribe",
        "gemini-embedding-001",
        "google/gemini-1.0-pro",
        "models/aqa",
        "imagen-3.0-generate-002",
        "glm-4-plus",
        "moonshot-v1-8k",
        "doubao-pro-32k",
        "grok-2",
        "llama-3.3-70b-instruct",
        "qwen2.5-72b-instruct",
        "my-custom-unknown-model",
    ],
)
def test_resolve_text_and_unknown_models(model: str):
    caps = resolve_model_capabilities(model)
    assert caps == ModelCapabilities("text", False, False, False)
    assert caps.is_multimodal is False


def test_resolve_explicit_modality_overrides():
    # Force a vision model down to text-only
    forced_text = resolve_model_capabilities("openai/gpt-4o", modality="text")
    assert forced_text == ModelCapabilities("text", False, False, False)
    assert forced_text.is_multimodal is False

    # Force a custom model up to vision / video (case and whitespace tolerant)
    forced_vision = resolve_model_capabilities("my-local-model", modality=" VISION ")
    assert forced_vision == ModelCapabilities("vision", True, False, False)

    forced_video = resolve_model_capabilities("my-local-model", modality="Video")
    assert forced_video == ModelCapabilities("video", True, True, True)

    # Unknown modality falls back to auto inference
    fallback_auto = resolve_model_capabilities("anthropic/claude-sonnet-4", modality="unexpected")
    assert fallback_auto == ModelCapabilities("vision", True, False, False)


# ---------------------------------------------------------------------------
# web/schemas.py
# ---------------------------------------------------------------------------


def test_existing_request_schemas_new_defaults():
    analyze = AnalyzeRequest(url="https://example.com/video")
    assert analyze.model_modality == "auto"
    assert analyze.enable_ocr is True
    assert analyze.extract_only is False

    reanalyze = ReanalyzeRequest()
    assert reanalyze.model_modality == "auto"
    assert reanalyze.enable_ocr is True
    assert reanalyze.extract_only is False

    ask = AskRequest(question="What is this about?")
    assert ask.model_modality == "auto"

    with pytest.raises(ValidationError):
        AnalyzeRequest(url="https://example.com/video", model_modality="audio")


def test_extract_request_defaults():
    req = ExtractRequest(url="https://example.com/post")
    assert req.url == "https://example.com/post"
    assert req.zhihu_cookies == ""
    assert req.include_ocr is False
    assert req.save_to_library is False
    assert req.allow_archive is False
    assert req.force is False


def test_summarize_record_request_validation(monkeypatch):
    req = SummarizeRecordRequest()
    assert req.model_modality == "auto"
    assert req.use_llm is True

    with pytest.raises(ValidationError):
        SummarizeRecordRequest(model="   ")

    with pytest.raises(ValidationError):
        SummarizeRecordRequest(api_base="file:///etc/passwd")

    monkeypatch.setenv("VIDSIGHT_ALLOWED_API_BASES", "https://api.deepseek.com/v1")
    with pytest.raises(ValidationError, match="not allowed"):
        SummarizeRecordRequest(api_base="https://evil.example/v1")
    ok = SummarizeRecordRequest(api_base=DEFAULT_API_BASE)
    assert ok.api_base == DEFAULT_API_BASE

    monkeypatch.setenv("DEEPSEEK_API_KEY", "server-secret")
    assert SummarizeRecordRequest(api_base=DEFAULT_API_BASE).effective_api_key() == "server-secret"
    monkeypatch.delenv("VIDSIGHT_ALLOWED_API_BASES", raising=False)
    assert SummarizeRecordRequest(api_base="https://other.example/v1").effective_api_key() == ""
    assert (
        SummarizeRecordRequest(
            api_base="https://other.example/v1", api_key="client-key"
        ).effective_api_key()
        == "client-key"
    )


def test_ocr_record_request_bounds():
    req = OcrRecordRequest()
    assert req.zhihu_cookies == ""
    assert req.max_images == 10

    assert OcrRecordRequest(max_images=1).max_images == 1
    assert OcrRecordRequest(max_images=30).max_images == 30

    with pytest.raises(ValidationError):
        OcrRecordRequest(max_images=0)

    with pytest.raises(ValidationError):
        OcrRecordRequest(max_images=31)


# ---------------------------------------------------------------------------
# web/summarization.py
# ---------------------------------------------------------------------------


VALID_SUMMARY_JSON = (
    '{"title": "视觉标题", "overview": "画面总结", "key_points": ["要点1"],'
    ' "chapter_outline": [{"timestamp": "", "title": "章节", "summary": "描述"}],'
    ' "keywords": ["视觉"], "action_items": ["建议1"]}'
)


def test_message_content_and_modality_helpers():
    assert summarization._build_user_message_content("hello", None) == "hello"
    assert summarization._build_user_message_content("hello", []) == "hello"

    media = [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,abc"}}]
    assert summarization._build_user_message_content("hello", media) == [
        {"type": "text", "text": "hello"},
        *media,
    ]

    assert summarization._detect_input_modalities("正文", None) == ["text"]
    assert summarization._detect_input_modalities(
        "正文",
        [
            {"type": "image_url", "image_url": {"url": "a"}},
            {"type": "image_url", "image_url": {"url": "b"}},
            {"type": "video_url", "video_url": {"url": "v"}},
            {"type": "input_audio", "input_audio": {"data": "x", "format": "mp3"}},
        ],
    ) == ["text", "image", "video", "audio"]
    assert summarization._detect_input_modalities("   ", media) == ["image"]


def test_summarize_with_llm_text_only_keeps_str_content(monkeypatch):
    captured: list = []

    def fake_completion(**kwargs):
        captured.append(kwargs["messages"])
        return VALID_SUMMARY_JSON

    monkeypatch.setattr(summarization, "openai_chat_completion", fake_completion)
    cfg = AnalyzeRequest(url="https://example.com/v", api_key="k")
    res = summarization.summarize_with_llm(ContentInfo(title="纯文本"), "文本内容。", cfg)

    assert isinstance(captured[0][1]["content"], str)
    assert "input_modalities" not in res
    assert res["truncated_input"] is False


def test_summarize_with_llm_multimodal_with_text(monkeypatch):
    captured: list = []

    def fake_completion(**kwargs):
        captured.append(kwargs["messages"])
        return VALID_SUMMARY_JSON

    monkeypatch.setattr(summarization, "openai_chat_completion", fake_completion)
    cfg = AnalyzeRequest(url="https://example.com/v", api_key="k", model="gpt-4o")
    media = [
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,img1"}},
        {"type": "video_url", "video_url": {"url": "https://example.com/video.mp4"}},
    ]
    res = summarization.summarize_with_llm(
        ContentInfo(title="多模态视频"), "[00:05] 旁白内容", cfg, media_inputs=media
    )

    user_content = captured[0][1]["content"]
    assert isinstance(user_content, list)
    assert user_content[0]["type"] == "text"
    assert "附带的图片/视频画面" in user_content[0]["text"]
    assert user_content[1:] == media
    assert res["input_modalities"] == ["text", "image", "video"]
    assert res["truncated_input"] is False


@pytest.mark.parametrize("content_type", ["video", "note"])
def test_summarize_with_llm_visual_only_when_transcript_empty(monkeypatch, content_type: str):
    captured: list = []

    def fake_completion(**kwargs):
        captured.append(kwargs["messages"])
        return VALID_SUMMARY_JSON

    monkeypatch.setattr(summarization, "openai_chat_completion", fake_completion)
    cfg = AnalyzeRequest(url="https://example.com/p", api_key="k", model="gpt-4o")
    media = [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,img1"}}]
    res = summarization.summarize_with_llm(
        ContentInfo(title="纯图笔记", content_type=content_type),
        "",
        cfg,
        media_inputs=media,
    )

    user_content = captured[0][1]["content"]
    assert isinstance(user_content, list)
    prompt_text = user_content[0]["text"]
    assert "无文本/字幕内容" in prompt_text
    assert "留空字符串" in prompt_text
    assert "mm:ss" not in prompt_text
    assert res["input_modalities"] == ["image"]
    assert res["truncated_input"] is False


def test_summarize_long_attaches_media_only_to_first_chunk(monkeypatch):
    calls: list = []

    def fake_completion(**kwargs):
        calls.append(kwargs["messages"])
        return VALID_SUMMARY_JSON

    monkeypatch.setattr(summarization, "openai_chat_completion", fake_completion)
    cfg = AnalyzeRequest(
        url="https://example.com/v",
        api_key="k",
        model="gpt-4o",
        max_input_chars=100,
        chunk_chars=60,
    )
    long_text = " ".join(f"这是第{i}句用于触发长文本分块的测试句子。" for i in range(15))
    media = [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,img1"}}]
    res = summarization.summarize_with_llm(
        ContentInfo(title="长视频"), long_text, cfg, media_inputs=media
    )

    # At least 2 partials + 1 merge call
    assert len(calls) >= 3
    multimodal_calls = [c for c in calls if isinstance(c[1]["content"], list)]
    assert len(multimodal_calls) == 1
    assert "这是第0句" in multimodal_calls[0][1]["content"][0]["text"]
    assert res["input_modalities"] == ["text", "image"]


def test_openai_chat_completion_parses_list_content(monkeypatch):
    payload = {
        "choices": [
            {
                "message": {
                    "content": [
                        {"type": "text", "text": '{"a": '},
                        "1}",
                    ]
                }
            }
        ]
    }
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: FakeJSONResponse(payload))

    out = summarization.openai_chat_completion(
        api_base="https://api.x.com/v1",
        api_key="k",
        model="m",
        messages=[{"role": "user", "content": "hi"}],
        temperature=0.2,
        max_tokens=100,
    )
    assert out == '{"a": 1}'

    empty_payload = {"choices": [{"message": {"content": [{"type": "text", "text": "   "}]}}]}
    monkeypatch.setattr(
        "urllib.request.urlopen", lambda req, timeout=None: FakeJSONResponse(empty_payload)
    )
    with pytest.raises(VideoSummaryError, match="无法解析"):
        summarization.openai_chat_completion(
            api_base="https://api.x.com/v1",
            api_key="k",
            model="m",
            messages=[{"role": "user", "content": "hi"}],
            temperature=0.2,
            max_tokens=100,
        )


def test_answer_question_multimodal_and_text_compat(monkeypatch):
    calls: list = []

    def fake_completion(**kwargs):
        calls.append(kwargs["messages"])
        return "回答内容"

    monkeypatch.setattr(summarization, "openai_chat_completion", fake_completion)
    cfg = AskRequest(question="图里写了什么？", api_key="k", model="gpt-4o")

    # Text-only keeps string content
    ans1, trunc1 = summarization.answer_question("标题", "正文", "问题", [], cfg)
    assert ans1 == "回答内容"
    assert trunc1 is False
    assert isinstance(calls[0][1]["content"], str)

    # Multimodal with empty transcript attaches media in context message
    media = [{"type": "image_url", "image_url": {"url": "data:image/png;base64,xyz"}}]
    ans2, trunc2 = summarization.answer_question(
        "纯图笔记",
        "",
        "图里写了什么？",
        [{"role": "user", "content": "前一个问题"}],
        cfg,
        media_inputs=media,
    )
    assert ans2 == "回答内容"
    assert trunc2 is False
    assert isinstance(calls[1][1]["content"], list)
    assert calls[1][1]["content"][0]["type"] == "text"
    assert "无文本/字幕内容" in calls[1][1]["content"][0]["text"]
    assert calls[1][1]["content"][1:] == media
    assert calls[1][-1] == {"role": "user", "content": "图里写了什么？"}

    # Multimodal with non-empty transcript preserves both text context and media
    ans3, trunc3 = summarization.answer_question(
        "图文",
        "正文第一段",
        "结合正文和图片解释",
        [],
        cfg,
        media_inputs=media,
    )
    assert ans3 == "回答内容"
    assert trunc3 is False
    assert isinstance(calls[2][1]["content"], list)
    assert "附带媒体画面" in calls[2][1]["content"][0]["text"]
    assert "正文第一段" in calls[2][1]["content"][0]["text"]
    assert calls[2][1]["content"][1:] == media
