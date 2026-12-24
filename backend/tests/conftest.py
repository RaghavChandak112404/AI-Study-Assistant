from pathlib import Path
import sys

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app

TEST_JWT_SECRET = "test-only-jwt-secret-key-with-at-least-32-chars"
TEST_GOOGLE_CLIENT_ID = "test-client-id.apps.googleusercontent.com"


@pytest.fixture
def test_env(tmp_path: Path) -> dict[str, str]:
    return {
        "JWT_SECRET": TEST_JWT_SECRET,
        "JWT_ACCESS_TOKEN_EXPIRES_SECONDS": "3600",
        "GOOGLE_CLIENT_ID": TEST_GOOGLE_CLIENT_ID,
        "DATA_DIR": str(tmp_path / "data"),
        "CORS_ORIGINS": "http://localhost:5173,http://127.0.0.1:5173",
    }


@pytest.fixture
def app(test_env: dict[str, str]):
    return create_app(
        env=test_env,
        load_dotenv_file=False,
        overrides={"AUTO_INDEX_ON_UPLOAD": False},
    )


@pytest.fixture
def client(app):
    return app.test_client()


def make_verified_claims(
    sub: str = "google-sub-123",
    email: str = "student@example.test",
    name: str | None = "Test Student",
    picture: str | None = "https://example.test/avatar.png",
    email_verified=True,
    iss: str = "https://accounts.google.com",
) -> dict:
    claims = {
        "iss": iss,
        "sub": sub,
        "email": email,
        "email_verified": email_verified,
    }
    if name is not None:
        claims["name"] = name
    if picture is not None:
        claims["picture"] = picture
    return claims
