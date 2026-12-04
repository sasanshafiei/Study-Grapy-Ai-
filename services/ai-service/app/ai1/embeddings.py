from functools import lru_cache

import numpy as np
from sentence_transformers import CrossEncoder, SentenceTransformer

from .config import settings


@lru_cache
def _embedder() -> SentenceTransformer:
    return SentenceTransformer(settings.embed_model)


@lru_cache
def _reranker() -> CrossEncoder:
    return CrossEncoder(settings.rerank_model)


def embed_passages(texts: list[str]) -> np.ndarray:
    return _embedder().encode([f"passage: {t}" for t in texts], normalize_embeddings=True, batch_size=32)


def embed_query(q: str) -> np.ndarray:
    return _embedder().encode(f"query: {q}", normalize_embeddings=True)


def rerank_scores(query: str, texts: list[str]) -> list[float]:
    if not texts:
        return []
    logits = np.asarray(_reranker().predict([(query, t) for t in texts]), dtype=float)
    return (1 / (1 + np.exp(-logits))).tolist()
