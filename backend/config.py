from dataclasses import dataclass
from datetime import timedelta
import os
from pathlib import Path
from typing import Mapping

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent
DEFAULT_CORS_ORIGINS = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
)
DEFAULT_JWT_EXPIRES_SECONDS = 3600
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 5000
DEFAULT_TRUST_PROXY_COUNT = 0
MIN_JWT_SECRET_LENGTH = 32

# Centralized Gemini & grounded-chat defaults (Phase 4).
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_GEMINI_TIMEOUT_SECONDS = 25.0
MAX_GEMINI_TIMEOUT_SECONDS = 120.0
# Provisional threshold within Phase 3 synthetic eval range (0.35 - 0.40).
DEFAULT_RETRIEVAL_SIMILARITY_THRESHOLD = 0.35
# Phase 4.1 hybrid retrieval defaults (BM25+ lexical + weighted RRF fusion).
DEFAULT_RETRIEVAL_LEXICAL_MIN_BM25 = 1.5
DEFAULT_RETRIEVAL_LEXICAL_MIN_COVERAGE = 0.5
DEFAULT_RETRIEVAL_RRF_K = 60
DEFAULT_RETRIEVAL_DENSE_WEIGHT = 0.5
DEFAULT_RETRIEVAL_LEXICAL_WEIGHT = 0.5
DEFAULT_CHAT_TOP_K = 5
DEFAULT_CHAT_TOP_K_MAX = 8
DEFAULT_CHAT_MAX_QUESTION_CHARS = 1000
DEFAULT_CHAT_MAX_EXCERPT_CHARS = 900
DEFAULT_CHAT_MAX_CONTEXT_CHARS = 4500
DEFAULT_CHAT_MAX_OUTPUT_TOKENS = 512
# Study intelligence & persistent chat defaults (Backend Phase).
DEFAULT_CHAT_STUDY_MAX_CONTEXT_CHARS = 14000
DEFAULT_CHAT_STUDY_MAX_OUTPUT_TOKENS = 1400
DEFAULT_CHAT_HISTORY_CONTEXT_MESSAGES = 6
DEFAULT_CHAT_HISTORY_MAX_PAGE_SIZE = 100
DEFAULT_CHAT_MAX_MESSAGES_PER_CONVERSATION = 200
# Phase 5.5 enhanced recommendations defaults (bounded, in-process cache & rate limit).
DEFAULT_RECOMMEND_MAX_RESULTS = 5
DEFAULT_RECOMMEND_CACHE_TTL_SECONDS = 600
DEFAULT_RECOMMEND_CACHE_MAX_ENTRIES = 128
DEFAULT_RECOMMEND_RATE_LIMIT_REQUESTS = 20
DEFAULT_RECOMMEND_RATE_LIMIT_WINDOW_SECONDS = 60
DEFAULT_RECOMMEND_PROVIDER_TIMEOUT_SECONDS = 8.0


class ConfigError(ValueError):
    """Raised when required application configuration is missing or invalid."""


@dataclass(frozen=True)
class AppConfig:
    jwt_secret: str
    jwt_access_token_expires: timedelta
    google_client_id: str
    data_dir: Path
    db_path: Path
    cors_origins: tuple[str, ...]
    host: str
    port: int
    debug: bool
    trust_proxy_count: int
    gemini_api_key: str | None
    gemini_model: str
    gemini_timeout_seconds: float
    retrieval_similarity_threshold: float
    retrieval_lexical_min_bm25: float
    retrieval_lexical_min_coverage: float
    retrieval_rrf_k: int
    retrieval_dense_weight: float
    retrieval_lexical_weight: float
    chat_top_k_default: int
    chat_top_k_max: int
    chat_max_question_chars: int
    chat_max_excerpt_chars: int
    chat_max_context_chars: int
    chat_max_output_tokens: int
    chat_study_max_context_chars: int
    chat_study_max_output_tokens: int
    chat_history_context_messages: int
    chat_history_max_page_size: int
    chat_max_messages_per_conversation: int
    youtube_api_key: str | None
    tavily_api_key: str | None
    recommend_max_results: int
    recommend_cache_ttl_seconds: int
    recommend_cache_max_entries: int
    recommend_rate_limit_requests: int
    recommend_rate_limit_window_seconds: int
    recommend_provider_timeout_seconds: float


def _optional_str(env: Mapping[str, str], name: str) -> str | None:
    raw = env.get(name)
    if raw is None:
        return None
    val = raw.strip()
    return val if val else None


def _parse_bool(raw: str | None, default: bool = False) -> bool:
    if raw is None:
        return default
    val = raw.strip().lower()
    if val in ("1", "true", "yes"):
        return True
    if val in ("0", "false", "no", ""):
        return False
    raise ConfigError("FLASK_DEBUG must be a boolean value (true/false/1/0).")


def _parse_cors_origins(raw: str | None) -> tuple[str, ...]:
    if raw is None or not raw.strip():
        return DEFAULT_CORS_ORIGINS
    origins = tuple(item.strip().rstrip("/") for item in raw.split(",") if item.strip())
    if not origins:
        raise ConfigError("CORS_ORIGINS must contain at least one explicit origin.")
    if any(origin == "*" for origin in origins):
        raise ConfigError("CORS_ORIGINS must not contain a wildcard '*'.")
    return origins


def _parse_positive_int(raw: str | None, default: int, name: str) -> int:
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ConfigError(f"{name} must be a positive integer.") from exc
    if value <= 0:
        raise ConfigError(f"{name} must be a positive integer.")
    return value


def _parse_float_range(
    raw: str | None,
    default: float,
    name: str,
    min_value: float,
    max_value: float,
    *,
    strict_min: bool = False,
) -> float:
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw.strip())
    except ValueError as exc:
        raise ConfigError(f"{name} must be a valid number.") from exc
    if (value <= min_value if strict_min else value < min_value) or value > max_value:
        cmp_op = ">" if strict_min else ">="
        raise ConfigError(f"{name} must satisfy {cmp_op} {min_value} and <= {max_value}.")
    return value


def load_config(
    env: Mapping[str, str] | None = None,
    load_dotenv_file: bool = True,
) -> AppConfig:
    """Load and validate application config without ever printing secret values."""
    if env is None:
        if load_dotenv_file:
            load_dotenv(BACKEND_DIR / ".env", override=False)
        source: Mapping[str, str] = os.environ
    else:
        source = env

    jwt_secret_raw = source.get("JWT_SECRET")
    if jwt_secret_raw is None or not jwt_secret_raw.strip():
        raise ConfigError("JWT_SECRET is required and must not be empty or whitespace.")
    if len(jwt_secret_raw.strip()) < MIN_JWT_SECRET_LENGTH:
        raise ConfigError(
            f"JWT_SECRET must be at least {MIN_JWT_SECRET_LENGTH} characters long."
        )
    jwt_secret = jwt_secret_raw.strip()

    google_client_id = _optional_str(source, "GOOGLE_CLIENT_ID")
    if not google_client_id:
        raise ConfigError("GOOGLE_CLIENT_ID is required and must not be empty.")

    jwt_expires_seconds = _parse_positive_int(
        source.get("JWT_ACCESS_TOKEN_EXPIRES_SECONDS"),
        DEFAULT_JWT_EXPIRES_SECONDS,
        "JWT_ACCESS_TOKEN_EXPIRES_SECONDS",
    )

    raw_data_dir = _optional_str(source, "DATA_DIR")
    if raw_data_dir:
        candidate = Path(raw_data_dir)
        data_dir = candidate.resolve() if candidate.is_absolute() else (BACKEND_DIR / candidate).resolve()
    else:
        data_dir = (BACKEND_DIR / "data").resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "users.db"

    cors_origins = _parse_cors_origins(source.get("CORS_ORIGINS"))
    host = _optional_str(source, "HOST") or DEFAULT_HOST
    port = _parse_positive_int(source.get("PORT"), DEFAULT_PORT, "PORT")
    debug = _parse_bool(source.get("FLASK_DEBUG"), default=False)
    trust_proxy_raw = source.get("TRUST_PROXY_COUNT")
    if trust_proxy_raw is None or not trust_proxy_raw.strip():
        trust_proxy_count = DEFAULT_TRUST_PROXY_COUNT
    else:
        try:
            trust_proxy_count = int(trust_proxy_raw.strip())
        except ValueError as exc:
            raise ConfigError("TRUST_PROXY_COUNT must be a non-negative integer.") from exc
        if trust_proxy_count < 0 or trust_proxy_count > 5:
            raise ConfigError("TRUST_PROXY_COUNT must be between 0 and 5.")

    gemini_model = _optional_str(source, "GEMINI_MODEL") or DEFAULT_GEMINI_MODEL
    gemini_timeout_seconds = _parse_float_range(
        source.get("GEMINI_TIMEOUT_SECONDS"),
        DEFAULT_GEMINI_TIMEOUT_SECONDS,
        "GEMINI_TIMEOUT_SECONDS",
        min_value=0.0,
        max_value=MAX_GEMINI_TIMEOUT_SECONDS,
        strict_min=True,
    )
    retrieval_threshold = _parse_float_range(
        source.get("RETRIEVAL_SIMILARITY_THRESHOLD"),
        DEFAULT_RETRIEVAL_SIMILARITY_THRESHOLD,
        "RETRIEVAL_SIMILARITY_THRESHOLD",
        min_value=0.0,
        max_value=1.0,
        strict_min=False,
    )
    retrieval_lexical_min_bm25 = _parse_float_range(
        source.get("RETRIEVAL_LEXICAL_MIN_BM25"),
        DEFAULT_RETRIEVAL_LEXICAL_MIN_BM25,
        "RETRIEVAL_LEXICAL_MIN_BM25",
        min_value=0.0,
        max_value=100.0,
        strict_min=False,
    )
    retrieval_lexical_min_coverage = _parse_float_range(
        source.get("RETRIEVAL_LEXICAL_MIN_COVERAGE"),
        DEFAULT_RETRIEVAL_LEXICAL_MIN_COVERAGE,
        "RETRIEVAL_LEXICAL_MIN_COVERAGE",
        min_value=0.0,
        max_value=1.0,
        strict_min=False,
    )
    retrieval_rrf_k = _parse_positive_int(
        source.get("RETRIEVAL_RRF_K"),
        DEFAULT_RETRIEVAL_RRF_K,
        "RETRIEVAL_RRF_K",
    )
    retrieval_dense_weight = _parse_float_range(
        source.get("RETRIEVAL_DENSE_WEIGHT"),
        DEFAULT_RETRIEVAL_DENSE_WEIGHT,
        "RETRIEVAL_DENSE_WEIGHT",
        min_value=0.0,
        max_value=10.0,
        strict_min=False,
    )
    retrieval_lexical_weight = _parse_float_range(
        source.get("RETRIEVAL_LEXICAL_WEIGHT"),
        DEFAULT_RETRIEVAL_LEXICAL_WEIGHT,
        "RETRIEVAL_LEXICAL_WEIGHT",
        min_value=0.0,
        max_value=10.0,
        strict_min=False,
    )
    if retrieval_dense_weight == 0.0 and retrieval_lexical_weight == 0.0:
        raise ConfigError("At least one of RETRIEVAL_DENSE_WEIGHT or RETRIEVAL_LEXICAL_WEIGHT must be > 0.")
    chat_top_k_max = _parse_positive_int(
        source.get("CHAT_TOP_K_MAX"),
        DEFAULT_CHAT_TOP_K_MAX,
        "CHAT_TOP_K_MAX",
    )
    chat_top_k_default = _parse_positive_int(
        source.get("CHAT_TOP_K_DEFAULT"),
        min(DEFAULT_CHAT_TOP_K, chat_top_k_max),
        "CHAT_TOP_K_DEFAULT",
    )
    if chat_top_k_default > chat_top_k_max:
        raise ConfigError("CHAT_TOP_K_DEFAULT must not exceed CHAT_TOP_K_MAX.")

    chat_max_question_chars = _parse_positive_int(
        source.get("CHAT_MAX_QUESTION_CHARS"),
        DEFAULT_CHAT_MAX_QUESTION_CHARS,
        "CHAT_MAX_QUESTION_CHARS",
    )
    chat_max_excerpt_chars = _parse_positive_int(
        source.get("CHAT_MAX_EXCERPT_CHARS"),
        DEFAULT_CHAT_MAX_EXCERPT_CHARS,
        "CHAT_MAX_EXCERPT_CHARS",
    )
    chat_max_context_chars = _parse_positive_int(
        source.get("CHAT_MAX_CONTEXT_CHARS"),
        DEFAULT_CHAT_MAX_CONTEXT_CHARS,
        "CHAT_MAX_CONTEXT_CHARS",
    )
    chat_max_output_tokens = _parse_positive_int(
        source.get("CHAT_MAX_OUTPUT_TOKENS"),
        DEFAULT_CHAT_MAX_OUTPUT_TOKENS,
        "CHAT_MAX_OUTPUT_TOKENS",
    )
    chat_study_max_context_chars = _parse_positive_int(
        source.get("CHAT_STUDY_MAX_CONTEXT_CHARS"),
        DEFAULT_CHAT_STUDY_MAX_CONTEXT_CHARS,
        "CHAT_STUDY_MAX_CONTEXT_CHARS",
    )
    chat_study_max_output_tokens = _parse_positive_int(
        source.get("CHAT_STUDY_MAX_OUTPUT_TOKENS"),
        DEFAULT_CHAT_STUDY_MAX_OUTPUT_TOKENS,
        "CHAT_STUDY_MAX_OUTPUT_TOKENS",
    )
    chat_history_context_messages = _parse_positive_int(
        source.get("CHAT_HISTORY_CONTEXT_MESSAGES"),
        DEFAULT_CHAT_HISTORY_CONTEXT_MESSAGES,
        "CHAT_HISTORY_CONTEXT_MESSAGES",
    )
    chat_history_max_page_size = _parse_positive_int(
        source.get("CHAT_HISTORY_MAX_PAGE_SIZE"),
        DEFAULT_CHAT_HISTORY_MAX_PAGE_SIZE,
        "CHAT_HISTORY_MAX_PAGE_SIZE",
    )
    chat_max_messages_per_conversation = _parse_positive_int(
        source.get("CHAT_MAX_MESSAGES_PER_CONVERSATION"),
        DEFAULT_CHAT_MAX_MESSAGES_PER_CONVERSATION,
        "CHAT_MAX_MESSAGES_PER_CONVERSATION",
    )

    recommend_max_results = _parse_positive_int(
        source.get("RECOMMEND_MAX_RESULTS_PER_PROVIDER"),
        DEFAULT_RECOMMEND_MAX_RESULTS,
        "RECOMMEND_MAX_RESULTS_PER_PROVIDER",
    )
    if recommend_max_results > 10:
        raise ConfigError("RECOMMEND_MAX_RESULTS_PER_PROVIDER must be between 1 and 10.")

    recommend_cache_ttl_raw = source.get("RECOMMEND_CACHE_TTL_SECONDS")
    if recommend_cache_ttl_raw is None or not recommend_cache_ttl_raw.strip():
        recommend_cache_ttl_seconds = DEFAULT_RECOMMEND_CACHE_TTL_SECONDS
    else:
        try:
            recommend_cache_ttl_seconds = int(recommend_cache_ttl_raw.strip())
        except ValueError as exc:
            raise ConfigError("RECOMMEND_CACHE_TTL_SECONDS must be a non-negative integer.") from exc
        if recommend_cache_ttl_seconds < 0 or recommend_cache_ttl_seconds > 86400:
            raise ConfigError("RECOMMEND_CACHE_TTL_SECONDS must be between 0 and 86400.")

    recommend_cache_max_entries = _parse_positive_int(
        source.get("RECOMMEND_CACHE_MAX_ENTRIES"),
        DEFAULT_RECOMMEND_CACHE_MAX_ENTRIES,
        "RECOMMEND_CACHE_MAX_ENTRIES",
    )
    if recommend_cache_max_entries > 1024:
        raise ConfigError("RECOMMEND_CACHE_MAX_ENTRIES must be between 1 and 1024.")

    recommend_rate_limit_requests = _parse_positive_int(
        source.get("RECOMMEND_RATE_LIMIT_REQUESTS"),
        DEFAULT_RECOMMEND_RATE_LIMIT_REQUESTS,
        "RECOMMEND_RATE_LIMIT_REQUESTS",
    )
    recommend_rate_limit_window_seconds = _parse_positive_int(
        source.get("RECOMMEND_RATE_LIMIT_WINDOW_SECONDS"),
        DEFAULT_RECOMMEND_RATE_LIMIT_WINDOW_SECONDS,
        "RECOMMEND_RATE_LIMIT_WINDOW_SECONDS",
    )
    recommend_provider_timeout_seconds = _parse_float_range(
        source.get("RECOMMEND_PROVIDER_TIMEOUT_SECONDS"),
        DEFAULT_RECOMMEND_PROVIDER_TIMEOUT_SECONDS,
        "RECOMMEND_PROVIDER_TIMEOUT_SECONDS",
        min_value=0.0,
        max_value=30.0,
        strict_min=True,
    )

    return AppConfig(
        jwt_secret=jwt_secret,
        jwt_access_token_expires=timedelta(seconds=jwt_expires_seconds),
        google_client_id=google_client_id,
        data_dir=data_dir,
        db_path=db_path,
        cors_origins=cors_origins,
        host=host,
        port=port,
        debug=debug,
        trust_proxy_count=trust_proxy_count,
        gemini_api_key=_optional_str(source, "GEMINI_API_KEY"),
        gemini_model=gemini_model,
        gemini_timeout_seconds=gemini_timeout_seconds,
        retrieval_similarity_threshold=retrieval_threshold,
        retrieval_lexical_min_bm25=retrieval_lexical_min_bm25,
        retrieval_lexical_min_coverage=retrieval_lexical_min_coverage,
        retrieval_rrf_k=retrieval_rrf_k,
        retrieval_dense_weight=retrieval_dense_weight,
        retrieval_lexical_weight=retrieval_lexical_weight,
        chat_top_k_default=chat_top_k_default,
        chat_top_k_max=chat_top_k_max,
        chat_max_question_chars=chat_max_question_chars,
        chat_max_excerpt_chars=chat_max_excerpt_chars,
        chat_max_context_chars=chat_max_context_chars,
        chat_max_output_tokens=chat_max_output_tokens,
        chat_study_max_context_chars=chat_study_max_context_chars,
        chat_study_max_output_tokens=chat_study_max_output_tokens,
        chat_history_context_messages=chat_history_context_messages,
        chat_history_max_page_size=chat_history_max_page_size,
        chat_max_messages_per_conversation=chat_max_messages_per_conversation,
        youtube_api_key=_optional_str(source, "YOUTUBE_API_KEY"),
        tavily_api_key=_optional_str(source, "TAVILY_API_KEY"),
        recommend_max_results=recommend_max_results,
        recommend_cache_ttl_seconds=recommend_cache_ttl_seconds,
        recommend_cache_max_entries=recommend_cache_max_entries,
        recommend_rate_limit_requests=recommend_rate_limit_requests,
        recommend_rate_limit_window_seconds=recommend_rate_limit_window_seconds,
        recommend_provider_timeout_seconds=recommend_provider_timeout_seconds,
    )
