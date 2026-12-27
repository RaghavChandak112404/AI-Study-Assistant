from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any
import uuid

from flask import current_app, g


VALID_DOCUMENT_STATUSES = frozenset({"uploading", "processing", "ready", "failed", "deleting"})
VALID_INDEX_STATUSES = frozenset({"pending", "indexing", "ready", "failed"})
VALID_CHAT_ROLES = frozenset({"user", "assistant"})
VALID_CHAT_STATUSES = frozenset({"ok", "grounded", "abstained", "general_explanation", "error"})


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

        # Additive persistent per-user, per-document chat history tables (non-destructive).
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_conversations (
                id TEXT PRIMARY KEY,
                owner_google_sub TEXT NOT NULL,
                document_id TEXT NOT NULL,
                last_mode TEXT,
                last_topic TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (owner_google_sub, document_id),
                FOREIGN KEY (owner_google_sub) REFERENCES users(google_sub) ON DELETE CASCADE,
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
            );
            """
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_conversations_owner_doc "
            "ON chat_conversations(owner_google_sub, document_id);"
        )

        db.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_messages (
                id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                owner_google_sub TEXT NOT NULL,
                document_id TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'ok' CHECK (
                    status IN ('ok', 'grounded', 'abstained', 'general_explanation', 'error')
                ),
                mode TEXT,
                resolved_mode TEXT,
                citations_json TEXT NOT NULL DEFAULT '[]',
                coverage_json TEXT,
                client_request_id TEXT,
                error_code TEXT,
                seq INTEGER NOT NULL CHECK (seq >= 1),
                created_at TEXT NOT NULL,
                FOREIGN KEY (conversation_id) REFERENCES chat_conversations(id) ON DELETE CASCADE,
                FOREIGN KEY (owner_google_sub) REFERENCES users(google_sub) ON DELETE CASCADE,
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
            );
            """
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_messages_conv_seq "
            "ON chat_messages(conversation_id, seq);"
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_messages_owner_doc "
            "ON chat_messages(owner_google_sub, document_id);"
        )
        db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_chat_messages_idempotency "
            "ON chat_messages(conversation_id, role, client_request_id) "
            "WHERE client_request_id IS NOT NULL;"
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


# ---------- Persistent Per-Document Chat History Helpers (all owner-scoped) ----------

def _row_to_chat_message(row: sqlite3.Row) -> dict[str, Any]:
    try:
        citations = json.loads(row["citations_json"] or "[]")
        if not isinstance(citations, list):
            citations = []
    except (ValueError, TypeError):
        citations = []

    coverage = None
    if row["coverage_json"]:
        try:
            parsed_cov = json.loads(row["coverage_json"])
            if isinstance(parsed_cov, dict):
                coverage = parsed_cov
        except (ValueError, TypeError):
            coverage = None

    return {
        "id": row["id"],
        "conversation_id": row["conversation_id"],
        "document_id": row["document_id"],
        "role": row["role"],
        "content": row["content"],
        "status": row["status"],
        "mode": row["mode"],
        "resolved_mode": row["resolved_mode"],
        "citations": citations,
        "coverage": coverage,
        "error_code": row["error_code"],
        "seq": row["seq"],
        "created_at": row["created_at"],
    }


def get_or_create_chat_conversation(
    owner_google_sub: str,
    document_id: str,
) -> dict[str, Any]:
    """Return the owner-scoped conversation row for a document, creating it if absent."""
    db = get_db()
    now = _utc_now_iso()
    with db:
        owned = db.execute(
            "SELECT id FROM documents WHERE id = ? AND owner_google_sub = ?",
            (document_id, owner_google_sub),
        ).fetchone()
        if owned is None:
            raise sqlite3.IntegrityError("Owned document not found for chat conversation.")

        row = db.execute(
            """
            SELECT id, owner_google_sub, document_id, last_mode, last_topic, created_at, updated_at
            FROM chat_conversations
            WHERE owner_google_sub = ? AND document_id = ?
            """,
            (owner_google_sub, document_id),
        ).fetchone()
        if row is not None:
            return dict(row)

        conv_id = str(uuid.uuid4())
        db.execute(
            """
            INSERT INTO chat_conversations (
                id, owner_google_sub, document_id, last_mode, last_topic, created_at, updated_at
            )
            VALUES (?, ?, ?, NULL, NULL, ?, ?)
            """,
            (conv_id, owner_google_sub, document_id, now, now),
        )
        created = db.execute(
            """
            SELECT id, owner_google_sub, document_id, last_mode, last_topic, created_at, updated_at
            FROM chat_conversations
            WHERE id = ? AND owner_google_sub = ?
            """,
            (conv_id, owner_google_sub),
        ).fetchone()
    return dict(created)


def get_chat_conversation_by_owner(
    owner_google_sub: str,
    document_id: str,
) -> dict[str, Any] | None:
    db = get_db()
    row = db.execute(
        """
        SELECT id, owner_google_sub, document_id, last_mode, last_topic, created_at, updated_at
        FROM chat_conversations
        WHERE owner_google_sub = ? AND document_id = ?
        """,
        (owner_google_sub, document_id),
    ).fetchone()
    return dict(row) if row is not None else None


def find_chat_message_by_request_id(
    owner_google_sub: str,
    document_id: str,
    role: str,
    client_request_id: str,
) -> dict[str, Any] | None:
    if role not in VALID_CHAT_ROLES or not client_request_id:
        return None
    db = get_db()
    row = db.execute(
        """
        SELECT *
        FROM chat_messages
        WHERE owner_google_sub = ?
          AND document_id = ?
          AND role = ?
          AND client_request_id = ?
        """,
        (owner_google_sub, document_id, role, client_request_id),
    ).fetchone()
    return _row_to_chat_message(row) if row is not None else None


def append_chat_message(
    *,
    conversation_id: str,
    owner_google_sub: str,
    document_id: str,
    role: str,
    content: str,
    status: str = "ok",
    mode: str | None = None,
    resolved_mode: str | None = None,
    citations: list[dict[str, Any]] | None = None,
    coverage: dict[str, Any] | None = None,
    client_request_id: str | None = None,
    error_code: str | None = None,
    update_conversation_mode: bool = False,
    last_topic: str | None = None,
    max_messages: int | None = None,
) -> dict[str, Any]:
    """Append an owner-scoped chat message transactionally with monotonic sequence."""
    if role not in VALID_CHAT_ROLES:
        raise ValueError("Invalid chat message role.")
    if status not in VALID_CHAT_STATUSES:
        raise ValueError("Invalid chat message status.")

    db = get_db()
    now = _utc_now_iso()
    msg_id = str(uuid.uuid4())
    citations_json = json.dumps(citations or [])
    coverage_json = json.dumps(coverage) if coverage is not None else None

    with db:
        conv = db.execute(
            """
            SELECT id FROM chat_conversations
            WHERE id = ? AND owner_google_sub = ? AND document_id = ?
            """,
            (conversation_id, owner_google_sub, document_id),
        ).fetchone()
        if conv is None:
            raise sqlite3.IntegrityError("Owned chat conversation not found.")

        next_seq_row = db.execute(
            "SELECT COALESCE(MAX(seq), 0) + 1 FROM chat_messages WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()
        seq = int(next_seq_row[0])

        db.execute(
            """
            INSERT INTO chat_messages (
                id, conversation_id, owner_google_sub, document_id,
                role, content, status, mode, resolved_mode,
                citations_json, coverage_json, client_request_id,
                error_code, seq, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                msg_id,
                conversation_id,
                owner_google_sub,
                document_id,
                role,
                content,
                status,
                mode,
                resolved_mode,
                citations_json,
                coverage_json,
                client_request_id,
                error_code,
                seq,
                now,
            ),
        )

        # Enforce bounded conversation size by pruning oldest messages when over cap.
        if max_messages is not None and max_messages > 0:
            count_row = db.execute(
                "SELECT COUNT(*) FROM chat_messages WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
            total = int(count_row[0])
            if total > max_messages:
                excess = total - max_messages
                db.execute(
                    """
                    DELETE FROM chat_messages
                    WHERE id IN (
                        SELECT id FROM chat_messages
                        WHERE conversation_id = ?
                        ORDER BY seq ASC
                        LIMIT ?
                    )
                    """,
                    (conversation_id, excess),
                )

        if update_conversation_mode:
            db.execute(
                """
                UPDATE chat_conversations
                SET last_mode = ?, last_topic = COALESCE(?, last_topic), updated_at = ?
                WHERE id = ? AND owner_google_sub = ?
                """,
                (resolved_mode or mode, last_topic, now, conversation_id, owner_google_sub),
            )
        else:
            db.execute(
                "UPDATE chat_conversations SET updated_at = ? WHERE id = ? AND owner_google_sub = ?",
                (now, conversation_id, owner_google_sub),
            )

        row = db.execute(
            "SELECT * FROM chat_messages WHERE id = ?",
            (msg_id,),
        ).fetchone()
    return _row_to_chat_message(row)


def list_chat_messages_by_owner(
    owner_google_sub: str,
    document_id: str,
    *,
    limit: int = 50,
    before_seq: int | None = None,
) -> dict[str, Any]:
    """Return paginated messages (oldest->newest in page) strictly for owner+document."""
    db = get_db()
    conv = get_chat_conversation_by_owner(owner_google_sub, document_id)
    if conv is None:
        return {
            "conversation": None,
            "messages": [],
            "has_more": False,
            "next_before_seq": None,
        }

    fetch_limit = max(1, int(limit)) + 1
    if before_seq is not None:
        rows = db.execute(
            """
            SELECT *
            FROM chat_messages
            WHERE conversation_id = ? AND owner_google_sub = ? AND document_id = ? AND seq < ?
            ORDER BY seq DESC
            LIMIT ?
            """,
            (conv["id"], owner_google_sub, document_id, int(before_seq), fetch_limit),
        ).fetchall()
    else:
        rows = db.execute(
            """
            SELECT *
            FROM chat_messages
            WHERE conversation_id = ? AND owner_google_sub = ? AND document_id = ?
            ORDER BY seq DESC
            LIMIT ?
            """,
            (conv["id"], owner_google_sub, document_id, fetch_limit),
        ).fetchall()

    has_more = len(rows) > limit
    trimmed = list(reversed(rows[:limit]))
    messages = [_row_to_chat_message(r) for r in trimmed]
    next_before_seq = messages[0]["seq"] if has_more and messages else None

    return {
        "conversation": {
            "id": conv["id"],
            "document_id": conv["document_id"],
            "last_mode": conv["last_mode"],
            "last_topic": conv["last_topic"],
            "created_at": conv["created_at"],
            "updated_at": conv["updated_at"],
        },
        "messages": messages,
        "has_more": has_more,
        "next_before_seq": next_before_seq,
    }


def get_recent_chat_context_messages(
    owner_google_sub: str,
    document_id: str,
    *,
    limit: int = 6,
) -> list[dict[str, Any]]:
    """Return recent valid (non-error) conversation messages in chronological order."""
    db = get_db()
    rows = db.execute(
        """
        SELECT *
        FROM chat_messages
        WHERE owner_google_sub = ?
          AND document_id = ?
          AND status != 'error'
        ORDER BY seq DESC
        LIMIT ?
        """,
        (owner_google_sub, document_id, max(1, int(limit))),
    ).fetchall()
    return [_row_to_chat_message(r) for r in reversed(rows)]


def clear_chat_history_by_owner(
    owner_google_sub: str,
    document_id: str,
) -> int:
    """Delete ONLY this owner's conversation and messages for the given document."""
    db = get_db()
    with db:
        msg_count_row = db.execute(
            """
            SELECT COUNT(*) FROM chat_messages
            WHERE owner_google_sub = ? AND document_id = ?
            """,
            (owner_google_sub, document_id),
        ).fetchone()
        deleted_messages = int(msg_count_row[0]) if msg_count_row is not None else 0
        db.execute(
            "DELETE FROM chat_conversations WHERE owner_google_sub = ? AND document_id = ?",
            (owner_google_sub, document_id),
        )
    return deleted_messages
