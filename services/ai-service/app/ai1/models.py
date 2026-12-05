"""Embedding and reranking models, loaded once in the background and pinned to a resolved revision.

The embedding model's identity (name + resolved Hugging Face commit) is stored with every index generation,
and dense retrieval only compares query vectors with chunks embedded by the same model and revision.
Tests inject deterministic doubles through `ModelHub.ready_with`; real mode never uses them.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Protocol, Sequence

import numpy as np

log = logging.getLogger("ai1.models")
EMBEDDING_DIM = 384  # fixed by migration 0001 (chunks.embedding vector(384))
# Only the files the PyTorch/sentence-transformers path needs; skips ONNX/OpenVINO copies in the repositories.
MODEL_FILES = ["*.json", "*.txt", "*.model", "model.safetensors", "1_Pooling/*", "tokenizer*", "sentencepiece*"]


class Embedder(Protocol):
    name: str
    version: str
    dim: int
    max_tokens: int

    def count_tokens(self, texts: Sequence[str]) -> list[int]: ...
    def embed_passages(self, texts: Sequence[str]) -> np.ndarray: ...
    def embed_queries(self, texts: Sequence[str]) -> np.ndarray: ...


class Reranker(Protocol):
    name: str

    def score(self, query: str, passages: Sequence[str]) -> list[float]: ...


def _snapshot(model_id: str, revision: str) -> Path:
    from huggingface_hub import snapshot_download

    return Path(snapshot_download(model_id, revision=revision, allow_patterns=MODEL_FILES))


class SentenceTransformerEmbedder:
    """E5-style bi-encoder: 'query: ' / 'passage: ' prefixes, L2-normalized vectors."""

    def __init__(self, model_id: str, revision: str, device: str) -> None:
        from sentence_transformers import SentenceTransformer

        path = _snapshot(model_id, revision)
        self.name = model_id
        self.version = path.name  # the resolved commit hash, not a moving branch name
        self._model = SentenceTransformer(str(path), device=device)
        self._model.max_seq_length = min(512, int(self._model.max_seq_length or 512))
        dim_of = getattr(self._model, "get_embedding_dimension", None) or self._model.get_sentence_embedding_dimension
        self.dim = int(dim_of())
        if self.dim != EMBEDDING_DIM:
            raise RuntimeError(f"embedding model must produce {EMBEDDING_DIM} dimensions, got {self.dim}")
        self._tokenizer = self._model.tokenizer
        self._e5 = "e5" in model_id.lower()
        # Room for the prefix and the special tokens inside the model's sequence limit.
        self.max_tokens = self._model.max_seq_length - 8
        self._lock = threading.Lock()

    def count_tokens(self, texts: Sequence[str]) -> list[int]:
        if not texts:
            return []
        encoded = self._tokenizer(list(texts), add_special_tokens=False)["input_ids"]
        return [len(ids) for ids in encoded]

    def _encode(self, texts: Sequence[str], prefix: str) -> np.ndarray:
        with self._lock:
            vectors = self._model.encode([prefix + t for t in texts], batch_size=32, normalize_embeddings=True,
                                         convert_to_numpy=True, show_progress_bar=False)
        return np.asarray(vectors, dtype=np.float32)

    def embed_passages(self, texts: Sequence[str]) -> np.ndarray:
        return self._encode(texts, "passage: " if self._e5 else "")

    def embed_queries(self, texts: Sequence[str]) -> np.ndarray:
        return self._encode(texts, "query: " if self._e5 else "")


class CrossEncoderReranker:
    def __init__(self, model_id: str, revision: str, device: str) -> None:
        from sentence_transformers import CrossEncoder

        path = _snapshot(model_id, revision)
        self.name = f"{model_id}@{path.name[:12]}"
        self._model = CrossEncoder(str(path), device=device, max_length=512)
        self._lock = threading.Lock()

    def score(self, query: str, passages: Sequence[str]) -> list[float]:
        if not passages:
            return []
        with self._lock:
            scores = self._model.predict([(query, p) for p in passages], batch_size=32, show_progress_bar=False)
        return [float(s) for s in np.asarray(scores, dtype=np.float64).reshape(-1)]


class ModelUnavailable(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code  # warming_up | model_unavailable


class ModelHub:
    """Loads both models once, off the request path. Capability probes report readiness without loading."""

    def __init__(self) -> None:
        self._state = "idle"
        self._embedder: Embedder | None = None
        self._reranker: Reranker | None = None
        self._lock = threading.Lock()

    @property
    def state(self) -> str:
        return self._state

    def ready_with(self, embedder: Embedder, reranker: Reranker) -> None:
        """Install already-built models (tests and offline evaluation)."""
        with self._lock:
            self._embedder, self._reranker, self._state = embedder, reranker, "ready"

    def start(self, settings) -> None:
        with self._lock:
            if self._state != "idle":
                return
            self._state = "loading"
        threading.Thread(target=self._load, args=(settings,), name="ai1-model-loader", daemon=True).start()

    def _load(self, settings) -> None:
        try:
            embedder = SentenceTransformerEmbedder(settings.embedding_model, settings.embedding_revision, settings.device)
            reranker = CrossEncoderReranker(settings.reranker_model, settings.reranker_revision, settings.device)
            embedder.embed_queries(["warm-up"])
            reranker.score("warm-up", ["warm-up"])
        except Exception as exc:  # noqa: BLE001 - any loader failure leaves the profiles unavailable
            log.error("ai1 model loading failed: %s", type(exc).__name__)
            with self._lock:
                self._state = "failed"
            return
        log.info("ai1 models ready: embedding %s@%s, reranker %s", embedder.name, embedder.version, reranker.name)
        with self._lock:
            self._embedder, self._reranker, self._state = embedder, reranker, "ready"

    def get(self) -> tuple[Embedder, Reranker]:
        if self._state == "ready" and self._embedder is not None and self._reranker is not None:
            return self._embedder, self._reranker
        raise ModelUnavailable("model_unavailable" if self._state == "failed" else "warming_up")
