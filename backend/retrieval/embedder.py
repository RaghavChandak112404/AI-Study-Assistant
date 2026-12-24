from abc import ABC, abstractmethod
import hashlib
from typing import Sequence

import numpy as np

DEFAULT_EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"


class EmbedderError(ValueError):
    """Raised when embedding inputs or produced vectors are invalid."""


def normalize_vectors(vectors: np.ndarray, expected_dim: int | None = None) -> np.ndarray:
    """Validate finiteness, shape, dimension, and L2-normalize to float32."""
    arr = np.asarray(vectors, dtype=np.float32)
    if arr.ndim != 2:
        raise EmbedderError(f"Expected 2D embedding matrix, got shape {arr.shape}.")
    if arr.shape[0] == 0:
        raise EmbedderError("Embedding matrix must contain at least one vector.")
    if expected_dim is not None and arr.shape[1] != expected_dim:
        raise EmbedderError(
            f"Embedding dimension mismatch: expected {expected_dim}, got {arr.shape[1]}."
        )
    if not np.all(np.isfinite(arr)):
        raise EmbedderError("Embedding vectors contain non-finite values (NaN/Inf).")

    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    if np.any(norms == 0.0):
        raise EmbedderError("Embedding vector has zero norm and cannot be L2-normalized.")
    return (arr / norms).astype(np.float32, copy=False)


class BaseEmbedder(ABC):
    """Thin embedding adapter interface supporting local, API, and fake offline embedders."""

    model_name: str
    model_revision: str | None
    dimension: int
    normalize: bool = True

    @abstractmethod
    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        """Embed a non-empty sequence of document chunks and return float32 matrix (N, D)."""

    @abstractmethod
    def embed_query(self, text: str) -> np.ndarray:
        """Embed a single non-empty query and return float32 vector (D,)."""

    def metadata(self) -> dict[str, object]:
        return {
            "model_name": self.model_name,
            "model_revision": self.model_revision,
            "dimension": int(self.dimension),
            "normalize": bool(self.normalize),
        }


def _validate_texts(texts: Sequence[str]) -> list[str]:
    if not isinstance(texts, (list, tuple)) or len(texts) == 0:
        raise EmbedderError("texts must be a non-empty sequence of strings.")
    cleaned: list[str] = []
    for item in texts:
        if not isinstance(item, str) or not item.strip():
            raise EmbedderError("Each text to embed must be a non-empty string.")
        cleaned.append(item)
    return cleaned


def _validate_query(text: str) -> str:
    if not isinstance(text, str) or not text.strip():
        raise EmbedderError("Query text must be a non-empty string.")
    return text.strip()


class SentenceTransformerEmbedder(BaseEmbedder):
    """Local sentence-transformers adapter (lazy-loaded so offline tests stay fast)."""

    def __init__(
        self,
        model_name: str = DEFAULT_EMBEDDING_MODEL,
        batch_size: int = 32,
        device: str = "cpu",
    ) -> None:
        self.model_name = model_name
        self.batch_size = batch_size
        self.device = device
        self.normalize = True
        self._model = None
        self.model_revision: str | None = None
        self.dimension: int = 0

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        from sentence_transformers import SentenceTransformer  # lazy import

        model = SentenceTransformer(self.model_name, device=self.device)
        dim_fn = getattr(model, "get_embedding_dimension", None) or model.get_sentence_embedding_dimension
        dim = dim_fn()
        if not isinstance(dim, int) or dim <= 0:
            raise EmbedderError("Loaded embedding model reported an invalid dimension.")
        self._model = model
        self.dimension = dim
        self.model_revision = _detect_model_revision(self.model_name, model)

    def get_tokenizer(self):
        self._ensure_loaded()
        return self._model.tokenizer

    def get_max_seq_length(self) -> int:
        self._ensure_loaded()
        return int(self._model.max_seq_length)

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        cleaned = _validate_texts(texts)
        self._ensure_loaded()
        raw = self._model.encode(
            cleaned,
            batch_size=self.batch_size,
            show_progress_bar=False,
            convert_to_numpy=True,
            normalize_embeddings=False,
        )
        return normalize_vectors(raw, expected_dim=self.dimension)

    def embed_query(self, text: str) -> np.ndarray:
        query = _validate_query(text)
        self._ensure_loaded()
        raw = self._model.encode(
            [query],
            batch_size=1,
            show_progress_bar=False,
            convert_to_numpy=True,
            normalize_embeddings=False,
        )
        return normalize_vectors(raw, expected_dim=self.dimension)[0]


def _detect_model_revision(model_name: str, model) -> str | None:
    """Best-effort extraction of local HuggingFace snapshot commit SHA."""
    import os
    from pathlib import Path

    try:
        first_mod = model._first_module()
        cfg = getattr(first_mod, "auto_model", None)
        cfg_obj = getattr(cfg, "config", None)
        name_or_path = getattr(cfg_obj, "_name_or_path", None)
        if isinstance(name_or_path, str):
            parts = name_or_path.replace("\\", "/").split("/")
            if "snapshots" in parts:
                idx = parts.index("snapshots")
                if idx + 1 < len(parts) and len(parts[idx + 1]) >= 7:
                    return parts[idx + 1]
    except Exception:
        pass

    try:
        hf_repo_dir = "models--" + model_name.replace("/", "--")
        hf_home = Path(os.getenv("HF_HOME", Path.home() / ".cache" / "huggingface"))
        ref_file = hf_home / "hub" / hf_repo_dir / "refs" / "main"
        if ref_file.is_file():
            sha = ref_file.read_text(encoding="utf-8").strip()
            if len(sha) >= 7:
                return sha
    except Exception:
        pass
    return None


class FakeDeterministicEmbedder(BaseEmbedder):
    """Offline deterministic bag-of-tokens embedder for fast unit and integration tests."""

    def __init__(
        self,
        model_name: str = "fake/deterministic-bow-v1",
        model_revision: str = "test-rev-1",
        dimension: int = 32,
    ) -> None:
        if dimension <= 0:
            raise EmbedderError("dimension must be positive.")
        self.model_name = model_name
        self.model_revision = model_revision
        self.dimension = dimension
        self.normalize = True
        self.document_calls = 0
        self.query_calls = 0

    def _encode_one(self, text: str) -> np.ndarray:
        vec = np.zeros(self.dimension, dtype=np.float32)
        tokens = [t.strip(".,!?;:()[]{}\"'").lower() for t in text.split()]
        tokens = [t for t in tokens if t]
        if not tokens:
            raise EmbedderError("Cannot embed text containing no tokens.")
        for tok in tokens:
            digest = hashlib.sha256(tok.encode("utf-8")).digest()
            slot = int.from_bytes(digest[:4], "big") % self.dimension
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[slot] += sign
        if float(np.linalg.norm(vec)) == 0.0:
            # Handle exact sign cancellation deterministically.
            vec[0] = 1.0
        return vec

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        cleaned = _validate_texts(texts)
        self.document_calls += 1
        mat = np.vstack([self._encode_one(t) for t in cleaned])
        return normalize_vectors(mat, expected_dim=self.dimension)

    def embed_query(self, text: str) -> np.ndarray:
        query = _validate_query(text)
        self.query_calls += 1
        vec = self._encode_one(query).reshape(1, -1)
        return normalize_vectors(vec, expected_dim=self.dimension)[0]
