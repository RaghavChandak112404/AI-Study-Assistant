"""Offline Phase 5.5.1 tests for enhanced /recommend (mocked YouTube & Tavily — zero live calls)."""

import io
import logging
import time

from flask_jwt_extended import create_access_token
import pymupdf
import pytest
import requests

from config import ConfigError, load_config
from db import upsert_google_user
from recommend_service import (
    CURATED_STUDY_DOMAINS,
    MAX_OUTBOUND_QUERY_CHARS,
    MAX_OUTBOUND_QUERY_TERMS,
    RecommendationCache,
    UserRateLimiter,
    build_safe_outbound_query,
    extract_topics_from_pages,
    extract_topics_from_questions,
)
from retrieval.chunker import ChunkConfig
from retrieval.embedder import FakeDeterministicEmbedder


class _FakeResp:
    def __init__(self, status_code: int, payload, *, raise_json: bool = False):
        self.status_code = status_code
        self._payload = payload
        self._raise_json = raise_json

    def json(self):
        if self._raise_json:
            raise ValueError("invalid json")
        return self._payload


def _yt_payload(items):
    return {"items": items}


def _yt_item(
    vid: str,
    title: str,
    desc: str,
    channel: str = "Edu Channel",
    thumb: str = "https://i.ytimg.com/vi/abc/mqdefault.jpg",
):
    return {
        "id": {"videoId": vid},
        "snippet": {
            "title": title,
            "description": desc,
            "channelTitle": channel,
            "thumbnails": {"medium": {"url": thumb}},
        },
    }


def _tavily_item(url: str, title: str, content: str):
    return {"url": url, "title": title, "content": content}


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


def _create_user_and_token(app, sub: str, email: str = "u@example.test") -> str:
    with app.app_context():
        upsert_google_user(google_sub=sub, email=email, name=f"User {sub}")
        return create_access_token(identity=sub)


def _upload_doc(client, token: str, pages: list[str], filename: str = "study_notes.pdf") -> str:
    resp = client.post(
        "/documents",
        data={"file": (io.BytesIO(_make_pdf_bytes(pages)), filename)},
        content_type="multipart/form-data",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 201
    return resp.get_json()["data"]["document"]["id"]


def _configure_keys(app, *, yt="test-yt-key-secret", tavily="tvly-test-key-secret"):
    app.config["YOUTUBE_API_KEY"] = yt
    app.config["TAVILY_API_KEY"] = tavily
    app.config["RECOMMEND_CACHE"] = RecommendationCache(ttl_seconds=60, max_entries=16)
    app.config["RECOMMEND_RATE_LIMITER"] = UserRateLimiter(max_requests=20, window_seconds=60)


# ---------- Auth & Ownership ----------


def test_recommend_requires_jwt_even_for_manual_topic(app, client):
    _configure_keys(app)
    resp = client.post("/recommend", json={"manual_topic": "FAISS vector search"})
    assert resp.status_code == 401
    assert resp.get_json()["error"]["code"] == "MISSING_TOKEN"


def test_recommend_blocks_other_user_document_with_404(app, client):
    _configure_keys(app)
    app.config["EMBEDDER"] = FakeDeterministicEmbedder(dimension=32)
    app.config["CHUNK_CONFIG"] = ChunkConfig(400, 40)
    calls = []
    app.config["RECOMMEND_HTTP_GET"] = lambda *a, **k: calls.append(("get", a, k))
    app.config["RECOMMEND_HTTP_POST"] = lambda *a, **k: calls.append(("post", a, k))

    tok_a = _create_user_and_token(app, "sub-rec-a", "a@example.test")
    tok_b = _create_user_and_token(app, "sub-rec-b", "b@example.test")
    doc_a = _upload_doc(client, tok_a, ["PRIVATE SECRET CONTENT about Kubernetes clustering."], "a.pdf")

    r_other = client.post("/recommend", json={"document_id": doc_a}, headers={"Authorization": f"Bearer {tok_b}"})
    r_missing = client.post(
        "/recommend",
        json={"document_id": "11111111-1111-4111-8111-111111111111"},
        headers={"Authorization": f"Bearer {tok_b}"},
    )
    assert r_other.status_code == 404
    assert r_missing.status_code == 404
    assert r_other.get_json()["error"]["code"] == r_missing.get_json()["error"]["code"]
    assert calls == []


# ---------- Missing Keys & Single Provider ----------


def test_recommend_missing_both_keys_returns_not_configured(app, client):
    _configure_keys(app, yt=None, tavily=None)
    token = _create_user_and_token(app, "sub-rec-none")
    resp = client.post("/recommend", json={"manual_topic": "Flask REST API"}, headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["overall_status"] == "not_configured"
    assert data["providers"]["youtube"]["status"] == "not_configured"
    assert data["providers"]["web"]["status"] == "not_configured"
    assert data["youtube"] == []
    assert data["web"] == []


def test_recommend_single_provider_youtube_only_works(app, client):
    _configure_keys(app, yt="yt-only-secret", tavily="")
    token = _create_user_and_token(app, "sub-rec-yt")

    def _fake_get(url, params=None, timeout=None):
        assert "youtube" in url
        assert timeout == (3.0, 8.0)
        return _FakeResp(200, _yt_payload([_yt_item("abc123def45", "Flask Tutorial", "Learn Flask REST APIs step by step")]))

    app.config["RECOMMEND_HTTP_GET"] = _fake_get
    resp = client.post("/recommend", json={"manual_topic": "Flask"}, headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["overall_status"] == "partial"
    assert data["providers"]["youtube"]["status"] == "ok"
    assert data["providers"]["web"]["status"] == "not_configured"
    assert len(data["youtube"]) == 1
    assert data["youtube"][0]["url"] == "https://www.youtube.com/watch?v=abc123def45"
    assert "why_this" in data["youtube"][0]
    assert "weak area" not in data["youtube"][0]["why_this"].lower()


def test_recommend_single_provider_tavily_only_works(app, client):
    _configure_keys(app, yt="", tavily="tvly-only-secret")
    token = _create_user_and_token(app, "sub-rec-tavily")

    def _fake_post(url, headers=None, json=None, timeout=None):
        assert url == "https://api.tavily.com/search"
        assert headers["Authorization"] == "Bearer tvly-only-secret"
        assert json["search_depth"] == "basic"
        assert json["max_results"] == 5
        assert json["include_domains"] == list(CURATED_STUDY_DOMAINS)
        assert timeout == (3.0, 8.0)
        return _FakeResp(
            200,
            {"results": [_tavily_item("https://flask.palletsprojects.com/en/stable/", "Flask <b>Docs</b>", "Official Flask guide")]},
        )

    app.config["RECOMMEND_HTTP_POST"] = _fake_post
    resp = client.post("/recommend", json={"manual_topic": "Flask"}, headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["overall_status"] == "partial"
    assert data["providers"]["youtube"]["status"] == "not_configured"
    assert data["providers"]["web"]["status"] == "ok"
    assert data["web"][0]["title"] == "Flask Docs"  # HTML stripped safely


# ---------- Phase 5.5.1 Synthetic Recommender-Systems Phrase & Anti-Gaming Regression ----------


def test_recommender_systems_phrase_extraction_query_and_gaming_exclusion(app, client):
    _configure_keys(app)
    app.config["EMBEDDER"] = FakeDeterministicEmbedder(dimension=32)
    app.config["CHUNK_CONFIG"] = ChunkConfig(500, 50)

    captured_yt = []
    captured_tavily = []

    def _fake_get(url, params=None, timeout=None):
        captured_yt.append(params["q"])
        return _FakeResp(
            200,
            _yt_payload([
                # Irrelevant gaming titles sharing ONLY generic words ("attack", "target", "items", "rating")
                _yt_item("gamevid0001", "Epic Target Attack Items Gameplay", "Best movie rating attack tips for gamers"),
                _yt_item("gamevid0002", "User Profile Rating Attack Guide", "How to attack target items fast"),
                # Genuine relevant academic/study videos
                _yt_item("studyvid001", "Shilling Attacks in Recommender Systems", "Defending collaborative filtering against profile injection"),
                _yt_item("studyvid002", "Collaborative Filtering Explained", "Introduction to recommender systems and profile injection"),
            ]),
        )

    def _fake_post(url, headers=None, json=None, timeout=None):
        captured_tavily.append(json["query"])
        return _FakeResp(
            200,
            {
                "results": [
                    _tavily_item("https://en.wikipedia.org/wiki/Recommender_system", "Recommender System - Wikipedia", "Overview of collaborative filtering and shilling attacks."),
                    _tavily_item("https://arxiv.org/abs/0000.00000", "Profile Injection Attacks in Recommender Systems", "Survey of shilling attack detection methods."),
                    _tavily_item("https://www.geeksforgeeks.org/gaming-attack/", "Target Attack Gaming Items", "Generic unrelated gaming page."),
                ]
            },
        )

    app.config["RECOMMEND_HTTP_GET"] = _fake_get
    app.config["RECOMMEND_HTTP_POST"] = _fake_post

    token = _create_user_and_token(app, "sub-rec-rs")
    pages = [
        "Attack Resistant Recommender Systems\n"
        "Abstract\n"
        "Collaborative filtering recommender systems are vulnerable to shilling attacks and profile injection. "
        "An attacker injects fake user profile rating values to bias target items and movie rating predictions. "
        "We analyze target items, movie rating, user profile, target items, movie rating, user profile.\n"
        "Shilling Attacks and Profile Injection\n"
        "Shilling attacks insert biased rating profiles targeting specific items in recommender systems. "
        "Collaborative filtering models measure user similarity, rating bias, and profile injection risk. "
        "Profile injection defenses detect shilling attacks in recommender systems.",
    ]
    doc_id = _upload_doc(client, token, pages, filename="Attack_Resistant_Recommender_Systems.pdf")

    resp = client.post("/recommend", json={"document_id": doc_id}, headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    topics = data["context_used"]["document_topics"]

    # Must extract meaningful multiword phrases, NOT generic standalone words
    joined_topics = " | ".join(topics).lower()
    assert "recommender systems" in joined_topics
    assert ("shilling attack" in joined_topics) or ("profile injection" in joined_topics) or ("collaborative filtering" in joined_topics)
    for bad_standalone in ("attack", "attacks", "item", "items", "target", "rating", "ratings", "movie", "profile", "user", "system"):
        assert bad_standalone not in [t.lower() for t in topics], f"Generic standalone topic leaked: {bad_standalone!r}"

    # Outbound queries are provider-specific, meaningful, and bounded (<= 80 chars / <= 8 terms)
    assert len(captured_yt) == 1 and len(captured_tavily) == 1
    q_yt = captured_yt[0]
    q_web = captured_tavily[0]
    for q in (q_yt, q_web):
        assert len(q) <= MAX_OUTBOUND_QUERY_CHARS
        assert len(q.split()) <= MAX_OUTBOUND_QUERY_TERMS
        assert "attack items target rating" not in q.lower()
        assert ("recommender" in q.lower()) or ("shilling" in q.lower()) or ("collaborative" in q.lower())
    assert "tutorial" in q_yt.lower() or "explained" in q_yt.lower()

    # Gaming/generic-word-only titles must be excluded from both YouTube and Web results
    yt_titles = [it["title"] for it in data["youtube"]]
    assert "Epic Target Attack Items Gameplay" not in yt_titles
    assert "User Profile Rating Attack Guide" not in yt_titles
    assert len(data["youtube"]) == 2
    assert "shilling attacks" in data["youtube"][0]["title"].lower()
    assert "document topics" in data["youtube"][0]["why_this"].lower()

    web_titles = [it["title"] for it in data["web"]]
    assert "Target Attack Gaming Items" not in web_titles
    assert len(data["web"]) == 2


# ---------- Privacy Boundary, Secrets & Logging ----------


def test_recommend_privacy_boundary_never_sends_doc_text_pii_or_ids(app, client, caplog):
    _configure_keys(app, yt="SUPER_SECRET_YT_KEY_999", tavily="tvly-SUPER_SECRET_TAVILY_999")
    app.config["EMBEDDER"] = FakeDeterministicEmbedder(dimension=32)
    app.config["CHUNK_CONFIG"] = ChunkConfig(400, 40)

    captured_yt = []
    captured_tavily = []

    def _spy_get(url, params=None, timeout=None):
        captured_yt.append(dict(params or {}))
        return _FakeResp(200, _yt_payload([_yt_item("vid12345678", "PostgreSQL Indexing Tutorial", "Database indexing optimization guide")]))

    def _spy_post(url, headers=None, json=None, timeout=None):
        captured_tavily.append((dict(headers or {}), dict(json or {})))
        return _FakeResp(200, {"results": [_tavily_item("https://postgresql.org/docs/", "PostgreSQL Indexing Docs", "PostgreSQL database indexing tutorial")]})

    app.config["RECOMMEND_HTTP_GET"] = _spy_get
    app.config["RECOMMEND_HTTP_POST"] = _spy_post

    secret_sub = "google-sub-ultra-private-42"
    token = _create_user_and_token(app, secret_sub, "private.student@university.edu")
    unique_sentence = "CONFIDENTIAL_PASSPORT_Z987654321 secret contract salary clause"
    doc_id = _upload_doc(
        client,
        token,
        [
            "DATABASE INDEXING\n"
            f"Email: private.student@university.edu | Phone: +1-555-999-0000\n"
            f"{unique_sentence}\n"
            "PostgreSQL indexing uses B-trees and PostgreSQL query planners for database indexing. "
            "PostgreSQL indexing improves database performance."
        ],
        filename="private_student_transcript.pdf",
    )

    with caplog.at_level(logging.DEBUG):
        resp = client.post(
            "/recommend",
            json={
                "document_id": doc_id,
                "recent_questions": [
                    "What is my passport number private.student@university.edu for PostgreSQL indexing?",
                ],
            },
            headers={"Authorization": f"Bearer {token}"},
        )

    assert resp.status_code == 200
    assert len(captured_yt) == 1 and len(captured_tavily) == 1

    forbidden_substrings = (
        "CONFIDENTIAL_PASSPORT",
        "Z987654321",
        "salary clause",
        "private.student@university.edu",
        "+1-555-999-0000",
        "private_student_transcript",
        secret_sub,
        doc_id,
        token,
        "What is my passport number",
    )
    queries = [captured_yt[0]["q"], captured_tavily[0][1]["query"]]
    for q in queries:
        assert len(q) <= MAX_OUTBOUND_QUERY_CHARS
        assert len(q.split()) <= MAX_OUTBOUND_QUERY_TERMS
        for forbidden in forbidden_substrings:
            assert forbidden.lower() not in q.lower(), f"Privacy leak in outbound query: {forbidden!r}"

    # Ensure Tavily API key stays strictly in Authorization header, never in JSON body
    assert "tvly-SUPER_SECRET_TAVILY_999" not in str(captured_tavily[0][1])

    body_text = resp.get_data(as_text=True)
    for secret in ("SUPER_SECRET_YT_KEY_999", "tvly-SUPER_SECRET_TAVILY_999"):
        assert secret not in body_text
        assert secret not in caplog.text


# ---------- Combined Success, Dedupe, Unsafe URL Filtering, Ranking & Why-This ----------


def test_recommend_dedupes_sanitizes_ranks_and_explains_results(app, client):
    _configure_keys(app)
    token = _create_user_and_token(app, "sub-rec-rank")

    def _fake_get(url, params=None, timeout=None):
        return _FakeResp(
            200,
            _yt_payload([
                _yt_item("dupvid12345", "General Programming Tips", "Some unrelated advice"),
                _yt_item("dupvid12345", "Duplicate Video ID", "Should be dropped"),
                _yt_item("bad!id", "Invalid Video ID", "Should be dropped"),
                _yt_item("bestvid1234", "FAISS Vector Search Tutorial", "Complete guide to FAISS embeddings", thumb="http://insecure.example/t.jpg"),
            ]),
        )

    def _fake_post(url, headers=None, json=None, timeout=None):
        return _FakeResp(
            200,
            {
                "results": [
                    _tavily_item("javascript:alert(1)", "Evil XSS", "Should be dropped"),
                    _tavily_item("data:text/html,<script>1</script>", "Data URI", "Should be dropped"),
                    _tavily_item("https://example.org/faiss-guide/", "FAISS Vector Search Guide", "Vector search tutorial"),
                    _tavily_item("https://www.example.org/faiss-guide#top", "Duplicate Normalized URL", "Should be dropped"),
                    _tavily_item("https://docs.python.org/faiss", "FAISS Vector <script>bad</script>", "Official FAISS embeddings guide"),
                ]
            },
        )

    app.config["RECOMMEND_HTTP_GET"] = _fake_get
    app.config["RECOMMEND_HTTP_POST"] = _fake_post
    resp = client.post(
        "/recommend",
        json={"manual_topic": "FAISS vector", "recent_questions": ["How do FAISS embeddings work?"]},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["overall_status"] == "ok"

    assert len(data["youtube"]) == 1
    yt = data["youtube"][0]
    assert yt["url"] == "https://www.youtube.com/watch?v=bestvid1234"
    assert yt["thumbnail"] is None
    assert "faiss" in yt["why_this"].lower()

    assert len(data["web"]) == 2
    assert all(item["url"].startswith("https://") for item in data["web"])
    assert all("<script>" not in item["title"] for item in data["web"])


# ---------- Partial Failure, Errors, Timeout, 429, Quota, Network, Empty, Malformed ----------


@pytest.mark.parametrize(
    "exc_or_resp,expected_status,expected_code",
    [
        (requests.Timeout("slow"), 504, "PROVIDER_TIMEOUT"),
        (requests.ConnectionError("offline"), 502, "NETWORK_ERROR"),
        (_FakeResp(429, {"detail": {"error": "rate limit exceeded"}}), 429, "RATE_LIMITED"),
        (_FakeResp(432, {"detail": {"error": "plan usage limit exceeded"}}), 429, "QUOTA_EXCEEDED"),
        (_FakeResp(500, {"error": "boom"}), 502, "PROVIDER_ERROR"),
        (_FakeResp(200, "not-json", raise_json=True), 502, "PROVIDER_ERROR"),
        (_FakeResp(200, {"results": "bad-type"}), 502, "PROVIDER_ERROR"),
    ],
)
def test_recommend_provider_failures_mapped_safely(app, client, exc_or_resp, expected_status, expected_code):
    _configure_keys(app, yt="yt-k", tavily="tvly-k")
    token = _create_user_and_token(app, f"sub-rec-err-{expected_code}")

    def _fail(*args, **kwargs):
        if isinstance(exc_or_resp, Exception):
            raise exc_or_resp
        return exc_or_resp

    app.config["RECOMMEND_HTTP_GET"] = _fail
    app.config["RECOMMEND_HTTP_POST"] = _fail
    resp = client.post("/recommend", json={"manual_topic": "Python"}, headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == expected_status
    err = resp.get_json()["error"]
    assert err["code"] == expected_code
    assert "yt-k" not in resp.get_data(as_text=True)
    assert "tvly-k" not in resp.get_data(as_text=True)


def test_recommend_partial_failure_returns_working_provider(app, client):
    _configure_keys(app)
    token = _create_user_and_token(app, "sub-rec-partial")

    def _yt_quota(url, params=None, timeout=None):
        return _FakeResp(403, {"error": {"errors": [{"reason": "quotaExceeded"}]}})

    def _tavily_ok(url, headers=None, json=None, timeout=None):
        return _FakeResp(200, {"results": [_tavily_item("https://react.dev/learn", "React Tutorial", "Official React guide")]})

    app.config["RECOMMEND_HTTP_GET"] = _yt_quota
    app.config["RECOMMEND_HTTP_POST"] = _tavily_ok
    resp = client.post("/recommend", json={"manual_topic": "React"}, headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["overall_status"] == "partial"
    assert data["providers"]["youtube"]["status"] == "quota_exceeded"
    assert data["providers"]["web"]["status"] == "ok"
    assert len(data["web"]) == 1


def test_recommend_no_results_returns_200_no_results(app, client):
    _configure_keys(app)
    token = _create_user_and_token(app, "sub-rec-empty")
    app.config["RECOMMEND_HTTP_GET"] = lambda *a, **k: _FakeResp(200, {"items": []})
    app.config["RECOMMEND_HTTP_POST"] = lambda *a, **k: _FakeResp(200, {"results": []})
    resp = client.post("/recommend", json={"manual_topic": "obscuretopicxyz"}, headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["overall_status"] == "no_results"
    assert data["youtube"] == []
    assert data["web"] == []


# ---------- Input Validation ----------


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"manual_topic": "   "},
        {"manual_topic": "x" * 121},
        {"manual_topic": "https://evil.example/payload"},
        {"manual_topic": "javascript:alert(1)"},
        {"manual_topic": "Python", "filter": "podcasts"},
        {"manual_topic": "Python", "recent_questions": ["q"] * 6},
        {"manual_topic": "Python", "recent_questions": ["x" * 301]},
        {"manual_topic": "Python", "document_id": 123},
    ],
)
def test_recommend_validation_rejects_invalid_inputs(app, client, payload):
    _configure_keys(app)
    token = _create_user_and_token(app, "sub-rec-val")
    resp = client.post("/recommend", json=payload, headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 400
    assert resp.get_json()["error"]["code"] == "INVALID_INPUT"


# ---------- Cache & Rate Limiter ----------


def test_cache_hit_miss_expiry_eviction_and_no_error_caching(app, client):
    cache = RecommendationCache(ttl_seconds=1, max_entries=2)
    cache.set("youtube", "a", "video", [{"id": "1"}])
    cache.set("youtube", "b", "video", [{"id": "2"}])
    assert cache.get("youtube", "a", "video") == [{"id": "1"}]
    cache.set("youtube", "c", "video", [{"id": "3"}])
    assert cache.get("youtube", "b", "video") is None
    assert len(cache) == 2

    time.sleep(1.05)
    assert cache.get("youtube", "a", "video") is None

    _configure_keys(app)
    call_count = 0

    def _counting_get(url, params=None, timeout=None):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return _FakeResp(500, {"error": "temp"})
        return _FakeResp(200, _yt_payload([_yt_item("cachevid123", "Python Flask Tutorial", "Learn Flask")]))

    app.config["RECOMMEND_HTTP_GET"] = _counting_get
    tok_a = _create_user_and_token(app, "sub-cache-a")
    tok_b = _create_user_and_token(app, "sub-cache-b")

    client.post("/recommend", json={"manual_topic": "Flask", "filter": "video"}, headers={"Authorization": f"Bearer {tok_a}"})
    assert call_count == 1
    r2 = client.post("/recommend", json={"manual_topic": "Flask", "filter": "video"}, headers={"Authorization": f"Bearer {tok_a}"})
    assert r2.status_code == 200 and r2.get_json()["data"]["providers"]["youtube"]["cached"] is False
    assert call_count == 2
    r3 = client.post("/recommend", json={"manual_topic": "Flask", "filter": "video"}, headers={"Authorization": f"Bearer {tok_b}"})
    assert r3.status_code == 200 and r3.get_json()["data"]["providers"]["youtube"]["cached"] is True
    assert call_count == 2


def test_per_user_rate_limit_isolates_users(app, client):
    _configure_keys(app)
    app.config["RECOMMEND_RATE_LIMITER"] = UserRateLimiter(max_requests=2, window_seconds=60)
    app.config["RECOMMEND_HTTP_GET"] = lambda *a, **k: _FakeResp(200, {"items": []})
    app.config["RECOMMEND_HTTP_POST"] = lambda *a, **k: _FakeResp(200, {"results": []})

    tok_a = _create_user_and_token(app, "sub-rl-a")
    tok_b = _create_user_and_token(app, "sub-rl-b")
    assert client.post("/recommend", json={"manual_topic": "Python"}, headers={"Authorization": f"Bearer {tok_a}"}).status_code == 200
    assert client.post("/recommend", json={"manual_topic": "Python"}, headers={"Authorization": f"Bearer {tok_a}"}).status_code == 200
    r3 = client.post("/recommend", json={"manual_topic": "Python"}, headers={"Authorization": f"Bearer {tok_a}"})
    assert r3.status_code == 429
    assert r3.get_json()["error"]["code"] == "RATE_LIMITED"
    assert client.post("/recommend", json={"manual_topic": "Python"}, headers={"Authorization": f"Bearer {tok_b}"}).status_code == 200


# ---------- Phrase Extraction & Config Validation ----------


def test_topic_extraction_and_config_validation(tmp_path):
    pages = [
        {"extracted_text": "VECTOR DATABASES\nstudent@example.edu 555-123-4567\nFAISS indexing and FAISS search use vector embeddings."}
    ]
    topics = extract_topics_from_pages(pages)
    assert any("vector" in t or "faiss" in t for t in topics)
    assert all("@" not in t for t in topics)

    q_topics = extract_topics_from_questions(["How does PostgreSQL indexing handle student@example.edu?"])
    assert any("postgresql indexing" in t for t in q_topics)
    assert all("@" not in t for t in q_topics)

    q, terms = build_safe_outbound_query("", [], ["shilling attacks", "recommender systems"])
    assert len(q) <= MAX_OUTBOUND_QUERY_CHARS
    assert "shilling" in q and "recommender systems" in q
    assert terms == ["shilling attacks", "recommender systems"]

    base = {
        "JWT_SECRET": "x" * 40,
        "GOOGLE_CLIENT_ID": "test.apps.googleusercontent.com",
        "DATA_DIR": str(tmp_path / "data"),
    }
    cfg = load_config(env=base, load_dotenv_file=False)
    assert cfg.recommend_max_results == 5
    assert cfg.recommend_cache_ttl_seconds == 600
    assert cfg.tavily_api_key is None
    with pytest.raises(ConfigError):
        load_config(env={**base, "RECOMMEND_MAX_RESULTS_PER_PROVIDER": "25"}, load_dotenv_file=False)
    with pytest.raises(ConfigError):
        load_config(env={**base, "RECOMMEND_PROVIDER_TIMEOUT_SECONDS": "60"}, load_dotenv_file=False)
