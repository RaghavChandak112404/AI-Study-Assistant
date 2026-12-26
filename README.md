# AI Study Assistant

AI Study Assistant is a local-first full-stack web application for uploading PDFs and asking **citation-grounded questions** strictly against your own documents.

> **Current milestone:** Phase 5 (Functional MVP Completion) — Google-only authentication, owner-scoped PDF ingestion and management, page-aware text extraction, per-document FAISS indexing, hybrid dense + lexical retrieval with a calibrated abstention gate, single-document Gemini Q&A with server-validated citations, and complete UI loading/empty/error/abstention states with baseline accessibility. Visual redesign, Docker/CI, and cloud deployment are planned for later phases.

## Architecture & Tech Stack
- **Frontend (`frontend/`):** React 18, Vite 5, React Router 7, Axios, Google Identity Services (GIS)
- **Backend (`backend/`):** Flask 3, Flask-JWT-Extended, Flask-CORS, `google-auth`, PyMuPDF (`pymupdf`)
- **Database:** SQLite (`DATA_DIR/users.db`, defaulting to `backend/data/users.db`) with `users`, `documents`, `document_pages`, and `chunks` tables
- **Retrieval & Indexing (`backend/retrieval/`):** Thin custom modules (no LangChain, no pickle) — deterministic page-preserving character chunker (`900` chars / `100` overlap), `sentence-transformers/all-MiniLM-L6-v2` (384-dim, L2-normalized), per-document FAISS `IndexFlatIP` with SHA-256 checksummed JSON `manifest.json`, and split direct-vs-synonym BM25+ lexical scoring fused via weighted Reciprocal Rank Fusion (`k=60`)
- **Answer Generation:** Official `google-genai` SDK (`gemini-3.5-flash-lite` default) with untrusted `<source>` delimiter escaping, Phase 4.3 calibrated 4-clause abstention gate, and server-side citation validation
- **Tests:** Offline `pytest` suite (`backend/tests/`) plus optional live model/Gemini markers

## Implemented Features vs Future Work

### Implemented (MVP through Phase 5)
- Google-only Sign-In via GIS; backend cryptographically verifies Google ID tokens (`google-auth`, `email_verified=true`), keys accounts by `google_sub`, and issues a separate application JWT (`1 hour` default expiry)
- Owner-scoped PDF upload, duplicate detection (`(owner_google_sub, sha256)`), listing, detail, and deletion (`POST/GET /documents`, `GET/DELETE /documents/<id>`)
- Page-aware PDF text extraction (1-indexed physical pages preserved; empty pages kept with warnings)
- Per-document chunking, embeddings, and tamper-checked FAISS `IndexFlatIP` indexing (`DATA_DIR/indexes/`)
- Single-document grounded chat (`POST /documents/<id>/chat`) with hybrid retrieval, calibrated abstention gate, server-built citations (`[C1]`, filename, page number, excerpt), and clear separation between grounded answers, abstentions, and technical errors
- Dashboard overview (document counts + recent docs), Library management (honest status/index badges, inline delete confirmation, retry/refresh), and Chat workspace (document selection with unavailable docs disabled and explained, validation, retry, non-persistent history notice)
- Baseline keyboard navigation, semantic landmarks, labels, visible focus outlines, and `aria-live` / `role="alert"` status announcements

### Not Implemented / Planned Later
- Visual redesign / new design system
- Docker, CI/CD, and cloud hosting/deployment (not deployed publicly yet)
- OCR for scanned/image-only PDFs
- Chat conversation persistence, multi-turn memory, streaming, or multi-document chat
- Password-based authentication (removed)
- `/recommend` legacy endpoint remains out of MVP scope

## Project Structure
```text
backend/
  app.py                 # Flask app factory, JWT/CORS setup, API routes
  auth_service.py        # Google ID token verification
  config.py              # Validated env config (no hardcoded secrets)
  db.py                  # SQLite schema & owner-scoped queries
  document_service.py    # Upload validation, storage, lifecycle, delete
  pdf_extractor.py       # PyMuPDF page-aware extractor
  chat_service.py        # Hybrid gate, context builder, prompt, citation validator
  gemini_client.py       # google-genai SDK wrapper & error mapping
  retrieval/             # Chunker, embedder, FAISS store, lexical BM25+, search, eval
  tests/                 # Offline pytest suite + synthetic eval fixtures
  CHAT_API.md            # Chat API & gate contract details
frontend/
  src/
    api.js               # Axios client, 401 expiry handler, readiness/PDF helpers
    App.jsx              # Auth-gated routing, session check, fallback page
    components/          # Sidebar, Topbar, Background
    pages/               # LoginPage, Dashboard, LibraryPage, ChatPage, AccountPage
```

## Prerequisites
- Python `3.12` (with existing `backend/.venv` or a fresh virtual environment)
- Node.js `18+` and `npm`
- A Google Cloud OAuth 2.0 Web Application Client ID with authorised JavaScript origins:
  - `http://localhost:5173`
  - `http://127.0.0.1:5173`
- A Google AI Studio Gemini API key (required for live chat responses; offline tests do not need it)

## Configuration & Environment Variables
Copy the blank templates before running locally:
- `backend/.env.example` → `backend/.env`
- `frontend/.env.example` → `frontend/.env`

Never commit `.env` files, database files, or `DATA_DIR`.

### Backend (`backend/.env`, verified from `backend/config.py`)
| Variable | Purpose | Default / Requirement |
|---|---|---|
| `JWT_SECRET` | Secret signing key for app JWTs | **Required** (≥ 32 chars; e.g. `python -c "import secrets; print(secrets.token_urlsafe(48))"`) |
| `GOOGLE_CLIENT_ID` | Expected OAuth audience for Google ID tokens | **Required** (must match `VITE_GOOGLE_CLIENT_ID`) |
| `GEMINI_API_KEY` | Gemini API key (server-side only) | Required for live chat |
| `GEMINI_MODEL` | Gemini model ID | `gemini-3.5-flash-lite` |
| `GEMINI_TIMEOUT_SECONDS` | Bounded provider request timeout | `25.0` (`(0, 120]`) |
| `DATA_DIR` | Directory for `users.db`, `uploads/`, `indexes/` | `backend/data` |
| `CORS_ORIGINS` | Comma-separated explicit allowed origins (no `*`) | `http://localhost:5173,http://127.0.0.1:5173` |
| `JWT_ACCESS_TOKEN_EXPIRES_SECONDS` | App JWT lifetime in seconds | `3600` |
| `HOST` / `PORT` / `FLASK_DEBUG` | Server bind address, port, debug mode | `127.0.0.1` / `5000` / `false` |
| `RETRIEVAL_SIMILARITY_THRESHOLD` | Dense cosine similarity threshold | `0.35` (`[0, 1]`) |
| `RETRIEVAL_LEXICAL_MIN_BM25` | Direct BM25+ lexical threshold | `1.5` (`[0, 100]`) |
| `RETRIEVAL_LEXICAL_MIN_COVERAGE` | Minimum direct query-term coverage | `0.5` (`[0, 1]`) |
| `RETRIEVAL_RRF_K` | Reciprocal Rank Fusion constant | `60` |
| `RETRIEVAL_DENSE_WEIGHT` / `RETRIEVAL_LEXICAL_WEIGHT` | RRF weights | `0.5` / `0.5` |
| `CHAT_TOP_K_DEFAULT` / `CHAT_TOP_K_MAX` | Retrieved chunks default / max | `5` / `8` |
| `CHAT_MAX_QUESTION_CHARS` | Max question length | `1000` |
| `CHAT_MAX_EXCERPT_CHARS` / `CHAT_MAX_CONTEXT_CHARS` | Per-chunk / total prompt excerpt caps | `900` / `4500` |
| `CHAT_MAX_OUTPUT_TOKENS` | Max Gemini output tokens | `512` |
| `YOUTUBE_API_KEY`, `GOOGLE_CSE_KEY`, `GOOGLE_CSE_CX` | Optional keys used only by legacy `/recommend` | Blank |

### Frontend (`frontend/.env`, verified from `frontend/.env.example`)
| Variable | Purpose | Default |
|---|---|---|
| `VITE_GOOGLE_CLIENT_ID` | Public GIS Web Client ID | **Required** (must match backend `GOOGLE_CLIENT_ID`) |
| `VITE_API_BASE_URL` | Flask backend base URL | `http://127.0.0.1:5000` |

## Storage & PDF Limits
```text
DATA_DIR/
  users.db
  uploads/<sha256(google_sub)>/<document-uuid>.pdf
  indexes/<sha256(google_sub)>/<document-uuid>/{index.faiss, manifest.json}
```
- **Limits:** PDF only (verified by `%PDF-` magic bytes and PyMuPDF), max **10 MB**, max **100 physical pages**.
- **Rejected uploads:** Empty/non-PDF/corrupt/encrypted PDFs and scanned image-only PDFs (`no_extractable_text`; no OCR).
- **Mixed PDFs:** Accepted if at least one page has extractable text; empty pages are preserved with warnings.
- **Duplicates:** Scoped per `(owner_google_sub, sha256)`; re-uploading a `ready` document returns `200` with `duplicate: true`.
- **Auth & isolation:** Every document and chat endpoint verifies JWT and scopes queries by `google_sub`. Missing and other-user IDs return identical `404` responses.

## API Summary
- `POST /auth/google` — Verify Google ID token and issue app JWT (`access_token`).
- `GET /me` — Authenticated user profile.
- `POST /documents` — Upload (`multipart/form-data`, field `file`), extract, and index synchronously (`201` new, `200` duplicate).
- `GET /documents` — List owned document metadata (no extracted text or paths).
- `GET /documents/<document_id>` — Owned document metadata + warnings.
- `DELETE /documents/<document_id>` — Delete owned PDF, extracted pages, chunks, and FAISS index.
- `POST /documents/<document_id>/chat` — Grounded single-document Q&A (`{ "question": "...", "top_k": 5 }`). See `backend/CHAT_API.md`.
- `POST /upload_pdf`, `POST /ask` — Deprecated (`410 Gone`).
- `POST /recommend` — Legacy endpoint (out of MVP scope).

## Local Setup & Run
```powershell
# Terminal 1 — Backend (http://127.0.0.1:5000, debug off)
cd backend
.\.venv\Scripts\python.exe app.py

# Terminal 2 — Frontend (http://localhost:5173)
cd frontend
npm run dev
```

*(First upload or chat triggers downloading/loading `sentence-transformers/all-MiniLM-L6-v2` into the local Hugging Face cache if not already cached.)*

## Tests & Build
```powershell
# Backend offline pytest suite (skips live_model and live_gemini markers)
backend\.venv\Scripts\python.exe -m pytest backend\tests -m "not live_model and not live_gemini" -v

# Optional live tests (require local model cache / GEMINI_API_KEY)
backend\.venv\Scripts\python.exe -m pytest backend\tests -m live_model -v
backend\.venv\Scripts\python.exe -m pytest backend\tests -m live_gemini -v

# Frontend production build
npm --prefix frontend run build
```

Note: Automated frontend tests are not yet configured in `frontend/package.json`.

## Author
Raghav Chandak
