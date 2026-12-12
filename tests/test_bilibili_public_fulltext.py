"""Offline regressions for public column and Opus bodies."""

import json

import pytest

from core import VideoSummaryError
from core.platform_errors import PlatformError
from platforms import extract_raw
from platforms.extractors import bilibili

COLUMN = "https://www.bilibili.com/read/cv1"
OPUS_ID = "38554821905721204"
OPUS = f"https://www.bilibili.com/opus/{OPUS_ID}"
API = (
    f"https://api.bilibili.com/x/polymer/web-dynamic/v1/detail?id={OPUS_ID}&features=itemOpusStyle"
)
PREVIEW = "摘要片段" * 59 + "。"
INLINE = "https://i0.hdslb.com/inline.jpg"
EXTRA = "https://i0.hdslb.com/extra.jpg"
SHELL = '<title>动态-哔哩哔哩</title><meta property="og:description" content="仅供分享的简介">'


@pytest.fixture
def public_pages(monkeypatch):
    responses = {}
    calls = []

    def fake_fetch(url, referer="", headers=None):
        assert not headers
        calls.append(url)
        response = responses[url]
        if isinstance(response, VideoSummaryError):
            raise response
        if isinstance(response, tuple):
            return response
        return response, url

    monkeypatch.setattr(bilibili, "cookie_header", lambda *args: "")
    monkeypatch.setattr(bilibili, "_safe_fetch_text_with_url", fake_fetch)
    monkeypatch.setattr(bilibili, "_ocr_image_urls", lambda *args, **kwargs: "")
    return responses, calls


def _state(**state):
    return f"<script>window.__INITIAL_STATE__ = {json.dumps(state)};</script>"


def _page(opus_id=OPUS_ID):
    paragraphs = [
        {"para_type": 3, "text": {"nodes": [{"word": {"words": "章节"}}]}},
        {"para_type": 1, "text": {"nodes": [{"word": {"words": "正文" * 590}}]}},
        {"para_type": 2, "pic": {"pics": [{"url": "//i0.hdslb.com/inline.jpg"}]}},
        {
            "para_type": 1,
            "text": {"nodes": [{"word": {"words": "末段"}}, {"rich": {"text": "链接"}}]},
        },
    ]
    modules = [
        {"module_type": "MODULE_TYPE_TITLE", "module_title": {"text": "公开长文"}},
        {"module_type": "MODULE_TYPE_CONTENT", "module_content": {"paragraphs": paragraphs}},
    ]
    return "<article>推荐卡片</article>" + _state(detail={"id": opus_id, "modules": modules})


def _api(summary=PREVIEW, *, kind="DYNAMIC_TYPE_DRAW", is_truncated=None, **opus):
    caption = {"text": summary}
    if is_truncated is not None:
        caption["is_truncated"] = is_truncated
    item = {
        "id_str": OPUS_ID,
        "type": kind,
        "modules": {
            "module_author": {"name": "作者", "face": "//i0.hdslb.com/avatar.jpg"},
            "module_dynamic": {"major": {"opus": {"summary": caption, **opus}}},
        },
    }
    return json.dumps({"code": 0, "data": {"item": item}})


def test_redirected_column_prefers_modules_over_generic_article(public_pages):
    responses, calls = public_pages
    responses[COLUMN] = (_page(), OPUS)
    item = bilibili.extract(COLUMN)
    assert calls == [COLUMN]
    assert item.info.external_id == "cv1"
    assert item.info.content_type == "article"
    assert item.source_url == item.embed_url == OPUS
    assert item.info.metadata["cv_id"] == "1"
    assert item.info.metadata["sections"][0]["title"] == "章节"
    assert item.transcript[0].text.endswith("末段链接")
    assert "推荐卡片" not in item.transcript[0].text


@pytest.mark.parametrize(
    "shell",
    [
        (SHELL, OPUS),
        SHELL + f'<script>window.location.replace("/opus/{OPUS_ID}")</script>',
        SHELL + f'<meta property="og:url" content="{OPUS}">',
        _state(readInfo={"opus_id": OPUS_ID}),
    ],
)
def test_column_shell_resolves_public_opus_once(public_pages, shell):
    responses, calls = public_pages
    responses[COLUMN] = shell
    responses[OPUS] = _page()
    item = bilibili.extract(COLUMN)
    assert calls == [COLUMN, OPUS]
    assert item.info.external_id == "cv1"
    assert item.info.title == "公开长文"
    assert item.source_url == OPUS
    assert item.transcript[0].text.endswith("末段链接")
    assert "仅供分享" not in item.transcript[0].text


def test_column_with_inline_opus_paragraphs_needs_no_request_for_alias(public_pages):
    responses, calls = public_pages
    paragraphs = [{"para_type": 1, "text": {"nodes": [{"word": {"words": "已有完整正文"}}]}}]
    responses[COLUMN] = _state(
        readInfo={
            "title": "原专栏",
            "summary": "短摘要",
            "content": "<p>短摘要</p>",
            "opus": {"id": OPUS_ID, "content": {"paragraphs": paragraphs}},
        }
    )
    item = bilibili.extract(COLUMN)
    assert calls == [COLUMN]
    assert item.info.description == "短摘要"
    assert item.transcript[0].text == "已有完整正文"


def test_shell_without_trusted_redirect_or_body_is_not_a_column(public_pages):
    responses, calls = public_pages
    responses[COLUMN] = SHELL + '<script>location.href="https://example.org/opus/123"</script>'
    with pytest.raises(VideoSummaryError, match="正文"):
        bilibili.extract(COLUMN)
    assert calls == [COLUMN]


def test_direct_opus_replaces_237_character_preview_and_keeps_images(public_pages):
    responses, calls = public_pages
    responses[API] = _api(title="卡片标题", pics=[{"url": INLINE}, {"url": EXTRA}])
    responses[OPUS] = _page()
    item = bilibili.extract(OPUS)
    assert calls == [API, OPUS]
    assert item.info.title == "公开长文"
    assert item.info.external_id == OPUS_ID
    assert item.info.author == "作者"
    assert item.info.owner_pic == "https://i0.hdslb.com/avatar.jpg"
    assert item.images == [INLINE, EXTRA]
    assert [b["type"] for b in item.blocks] == ["heading", "text", "image", "text", "image"]
    text = item.transcript[0].text
    assert text == item.info.description
    assert text.endswith("末段链接") and text.count("正文") == 590
    assert PREVIEW not in text and "推荐卡片" not in text


@pytest.mark.parametrize("url", [OPUS, f"https://t.bilibili.com/{OPUS_ID}"])
def test_short_post_stays_on_single_request(public_pages, url):
    responses, calls = public_pages
    caption = "短动态" * 49
    responses[API] = _api(caption, title="短配文", pics=[{"url": INLINE}])
    item = bilibili.extract(url)
    assert calls == [API]
    assert item.transcript[0].text == caption
    assert item.images == [INLINE]


@pytest.mark.parametrize(
    "response",
    [
        _api("短摘要", kind="DYNAMIC_TYPE_ARTICLE"),
        _api("短摘要", fold_action=["展开"]),
        _api("短摘要", is_truncated=True),
        _api("截断…"),
    ],
)
def test_explicit_preview_signals_use_rendered_body(public_pages, response):
    responses, _ = public_pages
    responses[API] = response
    responses[OPUS] = SHELL + '<div class="opus-module-content"><p>完整的短文。</p></div>'
    assert bilibili.extract(OPUS).transcript[0].text == "完整的短文。"


@pytest.mark.parametrize(
    "page",
    [
        SHELL + '<meta property="og:image" content="//i0.hdslb.com/banner.jpg">',
        _page("123"),
        _state(detail={"modules": [{"module_blocked": {"hint_message": "会员专享"}}]}) + _page(),
        '<div class="opus-module-content">请先登录后查看全文</div>',
        f'<div class="opus-module-content">{PREVIEW}</div>',
        VideoSummaryError("请求失败"),
    ],
)
def test_no_fallback_to_preview_or_cover(public_pages, page):
    responses, calls = public_pages
    responses[API] = _api(pics=[{"url": EXTRA}])
    responses[OPUS] = page
    with pytest.raises(VideoSummaryError):
        bilibili.extract(OPUS)
    assert calls == [API, OPUS]


def test_untruncated_dynamic_can_match_independent_opus_body(public_pages):
    responses, calls = public_pages
    text = "完整动态" * 60
    responses[API] = _api(text, is_truncated=False)
    responses[OPUS] = f'<div class="opus-module-content"><p>{text}</p></div>'
    assert extract_raw(OPUS).transcript[0].text == text
    assert calls == [API, OPUS]


@pytest.mark.parametrize(
    "flags", [{"fold_action": ["展开"]}, {"is_long": True}, {"kind": "DYNAMIC_TYPE_ARTICLE"}]
)
def test_untruncated_flag_does_not_override_preview_signals(public_pages, flags):
    responses, _ = public_pages
    responses[API] = _api(is_truncated=False, **flags)
    responses[OPUS] = f'<div class="opus-module-content">{PREVIEW}</div>'
    with pytest.raises(VideoSummaryError, match="公开全文"):
        bilibili.extract(OPUS)


@pytest.mark.parametrize("page", [SHELL, '<div class="opus-module-content">卡片文案</div>'])
def test_untruncated_flag_only_confirms_the_same_caption(public_pages, page):
    responses, _ = public_pages
    payload = json.loads(_api("完整动态" * 60, is_truncated=False))
    payload["data"]["item"]["modules"]["module_dynamic"]["desc"] = {"text": "卡片文案"}
    responses[API] = json.dumps(payload)
    responses[OPUS] = page
    with pytest.raises(VideoSummaryError, match="公开全文"):
        bilibili.extract(OPUS)


def test_column_without_public_body_cannot_use_different_short_caption(public_pages):
    responses, _ = public_pages
    responses[COLUMN] = (SHELL, OPUS)
    responses[OPUS] = SHELL
    responses[API] = _api("另一个短摘要")
    with pytest.raises(PlatformError) as error:
        extract_raw(COLUMN)
    assert error.value.code == "preview_only"


@pytest.mark.parametrize("summary", [PREVIEW, "仅供分享的简介"])
def test_column_cannot_reuse_preview_when_public_body_is_missing(public_pages, summary):
    responses, calls = public_pages
    responses[COLUMN] = (SHELL, OPUS)
    responses[OPUS] = SHELL
    responses[API] = _api(summary)
    with pytest.raises(VideoSummaryError, match="公开全文"):
        bilibili.extract(COLUMN)
    assert calls == [COLUMN, OPUS, API]


@pytest.mark.parametrize(
    "gate", ["<title>安全验证</title>", "<script>window._riskdata_={}</script>"]
)
def test_verification_stops_column_before_further_requests(public_pages, gate):
    responses, calls = public_pages
    responses[COLUMN] = (gate + "<article>正在检查访问环境</article>", OPUS)
    with pytest.raises(VideoSummaryError, match="安全验证"):
        bilibili.extract(COLUMN)
    assert calls == [COLUMN]


@pytest.mark.parametrize("gate", [json.dumps({"code": -352}), "<title>安全验证 - 哔哩哔哩</title>"])
def test_api_access_denied_stops_before_page(public_pages, gate):
    responses, calls = public_pages
    responses[API] = gate
    with pytest.raises(VideoSummaryError, match="安全验证"):
        bilibili.extract(OPUS)
    assert calls == [API]
