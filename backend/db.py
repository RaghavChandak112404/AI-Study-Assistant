from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from typing import Any

from flask import current_app, g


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


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        db_path = Path(current_app.config["DB_PATH"])
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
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
