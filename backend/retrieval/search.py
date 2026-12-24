from pathlib import Path
from typing import Any

import numpy as np

from db import get_chunks_for_document_and_owner, get_document_by_id_and_owner
from document_service import DocumentServiceError
from retrieval.chunker import ChunkConfig
from retrieval.embedder import BaseEmbedder
from retrieval.index_store import IndexRebuildRequiredError, load_document_index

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
) -> list[dict[str, Any]]:
    """Owner-scoped internal retrieval function (no HTTP route, no answer generation).

    Always verifies ownership BEFORE touching any FAISS index or chunk rows.
    """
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

    q = np.ascontiguousarray(query_vec.reshape(1, -1), dtype=np.float32)
    search_k = min(k, len(chunks))
    scores, indices = loaded.index.search(q, search_k)

    candidates: list[dict[str, Any]] = []
    for raw_score, raw_idx in zip(scores[0], indices[0]):
        idx = int(raw_idx)
        if idx < 0 or idx >= len(chunks):
            continue
        chunk = chunks[idx]
        text = chunk["text"]
        if len(text) > MAX_EXCERPT_CHARS:
            text = text[:MAX_EXCERPT_CHARS]
        candidates.append(
            {
                "chunk_id": chunk["chunk_id"],
                "document_id": chunk["document_id"],
                "filename": chunk["filename"],
                "page_number": chunk["page_number"],
                "chunk_index": chunk["chunk_index"],
                "text": text,
                "score": float(raw_score),
            }
        )

    # Deterministic tie-breaking: highest score first, then page, chunk_index, chunk_id.
    candidates.sort(
        key=lambda r: (-r["score"], r["page_number"], r["chunk_index"], r["chunk_id"])
    )

    for rank, item in enumerate(candidates, start=1):
        item["rank"] = rank
    return candidates
