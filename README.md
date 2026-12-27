# AI Study Assistant

AI Study Assistant is a full-stack web application for uploading PDFs and studying directly from your own documents with **citation-grounded Q&A**, **study-intelligence modes**, **persistent per-document chat history**, **secure PDF download**, and **privacy-preserving study recommendations**.

> **Status:** Application features, editorial UI redesign (Dark Archive + Light Paper), Docker/Caddy/Cloudflare Pages hosting preparation, and GitHub Actions CI are complete in the repository. **Public deployment has not been performed yet** — see [DEPLOYMENT.md](DEPLOYMENT.md) for the exact step-by-step setup.

## Architecture & Tech Stack
- **Frontend (`frontend/`):** React 18, Vite 5, React Router 7, Axios, Google Identity Services (GIS), `lucide-react`, `react-markdown` + `remark-gfm` + `rehype-sanitize`, self-hosted Fontsource Variable fonts (`Fraunces`, `Inter`, `JetBrains Mono`)
- **Backend (`backend/`):** Flask 3, Flask-JWT-Extended, Flask-CORS, `google-auth`, PyMuPDF (`pymupdf`), Gunicorn (production WSGI via `backend/wsgi.py`)
- **Database:** SQLite (`DATA_DIR/users.db`, defaulting to `backend/data/users.db`) with `users`, `documents`, `document_pages`, `chunks`, `chat_conversations`, and `chat_messages` tables (`PRAGMA foreign_keys = ON`)
- **Retrieval & Indexing (`backend/retrieval/`):** Thin custom modules (no LangChain, no pickle) — deterministic page-preserving character chunker (`900` chars / `100` overlap), `sentence-transformers/all-MiniLM-L6-v2` (384-dim, L2-normalized), per-document FAISS `IndexFlatIP` with SHA-256 checksummed JSON `manifest.json`, and split direct-vs-synonym BM25+ lexical scoring fused via weighted Reciprocal Rank Fusion (`k=60`)
- **Answer Generation & Study Modes:** Official `google-genai` SDK (`gemini-3.5-flash-lite` default), deterministic intent/mode layer (`backend/study_modes.py`), untrusted delimiter escaping, calibrated abstention gate for factual QA, and server-side citation validation
- **Hosting Architecture (Prepared, Not Yet Deployed):** Cloudflare Pages (frontend) + Oracle Cloud Always Free ARM64 VM (`2 OCPU / 12 GB`) running Docker Compose + Gunicorn + Caddy auto-HTTPS + DuckDNS (backend)
- **Tests & CI:** Offline `pytest` suite (`backend/tests/`), Node built-in frontend unit tests (`frontend/tests/phase_b_utils.test.mjs`), and least-privilege GitHub Actions workflow (`.github/workflows/ci.yml`)

## Implemented Features
- **Authentication & Isolation:** Google-only Sign-In via GIS; backend verifies Google ID tokens (`google-auth`, `email_verified=true`), keys accounts by `google_sub`, and issues a separate app JWT (`1 hour` default expiry). Missing and cross-user resource IDs return identical `404` responses.
- **Persistent Document Library:** Owner-scoped PDF upload (`<= 10 MB`, `<= 100` pages), duplicate detection (`(owner_google_sub, sha256)`), page-aware extraction (1-indexed physical pages preserved), FAISS indexing, filename search/filtering, honest upload/processing lifecycle UI, safe deletion with cascade cleanup, and **authenticated original PDF download** (`GET /documents/<id>/download`).
- **Citation-First AI Workspace:** Three-pane desktop layout (collapsible document rail, editorial reading stream with sanitized Markdown + clickable inline `[C1]` markers + hover preview, and clamped/expandable source panel) with mobile slide-over drawers.
- **Study Intelligence (`backend/study_modes.py`):** Deterministic intent/mode layer distinguishing `summary`, `notes`, `quiz`, `flashcards`, `comparison`, `synthesis`, `example`, `explanation` (`simple` / `deep` / `step_by_step`), contextual `followup`, and strict `factual_qa`. Broad-coverage modes sample evenly across physical pages and explicitly disclose incomplete coverage on large documents. Educational explanations separate `From your document` (cited) from `Additional explanation` (uncited); factual QA and document-only prompts retain strict abstention.
- **Persistent Per-Document Chat:** SQLite-backed conversations restored on refresh and document switch (`GET/DELETE /documents/<id>/chat/history`), pagination, `client_request_id` idempotency, contextual follow-up history, inline-confirmed **Clear chat**, and cascade deletion when a PDF is removed.
- **Privacy-Safe Recommendations (`POST /recommend`):** Source-weighted multiword phrase extraction (`title > headings > repeated body concepts`), conversational task/scope filtering so instructions never contaminate search queries, YouTube Data API v3 + Tavily Search API with bounded 1-step fallback, TTL cache, and per-user rate limiting. External providers receive only short derived phrases (`<= 80` chars, `<= 8` terms).
- **UI Design System:** Approved **Dark Archive** default and first-class **Light Paper** theme with zero-flash persistence, self-hosted fonts (zero Google Fonts network requests), accessible landmarks, keyboard navigation, and `prefers-reduced-motion` support.

### Not Implemented / Out of Scope
- Live public deployment (prepared in repo; not deployed yet)
- OCR for scanned/image-only PDFs
- Multi-document cross-file chat or streaming responses
- Password-based authentication (removed)

## Project Structure
```text
.github/workflows/ci.yml   # Offline tests, build, hygiene, Compose & ARM64 build-check
Caddyfile                  # Auto-HTTPS reverse proxy (11 MB limit, 120s timeouts)
DEPLOYMENT.md              # Oracle ARM64 + DuckDNS + Caddy + Cloudflare Pages guide
DESIGN_SYSTEM.md           # Design brief, tokens, and component inventory
docker-compose.yml         # Private backend + Caddy + persistent study_data volume
.env.docker.example        # Root Compose BACKEND_DOMAIN placeholder
backend/
  Dockerfile               # Native linux/arm64 non-root Gunicorn image
  .dockerignore            # Excludes secrets, .venv, data, tests, frontend
  app.py                   # Flask app factory, /health, JWT/CORS, API routes
  auth_service.py          # Google ID token verification
  config.py                # Validated env config (no hardcoded secrets)
  db.py                    # SQLite schema, additive migration & owner-scoped queries
  document_service.py      # Upload, storage, download validation, lifecycle, delete
  pdf_extractor.py         # PyMuPDF page-aware extractor
  study_modes.py           # Intent/mode layer, broad sampling & mode prompts
  chat_service.py          # Hybrid gate, study routing, persistence & citation validation
  gemini_client.py         # google-genai SDK wrapper & error mapping
  recommend_service.py     # Privacy-safe YouTube & Tavily recommendations
  wsgi.py                  # Gunicorn WSGI entry point
  requirements.txt         # Runtime dependencies
  requirements-prod.txt    # Runtime + pinned gunicorn for Docker
  requirements-dev.txt     # Runtime + pinned pytest for tests
  CHAT_API.md              # Chat API, gate & study mode contract details
  retrieval/               # Chunker, embedder, FAISS store, lexical BM25+, search, eval
  tests/                   # Offline pytest suite + synthetic eval fixtures
frontend/
  public/                  # Cloudflare Pages _redirects (SPA fallback) & _headers
  src/
    api.js                 # Axios client, 401 handler, readiness & PDF validation helpers
    App.jsx                # Auth-gated routing, theme state, scoped recent questions
    index.css              # Dark Archive + Light Paper tokens & component styles
    components/            # Sidebar, Topbar, PageHeader, MarkdownAnswer, StatusBadge, Skeleton, EmptyState
    pages/                 # LoginPage, Dashboard, LibraryPage, ChatPage, RecommendPage, AccountPage
    utils/                 # Pure citation & recommendation-scoping helpers
  tests/                   # Node built-in frontend unit tests
```

## Prerequisites
- Python `3.12`
- Node.js `18+` (CI uses `22`) and `npm`
- Google Cloud OAuth 2.0 Web Application Client ID (local origins: `http://localhost:5173`, `http://127.0.0.1:5173`)
- Google AI Studio Gemini API key (required for live chat; offline tests do not need it)

## Environment Variables
Copy the blank templates before running locally (`backend/.env.example` → `backend/.env`, `frontend/.env.example` → `frontend/.env`). Never commit real `.env` files, databases, or `DATA_DIR`.

### Backend (`backend/.env`, matches `backend/config.py`)
| Variable | Purpose | Default / Requirement |
|---|---|---|
| `JWT_SECRET` | Secret signing key for app JWTs | **Required** (≥ 32 chars) |
| `GOOGLE_CLIENT_ID` | Expected OAuth audience for Google ID tokens | **Required** (matches `VITE_GOOGLE_CLIENT_ID`) |
| `GEMINI_API_KEY` | Gemini API key (server-side only) | Required for live chat |
| `GEMINI_MODEL` | Gemini model ID | `gemini-3.5-flash-lite` |
| `GEMINI_TIMEOUT_SECONDS` | Provider request timeout | `25.0` (`(0, 120]`) |
| `DATA_DIR` | Storage path for `users.db`, `uploads/`, `indexes/` | `backend/data` (Docker: `/data`) |
| `CORS_ORIGINS` | Comma-separated explicit allowed origins (no `*`) | `http://localhost:5173,http://127.0.0.1:5173` |
| `JWT_ACCESS_TOKEN_EXPIRES_SECONDS` | App JWT lifetime | `3600` |
| `HOST` / `PORT` / `FLASK_DEBUG` | Bind address, port, debug mode | `127.0.0.1` / `5000` / `false` |
| `TRUST_PROXY_COUNT` | Trusted proxy hops for `ProxyFix` | `0` (Docker behind Caddy: `1`) |
| `RETRIEVAL_SIMILARITY_THRESHOLD` | Dense cosine threshold | `0.35` (`[0, 1]`) |
| `RETRIEVAL_LEXICAL_MIN_BM25` | Direct BM25+ lexical threshold | `1.5` |
| `RETRIEVAL_LEXICAL_MIN_COVERAGE` | Direct query-term coverage floor | `0.5` |
| `RETRIEVAL_RRF_K` / `RETRIEVAL_DENSE_WEIGHT` / `RETRIEVAL_LEXICAL_WEIGHT` | Weighted RRF parameters | `60` / `0.5` / `0.5` |
| `CHAT_TOP_K_DEFAULT` / `CHAT_TOP_K_MAX` | Retrieved chunks default / max | `5` / `8` |
| `CHAT_MAX_QUESTION_CHARS` | Max question length | `1000` |
| `CHAT_MAX_EXCERPT_CHARS` / `CHAT_MAX_CONTEXT_CHARS` | Per-chunk / factual-QA context caps | `900` / `4500` |
| `CHAT_MAX_OUTPUT_TOKENS` | Factual-QA output token cap | `512` |
| `CHAT_STUDY_MAX_CONTEXT_CHARS` / `CHAT_STUDY_MAX_OUTPUT_TOKENS` | Study-mode context / output caps | `14000` / `1400` |
| `CHAT_HISTORY_CONTEXT_MESSAGES` | Prior messages sent for follow-ups | `6` |
| `CHAT_HISTORY_MAX_PAGE_SIZE` / `CHAT_MAX_MESSAGES_PER_CONVERSATION` | History pagination / cap | `100` / `200` |
| `YOUTUBE_API_KEY`, `TAVILY_API_KEY` | Optional recommendation keys (server-side only; blank = `not_configured`) | Blank |
| `RECOMMEND_MAX_RESULTS_PER_PROVIDER` | Per-provider result cap (`1..10`) | `5` |
| `RECOMMEND_CACHE_TTL_SECONDS` / `RECOMMEND_CACHE_MAX_ENTRIES` | In-memory cache TTL / max entries | `600` / `128` |
| `RECOMMEND_RATE_LIMIT_REQUESTS` / `RECOMMEND_RATE_LIMIT_WINDOW_SECONDS` | Per-user sliding-window limit | `20` / `60` |
| `RECOMMEND_PROVIDER_TIMEOUT_SECONDS` | Provider read timeout (`(0, 30]`) | `8.0` |

### Frontend (`frontend/.env`, public values only)
| Variable | Purpose | Default |
|---|---|---|
| `VITE_GOOGLE_CLIENT_ID` | Public GIS Web Client ID | **Required** (matches `GOOGLE_CLIENT_ID`) |
| `VITE_API_BASE_URL` | Backend HTTPS origin (no trailing slash) | `http://127.0.0.1:5000` |

## API Summary
- `GET /health` — Unauthenticated, secret-free health check (`{"status": "ok"}`, checks SQLite `SELECT 1`).
- `POST /auth/google` — Verify Google ID token and issue app JWT.
- `GET /me` — Authenticated user profile.
- `POST /documents` / `GET /documents` / `GET /documents/<id>` / `DELETE /documents/<id>` — Owner-scoped document lifecycle (cascade-deletes pages, chunks, FAISS index, and chat history).
- `GET /documents/<id>/download` — Authenticated, owner-scoped original PDF download (`nosniff`, `no-store`).
- `POST /documents/<id>/chat` — Study-aware, citation-grounded single-document chat (supports optional `client_request_id`). See [backend/CHAT_API.md](backend/CHAT_API.md).
- `GET /documents/<id>/chat/history` / `DELETE /documents/<id>/chat/history` — Paginated restore and Clear Chat.
- `POST /recommend` — Privacy-safe YouTube + Tavily study recommendations.
- `POST /upload_pdf`, `POST /ask` — Deprecated (`410 Gone`).

## Local Setup & Run (Windows PowerShell)
```powershell
# 1. Backend
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
Copy-Item .env.example .env   # fill in local values (never commit)
.\.venv\Scripts\python.exe app.py

# 2. Frontend (separate terminal)
cd frontend
npm install
Copy-Item .env.example .env   # set VITE_GOOGLE_CLIENT_ID matching GOOGLE_CLIENT_ID
npm run dev
```

## Tests & Build
```powershell
# Backend offline pytest suite
backend\.venv\Scripts\python.exe -m pytest backend\tests -m "not live_model and not live_gemini" -v

# Optional live tests (require local model cache / GEMINI_API_KEY)
backend\.venv\Scripts\python.exe -m pytest backend\tests -m live_model -v
backend\.venv\Scripts\python.exe -m pytest backend\tests -m live_gemini -v

# Frontend unit tests & production build
node --test frontend\tests\phase_b_utils.test.mjs
npm --prefix frontend run build
```

## Deployment
See [DEPLOYMENT.md](DEPLOYMENT.md) for the complete Oracle Always Free ARM64 + Docker Compose + Caddy + DuckDNS + Cloudflare Pages deployment, backup/restore, and rollback guide.

## Author
Raghav Chandak
