import io
from pathlib import Path
import uuid

from flask_jwt_extended import create_access_token
import numpy as np
import pymupdf
import pytest

from chat_service import passes_hybrid_gate
from config import ConfigError, load_config
from db import upsert_google_user
from document_service import DocumentServiceError
from retrieval.chunker import ChunkConfig
from retrieval.embedder import BaseEmbedder, FakeDeterministicEmbedder, normalize_vectors
from retrieval.evaluation import (
    compare_dense_vs_hybrid,
    load_eval_dataset,
    load_synthetic_resume_fixture,
)
from retrieval.lexical import (
    compute_rrf_scores,
    extract_query_terms,
    score_chunks_bm25,
    tokenize_text,
)
from retrieval.search import search


class _AntiDenseEmbedder(BaseEmbedder):
    """Deterministic test embedder that deliberately ranks a target keyword chunk LAST densely."""

    def __init__(self, target_keyword: str, dimension: int = 8):
        self.target_keyword = target_keyword.lower()
        self.model_name = "fake/anti-dense-v1"
        self.model_revision = "rev-1"
        self.dimension = dimension
        self.normalize = True

    def embed_documents(self, texts):
        rows = []
        for t in texts:
            v = np.zeros(self.dimension, dtype=np.float32)
            if self.target_keyword in t.lower():
                v[0] = 0.05
                v[1] = 0.99
            else:
                v[0] = 0.90
                v[1] = 0.10
            rows.append(v)
        return normalize_vectors(np.vstack(rows), expected_dim=self.dimension)

    def embed_query(self, text):
        v = np.zeros((1, self.dimension), dtype=np.float32)
        v[0, 0] = 1.0
        return normalize_vectors(v, expected_dim=self.dimension)[0]


class _SpyGeminiClient:
    def __init__(self, reply: str = "Grounded internship answer [C1]."):
        self.reply = reply
        self.calls: list[dict[str, str]] = []

    def generate_grounded_answer(self, system_instruction: str, user_content: str) -> str:
        self.calls.append({"system": system_instruction, "user": user_content})
        return self.reply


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


def _upload_pdf(client, token: str, pages: list[str], filename: str = "resume.pdf") -> str:
    resp = client.post(
        "/documents",
        data={"file": (io.BytesIO(_make_pdf_bytes(pages)), filename)},
        content_type="multipart/form-data",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 201
    doc = resp.get_json()["data"]["document"]
    assert doc["index_status"] == "ready"
    return doc["id"]


# ---------- Lexical & RRF Unit Tests ----------

def test_lexical_tokenization_stopwords_and_conservative_morphology():
    assert tokenize_text("Backend Ops Intern — Helios Ledger, C++ 2026!") == [
        "backend", "ops", "intern", "helios", "ledger", "c++", "2026"
    ]
    assert extract_query_terms("Where did I intern and what were the dates?") == ["intern", "dates"]
    assert extract_query_terms("   !!!   ") == []

    docs = [
        "Skills: Python, SQL, REST APIs, Clean Architecture, SOLID.",
        "Backend Ops Intern at Helios Ledger Labs, Jun 2026 to Aug 2026.",
        "Project GridPulse real-time streaming dashboard with WebSockets.",
    ]
    s_short = score_chunks_bm25("intern", docs)
    assert s_short[1].bm25_score > 0.0
    assert s_short[1].coverage == 1.0
    assert s_short[0].bm25_score == 0.0

    # Conservative suffix match: internship <-> intern
    s_prop = score_chunks_bm25("Helios Ledger Labs internship", docs)
    assert s_prop[1].matched_terms == 4
    assert s_prop[1].coverage == 1.0
    assert s_prop[1].bm25_score > s_prop[0].bm25_score
    assert s_prop[1].bm25_score > s_prop[2].bm25_score

    # Empty query and empty docs are safe
    assert score_chunks_bm25("", docs)[0].bm25_score == 0.0
    assert score_chunks_bm25("intern", []) == []


def test_rrf_promotes_exact_lexical_match_and_is_deterministic():
    dense = [0.40, 0.35, 0.30, 0.25, 0.20, 0.15, 0.05]  # target chunk 6 is LAST densely
    lex = score_chunks_bm25(
        "Helios Ledger Labs internship",
        [
            "unrelated alpha beta",
            "unrelated gamma delta",
            "unrelated epsilon zeta",
            "unrelated eta theta",
            "unrelated iota kappa",
            "unrelated lambda mu",
            "Backend Ops Intern at Helios Ledger Labs",
        ],
    )
    keys = [(1, i, f"chk_{i}") for i in range(7)]
    rrf1 = compute_rrf_scores(dense, lex, keys)
    rrf2 = compute_rrf_scores(dense, lex, keys)
    assert rrf1 == rrf2
    assert max(range(7), key=lambda i: rrf1[i]) == 6
    # Non-matching chunks must not get any lexical contribution
    assert rrf1[0] == round(0.5 / 61, 8)


# ---------- Hybrid Ranking & Backward Compatibility ----------

def test_hybrid_recovers_relevant_chunk_missed_by_dense_top_k(app, client):
    emb = _AntiDenseEmbedder(target_keyword="helios")
    cfg = ChunkConfig(chunk_size_chars=120, chunk_overlap_chars=10)
    app.config["EMBEDDER"] = emb
    app.config["CHUNK_CONFIG"] = cfg

    owner = "sub-hyb-rank"
    token = _create_user_and_token(app, owner, "hyb@example.test")
    pages = [
        "Alpha filler section one for dense distractor text.",
        "Beta filler section two for dense distractor text.",
        "Gamma filler section three for dense distractor text.",
        "Delta filler section four for dense distractor text.",
        "Epsilon filler section five for dense distractor text.",
        "Backend Ops Intern at Helios Ledger Labs Jun 2026 to Aug 2026.",
    ]
    doc_id = _upload_pdf(client, token, pages, "synthetic_resume.pdf")

    with app.app_context():
        # Dense top-5 misses page 6 completely
        dense_hits = search(
            owner, doc_id, "Helios Ledger Labs internship", k=5,
            data_dir=Path(app.config["DATA_DIR"]), embedder=emb, chunk_config=cfg, mode="dense",
        )
        assert all(h["page_number"] != 6 for h in dense_hits)

        # Hybrid promotes page 6 to rank 1 without rebuilding the index
        hyb_hits = search(
            owner, doc_id, "Helios Ledger Labs internship", k=5,
            data_dir=Path(app.config["DATA_DIR"]), embedder=emb, chunk_config=cfg, mode="hybrid",
        )
        assert hyb_hits[0]["page_number"] == 6
        assert hyb_hits[0]["rank"] == 1
        assert hyb_hits[0]["retrieval_mode"] == "hybrid"
        # Raw dense score is preserved accurately on both 'score' and 'dense_score'
        assert hyb_hits[0]["score"] == hyb_hits[0]["dense_score"]
        assert hyb_hits[0]["dense_score"] < 0.2


def test_hybrid_chat_answers_lexical_query_and_abstains_on_passport(app, client):
    emb = _AntiDenseEmbedder(target_keyword="helios")
    cfg = ChunkConfig(chunk_size_chars=120, chunk_overlap_chars=10)
    gem = _SpyGeminiClient(reply="You interned at Helios Ledger Labs from Jun 2026 to Aug 2026 [C1].")
    app.config["EMBEDDER"] = emb
    app.config["CHUNK_CONFIG"] = cfg
    app.config["GEMINI_CLIENT"] = gem
    app.config["RETRIEVAL_SIMILARITY_THRESHOLD"] = 0.999  # force lexical gate to carry internship queries
    app.config["RETRIEVAL_LEXICAL_MIN_BM25"] = 1.5
    app.config["RETRIEVAL_LEXICAL_MIN_COVERAGE"] = 0.5

    owner = "sub-hyb-chat"
    token = _create_user_and_token(app, owner, "hybchat@example.test")
    pages = [
        "Summary seeking software engineering roles focusing on reliable APIs testing performance.",
        "Skills Python SQL Flask React Vite Docker testing debugging APIs.",
        "Education BTech Computer Science Northbridge Institute coursework algorithms networks systems.",
        "Projects GridPulse telemetry dashboard WebSockets Postgres batching latency monitoring.",
        "Leadership Teaching assistant workshop participant hackathon finalist reliability tooling.",
        "Interests photography hiking cycling chess open source community mentoring.",
        "EXPERIENCE Backend Ops Intern Helios Ledger Labs Jun 2026 Aug 2026.",
    ]
    doc_id = _upload_pdf(client, token, pages, "jordan_synthetic.pdf")

    # 1. Exact proper-noun query passes via lexical gate and cites page 6
    r_prop = client.post(
        f"/documents/{doc_id}/chat",
        json={"question": "Helios Ledger Labs internship"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r_prop.status_code == 200
    d_prop = r_prop.get_json()["data"]
    assert d_prop["grounded"] is True
    assert d_prop["abstained"] is False
    assert d_prop["citations"][0]["page_number"] == 7
    assert d_prop["retrieval"]["mode"] == "hybrid"
    # Public response must not leak raw BM25 internals
    assert "bm25" not in str(d_prop["retrieval"]).lower()
    assert len(gem.calls) == 1

    # 2. Short lexical query "intern" promotes page 6
    r_short = client.post(
        f"/documents/{doc_id}/chat",
        json={"question": "intern"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r_short.status_code == 200
    assert r_short.get_json()["data"]["grounded"] is True
    assert r_short.get_json()["data"]["citations"][0]["page_number"] == 7
    assert len(gem.calls) == 2

    # 3. Natural internship query passes via lexical gate on page 6
    r_nat = client.post(
        f"/documents/{doc_id}/chat",
        json={"question": "Where did I intern and what were the dates?"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r_nat.status_code == 200
    assert r_nat.get_json()["data"]["grounded"] is True
    assert r_nat.get_json()["data"]["citations"][0]["page_number"] == 7
    assert len(gem.calls) == 3

    # 4. Unanswerable passport-number regression abstains BEFORE Gemini
    calls_before = len(gem.calls)
    r_pass = client.post(
        f"/documents/{doc_id}/chat",
        json={"question": "What is my passport number?"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r_pass.status_code == 200
    d_pass = r_pass.get_json()["data"]
    assert d_pass["grounded"] is False
    assert d_pass["abstained"] is True
    assert d_pass["citations"] == []
    assert len(gem.calls) == calls_before

    # 5. Another unrelated absent query also abstains before Gemini
    r_sal = client.post(
        f"/documents/{doc_id}/chat",
        json={"question": "What is my driver license expiration?"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r_sal.status_code == 200
    assert r_sal.get_json()["data"]["abstained"] is True
    assert len(gem.calls) == calls_before


def test_hybrid_gate_rejects_weak_incidental_overlap():
    weak_item = {
        "dense_score": 0.04,
        "lexical_score": 1.18,
        "lexical_coverage": 0.50,
    }
    assert passes_hybrid_gate(weak_item, similarity_threshold=0.35, lexical_min_bm25=1.5, lexical_min_coverage=0.5) is False

    strong_dense = {"dense_score": 0.55, "lexical_score": 0.0, "lexical_coverage": 0.0}
    assert passes_hybrid_gate(strong_dense, similarity_threshold=0.35) is True

    strong_lex = {"dense_score": 0.07, "lexical_score": 1.55, "lexical_coverage": 0.50}
    assert passes_hybrid_gate(strong_lex, similarity_threshold=0.35) is True

    low_cov = {"dense_score": 0.22, "lexical_score": 2.8, "lexical_coverage": 0.33}
    assert passes_hybrid_gate(low_cov, similarity_threshold=0.35) is False


def test_hybrid_owner_isolation_blocks_cross_user_access(app, client):
    emb = FakeDeterministicEmbedder(dimension=32)
    cfg = ChunkConfig(chunk_size_chars=200, chunk_overlap_chars=30)
    app.config["EMBEDDER"] = emb
    app.config["CHUNK_CONFIG"] = cfg

    tok_a = _create_user_and_token(app, "sub-iso-a", "a@example.test")
    tok_b = _create_user_and_token(app, "sub-iso-b", "b@example.test")
    doc_a = _upload_pdf(client, tok_a, ["Private Helios internship details for A."], "a.pdf")

    with app.app_context():
        with pytest.raises(DocumentServiceError) as exc:
            search(
                "sub-iso-b", doc_a, "Helios", k=5,
                data_dir=Path(app.config["DATA_DIR"]), embedder=emb, chunk_config=cfg, mode="hybrid",
            )
        assert exc.value.status_code == 404


def test_hybrid_config_validation(tmp_path: Path):
    base = {
        "JWT_SECRET": "x" * 40,
        "GOOGLE_CLIENT_ID": "test.apps.googleusercontent.com",
        "DATA_DIR": str(tmp_path / "data"),
    }
    cfg = load_config(env=base, load_dotenv_file=False)
    assert cfg.retrieval_lexical_min_bm25 == 1.5
    assert cfg.retrieval_lexical_min_coverage == 0.5
    assert cfg.retrieval_rrf_k == 60
    assert cfg.retrieval_dense_weight == 0.5
    assert cfg.retrieval_lexical_weight == 0.5

    for k, v in [
        ("RETRIEVAL_LEXICAL_MIN_BM25", "-1"),
        ("RETRIEVAL_LEXICAL_MIN_COVERAGE", "1.2"),
        ("RETRIEVAL_RRF_K", "0"),
    ]:
        env = dict(base)
        env[k] = v
        with pytest.raises(ConfigError):
            load_config(env=env, load_dotenv_file=False)

    env_zero_weights = dict(base, RETRIEVAL_DENSE_WEIGHT="0", RETRIEVAL_LEXICAL_WEIGHT="0")
    with pytest.raises(ConfigError):
        load_config(env=env_zero_weights, load_dotenv_file=False)


def test_compare_dense_vs_hybrid_eval_is_deterministic():
    corpus, questions = load_eval_dataset()
    res_doc, res_qs = load_synthetic_resume_fixture()
    emb = FakeDeterministicEmbedder(dimension=64)
    cfg = ChunkConfig(chunk_size_chars=900, chunk_overlap_chars=100)

    r1 = compare_dense_vs_hybrid(corpus + [res_doc], questions + res_qs, emb, cfg)
    r2 = compare_dense_vs_hybrid(corpus + [res_doc], questions + res_qs, emb, cfg)

    assert r1["dense"]["hit_at_5"] == r2["dense"]["hit_at_5"]
    assert r1["hybrid"]["hit_at_5"] == r2["hybrid"]["hit_at_5"]
    assert r1["hybrid"]["details"] == r2["hybrid"]["details"]
