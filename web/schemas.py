from __future__ import annotations

import os
import urllib.parse
from pathlib import Path
from typing import Any, Literal

from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field, ValidationError, field_validator

ModalityMode = Literal["auto", "text", "vision", "video"]

DEFAULT_API_BASE = "https://api.deepseek.com/v1"
DEFAULT_MODEL = "deepseek-chat"
DEFAULT_ASR_MODEL = "base"
DEFAULT_ASR_LANGUAGE = "Chinese"
DEFAULT_ASR_BACKEND = "faster-whisper"
DEFAULT_ASR_API_BASE = "https://api.openai.com/v1"
DEFAULT_MAX_INPUT_CHARS = 20000
DEFAULT_CHUNK_CHARS = 7000


def get_allowed_api_bases() -> tuple[str, ...] | None:
    """Return the server-configured allowlist of api_base URLs, or None to
    allow any (default, for backwards compatibility). Set the
    VIDSIGHT_ALLOWED_API_BASES env var (comma-separated) to restrict which
    api_base values clients may target. Closes the SSRF surface where a
    browser could make the server issue authenticated requests to an
    attacker-controlled or internal endpoint."""
    raw = os.getenv("VIDSIGHT_ALLOWED_API_BASES", "").strip()
    if not raw:
        return None
    return tuple(b.strip().rstrip("/") for b in raw.split(",") if b.strip())


def validate_api_base(api_base: str) -> str:
    """Validate URL scheme/host on non-empty api_base and enforce optional allowlist."""
    stripped = api_base.strip()
    if stripped:
        parsed = urllib.parse.urlparse(stripped)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"api_base must be an http(s) URL: {api_base!r}")
    allowed = get_allowed_api_bases()
    if allowed is None:
        return api_base
    normalized = stripped.rstrip("/")
    if normalized not in allowed:
        raise ValueError(
            f"api_base not allowed by server policy: {api_base!r}"
        )
    return api_base


def resolve_api_key(client_key: str, api_base: str = "") -> str:
    """The client-supplied key, falling back to the server's env key. The server
    key is never sent to the client (see /api/config); it is only used internally
    so a server-configured key still enables LLM mode.

    The fallback only applies when the request targets the server's own default
    api_base. A client-chosen api_base must bring its own key -- otherwise a
    request with an empty key and an attacker-controlled api_base would make the
    server forward its real env key to that third-party endpoint (CSRF-reachable
    via the plain, unauthenticated /api/analyze_local form)."""
    client_key = client_key.strip()
    if client_key:
        return client_key
    if api_base.strip().rstrip("/") != DEFAULT_API_BASE:
        return ""
    return os.getenv("DEEPSEEK_API_KEY") or os.getenv("DeepSeek-API_KEY", "")


def resolve_asr_api_key(client_key: str, api_base: str = "") -> str:
    """Same fallback pattern as resolve_api_key, for the cloud ASR endpoint."""
    client_key = client_key.strip()
    if client_key:
        return client_key
    if api_base.strip().rstrip("/") != DEFAULT_ASR_API_BASE:
        return ""
    return os.getenv("ASR_API_KEY", "")


class AnalyzeRequest(BaseModel):
    url: str
    use_llm: bool = True
    api_base: str = DEFAULT_API_BASE
    api_key: str = ""
    model: str = DEFAULT_MODEL
    model_modality: ModalityMode = "auto"
    temperature: float = Field(0.2, ge=0.0, le=2.0)
    max_tokens: int = Field(4096, ge=1, le=32768)
    max_input_chars: int = Field(DEFAULT_MAX_INPUT_CHARS, ge=100, le=200000)
    chunk_chars: int = Field(DEFAULT_CHUNK_CHARS, ge=10, le=50000)
    request_timeout: float = Field(60.0, ge=1.0, le=600.0)
    asr_model: str = DEFAULT_ASR_MODEL
    asr_language: str = DEFAULT_ASR_LANGUAGE
    asr_backend: str = DEFAULT_ASR_BACKEND
    asr_api_base: str = DEFAULT_ASR_API_BASE
    asr_api_key: str = ""
    work_dir: str = ""
    keep_files: bool = False
    allow_asr: bool = True
    enable_ocr: bool = True
    allow_archive: bool = False
    extract_only: bool = False
    custom_prompt: str = ""
    zhihu_cookies: str = ""
    force_asr: bool = False
    # Agent submit only: when False (default) and the library already holds a
    # record whose source_url is exactly this URL, reuse that record instead of
    # re-transcribing and re-summarizing (which spends LLM tokens). True forces
    # a fresh analysis.
    force: bool = False

    # Summary knobs: 0 lets the model pick (5-10 key points).
    key_point_count: int = 0
    show_emoji: bool = False

    # Notes Sync integrations
    notion_api_key: str = ""
    notion_parent_id: str = ""
    obsidian_vault_path: str = ""
    feishu_app_id: str = ""
    feishu_app_secret: str = ""
    feishu_folder_token: str = ""
    sync_on_complete: bool = False

    @field_validator("work_dir")
    @classmethod
    def _validate_work_dir(cls, v: str) -> str:
        """Reject path-traversal attempts and system directories."""
        if not v or not v.strip():
            return ""
        resolved = Path(v).expanduser().resolve()
        # Block system-sensitive directories
        blocked_prefixes = [
            Path(p).resolve()
            for p in (
                "/etc", "/usr", "/bin", "/sbin",
                "/var", "/sys", "/proc", "/boot",
                "/dev", "/root", "/lib",
            )
        ]
        blocked_prefixes.append((Path(__file__).resolve().parents[1] / "web").resolve())
        sys_root = os.environ.get("SystemRoot", "").strip()
        if os.name == "nt" and sys_root:
            blocked_prefixes.append(Path(sys_root).resolve())
        for prefix in blocked_prefixes:
            if resolved == prefix or prefix in resolved.parents:
                raise ValueError(f"work_dir must not point to a system directory: {resolved}")
        if resolved == resolved.parent:
            raise ValueError("work_dir must not point to the filesystem root")
        return v

    @field_validator("model")
    @classmethod
    def _validate_model(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("model cannot be empty")
        return s

    @field_validator("api_base")
    @classmethod
    def _validate_api_base(cls, v: str) -> str:
        return validate_api_base(v)

    def effective_api_key(self) -> str:
        return resolve_api_key(self.api_key, self.api_base)

    @field_validator("asr_api_base")
    @classmethod
    def _validate_asr_api_base(cls, v: str) -> str:
        return validate_api_base(v)

    def effective_asr_api_key(self) -> str:
        return resolve_asr_api_key(self.asr_api_key, self.asr_api_base)


def analyze_request_from_form(**values: Any) -> AnalyzeRequest:
    try:
        return AnalyzeRequest(**values)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors()) from exc


class AskRequest(BaseModel):
    """A question about a single stored record (single-record context QA)."""

    question: str = Field(..., min_length=1)
    history: list[dict[str, str]] = []
    api_base: str = DEFAULT_API_BASE
    api_key: str = ""
    model: str = DEFAULT_MODEL
    model_modality: ModalityMode = "auto"
    temperature: float = Field(0.3, ge=0.0, le=2.0)
    max_tokens: int = Field(2048, ge=1, le=32768)
    max_input_chars: int = Field(DEFAULT_MAX_INPUT_CHARS, ge=100, le=200000)
    request_timeout: float = Field(60.0, ge=1.0, le=600.0)

    @field_validator("model")
    @classmethod
    def _validate_model(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("model cannot be empty")
        return s

    @field_validator("api_base")
    @classmethod
    def _validate_api_base(cls, v: str) -> str:
        return validate_api_base(v)

    def effective_api_key(self) -> str:
        return resolve_api_key(self.api_key, self.api_base)


class SyncRequest(BaseModel):
    notion_api_key: str = ""
    notion_parent_id: str = ""
    obsidian_vault_path: str = ""
    feishu_app_id: str = ""
    feishu_app_secret: str = ""
    feishu_folder_token: str = ""


class RewriteRequest(BaseModel):
    style: Literal["concise", "professional", "colloquial", "detailed", ""] = ""
    custom_prompt: str = ""
    api_base: str = DEFAULT_API_BASE
    api_key: str = ""
    model: str = DEFAULT_MODEL
    temperature: float = Field(0.2, ge=0.0, le=2.0)
    max_tokens: int = Field(4096, ge=1, le=32768)
    request_timeout: float = Field(60.0, ge=1.0, le=600.0)

    @field_validator("model")
    @classmethod
    def _validate_model(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("model cannot be empty")
        return s

    @field_validator("api_base")
    @classmethod
    def _validate_api_base(cls, v: str) -> str:
        return validate_api_base(v)

    def effective_api_key(self) -> str:
        return resolve_api_key(self.api_key, self.api_base)


class RewriteCommitRequest(BaseModel):
    """A user-approved rewrite preview ready to be saved to a record."""

    summary: dict[str, Any]

    @field_validator("summary")
    @classmethod
    def _validate_summary_shape(cls, v: dict[str, Any]) -> dict[str, Any]:
        for list_field in ("key_points", "keywords", "action_items"):
            val = v.get(list_field)
            if val is not None and not isinstance(val, list):
                raise ValueError(f"summary.{list_field} must be a list")
        chapters = v.get("chapter_outline")
        if chapters is not None:
            if not isinstance(chapters, list) or not all(isinstance(ch, dict) for ch in chapters):
                raise ValueError("summary.chapter_outline must be a list of objects")
        return v


class ProofreadRequest(BaseModel):
    api_base: str = DEFAULT_API_BASE
    api_key: str = ""
    model: str = DEFAULT_MODEL
    temperature: float = Field(0.1, ge=0.0, le=2.0)
    max_tokens: int = Field(4096, ge=1, le=32768)
    request_timeout: float = Field(120.0, ge=1.0, le=600.0)

    @field_validator("model")
    @classmethod
    def _validate_model(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("model cannot be empty")
        return s

    @field_validator("api_base")
    @classmethod
    def _validate_api_base(cls, v: str) -> str:
        return validate_api_base(v)

    def effective_api_key(self) -> str:
        return resolve_api_key(self.api_key, self.api_base)


class ModelListRequest(BaseModel):
    api_base: str = DEFAULT_API_BASE
    api_key: str = ""

    @field_validator("api_base")
    @classmethod
    def _validate_api_base(cls, v: str) -> str:
        return validate_api_base(v)

    def effective_api_key(self) -> str:
        return resolve_api_key(self.api_key, self.api_base)


class BatchExportRequest(BaseModel):
    ids: list[str] = Field(default_factory=list)
    format: str = "markdown"


class DeleteRequest(BaseModel):
    ids: list[str]


class ReanalyzeRequest(BaseModel):
    """Subset of AnalyzeRequest fields that make sense for re-analysis.
    The ``url`` is always taken from the stored record, never from user input."""
    use_llm: bool = True
    api_base: str = DEFAULT_API_BASE
    api_key: str = ""
    model: str = DEFAULT_MODEL
    model_modality: ModalityMode = "auto"
    temperature: float = Field(0.2, ge=0.0, le=2.0)
    max_tokens: int = Field(4096, ge=1, le=32768)
    max_input_chars: int = Field(DEFAULT_MAX_INPUT_CHARS, ge=100, le=200000)
    chunk_chars: int = Field(DEFAULT_CHUNK_CHARS, ge=10, le=50000)
    request_timeout: float = Field(60.0, ge=1.0, le=600.0)
    asr_model: str = DEFAULT_ASR_MODEL
    asr_language: str = DEFAULT_ASR_LANGUAGE
    asr_backend: str = DEFAULT_ASR_BACKEND
    asr_api_base: str = DEFAULT_ASR_API_BASE
    asr_api_key: str = ""
    allow_asr: bool = True
    enable_ocr: bool = True
    allow_archive: bool = False
    extract_only: bool = False
    custom_prompt: str = ""
    zhihu_cookies: str = ""
    force_asr: bool = False
    key_point_count: int = 0
    show_emoji: bool = False
    notion_api_key: str = ""
    notion_parent_id: str = ""
    obsidian_vault_path: str = ""
    feishu_app_id: str = ""
    feishu_app_secret: str = ""
    feishu_folder_token: str = ""
    sync_on_complete: bool = False

    @field_validator("model")
    @classmethod
    def _validate_model(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("model cannot be empty")
        return s

    @field_validator("api_base")
    @classmethod
    def _validate_api_base(cls, v: str) -> str:
        return validate_api_base(v)

    @field_validator("asr_api_base")
    @classmethod
    def _validate_asr_api_base(cls, v: str) -> str:
        return validate_api_base(v)


class PlaylistResolveRequest(BaseModel):
    url: str = ""
    zhihu_cookies: str = ""

    @field_validator("url", "zhihu_cookies", mode="before")
    @classmethod
    def _coerce_none_str(cls, v: Any) -> str:
        return "" if v is None else str(v)


class ModelInstallRequest(BaseModel):
    model_id: str


class ModelRemoveRequest(BaseModel):
    model_id: str


class ExtractRequest(BaseModel):
    """Extract raw platform content without running LLM summarization."""

    url: str
    zhihu_cookies: str = ""
    include_ocr: bool = False
    save_to_library: bool = False
    allow_archive: bool = False
    force: bool = False


class SummarizeRecordRequest(BaseModel):
    """Run on-demand LLM summarization over an already extracted/stored record."""

    use_llm: bool = True
    api_base: str = DEFAULT_API_BASE
    api_key: str = ""
    model: str = DEFAULT_MODEL
    model_modality: ModalityMode = "auto"
    temperature: float = Field(0.2, ge=0.0, le=2.0)
    max_tokens: int = Field(4096, ge=1, le=32768)
    max_input_chars: int = Field(DEFAULT_MAX_INPUT_CHARS, ge=100, le=200000)
    chunk_chars: int = Field(DEFAULT_CHUNK_CHARS, ge=10, le=50000)
    request_timeout: float = Field(60.0, ge=1.0, le=600.0)
    custom_prompt: str = ""
    key_point_count: int = 0
    show_emoji: bool = False

    @field_validator("model")
    @classmethod
    def _validate_model(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("model cannot be empty")
        return s

    @field_validator("api_base")
    @classmethod
    def _validate_api_base(cls, v: str) -> str:
        return validate_api_base(v)

    def effective_api_key(self) -> str:
        return resolve_api_key(self.api_key, self.api_base)


class OcrRecordRequest(BaseModel):
    """Run on-demand OCR over images of a stored record."""

    zhihu_cookies: str = ""
    max_images: int = Field(10, ge=1, le=30)
