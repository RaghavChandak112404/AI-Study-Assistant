"""Offline tests for Backend Phase: study intelligence intent/mode layer,
broad document coverage, provenance preservation, honest general explanations,
contextual follow-ups, and strict factual QA abstention preservation.
"""

import io

from flask_jwt_extended import create_access_token
import pymupdf
import pytest

from db import upsert_google_user
from gemini_client import GeminiClientError
from retrieval.chunker import ChunkConfig
from retrieval.embedder import FakeDeterministicEmbedder
from study_modes import (
    MODE_COMPARISON,
    MODE_EXAMPLE,
    MODE_EXPLANATION,
    MODE_FACTUAL_QA,
    MODE_FLASHCARDS,
    MODE_FOLLOWUP,
    MODE_NOTES,
    MODE_QUIZ,
    MODE_SUMMARY,
    MODE_SYNTHESIS,
    classify_intent,
    select_broad_document_chunks,
)


def _make_multipage_pdf(pages: list[str]) -> bytes:
    doc = pymupdf.open()
    try:
        for text in pages:
            page = doc.new_page()
            page.insert_textbox(pymupdf.Rect(54, 54, 558, 738), text, fontsize=10.5)
        return doc.tobytes()
    finally:
        doc.close()


class _RecordingGemini:
    def __init__(self, reply="Default grounded response [C1].", error=None):
        self.reply = reply
        self.error = error
        self.calls = []

    def generate_grounded_answer(
        self, system_instruction: str, user_content: str, *, max_output_tokens=None
    ) -> str:
        self.calls.append(
            {
                "system_instruction": system_instruction,
                "user_content": user_content,
                "max_output_tokens": max_output_tokens,
            }
        )
        if self.error is not None:
            raise self.error
        return self.reply(system_instruction, user_content) if callable(self.reply) else self.reply


def _setup_user_and_doc(app, client, sub: str, pages: list[str], filename: str = "study_guide.pdf"):
    with app.app_context():
        upsert_google_user(google_sub=sub, email=f"{sub}@example.test", name=f"User {sub}")
        token = create_access_token(identity=sub)
    app.config["EMBEDDER"] = FakeDeterministicEmbedder(dimension=32)
    app.config["CHUNK_CONFIG"] = ChunkConfig(500, 50)
    up = client.post(
        "/documents",
        data={"file": (io.BytesIO(_make_multipage_pdf(pages)), filename)},
        content_type="multipart/form-data",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert up.status_code == 201
    doc_id = up.get_json()["data"]["document"]["id"]
    return token, doc_id


# ---------- Intent Classification Matrix ----------


@pytest.mark.parametrize(
    "question,expected_mode",
    [
        ("What are the main topics covered in this document?", MODE_SUMMARY),
        ("Please summarise the whole document", MODE_SUMMARY),
        ("Give me a quick overview and key findings", MODE_SUMMARY),
        ("Make structured revision notes for exam prep", MODE_NOTES),
        ("List the key takeaways as study notes", MODE_NOTES),
        ("Quiz me with 5 practice questions", MODE_QUIZ),
        ("Generate MCQs from this PDF", MODE_QUIZ),
        ("Create flashcards for these concepts", MODE_FLASHCARDS),
        ("Give me Q&A study cards", MODE_FLASHCARDS),
        ("Compare collaborative filtering and content-based filtering", MODE_COMPARISON),
        ("What are the pros and cons of FAISS vs exact search?", MODE_COMPARISON),
        ("Synthesize the main argument across sections 1 and 3", MODE_SYNTHESIS),
        ("What is the relationship between chapter 2 and chapter 4?", MODE_SYNTHESIS),
        ("Give me a real-world example of profile injection", MODE_EXAMPLE),
        ("Explain gradient descent with an analogy", MODE_EXAMPLE),
        ("Explain backpropagation simply for a beginner", MODE_EXPLANATION),
        ("Walk me through how cosine similarity works step by step", MODE_EXPLANATION),
        ("What is my passport number?", MODE_FACTUAL_QA),
        ("Where did I intern and what were the dates?", MODE_FACTUAL_QA),
        ("When did the conference take place?", MODE_FACTUAL_QA),
    ],
)
def test_intent_classification_selects_expected_mode(question, expected_mode):
    decision = classify_intent(question)
    assert decision.mode == expected_mode


def test_explanation_depth_hints_and_document_only_flag():
    assert classify_intent("Explain attention simply").depth_hint == "simple"
    assert classify_intent("Explain attention in depth").depth_hint == "deep"
    assert classify_intent("Break down attention step by step").depth_hint == "step_by_step"

    doc_only = classify_intent("According to the document, explain quantum tunneling")
    assert doc_only.mode == MODE_EXPLANATION
    assert doc_only.document_only is True

    edu = classify_intent("Explain quantum tunneling simply")
    assert edu.mode == MODE_EXPLANATION
    assert edu.document_only is False


@pytest.mark.parametrize(
    "followup,expected_effective",
    [
        ("why?", MODE_SUMMARY),
        ("explain that more simply", MODE_EXPLANATION),
        ("go deeper", MODE_EXPLANATION),
        ("give an example", MODE_EXAMPLE),
        ("what is the difference?", MODE_SUMMARY),
    ],
)
def test_contextual_followups_resolve_with_history(followup, expected_effective):
    history = [
        {"role": "user", "content": "Summarize collaborative filtering", "status": "ok"},
        {
            "role": "assistant",
            "content": "Collaborative filtering predicts ratings using user similarity [C1].",
            "status": "grounded",
            "mode": MODE_SUMMARY,
            "resolved_mode": MODE_SUMMARY,
        },
    ]
    decision = classify_intent(followup, history=history)
    assert decision.mode == MODE_FOLLOWUP
    assert decision.is_followup is True
    assert decision.effective_mode == expected_effective
    assert "collaborative filtering" in decision.retrieval_query.lower()


# ---------- Broad Sampling & Coverage Disclosure ----------


def test_broad_sampling_covers_start_middle_end_and_discloses_truncation():
    chunks = [
        {
            "chunk_id": f"c-{p}",
            "document_id": "d1",
            "filename": "long_book.pdf",
            "page_number": p,
            "chunk_index": 0,
            "text": f"Page {p} discusses topic {p}. " * 25,
        }
        for p in range(1, 21)
    ]
    sampled, coverage = select_broad_document_chunks(
        chunks, max_excerpt_chars=500, max_context_chars=2600
    )
    pages_picked = [c["page_number"] for c in sampled]
    assert 1 in pages_picked
    assert 20 in pages_picked
    assert coverage["truncated"] is True
    assert coverage["complete"] is False
    assert coverage["pages_total"] == 20
    assert coverage["chunks_total"] == 20
    assert coverage["chunks_sent"] == len(sampled)
    assert coverage["disclosure"] is not None
    assert "Sampled" in coverage["disclosure"]


def test_broad_sampling_marks_complete_when_document_fits_budget():
    chunks = [
        {
            "chunk_id": f"c-{p}",
            "document_id": "d1",
            "filename": "short.pdf",
            "page_number": p,
            "chunk_index": 0,
            "text": f"Short notes on page {p}.",
        }
        for p in range(1, 4)
    ]
    sampled, coverage = select_broad_document_chunks(
        chunks, max_excerpt_chars=900, max_context_chars=14000
    )
    assert len(sampled) == 3
    assert coverage["complete"] is True
    assert coverage["truncated"] is False
    assert coverage["disclosure"] is None


# ---------- End-to-End Study Modes via /documents/<id>/chat ----------


def test_summary_notes_quiz_flashcards_use_broad_coverage_and_preserve_pages(app, client):
    pages = [
        "Introduction to Recommender Systems. Collaborative filtering uses historical ratings.",
        "Shilling Attacks and Profile Injection. Attackers insert filler items alongside target items.",
        "Detection and Robustness. Statistical anomaly checks reduce prediction shift.",
    ]
    token, doc_id = _setup_user_and_doc(app, client, "study-u1", pages, "recsys.pdf")
    fake = _RecordingGemini(
        reply=lambda _sys, _usr: (
            "### Overview\n"
            "- Recommender systems rely on ratings [C1].\n"
            "- Shilling attacks use filler items [C2].\n"
            "- Detection limits prediction shift [C3]. [C99]"
        )
    )
    app.config["GEMINI_CLIENT"] = fake

    for prompt, expected_mode in [
        ("What are the main topics covered in this document?", MODE_SUMMARY),
        ("Create revision notes", MODE_NOTES),
        ("Quiz me on this PDF", MODE_QUIZ),
        ("Generate flashcards from this document", MODE_FLASHCARDS),
        ("Synthesize how sections 1 through 3 connect", MODE_SYNTHESIS),
    ]:
        res = client.post(
            f"/documents/{doc_id}/chat",
            json={"question": prompt},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res.status_code == 200
        data = res.get_json()["data"]
        assert data["mode"] == expected_mode
        assert data["grounded"] is True
        assert data["abstained"] is False
        assert data["coverage"]["pages_total"] == 3
        assert data["coverage"]["pages_covered"] == 3
        # Invented [C99] stripped; real citations map to pages 1, 2, 3.
        assert "[C99]" not in data["answer"]
        assert [c["page_number"] for c in data["citations"]] == [1, 2, 3]
        assert fake.calls[-1]["max_output_tokens"] == app.config["CHAT_STUDY_MAX_OUTPUT_TOKENS"]


def test_general_explanation_allowed_when_educational_and_blocked_when_doc_only(app, client):
    pages = ["Classical Sorting Algorithms. Merge sort runs in O(n log n) time using divide and conquer."]
    token, doc_id = _setup_user_and_doc(app, client, "study-u2", pages, "sorting.pdf")

    # Force strict zero-hit threshold so educational vs doc-only distinction is crystal clear.
    app.config["RETRIEVAL_SIMILARITY_THRESHOLD"] = 0.99

    fake = _RecordingGemini(
        reply=(
            "Your document does not appear to cover this directly.\n\n"
            "### Additional explanation\n"
            "Photosynthesis converts sunlight into chemical energy inside chloroplasts."
        )
    )
    app.config["GEMINI_CLIENT"] = fake

    # Educational question -> allowed general explanation, NO fabricated citations!
    edu_res = client.post(
        "/documents/%(id)s/chat" % {"id": doc_id},
        json={"question": "Explain photosynthesis simply"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert edu_res.status_code == 200
    edu_data = edu_res.get_json()["data"]
    assert edu_data["mode"] == MODE_EXPLANATION
    assert edu_data["has_general_explanation"] is True
    assert edu_data["grounded"] is False
    assert edu_data["abstained"] is False
    assert edu_data["citations"] == []

    # Explicit document-only request -> MUST abstain without calling Gemini!
    calls_before = len(fake.calls)
    doc_only_res = client.post(
        f"/documents/{doc_id}/chat",
        json={"question": "According to the document, explain photosynthesis"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert doc_only_res.status_code == 200
    doc_only_data = doc_only_res.get_json()["data"]
    assert doc_only_data["abstained"] is True
    assert doc_only_data["grounded"] is False
    assert doc_only_data["citations"] == []
    assert len(fake.calls) == calls_before


def test_passport_factual_question_still_abstains_strictly(app, client):
    pages = ["Technical Skills: Python, Flask, SQL. Experience: Software Intern, Summer 2024."]
    token, doc_id = _setup_user_and_doc(app, client, "study-u3", pages, "resume_synth.pdf")
    app.config["RETRIEVAL_SIMILARITY_THRESHOLD"] = 0.90
    fake = _RecordingGemini(reply="Should not be called.")
    app.config["GEMINI_CLIENT"] = fake

    res = client.post(
        f"/documents/{doc_id}/chat",
        json={"question": "What is my passport number?"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 200
    data = res.get_json()["data"]
    assert data["mode"] == MODE_FACTUAL_QA
    assert data["abstained"] is True
    assert data["grounded"] is False
    assert data["citations"] == []
    assert len(fake.calls) == 0


def test_large_document_summary_discloses_incomplete_coverage(app, client):
    pages = [f"Chapter {i}. Detailed technical content for section {i}. " * 14 for i in range(1, 13)]
    token, doc_id = _setup_user_and_doc(app, client, "study-u4", pages, "handbook.pdf")
    app.config["CHAT_STUDY_MAX_CONTEXT_CHARS"] = 2200
    fake = _RecordingGemini(reply="Key findings span early and late chapters [C1] [C2].")
    app.config["GEMINI_CLIENT"] = fake

    res = client.post(
        f"/documents/{doc_id}/chat",
        json={"question": "Summarize the entire document"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 200
    data = res.get_json()["data"]
    assert data["coverage"]["truncated"] is True
    assert data["coverage"]["complete"] is False
    assert data["coverage"]["disclosure"]
    assert "representative sample" in fake.calls[0]["system_instruction"].lower()


def test_gemini_rate_limit_failure_is_honest_and_does_not_poison_followup_context(app, client):
    pages = ["Gradient descent updates model weights iteratively using learning rate eta."]
    token, doc_id = _setup_user_and_doc(app, client, "study-u5", pages, "ml.pdf")

    # Turn 1 succeeds
    app.config["GEMINI_CLIENT"] = _RecordingGemini(reply="Gradient descent minimizes loss [C1].")
    r1 = client.post(
        f"/documents/{doc_id}/chat",
        json={"question": "Summarize this document"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r1.status_code == 200

    # Turn 2 hits Gemini rate limit (429)
    app.config["GEMINI_CLIENT"] = _RecordingGemini(
        error=GeminiClientError("GEMINI_RATE_LIMITED", "Rate limited.", 429)
    )
    r2 = client.post(
        f"/documents/{doc_id}/chat",
        json={"question": "Explain that more simply"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r2.status_code == 429
    assert r2.get_json()["error"]["code"] == "GEMINI_RATE_LIMITED"

    # Turn 3 follow-up succeeds and receives Turn 1 (NOT the 429 error text!) in conversation history.
    ok_gemini = _RecordingGemini(reply="Simply put, it steps downhill toward lower error [C1].")
    app.config["GEMINI_CLIENT"] = ok_gemini
    r3 = client.post(
        f"/documents/{doc_id}/chat",
        json={"question": "why?"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r3.status_code == 200
    d3 = r3.get_json()["data"]
    assert d3["mode"] == MODE_FOLLOWUP
    prompt_sent = ok_gemini.calls[0]["user_content"]
    assert "Gradient descent minimizes loss" in prompt_sent
    assert "Rate limited." not in prompt_sent
