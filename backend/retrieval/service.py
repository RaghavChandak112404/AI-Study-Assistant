import logging
from pathlib import Path
import sqlite3
from typing import Any

from db import (
    clear_document_chunks_and_index_state,
    get_chunks_for_document_and_owner,
    get_document_by_id_and_owner,
    get_document_pages_by_owner,
    list_documents_by_owner,
    replace_document_chunks_and_mark_indexed,
    update_document_index_state,
)
from document_service import DocumentServiceError
from retrieval.chunker import ChunkConfig, chunk_pages
from retrieval.embedder import BaseEmbedder
from retrieval.index_store import (
    IndexRebuildRequiredError,
    delete_document_index,
    load_document_index,
    save_document_index,
)

logger = logging.getLogger(__name__)


def _check_existing_valid_index(
    doc: dict[str, Any],
    owner_google_sub: str,
    data_dir: Path,
    embedder: BaseEmbedder,
    chunk_config: ChunkConfig,
) -> bool:
    if doc.get("index_status") != "ready":
        return False
    chunks = get_chunks_for_document_and_owner(doc["id"], owner_google_sub)
    if not chunks:
        return False
    # Only skip load check if dimension is already known; otherwise don't force model load just to compare.
    if embedder.dimension <= 0:
        return (
            doc.get("embedding_model_name") == embedder.model_name
            and doc.get("chunker_config_version") == chunk_config.config_signature()
            and doc.get("chunk_count") == len(chunks)
        )
    try:
        load_document_index(
            data_dir=data_dir,
            owner_google_sub=owner_google_sub,
            document_id=doc["id"],
            expected_model_name=embedder.model_name,
            expected_dimension=embedder.dimension,
            expected_chunk_count=len(chunks),
            expected_model_revision=embedder.model_revision,
            expected_document_sha256=doc["sha256"],
            expected_chunker_config_version=chunk_config.config_signature(),
        )
        return True
    except IndexRebuildRequiredError:
        return False


def index_document_for_owner(
    owner_google_sub: str,
    document_id: str,
    data_dir: Path,
    embedder: BaseEmbedder,
    chunk_config: ChunkConfig | None = None,
    force_rebuild: bool = False,
) -> dict[str, Any]:
    """Chunk, embed, persist FAISS index + manifest, and store chunks for one owned document.

    On failure, keeps the PDF and extracted document_pages intact so the Library remains usable,
    cleans partial index/chunk artifacts, and records index_status='failed'.
    """
    cfg = chunk_config if chunk_config is not None else ChunkConfig()

    doc = get_document_by_id_and_owner(document_id, owner_google_sub)
    if doc is None:
        raise DocumentServiceError(
            code="document_not_found",
            message="Document not found.",
            status_code=404,
        )

    if doc["status"] != "ready":
        raise DocumentServiceError(
            code="document_not_ready",
            message="Document extraction is not ready for indexing.",
            status_code=409,
        )

    if not force_rebuild and _check_existing_valid_index(
        doc, owner_google_sub, data_dir, embedder, cfg
    ):
        return {"status": "skipped", "document_id": document_id, "chunk_count": doc["chunk_count"]}

    update_document_index_state(
        document_id=document_id,
        owner_google_sub=owner_google_sub,
        index_status="indexing",
        index_error_code=None,
        index_error_message=None,
    )

    try:
        pages = get_document_pages_by_owner(document_id, owner_google_sub)
        chunks = chunk_pages(
            document_id=document_id,
            filename=doc["original_filename"],
            pages=pages,
            config=cfg,
        )
        if not chunks:
            raise ValueError("No chunks produced from document pages.")

        texts = [c.text for c in chunks]
        vectors = embedder.embed_documents(texts)
        dim = int(vectors.shape[1])

        save_document_index(
            data_dir=data_dir,
            owner_google_sub=owner_google_sub,
            document_id=document_id,
            document_sha256=doc["sha256"],
            vectors=vectors,
            embedding_model_name=embedder.model_name,
            embedding_model_revision=embedder.model_revision,
            vector_dimension=dim,
            chunker_config_version=cfg.config_signature(),
            chunk_count=len(chunks),
            normalized=True,
        )

        replace_document_chunks_and_mark_indexed(
            document_id=document_id,
            owner_google_sub=owner_google_sub,
            chunks=chunks,
            embedding_model_name=embedder.model_name,
            embedding_model_revision=embedder.model_revision,
            chunker_config_version=cfg.config_signature(),
        )
        return {
            "status": "indexed",
            "document_id": document_id,
            "chunk_count": len(chunks),
            "embedding_model_name": embedder.model_name,
            "embedding_model_revision": embedder.model_revision,
            "chunker_config_version": cfg.config_signature(),
        }
    except Exception as exc:
        logger.warning("Document indexing failed: %s", type(exc).__name__)
        try:
            delete_document_index(data_dir, owner_google_sub, document_id)
        except Exception as cleanup_exc:
            logger.warning("Failed to remove partial index files: %s", type(cleanup_exc).__name__)
        try:
            clear_document_chunks_and_index_state(
                document_id=document_id,
                owner_google_sub=owner_google_sub,
                index_status="failed",
                index_error_code="indexing_failed",
                index_error_message="Search indexing failed. The PDF remains available; you can retry indexing.",
            )
        except sqlite3.Error as db_exc:
            logger.warning("Failed to record indexing failure state: %s", type(db_exc).__name__)
        return {
            "status": "failed",
            "document_id": document_id,
            "error_code": "indexing_failed",
            "error_message": "Search indexing failed. The PDF remains available; you can retry indexing.",
        }


def backfill_owner_documents(
    owner_google_sub: str,
    data_dir: Path,
    embedder: BaseEmbedder,
    chunk_config: ChunkConfig | None = None,
    force_rebuild: bool = False,
) -> dict[str, Any]:
    """Idempotently index/rebuild documents belonging ONLY to the specified owner."""
    docs = list_documents_by_owner(owner_google_sub)
    summary: dict[str, Any] = {
        "indexed": 0,
        "skipped": 0,
        "failed": 0,
        "results": [],
    }
    for doc in docs:
        if doc["status"] != "ready":
            summary["skipped"] += 1
            summary["results"].append({"document_id": doc["id"], "status": "skipped_not_ready"})
            continue
        res = index_document_for_owner(
            owner_google_sub=owner_google_sub,
            document_id=doc["id"],
            data_dir=data_dir,
            embedder=embedder,
            chunk_config=chunk_config,
            force_rebuild=force_rebuild,
        )
        summary["results"].append(res)
        if res["status"] == "indexed":
            summary["indexed"] += 1
        elif res["status"] == "skipped":
            summary["skipped"] += 1
        else:
            summary["failed"] += 1
    return summary
