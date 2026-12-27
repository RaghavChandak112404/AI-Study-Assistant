"""Offline Phase 5.5.2 tests: phrase quality, provider-specific queries, bounded fallback & ranking."""

import io

from flask_jwt_extended import create_access_token
import pymupdf

from db import upsert_google_user
from recommend_service import (
    MAX_OUTBOUND_QUERY_CHARS,
    MAX_OUTBOUND_QUERY_TERMS,
    RecommendationCache,
    UserRateLimiter,
    _rank_and_explain,
    build_provider_queries,
    extract_topics_with_diagnostics,
)
from retrieval.chunker import ChunkConfig
from retrieval.embedder import FakeDeterministicEmbedder


SYNTHETIC_PAGES = [
    {
        "extracted_text": (
            "Attack Resistant Recommender Systems\n"
            "Overview\n"
            "This detailed course covers selected items and recommender systems.\n"
            "Introduction\n"
            "Recommender Systems\n"
            "Collaborative filtering recommender systems predict preferences across items.\n"
            "Attack-Resistant Recommender Systems\n"
            "Attack-resistant recommender systems defend against shilling attacks and profile injection.\n"
            "Filler Items\n"
            "Attackers inject filler items alongside target items to mimic normal rating behavior. "
            "Selected items in the detailed course are analyzed. Detailed course slides explain selected items.\n"
            "Security and Robustness\n"
            "Security and robustness evaluation measures prediction shift under profile injection and filler items."
        )
    }
]


class _FakeResp:
    def __init__(self, status_code: int, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


def _yt_item(vid: str, title: str, desc: str = "", channel: str = "", thumb: str | None = None):
    sn = {"title": title, "description": desc, "channelTitle": channel}
    if thumb:
        sn["thumbnails"] = {"medium": {"url": thumb}}
    return {"id": {"videoId": vid}, "snippet": sn}


def _tavily_item(url: str, title: str, content: str = ""):
    return {"url": url, "title": title, "content": content}


def _make_pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    try:
        page = doc.new_page()
        page.insert_textbox(pymupdf.Rect(54, 54, 558, 738), text, fontsize=10.5)
        return doc.tobytes()
    finally:
        doc.close()


def _create_user_and_token(app, sub: str, email: str = "q@example.test") -> str:
    with app.app_context():
        upsert_google_user(google_sub=sub, email=email, name=f"User {sub}")
        return create_access_token(identity=sub)


def _configure(app, *, yt="yt-secret-552", tavily="tvly-secret-552"):
    app.config["YOUTUBE_API_KEY"] = yt
    app.config["TAVILY_API_KEY"] = tavily
    app.config["RECOMMEND_CACHE"] = RecommendationCache(ttl_seconds=120, max_entries=32)
    app.config["RECOMMEND_RATE_LIMITER"] = UserRateLimiter(max_requests=20, window_seconds=60)
    app.config["EMBEDDER"] = FakeDeterministicEmbedder(dimension=32)
    app.config["CHUNK_CONFIG"] = ChunkConfig(500, 50)


# ---------- Phrase Extraction & Quality Filter ----------


def test_phrase_extraction_weights_title_headings_and_rejects_junk():
    diag = extract_topics_with_diagnostics(
        SYNTHETIC_PAGES,
        document_filename="Attack_Resistant_Recommender_Systems.pdf",
    )
    selected = diag["selected"]
    low_sel = [s.lower() for s in selected]

    # Broad parent, specific title phrase, and legitimate niche concept all retained.
    assert "recommender systems" in low_sel
    assert "attack-resistant recommender systems" in low_sel
    assert "filler items" in low_sel

    # Title/heading topics outrank body-only concepts.
    assert low_sel.index("recommender systems") < low_sel.index("profile injection")
    assert low_sel.index("attack-resistant recommender systems") < low_sel.index("profile injection")

    # Junk instructional/weak modifier phrases and redundant variants rejected with reasons.
    assert "selected items" not in low_sel
    assert "detailed course" not in low_sel
    assert "overview" not in low_sel
    assert "introduction" not in low_sel
    assert "attack-resistant" not in low_sel  # covered by full title phrase
    assert diag["rejected"].get("detailed course") == "instructional_language"
    assert diag["rejected"].get("selected items") == "no_distinctive_term"


# ---------- Provider-Specific Query Strategy ----------


def test_provider_queries_differ_broad_youtube_vs_precise_web():
    topics = extract_topics_with_diagnostics(
        SYNTHETIC_PAGES,
        document_filename="Attack_Resistant_Recommender_Systems.pdf",
    )["selected"]
    qinfo = build_provider_queries("", [], topics)

    yt_p = qinfo["youtube_primary"]
    yt_fb = qinfo["youtube_fallback"]
    web_p = qinfo["web_primary"]
    web_fb = qinfo["web_fallback"]

    # YouTube is broad + educational, never requiring niche 'filler items' alone.
    assert "recommender systems" in yt_p.lower()
    assert "tutorial" in yt_p.lower()
    assert "filler items" not in yt_p.lower()
    assert yt_fb and yt_fb.lower() != yt_p.lower()

    # Web (Tavily) preserves precise niche technical phrases.
    assert "recommender systems" in web_p.lower()
    assert "filler items" in web_p.lower() or "attack-resistant" in web_p.lower()
    assert web_fb and web_fb.lower() != web_p.lower()

    for q in (yt_p, yt_fb, web_p, web_fb):
        assert len(q) <= MAX_OUTBOUND_QUERY_CHARS
        assert len(q.split()) <= MAX_OUTBOUND_QUERY_TERMS


# ---------- Bounded Fallback Behavior ----------


def test_youtube_zero_triggers_one_fallback_and_caches_independently(app, client):
    _configure(app)
    yt_calls = []
    web_calls = []

    def _yt_get(url, params=None, timeout=None):
        yt_calls.append(params["q"])
        if len(yt_calls) == 1:
            return _FakeResp(200, {"items": []})
        return _FakeResp(
            200,
            {"items": [_yt_item("fbvid00001", "Recommender Systems Explained", "Collaborative filtering tutorial")]},
        )

    def _web_post(url, headers=None, json=None, timeout=None):
        web_calls.append(json["query"])
        return _FakeResp(
            200,
            {"results": [_tavily_item("https://arxiv.org/abs/1", "Attack-Resistant Recommender Systems", "Filler items analysis")]},
        )

    app.config["RECOMMEND_HTTP_GET"] = _yt_get
    app.config["RECOMMEND_HTTP_POST"] = _web_post

    tok = _create_user_and_token(app, "sub-fb-yt")
    up = client.post(
        "/documents",
        data={"file": (io.BytesIO(_make_pdf_bytes(SYNTHETIC_PAGES[0]["extracted_text"])), "Attack_Resistant_Recommender_Systems.pdf")},
        content_type="multipart/form-data",
        headers={"Authorization": f"Bearer {tok}"},
    )
    doc_id = up.get_json()["data"]["document"]["id"]

    r1 = client.post("/recommend", json={"document_id": doc_id}, headers={"Authorization": f"Bearer {tok}"})
    assert r1.status_code == 200
    d1 = r1.get_json()["data"]
    assert d1["overall_status"] == "ok"
    assert len(yt_calls) == 2  # initial + 1 fallback
    assert len(web_calls) == 1  # web had usable results -> NO fallback!
    assert d1["providers"]["youtube"]["fallback_used"] is True
    assert d1["providers"]["web"]["fallback_used"] is False
    assert len(d1["youtube"]) == 1

    # Second identical request reuses cached initial + fallback (ZERO new HTTP calls!)
    r2 = client.post("/recommend", json={"document_id": doc_id}, headers={"Authorization": f"Bearer {tok}"})
    assert r2.status_code == 200
    assert len(yt_calls) == 2
    assert len(web_calls) == 1
    assert r2.get_json()["data"]["providers"]["youtube"]["cached"] is True


def test_web_zero_triggers_one_fallback_and_stops_at_max_two_calls(app, client):
    _configure(app)
    yt_calls = []
    web_calls = []

    app.config["RECOMMEND_HTTP_GET"] = lambda url, params=None, timeout=None: (
        yt_calls.append(params["q"]) or _FakeResp(200, {"items": []})
    )
    app.config["RECOMMEND_HTTP_POST"] = lambda url, headers=None, json=None, timeout=None: (
        web_calls.append(json["query"]) or _FakeResp(200, {"results": []})
    )

    tok = _create_user_and_token(app, "sub-fb-max")
    up = client.post(
        "/documents",
        data={"file": (io.BytesIO(_make_pdf_bytes(SYNTHETIC_PAGES[0]["extracted_text"])), "Attack_Resistant_Recommender_Systems.pdf")},
        content_type="multipart/form-data",
        headers={"Authorization": f"Bearer {tok}"},
    )
    doc_id = up.get_json()["data"]["document"]["id"]

    r = client.post("/recommend", json={"document_id": doc_id}, headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200
    assert r.get_json()["data"]["overall_status"] == "no_results"
    assert len(yt_calls) == 2  # hard cap: max 2 calls per provider
    assert len(web_calls) == 2


def test_no_fallback_on_quota_or_permanent_auth_errors(app, client):
    _configure(app)
    yt_calls = []
    web_calls = []

    app.config["RECOMMEND_HTTP_GET"] = lambda url, params=None, timeout=None: (
        yt_calls.append(params["q"]) or _FakeResp(403, {"error": {"errors": [{"reason": "quotaExceeded"}]}})
    )
    app.config["RECOMMEND_HTTP_POST"] = lambda url, headers=None, json=None, timeout=None: (
        web_calls.append(json["query"]) or _FakeResp(401, {"detail": {"error": "invalid api key"}})
    )

    tok = _create_user_and_token(app, "sub-fb-err")
    r = client.post("/recommend", json={"manual_topic": "reinforcement learning"}, headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 429
    assert len(yt_calls) == 1  # NO fallback retry on quota
    assert len(web_calls) == 1  # NO fallback retry on 401 permanent config error


def test_incomplete_metadata_survives_and_gaming_excluded():
    items = [
        {"provider": "youtube", "source": "", "title": "Recommender Systems Lecture", "description": "", "url": "https://www.youtube.com/watch?v=good000001", "thumbnail": None},
        {"provider": "youtube", "source": "Ch", "title": "Target Items Attack Gameplay", "description": "gaming", "url": "https://www.youtube.com/watch?v=game000001", "thumbnail": None},
        {"provider": "youtube", "source": "Ch", "title": "Attack-Resistant Recommender Systems & Filler Items", "description": "Shilling defense", "url": "https://www.youtube.com/watch?v=best000001", "thumbnail": None},
    ]
    ranked = _rank_and_explain(
        items,
        manual_phrases=[],
        question_phrases=[],
        document_phrases=["recommender systems", "attack-resistant recommender systems", "filler items"],
        broad_topic="recommender systems",
    )
    titles = [r["title"] for r in ranked]
    assert "Target Items Attack Gameplay" not in titles
    assert titles[0] == "Attack-Resistant Recommender Systems & Filler Items"
    assert titles[1] == "Recommender Systems Lecture"
    assert ranked[1]["source"] == "YouTube"  # safe fallback for missing channel


def test_privacy_holds_for_both_initial_and_fallback_queries(app, client):
    _configure(app)
    seen = []

    app.config["RECOMMEND_HTTP_GET"] = lambda url, params=None, timeout=None: (
        seen.append(params["q"]) or _FakeResp(200, {"items": []})
    )
    app.config["RECOMMEND_HTTP_POST"] = lambda url, headers=None, json=None, timeout=None: (
        seen.append(json["query"]) or _FakeResp(200, {"results": []})
    )

    secret_sub = "google-sub-priv-552"
    tok = _create_user_and_token(app, secret_sub, "student552@example.edu")
    up = client.post(
        "/documents",
        data={"file": (io.BytesIO(_make_pdf_bytes("SECRET_MARKER_XYZ123 " + SYNTHETIC_PAGES[0]["extracted_text"])), "Attack_Resistant_Recommender_Systems.pdf")},
        content_type="multipart/form-data",
        headers={"Authorization": f"Bearer {tok}"},
    )
    doc_id = up.get_json()["data"]["document"]["id"]
    client.post("/recommend", json={"document_id": doc_id}, headers={"Authorization": f"Bearer {tok}"})
    assert len(seen) == 4  # 2 YouTube + 2 Tavily
    for q in seen:
        assert len(q) <= MAX_OUTBOUND_QUERY_CHARS
        assert len(q.split()) <= MAX_OUTBOUND_QUERY_TERMS
        for bad in ("SECRET_MARKER_XYZ123", "student552@example.edu", secret_sub, doc_id, tok):
            assert bad.lower() not in q.lower()
