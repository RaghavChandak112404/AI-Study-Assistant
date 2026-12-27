import logging
from typing import Any

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

logger = logging.getLogger(__name__)


class GeminiClientError(Exception):
    """Safe, structured error for Gemini generation failures."""

    def __init__(self, code: str, message: str, status_code: int) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _is_timeout_error(exc: Exception) -> bool:
    name = type(exc).__name__.lower()
    if isinstance(exc, TimeoutError) or "timeout" in name or "deadline" in name:
        return True
    code = getattr(exc, "code", None)
    return code in (408, 504)


def _is_rate_limit_error(exc: Exception) -> bool:
    code = getattr(exc, "code", None)
    if code == 429:
        return True
    status = getattr(exc, "status", None)
    if isinstance(status, str) and "RESOURCE_EXHAUSTED" in status.upper():
        return True
    return False


class GeminiClient:
    """Thin google-genai wrapper with bounded timeout, no hidden retries, and safe error mapping."""

    def __init__(
        self,
        api_key: str | None,
        model: str,
        timeout_seconds: float,
        max_output_tokens: int = 512,
        client_factory=None,
    ) -> None:
        self._api_key = api_key.strip() if isinstance(api_key, str) and api_key.strip() else None
        self.model = model
        self.timeout_seconds = float(timeout_seconds)
        self.max_output_tokens = int(max_output_tokens)
        self._client_factory = client_factory
        self._client = None

    def _ensure_client(self):
        if not self._api_key:
            raise GeminiClientError(
                code="GEMINI_NOT_CONFIGURED",
                message="AI service is not configured on the server.",
                status_code=503,
            )
        if self._client is None:
            timeout_ms = max(int(self.timeout_seconds * 1000), 1000)
            http_options = types.HttpOptions(
                timeout=timeout_ms,
                retry_options=types.HttpRetryOptions(attempts=1),
            )
            if self._client_factory is not None:
                self._client = self._client_factory(
                    api_key=self._api_key,
                    http_options=http_options,
                )
            else:
                self._client = genai.Client(
                    api_key=self._api_key,
                    http_options=http_options,
                )
        return self._client

    def generate_grounded_answer(
        self,
        system_instruction: str,
        user_content: str,
        *,
        max_output_tokens: int | None = None,
        temperature: float | None = None,
    ) -> str:
        """Generate a bounded text response using separate system instruction and user content."""
        client = self._ensure_client()
        token_limit = self.max_output_tokens if max_output_tokens is None else int(max_output_tokens)
        cfg = types.GenerateContentConfig(
            system_instruction=system_instruction,
            max_output_tokens=token_limit,
            temperature=0.1 if temperature is None else float(temperature),
        )

        try:
            response = client.models.generate_content(
                model=self.model,
                contents=user_content,
                config=cfg,
            )
        except Exception as exc:
            # Log only safe operational metadata (never API keys, prompts, or raw payloads).
            err_code = getattr(exc, "code", None)
            logger.warning(
                "Gemini generation failed: model=%s error_class=%s status_code=%s",
                self.model,
                type(exc).__name__,
                err_code if isinstance(err_code, int) else "n/a",
            )
            if _is_timeout_error(exc):
                raise GeminiClientError(
                    code="GEMINI_TIMEOUT",
                    message="The AI service timed out. Please try again.",
                    status_code=504,
                ) from None
            if _is_rate_limit_error(exc):
                raise GeminiClientError(
                    code="GEMINI_RATE_LIMITED",
                    message="The AI service is temporarily rate-limited. Please try again shortly.",
                    status_code=429,
                ) from None
            if isinstance(exc, (genai_errors.APIError, Exception)):
                raise GeminiClientError(
                    code="GEMINI_PROVIDER_ERROR",
                    message="The AI service failed to generate a response.",
                    status_code=502,
                ) from None

        if response is None:
            raise GeminiClientError(
                code="GEMINI_INVALID_RESPONSE",
                message="The AI service returned a malformed response.",
                status_code=502,
            )

        try:
            text: Any = response.text
        except Exception:
            raise GeminiClientError(
                code="GEMINI_INVALID_RESPONSE",
                message="The AI service returned a malformed response.",
                status_code=502,
            ) from None

        if text is None:
            raise GeminiClientError(
                code="GEMINI_EMPTY_RESPONSE",
                message="The AI service returned an empty response.",
                status_code=502,
            )
        if not isinstance(text, str):
            raise GeminiClientError(
                code="GEMINI_INVALID_RESPONSE",
                message="The AI service returned a malformed response.",
                status_code=502,
            )

        cleaned = text.strip()
        if not cleaned:
            raise GeminiClientError(
                code="GEMINI_EMPTY_RESPONSE",
                message="The AI service returned an empty response.",
                status_code=502,
            )
        return cleaned
