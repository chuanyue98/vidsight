from __future__ import annotations

from pydantic import BaseModel


DEFAULT_API_BASE = "https://api.deepseek.com/v1"
DEFAULT_MODEL = "deepseek-chat"
DEFAULT_ASR_MODEL = "base"
DEFAULT_ASR_LANGUAGE = "Chinese"
DEFAULT_MAX_INPUT_CHARS = 20000
DEFAULT_CHUNK_CHARS = 7000


class AnalyzeRequest(BaseModel):
    url: str
    use_llm: bool = True
    api_base: str = DEFAULT_API_BASE
    api_key: str = ""
    model: str = DEFAULT_MODEL
    temperature: float = 0.2
    max_tokens: int = 4096
    max_input_chars: int = DEFAULT_MAX_INPUT_CHARS
    chunk_chars: int = DEFAULT_CHUNK_CHARS
    request_timeout: float = 60.0
    asr_model: str = DEFAULT_ASR_MODEL
    asr_language: str = DEFAULT_ASR_LANGUAGE
    work_dir: str = ""
    keep_files: bool = False
    allow_asr: bool = True
    allow_archive: bool = False
    custom_prompt: str = ""
    zhihu_cookies: str = ""


class DeleteRequest(BaseModel):
    ids: list[str]
