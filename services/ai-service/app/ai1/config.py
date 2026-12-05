"""AI-1 settings, read once from the environment. Secrets are never logged or echoed.

AI1_PROVIDER=real enables the real index, chat, quiz and (proposed) exam profiles. Each profile checks
its own requirements: a profile whose configuration is incomplete answers 503 `unconfigured` and never
falls back to fixture output. AI-2's MASTERY_PROVIDER is independent of this switch.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

DEFAULT_EMBEDDING_MODEL = "intfloat/multilingual-e5-small"
DEFAULT_RERANKER_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"
LLM_PROVIDERS = ("anthropic", "ollama")
# anthropic: Claude API (paid). ollama: a local Ollama server (free, no key, no cloud inference).
DEFAULT_LLM_MODELS = {"anthropic": "claude-haiku-5-5", "ollama": "qwen3:4b-instruct"}
DEFAULT_LLM_MODEL = DEFAULT_LLM_MODELS["anthropic"]
EFFORTS = ("low", "medium", "high", "xhigh", "max")
KNOWN_SCOPES = ("class_only", "class_plus_external")
LLM_CREDENTIAL_VARIABLES = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE")


def enabled() -> bool:
    return os.environ.get("AI1_PROVIDER", "fixture").strip().lower() == "real"


def _dsn(name: str) -> str | None:
    value = os.environ.get(name, "").strip()
    if not value:
        return None
    # Accept the SQLAlchemy spelling used elsewhere in the repository; psycopg wants the libpq form.
    return value.replace("postgresql+psycopg://", "postgresql://", 1)


def _float(name: str, default: float, low: float, high: float, problems: list[str]) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        problems.append(f"{name} must be a number")
        return default
    if not low <= value <= high:
        problems.append(f"{name} must be between {low} and {high}")
        return default
    return value


def _int(name: str, default: int, low: int, high: int, problems: list[str]) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    if not raw.isdigit() or not low <= int(raw) <= high:
        problems.append(f"{name} must be an integer between {low} and {high}")
        return default
    return int(raw)


def _base_url(name: str, problems: list[str]) -> str | None:
    """An http(s) origin such as http://host.docker.internal:11434, without credentials, path or query."""
    from urllib.parse import urlsplit

    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    parts = urlsplit(raw)
    if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password
            or parts.path.strip("/") or parts.query or parts.fragment):
        problems.append(f"{name} must be an http(s) origin without credentials, path or query")
        return None
    return raw.rstrip("/")


def _choice(name: str, default: str, allowed: tuple[str, ...], problems: list[str]) -> str:
    value = os.environ.get(name, "").strip().lower() or default
    if value not in allowed:
        problems.append(f"{name} must be one of {', '.join(allowed)}")
        return default
    return value


@dataclass(frozen=True)
class Settings:
    indexer_dsn: str | None
    retriever_dsn: str | None
    embedding_model: str
    embedding_revision: str
    reranker_model: str
    reranker_revision: str
    device: str
    llm_model: str
    llm_credentials: bool
    chat_effort: str
    quiz_effort: str
    llm_timeout_seconds: float
    min_rerank_score: float
    min_topic_rerank_score: float
    max_question_chars: int
    text_language: str
    chat_scopes: tuple[str, ...]
    usage_headers: bool = False
    llm_provider: str = "anthropic"
    quiz_regenerate_within_seconds: float = 12.0
    ollama_base_url: str | None = None
    problems: tuple[str, ...] = field(default=())

    def missing(self, profile: str) -> list[str]:
        """Configuration a profile still lacks (names only, never values)."""
        needs = []
        if profile == "index" and not self.indexer_dsn:
            needs.append("AI1_INDEXER_DATABASE_URL")
        if profile in ("chat", "quiz", "exam"):
            if not self.retriever_dsn:
                needs.append("AI1_RETRIEVER_DATABASE_URL")
            if self.llm_provider == "anthropic" and not self.llm_credentials:
                needs.append("ANTHROPIC_API_KEY")
            if self.llm_provider == "ollama" and not self.ollama_base_url:
                needs.append("AI1_OLLAMA_BASE_URL")
        return needs + list(self.problems)


def load() -> Settings:
    problems: list[str] = []
    scopes = tuple(s.strip() for s in os.environ.get("AI1_CHAT_SCOPES", ",".join(KNOWN_SCOPES)).split(",") if s.strip())
    if not scopes or any(s not in KNOWN_SCOPES for s in scopes) or len(set(scopes)) != len(scopes):
        problems.append("AI1_CHAT_SCOPES must list distinct values of class_only, class_plus_external")
        scopes = ("class_only",)
    provider = _choice("AI1_LLM_PROVIDER", "anthropic", LLM_PROVIDERS, problems)
    return Settings(
        indexer_dsn=_dsn("AI1_INDEXER_DATABASE_URL"),
        retriever_dsn=_dsn("AI1_RETRIEVER_DATABASE_URL"),
        embedding_model=os.environ.get("AI1_EMBEDDING_MODEL", "").strip() or DEFAULT_EMBEDDING_MODEL,
        embedding_revision=os.environ.get("AI1_EMBEDDING_REVISION", "").strip() or "main",
        reranker_model=os.environ.get("AI1_RERANKER_MODEL", "").strip() or DEFAULT_RERANKER_MODEL,
        reranker_revision=os.environ.get("AI1_RERANKER_REVISION", "").strip() or "main",
        device=_choice("AI1_DEVICE", "cpu", ("cpu", "mps", "cuda"), problems),
        llm_model=os.environ.get("AI1_LLM_MODEL", "").strip() or DEFAULT_LLM_MODELS[provider],
        llm_credentials=any(os.environ.get(name, "").strip() for name in LLM_CREDENTIAL_VARIABLES),
        chat_effort=_choice("AI1_CHAT_EFFORT", "low", EFFORTS, problems),
        quiz_effort=_choice("AI1_QUIZ_EFFORT", "low", EFFORTS, problems),
        llm_timeout_seconds=_float("AI1_LLM_TIMEOUT_SECONDS", 25.0, 1.0, 600.0, problems),
        min_rerank_score=_float("AI1_MIN_RERANK_SCORE", -4.0, -100.0, 100.0, problems),
        # Quiz/exam evidence for a topic is retrieved with the bare topic name, which this cross-encoder scores
        # lower than a question; measured gap on eval/retrieval: covered topics >= -4.8, absent topics <= -8.7.
        min_topic_rerank_score=_float("AI1_MIN_TOPIC_RERANK_SCORE", -7.0, -100.0, 100.0, problems),
        max_question_chars=_int("AI1_MAX_QUESTION_CHARS", 4000, 1, 20000, problems),
        text_language=os.environ.get("AI1_TEXT_LANGUAGE", "").strip().lower() or "english",
        chat_scopes=scopes,
        usage_headers=os.environ.get("AI1_USAGE_HEADERS", "").strip().lower() in ("1", "true", "yes", "on"),
        llm_provider=provider,
        # A second quiz round runs only if the first finished within this; CE's default 30 s quiz read timeout
        # allows 12 s. Raise it only together with CE's QUIZ_* timeouts (e.g. for slower local inference).
        quiz_regenerate_within_seconds=_float("AI1_QUIZ_REGENERATE_WITHIN_SECONDS", 12.0, 0.0, 600.0, problems),
        ollama_base_url=_base_url("AI1_OLLAMA_BASE_URL", problems),
        problems=tuple(problems),
    )
