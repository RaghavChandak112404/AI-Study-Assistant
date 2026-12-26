from pathlib import Path
from typing import Any

import numpy as np

from db import get_chunks_for_document_and_owner, get_document_by_id_and_owner
from document_service import DocumentServiceError
from retrieval.chunker import ChunkConfig
from retrieval.embedder import BaseEmbedder
from retrieval.index_store import IndexRebuildRequiredError, load_document_index
from retrieval.lexical import (
    compute_rrf_scores,
    score_chunks_bm25,
)

MAX_EXCERPT_CHARS = 1200


def search(
    owner_google_sub: str,
    document_id: str,
    query: str,
    k: int = 5,
    *,
    data_dir: Path,
    embedder: BaseEmbedder,
    chunk_config: ChunkConfig | None = None,
    mode: str = "hybrid",
    rrf_k: int = 60,
    dense_weight: float = 0.5,
    lexical_weight: float = 0.5,
) -> list[dict[str, Any]]:
    """Owner-scoped internal retrieval function (no HTTP route, no answer generation).

    Supports:
      - mode="hybrid" (default): weighted Reciprocal Rank Fusion over dense FAISS
        cosine rankings and BM25+ lexical rankings across ALL chunks of the selected
        owned document. Preserves raw dense similarity as both 'score' and 'dense_score'.
      - mode="dense": dense-only FAISS retrieval (kept for evaluation baselines).

    Always verifies ownership BEFORE touching any FAISS index or chunk rows.
    """
    if mode not in ("hybrid", "dense"):
        raise ValueError("mode must be 'hybrid' or 'dense'.")
    if not isinstance(query, str) or not query.strip():
        return []
    if not isinstance(k, int) or isinstance(k, bool) or k <= 0:
        return []

    # Step 1: Verify ownership strictly before accessing index or chunks.
    doc = get_document_by_id_and_owner(document_id, owner_google_sub)
    if doc is None:
        raise DocumentServiceError(
            code="document_not_found",
            message="Document not found.",
            status_code=404,
        )

    if doc.get("index_status") != "ready":
        raise IndexRebuildRequiredError(
            reason_code="index_not_ready",
            message="Document index is not ready for retrieval.",
        )

    chunks = get_chunks_for_document_and_owner(document_id, owner_google_sub)
    if not chunks:
        raise IndexRebuildRequiredError(
            reason_code="chunks_missing",
            message="Document chunks are missing; rebuild required.",
        )

    expected_dim = embedder.dimension
    if expected_dim <= 0:
        # Trigger lazy load for SentenceTransformerEmbedder so dimension/revision are populated.
        query_vec = embedder.embed_query(query)
        expected_dim = int(query_vec.shape[0])
    else:
        query_vec = embedder.embed_query(query)

    loaded = load_document_index(
        data_dir=data_dir,
        owner_google_sub=owner_google_sub,
        document_id=document_id,
        expected_model_name=embedder.model_name,
        expected_dimension=expected_dim,
        expected_chunk_count=len(chunks),
        expected_model_revision=embedder.model_revision,
        expected_document_sha256=doc["sha256"],
        expected_chunker_config_version=chunk_config.config_signature() if chunk_config else None,
    )

    n_chunks = len(chunks)
    q = np.ascontiguousarray(query_vec.reshape(1, -1), dtype=np.float32)

    # Search ALL chunks of this single document so relevant lexical matches missed
    # by dense top-k can enter the hybrid top-k ranking.
    dense_scores = [0.0] * n_chunks
    scores, indices = loaded.index.search(q, n_chunks)
    for raw_score, raw_idx in zip(scores[0], indices[0]):
        idx = int(raw_idx)
        if 0 <= idx < n_chunks:
            dense_scores[idx] = float(raw_score)

    sort_keys = [
        (c["page_number"], c["chunk_index"], c["chunk_id"])
        for c in chunks
    ]

    if mode == "dense":
        order = sorted(range(n_chunks), key=lambda i: (-dense_scores[i], sort_keys[i]))[:k]
        results: list[dict[str, Any]] = []
        for rank, idx in enumerate(order, start=1):
            chunk = chunks[idx]
            text = chunk["text"]
            if len(text) > MAX_EXCERPT_CHARS:
                text = text[:MAX_EXCERPT_CHARS]
            results.append(
                {
                    "chunk_id": chunk["chunk_id"],
                    "document_id": chunk["document_id"],
                    "filename": chunk["filename"],
                    "page_number": chunk["page_number"],
                    "chunk_index": chunk["chunk_index"],
                    "text": text,
                    "score": float(dense_scores[idx]),
                    "dense_score": float(dense_scores[idx]),
                    "retrieval_mode": "dense",
                    "rank": rank,
                }
            )
        return results

    # Hybrid mode: compute BM25+ lexical scores strictly over this document's chunks.
    chunk_texts = [c["text"] for c in chunks]
    lexical_scores = score_chunks_bm25(query, chunk_texts)
    rrf_scores = compute_rrf_scores(
        dense_scores=dense_scores,
        lexical_scores=lexical_scores,
        chunk_sort_keys=sort_keys,
        rrf_k=rrf_k,
        dense_weight=dense_weight,
        lexical_weight=lexical_weight,
    )

    order = sorted(
        range(n_chunks),
        key=lambda i: (
            -rrf_scores[i],
            -dense_scores[i],
            -lexical_scores[i].bm25_score,
            sort_keys[i],
        ),
    )[:k]

    results = []
    for rank, idx in enumerate(order, start=1):
        chunk = chunks[idx]
        text = chunk["text"]
        if len(text) > MAX_EXCERPT_CHARS:
            text = text[:MAX_EXCERPT_CHARS]
        lex = lexical_scores[idx]
        results.append(
            {
                "chunk_id": chunk["chunk_id"],
                "document_id": chunk["document_id"],
                "filename": chunk["filename"],
                "page_number": chunk["page_number"],
                "chunk_index": chunk["chunk_index"],
                "text": text,
                # Keep raw dense similarity intact on 'score' for backwards compatibility.
                "score": float(dense_scores[idx]),
                "dense_score": float(dense_scores[idx]),
                "lexical_score": float(lex.bm25_score),
                "lexical_coverage": float(lex.coverage),
                "direct_bm25_score": float(lex.direct_bm25_score),
                "norm_direct_bm25": float(lex.norm_direct_bm25),
                "direct_coverage": float(lex.direct_coverage),
                "synonym_bm25_score": float(lex.synonym_bm25_score),
                "norm_synonym_bm25": float(lex.norm_synonym_bm25),
                "expanded_coverage": float(lex.expanded_coverage),
                "matched_terms": int(lex.matched_terms),
                "matched_direct_terms": int(lex.matched_direct_terms),
                "matched_synonym_terms": int(lex.matched_synonym_terms),
                "total_query_terms": int(lex.total_query_terms),
                "rrf_score": float(rrf_scores[idx]),
                "retrieval_mode": "hybrid",
                "rank": rank,
            }
        )
    return results
