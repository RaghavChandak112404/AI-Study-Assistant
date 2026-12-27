from dataclasses import dataclass
import hashlib
import logging
import os
from pathlib import Path
import re
import sqlite3
from typing import Any
import uuid

from werkzeug.datastructures import FileStorage

from db import (
    create_document_record,
    delete_document_by_id_and_owner,
    finalize_document_with_pages,
    find_documents_by_owner_and_sha256,
    get_document_by_id_and_owner,
    update_document_status,
)
from pdf_extractor import (
    MAX_FILE_SIZE_BYTES,
    PDF_MAGIC_BYTES,
    PdfValidationError,
    extract_pdf_pages,
)

logger = logging.getLogger(__name__)

MAX_DISPLAY_FILENAME_LENGTH = 120
READ_CHUNK_BYTES = 64 * 1024
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_WHITESPACE_RE = re.compile(r"\s+")
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")


class DocumentServiceError(Exception):
    """Safe, structured error for document API operations."""

    def __init__(self, code: str, message: str, status_code: int):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class IngestResult:
    document: dict[str, Any]
    duplicate: bool
    warnings: list[dict[str, str]]
    status_code: int


def owner_storage_id(owner_google_sub: str) -> str:
    """Return a deterministic, non-reversible directory identifier derived from google_sub."""
    return hashlib.sha256(owner_google_sub.encode("utf-8")).hexdigest()


def sanitize_display_filename(raw_name: str | None) -> str:
    """Sanitize untrusted upload filename strictly for display metadata."""
    if not isinstance(raw_name, str):
        return "document.pdf"

    cleaned = _CONTROL_CHARS_RE.sub("", raw_name)
    cleaned = cleaned.replace("\\", "/")
    cleaned = cleaned.rsplit("/", 1)[-1]
    cleaned = _WINDOWS_DRIVE_RE.sub("", cleaned)
    cleaned = cleaned.replace("..", "")
    cleaned = cleaned.replace(":", "")
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip(" .")

    if not cleaned:
        return "document.pdf"

    if len(cleaned) > MAX_DISPLAY_FILENAME_LENGTH:
        if cleaned.lower().endswith(".pdf"):
            stem_limit = MAX_DISPLAY_FILENAME_LENGTH - 4
            cleaned = cleaned[:stem_limit].rstrip(" .") + ".pdf"
        else:
            cleaned = cleaned[:MAX_DISPLAY_FILENAME_LENGTH].rstrip(" .")

    return cleaned or "document.pdf"


def resolve_safe_storage_path(data_dir: Path, relative_path: str) -> Path:
    """Resolve a stored relative path strictly within DATA_DIR, rejecting traversal/symlinks."""
    base_root = data_dir.resolve()
    rel = Path(relative_path)
    if rel.is_absolute() or ".." in rel.parts:
        raise DocumentServiceError(
            code="storage_error",
            message="Invalid document storage reference.",
            status_code=500,
        )

    candidate = base_root / rel
    # Reject symlinked path components within DATA_DIR.
    current = base_root
    for part in rel.parts:
        current = current / part
        if current.is_symlink():
            raise DocumentServiceError(
                code="storage_error",
                message="Invalid document storage reference.",
                status_code=500,
            )

    resolved = candidate.resolve(strict=False)
    try:
        resolved.relative_to(base_root)
    except ValueError:
        raise DocumentServiceError(
            code="storage_error",
            message="Invalid document storage reference.",
            status_code=500,
        ) from None
    return resolved


def build_document_warnings(doc: dict[str, Any]) -> list[dict[str, str]]:
    empty_count = doc.get("empty_page_count", 0)
    if empty_count > 0:
        return [
            {
                "code": "empty_pages",
                "message": (
                    f"{empty_count} page(s) contain no extractable text and were preserved as empty."
                ),
            }
        ]
    return []


def serialize_public_document(doc: dict[str, Any]) -> dict[str, Any]:
    """Serialize document metadata without exposing paths, google_sub, or extracted text."""
    return {
        "id": doc["id"],
        "filename": doc["original_filename"],
        "file_size": doc["file_size"],
        "page_count": doc["page_count"],
        "status": doc["status"],
        "empty_page_count": doc["empty_page_count"],
        "empty_page_numbers": doc["empty_page_numbers"],
        "error_code": doc["error_code"],
        "error_message": doc["error_message"],
        "index_status": doc.get("index_status", "pending"),
        "index_error_code": doc.get("index_error_code"),
        "index_error_message": doc.get("index_error_message"),
        "chunk_count": doc.get("chunk_count", 0),
        "indexed_at": doc.get("indexed_at"),
        "embedding_model_name": doc.get("embedding_model_name"),
        "chunker_config_version": doc.get("chunker_config_version"),
        "created_at": doc["created_at"],
        "updated_at": doc["updated_at"],
    }


def _read_bounded_upload(file_storage: FileStorage) -> bytes:
    stream = file_storage.stream
    chunks: list[bytes] = []
    total = 0

    while True:
        chunk = stream.read(READ_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_FILE_SIZE_BYTES:
            raise DocumentServiceError(
                code="file_too_large",
                message="PDF exceeds the maximum supported file size of 10 MB.",
                status_code=413,
            )
        chunks.append(chunk)

    if total == 0:
        raise DocumentServiceError(
            code="empty_file",
            message="The uploaded file is empty.",
            status_code=400,
        )

    return b"".join(chunks)


def _unlink_if_exists(path: Path | None) -> None:
    if path is None:
        return
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("Cleanup failed for document artifact: %s", type(exc).__name__)


def _remove_document_artifacts(data_dir: Path, relative_path: str) -> None:
    pdf_path = resolve_safe_storage_path(data_dir, relative_path)
    if pdf_path.exists():
        pdf_path.unlink()

    parent = pdf_path.parent
    if parent.is_dir():
        prefix = f"{pdf_path.name}.tmp."
        for entry in parent.iterdir():
            if entry.name.startswith(prefix) and not entry.is_symlink():
                entry.unlink(missing_ok=True)


def _cleanup_failed_record(
    document_id: str,
    owner_google_sub: str,
    data_dir: Path,
    relative_path: str,
) -> None:
    try:
        _remove_document_artifacts(data_dir, relative_path)
    except (OSError, DocumentServiceError) as exc:
        logger.warning("Failed to remove partial file artifact: %s", type(exc).__name__)
    try:
        delete_document_by_id_and_owner(document_id, owner_google_sub)
    except sqlite3.Error as exc:
        logger.warning("Failed to remove partial document row: %s", type(exc).__name__)


def _is_valid_uuid(value: str) -> bool:
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        return False
    return str(parsed) == value


def ingest_pdf_document(
    owner_google_sub: str,
    file_storage: FileStorage,
    data_dir: Path,
    embedder: Any = None,
    chunk_config: Any = None,
) -> IngestResult:
    """Validate, persist, extract page text, and finalize a PDF synchronously.

    Filesystem and SQLite cannot form a single 2PC transaction; failures execute
    best-effort compensating cleanup so partial files/rows are removed immediately.
    """
    raw_bytes = _read_bounded_upload(file_storage)

    if not raw_bytes.startswith(PDF_MAGIC_BYTES):
        raise DocumentServiceError(
            code="invalid_pdf",
            message="The uploaded file is not a valid PDF.",
            status_code=415,
        )

    display_name = sanitize_display_filename(file_storage.filename)
    sha256_hex = hashlib.sha256(raw_bytes).hexdigest()

    # Check owner-scoped duplicates before allocating storage.
    existing_rows = find_documents_by_owner_and_sha256(owner_google_sub, sha256_hex)
    for row in existing_rows:
        if row["status"] == "ready":
            return IngestResult(
                document=serialize_public_document(row),
                duplicate=True,
                warnings=build_document_warnings(row),
                status_code=200,
            )
        if row["status"] in ("uploading", "processing", "deleting"):
            raise DocumentServiceError(
                code="duplicate_document",
                message="An identical document is currently being processed.",
                status_code=409,
            )
        if row["status"] == "failed":
            # Clean up prior failed attempt artifacts so a fresh retry can proceed.
            _cleanup_failed_record(row["id"], owner_google_sub, data_dir, row["stored_path"])

    document_id = str(uuid.uuid4())
    owner_dir_name = owner_storage_id(owner_google_sub)
    relative_path = f"uploads/{owner_dir_name}/{document_id}.pdf"
    pdf_path = resolve_safe_storage_path(data_dir, relative_path)
    tmp_path = pdf_path.parent / f"{pdf_path.name}.tmp.{uuid.uuid4().hex}"

    # Reserve DB row first to enforce per-owner active SHA-256 uniqueness across concurrent requests.
    try:
        create_document_record(
            document_id=document_id,
            owner_google_sub=owner_google_sub,
            original_filename=display_name,
            stored_path=relative_path,
            sha256=sha256_hex,
            file_size=len(raw_bytes),
            status="uploading",
        )
    except sqlite3.IntegrityError:
        existing_rows = find_documents_by_owner_and_sha256(owner_google_sub, sha256_hex)
        for row in existing_rows:
            if row["status"] == "ready":
                return IngestResult(
                    document=serialize_public_document(row),
                    duplicate=True,
                    warnings=build_document_warnings(row),
                    status_code=200,
                )
        raise DocumentServiceError(
            code="duplicate_document",
            message="An identical document is currently being processed.",
            status_code=409,
        ) from None
    except sqlite3.Error:
        raise DocumentServiceError(
            code="storage_error",
            message="Unable to save document metadata.",
            status_code=500,
        ) from None

    pdf_written = False
    try:
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp_path, "wb") as handle:
            handle.write(raw_bytes)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, pdf_path)
        pdf_written = True

        update_document_status(document_id, owner_google_sub, "processing")

        extracted = extract_pdf_pages(pdf_path)

        doc = finalize_document_with_pages(
            document_id=document_id,
            owner_google_sub=owner_google_sub,
            pages=extracted.pages,
            page_count=extracted.page_count,
            empty_page_numbers=extracted.empty_page_numbers,
        )
        warnings = build_document_warnings(doc)

        if embedder is not None:
            from retrieval.service import index_document_for_owner

            idx_res = index_document_for_owner(
                owner_google_sub=owner_google_sub,
                document_id=document_id,
                data_dir=data_dir,
                embedder=embedder,
                chunk_config=chunk_config,
            )
            refreshed = get_document_by_id_and_owner(document_id, owner_google_sub)
            if refreshed is not None:
                doc = refreshed
            if idx_res.get("status") == "failed":
                warnings.append(
                    {
                        "code": "indexing_failed",
                        "message": idx_res.get("error_message")
                        or "Search indexing failed. The PDF remains available in your Library.",
                    }
                )

        return IngestResult(
            document=serialize_public_document(doc),
            duplicate=False,
            warnings=warnings,
            status_code=201,
        )
    except PdfValidationError as err:
        _unlink_if_exists(tmp_path)
        if pdf_written:
            _unlink_if_exists(pdf_path)
        _cleanup_failed_record(document_id, owner_google_sub, data_dir, relative_path)
        raise DocumentServiceError(
            code=err.code,
            message=err.message,
            status_code=err.status_code,
        ) from None
    except OSError as exc:
        logger.warning("Document file storage failed: %s", type(exc).__name__)
        _unlink_if_exists(tmp_path)
        _cleanup_failed_record(document_id, owner_google_sub, data_dir, relative_path)
        raise DocumentServiceError(
            code="storage_error",
            message="Unable to store the uploaded PDF file.",
            status_code=500,
        ) from None
    except sqlite3.Error as exc:
        logger.warning("Document database persistence failed: %s", type(exc).__name__)
        _unlink_if_exists(tmp_path)
        _cleanup_failed_record(document_id, owner_google_sub, data_dir, relative_path)
        raise DocumentServiceError(
            code="storage_error",
            message="Unable to persist extracted document data.",
            status_code=500,
        ) from None
    except Exception as exc:
        logger.warning("Unexpected document ingestion failure: %s", type(exc).__name__)
        _unlink_if_exists(tmp_path)
        _cleanup_failed_record(document_id, owner_google_sub, data_dir, relative_path)
        raise DocumentServiceError(
            code="extraction_error",
            message="Unable to process the uploaded PDF.",
            status_code=500,
        ) from None


def get_owner_document(owner_google_sub: str, document_id: str) -> dict[str, Any]:
    if not _is_valid_uuid(document_id):
        raise DocumentServiceError(
            code="document_not_found",
            message="Document not found.",
            status_code=404,
        )
    doc = get_document_by_id_and_owner(document_id, owner_google_sub)
    if doc is None:
        raise DocumentServiceError(
            code="document_not_found",
            message="Document not found.",
            status_code=404,
        )
    return doc


def delete_owner_document(owner_google_sub: str, document_id: str, data_dir: Path) -> None:
    """Delete an owner-scoped document and all stored artifacts safely.

    Marks the row 'deleting' first so a storage deletion failure leaves a retryable
    state instead of falsely reporting success or keeping a 'ready' row with missing PDF.
    """
    doc = get_owner_document(owner_google_sub, document_id)

    try:
        update_document_status(document_id, owner_google_sub, "deleting")
    except sqlite3.Error:
        raise DocumentServiceError(
            code="storage_error",
            message="Unable to initiate document deletion.",
            status_code=500,
        ) from None

    try:
        from retrieval.index_store import delete_document_index

        _remove_document_artifacts(data_dir, doc["stored_path"])
        delete_document_index(data_dir, owner_google_sub, document_id)
    except (OSError, DocumentServiceError) as exc:
        logger.warning("Document artifact deletion failed: %s", type(exc).__name__)
        raise DocumentServiceError(
            code="storage_error",
            message="Unable to delete stored document files. Please retry.",
            status_code=500,
        ) from None

    try:
        deleted = delete_document_by_id_and_owner(document_id, owner_google_sub)
    except sqlite3.Error as exc:
        logger.warning("Document database deletion failed: %s", type(exc).__name__)
        raise DocumentServiceError(
            code="storage_error",
            message="Unable to delete document metadata. Please retry.",
            status_code=500,
        ) from None

    if not deleted:
        raise DocumentServiceError(
            code="document_not_found",
            message="Document not found.",
            status_code=404,
        )


def get_owner_pdf_for_download(
    owner_google_sub: str,
    document_id: str,
    data_dir: Path,
) -> tuple[Path, str]:
    """Validate ownership, eligibility, and safe on-disk PDF path for download.

    Returns (resolved_pdf_path, safe_download_filename).
    Never exposes absolute server paths or reveals another user's document existence.
    """
    doc = get_owner_document(owner_google_sub, document_id)

    if doc.get("status") != "ready":
        raise DocumentServiceError(
            code="document_not_ready",
            message="This document is not ready for download yet.",
            status_code=409,
        )

    download_name = sanitize_display_filename(doc.get("original_filename"))
    if not download_name.lower().endswith(".pdf"):
        raise DocumentServiceError(
            code="invalid_document_type",
            message="Only PDF documents can be downloaded.",
            status_code=400,
        )

    stored_path = doc.get("stored_path") or ""
    if not isinstance(stored_path, str) or not stored_path.strip() or not stored_path.lower().endswith(".pdf"):
        raise DocumentServiceError(
            code="storage_error",
            message="Invalid document storage reference.",
            status_code=500,
        )

    pdf_path = resolve_safe_storage_path(data_dir, stored_path)
    if not pdf_path.exists() or not pdf_path.is_file() or pdf_path.is_symlink():
        raise DocumentServiceError(
            code="file_not_found",
            message="The stored PDF file could not be found.",
            status_code=404,
        )

    # Verify PDF header magic bytes before streaming.
    try:
        with open(pdf_path, "rb") as handle:
            header = handle.read(len(PDF_MAGIC_BYTES))
    except OSError:
        raise DocumentServiceError(
            code="storage_error",
            message="Unable to read the stored PDF file.",
            status_code=500,
        ) from None

    if not header.startswith(PDF_MAGIC_BYTES):
        raise DocumentServiceError(
            code="invalid_pdf",
            message="The stored file is not a valid PDF.",
            status_code=500,
        )

    return pdf_path, download_name
