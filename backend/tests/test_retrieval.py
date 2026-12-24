import io
import json
from pathlib import Path
import sqlite3
import uuid

from flask_jwt_extended import create_access_token
import numpy as np
import pymupdf
import pytest

from db import get_chunks_for_document_and_owner, get_document_by_id_and_owner, upsert_google_user
from document_service import DocumentServiceError, owner_storage_id
from retrieval.chunker import ChunkConfig, ChunkConfigError, chunk_pages
from retrieval.embedder import (
    DEFAULT_EMBEDDING_MODEL,
    EmbedderError,
    FakeDeterministicEmbedder,
    SentenceTransformerEmbedder,
    normalize_vectors,
)
from retrieval.evaluation import evaluate_config, load_eval_dataset
from retrieval.index_store import (
    INDEX_FILENAME,
    MANIFEST_FILENAME,
    IndexRebuildRequiredError,
    index_relative_dir,
    load_document_index,
    save_document_index,
)
from retrieval.search import search
from retrieval.service import backfill_owner_documents, index_document_for_owner


def _make_pdf_bytes(pages: list[str]) -> bytes:
    doc = pymupdf.open()
    try:
        for text in pages:
            page = doc.new_page()
            if text:
                page.insert_textbox(pymupdf.Rect(54, 54, 558, 738), text, fontsize=10.5)
        return doc.tobytes()
    finally:
        doc.close()


def _create_user_and_token(app, sub: str, email: str = "u@example.test") -> str:
    with app.app_context():
        upsert_google_user(google_sub=sub, email=email, name=f"User {sub}")
        return create_access_token(identity=sub)


def _upload_pdf(client, token: str, data: bytes, filename: str = "doc.pdf"):
    return client.post(
        "/documents",
        data={"file": (io.BytesIO(data), filename)},
        content_type="multipart/form-data",
        headers={"Authorization": f"Bearer {token}"},
    )


# ---------- A. Chunker Tests ----------

def test_chunker_determinism_offsets_and_page_boundaries():
    pages = [
        {"page_number": 1, "extracted_text": "1. Introduction\n\nAlpha beta gamma.\n\nDelta epsilon zeta."},
        {"page_number": 2, "extracted_text": "   \n\t  "},
        {"page_number": 3, "extracted_text": "Second content page. " + ("word " * 80)},
    ]
    cfg = ChunkConfig(chunk_size_chars=120, chunk_overlap_chars=25, version="test-v1")

    c1 = chunk_pages("doc-1", "sample.pdf", pages, cfg)
    c2 = chunk_pages("doc-1", "sample.pdf", list(reversed(pages)), cfg)

    assert [c.chunk_id for c in c1] == [c.chunk_id for c in c2]
    assert [c.vector_position for c in c1] == list(range(len(c1)))
    assert all(c.page_number != 2 for c in c1)  # empty page yields zero chunks
    assert all(c.document_id == "doc-1" and c.filename == "sample.pdf" for c in c1)
    assert all(c.chunker_config_version == cfg.config_signature() for c in c1)

    page_map = {p["page_number"]: p["extracted_text"] for p in pages}
    for ch in c1:
        assert page_map[ch.page_number][ch.char_start : ch.char_end] == ch.text
        assert ch.char_start >= 0 and ch.char_end > ch.char_start


def test_chunker_changed_text_or_config_changes_ids():
    pages_a = [{"page_number": 1, "extracted_text": "Alpha beta gamma delta epsilon."}]
    pages_b = [{"page_number": 1, "extracted_text": "Alpha beta gamma delta zeta."}]
    cfg1 = ChunkConfig(chunk_size_chars=100, chunk_overlap_chars=10)
    cfg2 = ChunkConfig(chunk_size_chars=120, chunk_overlap_chars=10)

    id_a1 = chunk_pages("doc-1", "a.pdf", pages_a, cfg1)[0].chunk_id
    id_b1 = chunk_pages("doc-1", "a.pdf", pages_b, cfg1)[0].chunk_id
    id_a2 = chunk_pages("doc-1", "a.pdf", pages_a, cfg2)[0].chunk_id
    assert id_a1 != id_b1
    assert id_a1 != id_a2


@pytest.mark.parametrize(
    "kwargs",
    [
        {"chunk_size_chars": 0, "chunk_overlap_chars": 0},
        {"chunk_size_chars": -10, "chunk_overlap_chars": 0},
        {"chunk_size_chars": 100, "chunk_overlap_chars": -1},
        {"chunk_size_chars": 100, "chunk_overlap_chars": 100},
        {"chunk_size_chars": 100, "chunk_overlap_chars": 150},
        {"unit": "tokens"},
    ],
)
def test_chunker_rejects_invalid_config(kwargs):
    with pytest.raises(ChunkConfigError):
        ChunkConfig(**kwargs)


def test_chunker_long_paragraph_fallback_has_overlap_and_terminates():
    long_text = " ".join(f"token{i}" for i in range(250))
    cfg = ChunkConfig(chunk_size_chars=100, chunk_overlap_chars=20)
    chunks = chunk_pages("doc-long", "long.pdf", [{"page_number": 1, "extracted_text": long_text}], cfg)
    assert len(chunks) > 5
    # Consecutive chunks should overlap in character ranges.
    assert any(chunks[i + 1].char_start < chunks[i].char_end for i in range(len(chunks) - 1))
    for ch in chunks:
        assert long_text[ch.char_start : ch.char_end] == ch.text


# ---------- B. Embedder Tests ----------

def test_fake_embedder_normalization_determinism_and_validation():
    emb = FakeDeterministicEmbedder(dimension=16)
    vecs = emb.embed_documents(["hello world", "neural network gradients"])
    assert vecs.shape == (2, 16)
    assert np.all(np.isfinite(vecs))
    assert np.allclose(np.linalg.norm(vecs, axis=1), 1.0, atol=1e-5)

    q = emb.embed_query("hello world")
    assert q.shape == (16,)
    assert np.isclose(np.linalg.norm(q), 1.0, atol=1e-5)
    assert np.isclose(float(np.dot(vecs[0], q)), 1.0, atol=1e-5)

    with pytest.raises(EmbedderError):
        emb.embed_documents([])
    with pytest.raises(EmbedderError):
        emb.embed_documents(["   "])
    with pytest.raises(EmbedderError):
        emb.embed_query("  ")
    with pytest.raises(EmbedderError):
        normalize_vectors(np.zeros((1, 16), dtype=np.float32), expected_dim=16)
    with pytest.raises(EmbedderError):
        normalize_vectors(np.array([[np.nan, 1.0]], dtype=np.float32), expected_dim=2)
    with pytest.raises(EmbedderError):
        normalize_vectors(np.ones((1, 4), dtype=np.float32), expected_dim=8)


# ---------- C. Safe FAISS Index Store Tests ----------

def test_index_store_save_load_and_tamper_checks(tmp_path: Path):
    data_dir = tmp_path / "data"
    owner = "sub-store-owner"
    doc_id = str(uuid.uuid4())
    emb = FakeDeterministicEmbedder(dimension=8)
    vecs = emb.embed_documents(["alpha one", "beta two"])

    manifest = save_document_index(
        data_dir=data_dir,
        owner_google_sub=owner,
        document_id=doc_id,
        document_sha256="abc123",
        vectors=vecs,
        embedding_model_name=emb.model_name,
        embedding_model_revision=emb.model_revision,
        vector_dimension=8,
        chunker_config_version="char-v1:chars:100:overlap:10",
        chunk_count=2,
    )
    rel = index_relative_dir(owner, doc_id)
    assert owner not in rel
    assert owner_storage_id(owner) in rel

    idx_dir = data_dir / rel
    assert (idx_dir / INDEX_FILENAME).is_file()
    assert (idx_dir / MANIFEST_FILENAME).is_file()
    assert not list(idx_dir.glob("*.pkl"))

    loaded = load_document_index(
        data_dir=data_dir,
        owner_google_sub=owner,
        document_id=doc_id,
        expected_model_name=emb.model_name,
        expected_dimension=8,
        expected_chunk_count=2,
        expected_model_revision=emb.model_revision,
        expected_document_sha256="abc123",
        expected_chunker_config_version="char-v1:chars:100:overlap:10",
    )
    assert loaded.manifest["index_sha256"] == manifest["index_sha256"]
    assert loaded.index.ntotal == 2

    # Wrong owner / doc / model / revision / dim / chunk_count
    with pytest.raises(IndexRebuildRequiredError):
        load_document_index(data_dir, "other-owner", doc_id, emb.model_name, 8, 2)
    with pytest.raises(IndexRebuildRequiredError):
        load_document_index(data_dir, owner, str(uuid.uuid4()), emb.model_name, 8, 2)
    with pytest.raises(IndexRebuildRequiredError):
        load_document_index(data_dir, owner, doc_id, "other-model", 8, 2)
    with pytest.raises(IndexRebuildRequiredError):
        load_document_index(data_dir, owner, doc_id, emb.model_name, 8, 2, expected_model_revision="old-rev")
    with pytest.raises(IndexRebuildRequiredError):
        load_document_index(data_dir, owner, doc_id, emb.model_name, 16, 2)
    with pytest.raises(IndexRebuildRequiredError):
        load_document_index(data_dir, owner, doc_id, emb.model_name, 8, 99)

    # Checksum mismatch / corrupted index file
    idx_file = idx_dir / INDEX_FILENAME
    idx_file.write_bytes(b"corrupted-faiss-bytes")
    with pytest.raises(IndexRebuildRequiredError) as exc_info:
        load_document_index(data_dir, owner, doc_id, emb.model_name, 8, 2)
    assert exc_info.value.reason_code == "checksum_mismatch"

    # Missing index file
    idx_file.unlink()
    with pytest.raises(IndexRebuildRequiredError) as exc_info2:
        load_document_index(data_dir, owner, doc_id, emb.model_name, 8, 2)
    assert exc_info2.value.reason_code == "index_missing"


def test_index_store_rejects_wrong_manifest_schema_and_type(tmp_path: Path):
    data_dir = tmp_path / "data"
    owner = "sub-manifest"
    doc_id = str(uuid.uuid4())
    emb = FakeDeterministicEmbedder(dimension=8)
    vecs = emb.embed_documents(["one"])
    save_document_index(
        data_dir, owner, doc_id, "sha", vecs, emb.model_name, emb.model_revision, 8, "v1", 1
    )
    manifest_path = data_dir / index_relative_dir(owner, doc_id) / MANIFEST_FILENAME
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw["index_type"] = "IndexL2"
    manifest_path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(IndexRebuildRequiredError) as exc_info:
        load_document_index(data_dir, owner, doc_id, emb.model_name, 8, 1)
    assert exc_info.value.reason_code == "index_type_mismatch"

    raw["index_type"] = "IndexFlatIP"
    raw["schema_version"] = "9.9"
    manifest_path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(IndexRebuildRequiredError) as exc_info2:
        load_document_index(data_dir, owner, doc_id, emb.model_name, 8, 1)
    assert exc_info2.value.reason_code == "schema_mismatch"


# ---------- D. Lifecycle & E. Retrieval Tests ----------

def test_upload_indexes_duplicate_skips_and_delete_cleans_all(app, client):
    emb = FakeDeterministicEmbedder(dimension=24)
    cfg = ChunkConfig(chunk_size_chars=200, chunk_overlap_chars=30)
    app.config["EMBEDDER"] = emb
    app.config["CHUNK_CONFIG"] = cfg

    owner = "sub-life"
    token = _create_user_and_token(app, owner, "life@example.test")
    pdf_bytes = _make_pdf_bytes(
        [
            "Precision measures TP over TP plus FP for spam filtering.",
            "",
            "Recall measures TP over TP plus FN for medical screening.",
        ]
    )

    # First upload creates chunks and FAISS index
    r1 = _upload_pdf(client, token, pdf_bytes, "metrics.pdf")
    assert r1.status_code == 201
    doc1 = r1.get_json()["data"]["document"]
    assert doc1["status"] == "ready"
    assert doc1["index_status"] == "ready"
    assert doc1["chunk_count"] >= 2
    assert emb.document_calls == 1
    first_indexed_at = doc1["indexed_at"]

    idx_dir = Path(app.config["DATA_DIR"]) / index_relative_dir(owner, doc1["id"])
    assert (idx_dir / INDEX_FILENAME).is_file()
    assert (idx_dir / MANIFEST_FILENAME).is_file()

    # Duplicate upload MUST NOT call embedder or change indexed_at
    r2 = _upload_pdf(client, token, pdf_bytes, "metrics-copy.pdf")
    assert r2.status_code == 200
    assert r2.get_json()["data"]["duplicate"] is True
    assert emb.document_calls == 1
    assert r2.get_json()["data"]["document"]["indexed_at"] == first_indexed_at

    # Internal retrieval returns expected page ranked first
    with app.app_context():
        hits = search(
            owner_google_sub=owner,
            document_id=doc1["id"],
            query="medical screening recall",
            k=5,
            data_dir=Path(app.config["DATA_DIR"]),
            embedder=emb,
            chunk_config=cfg,
        )
    assert len(hits) >= 1
    assert hits[0]["rank"] == 1
    assert hits[0]["page_number"] == 3
    assert hits[0]["document_id"] == doc1["id"]
    assert hits[0]["filename"] == "metrics.pdf"

    # Edge cases: empty query and k <= 0 return []
    with app.app_context():
        assert search(owner, doc1["id"], "   ", 5, data_dir=Path(app.config["DATA_DIR"]), embedder=emb) == []
        assert search(owner, doc1["id"], "recall", 0, data_dir=Path(app.config["DATA_DIR"]), embedder=emb) == []

    # Delete removes DB row, chunks, PDF, index.faiss, manifest.json, and empty index dir
    d = client.delete(f"/documents/{doc1['id']}", headers={"Authorization": f"Bearer {token}"})
    assert d.status_code == 200
    assert not idx_dir.exists()
    with app.app_context():
        assert get_chunks_for_document_and_owner(doc1["id"], owner) == []


def test_indexing_failure_keeps_pdf_usable_and_retry_succeeds(app, client):
    class FailingEmbedder(FakeDeterministicEmbedder):
        def __init__(self):
            super().__init__(dimension=16)
            self.should_fail = True

        def embed_documents(self, texts):
            if self.should_fail:
                raise RuntimeError("transient embedding failure")
            return super().embed_documents(texts)

    emb = FailingEmbedder()
    cfg = ChunkConfig(chunk_size_chars=200, chunk_overlap_chars=30)
    app.config["EMBEDDER"] = emb
    app.config["CHUNK_CONFIG"] = cfg

    owner = "sub-fail-idx"
    token = _create_user_and_token(app, owner, "failidx@example.test")
    pdf_bytes = _make_pdf_bytes(["Important study text that must survive indexing failure."])

    resp = _upload_pdf(client, token, pdf_bytes, "survive.pdf")
    assert resp.status_code == 201
    data = resp.get_json()["data"]
    doc = data["document"]
    assert doc["status"] == "ready"
    assert doc["index_status"] == "failed"
    assert doc["chunk_count"] == 0
    assert any(w["code"] == "indexing_failed" for w in data["warnings"])

    # Library still lists the document
    listed = client.get("/documents", headers={"Authorization": f"Bearer {token}"})
    assert listed.status_code == 200
    assert len(listed.get_json()["data"]["documents"]) == 1

    # Partial index dir does not exist
    idx_dir = Path(app.config["DATA_DIR"]) / index_relative_dir(owner, doc["id"])
    assert not (idx_dir / INDEX_FILENAME).exists()

    # Retry succeeds once embedder recovers
    emb.should_fail = False
    with app.app_context():
        res = index_document_for_owner(owner, doc["id"], Path(app.config["DATA_DIR"]), emb, cfg)
        assert res["status"] == "indexed"
        refreshed = get_document_by_id_and_owner(doc["id"], owner)
        assert refreshed["index_status"] == "ready"
        assert refreshed["chunk_count"] >= 1


def test_backfill_is_idempotent_and_owner_isolated(app, client):
    owner_a = "sub-bf-a"
    owner_b = "sub-bf-b"
    tok_a = _create_user_and_token(app, owner_a, "a@example.test")
    tok_b = _create_user_and_token(app, owner_b, "b@example.test")

    # Upload with AUTO_INDEX_ON_UPLOAD=False (Phase 2 style pre-existing docs)
    up_a = _upload_pdf(client, tok_a, _make_pdf_bytes(["Owner A networking TCP handshake."]), "a.pdf")
    up_b = _upload_pdf(client, tok_b, _make_pdf_bytes(["Owner B database B-tree index."]), "b.pdf")
    doc_a = up_a.get_json()["data"]["document"]["id"]
    doc_b = up_b.get_json()["data"]["document"]["id"]

    emb = FakeDeterministicEmbedder(dimension=16)
    cfg = ChunkConfig(chunk_size_chars=200, chunk_overlap_chars=30)

    with app.app_context():
        # Backfill only processes owner A
        s1 = backfill_owner_documents(owner_a, Path(app.config["DATA_DIR"]), emb, cfg)
        assert s1["indexed"] == 1 and s1["skipped"] == 0 and s1["failed"] == 0
        assert get_document_by_id_and_owner(doc_b, owner_b)["index_status"] == "pending"

        # Second backfill skips valid index without calling embedder
        prev_calls = emb.document_calls
        s2 = backfill_owner_documents(owner_a, Path(app.config["DATA_DIR"]), emb, cfg)
        assert s2["indexed"] == 0 and s2["skipped"] == 1
        assert emb.document_calls == prev_calls

        # Owner B cannot search or rebuild owner A's document
        with pytest.raises(DocumentServiceError) as exc_search:
            search(owner_b, doc_a, "TCP handshake", 5, data_dir=Path(app.config["DATA_DIR"]), embedder=emb, chunk_config=cfg)
        assert exc_search.value.status_code == 404

        with pytest.raises(DocumentServiceError) as exc_rebuild:
            index_document_for_owner(owner_b, doc_a, Path(app.config["DATA_DIR"]), emb, cfg)
        assert exc_rebuild.value.status_code == 404


def test_offline_evaluation_harness_smoke():
    corpus, questions = load_eval_dataset()
    assert len(corpus) == 4
    assert len(questions) >= 20
    emb = FakeDeterministicEmbedder(dimension=64)
    cfg = ChunkConfig(chunk_size_chars=500, chunk_overlap_chars=80)
    res = evaluate_config(corpus, questions, emb, cfg, k=5)
    assert res["answerable_count"] == 20
    assert res["unanswerable_count"] == 6
    assert 0.0 <= res["hit_at_5"] <= 1.0
    assert 0.0 <= res["recall_at_5"] <= 1.0


@pytest.mark.live_model
def test_live_sentence_transformer_embedding():
    emb = SentenceTransformerEmbedder(model_name=DEFAULT_EMBEDDING_MODEL)
    vec = emb.embed_query("What is precision in classification?")
    assert vec.shape == (384,)
    assert np.all(np.isfinite(vec))
    assert np.isclose(np.linalg.norm(vec), 1.0, atol=1e-5)


@pytest.mark.live_gemini
def test_live_gemini_embedding_pending():
    pytest.skip("PENDING — GEMINI_API_KEY not configured for Phase 3 Gemini embedding arm.")
