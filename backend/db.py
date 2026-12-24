from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any

from flask import current_app, g


VALID_DOCUMENT_STATUSES = frozenset({"uploading", "processing", "ready", "failed", "deleting"})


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
    """Delete an owner-scoped document row (cascading to document_pages)."""
    db = get_db()
    with db:
        cur = db.execute(
            "DELETE FROM documents WHERE id = ? AND owner_google_sub = ?",
            (document_id, owner_google_sub),
        )
    return cur.rowcount > 0
