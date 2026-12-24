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
