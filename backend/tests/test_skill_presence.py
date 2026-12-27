"""Offline Phase 5.5.3 tests: skill-presence paraphrases, third-person refs, negative controls & metrics."""

import io
from pathlib import Path

from flask_jwt_extended import create_access_token
import pymupdf

from chat_service import (
    ABSTENTION_MESSAGE,
    SYSTEM_INSTRUCTION,
    answer_document_question,
    classify_hybrid_gate,
    validate_answer_and_citations,
)
from db import upsert_google_user
from retrieval.chunker import ChunkConfig
from retrieval.embedder import FakeDeterministicEmbedder
from retrieval.lexical import extract_query_terms, score_chunks_bm25, tokenize_text

SYNTHETIC_RESUME_PAGES = [
    (
        "JORDAN RIVERA\n"
        "jordan.rivera@example.test | github.com/jordan-rivera-example\n"
        "SUMMARY\n"
        "Computer science student building backend APIs and applied Python tools."
    ),
    (
        "EDUCATION\n"
        "B.Tech in Computer Science — Northbridge Institute of Technology (2023 – 2027)\n"
        "TECHNICAL SKILLS\n"
        "Languages: Python, Java, C++, SQL, C#, .NET\n"
        "Frameworks: React, Flask, Node.js\n"
        "Tools: Git, Linux"
    ),
    (
        "EXPERIENCE\n"
        "Software Engineering Intern — Helios Ledger Labs (Jun 2026 – Aug 2026)\n"
        "• Built automated Python validation scripts and REST endpoints in Flask."
    ),
    (
        "PROJECTS\n"
        "DocTrace Study Workspace | Python, Flask, React, Git\n"
        "• Implemented document parsing and test pipelines."
    ),
    (
        "CERTIFICATIONS\n"
        "Cloud Foundations Workshop (2025)\n"
        "HackNorth Finalist — Best Reliability Tooling (2025)"
    ),
]


def _make_pdf_bytes(pages: list[str]) -> bytes:
    doc = pymupdf.open()
    try:
        for text in pages:
            page = doc.new_page()
            page.insert_textbox(pymupdf.Rect(54, 54, 558, 738), text, fontsize=10.5)
        return doc.tobytes()
    finally:
        doc.close()


def _create_user_and_token(app, sub: str, email: str = "sp@example.test") -> str:
    with app.app_context():
        upsert_google_user(google_sub=sub, email=email, name=f"User {sub}")
        return create_access_token(identity=sub)


def _upload_synthetic_resume(client, token: str) -> str:
    resp = client.post(
        "/documents",
        data={"file": (io.BytesIO(_make_pdf_bytes(SYNTHETIC_RESUME_PAGES)), "synthetic_resume_553.pdf")},
        content_type="multipart/form-data",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 201
    return resp.get_json()["data"]["document"]["id"]


# ---------- Normalization & Intent Distinction ----------


def test_skill_presence_normalization_preserves_tech_tokens_and_depth_markers():
    # Skill-presence paraphrases & third-person references reduce cleanly to the named tech
    for q in (
        "does he has knowledge about python",
        "Does he have knowledge of Python?",
        "Does she know Python?",
        "Is the candidate familiar with Python?",
        "Is Python part of his skill set?",
        "Does this person possess Python skills?",
        "Is the applicant knowledgeable about Python?",
        "Can they work with Python?",
    ):
        assert extract_query_terms(q) == ["python"], f"Unexpected terms for {q!r}"

    # Tech tokens preserved verbatim (including .NET, C++, C#, Node.js)
    assert extract_query_terms("Does he know C++?") == ["c++"]
    assert extract_query_terms("Is she familiar with C#?") == ["c#"]
    assert extract_query_terms("Can the applicant work with .NET?") == [".net"]
    assert extract_query_terms("Does he possess Node.js skills?") == ["node.js"]
    assert ".net" in tokenize_text("Frameworks: ASP .NET, Node.js, C++, C#")

    # Depth / duration / expert markers MUST stay intact (not stripped as presence framing!)
    assert "years" in extract_query_terms("How many years of Python experience does he have?")
    assert "expert" in extract_query_terms("Is he an expert in Python?")
    assert "expert" in extract_query_terms("Is he an expert in Kubernetes?")

    # Section queries MUST keep section nouns intact
    assert "skills" in extract_query_terms("skills")
    assert "skills" in extract_query_terms("Which technical skills are mentioned?")
    assert "languages" in extract_query_terms("What programming languages are listed?")

    # Negative control unchanged
    assert extract_query_terms("What is his passport number?") == ["passport", "number"]


def test_corrob_full_direct_clause_requires_semantic_agreement_and_discriminative_idf():
    # Multi-section skill (e.g. Python in 3/7 chunks: norm_direct=0.453, dense=0.29) passes!
    assert (
        classify_hybrid_gate(
            {
                "dense_score": 0.29,
                "direct_bm25_score": 0.76,
                "norm_direct_bm25": 0.453,
                "direct_coverage": 1.0,
                "norm_synonym_bm25": 0.0,
                "expanded_coverage": 1.0,
            },
            similarity_threshold=0.35,
        )
        == "corrob_full_direct+dense"
    )

    # Low dense (< 0.22) does NOT pass corrob_full_direct+dense
    assert (
        classify_hybrid_gate(
            {
                "dense_score": 0.14,
                "direct_bm25_score": 0.76,
                "norm_direct_bm25": 0.453,
                "direct_coverage": 1.0,
                "norm_synonym_bm25": 0.0,
                "expanded_coverage": 1.0,
            },
            similarity_threshold=0.35,
        )
        is None
    )

    # Ubiquitous generic word appearing in every chunk (low norm_direct < 0.35) does NOT pass
    assert (
        classify_hybrid_gate(
            {
                "dense_score": 0.29,
                "direct_bm25_score": 0.12,
                "norm_direct_bm25": 0.07,
                "direct_coverage": 1.0,
                "norm_synonym_bm25": 0.0,
                "expanded_coverage": 1.0,
            },
            similarity_threshold=0.35,
        )
        is None
    )

    # Absent skill / passport (zero direct coverage) does NOT pass
    assert (
        classify_hybrid_gate(
            {
                "dense_score": 0.21,
                "direct_bm25_score": 0.0,
                "norm_direct_bm25": 0.0,
                "direct_coverage": 0.0,
                "norm_synonym_bm25": 0.0,
                "expanded_coverage": 0.0,
            },
            similarity_threshold=0.35,
        )
        is None
    )


def test_prompt_encodes_narrow_skill_presence_policy():
    low = SYSTEM_INSTRUCTION.lower()
    assert "listed in the technical skills" in low or "listed in a section" in low
    assert "do not infer proficiency" in low
    assert "third-person" in low
    assert "abstain" in low


# ---------- Mocked Gemini Citation & Grounding Edge Cases ----------


def test_citation_validation_matrix_mocked_gemini():
    supplied = [
        {
            "citation_id": "C1",
            "chunk_id": "chk_skills",
            "document_id": "doc_1",
            "filename": "synthetic_resume_553.pdf",
            "page_number": 2,
            "excerpt": "TECHNICAL SKILLS: Python, Java, C++, SQL",
            "score": 0.42,
        }
    ]
    # Valid grounded answer with [C1]
    ans, g, ab, cits = validate_answer_and_citations("Yes. Python is listed in Technical Skills [C1].", supplied)
    assert g is True and ab is False and len(cits) == 1 and cits[0]["page_number"] == 2

    # Valid explicit abstention
    _, g, ab, cits = validate_answer_and_citations("ABSTAIN", supplied)
    assert g is False and ab is True and cits == []

    # Missing citation -> conservatively abstains
    _, g, ab, cits = validate_answer_and_citations("Yes, Python is listed in Technical Skills.", supplied)
    assert g is False and ab is True and cits == []

    # Invented citation [C9] -> stripped, abstains
    _, g, ab, cits = validate_answer_and_citations("Yes, Python is listed [C9].", supplied)
    assert g is False and ab is True and cits == []

    # Incorrect mixed citations ([C1] valid, [C9] invalid) -> keeps only valid [C1]
    ans, g, ab, cits = validate_answer_and_citations("Python is listed [C1] and expert [C9].", supplied)
    assert g is True and ab is False and [c["citation_id"] for c in cits] == ["C1"] and "[C9]" not in ans


# ---------- Deterministic Paraphrase Suite + Metrics ----------


def test_paraphrase_regression_and_negative_controls_metrics(app, client):
    import numpy as np
    from retrieval.embedder import BaseEmbedder, normalize_vectors

    class _KeywordAwareMockEmbedder(BaseEmbedder):
        """Deterministic offline mock reflecting MiniLM's moderate dense score (~0.30) on topic overlap."""

        def __init__(self, dimension: int = 16):
            self.model_name = "fake/skill-presence-mock-v1"
            self.model_revision = "rev-1"
            self.dimension = dimension
            self.normalize = True
            self._terms = ("python", "java", "c++", "sql", "react", "flask", "git", "education", "intern", "skills", "languages", "project")

        def _vec(self, text: str) -> np.ndarray:
            low = text.lower()
            v = np.zeros(self.dimension, dtype=np.float32)
            for idx, t in enumerate(self._terms):
                if t in low:
                    v[idx % self.dimension] += 1.0
            if not np.any(v):
                v[self.dimension - 1] = 1.0
            return v

        def embed_documents(self, texts):
            return normalize_vectors(np.vstack([self._vec(t) for t in texts]), expected_dim=self.dimension)

        def embed_query(self, text):
            v = self._vec(text)
            if not np.any(v):
                v[self.dimension - 1] = 1.0
            return normalize_vectors(v.reshape(1, -1), expected_dim=self.dimension)[0]

    class _PolicyGemini:
        """Mocked Gemini adhering strictly to Rule 7 (no live API calls)."""

        def __init__(self):
            self.calls = 0

        def generate_grounded_answer(self, system_instruction: str, user_content: str) -> str:
            self.calls += 1
            q_part = user_content.split("<question>")[-1].split("</question>")[0].lower()
            if any(w in q_part for w in ("years", "expert", "proficiency", "kubernetes", "passport")):
                return "ABSTAIN"
            return "Yes. The requested information is listed in the document [C1]."

    emb = _KeywordAwareMockEmbedder(dimension=16)
    cfg = ChunkConfig(chunk_size_chars=400, chunk_overlap_chars=40)
    gem = _PolicyGemini()
    app.config["EMBEDDER"] = emb
    app.config["CHUNK_CONFIG"] = cfg
    app.config["GEMINI_CLIENT"] = gem
    app.config["RETRIEVAL_SIMILARITY_THRESHOLD"] = 0.999  # force lexical/corrob gate clauses to carry every query

    token = _create_user_and_token(app, "sub-sp-eval")
    doc_id = _upload_synthetic_resume(client, token)

    answerable = [
        ("does he has knowledge about python", 2),
        ("Does he know Python?", 2),
        ("Is the candidate familiar with Python?", 2),
        ("Is Python part of his skill set?", 2),
        ("Does this person possess Python skills?", 2),
        ("Is the applicant knowledgeable about Python?", 2),
        ("Can she work with Java?", 2),
        ("Does they know C++?", 2),
        ("Is he familiar with Flask?", 2),
        ("What programming languages are listed?", 2),
        ("Which technical skills are mentioned?", 2),
        ("education", 2),
        ("Where did he intern and what were the dates?", 3),
        ("Which project uses React?", 4),
    ]
    unanswerable = [
        "Does he have a passport?",
        "What is his passport number?",
        "How many years of professional Python experience does he have?",
        "Is he an expert in Python?",
        "Does he know Kubernetes?",
    ]

    ans_ok = 0
    false_abst = 0
    valid_cits = 0
    factual_answers = 0

    for q, _exp_page in answerable:
        r = client.post(
            f"/documents/{doc_id}/chat",
            json={"question": q},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r.status_code == 200
        d = r.get_json()["data"]
        if d["grounded"] and not d["abstained"]:
            factual_answers += 1
            ans_ok += 1
            if d["citations"] and d["citations"][0]["page_number"] >= 1:
                valid_cits += 1
        else:
            false_abst += 1

    unans_ok = 0
    false_acc = 0
    for uq in unanswerable:
        r = client.post(
            f"/documents/{doc_id}/chat",
            json={"question": uq},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r.status_code == 200
        d = r.get_json()["data"]
        if d["abstained"] and not d["grounded"] and d["citations"] == []:
            unans_ok += 1
        else:
            false_acc += 1

    fa_rate = false_abst / len(answerable)
    facc_rate = false_acc / len(unanswerable)
    cit_valid_rate = (valid_cits / factual_answers) if factual_answers else 0.0

    # Must answer Python/skill/section paraphrases with valid citations & zero false acceptances
    assert false_acc == 0, f"Unexpected false acceptance(s): {false_acc}/{len(unanswerable)}"
    assert facc_rate == 0.0
    assert cit_valid_rate == 1.0
    assert ans_ok >= 12, f"Too many false abstentions: {false_abst}/{len(answerable)} (fa_rate={fa_rate:.2f})"

    # Explicitly confirm BM25+ direct score for 'python' is identical across all pronoun variants
    texts = SYNTHETIC_RESUME_PAGES
    base = score_chunks_bm25("Does he know Python?", texts)
    for variant in ("Does she know Python?", "Does they know Python?", "Does the candidate know Python?"):
        assert score_chunks_bm25(variant, texts) == base
