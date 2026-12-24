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
MIN_JWT_SECRET_LENGTH = 32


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
    gemini_api_key: str | None
    youtube_api_key: str | None
    google_cse_key: str | None
    google_cse_cx: str | None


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
        gemini_api_key=_optional_str(source, "GEMINI_API_KEY"),
        youtube_api_key=_optional_str(source, "YOUTUBE_API_KEY"),
        google_cse_key=_optional_str(source, "GOOGLE_CSE_KEY"),
        google_cse_cx=_optional_str(source, "GOOGLE_CSE_CX"),
    )
