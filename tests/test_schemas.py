from unittest.mock import patch

from web.schemas import (
    DEFAULT_API_BASE,
    DEFAULT_ASR_API_BASE,
    DEFAULT_MODEL,
    AnalyzeRequest,
    AskRequest,
    ProofreadRequest,
    ReanalyzeRequest,
    RewriteRequest,
    resolve_api_key,
    resolve_asr_api_key,
)


def test_resolve_api_key_uses_client_key_regardless_of_base():
    assert resolve_api_key("client-key", "https://evil.example/v1") == "client-key"


def test_resolve_api_key_falls_back_to_env_only_for_default_base():
    with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "env-key"}):
        assert resolve_api_key("", DEFAULT_API_BASE) == "env-key"
        assert resolve_api_key("", DEFAULT_API_BASE + "/") == "env-key"


def test_resolve_api_key_does_not_leak_env_key_to_custom_base():
    # A client that leaves the key empty but points api_base at an attacker
    # server must not get the server's env key back -- that would let the
    # server forward its real key to the attacker-controlled endpoint.
    with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "env-key"}):
        assert resolve_api_key("", "https://evil.example/v1") == ""
        assert resolve_api_key("", "") == ""


def test_resolve_asr_api_key_does_not_leak_env_key_to_custom_base():
    with patch.dict("os.environ", {"ASR_API_KEY": "env-asr-key"}):
        assert resolve_asr_api_key("", DEFAULT_ASR_API_BASE) == "env-asr-key"
        assert resolve_asr_api_key("", "https://evil.example/v1") == ""
        assert resolve_asr_api_key("client-key", "https://evil.example/v1") == "client-key"


def test_default_model_is_deepseek_chat():
    assert DEFAULT_MODEL == "deepseek-chat"
    assert AnalyzeRequest(url="https://example.com").model == "deepseek-chat"
    assert AskRequest(question="test").model == "deepseek-chat"
    assert RewriteRequest(title="t", summary="s").model == "deepseek-chat"
    assert ProofreadRequest(text="t").model == "deepseek-chat"
    assert ReanalyzeRequest(url="https://example.com").model == "deepseek-chat"
