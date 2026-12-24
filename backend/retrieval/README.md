# Phase 3 — Retrieval Foundation Architecture & Evaluation

This document describes the Phase 3 retrieval modules implemented under `backend/retrieval/` (no LangChain, no pickle, no answer generation yet).

## Modules
- `backend/retrieval/chunker.py` — Deterministic, page-preserving **character-based** chunker (`unit="characters"`). Never crosses physical PDF page boundaries; empty pages produce zero chunks; prefers heading/paragraph breaks with word/sentence fallback; computes stable SHA-256 `chunk_id`s (`chk_<24-hex>`) and 0-indexed half-open offsets `[char_start, char_end)` matching original page text.
- `backend/retrieval/embedder.py` — Common `BaseEmbedder` adapter (`embed_documents`, `embed_query`, `model_name`, `model_revision`, `dimension`, `normalize`). Includes lazy-loaded `SentenceTransformerEmbedder` (`all-MiniLM-L6-v2` default, 384-dim, L2-normalized) and offline `FakeDeterministicEmbedder` for fast tests.
- `backend/retrieval/index_store.py` — Safe per-document FAISS `IndexFlatIP` persistence with atomic temp-file writes, SHA-256 checksums, and JSON `manifest.json`. **Zero pickle/joblib deserialization.** Raises typed `IndexRebuildRequiredError` on any missing/corrupt/mismatched file, owner, doc, model, revision, dimension, schema, metric, checksum, or chunk count.
- `backend/retrieval/service.py` — Indexing lifecycle (`index_document_for_owner`, `backfill_owner_documents`). Keeps the PDF and `document_pages` usable if indexing fails (`documents.status='ready'`, `index_status='failed'`).
- `backend/retrieval/search.py` — Internal owner-scoped `search(owner_google_sub, document_id, query, k, ...)` function (no HTTP chat route). Verifies ownership before touching any index or chunk rows; deterministic tie-breaking.
- `backend/retrieval/evaluation.py` — Reproducible evaluation harness computing page-deduplicated `Hit@5` and `Recall@5`, tokenizer truncation rate, embedding time, and similarity-score distributions.

## Storage & Schema
- **SQLite `chunks` table:** `chunk_id` (PK), `document_id` (FK → `documents.id ON DELETE CASCADE`), `filename`, `page_number` (1-indexed), `chunk_index`, `vector_position` (`UNIQUE (document_id, vector_position)`), `text`, `char_start`, `char_end`, `chunker_config_version`.
- **Additive columns on `documents`:** `index_status` (`pending | indexing | ready | failed`), `index_error_code`, `index_error_message`, `chunk_count`, `indexed_at`, `embedding_model_name`, `embedding_model_revision`, `chunker_config_version`.
- **Filesystem index layout (under `DATA_DIR`, ignored by Git):**
  ```text
  DATA_DIR/indexes/<sha256(google_sub)>/<document-uuid>/
    index.faiss
    manifest.json
  ```

## Manifest Schema (`schema_version = "1.0"`)
`schema_version`, `document_id`, `opaque_owner_id`, `embedding_model_name`, `embedding_model_revision`, `vector_dimension`, `index_type` (`IndexFlatIP`), `metric` (`inner_product_cosine`), `normalized` (`true`), `chunker_config_version`, `chunk_count`, `document_sha256`, `created_at`, `index_sha256`.

## Experiment Summary
- **Corpus:** 4 original synthetic PDFs (25 pages incl. 2 empty pages) in `backend/tests/fixtures/retrieval_eval/`.
- **Questions:** 26 total (20 answerable, 6 unanswerable) in `questions.json`.
- **Candidate A (`sentence-transformers/all-MiniLM-L6-v2`):** Evaluated across 4 character-based configs (`500/50`, `500/100`, `900/100`, `900/180`). Full raw results saved in `backend/tests/fixtures/retrieval_eval/eval_results.json`.
- **Candidate B (Gemini embedding API):** **PENDING — `GEMINI_API_KEY` not configured.** Provisional selection is `all-MiniLM-L6-v2` with `900` chars / `100` overlap (`Hit@5 = 1.000`, `Recall@5 = 1.000`, `0%` truncation on eval corpus, lowest wrong-chunk mean `0.2869`).
- **Provisional abstention threshold:** `0.35 – 0.40` (max unanswerable top-1 was `0.2832` vs min answerable top-1 `0.5293`). Must be recalibrated on real-world user PDFs before production use.

## Running Tests & Evaluation
```powershell
# Default fast offline suite (skips live model/Gemini markers)
backend\.venv\Scripts\python.exe -m pytest backend\tests -m "not live_model and not live_gemini" -v

# Optional live local sentence-transformers test
backend\.venv\Scripts\python.exe -m pytest backend\tests -m live_model -v

# Optional live Gemini test (currently skipped until GEMINI_API_KEY is configured)
backend\.venv\Scripts\python.exe -m pytest backend\tests -m live_gemini -v
```
