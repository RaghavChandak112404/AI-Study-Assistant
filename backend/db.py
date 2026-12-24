from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any

from flask import current_app, g


VALID_DOCUMENT_STATUSES = frozenset({"uploading", "processing", "ready", "failed", "deleting"})
VALID_INDEX_STATUSES = frozenset({"pending", "indexing", "ready", "failed"})


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row_to_user(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "google_sub": row["google_sub"],
        "email": row["email"],
        "name": row["name"],
        "picture": row["picture"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _row_to_document(row: sqlite3.Row) -> dict[str, Any]:
    try:
        empty_pages = json.loads(row["empty_page_numbers"] or "[]")
        if not isinstance(empty_pages, list):
            empty_pages = []
    except (ValueError, TypeError):
        empty_pages = []

    keys = set(row.keys())
    return {
        "id": row["id"],
        "owner_google_sub": row["owner_google_sub"],
        "original_filename": row["original_filename"],
        "stored_path": row["stored_path"],
        "sha256": row["sha256"],
        "file_size": row["file_size"],
        "page_count": row["page_count"],
        "empty_page_count": row["empty_page_count"],
        "empty_page_numbers": empty_pages,
        "status": row["status"],
        "error_code": row["error_code"],
        "error_message": row["error_message"],
        "index_status": row["index_status"] if "index_status" in keys else "pending",
        "index_error_code": row["index_error_code"] if "index_error_code" in keys else None,
        "index_error_message": row["index_error_message"] if "index_error_message" in keys else None,
        "chunk_count": row["chunk_count"] if "chunk_count" in keys else 0,
        "indexed_at": row["indexed_at"] if "indexed_at" in keys else None,
        "embedding_model_name": row["embedding_model_name"] if "embedding_model_name" in keys else None,
        "embedding_model_revision": (
            row["embedding_model_revision"] if "embedding_model_revision" in keys else None
        ),
        "chunker_config_version": (
            row["chunker_config_version"] if "chunker_config_version" in keys else None
        ),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        db_path = Path(current_app.config["DB_PATH"])
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        g.db = conn
    return g.db


def close_db(e=None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db() -> None:
    db = get_db()
    with db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                google_sub TEXT PRIMARY KEY,
                email TEXT NOT NULL,
                name TEXT,
                picture TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        db.execute("CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);")

        db.execute(
            """
            CREATE TABLE IF NOT EXISTS documents (
                id TEXT PRIMARY KEY,
                owner_google_sub TEXT NOT NULL,
                original_filename TEXT NOT NULL,
                stored_path TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                file_size INTEGER NOT NULL CHECK (file_size >= 0),
                page_count INTEGER NOT NULL DEFAULT 0 CHECK (page_count >= 0),
                empty_page_count INTEGER NOT NULL DEFAULT 0 CHECK (empty_page_count >= 0),
                empty_page_numbers TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL CHECK (
                    status IN ('uploading', 'processing', 'ready', 'failed', 'deleting')
                ),
                error_code TEXT,
                error_message TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (owner_google_sub) REFERENCES users(google_sub) ON DELETE CASCADE
            );
            """
        )
        db.execute("CREATE INDEX IF NOT EXISTS idx_documents_owner ON documents(owner_google_sub);")
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_documents_owner_sha256 "
            "ON documents(owner_google_sub, sha256);"
        )
        # Enforce at most one active/ready document per (owner, sha256) at the DB level.
        # Failed rows are excluded so failed ingestions can be cleanly retried.
        db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_owner_sha256_active "
            "ON documents(owner_google_sub, sha256) "
            "WHERE status IN ('uploading', 'processing', 'ready', 'deleting');"
        )

        db.execute(
            """
            CREATE TABLE IF NOT EXISTS document_pages (
                document_id TEXT NOT NULL,
                page_number INTEGER NOT NULL CHECK (page_number >= 1),
                extracted_text TEXT NOT NULL,
                character_count INTEGER NOT NULL CHECK (character_count >= 0),
                is_empty INTEGER NOT NULL CHECK (is_empty IN (0, 1)),
                PRIMARY KEY (document_id, page_number),
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
            );
            """
        )

        # Additive Phase 3 columns on documents (non-destructive migration).
        existing_cols = {
            r[1] for r in db.execute("PRAGMA table_info(documents)").fetchall()
        }
        phase3_cols = [
            ("index_status", "TEXT NOT NULL DEFAULT 'pending'"),
            ("index_error_code", "TEXT"),
            ("index_error_message", "TEXT"),
            ("chunk_count", "INTEGER NOT NULL DEFAULT 0"),
            ("indexed_at", "TEXT"),
            ("embedding_model_name", "TEXT"),
            ("embedding_model_revision", "TEXT"),
            ("chunker_config_version", "TEXT"),
        ]
        for col_name, col_def in phase3_cols:
            if col_name not in existing_cols:
                db.execute(f"ALTER TABLE documents ADD COLUMN {col_name} {col_def};")

        db.execute(
            """
            CREATE TABLE IF NOT EXISTS chunks (
                chunk_id TEXT PRIMARY KEY,
                document_id TEXT NOT NULL,
                filename TEXT NOT NULL,
                page_number INTEGER NOT NULL CHECK (page_number >= 1),
                chunk_index INTEGER NOT NULL CHECK (chunk_index >= 0),
                vector_position INTEGER NOT NULL CHECK (vector_position >= 0),
                text TEXT NOT NULL,
                char_start INTEGER NOT NULL CHECK (char_start >= 0),
                char_end INTEGER NOT NULL CHECK (char_end >= char_start),
                chunker_config_version TEXT NOT NULL,
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE,
                UNIQUE (document_id, vector_position),
                UNIQUE (document_id, page_number, chunk_index)
            );
            """
        )
        db.execute("CREATE INDEX IF NOT EXISTS idx_chunks_document ON chunks(document_id);")


def get_user_by_sub(google_sub: str) -> dict[str, Any] | None:
    db = get_db()
    row = db.execute(
        """
        SELECT google_sub, email, name, picture, created_at, updated_at
        FROM users
        WHERE google_sub = ?
        """,
        (google_sub,),
    ).fetchone()
    return _row_to_user(row) if row is not None else None


def upsert_google_user(
    google_sub: str,
    email: str,
    name: str | None = None,
    picture: str | None = None,
) -> dict[str, Any]:
    """Insert or update a user keyed strictly by verified Google sub inside a transaction."""
    db = get_db()
    now = _utc_now_iso()
    with db:
        existing = db.execute(
            "SELECT google_sub FROM users WHERE google_sub = ?",
            (google_sub,),
        ).fetchone()
        if existing is not None:
            db.execute(
                """
                UPDATE users
                SET email = ?, name = ?, picture = ?, updated_at = ?
                WHERE google_sub = ?
                """,
                (email, name, picture, now, google_sub),
            )
        else:
            db.execute(
                """
                INSERT INTO users (google_sub, email, name, picture, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (google_sub, email, name, picture, now, now),
            )
        row = db.execute(
            """
            SELECT google_sub, email, name, picture, created_at, updated_at
            FROM users
            WHERE google_sub = ?
            """,
            (google_sub,),
        ).fetchone()
    return _row_to_user(row)


# ---------- Document Repository Helpers (all owner-scoped) ----------

def find_documents_by_owner_and_sha256(
    owner_google_sub: str,
    sha256: str,
) -> list[dict[str, Any]]:
    db = get_db()
    rows = db.execute(
        """
        SELECT * FROM documents
        WHERE owner_google_sub = ? AND sha256 = ?
        ORDER BY created_at DESC, id DESC
        """,
        (owner_google_sub, sha256),
    ).fetchall()
    return [_row_to_document(r) for r in rows]


def create_document_record(
    document_id: str,
    owner_google_sub: str,
    original_filename: str,
    stored_path: str,
    sha256: str,
    file_size: int,
    status: str = "uploading",
) -> dict[str, Any]:
    if status not in VALID_DOCUMENT_STATUSES:
        raise ValueError("Invalid document status.")
    db = get_db()
    now = _utc_now_iso()
    with db:
        db.execute(
            """
            INSERT INTO documents (
                id, owner_google_sub, original_filename, stored_path, sha256,
                file_size, page_count, empty_page_count, empty_page_numbers,
                status, error_code, error_message, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, 0, 0, '[]', ?, NULL, NULL, ?, ?)
            """,
            (
                document_id,
                owner_google_sub,
                original_filename,
                stored_path,
                sha256,
                file_size,
                status,
                now,
                now,
            ),
        )
        row = db.execute(
            "SELECT * FROM documents WHERE id = ? AND owner_google_sub = ?",
            (document_id, owner_google_sub),
        ).fetchone()
    return _row_to_document(row)


def update_document_status(
    document_id: str,
    owner_google_sub: str,
    status: str,
    error_code: str | None = None,
    error_message: str | None = None,
) -> None:
    if status not in VALID_DOCUMENT_STATUSES:
        raise ValueError("Invalid document status.")
    db = get_db()
    now = _utc_now_iso()
    with db:
        db.execute(
            """
            UPDATE documents
            SET status = ?, error_code = ?, error_message = ?, updated_at = ?
            WHERE id = ? AND owner_google_sub = ?
            """,
            (status, error_code, error_message, now, document_id, owner_google_sub),
        )


def finalize_document_with_pages(
    document_id: str,
    owner_google_sub: str,
    pages: list[dict[str, Any]],
    page_count: int,
    empty_page_numbers: list[int],
) -> dict[str, Any]:
    """Atomically store all extracted pages and mark the document ready."""
    db = get_db()
    now = _utc_now_iso()
    with db:
        db.execute("DELETE FROM document_pages WHERE document_id = ?", (document_id,))
        db.executemany(
            """
            INSERT INTO document_pages (
                document_id, page_number, extracted_text, character_count, is_empty
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    document_id,
                    p["page_number"],
                    p["extracted_text"],
                    p["character_count"],
                    1 if p["is_empty"] else 0,
                )
                for p in pages
            ],
        )
        cur = db.execute(
            """
            UPDATE documents
            SET page_count = ?,
                empty_page_count = ?,
                empty_page_numbers = ?,
                status = 'ready',
                error_code = NULL,
                error_message = NULL,
                updated_at = ?
            WHERE id = ? AND owner_google_sub = ?
            """,
            (
                page_count,
                len(empty_page_numbers),
                json.dumps(empty_page_numbers),
                now,
                document_id,
                owner_google_sub,
            ),
        )
        if cur.rowcount != 1:
            raise sqlite3.IntegrityError("Document row missing during finalization.")
        row = db.execute(
            "SELECT * FROM documents WHERE id = ? AND owner_google_sub = ?",
            (document_id, owner_google_sub),
        ).fetchone()
    return _row_to_document(row)


def list_documents_by_owner(owner_google_sub: str) -> list[dict[str, Any]]:
    db = get_db()
    rows = db.execute(
        """
        SELECT * FROM documents
        WHERE owner_google_sub = ?
        ORDER BY created_at DESC, id DESC
        """,
        (owner_google_sub,),
    ).fetchall()
    return [_row_to_document(r) for r in rows]


def get_document_by_id_and_owner(
    document_id: str,
    owner_google_sub: str,
) -> dict[str, Any] | None:
    db = get_db()
    row = db.execute(
        "SELECT * FROM documents WHERE id = ? AND owner_google_sub = ?",
        (document_id, owner_google_sub),
    ).fetchone()
    return _row_to_document(row) if row is not None else None


def delete_document_by_id_and_owner(document_id: str, owner_google_sub: str) -> bool:
    """Delete an owner-scoped document row (cascading to document_pages and chunks)."""
    db = get_db()
    with db:
        cur = db.execute(
            "DELETE FROM documents WHERE id = ? AND owner_google_sub = ?",
            (document_id, owner_google_sub),
        )
    return cur.rowcount > 0


# ---------- Phase 3 Page & Chunk Repository Helpers (all owner-scoped) ----------

def get_document_pages_by_owner(
    document_id: str,
    owner_google_sub: str,
) -> list[dict[str, Any]]:
    db = get_db()
    rows = db.execute(
        """
        SELECT p.document_id, p.page_number, p.extracted_text, p.character_count, p.is_empty
        FROM document_pages p
        INNER JOIN documents d ON d.id = p.document_id
        WHERE p.document_id = ? AND d.owner_google_sub = ?
        ORDER BY p.page_number ASC
        """,
        (document_id, owner_google_sub),
    ).fetchall()
    return [dict(r) for r in rows]


def get_chunks_for_document_and_owner(
    document_id: str,
    owner_google_sub: str,
) -> list[dict[str, Any]]:
    db = get_db()
    rows = db.execute(
        """
        SELECT c.chunk_id, c.document_id, c.filename, c.page_number,
               c.chunk_index, c.vector_position, c.text, c.char_start,
               c.char_end, c.chunker_config_version
        FROM chunks c
        INNER JOIN documents d ON d.id = c.document_id
        WHERE c.document_id = ? AND d.owner_google_sub = ?
        ORDER BY c.vector_position ASC
        """,
        (document_id, owner_google_sub),
    ).fetchall()
    return [dict(r) for r in rows]


def update_document_index_state(
    document_id: str,
    owner_google_sub: str,
    index_status: str,
    index_error_code: str | None = None,
    index_error_message: str | None = None,
) -> None:
    if index_status not in VALID_INDEX_STATUSES:
        raise ValueError("Invalid document index_status.")
    db = get_db()
    now = _utc_now_iso()
    with db:
        db.execute(
            """
            UPDATE documents
            SET index_status = ?,
                index_error_code = ?,
                index_error_message = ?,
                updated_at = ?
            WHERE id = ? AND owner_google_sub = ?
            """,
            (index_status, index_error_code, index_error_message, now, document_id, owner_google_sub),
        )


def replace_document_chunks_and_mark_indexed(
    document_id: str,
    owner_google_sub: str,
    chunks: list[Any],
    embedding_model_name: str,
    embedding_model_revision: str | None,
    chunker_config_version: str,
) -> None:
    """Transactionally replace chunks for an owned document and mark index_status='ready'."""
    db = get_db()
    now = _utc_now_iso()
    with db:
        owned = db.execute(
            "SELECT id FROM documents WHERE id = ? AND owner_google_sub = ?",
            (document_id, owner_google_sub),
        ).fetchone()
        if owned is None:
            raise sqlite3.IntegrityError("Owned document not found during chunk persistence.")

        db.execute("DELETE FROM chunks WHERE document_id = ?", (document_id,))
        db.executemany(
            """
            INSERT INTO chunks (
                chunk_id, document_id, filename, page_number, chunk_index,
                vector_position, text, char_start, char_end, chunker_config_version
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    c.chunk_id,
                    c.document_id,
                    c.filename,
                    c.page_number,
                    c.chunk_index,
                    c.vector_position,
                    c.text,
                    c.char_start,
                    c.char_end,
                    c.chunker_config_version,
                )
                for c in chunks
            ],
        )
        db.execute(
            """
            UPDATE documents
            SET index_status = 'ready',
                index_error_code = NULL,
                index_error_message = NULL,
                chunk_count = ?,
                indexed_at = ?,
                embedding_model_name = ?,
                embedding_model_revision = ?,
                chunker_config_version = ?,
                updated_at = ?
            WHERE id = ? AND owner_google_sub = ?
            """,
            (
                len(chunks),
                now,
                embedding_model_name,
                embedding_model_revision,
                chunker_config_version,
                now,
                document_id,
                owner_google_sub,
            ),
        )


def clear_document_chunks_and_index_state(
    document_id: str,
    owner_google_sub: str,
    index_status: str,
    index_error_code: str | None = None,
    index_error_message: str | None = None,
) -> None:
    if index_status not in VALID_INDEX_STATUSES:
        raise ValueError("Invalid document index_status.")
    db = get_db()
    now = _utc_now_iso()
    with db:
        owned = db.execute(
            "SELECT id FROM documents WHERE id = ? AND owner_google_sub = ?",
            (document_id, owner_google_sub),
        ).fetchone()
        if owned is None:
            return
        db.execute("DELETE FROM chunks WHERE document_id = ?", (document_id,))
        db.execute(
            """
            UPDATE documents
            SET index_status = ?,
                index_error_code = ?,
                index_error_message = ?,
                chunk_count = 0,
                indexed_at = NULL,
                embedding_model_name = NULL,
                embedding_model_revision = NULL,
                chunker_config_version = NULL,
                updated_at = ?
            WHERE id = ? AND owner_google_sub = ?
            """,
            (
                index_status,
                index_error_code,
                index_error_message,
                now,
                document_id,
                owner_google_sub,
            ),
        )
