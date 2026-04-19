"""ChromaDB HTTP client; falls back to Postgres-stored vectors if unreachable."""

from __future__ import annotations

import logging
import uuid
from typing import Any
from urllib.parse import urlparse

import chromadb
from chromadb.api import ClientAPI
from chromadb.api.models.Collection import Collection

from app.core.config import get_settings

logger = logging.getLogger(__name__)

_client: ClientAPI | None = None
_collection: Collection | None = None


def _parse_host_port(url: str) -> tuple[str, int]:
    raw = url.strip()
    if not raw.startswith(("http://", "https://")):
        raw = "http://" + raw
    parsed = urlparse(raw)
    host = parsed.hostname or "localhost"
    port = parsed.port or 8000
    return host, port


def get_chroma_collection() -> Collection | None:
    global _client, _collection
    if _collection is not None:
        return _collection
    try:
        base = str(get_settings().VECTOR_DB_URL)
        host, port = _parse_host_port(base)
        _client = chromadb.HttpClient(host=host, port=port)
        _collection = _client.get_or_create_collection(
            name=get_settings().CHROMA_COLLECTION,
            metadata={"hnsw:space": "cosine"},
        )
        return _collection
    except Exception as e:
        logger.warning("Chroma unavailable (%s); using DB-only similarity search", e)
        return None


def upsert_chunks(
    chunk_ids: list[uuid.UUID],
    embeddings: list[list[float]],
    documents: list[str],
    metadatas: list[dict[str, Any]],
) -> None:
    coll = get_chroma_collection()
    if coll is None:
        return
    coll.upsert(
        ids=[str(i) for i in chunk_ids],
        embeddings=embeddings,
        documents=documents,
        metadatas=metadatas,
    )


def query_similar(
    query_embedding: list[float],
    top_k: int,
) -> list[tuple[str, float]]:
    coll = get_chroma_collection()
    if coll is None:
        return []
    res = coll.query(
        query_embeddings=[query_embedding],
        n_results=top_k,
        include=["distances"],
    )
    ids = (res.get("ids") or [[]])[0]
    distances = (res.get("distances") or [[]])[0]
    out: list[tuple[str, float]] = []
    for cid, dist in zip(ids, distances, strict=False):
        sim = 1.0 - float(dist) if dist is not None else 0.0
        out.append((str(cid), sim))
    return out


def delete_chunk_ids(chunk_ids: list[uuid.UUID]) -> None:
    coll = get_chroma_collection()
    if coll is None or not chunk_ids:
        return
    coll.delete(ids=[str(i) for i in chunk_ids])
