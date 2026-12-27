from datetime import timedelta
from pathlib import Path

import pytest

from config import ConfigError, load_config
from conftest import TEST_GOOGLE_CLIENT_ID, TEST_JWT_SECRET


def test_jwt_secret_validation(tmp_path: Path):
    base = {
        "GOOGLE_CLIENT_ID": TEST_GOOGLE_CLIENT_ID,
        "DATA_DIR": str(tmp_path / "data"),
    }

    for bad in [None, "", "   ", "too-short-secret"]:
        env = dict(base)
        if bad is not None:
            env["JWT_SECRET"] = bad
        with pytest.raises(ConfigError):
            load_config(env=env, load_dotenv_file=False)


def test_missing_google_client_id_fails(tmp_path: Path):
    env = {
        "JWT_SECRET": TEST_JWT_SECRET,
        "DATA_DIR": str(tmp_path / "data"),
    }
    with pytest.raises(ConfigError):
        load_config(env=env, load_dotenv_file=False)


def test_wildcard_cors_rejected(tmp_path: Path):
    env = {
        "JWT_SECRET": TEST_JWT_SECRET,
        "GOOGLE_CLIENT_ID": TEST_GOOGLE_CLIENT_ID,
        "DATA_DIR": str(tmp_path / "data"),
        "CORS_ORIGINS": "*",
    }
    with pytest.raises(ConfigError):
        load_config(env=env, load_dotenv_file=False)


def test_defaults_and_explicit_jwt_expiry(tmp_path: Path):
    env = {
        "JWT_SECRET": TEST_JWT_SECRET,
        "GOOGLE_CLIENT_ID": TEST_GOOGLE_CLIENT_ID,
        "DATA_DIR": str(tmp_path / "isolated"),
    }
    cfg = load_config(env=env, load_dotenv_file=False)
    assert cfg.jwt_access_token_expires == timedelta(seconds=3600)
    assert cfg.debug is False
    assert cfg.host == "127.0.0.1"
    assert cfg.port == 5000
    assert cfg.cors_origins == ("http://localhost:5173", "http://127.0.0.1:5173")
    assert cfg.data_dir == (tmp_path / "isolated").resolve()
    assert cfg.db_path == cfg.data_dir / "users.db"
    assert cfg.data_dir.is_dir()


def test_cors_allowed_and_disallowed_origins(client):
    for origin in ("http://localhost:5173", "http://127.0.0.1:5173"):
        resp = client.options(
            "/auth/google",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type",
            },
        )
        assert resp.headers.get("Access-Control-Allow-Origin") == origin
        assert resp.headers.get("Access-Control-Allow-Origin") != "*"
        assert resp.headers.get("Access-Control-Allow-Credentials") is None

    evil = client.options(
        "/auth/google",
        headers={
            "Origin": "http://evil.example.com",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert evil.headers.get("Access-Control-Allow-Origin") is None


def test_db_isolation_does_not_use_real_backend_data(app, tmp_path: Path):
    db_path = Path(app.config["DB_PATH"]).resolve()
    assert str(tmp_path.resolve()) in str(db_path)
    assert "backend\\data\\users.db" not in str(db_path).lower()
    assert "backend/data/users.db" not in str(db_path).lower()


def test_health_endpoint_ok_and_secret_free(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body == {"status": "ok"}


def test_trust_proxy_count_validation(tmp_path: Path):
    base = {
        "JWT_SECRET": TEST_JWT_SECRET,
        "GOOGLE_CLIENT_ID": TEST_GOOGLE_CLIENT_ID,
        "DATA_DIR": str(tmp_path / "data"),
    }
    cfg = load_config(env={**base, "TRUST_PROXY_COUNT": "1"}, load_dotenv_file=False)
    assert cfg.trust_proxy_count == 1
    assert cfg.debug is False

    for bad in ("-1", "abc", "9"):
        with pytest.raises(ConfigError):
            load_config(env={**base, "TRUST_PROXY_COUNT": bad}, load_dotenv_file=False)


def test_cors_multiple_https_origins_without_trailing_slash(tmp_path: Path):
    cfg = load_config(
        env={
            "JWT_SECRET": TEST_JWT_SECRET,
            "GOOGLE_CLIENT_ID": TEST_GOOGLE_CLIENT_ID,
            "DATA_DIR": str(tmp_path / "data"),
            "CORS_ORIGINS": "https://study.pages.dev/, https://preview.study.pages.dev",
        },
        load_dotenv_file=False,
    )
    assert cfg.cors_origins == ("https://study.pages.dev", "https://preview.study.pages.dev")
