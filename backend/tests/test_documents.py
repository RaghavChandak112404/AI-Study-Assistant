import hashlib
import io
from pathlib import Path
import sqlite3
import uuid

from flask_jwt_extended import create_access_token
import pymupdf
import pytest

from db import create_document_record, upsert_google_user
import document_service
from document_service import DocumentServiceError, owner_storage_id, resolve_safe_storage_path


def _make_pdf_bytes(pages: list[str], encrypt_password: str | None = None) -> bytes:
    """Programmatically build a PDF fixture in memory using PyMuPDF."""
    doc = pymupdf.open()
    try:
        for text in pages:
            page = doc.new_page()
            if text:
                page.insert_text((72, 72), text)
        if encrypt_password is not None:
            return doc.tobytes(
                encryption=pymupdf.PDF_ENCRYPT_AES_256,
                user_pw=encrypt_password,
                owner_pw=f"{encrypt_password}-owner",
            )
        return doc.tobytes()
    finally:
        doc.close()


def _create_user_and_token(app, sub: str, email: str = "user@example.test") -> str:
    with app.app_context():
        upsert_google_user(google_sub=sub, email=email, name=f"User {sub}")
        return create_access_token(identity=sub)


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _upload_pdf(client, token: str, data: bytes, filename: str = "sample.pdf"):
    return client.post(
        "/documents",
        data={"file": (io.BytesIO(data), filename)},
        content_type="multipart/form-data",
        headers=_auth_header(token),
    )


def _db_connect(app) -> sqlite3.Connection:
    conn = sqlite3.connect(app.config["DB_PATH"])
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def _all_upload_files(app) -> list[Path]:
    uploads_dir = Path(app.config["DATA_DIR"]) / "uploads"
    if not uploads_dir.exists():
        return []
    return [p for p in uploads_dir.rglob("*") if p.is_file()]


# ---------- A. Authentication ----------

def test_document_endpoints_require_valid_app_jwt(client):
    fake_id = str(uuid.uuid4())
    for method, path in [
        ("POST", "/documents"),
        ("GET", "/documents"),
        ("GET", f"/documents/{fake_id}"),
        ("DELETE", f"/documents/{fake_id}"),
    ]:
        r_missing = client.open(path, method=method)
        assert r_missing.status_code == 401
        assert r_missing.get_json()["success"] is False
        assert r_missing.get_json()["error"]["code"] == "MISSING_TOKEN"

        r_google = client.open(
            path,
            method=method,
            headers={"Authorization": "Bearer fake.google.id_token"},
        )
        assert r_google.status_code == 401
        assert r_google.get_json()["error"]["code"] == "INVALID_TOKEN"


# ---------- B. Successful Upload ----------

def test_upload_valid_multipage_pdf_persists_metadata_file_and_pages(app, client):
    sub = "sub-alice-001"
    token = _create_user_and_token(app, sub, "alice@example.test")
    pdf_bytes = _make_pdf_bytes(["Hello page one.", "Second page content here."])
    expected_sha = hashlib.sha256(pdf_bytes).hexdigest()

    resp = _upload_pdf(client, token, pdf_bytes, filename="notes.pdf")
    assert resp.status_code == 201
    body = resp.get_json()
    assert body["success"] is True
    assert body["data"]["duplicate"] is False
    assert body["data"]["warnings"] == []

    doc_meta = body["data"]["document"]
    doc_id = doc_meta["id"]
    assert str(uuid.UUID(doc_id)) == doc_id
    assert doc_meta["filename"] == "notes.pdf"
    assert doc_meta["file_size"] == len(pdf_bytes)
    assert doc_meta["page_count"] == 2
    assert doc_meta["status"] == "ready"
    assert doc_meta["empty_page_count"] == 0
    assert doc_meta["empty_page_numbers"] == []

    raw_json = resp.get_data(as_text=True)
    assert app.config["DATA_DIR"] not in raw_json
    assert sub not in raw_json
    assert "Hello page one." not in raw_json
    assert "stored_path" not in doc_meta

    # Verify stored PDF exists at opaque owner-scoped path
    expected_dir = Path(app.config["DATA_DIR"]) / "uploads" / owner_storage_id(sub)
    stored_pdf = expected_dir / f"{doc_id}.pdf"
    assert stored_pdf.is_file()
    assert stored_pdf.read_bytes() == pdf_bytes
    assert sub not in str(stored_pdf)
    assert "alice@example.test" not in str(stored_pdf)

    # Verify SQLite metadata and 1-indexed pages
    conn = _db_connect(app)
    row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
    assert row["sha256"] == expected_sha
    assert row["owner_google_sub"] == sub
    pages = conn.execute(
        "SELECT page_number, extracted_text, character_count, is_empty "
        "FROM document_pages WHERE document_id = ? ORDER BY page_number",
        (doc_id,),
    ).fetchall()
    conn.close()
    assert len(pages) == 2
    assert pages[0]["page_number"] == 1
    assert "Hello page one." in pages[0]["extracted_text"]
    assert pages[0]["character_count"] == len(pages[0]["extracted_text"].strip())
    assert pages[0]["is_empty"] == 0
    assert pages[1]["page_number"] == 2
    assert "Second page content here." in pages[1]["extracted_text"]


# ---------- C. List and Detail ----------

def test_list_and_detail_metadata_newest_first(app, client):
    token = _create_user_and_token(app, "sub-list", "list@example.test")

    empty = client.get("/documents", headers=_auth_header(token))
    assert empty.status_code == 200
    assert empty.get_json()["data"]["documents"] == []

    r1 = _upload_pdf(client, token, _make_pdf_bytes(["Doc one"]), "first.pdf")
    r2 = _upload_pdf(client, token, _make_pdf_bytes(["Doc two"]), "second.pdf")
    id1 = r1.get_json()["data"]["document"]["id"]
    id2 = r2.get_json()["data"]["document"]["id"]

    listed = client.get("/documents", headers=_auth_header(token))
    assert listed.status_code == 200
    docs = listed.get_json()["data"]["documents"]
    assert [d["id"] for d in docs] == [id2, id1]
    assert "Doc one" not in listed.get_data(as_text=True)
    assert app.config["DATA_DIR"] not in listed.get_data(as_text=True)

    detail = client.get(f"/documents/{id1}", headers=_auth_header(token))
    assert detail.status_code == 200
    assert detail.get_json()["data"]["document"]["id"] == id1
    assert "Doc one" not in detail.get_data(as_text=True)
    assert app.config["DATA_DIR"] not in detail.get_data(as_text=True)


# ---------- D. Ownership Isolation ----------

def test_owner_isolation_and_indistinguishable_404(app, client):
    token_a = _create_user_and_token(app, "sub-owner-a", "a@example.test")
    token_b = _create_user_and_token(app, "sub-owner-b", "b@example.test")
    pdf_bytes = _make_pdf_bytes(["Private document for A"])

    up_a = _upload_pdf(client, token_a, pdf_bytes, "private.pdf")
    doc_a_id = up_a.get_json()["data"]["document"]["id"]
    missing_id = str(uuid.uuid4())

    # User B's list does not contain A's document
    list_b = client.get("/documents", headers=_auth_header(token_b))
    assert list_b.status_code == 200
    assert list_b.get_json()["data"]["documents"] == []

    # Identical 404 response for another user's doc vs nonexistent doc
    get_other = client.get(f"/documents/{doc_a_id}", headers=_auth_header(token_b))
    get_missing = client.get(f"/documents/{missing_id}", headers=_auth_header(token_b))
    assert get_other.status_code == 404
    assert get_missing.status_code == 404
    assert get_other.get_json() == get_missing.get_json()

    del_other = client.delete(f"/documents/{doc_a_id}", headers=_auth_header(token_b))
    del_missing = client.delete(f"/documents/{missing_id}", headers=_auth_header(token_b))
    assert del_other.status_code == 404
    assert del_missing.status_code == 404
    assert del_other.get_json() == del_missing.get_json()

    # User B uploading identical bytes gets an independent document
    up_b = _upload_pdf(client, token_b, pdf_bytes, "private.pdf")
    assert up_b.status_code == 201
    assert up_b.get_json()["data"]["duplicate"] is False
    doc_b_id = up_b.get_json()["data"]["document"]["id"]
    assert doc_b_id != doc_a_id
    assert len(_all_upload_files(app)) == 2


# ---------- E. Duplicate Upload Behavior ----------

def test_duplicate_upload_same_owner_returns_200_existing(app, client):
    token = _create_user_and_token(app, "sub-dup", "dup@example.test")
    pdf_bytes = _make_pdf_bytes(["Duplicate test content"])

    r1 = _upload_pdf(client, token, pdf_bytes, "first-name.pdf")
    r2 = _upload_pdf(client, token, pdf_bytes, "second-name.pdf")
    assert r1.status_code == 201
    assert r2.status_code == 200
    assert r2.get_json()["data"]["duplicate"] is True
    assert r2.get_json()["data"]["document"]["id"] == r1.get_json()["data"]["document"]["id"]
    assert len(_all_upload_files(app)) == 1


def test_duplicate_while_processing_returns_409_and_failed_allows_retry(app, client):
    sub = "sub-dup-states"
    token = _create_user_and_token(app, sub, "states@example.test")
    pdf_bytes = _make_pdf_bytes(["Retryable PDF content"])
    sha = hashlib.sha256(pdf_bytes).hexdigest()

    with app.app_context():
        create_document_record(
            document_id=str(uuid.uuid4()),
            owner_google_sub=sub,
            original_filename="active.pdf",
            stored_path=f"uploads/{owner_storage_id(sub)}/active.pdf",
            sha256=sha,
            file_size=len(pdf_bytes),
            status="processing",
        )
    conflict = _upload_pdf(client, token, pdf_bytes, "retry.pdf")
    assert conflict.status_code == 409
    assert conflict.get_json()["error"]["code"] == "duplicate_document"

    # Flip existing row to 'failed' and confirm retry succeeds
    conn = _db_connect(app)
    with conn:
        conn.execute("UPDATE documents SET status = 'failed' WHERE owner_google_sub = ?", (sub,))
    conn.close()

    retry = _upload_pdf(client, token, pdf_bytes, "retry.pdf")
    assert retry.status_code == 201
    assert retry.get_json()["data"]["duplicate"] is False


# ---------- F. PDF Validation ----------

def test_pdf_validation_rejects_invalid_cases(app, client):
    token = _create_user_and_token(app, "sub-val", "val@example.test")

    # Missing file part
    r_missing = client.post("/documents", content_type="multipart/form-data", headers=_auth_header(token))
    assert r_missing.status_code == 400
    assert r_missing.get_json()["error"]["code"] == "missing_file"

    # Empty file
    r_empty = _upload_pdf(client, token, b"", "empty.pdf")
    assert r_empty.status_code == 400
    assert r_empty.get_json()["error"]["code"] == "empty_file"

    # Non-PDF bytes with .pdf extension (fails magic byte check)
    r_fake = _upload_pdf(client, token, b"not a pdf at all", "fake.pdf")
    assert r_fake.status_code == 415
    assert r_fake.get_json()["error"]["code"] == "invalid_pdf"

    # Corrupted PDF with %PDF- magic header
    r_corrupt = _upload_pdf(client, token, b"%PDF-1.7 corrupted garbage bytes", "corrupt.pdf")
    assert r_corrupt.status_code == 422
    assert r_corrupt.get_json()["error"]["code"] == "invalid_pdf"

    # Exceeds 10 MB limit
    oversized = b"%PDF-" + b"0" * (10 * 1024 * 1024)
    r_big = _upload_pdf(client, token, oversized, "huge.pdf")
    assert r_big.status_code == 413
    assert r_big.get_json()["error"]["code"] == "file_too_large"

    # Exceeds 100 pages limit
    too_many = _make_pdf_bytes([f"Page {i}" for i in range(1, 102)])
    r_pages = _upload_pdf(client, token, too_many, "long.pdf")
    assert r_pages.status_code == 422
    assert r_pages.get_json()["error"]["code"] == "too_many_pages"

    # Encrypted / password-protected PDF
    encrypted = _make_pdf_bytes(["Secret page"], encrypt_password="pw123")
    r_enc = _upload_pdf(client, token, encrypted, "locked.pdf")
    assert r_enc.status_code == 422
    assert r_enc.get_json()["error"]["code"] == "encrypted_pdf"

    # Fully blank / scanned no-text PDF
    scanned = _make_pdf_bytes(["", ""])
    r_scan = _upload_pdf(client, token, scanned, "scanned.pdf")
    assert r_scan.status_code == 422
    assert r_scan.get_json()["error"]["code"] == "no_extractable_text"

    assert _all_upload_files(app) == []


def test_mixed_pdf_preserves_empty_pages_and_emits_warning(app, client):
    token = _create_user_and_token(app, "sub-mixed", "mixed@example.test")
    pdf_bytes = _make_pdf_bytes(["Intro text", "", "Body text", "   "])

    resp = _upload_pdf(client, token, pdf_bytes, "mixed.pdf")
    assert resp.status_code == 201
    data = resp.get_json()["data"]
    doc = data["document"]
    assert doc["page_count"] == 4
    assert doc["empty_page_count"] == 2
    assert doc["empty_page_numbers"] == [2, 4]
    assert len(data["warnings"]) == 1
    assert data["warnings"][0]["code"] == "empty_pages"

    conn = _db_connect(app)
    pages = conn.execute(
        "SELECT page_number, is_empty FROM document_pages WHERE document_id = ? ORDER BY page_number",
        (doc["id"],),
    ).fetchall()
    conn.close()
    assert [(p["page_number"], p["is_empty"]) for p in pages] == [(1, 0), (2, 1), (3, 0), (4, 1)]


# ---------- G. Filename Safety & K. Path Traversal ----------

@pytest.mark.parametrize(
    "malicious_name",
    [
        "../../users.db",
        "..\\..\\users.db",
        "C:\\Windows\\System32\\evil.pdf",
        "/etc/passwd",
        "bad\x00name\t\x1f.pdf",
    ],
)
def test_malicious_filenames_sanitized_and_contained(app, client, malicious_name):
    sub = "sub-fname"
    token = _create_user_and_token(app, sub, "fname@example.test")
    pdf_bytes = _make_pdf_bytes([f"Safe content for {malicious_name}"])

    resp = _upload_pdf(client, token, pdf_bytes, filename=malicious_name)
    assert resp.status_code == 201
    doc = resp.get_json()["data"]["document"]
    assert ".." not in doc["filename"]
    assert "/" not in doc["filename"]
    assert "\\" not in doc["filename"]
    assert "\x00" not in doc["filename"]
    assert "\t" not in doc["filename"]
    assert "\x1f" not in doc["filename"]

    files = _all_upload_files(app)
    assert len(files) == 1
    assert files[0].name == f"{doc['id']}.pdf"
    assert files[0].resolve().is_relative_to(Path(app.config["DATA_DIR"]).resolve())


def test_crlf_filename_safely_handled_without_escape(app, client):
    token = _create_user_and_token(app, "sub-crlf", "crlf@example.test")
    pdf_bytes = _make_pdf_bytes(["CRLF filename test"])
    resp = _upload_pdf(client, token, pdf_bytes, filename="bad\x00name\r\n.pdf")
    assert resp.status_code in (201, 400)
    if resp.status_code == 201:
        name = resp.get_json()["data"]["document"]["filename"]
        assert "\r" not in name and "\n" not in name and "\x00" not in name
    else:
        assert _all_upload_files(app) == []


def test_resolve_safe_storage_path_blocks_traversal_and_symlinks(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    with pytest.raises(DocumentServiceError):
        resolve_safe_storage_path(data_dir, "../escape.pdf")
    with pytest.raises(DocumentServiceError):
        resolve_safe_storage_path(data_dir, str((tmp_path / "outside.pdf").resolve()))


# ---------- H. Delete Lifecycle ----------

def test_delete_removes_db_pages_and_pdf_and_is_idempotent_404(app, client):
    token = _create_user_and_token(app, "sub-del", "del@example.test")
    up = _upload_pdf(client, token, _make_pdf_bytes(["Delete me", "Page two"]), "bye.pdf")
    doc_id = up.get_json()["data"]["document"]["id"]
    assert len(_all_upload_files(app)) == 1

    d1 = client.delete(f"/documents/{doc_id}", headers=_auth_header(token))
    assert d1.status_code == 200
    assert d1.get_json()["data"] == {"deleted": True, "id": doc_id}
    assert _all_upload_files(app) == []

    conn = _db_connect(app)
    assert conn.execute("SELECT COUNT(*) FROM documents WHERE id = ?", (doc_id,)).fetchone()[0] == 0
    assert (
        conn.execute("SELECT COUNT(*) FROM document_pages WHERE document_id = ?", (doc_id,)).fetchone()[0]
        == 0
    )
    conn.close()

    # Repeat delete returns 404
    d2 = client.delete(f"/documents/{doc_id}", headers=_auth_header(token))
    assert d2.status_code == 404
    assert d2.get_json()["error"]["code"] == "document_not_found"


def test_delete_storage_failure_marks_deleting_and_returns_500(app, client, monkeypatch):
    token = _create_user_and_token(app, "sub-del-fail", "delfail@example.test")
    up = _upload_pdf(client, token, _make_pdf_bytes(["Protected file"]), "keep.pdf")
    doc_id = up.get_json()["data"]["document"]["id"]

    def boom(_data_dir, _rel_path):
        raise OSError("disk locked")

    monkeypatch.setattr(document_service, "_remove_document_artifacts", boom)
    resp = client.delete(f"/documents/{doc_id}", headers=_auth_header(token))
    assert resp.status_code == 500
    assert resp.get_json()["error"]["code"] == "storage_error"

    conn = _db_connect(app)
    row = conn.execute("SELECT status FROM documents WHERE id = ?", (doc_id,)).fetchone()
    conn.close()
    assert row["status"] == "deleting"


# ---------- I. Failure Cleanup ----------

@pytest.mark.parametrize(
    "fail_target,expected_status,expected_code",
    [
        ("write", 500, "storage_error"),
        ("extract", 500, "extraction_error"),
        ("finalize", 500, "storage_error"),
    ],
)
def test_failure_cleanup_leaves_no_orphans(app, client, monkeypatch, fail_target, expected_status, expected_code):
    token = _create_user_and_token(app, f"sub-clean-{fail_target}", "clean@example.test")
    pdf_bytes = _make_pdf_bytes([f"Cleanup test {fail_target}"])

    if fail_target == "write":
        monkeypatch.setattr(document_service.os, "replace", lambda _a, _b: (_ for _ in ()).throw(OSError("fs full")))
    elif fail_target == "extract":
        monkeypatch.setattr(
            document_service,
            "extract_pdf_pages",
            lambda _path: (_ for _ in ()).throw(RuntimeError("boom")),
        )
    elif fail_target == "finalize":
        monkeypatch.setattr(
            document_service,
            "finalize_document_with_pages",
            lambda **_kwargs: (_ for _ in ()).throw(sqlite3.OperationalError("db locked")),
        )

    resp = _upload_pdf(client, token, pdf_bytes, "fail.pdf")
    assert resp.status_code == expected_status
    assert resp.get_json()["error"]["code"] == expected_code

    assert _all_upload_files(app) == []
    conn = _db_connect(app)
    assert conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM document_pages").fetchone()[0] == 0
    conn.close()


# ---------- J. Legacy Endpoints ----------

def test_legacy_upload_and_ask_are_deprecated(app, client):
    token = _create_user_and_token(app, "sub-legacy", "legacy@example.test")

    r_up = client.post("/upload_pdf", headers=_auth_header(token))
    assert r_up.status_code == 410
    assert r_up.get_json()["error"]["code"] == "deprecated_endpoint"

    r_ask = client.post(
        "/ask",
        json={"context": "raw text", "question": "hi"},
        headers=_auth_header(token),
    )
    assert r_ask.status_code == 410
    assert r_ask.get_json()["error"]["code"] == "deprecated_endpoint"

    # /recommend remains registered behind JWT (returns 401 without token)
    assert client.post("/recommend").status_code == 401
