import logging
from typing import Any, Callable

from google.auth.transport import requests as google_requests
from google.oauth2 import id_token

logger = logging.getLogger(__name__)

VALID_GOOGLE_ISSUERS = frozenset({"accounts.google.com", "https://accounts.google.com"})
GOOGLE_CLOCK_SKEW_SECONDS = 10


class GoogleAuthError(Exception):
    """Safe, structured error for Google ID-token verification failures."""

    def __init__(self, code: str, message: str, status_code: int = 401):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _clean_optional_claim(claims: dict[str, Any], key: str) -> str | None:
    value = claims.get(key)
    if isinstance(value, str):
        stripped = value.strip()
        return stripped if stripped else None
    return None


def _sanitize_diag_message(message: str, token: str, client_id: str) -> str:
    safe = message
    if token:
        safe = safe.replace(token, "<REDACTED_TOKEN>")
    if client_id:
        safe = safe.replace(client_id, "<GOOGLE_CLIENT_ID>")
    return safe


def verify_google_id_token(
    credential: Any,
    client_id: str,
    verifier: Callable[..., dict[str, Any]] | None = None,
    request_factory: Callable[[], Any] | None = None,
) -> dict[str, str | None]:
    """Verify a Google ID token server-side using google-auth and return safe claims.

    Uses google.oauth2.id_token.verify_oauth2_token dynamically so tests can
    monkeypatch the official verification boundary cleanly without network calls.
    """
    if not client_id or not client_id.strip():
        raise GoogleAuthError(
            code="GOOGLE_AUTH_NOT_CONFIGURED",
            message="Google authentication is not configured on the server.",
            status_code=500,
        )

    if not isinstance(credential, str) or not credential.strip():
        raise GoogleAuthError(
            code="MISSING_CREDENTIAL",
            message="A valid Google ID token credential is required.",
            status_code=400,
        )

    token = credential.strip()
    verify_fn = verifier if verifier is not None else id_token.verify_oauth2_token
    req_factory = request_factory if request_factory is not None else google_requests.Request

    try:
        claims = verify_fn(
            token,
            req_factory(),
            audience=client_id.strip(),
            clock_skew_in_seconds=GOOGLE_CLOCK_SKEW_SECONDS,
        )
    except Exception as exc:
        logger.warning(
            "Google ID token verification failed: %s: %s",
            type(exc).__name__,
            _sanitize_diag_message(str(exc), token, client_id.strip()),
        )
        raise GoogleAuthError(
            code="INVALID_GOOGLE_TOKEN",
            message="Google ID token verification failed.",
            status_code=401,
        ) from None

    if not isinstance(claims, dict):
        logger.warning("Google ID token verification failed: claim payload is not a dict")
        raise GoogleAuthError(
            code="INVALID_GOOGLE_TOKEN",
            message="Google ID token verification failed.",
            status_code=401,
        )

    issuer = claims.get("iss")
    if issuer not in VALID_GOOGLE_ISSUERS:
        logger.warning("Google ID token claim check failed: issuer")
        raise GoogleAuthError(
            code="INVALID_GOOGLE_TOKEN",
            message="Google ID token verification failed.",
            status_code=401,
        )

    if claims.get("email_verified") is not True:
        logger.warning("Google ID token claim check failed: email_verified")
        raise GoogleAuthError(
            code="EMAIL_NOT_VERIFIED",
            message="Google account email must be verified.",
            status_code=401,
        )

    sub = _clean_optional_claim(claims, "sub")
    if not sub:
        logger.warning("Google ID token claim check failed: sub")
        raise GoogleAuthError(
            code="INVALID_GOOGLE_TOKEN",
            message="Google ID token is missing a valid subject identifier.",
            status_code=401,
        )

    email = _clean_optional_claim(claims, "email")
    if not email:
        logger.warning("Google ID token claim check failed: email")
        raise GoogleAuthError(
            code="INVALID_GOOGLE_TOKEN",
            message="Google ID token is missing a valid email address.",
            status_code=401,
        )

    return {
        "google_sub": sub,
        "email": email,
        "name": _clean_optional_claim(claims, "name"),
        "picture": _clean_optional_claim(claims, "picture"),
    }
