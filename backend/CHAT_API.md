# Phase 4 — Grounded Chat API & Citations

Single-document, citation-grounded Q&A implemented with the official **`google-genai==3.12.0`** SDK (replacing deprecated `google-generativeai`). The Phase 3 production embedding model (`sentence-transformers/all-MiniLM-L6-v2`, 384-dim, `900 / 100` chars) and existing FAISS indexes are unchanged.

## Endpoint
`POST /documents/{document_id}/chat` (requires `Authorization: Bearer <app_jwt>`)

- Enforces ownership via `google_sub` **before** retrieval or any Gemini call.
- Nonexistent and other-user document IDs return identical `404 document_not_found`.
- Request JSON: `{ "question": "string (1..1000 chars)", "top_k": 5 }` (`top_k` optional integer, default `5`, range `1..8`).
- Response JSON (`200`, wrapped in `{ "success": true, "data": ... }`):
  - `answer`: concise answer citing `[C1]`, `[C2]`, or abstention message.
  - `grounded`: `bool` (only `true` when at least one valid supplied citation marker remains).
  - `abstained`: `bool`.
  - `citations`: server-built array `{ citation_id, chunk_id, document_id, filename, page_number, excerpt, score }`.
  - `retrieval`: `{ chunks_considered, chunks_sent, top_score, similarity_threshold }`.

## Environment Variables (`backend/.env`, names only)
- `GEMINI_API_KEY` — Gemini API key (server-side only; never exposed to frontend or logs).
- `GEMINI_MODEL` — Model ID (default: `gemini-3.5-flash-lite`).
- `GEMINI_TIMEOUT_SECONDS` — Request timeout in seconds (default: `25`, range `(0, 120]`).
- `RETRIEVAL_SIMILARITY_THRESHOLD` — Provisional dense cosine threshold (default: `0.35`, range `[0, 1]`, based on Phase 3 synthetic eval range `0.35–0.40`).
- `RETRIEVAL_LEXICAL_MIN_BM25` — Lexical BM25+ evidence threshold (default: `1.5`, range `[0, 100]`).
- `RETRIEVAL_LEXICAL_MIN_COVERAGE` — Minimum fraction of unique non-stopword query terms matched (default: `0.5`, range `[0, 1]`).
- `RETRIEVAL_RRF_K` (`60`), `RETRIEVAL_DENSE_WEIGHT` (`0.5`), `RETRIEVAL_LEXICAL_WEIGHT` (`0.5`) — Weighted Reciprocal Rank Fusion ranking parameters.
- `CHAT_TOP_K_DEFAULT` (`5`), `CHAT_TOP_K_MAX` (`8`), `CHAT_MAX_QUESTION_CHARS` (`1000`), `CHAT_MAX_EXCERPT_CHARS` (`900`), `CHAT_MAX_CONTEXT_CHARS` (`4500`), `CHAT_MAX_OUTPUT_TOKENS` (`512`).

## Hybrid Retrieval & Calibrated Evidence Gate (Phases 4.1–4.3)
- Operates strictly over the selected owned document's persisted `chunks` and existing FAISS `IndexFlatIP` (`all-MiniLM-L6-v2`) — **no reindexing, no embedding regeneration, no schema change, no new dependencies**.
- **Split direct-vs-synonym BM25+ (Phase 4.3):** Lowercasing, possessive `'s` stripping, tech-token preservation (`C++`, `C#`, `Node.js`, `Next.js`), conservative stopword removal, and narrow suffix matching (`0.85`). **Direct evidence** (`direct_bm25_score`, `direct_coverage`, `direct_dfs`) is computed strictly from exact + morphological matches — synonym matches **never** pollute direct IDF or direct coverage. **Synonym expansion** uses tight, domain-general groups (`0.50` weight, capped at 1 occurrence per term) tracked separately in `synonym_bm25_score` and `expanded_coverage`.
- **Ranking:** Weighted RRF (`w_d / (60 + rank_dense) + I[rank_bm25 > 0] * w_l / (60 + rank_bm25)`), ranking direct-matching chunks strictly ahead of synonym-only matches in lexical order. Tie-breaking: `(-rrf_score, -dense_score, -direct_bm25_score, page_number, chunk_index, chunk_id)`.
- **Calibrated abstention gate (Phases 4.3 / 5.5.3; never compares RRF to dense thresholds):** A chunk passes if any clause holds:
  1. Strong dense: `dense_score >= RETRIEVAL_SIMILARITY_THRESHOLD` (`0.35`).
  2. Strong direct lexical: `direct_bm25_score >= RETRIEVAL_LEXICAL_MIN_BM25` (`1.5`) **AND** `direct_coverage >= RETRIEVAL_LEXICAL_MIN_COVERAGE` (`0.5`).
  3. Complete direct match (size-invariant IDF ceiling `log((N - 0.5) / 1.5 + 1.0)`): `direct_coverage >= 0.999` **AND** `norm_direct_bm25 >= 0.70`.
  4. Corroborated full-direct match (handles skills appearing in multiple sections where `df` lowers IDF, while still rejecting 100%-ubiquitous words): `direct_coverage >= 0.999` **AND** `direct_bm25_score > 0` **AND** `norm_direct_bm25 >= 0.20` **AND** `dense_score >= 0.22`.
  5. Corroborated dual-signal: (`direct_coverage >= 0.5` **AND** `norm_direct_bm25 >= 0.70` **AND** `dense_score >= 0.15`) **OR** (`expanded_coverage >= 0.999` **AND** `norm_synonym_bm25 >= 0.18` **AND** `dense_score >= 0.18`).
  Direct/dense passing chunks are ordered ahead of synonym-corroborated chunks so the strongest direct source receives `[C1]`. If zero chunks pass, Gemini is **not** called.
- **Phase 5.5.3 false-abstention diagnostic (root cause: retrieval/gate):** On the local 1-page, 7-chunk resume where `Python` appeared in 3 chunks (`c0, c1, c4`), `"does he has knowledge about python"` tokenized to `['knowledge', 'python']` (`dir_c=0.50`, `norm_direct_bm25=0.453–0.541`, `dense=0.226–0.322`) and failed pre-Gemini before reaching Gemini (`SENT=[]`). Fixed generally via skill-presence framing normalization (preserving depth/years/expert terms and `.NET`/`C++`/`C#`/`Node.js`), `corrob_full_direct+dense`, and narrow listed-skill prompt guidance (Rule 7).
- **Bounded context pickup (Phase 4.2):** When a passing chunk begins mid-sentence (lowercase start) or ends with a standalone heading, at most one adjacent same-document, same-page chunk is attached within `CHAT_MAX_CONTEXT_CHARS` as its own separate `<source id="C...">` citation ID.
- Public `retrieval` metadata stays clean (`mode: "hybrid"`, `chunks_considered`, `chunks_sent`, `top_score`, `similarity_threshold`) without exposing raw BM25 internals.

## Prompting, Citation Validation & Abstention
- System instruction is passed separately via `GenerateContentConfig(system_instruction=...)`; retrieved chunks are wrapped in `<source id="C1">...</source>` blocks with closing-tag escaping and treated as untrusted data.
- Prompt rules explicitly instruct Gemini to match acronyms, proper nouns, headings, and terms **case-insensitively** (e.g., `'Apex'`/`'apex'` → `'APEX'`) and treat bare single-term/acronym/topic queries as requests to summarize what the excerpts state about that item.
- Pre-Gemini abstention: if no retrieved chunk meets `RETRIEVAL_SIMILARITY_THRESHOLD`, Gemini is **not** called (`grounded=false`, `abstained=true`, `citations=[]`).
- Citation IDs (`C1`, `C2`, ...) are assigned exclusively by the server to chunks that pass threshold and fit inside `CHAT_MAX_CONTEXT_CHARS`.
- Post-generation validation strips unknown/invented citation markers; if no valid citation remains (or model returns `ABSTAIN`), the API returns abstention with `citations=[]`.
- Metadata (`filename`, `page_number`, `excerpt`, `score`, `chunk_id`, `document_id`) always comes from server-side records, never model output.

## Error Codes
| Code | HTTP | Cause |
|---|---|---|
| `INVALID_REQUEST` / `INVALID_QUESTION` / `INVALID_TOP_K` | `400` | Invalid JSON body, question, or `top_k` |
| `MISSING_TOKEN` / `INVALID_TOKEN` / `TOKEN_EXPIRED` | `401` | Missing/invalid/expired app JWT |
| `document_not_found` | `404` | Nonexistent or unowned document |
| `INDEX_UNAVAILABLE` | `409` / `503` | Missing/failed/outdated index or indexer disabled |
| `GEMINI_RATE_LIMITED` | `429` | Provider rate limit |
| `GEMINI_NOT_CONFIGURED` | `503` | Missing `GEMINI_API_KEY` |
| `GEMINI_PROVIDER_ERROR` / `GEMINI_EMPTY_RESPONSE` / `GEMINI_INVALID_RESPONSE` | `502` | Provider/empty/malformed response |
| `GEMINI_TIMEOUT` | `504` | Request exceeded `GEMINI_TIMEOUT_SECONDS` |

Provider calls use `HttpRetryOptions(attempts=1)` (no hidden retries) and never log keys, prompts, excerpts, or raw provider payloads.

## Backend Phase — Study Intelligence & Persistent Chat
- **Intent/mode layer (`backend/study_modes.py`):** Deterministic classification before retrieval gating supporting `summary`, `notes`, `quiz`, `flashcards`, `comparison`, `synthesis`, `example`, `explanation` (`simple` / `deep` / `step_by_step`), contextual `followup`, and default strict `factual_qa`.
- **Broad coverage:** `summary`, `notes`, `quiz`, `flashcards`, and `synthesis` sample evenly across physical pages within `CHAT_STUDY_MAX_CONTEXT_CHARS` (`14000`) and return `coverage` metadata (`complete`, `pages_covered`, `pages_total`, `chunks_sent`, `chunks_total`, `truncated`, `disclosure`).
- **General explanation separation:** Educational `explanation`/`example`/`comparison` requests (when `document_only=False`) separate `### From your document` (cited) from `### Additional explanation` (no citations). Explicit document-only requests and `factual_qa` preserve strict abstention.
- **Persistence & idempotency:** Conversations/messages persist per `(owner_google_sub, document_id)` in `chat_conversations` / `chat_messages` (cascade-deleted on PDF deletion). Optional `client_request_id` replays completed responses without extra Gemini calls. Provider failures record `status='error'` and are excluded from follow-up context.
- **History endpoints:** `GET /documents/<document_id>/chat/history?limit=50&before_seq=<int>` and `DELETE /documents/<document_id>/chat/history` (both JWT-protected and owner-scoped).

## Testing
```powershell
# Default offline test suite
backend\.venv\Scripts\python.exe -m pytest backend\tests -m "not live_model and not live_gemini" -v

# Optional live Gemini smoke test (requires GEMINI_API_KEY in backend/.env)
backend\.venv\Scripts\python.exe -m pytest backend\tests\test_chat.py -m live_gemini -v
```
