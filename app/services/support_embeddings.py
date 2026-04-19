"""Local sentence-transformer embeddings for support RAG."""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from typing import Sequence

import numpy as np

from app.core.config import get_settings

logger = logging.getLogger(__name__)


@lru_cache
def _model():
    from sentence_transformers import SentenceTransformer

    name = get_settings().EMBEDDING_MODEL
    logger.info("Loading embedding model: %s", name)
    return SentenceTransformer(name)


def embed_texts(texts: Sequence[str]) -> np.ndarray:
    model = _model()
    vectors = model.encode(list(texts), convert_to_numpy=True, show_progress_bar=False)
    return np.asarray(vectors, dtype=np.float32)


def embed_query(text: str) -> np.ndarray:
    return embed_texts([text])[0]


def vector_to_json(v: np.ndarray) -> str:
    return json.dumps(v.astype(float).tolist())


def json_to_vector(s: str) -> np.ndarray:
    return np.asarray(json.loads(s), dtype=np.float32)


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom == 0.0:
        return 0.0
    return float(np.dot(a, b) / denom)
