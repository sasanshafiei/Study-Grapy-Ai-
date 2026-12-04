import uuid

import numpy as np
from psycopg.types.json import Jsonb

from .chunking import chunk_section
from .config import settings
from .db import get_pool
from .embeddings import embed_passages


def index_document(payload: dict) -> dict:
    doc = payload["document"]
    document_id = doc["id"]
    course_id = doc["course_id"]
    origin = doc["origin"]
    licence = doc.get("licence")
    sections = payload.get("sections", [])

    texts, locators = [], []
    for s in sections:
        for c in chunk_section(s["text"]):
            texts.append(c)
            locators.append(s["locator"])

    if not texts:
        return {
            "protocol": payload["protocol"],
            "status": "indexed",
            "document_id": document_id,
            "course_id": course_id,
            "content_digest": payload["content_digest"],
            "idempotency_key": payload["idempotency_key"],
            "section_count": len(sections),
            "chunk_count": 0,
            "replayed": False,
        }

    vecs = embed_passages(texts)
    ids = [str(uuid.uuid4()) for _ in texts]

    with get_pool().connection() as conn, conn.transaction():
        conn.execute("DELETE FROM chunks WHERE document_id = %s", (document_id,))
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO chunks (id, document_id, course_id, origin, content, locator, licence,
                                       fetched_at, embedding, tsv)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, now(), %s, to_tsvector(%s::regconfig, %s))""",
                [
                    (i, document_id, course_id, origin, t, Jsonb(loc), licence, v, settings.fts_config, t)
                    for i, t, loc, v in zip(ids, texts, locators, vecs)
                ],
            )
        _tag_chunks(conn, ids, vecs, course_id)

    return {
        "protocol": payload["protocol"],
        "status": "indexed",
        "document_id": document_id,
        "course_id": course_id,
        "content_digest": payload["content_digest"],
        "idempotency_key": payload["idempotency_key"],
        "section_count": len(sections),
        "chunk_count": len(ids),
        "replayed": False,
    }


def _tag_chunks(conn, ids: list[str], vecs: np.ndarray, course_id: str | None) -> list[str]:
    if course_id:
        rows = conn.execute("SELECT id::text AS id, name FROM topics WHERE course_id = %s", (course_id,)).fetchall()
    else:
        rows = conn.execute("SELECT id::text AS id, name FROM topics").fetchall()
    if not rows:
        return []
    tvecs = embed_passages([r["name"] for r in rows])
    sims = vecs @ tvecs.T
    found: set[str] = set()
    pairs = []
    for i, cid in enumerate(ids):
        for j in np.argsort(-sims[i])[:2]:
            if sims[i, j] >= settings.topic_tag_threshold:
                pairs.append((cid, rows[j]["id"]))
                found.add(rows[j]["id"])
    if pairs:
        with conn.cursor() as cur:
            cur.executemany("INSERT INTO chunk_topics (chunk_id, topic_id) VALUES (%s, %s) ON CONFLICT DO NOTHING", pairs)
    return sorted(found)


def delete_document(document_id: str) -> None:
    with get_pool().connection() as conn:
        conn.execute("DELETE FROM chunks WHERE document_id = %s", (document_id,))
