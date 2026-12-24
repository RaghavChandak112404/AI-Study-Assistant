from datetime import timedelta
import sqlite3

from flask_jwt_extended import create_access_token
from google.oauth2 import id_token
import pytest

from conftest import TEST_GOOGLE_CLIENT_ID, make_verified_claims


def _query_users(app):
    conn = sqlite3.connect(app.config["DB_PATH"])
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT * FROM users ORDER BY google_sub").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def test_google_auth_success_and_verified_claims_only(app, client, monkeypatch):
    seen = {}

    def fake_verify(token, req, audience=None, clock_skew_in_seconds=0):
        seen["token"] = token
        seen["req"] = req
        seen["audience"] = audience
        seen["clock_skew_in_seconds"] = clock_skew_in_seconds
        return make_verified_claims(
            sub="sub-alpha",
            email="verified@example.test",
            name="Verified Name",
            picture="https://example.test/verified.png",
        )

    monkeypatch.setattr(id_token, "verify_oauth2_token", fake_verify)

    google_credential = "mock-google-id-token-abc"
    resp = client.post(
        "/auth/google",
        json={
            "credential": google_credential,
            "email": "spoofed@evil.test",
            "name": "Spoofed Name",
            "picture": "https://evil.test/fake.png",
            "sub": "spoofed-sub",
            "google_sub": "spoofed-sub",
        },
    )

    assert resp.status_code == 200
    body = resp.get_json()
    assert seen["token"] == google_credential
    assert seen["audience"] == TEST_GOOGLE_CLIENT_ID
    assert seen["clock_skew_in_seconds"] == 10
    assert seen["req"] is not None

    assert body["access_token"]
    assert body["access_token"] != google_credential
    assert body["token_type"] == "Bearer"
    assert body["expires_in"] == 3600
    assert body["user"] == {
        "google_sub": "sub-alpha",
        "email": "verified@example.test",
        "name": "Verified Name",
        "picture": "https://example.test/verified.png",
    }

    rows = _query_users(app)
    assert len(rows) == 1
    assert rows[0]["google_sub"] == "sub-alpha"
    assert rows[0]["email"] == "verified@example.test"
    assert rows[0]["name"] == "Verified Name"


def test_repeat_google_login_updates_user_without_duplicate(app, client, monkeypatch):
    calls = [
        make_verified_claims(
            sub="sub-repeat",
            email="first@example.test",
            name="First Name",
            picture="https://example.test/1.png",
        ),
        make_verified_claims(
            sub="sub-repeat",
            email="second@example.test",
            name="Updated Name",
            picture="https://example.test/2.png",
        ),
    ]

    monkeypatch.setattr(
        id_token,
        "verify_oauth2_token",
        lambda _token, _req, audience=None, clock_skew_in_seconds=0: calls.pop(0),
    )

    r1 = client.post("/auth/google", json={"credential": "tok-1"})
    r2 = client.post("/auth/google", json={"credential": "tok-2"})
    assert r1.status_code == 200
    assert r2.status_code == 200

    rows = _query_users(app)
    assert len(rows) == 1
    assert rows[0]["google_sub"] == "sub-repeat"
    assert rows[0]["email"] == "second@example.test"
    assert rows[0]["name"] == "Updated Name"
    assert rows[0]["picture"] == "https://example.test/2.png"


def test_identity_is_based_on_sub_not_email(app, client, monkeypatch):
    calls = [
        make_verified_claims(sub="sub-one", email="shared@example.test", name="User One"),
        make_verified_claims(sub="sub-two", email="shared@example.test", name="User Two"),
    ]
    monkeypatch.setattr(
        id_token,
        "verify_oauth2_token",
        lambda _token, _req, audience=None, clock_skew_in_seconds=0: calls.pop(0),
    )

    r1 = client.post("/auth/google", json={"credential": "tok-one"})
    r2 = client.post("/auth/google", json={"credential": "tok-two"})
    assert r1.status_code == 200
    assert r2.status_code == 200

    rows = _query_users(app)
    assert len(rows) == 2
    assert {r["google_sub"] for r in rows} == {"sub-one", "sub-two"}


@pytest.mark.parametrize(
    "exc_message",
    [
        "Invalid token signature secret-leak-check",
        "Token has wrong audience secret-leak-check",
        "Token expired secret-leak-check",
        "Malformed token secret-leak-check",
    ],
)
def test_invalid_google_token_exceptions_rejected_safely(app, client, monkeypatch, exc_message):
    def fake_verify(_token, _req, audience=None, clock_skew_in_seconds=0):
        raise ValueError(exc_message)

    monkeypatch.setattr(id_token, "verify_oauth2_token", fake_verify)

    resp = client.post("/auth/google", json={"credential": "raw-bad-token-xyz"})
    assert resp.status_code == 401
    body = resp.get_json()
    assert body["error"]["code"] == "INVALID_GOOGLE_TOKEN"
    assert "secret-leak-check" not in resp.get_data(as_text=True)
    assert "raw-bad-token-xyz" not in resp.get_data(as_text=True)
    assert _query_users(app) == []


@pytest.mark.parametrize(
    "claims,expected_code",
    [
        (make_verified_claims(iss="https://evil.example.com"), "INVALID_GOOGLE_TOKEN"),
        (make_verified_claims(sub=""), "INVALID_GOOGLE_TOKEN"),
        (make_verified_claims(email=""), "INVALID_GOOGLE_TOKEN"),
        (make_verified_claims(email_verified=False), "EMAIL_NOT_VERIFIED"),
        (make_verified_claims(email_verified="true"), "EMAIL_NOT_VERIFIED"),
    ],
)
def test_invalid_google_claims_rejected(app, client, monkeypatch, claims, expected_code):
    monkeypatch.setattr(
        id_token,
        "verify_oauth2_token",
        lambda _token, _req, audience=None, clock_skew_in_seconds=0: claims,
    )

    resp = client.post("/auth/google", json={"credential": "tok-claims"})
    assert resp.status_code == 401
    body = resp.get_json()
    assert body["error"]["code"] == expected_code
    assert _query_users(app) == []


@pytest.mark.parametrize("payload", [{}, {"credential": ""}, {"credential": "   "}, {"credential": 123}])
def test_missing_or_malformed_credential_rejected(app, client, payload):
    resp = client.post("/auth/google", json=payload)
    assert resp.status_code == 400
    assert resp.get_json()["error"]["code"] == "MISSING_CREDENTIAL"
    assert _query_users(app) == []


def test_protected_routes_require_valid_app_jwt(app, client, monkeypatch):
    monkeypatch.setattr(
        id_token,
        "verify_oauth2_token",
        lambda _token, _req, audience=None, clock_skew_in_seconds=0: make_verified_claims(sub="sub-jwt"),
    )

    # Missing JWT rejected on protected routes
    for method, path in [
        ("GET", "/me"),
        ("POST", "/upload_pdf"),
        ("POST", "/ask"),
        ("POST", "/recommend"),
    ]:
        r = client.open(path, method=method)
        assert r.status_code == 401
        assert r.get_json()["error"]["code"] == "MISSING_TOKEN"

    # Google ID token supplied directly as Bearer token is rejected
    fake_google_tok = "mock.google.id_token"
    r_google = client.get("/me", headers={"Authorization": f"Bearer {fake_google_tok}"})
    assert r_google.status_code == 401
    assert r_google.get_json()["error"]["code"] == "INVALID_TOKEN"

    # Valid Google login issues app JWT accepted by /me
    login_resp = client.post("/auth/google", json={"credential": fake_google_tok})
    assert login_resp.status_code == 200
    app_jwt = login_resp.get_json()["access_token"]
    r_ok = client.get("/me", headers={"Authorization": f"Bearer {app_jwt}"})
    assert r_ok.status_code == 200
    assert r_ok.get_json()["user"]["google_sub"] == "sub-jwt"

    # Expired app JWT is rejected
    with app.app_context():
        expired_jwt = create_access_token(
            identity="sub-jwt",
            expires_delta=timedelta(seconds=-10),
        )
    r_exp = client.get("/me", headers={"Authorization": f"Bearer {expired_jwt}"})
    assert r_exp.status_code == 401
    assert r_exp.get_json()["error"]["code"] == "TOKEN_EXPIRED"


def test_verification_failure_logging_redacts_token_and_client_id(app, client, monkeypatch, caplog):
    bad_token = "raw-bad-token-never-log"

    def fake_verify(_token, _req, audience=None, clock_skew_in_seconds=0):
        raise ValueError(f"Wrong audience for {bad_token} expected {TEST_GOOGLE_CLIENT_ID}")

    monkeypatch.setattr(id_token, "verify_oauth2_token", fake_verify)

    with caplog.at_level("WARNING", logger="auth_service"):
        resp = client.post("/auth/google", json={"credential": bad_token})

    assert resp.status_code == 401
    assert "Google ID token verification failed: ValueError:" in caplog.text
    assert bad_token not in caplog.text
    assert TEST_GOOGLE_CLIENT_ID not in caplog.text
    assert "<REDACTED_TOKEN>" in caplog.text
    assert "<GOOGLE_CLIENT_ID>" in caplog.text


def test_password_auth_removed_and_schema_has_no_password_column(app, client):
    assert client.post("/signup", json={"email": "a@b.c", "password": "secret"}).status_code == 404
    assert client.post("/login", json={"email": "a@b.c", "password": "secret"}).status_code == 404

    conn = sqlite3.connect(app.config["DB_PATH"])
    cols = conn.execute("PRAGMA table_info(users)").fetchall()
    conn.close()
    col_names = {c[1] for c in cols}
    pk_cols = {c[1] for c in cols if c[5] == 1}
    assert "password" not in col_names
    assert pk_cols == {"google_sub"}
    assert {"google_sub", "email", "name", "picture", "created_at", "updated_at"} <= col_names
