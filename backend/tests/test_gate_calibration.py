"""Offline Phase 4.3 tests for split direct-vs-synonym IDF, calibrated gate, and regressions."""

import io
from pathlib import Path

from flask_jwt_extended import create_access_token
import numpy as np
import pymupdf
import pytest

from chat_service import (
    ABSTENTION_MESSAGE,
    build_context_bundle,
    classify_hybrid_gate,
    passes_hybrid_gate,
)
from db import upsert_google_user
from document_service import DocumentServiceError
from retrieval.chunker import ChunkConfig
from retrieval.embedder import BaseEmbedder, FakeDeterministicEmbedder, normalize_vectors
from retrieval.lexical import max_single_term_idf, score_chunks_bm25
from retrieval.search import search


class _LowDenseEmbedder(BaseEmbedder):
    """Deterministic embedder keeping all dense scores low so lexical gating is exercised."""

    def __init__(self, dimension: int = 8):
        self.model_name = "fake/low-dense-v1"
        self.model_revision = "rev-1"
        self.dimension = dimension
        self.normalize = True

    def embed_documents(self, texts):
        rows = []
        for idx, _ in enumerate(texts):
            v = np.zeros(self.dimension, dtype=np.float32)
            v[0] = 0.08
            v[(idx % (self.dimension - 1)) + 1] = 0.99
            rows.append(v)
        return normalize_vectors(np.vstack(rows), expected_dim=self.dimension)

    def embed_query(self, text):
        v = np.zeros((1, self.dimension), dtype=np.float32)
        v[0, 0] = 1.0
        return normalize_vectors(v, expected_dim=self.dimension)[0]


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


def _create_user_and_token(app, sub: str, email: str) -> str:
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
    return resp.get_json()["data"]["document"]["id"]


# ---------- Split Direct-vs-Synonym IDF & Coverage Unit Tests ----------


def test_synonym_distractors_do_not_collapse_direct_idf_or_inflate_coverage():
    base_docs = [
        "Overview note alpha beta gamma delta.",
        "EDUCATION\nB.Tech Computer Science at Northbridge Institute.",
        "EXPERIENCE\nBackend Ops Intern at Helios Ledger Labs Jun 2026 to Aug 2026.",
        "Projects note one.",
        "Projects note two.",
        "Projects note three.",
        "Interests note.",
    ]
    # Add synonym-only terms ('experience', 'work', 'role', 'job') to unrelated chunks.
    noisy_docs = list(base_docs)
    noisy_docs[0] = "Overview work experience role position job alpha beta."
    noisy_docs[1] = "EDUCATION\nB.Tech Computer Science. Work experience seminar."
    noisy_docs[5] = "Projects note three. Job role experience."

    s_base = score_chunks_bm25("Where did I intern and what were the dates?", base_docs)
    s_noisy = score_chunks_bm25("Where did I intern and what were the dates?", noisy_docs)

    # Exact term 'intern' appears ONLY in chunk 2 in both cases; adding synonym-only
    # distractors must NEVER collapse chunk 2's direct BM25+ or IDF.
    assert s_noisy[2].direct_bm25_score >= 0.90 * s_base[2].direct_bm25_score
    assert s_noisy[2].direct_bm25_score > 0.0
    assert s_noisy[2].norm_direct_bm25 >= 0.60
    assert s_noisy[2].direct_coverage == 0.5
    assert s_noisy[2].matched_direct_terms == 1
    assert s_noisy[2].matched_synonym_terms == 0

    # Distractor chunks have strictly ZERO direct BM25+ and ZERO direct coverage.
    for idx in (0, 1, 5):
        assert s_noisy[idx].direct_bm25_score == 0.0
        assert s_noisy[idx].direct_coverage == 0.0
        assert s_noisy[idx].bm25_score == 0.0
        assert s_noisy[idx].coverage == 0.0
        assert s_noisy[idx].synonym_bm25_score > 0.0
        assert s_noisy[idx].expanded_coverage == 0.5


def test_skills_section_direct_idf_survives_synonym_noise():
    clean_docs = [
        "Summary of coursework and projects completed in campus labs.",
        "TECHNICAL SKILLS\nLanguages: Python, TypeScript, SQL\nFrameworks: Flask, React.",
        "Project implementing streaming telemetry and alerting.",
        "Another project with database indexing and caching.",
        "Internship building evaluation scripts for staging.",
        "Certifications and workshop notes.",
        "Leadership summary notes.",
    ]
    noisy_docs = [
        "Summary of technical tools and frameworks used in labs.",
        "TECHNICAL SKILLS\nLanguages: Python, TypeScript, SQL\nFrameworks: Flask, React.",
        "Project using tools and frameworks for telemetry.",
        "Another project with technical stack and tools.",
        "Internship using tools and frameworks in staging.",
        "Certifications and workshop notes.",
        "Leadership summary notes.",
    ]
    sc_clean = score_chunks_bm25("skills", clean_docs)
    sc = score_chunks_bm25("skills", noisy_docs)
    # Adding synonym-only distractors must not collapse the exact 'skills' direct IDF.
    assert sc[1].direct_bm25_score >= 0.90 * sc_clean[1].direct_bm25_score
    assert sc[1].norm_direct_bm25 >= 0.70
    assert sc[1].direct_coverage == 1.0
    assert sc[0].direct_bm25_score == 0.0
    assert sc[0].direct_coverage == 0.0

    # Direct chunk passes via calibrated direct clause; synonym-only chunk fails when dense is low.
    assert classify_hybrid_gate(
        {
            "dense_score": 0.25,
            "direct_bm25_score": sc[1].direct_bm25_score,
            "norm_direct_bm25": sc[1].norm_direct_bm25,
            "direct_coverage": sc[1].direct_coverage,
            "norm_synonym_bm25": sc[1].norm_synonym_bm25,
            "expanded_coverage": sc[1].expanded_coverage,
        },
        similarity_threshold=0.35,
    ) in ("direct_bm25+cov", "full_direct_norm")
    assert classify_hybrid_gate(
        {
            "dense_score": 0.12,
            "direct_bm25_score": sc[0].direct_bm25_score,
            "norm_direct_bm25": sc[0].norm_direct_bm25,
            "direct_coverage": sc[0].direct_coverage,
            "norm_synonym_bm25": sc[0].norm_synonym_bm25,
            "expanded_coverage": sc[0].expanded_coverage,
        },
        similarity_threshold=0.35,
    ) is None


def test_max_single_term_idf_scales_across_doc_sizes():
    assert max_single_term_idf(1) == 1.0
    assert max_single_term_idf(3) < max_single_term_idf(4) < max_single_term_idf(7)


def test_synonym_corroboration_requires_dense_and_orders_after_direct():
    # Low dense + synonym-only must abstain.
    syn_only_low = {
        "chunk_id": "c_syn",
        "document_id": "d1",
        "filename": "f.pdf",
        "page_number": 1,
        "chunk_index": 0,
        "text": "General experience overview",
        "dense_score": 0.10,
        "score": 0.10,
        "direct_bm25_score": 0.0,
        "norm_direct_bm25": 0.0,
        "direct_coverage": 0.0,
        "norm_synonym_bm25": 0.40,
        "expanded_coverage": 1.0,
    }
    assert passes_hybrid_gate(syn_only_low, similarity_threshold=0.35) is False

    # Moderate dense + full expanded coverage passes, but sorts strictly AFTER direct hit.
    syn_only_mod = {**syn_only_low, "dense_score": 0.22, "score": 0.22}
    direct_hit = {
        "chunk_id": "c_dir",
        "document_id": "d1",
        "filename": "f.pdf",
        "page_number": 1,
        "chunk_index": 1,
        "text": "TECHNICAL SKILLS: Python, Flask, React",
        "dense_score": 0.20,
        "score": 0.20,
        "direct_bm25_score": 1.54,
        "norm_direct_bm25": 0.92,
        "direct_coverage": 1.0,
        "norm_synonym_bm25": 0.0,
        "expanded_coverage": 1.0,
    }
    assert classify_hybrid_gate(syn_only_mod, similarity_threshold=0.35) == "corrob_syn+dense"
    assert classify_hybrid_gate(direct_hit, similarity_threshold=0.35) == "direct_bm25+cov"

    cits, _ = build_context_bundle(
        candidates=[syn_only_mod, direct_hit],
        similarity_threshold=0.35,
        max_excerpt_chars=500,
        max_context_chars=2000,
    )
    assert [c["chunk_id"] for c in cits] == ["c_dir", "c_syn"]
    assert [c["citation_id"] for c in cits] == ["C1", "C2"]


def test_incidental_single_word_overlap_at_low_dense_abstains():
    # Simulates "What is my passport number?" hitting "contact numbers" on a small N=4 doc.
    item = {
        "dense_score": 0.0397,
        "direct_bm25_score": 1.1717,
        "norm_direct_bm25": 0.9732,
        "direct_coverage": 0.50,
        "norm_synonym_bm25": 0.0,
        "expanded_coverage": 0.50,
    }
    assert classify_hybrid_gate(item, similarity_threshold=0.35) is None


# ---------- End-to-End 8-Check Equivalent Regression Suite (Synthetic Only) ----------


def test_phase43_end_to_end_regressions_and_controls(app, client):
    class _SpyGemini:
        def __init__(self):
            self.calls: list[str] = []
            self.reply = "Grounded answer [C1]."

        def generate_grounded_answer(self, system_instruction: str, user_content: str) -> str:
            self.calls.append(user_content)
            return self.reply

    emb = _LowDenseEmbedder(dimension=8)
    cfg = ChunkConfig(chunk_size_chars=300, chunk_overlap_chars=30)
    spy = _SpyGemini()
    app.config["EMBEDDER"] = emb
    app.config["CHUNK_CONFIG"] = cfg
    app.config["GEMINI_CLIENT"] = spy
    app.config["RETRIEVAL_SIMILARITY_THRESHOLD"] = 0.35

    token = _create_user_and_token(app, "sub-p43-1", "p43@example.test")
    # 7 synthetic pages mirroring multi-topic resume with heavy synonym noise across pages.
    pages = [
        "SUMMARY\nSoftware engineering student interested in backend career roles, tools, and frameworks.",
        "EDUCATION\nB.Tech Computer Science — Northbridge Institute of Technology (2023 – 2027).",
        "TECHNICAL SKILLS\nLanguages: Python, TypeScript, SQL, C++\nFrameworks: Flask, React, Node.js.",
        "EXPERIENCE\nBackend Ops Intern at Helios Ledger Labs. Work term: Jun 2026 – Aug 2026.",
        "PROJECTS\nGridPulse telemetry tools and frameworks. Role: backend developer. Job simulation.",
        "LEADERSHIP\nJoint Coordinator — NOVA (Network Optimization & Validation Architecture).",
        "CERTIFICATIONS\nCloud Foundations Workshop (2025). Hackathon Finalist for Best Reliability Tooling (2025). Reference contact numbers available upon request.",
    ]
    doc_id = _upload_pdf(client, token, pages, "jordan_p43.pdf")

    # 1-7: Answerable checks MUST pass gate, send the exact direct chunk as [C1], and return grounded.
    cases = [
        ("Nova", 6),
        ("nova", 6),
        ("Where did I intern and what were the dates?", 4),
        ("Which company did I work at?", 4),
        ("Tell me about my work experience", 4),
        ("education", 2),
        ("skills", 3),
    ]
    for q, expected_page in cases:
        r = client.post(
            f"/documents/{doc_id}/chat",
            json={"question": q},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r.status_code == 200
        d = r.get_json()["data"]
        assert d["grounded"] is True, f"False abstention on {q!r}"
        assert d["abstained"] is False
        assert d["citations"][0]["page_number"] == expected_page, f"Wrong [C1] page for {q!r}: {d['citations']}"

    calls_after_ans = len(spy.calls)
    assert calls_after_ans == 7

    # 8: Unanswerable passport (even with "contact numbers" on page 7) & salary/company MUST abstain pre-Gemini.
    for uq in (
        "What is my passport number?",
        "What salary was offered in my employment contract?",
        "Did I work at Acme Quantum Robotics?",
    ):
        ru = client.post(
            f"/documents/{doc_id}/chat",
            json={"question": uq},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert ru.status_code == 200
        du = ru.get_json()["data"]
        assert du["abstained"] is True, f"Gate false acceptance on {uq!r}"
        assert du["grounded"] is False
        assert du["answer"] == ABSTENTION_MESSAGE
        assert du["citations"] == []
    assert len(spy.calls) == calls_after_ans

    # Explicit Gemini ABSTAIN when a query does pass dense/entity retrieval
    spy.reply = "ABSTAIN"
    r_ab = client.post(
        f"/documents/{doc_id}/chat",
        json={"question": "NOVA"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r_ab.status_code == 200
    assert r_ab.get_json()["data"]["abstained"] is True
    assert r_ab.get_json()["data"]["citations"] == []

    # Owner isolation remains strictly enforced
    with app.app_context():
        with pytest.raises(DocumentServiceError) as exc:
            search(
                "other-owner-sub",
                doc_id,
                "skills",
                k=5,
                data_dir=Path(app.config["DATA_DIR"]),
                embedder=emb,
                chunk_config=cfg,
                mode="hybrid",
            )
        assert exc.value.status_code == 404


def test_heading_only_chunk_with_no_content_does_not_boost_synonym():
    # Heading alone without content must not satisfy synonym rescue at low dense.
    docs = ["SKILLS\n", "General overview paragraph with unrelated details."]
    sc = score_chunks_bm25("tools", docs)
    assert sc[0].direct_bm25_score == 0.0
    assert sc[0].direct_coverage == 0.0
    assert passes_hybrid_gate(
        {
            "dense_score": 0.12,
            "direct_bm25_score": sc[0].direct_bm25_score,
            "norm_direct_bm25": sc[0].norm_direct_bm25,
            "direct_coverage": sc[0].direct_coverage,
            "norm_synonym_bm25": sc[0].norm_synonym_bm25,
            "expanded_coverage": sc[0].expanded_coverage,
        },
        similarity_threshold=0.35,
    ) is False
