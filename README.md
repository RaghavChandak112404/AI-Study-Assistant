# AI Study Assistant

AI Study Assistant is a full-stack web application built with **Flask**, **SQLite**, **PyMuPDF**, **Google Identity Services**, and **React 18 / Vite 5**.

> **Current milestone:** Phase 2 complete — Google-only authentication, persistent owner-scoped PDF document management, and safe page-aware text extraction. Embeddings, FAISS retrieval, grounded RAG chat, and citations are planned for later phases.

## Current Tech Stack
- **Frontend:** React 18, Vite 5, React Router 7, Axios (`frontend/`)
- **Backend:** Flask 3, Flask-JWT-Extended, Flask-CORS, `google-auth`, PyMuPDF (`backend/`)
- **Database:** SQLite (`DATA_DIR/users.db`, defaulting to `backend/data/users.db`)
- **Tests:** `pytest` (offline suite in `backend/tests/`)

## Storage Layout (`DATA_DIR`)
`DATA_DIR` is configurable via `backend/.env` and defaults to `backend/data/` (resolved independently of working directory, ignored by Git):

```text
DATA_DIR/
  users.db
  uploads/
    <sha256(google_sub)>/
      <document-uuid>.pdf
```

- Original filenames are sanitized strictly for display metadata and never used as storage paths.
- Owner directories use a non-reversible SHA-256 hash of `google_sub` (no raw IDs or emails in paths).
- Extracted page text is stored per physical page (1-indexed) in the SQLite `document_pages` table with `ON DELETE CASCADE`.

## PDF Validation & Document Rules
- **File type:** Verified with `%PDF-` magic bytes and PyMuPDF parsing (not extension/MIME alone).
- **Limits:** Maximum **10 MB** per upload and **100 physical pages** per PDF.
- **Rejected uploads:** Missing/empty files, non-PDF content, corrupted PDFs, encrypted/password-protected PDFs, and fully blank/scanned image-only PDFs (`no_extractable_text`; OCR is not supported).
- **Mixed PDFs:** Accepted if at least one page contains extractable text; empty pages are preserved with `empty_page_count`, `empty_page_numbers`, and an `empty_pages` warning.
- **Duplicates:** Scoped per `(owner_google_sub, sha256)`. Re-uploading a `ready` duplicate returns HTTP `200` with `duplicate: true` and existing metadata; uploading while an identical document is processing returns `409`; failed attempts are cleaned up so retries can proceed.
- **Owner isolation:** Every document query/update/delete scopes by both `id` and authenticated `google_sub`. Missing and other-user document IDs return identical `404` responses.

## API Endpoints
All document endpoints require an application JWT (`Authorization: Bearer <token>`):
- `POST /auth/google` — Verify Google ID token (`google-auth`) and issue application JWT.
- `GET /me` — Return the authenticated user profile.
- `POST /documents` — Upload (`multipart/form-data`, field `file`), validate, extract page text, store PDF. Returns `201` (new) or `200` (`duplicate: true`).
- `GET /documents` — List authenticated user's documents (newest first; metadata only).
- `GET /documents/{document_id}` — Safe metadata and warnings for an owned document (`404` if missing/unowned).
- `DELETE /documents/{document_id}` — Delete owned document, extracted pages, and stored PDF (`404` if missing/unowned/already deleted).
- `POST /upload_pdf` & `POST /ask` — Deprecated (`410 Gone`). Use `POST /documents` for uploads; grounded document chat will be added in a later phase.
- `POST /recommend` — Existing legacy endpoint (out of MVP scope).

## Configuration
Copy the blank templates before running locally:
- `backend/.env.example` → `backend/.env` (set `JWT_SECRET` ≥ 32 chars and `GOOGLE_CLIENT_ID`).
- `frontend/.env.example` → `frontend/.env` (set `VITE_GOOGLE_CLIENT_ID` matching `GOOGLE_CLIENT_ID`).

Never commit `.env` files, database files, or `DATA_DIR`.

## Running Tests & Builds
```powershell
# Backend offline tests
backend\.venv\Scripts\python.exe -m pytest backend\tests -v

# Frontend production build
npm --prefix frontend run build
```

## Local Run
```powershell
# Terminal 1 — Backend (defaults to http://127.0.0.1:5000, debug off)
cd backend
.\.venv\Scripts\python.exe app.py

# Terminal 2 — Frontend (http://localhost:5173)
cd frontend
npm run dev
```

## Author
Raghav Chandak
