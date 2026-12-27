"""Reproducible chunking and embedding retrieval evaluation utilities."""

from dataclasses import dataclass
import json
from pathlib import Path
import time
from typing import Any

import faiss
import numpy as np
import pymupdf

from retrieval.chunker import ChunkConfig, chunk_pages
from retrieval.embedder import BaseEmbedder
from retrieval.lexical import compute_rrf_scores, score_chunks_bm25

EVAL_DIR = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "retrieval_eval"


@dataclass(frozen=True)
class EvalMetrics:
    embedding_model: str
    chunk_size_chars: int
    chunk_overlap_chars: int
    total_chunks: int
    truncation_count: int
    truncation_rate: float
    embed_time_seconds: float
    answerable_count: int
    unanswerable_count: int
    hit_at_5: float
    recall_at_5: float
    answerable_top1_scores: list[float]
    unanswerable_top1_scores: list[float]
    confusable_wrong_scores: list[float]
    correct_hit_scores: list[float]


def generate_corpus_pdfs(output_dir: Path | None = None) -> dict[str, Path]:
    """Generate the version-controlled synthetic PDF evaluation corpus deterministically."""
    target = output_dir if output_dir is not None else EVAL_DIR
    corpus_spec = json.loads((target / "corpus.json").read_text(encoding="utf-8"))
    pdf_dir = target / "pdfs"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    generated: dict[str, Path] = {}

    for doc_spec in corpus_spec["documents"]:
        pdf_path = pdf_dir / doc_spec["filename"]
        doc = pymupdf.open()
        try:
            for page_text in doc_spec["pages"]:
                page = doc.new_page(width=612, height=792)
                if page_text.strip():
                    page.insert_textbox(pymupdf.Rect(54, 54, 558, 738), page_text, fontsize=10.5)
            doc.save(str(pdf_path))
        finally:
            doc.close()
        generated[doc_spec["doc_id"]] = pdf_path
    return generated


def load_eval_dataset(eval_dir: Path | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    target = eval_dir if eval_dir is not None else EVAL_DIR
    corpus = json.loads((target / "corpus.json").read_text(encoding="utf-8"))["documents"]
    questions = json.loads((target / "questions.json").read_text(encoding="utf-8"))["questions"]
    return corpus, questions


def _count_truncated_chunks(chunk_texts: list[str], tokenizer: Any, max_seq_len: int) -> int:
    if tokenizer is None or max_seq_len <= 0:
        return 0
    truncated = 0
    for txt in chunk_texts:
        ids = tokenizer.encode(txt, add_special_tokens=True, truncation=False)
        if len(ids) > max_seq_len:
            truncated += 1
    return truncated


def _score_summary(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"min": None, "mean": None, "median": None, "max": None}
    arr = np.asarray(values, dtype=np.float64)
    return {
        "min": round(float(arr.min()), 4),
        "mean": round(float(arr.mean()), 4),
        "median": round(float(np.median(arr)), 4),
        "max": round(float(arr.max()), 4),
    }


def evaluate_config(
    corpus_docs: list[dict[str, Any]],
    questions: list[dict[str, Any]],
    embedder: BaseEmbedder,
    chunk_config: ChunkConfig,
    k: int = 5,
    tokenizer: Any = None,
    max_seq_len: int = 0,
) -> dict[str, Any]:
    """Run per-document FAISS IndexFlatIP evaluation matching production owner-scoped retrieval."""
    all_chunks = []
    doc_indexes: dict[str, tuple[Any, list[Any]]] = {}

    t0 = time.perf_counter()
    for doc in corpus_docs:
        pages = [
            {"page_number": idx + 1, "extracted_text": text}
            for idx, text in enumerate(doc["pages"])
        ]
        chunks = chunk_pages(
            document_id=doc["doc_id"],
            filename=doc["filename"],
            pages=pages,
            config=chunk_config,
        )
        all_chunks.extend(chunks)
        texts = [c.text for c in chunks]
        vectors = embedder.embed_documents(texts)
        dim = int(vectors.shape[1])
        index = faiss.IndexFlatIP(dim)
        index.add(np.ascontiguousarray(vectors, dtype=np.float32))
        doc_indexes[doc["doc_id"]] = (index, chunks)
    embed_time = time.perf_counter() - t0

    chunk_texts = [c.text for c in all_chunks]
    trunc_count = _count_truncated_chunks(chunk_texts, tokenizer, max_seq_len)
    trunc_rate = (trunc_count / len(all_chunks)) if all_chunks else 0.0

    answerable = [q for q in questions if q["answerable"]]
    unanswerable = [q for q in questions if not q["answerable"]]

    hits = 0
    recall_sum = 0.0
    answerable_top1: list[float] = []
    unanswerable_top1: list[float] = []
    correct_hit_scores: list[float] = []
    wrong_scores: list[float] = []
    per_question: list[dict[str, Any]] = []

    for q in questions:
        doc_id = q["target_doc_id"]
        index, chunks = doc_indexes[doc_id]
        q_vec = np.ascontiguousarray(embedder.embed_query(q["question"]).reshape(1, -1), dtype=np.float32)
        search_k = min(k, len(chunks))
        scores, indices = index.search(q_vec, search_k)

        retrieved: list[tuple[int, float]] = []
        for s, idx in zip(scores[0], indices[0]):
            i = int(idx)
            if 0 <= i < len(chunks):
                retrieved.append((chunks[i].page_number, float(s)))

        top1 = retrieved[0][1] if retrieved else 0.0
        # Deduplicate retrieved physical pages so multiple chunks on one page never inflate metrics.
        retrieved_pages_ordered = list(dict.fromkeys(p for p, _ in retrieved))

        if q["answerable"]:
            expected_pages = set(q["expected_pages"])
            matched_pages = expected_pages.intersection(retrieved_pages_ordered)
            is_hit = len(matched_pages) > 0
            recall = len(matched_pages) / len(expected_pages) if expected_pages else 0.0
            hits += 1 if is_hit else 0
            recall_sum += recall
            answerable_top1.append(top1)
            for page_num, sc in retrieved:
                if page_num in expected_pages:
                    correct_hit_scores.append(sc)
                else:
                    wrong_scores.append(sc)
            per_question.append(
                {
                    "id": q["id"],
                    "answerable": True,
                    "hit": is_hit,
                    "recall": round(recall, 4),
                    "expected_pages": sorted(expected_pages),
                    "retrieved_pages": retrieved_pages_ordered,
                    "top1_score": round(top1, 4),
                }
            )
        else:
            unanswerable_top1.append(top1)
            per_question.append(
                {
                    "id": q["id"],
                    "answerable": False,
                    "retrieved_pages": retrieved_pages_ordered,
                    "top1_score": round(top1, 4),
                }
            )

    hit_at_5 = (hits / len(answerable)) if answerable else 0.0
    recall_at_5 = (recall_sum / len(answerable)) if answerable else 0.0

    return {
        "embedding_model": embedder.model_name,
        "embedding_model_revision": embedder.model_revision,
        "dimension": embedder.dimension,
        "chunk_config": chunk_config.to_dict(),
        "total_chunks": len(all_chunks),
        "truncation_count": trunc_count,
        "truncation_rate": round(trunc_rate, 4),
        "embed_time_seconds": round(embed_time, 3),
        "answerable_count": len(answerable),
        "unanswerable_count": len(unanswerable),
        "hit_at_5": round(hit_at_5, 4),
        "recall_at_5": round(recall_at_5, 4),
        "answerable_top1_summary": _score_summary(answerable_top1),
        "unanswerable_top1_summary": _score_summary(unanswerable_top1),
        "correct_chunk_score_summary": _score_summary(correct_hit_scores),
        "wrong_chunk_score_summary": _score_summary(wrong_scores),
        "per_question": per_question,
    }


def load_synthetic_resume_fixture(eval_dir: Path | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    target = eval_dir if eval_dir is not None else EVAL_DIR
    raw = json.loads((target / "synthetic_resume.json").read_text(encoding="utf-8"))
    doc = {
        "doc_id": raw["doc_id"],
        "filename": raw["filename"],
        "pages": raw["pages"],
    }
    questions = [
        {**q, "target_doc_id": raw["doc_id"]}
        for q in raw["questions"]
    ]
    return doc, questions


def compare_dense_vs_hybrid(
    corpus_docs: list[dict[str, Any]],
    questions: list[dict[str, Any]],
    embedder: BaseEmbedder,
    chunk_config: ChunkConfig,
    *,
    k: int = 5,
    dense_threshold: float = 0.35,
    lexical_min_bm25: float = 1.5,
    lexical_min_coverage: float = 0.5,
    rrf_k: int = 60,
    dense_weight: float = 0.5,
    lexical_weight: float = 0.5,
) -> dict[str, Any]:
    """Compare dense-only vs. hybrid (BM25+ + weighted RRF) on identical docs & queries."""
    doc_data: dict[str, tuple[Any, list[Any], list[str], list[tuple[Any, ...]]]] = {}
    for doc in corpus_docs:
        pages = [
            {"page_number": idx + 1, "extracted_text": text}
            for idx, text in enumerate(doc["pages"])
        ]
        chunks = chunk_pages(doc["doc_id"], doc["filename"], pages, chunk_config)
        texts = [c.text for c in chunks]
        vectors = embedder.embed_documents(texts)
        index = faiss.IndexFlatIP(int(vectors.shape[1]))
        index.add(np.ascontiguousarray(vectors, dtype=np.float32))
        sort_keys = [(c.page_number, c.chunk_index, c.chunk_id) for c in chunks]
        doc_data[doc["doc_id"]] = (index, chunks, texts, sort_keys)

    def _run_mode(mode: str) -> dict[str, Any]:
        answerable = [q for q in questions if q["answerable"]]
        unanswerable = [q for q in questions if not q["answerable"]]

        hits = 0
        recall_sum = 0.0
        chunk_top1_matches = 0
        chunk_top1_total = 0
        false_abstentions = 0
        false_acceptances = 0
        gemini_calls_avoided = 0
        ans_top1_dense: list[float] = []
        unans_top1_dense: list[float] = []
        ans_top1_bm25: list[float] = []
        unans_top1_bm25: list[float] = []
        latencies_ms: list[float] = []
        details: list[dict[str, Any]] = []

        for q in questions:
            index, chunks, texts, sort_keys = doc_data[q["target_doc_id"]]
            t0 = time.perf_counter()
            q_vec = np.ascontiguousarray(embedder.embed_query(q["question"]).reshape(1, -1), dtype=np.float32)
            n = len(chunks)
            dense_scores = [0.0] * n
            scores, indices = index.search(q_vec, n)
            for s, idx in zip(scores[0], indices[0]):
                i = int(idx)
                if 0 <= i < n:
                    dense_scores[i] = float(s)

            if mode == "dense":
                order = sorted(range(n), key=lambda i: (-dense_scores[i], sort_keys[i]))[:k]
                lex_scores = None
                passed = any(dense_scores[i] >= dense_threshold for i in order)
            else:
                lex_scores = score_chunks_bm25(q["question"], texts)
                rrf = compute_rrf_scores(
                    dense_scores,
                    lex_scores,
                    sort_keys,
                    rrf_k=rrf_k,
                    dense_weight=dense_weight,
                    lexical_weight=lexical_weight,
                )
                order = sorted(
                    range(n),
                    key=lambda i: (-rrf[i], -dense_scores[i], -lex_scores[i].bm25_score, sort_keys[i]),
                )[:k]
                passed = any(
                    dense_scores[i] >= dense_threshold
                    or (
                        lex_scores[i].direct_bm25_score >= lexical_min_bm25
                        and lex_scores[i].direct_coverage >= lexical_min_coverage
                    )
                    or (
                        lex_scores[i].direct_coverage >= 0.999
                        and lex_scores[i].norm_direct_bm25 >= 0.70
                    )
                    or (
                        lex_scores[i].direct_coverage >= 0.999
                        and lex_scores[i].direct_bm25_score > 0.0
                        and lex_scores[i].norm_direct_bm25 >= 0.20
                        and dense_scores[i] >= 0.22
                    )
                    or (
                        lex_scores[i].direct_coverage >= lexical_min_coverage
                        and lex_scores[i].norm_direct_bm25 >= 0.70
                        and dense_scores[i] >= 0.15
                    )
                    or (
                        lex_scores[i].expanded_coverage >= 0.999
                        and lex_scores[i].norm_synonym_bm25 >= 0.18
                        and dense_scores[i] >= 0.18
                    )
                    for i in order
                )
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)

            top_i = order[0] if order else None
            top_dense = dense_scores[top_i] if top_i is not None else 0.0
            top_bm25 = lex_scores[top_i].bm25_score if (top_i is not None and lex_scores is not None) else 0.0
            retrieved_pages = list(dict.fromkeys(chunks[i].page_number for i in order))

            if q["answerable"]:
                exp_pages = set(q["expected_pages"])
                matched = exp_pages.intersection(retrieved_pages)
                hits += 1 if matched else 0
                recall_sum += len(matched) / len(exp_pages) if exp_pages else 0.0
                if not passed:
                    false_abstentions += 1
                    gemini_calls_avoided += 1
                ans_top1_dense.append(top_dense)
                ans_top1_bm25.append(top_bm25)

                marker = q.get("expected_chunk_contains")
                chunk_top1_ok = None
                if marker and top_i is not None:
                    chunk_top1_total += 1
                    chunk_top1_ok = marker.lower() in chunks[top_i].text.lower()
                    if chunk_top1_ok:
                        chunk_top1_matches += 1
                details.append(
                    {
                        "id": q["id"],
                        "answerable": True,
                        "hit_at_5": bool(matched),
                        "passed_gate": passed,
                        "top1_chunk_index": chunks[top_i].chunk_index if top_i is not None else None,
                        "top1_dense": round(top_dense, 4),
                        "top1_bm25": round(top_bm25, 4),
                        "top1_contains_expected": chunk_top1_ok,
                    }
                )
            else:
                if passed:
                    false_acceptances += 1
                else:
                    gemini_calls_avoided += 1
                unans_top1_dense.append(top_dense)
                unans_top1_bm25.append(top_bm25)
                details.append(
                    {
                        "id": q["id"],
                        "answerable": False,
                        "passed_gate": passed,
                        "top1_dense": round(top_dense, 4),
                        "top1_bm25": round(top_bm25, 4),
                    }
                )

        return {
            "mode": mode,
            "answerable_count": len(answerable),
            "unanswerable_count": len(unanswerable),
            "hit_at_5": round(hits / len(answerable), 4) if answerable else 0.0,
            "recall_at_5": round(recall_sum / len(answerable), 4) if answerable else 0.0,
            "expected_chunk_top1_accuracy": (
                round(chunk_top1_matches / chunk_top1_total, 4) if chunk_top1_total else None
            ),
            "false_abstentions": false_abstentions,
            "false_acceptances": false_acceptances,
            "gemini_calls_avoided": gemini_calls_avoided,
            "answerable_top1_dense": _score_summary(ans_top1_dense),
            "unanswerable_top1_dense": _score_summary(unans_top1_dense),
            "answerable_top1_bm25": _score_summary(ans_top1_bm25) if mode == "hybrid" else None,
            "unanswerable_top1_bm25": _score_summary(unans_top1_bm25) if mode == "hybrid" else None,
            "mean_retrieval_ms": round(sum(latencies_ms) / len(latencies_ms), 2) if latencies_ms else 0.0,
            "details": details,
        }

    return {
        "chunk_config": chunk_config.to_dict(),
        "gate": {
            "dense_threshold": dense_threshold,
            "lexical_min_bm25": lexical_min_bm25,
            "lexical_min_coverage": lexical_min_coverage,
            "rrf_k": rrf_k,
            "dense_weight": dense_weight,
            "lexical_weight": lexical_weight,
        },
        "dense": _run_mode("dense"),
        "hybrid": _run_mode("hybrid"),
    }
