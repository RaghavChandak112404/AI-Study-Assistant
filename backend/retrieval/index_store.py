from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any
import uuid

import faiss
import numpy as np

from document_service import owner_storage_id, resolve_safe_storage_path

logger = logging.getLogger(__name__)

MANIFEST_SCHEMA_VERSION = "1.0"
INDEX_TYPE = "IndexFlatIP"
INDEX_METRIC = "inner_product_cosine"
INDEX_FILENAME = "index.faiss"
MANIFEST_FILENAME = "manifest.json"

REQUIRED_MANIFEST_FIELDS = {
    "schema_version": str,
    "document_id": str,
    "opaque_owner_id": str,
    "embedding_model_name": str,
    "vector_dimension": int,
    "index_type": str,
    "metric": str,
    "normalized": bool,
    "chunker_config_version": str,
    "chunk_count": int,
    "document_sha256": str,
    "created_at": str,
    "index_sha256": str,
}


class IndexRebuildRequiredError(RuntimeError):
    """Raised when an index is missing, corrupted, tampered with, or incompatible."""

    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.message = message


@dataclass(frozen=True)
class LoadedIndex:
    index: Any
    manifest: dict[str, Any]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(64 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def index_relative_dir(owner_google_sub: str, document_id: str) -> str:
    opaque = owner_storage_id(owner_google_sub)
    return f"indexes/{opaque}/{document_id}"


def _index_paths(data_dir: Path, owner_google_sub: str, document_id: str) -> tuple[Path, Path, Path]:
    rel_dir = index_relative_dir(owner_google_sub, document_id)
    idx_dir = resolve_safe_storage_path(data_dir, rel_dir)
    idx_file = resolve_safe_storage_path(data_dir, f"{rel_dir}/{INDEX_FILENAME}")
    manifest_file = resolve_safe_storage_path(data_dir, f"{rel_dir}/{MANIFEST_FILENAME}")
    return idx_dir, idx_file, manifest_file


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    tmp = target.parent / f"{target.name}.tmp.{uuid.uuid4().hex}"
    try:
        with open(tmp, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def save_document_index(
    data_dir: Path,
    owner_google_sub: str,
    document_id: str,
    document_sha256: str,
    vectors: np.ndarray,
    embedding_model_name: str,
    embedding_model_revision: str | None,
    vector_dimension: int,
    chunker_config_version: str,
    chunk_count: int,
    normalized: bool = True,
) -> dict[str, Any]:
    """Build and atomically persist a per-document FAISS IndexFlatIP + safe JSON manifest."""
    arr = np.ascontiguousarray(vectors, dtype=np.float32)
    if arr.ndim != 2 or arr.shape[0] != chunk_count or arr.shape[1] != vector_dimension:
        raise ValueError(
            f"Vector matrix shape {arr.shape} does not match expected ({chunk_count}, {vector_dimension})."
        )
    if chunk_count <= 0 or vector_dimension <= 0:
        raise ValueError("chunk_count and vector_dimension must be positive.")
    if not np.all(np.isfinite(arr)):
        raise ValueError("Cannot persist index containing non-finite vector values.")

    index = faiss.IndexFlatIP(int(vector_dimension))
    index.add(arr)

    idx_dir, idx_file, manifest_file = _index_paths(data_dir, owner_google_sub, document_id)
    idx_dir.mkdir(parents=True, exist_ok=True)

    # Write index.faiss atomically via temp file + fsync + os.replace.
    tmp_idx = idx_dir / f"{INDEX_FILENAME}.tmp.{uuid.uuid4().hex}"
    try:
        faiss.write_index(index, str(tmp_idx))
        # Open r+b so os.fsync() works on Windows (FlushFileBuffers requires write access).
        with open(tmp_idx, "r+b") as handle:
            os.fsync(handle.fileno())
        index_checksum = _file_sha256(tmp_idx)
        os.replace(tmp_idx, idx_file)
    except Exception:
        try:
            tmp_idx.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    manifest: dict[str, Any] = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "document_id": document_id,
        "opaque_owner_id": owner_storage_id(owner_google_sub),
        "embedding_model_name": embedding_model_name,
        "embedding_model_revision": embedding_model_revision,
        "vector_dimension": int(vector_dimension),
        "index_type": INDEX_TYPE,
        "metric": INDEX_METRIC,
        "normalized": bool(normalized),
        "chunker_config_version": chunker_config_version,
        "chunk_count": int(chunk_count),
        "document_sha256": document_sha256,
        "created_at": _utc_now_iso(),
        "index_sha256": index_checksum,
    }

    manifest_bytes = json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8")
    _atomic_write_bytes(manifest_file, manifest_bytes)
    return manifest


def validate_manifest(
    manifest: Any,
    expected_owner_google_sub: str,
    expected_document_id: str,
    expected_model_name: str,
    expected_dimension: int,
    expected_chunk_count: int,
    expected_model_revision: str | None = None,
    expected_document_sha256: str | None = None,
    expected_chunker_config_version: str | None = None,
) -> dict[str, Any]:
    if not isinstance(manifest, dict):
        raise IndexRebuildRequiredError("invalid_manifest", "Index manifest is not a JSON object.")

    for field, expected_type in REQUIRED_MANIFEST_FIELDS.items():
        if field not in manifest:
            raise IndexRebuildRequiredError("invalid_manifest", f"Manifest missing field: {field}.")
        value = manifest[field]
        # Reject bool masquerading as int in Python.
        if expected_type is int and isinstance(value, bool):
            raise IndexRebuildRequiredError("invalid_manifest", f"Manifest field {field} must be int.")
        if not isinstance(value, expected_type):
            raise IndexRebuildRequiredError("invalid_manifest", f"Manifest field {field} has wrong type.")

    if manifest["schema_version"] != MANIFEST_SCHEMA_VERSION:
        raise IndexRebuildRequiredError("schema_mismatch", "Index manifest schema version mismatch.")
    if manifest["document_id"] != expected_document_id:
        raise IndexRebuildRequiredError("document_mismatch", "Index manifest document ID mismatch.")
    if manifest["opaque_owner_id"] != owner_storage_id(expected_owner_google_sub):
        raise IndexRebuildRequiredError("owner_mismatch", "Index manifest owner identity mismatch.")
    if manifest["index_type"] != INDEX_TYPE or manifest["metric"] != INDEX_METRIC:
        raise IndexRebuildRequiredError("index_type_mismatch", "Index type or metric mismatch.")
    if manifest["normalized"] is not True:
        raise IndexRebuildRequiredError("normalization_mismatch", "Index vectors are not L2-normalized.")
    if manifest["embedding_model_name"] != expected_model_name:
        raise IndexRebuildRequiredError("model_mismatch", "Embedding model name mismatch.")
    if expected_model_revision is not None and manifest.get("embedding_model_revision") != expected_model_revision:
        raise IndexRebuildRequiredError("revision_mismatch", "Embedding model revision mismatch.")
    if manifest["vector_dimension"] != expected_dimension:
        raise IndexRebuildRequiredError("dimension_mismatch", "Vector dimension mismatch.")
    if manifest["chunk_count"] != expected_chunk_count:
        raise IndexRebuildRequiredError("chunk_count_mismatch", "Index chunk count mismatch.")
    if expected_document_sha256 is not None and manifest["document_sha256"] != expected_document_sha256:
        raise IndexRebuildRequiredError("document_hash_mismatch", "Source document SHA-256 mismatch.")
    if (
        expected_chunker_config_version is not None
        and manifest["chunker_config_version"] != expected_chunker_config_version
    ):
        raise IndexRebuildRequiredError("chunker_mismatch", "Chunker configuration mismatch.")

    return manifest


def load_document_index(
    data_dir: Path,
    owner_google_sub: str,
    document_id: str,
    expected_model_name: str,
    expected_dimension: int,
    expected_chunk_count: int,
    expected_model_revision: str | None = None,
    expected_document_sha256: str | None = None,
    expected_chunker_config_version: str | None = None,
) -> LoadedIndex:
    """Safely validate manifest, checksum, ownership, and load a per-document FAISS index."""
    _idx_dir, idx_file, manifest_file = _index_paths(data_dir, owner_google_sub, document_id)

    if not manifest_file.is_file():
        raise IndexRebuildRequiredError("manifest_missing", "Index manifest is missing.")
    if not idx_file.is_file():
        raise IndexRebuildRequiredError("index_missing", "FAISS index file is missing.")

    try:
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    except Exception:
        raise IndexRebuildRequiredError("invalid_manifest", "Index manifest could not be parsed.") from None

    validated = validate_manifest(
        manifest=manifest,
        expected_owner_google_sub=owner_google_sub,
        expected_document_id=document_id,
        expected_model_name=expected_model_name,
        expected_dimension=expected_dimension,
        expected_chunk_count=expected_chunk_count,
        expected_model_revision=expected_model_revision,
        expected_document_sha256=expected_document_sha256,
        expected_chunker_config_version=expected_chunker_config_version,
    )

    try:
        actual_checksum = _file_sha256(idx_file)
    except OSError:
        raise IndexRebuildRequiredError("index_unreadable", "FAISS index file could not be read.") from None

    if actual_checksum != validated["index_sha256"]:
        raise IndexRebuildRequiredError("checksum_mismatch", "FAISS index checksum verification failed.")

    try:
        index = faiss.read_index(str(idx_file))
    except Exception:
        raise IndexRebuildRequiredError("index_corrupt", "FAISS index file is corrupted.") from None

    if index.d != expected_dimension:
        raise IndexRebuildRequiredError("dimension_mismatch", "Loaded FAISS index dimension mismatch.")
    if index.ntotal != expected_chunk_count:
        raise IndexRebuildRequiredError("chunk_count_mismatch", "Loaded FAISS vector count mismatch.")

    return LoadedIndex(index=index, manifest=validated)


def delete_document_index(data_dir: Path, owner_google_sub: str, document_id: str) -> None:
    """Remove index.faiss, manifest.json, temp files, and empty doc index directory."""
    idx_dir, idx_file, manifest_file = _index_paths(data_dir, owner_google_sub, document_id)
    idx_file.unlink(missing_ok=True)
    manifest_file.unlink(missing_ok=True)

    if idx_dir.is_dir():
        for entry in list(idx_dir.iterdir()):
            if entry.is_file() and not entry.is_symlink() and ".tmp." in entry.name:
                entry.unlink(missing_ok=True)
        # Only remove the document index directory if now empty.
        try:
            if not any(idx_dir.iterdir()):
                idx_dir.rmdir()
        except OSError as exc:
            logger.warning("Could not remove empty index directory: %s", type(exc).__name__)
