"""Offline Phase 5 MVP regression tests (mocked Gemini & fake embedder — not live E2E proof)."""

from datetime import timedelta
import io

from flask_jwt_extended import create_access_token
import pymupdf

from db import upsert_google_user
from gemini_client import GeminiClientError
from retrieval.chunker import ChunkConfig
from retrieval.embedder import FakeDeterministicEmbedder


def _make_pdf_bytes(pages: list[str]) -> bytes:
    doc = pymupdf.open()
    try:
        for text in pages:
            page = doc.new_page()
            if text:
                page.insert_textbox(pymupdf.Rect(54, 54, 558, 738), text, fontsize=10.5)
        return doc.tobytes()
    finally:
        doc.close()


def _create_user_and_token(app, sub: str, email: str, expires_delta=None) -> str:
    with app.app_context():
        upsert_google_user(google_sub=sub, email=email, name=f"User {sub}")
        return create_access_token(identity=sub, expires_delta=expires_delta)


def test_expired_jwt_rejected_with_token_expired_across_mvp_routes(app, client):
    expired = _create_user_and_token(
        app,
        "sub-p5-exp",
        "exp@example.test",
        expires_delta=timedelta(seconds=-5),
    )
    headers = {"Authorization": f"Bearer {expired}"}

    checks = [
        ("GET", "/me", None),
        ("GET", "/documents", None),
        ("GET", "/documents/00000000-0000-0000-0000-000000000000", None),
        ("DELETE", "/documents/00000000-0000-0000-0000-000000000000", None),
        ("POST", "/documents/00000000-0000-0000-0000-000000000000/chat", {"question": "hi"}),
    ]
    for method, url, payload in checks:
        resp = client.open(url, method=method, json=payload, headers=headers)
        assert resp.status_code == 401, f"Expected 401 on {method} {url}, got {resp.status_code}"
        err = resp.get_json()["error"]
        assert err["code"] == "TOKEN_EXPIRED"


def test_deprecated_endpoints_return_410_with_current_guidance(app, client):
    token = _create_user_and_token(app, "sub-p5-dep", "dep@example.test")
    headers = {"Authorization": f"Bearer {token}"}

    r_up = client.post("/upload_pdf", headers=headers)
    assert r_up.status_code == 410
    assert r_up.get_json()["error"]["code"] == "deprecated_endpoint"
    assert "/documents" in r_up.get_json()["error"]["message"]

    r_ask = client.post("/ask", json={"question": "test"}, headers=headers)
    assert r_ask.status_code == 410
    assert r_ask.get_json()["error"]["code"] == "deprecated_endpoint"
    assert "/documents/<document_id>/chat" in r_ask.get_json()["error"]["message"]


def test_full_mvp_lifecycle_mocked_distinguishes_abstention_vs_technical_error(app, client):
    class _ToggleGemini:
        def __init__(self):
            self.mode = "grounded"

        def generate_grounded_answer(self, system_instruction: str, user_content: str) -> str:
            if self.mode == "timeout":
                raise GeminiClientError("GEMINI_TIMEOUT", "The AI service timed out.", 504)
            if self.mode == "abstain":
                return "ABSTAIN"
            return "The study notes define FAISS as a vector similarity library [C1]."

    gem = _ToggleGemini()
    app.config["EMBEDDER"] = FakeDeterministicEmbedder(dimension=32)
    app.config["CHUNK_CONFIG"] = ChunkConfig(chunk_size_chars=400, chunk_overlap_chars=40)
    app.config["GEMINI_CLIENT"] = gem
    app.config["RETRIEVAL_SIMILARITY_THRESHOLD"] = 0.999

    tok_a = _create_user_and_token(app, "sub-p5-a", "a@example.test")
    tok_b = _create_user_and_token(app, "sub-p5-b", "b@example.test")
    hdr_a = {"Authorization": f"Bearer {tok_a}"}
    hdr_b = {"Authorization": f"Bearer {tok_b}"}

    pdf = _make_pdf_bytes([
        "FAISS is a library for efficient vector similarity search.",
        "SQLite stores structured metadata and owner-scoped document pages.",
        "React and Vite render the frontend library and chat workspace.",
    ])

    # 1. Upload -> 201 ready & indexed
    r_up = client.post(
        "/documents",
        data={"file": (io.BytesIO(pdf), "study_notes.pdf")},
        content_type="multipart/form-data",
        headers=hdr_a,
    )
    assert r_up.status_code == 201
    up_data = r_up.get_json()["data"]
    assert up_data["duplicate"] is False
    doc_id = up_data["document"]["id"]
    assert up_data["document"]["status"] == "ready"
    assert up_data["document"]["index_status"] == "ready"
    assert up_data["document"]["chunk_count"] >= 1

    # 2. Duplicate upload -> 200 duplicate: true
    r_dup = client.post(
        "/documents",
        data={"file": (io.BytesIO(pdf), "study_notes.pdf")},
        content_type="multipart/form-data",
        headers=hdr_a,
    )
    assert r_dup.status_code == 200
    assert r_dup.get_json()["data"]["duplicate"] is True
    assert r_dup.get_json()["data"]["document"]["id"] == doc_id

    # 3. Owner isolation: user B cannot see, delete, or chat with user A's document
    assert client.get("/documents", headers=hdr_b).get_json()["data"]["documents"] == []
    assert client.get(f"/documents/{doc_id}", headers=hdr_b).status_code == 404
    assert client.delete(f"/documents/{doc_id}", headers=hdr_b).status_code == 404
    assert client.post(f"/documents/{doc_id}/chat", json={"question": "FAISS"}, headers=hdr_b).status_code == 404

    # 4. Grounded answer with server citation metadata
    r_chat = client.post(f"/documents/{doc_id}/chat", json={"question": "FAISS"}, headers=hdr_a)
    assert r_chat.status_code == 200
    chat_data = r_chat.get_json()["data"]
    assert chat_data["grounded"] is True
    assert chat_data["abstained"] is False
    assert chat_data["citations"][0]["filename"] == "study_notes.pdf"
    assert chat_data["citations"][0]["page_number"] == 1

    # 5. Unanswerable abstention -> HTTP 200, abstained: true, citations: []
    r_abs = client.post(
        f"/documents/{doc_id}/chat",
        json={"question": "What is my passport number?"},
        headers=hdr_a,
    )
    assert r_abs.status_code == 200
    abs_data = r_abs.get_json()["data"]
    assert abs_data["grounded"] is False
    assert abs_data["abstained"] is True
    assert abs_data["citations"] == []

    # 6. Technical error -> HTTP 504 GEMINI_TIMEOUT (distinct from HTTP 200 abstention)
    gem.mode = "timeout"
    r_err = client.post(f"/documents/{doc_id}/chat", json={"question": "FAISS"}, headers=hdr_a)
    assert r_err.status_code == 504
    assert r_err.get_json()["success"] is False
    assert r_err.get_json()["error"]["code"] == "GEMINI_TIMEOUT"

    # 7. Delete -> subsequent chat & delete return 404
    r_del = client.delete(f"/documents/{doc_id}", headers=hdr_a)
    assert r_del.status_code == 200
    assert r_del.get_json()["data"]["deleted"] is True
    assert client.post(f"/documents/{doc_id}/chat", json={"question": "FAISS"}, headers=hdr_a).status_code == 404
    assert client.delete(f"/documents/{doc_id}", headers=hdr_a).status_code == 404
