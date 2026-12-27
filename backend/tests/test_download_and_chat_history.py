"""Offline tests for Backend Phase: secure original PDF download,
persistent per-document chat history, Clear Chat, cascade delete,
owner isolation, idempotency, pagination, and additive DB migration.
"""

import io
from pathlib import Path
import sqlite3

from flask_jwt_extended import create_access_token
import pymupdf

from app import create_app
from config import load_config
from db import upsert_google_user
from retrieval.chunker import ChunkConfig
from retrieval.embedder import FakeDeterministicEmbedder


def _make_pdf(text: str) -> bytes:
    doc = pymupdf.open()
    try:
        page = doc.new_page()
        page.insert_textbox(pymupdf.Rect(54, 54, 558, 738), text, fontsize=10.5)
        return doc.tobytes()
    finally:
        doc.close()


class _CountingGemini:
    def __init__(self, reply="Grounded answer [C1]."):
        self.reply = reply
        self.call_count = 0

    def generate_grounded_answer(
        self, system_instruction: str, user_content: str, *, max_output_tokens=None
    ) -> str:
        self.call_count += 1
        return self.reply


def _user_token(app, sub: str, email: str | None = None) -> str:
    with app.app_context():
        upsert_google_user(
            google_sub=sub,
            email=email or f"{sub}@example.test",
            name=f"User {sub}",
        )
        return create_access_token(identity=sub)


def _upload(app, client, token: str, text: str, filename: str = "notes.pdf"):
    app.config["EMBEDDER"] = FakeDeterministicEmbedder(dimension=32)
    app.config["CHUNK_CONFIG"] = ChunkConfig(500, 50)
    raw = _make_pdf(text)
    res = client.post(
        "/documents",
        data={"file": (io.BytesIO(raw), filename)},
        content_type="multipart/form-data",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 201
    return res.get_json()["data"]["document"]["id"], raw


# ---------- Secure Original PDF Download Tests ----------


def test_download_pdf_owner_success_and_headers(app, client):
    tok = _user_token(app, "dl-owner")
    doc_id, original_bytes = _upload(app, client, tok, "Downloadable study material.", "Lecture_01.pdf")

    res = client.get(
        f"/documents/{doc_id}/download",
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert res.status_code == 200
    assert res.data == original_bytes
    assert res.headers["Content-Type"].startswith("application/pdf")
    assert "attachment" in res.headers["Content-Disposition"].lower()
    assert "Lecture_01.pdf" in res.headers["Content-Disposition"]
    assert res.headers["X-Content-Type-Options"] == "nosniff"
    assert res.headers["Cache-Control"] == "no-store"


def test_download_pdf_auth_and_cross_user_isolation(app, client):
    owner_tok = _user_token(app, "dl-alice")
    other_tok = _user_token(app, "dl-bob")
    doc_id, _ = _upload(app, client, owner_tok, "Private PDF contents.", "private.pdf")

    # Unauthenticated -> 401
    assert client.get(f"/documents/{doc_id}/download").status_code == 401

    # Other user -> identical 404
    other_res = client.get(
        f"/documents/{doc_id}/download",
        headers={"Authorization": f"Bearer {other_tok}"},
    )
    missing_res = client.get(
        "/documents/00000000-0000-4000-8000-000000000000/download",
        headers={"Authorization": f"Bearer {other_tok}"},
    )
    assert other_res.status_code == 404
    assert missing_res.status_code == 404
    assert other_res.get_json() == missing_res.get_json()

    # Invalid UUID -> 404
    bad_res = client.get(
        "/documents/not-a-valid-uuid/download",
        headers={"Authorization": f"Bearer {owner_tok}"},
    )
    assert bad_res.status_code == 404


def test_download_pdf_blocks_missing_file_traversal_and_non_ready_status(app, client):
    tok = _user_token(app, "dl-sec")
    doc_id, _ = _upload(app, client, tok, "Security check PDF.", "sec.pdf")

    db_path = Path(app.config["DB_PATH"])
    data_dir = Path(app.config["DATA_DIR"])

    # Non-ready status -> 409
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE documents SET status='processing' WHERE id=?", (doc_id,))
    assert (
        client.get(
            f"/documents/{doc_id}/download", headers={"Authorization": f"Bearer {tok}"}
        ).status_code
        == 409
    )

    # Restore ready, then inject traversal path -> rejected safely without leaking filesystem paths
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE documents SET status='ready', stored_path='../../outside.pdf' WHERE id=?",
            (doc_id,),
        )
    trav_res = client.get(
        f"/documents/{doc_id}/download", headers={"Authorization": f"Bearer {tok}"}
    )
    assert trav_res.status_code == 500
    assert str(data_dir) not in trav_res.get_data(as_text=True)

    # Restore valid path but remove file from disk -> 404 file_not_found
    with sqlite3.connect(db_path) as conn:
        row = conn.execute("SELECT owner_google_sub FROM documents WHERE id=?", (doc_id,)).fetchone()
        from document_service import owner_storage_id

        safe_rel = f"uploads/{owner_storage_id(row[0])}/{doc_id}.pdf"
        conn.execute("UPDATE documents SET stored_path=? WHERE id=?", (safe_rel, doc_id))
    (data_dir / safe_rel).unlink()
    miss_res = client.get(
        f"/documents/{doc_id}/download", headers={"Authorization": f"Bearer {tok}"}
    )
    assert miss_res.status_code == 404
    assert miss_res.get_json()["error"]["code"] == "file_not_found"


# ---------- Persistent Per-Document Chat History Tests ----------


def test_chat_history_persists_separately_per_document_and_restores_citations(app, client):
    tok = _user_token(app, "hist-alice")
    doc_a, _ = _upload(app, client, tok, "Alpha document covers FAISS vector indexes.", "alpha.pdf")
    doc_b, _ = _upload(app, client, tok, "Beta document covers SQLite transactions.", "beta.pdf")

    app.config["GEMINI_CLIENT"] = _CountingGemini(reply="Alpha summary about FAISS [C1].")
    r_a = client.post(
        f"/documents/{doc_a}/chat",
        json={"question": "Summarize this document"},
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert r_a.status_code == 200

    app.config["GEMINI_CLIENT"] = _CountingGemini(reply="Beta summary about SQLite [C1].")
    r_b = client.post(
        f"/documents/{doc_b}/chat",
        json={"question": "Create revision notes"},
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert r_b.status_code == 200

    # Restore doc A history
    h_a = client.get(
        f"/documents/{doc_a}/chat/history",
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert h_a.status_code == 200
    d_a = h_a.get_json()["data"]
    assert d_a["conversation"]["last_mode"] == "summary"
    assert len(d_a["messages"]) == 2
    assert d_a["messages"][0]["role"] == "user"
    assert d_a["messages"][1]["role"] == "assistant"
    assert d_a["messages"][1]["status"] == "grounded"
    assert d_a["messages"][1]["citations"][0]["filename"] == "alpha.pdf"
    assert d_a["messages"][1]["citations"][0]["page_number"] == 1

    # Restore doc B history (isolated from doc A)
    h_b = client.get(
        f"/documents/{doc_b}/chat/history",
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert h_b.status_code == 200
    d_b = h_b.get_json()["data"]
    assert d_b["conversation"]["last_mode"] == "notes"
    assert len(d_b["messages"]) == 2
    assert d_b["messages"][1]["citations"][0]["filename"] == "beta.pdf"


def test_clear_chat_and_pdf_delete_cascade_and_cross_user_isolation(app, client):
    alice = _user_token(app, "iso-alice")
    bob = _user_token(app, "iso-bob")
    doc_a1, _ = _upload(app, client, alice, "Alice doc one about graphs.", "a1.pdf")
    doc_a2, _ = _upload(app, client, alice, "Alice doc two about trees.", "a2.pdf")

    app.config["GEMINI_CLIENT"] = _CountingGemini(reply="Graph notes [C1].")
    client.post(f"/documents/{doc_a1}/chat", json={"question": "Summarize"}, headers={"Authorization": f"Bearer {alice}"})
    client.post(f"/documents/{doc_a2}/chat", json={"question": "Summarize"}, headers={"Authorization": f"Bearer {alice}"})

    # Cross-user GET / DELETE history -> 404
    assert client.get(f"/documents/{doc_a1}/chat/history", headers={"Authorization": f"Bearer {bob}"}).status_code == 404
    assert client.delete(f"/documents/{doc_a1}/chat/history", headers={"Authorization": f"Bearer {bob}"}).status_code == 404

    # Clear chat on doc_a1 affects ONLY doc_a1; doc_a2 and doc_a1 PDF remain intact.
    clr = client.delete(
        f"/documents/{doc_a1}/chat/history",
        headers={"Authorization": f"Bearer {alice}"},
    )
    assert clr.status_code == 200
    assert clr.get_json()["data"]["cleared"] is True
    assert clr.get_json()["data"]["deleted_messages"] == 2
    assert len(client.get(f"/documents/{doc_a1}/chat/history", headers={"Authorization": f"Bearer {alice}"}).get_json()["data"]["messages"]) == 0
    assert len(client.get(f"/documents/{doc_a2}/chat/history", headers={"Authorization": f"Bearer {alice}"}).get_json()["data"]["messages"]) == 2
    assert client.get(f"/documents/{doc_a1}/download", headers={"Authorization": f"Bearer {alice}"}).status_code == 200

    # Deleting doc_a2 cascades to chat_conversations and chat_messages.
    del_res = client.delete(f"/documents/{doc_a2}", headers={"Authorization": f"Bearer {alice}"})
    assert del_res.status_code == 200
    with sqlite3.connect(app.config["DB_PATH"]) as conn:
        assert conn.execute("SELECT COUNT(*) FROM chat_conversations WHERE document_id=?", (doc_a2,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM chat_messages WHERE document_id=?", (doc_a2,)).fetchone()[0] == 0


def test_duplicate_client_request_id_replays_without_extra_gemini_call(app, client):
    tok = _user_token(app, "idem-user")
    doc_id, _ = _upload(app, client, tok, "Idempotency test content.", "idem.pdf")
    gemini = _CountingGemini(reply="Summary once [C1].")
    app.config["GEMINI_CLIENT"] = gemini

    body = {"question": "Summarize this", "client_request_id": "req-abc-123"}
    r1 = client.post(f"/documents/{doc_id}/chat", json=body, headers={"Authorization": f"Bearer {tok}"})
    r2 = client.post(f"/documents/{doc_id}/chat", json=body, headers={"Authorization": f"Bearer {tok}"})

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert gemini.call_count == 1
    assert r2.get_json()["data"]["duplicate"] is True
    assert r2.get_json()["data"]["answer"] == r1.get_json()["data"]["answer"]

    hist = client.get(f"/documents/{doc_id}/chat/history", headers={"Authorization": f"Bearer {tok}"}).get_json()["data"]["messages"]
    assert len(hist) == 2


def test_chat_history_pagination(app, client):
    tok = _user_token(app, "page-user")
    doc_id, _ = _upload(app, client, tok, "Pagination test notes.", "pag.pdf")
    app.config["GEMINI_CLIENT"] = _CountingGemini(reply="Answer [C1].")

    for i in range(4):
        res = client.post(
            f"/documents/{doc_id}/chat",
            json={"question": f"Summarize part {i}"},
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert res.status_code == 200

    page1 = client.get(
        f"/documents/{doc_id}/chat/history?limit=4",
        headers={"Authorization": f"Bearer {tok}"},
    ).get_json()["data"]
    assert len(page1["messages"]) == 4
    assert page1["has_more"] is True
    assert page1["next_before_seq"] is not None

    page2 = client.get(
        f"/documents/{doc_id}/chat/history?limit=4&before_seq={page1['next_before_seq']}",
        headers={"Authorization": f"Bearer {tok}"},
    ).get_json()["data"]
    assert len(page2["messages"]) == 4
    assert page2["has_more"] is False
    seqs = [m["seq"] for m in page2["messages"]] + [m["seq"] for m in page1["messages"]]
    assert seqs == sorted(seqs)


def test_additive_migration_preserves_existing_pre_chat_database(tmp_path):
    db_path = tmp_path / "users.db"
    # Create legacy schema WITHOUT chat_conversations / chat_messages.
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE users (
                google_sub TEXT PRIMARY KEY,
                email TEXT NOT NULL,
                name TEXT,
                picture TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "INSERT INTO users VALUES ('legacy-sub', 'legacy@example.test', 'Legacy', NULL, '2025-01-01', '2025-01-01')"
        )
        conn.execute(
            """
            CREATE TABLE documents (
                id TEXT PRIMARY KEY,
                owner_google_sub TEXT NOT NULL,
                original_filename TEXT NOT NULL,
                stored_path TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                file_size INTEGER NOT NULL,
                page_count INTEGER NOT NULL DEFAULT 0,
                empty_page_count INTEGER NOT NULL DEFAULT 0,
                empty_page_numbers TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL,
                error_code TEXT,
                error_message TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "INSERT INTO documents VALUES ('11111111-1111-4111-8111-111111111111', 'legacy-sub', 'old.pdf', 'uploads/x/old.pdf', 'abc', 100, 1, 0, '[]', 'ready', NULL, NULL, '2025-01-01', '2025-01-01')"
        )

    cfg = load_config(
        env={
            "JWT_SECRET": "x" * 40,
            "GOOGLE_CLIENT_ID": "test-client.apps.googleusercontent.com",
            "DATA_DIR": str(tmp_path),
        },
        load_dotenv_file=False,
    )
    migrated_app = create_app(config=cfg, load_dotenv_file=False)
    assert migrated_app is not None

    with sqlite3.connect(db_path) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "chat_conversations" in tables
        assert "chat_messages" in tables
        assert conn.execute("SELECT COUNT(*) FROM users WHERE google_sub='legacy-sub'").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM documents WHERE original_filename='old.pdf'").fetchone()[0] == 1
