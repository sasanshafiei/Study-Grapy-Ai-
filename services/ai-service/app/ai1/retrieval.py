import hashlib
import re

import httpx

from .chunking import chunk_section
from .config import settings
from .db import get_pool
from .embeddings import embed_query, rerank_scores

Hit = dict

_COLS = """c.id::text AS id, c.document_id::text AS document_id, c.origin, c.content, c.locator,
           d.title, d.url, d.licence"""
_BASE = "FROM chunks c JOIN documents d ON d.id = c.document_id"
_ACTIVE = "COALESCE(d.status, 'active') <> 'stale'"


def _class_where() -> str:
    return f"c.origin = 'class' AND c.course_id = %(course)s AND {_ACTIVE}"


def _external_where() -> str:
    return f"""c.origin IN ('external', 'web_cache') AND {_ACTIVE} AND EXISTS (
        SELECT 1 FROM chunk_topics ct JOIN topics t ON t.id = ct.topic_id
        WHERE ct.chunk_id = c.id AND t.course_id = %(course)s)"""


def dense_search(qvec, course_id: str, external: bool, n: int) -> list[Hit]:
    where = _external_where() if external else _class_where()
    sql = f"SELECT {_COLS} {_BASE} WHERE {where} ORDER BY c.embedding <=> %(qv)s LIMIT %(n)s"
    with get_pool().connection() as conn:
        return conn.execute(sql, {"course": course_id, "qv": qvec, "n": n}).fetchall()


def _or_tsquery(q: str) -> str:
    words = [w for w in re.findall(r"\w+", q.lower()) if len(w) > 2]
    return " | ".join(dict.fromkeys(words))


def sparse_search(q: str, course_id: str, external: bool, n: int) -> list[Hit]:
    tsq = _or_tsquery(q)
    if not tsq:
        return []
    where = _external_where() if external else _class_where()
    sql = f"""SELECT {_COLS} {_BASE}, to_tsquery(%(cfg)s::regconfig, %(tsq)s) AS q
              WHERE {where} AND c.tsv @@ q ORDER BY ts_rank_cd(c.tsv, q) DESC LIMIT %(n)s"""
    with get_pool().connection() as conn:
        return conn.execute(sql, {"cfg": settings.fts_config, "tsq": tsq, "course": course_id, "n": n}).fetchall()


def rrf(weighted_lists: list[tuple[float, list[Hit]]], k: int | None = None) -> list[Hit]:
    k = k or settings.rrf_k
    scores: dict[str, float] = {}
    by_id: dict[str, Hit] = {}
    for w, hits in weighted_lists:
        for rank, h in enumerate(hits, 1):
            scores[h["id"]] = scores.get(h["id"], 0.0) + w / (k + rank)
            by_id[h["id"]] = h
    return [{**by_id[i], "score": s} for i, s in sorted(scores.items(), key=lambda x: -x[1])]


def apply_quota(ranked: list[Hit], keep: int, min_class: int, max_external: int) -> list[Hit]:
    chosen = [h for h in ranked if h["origin"] == "class"][:min_class]
    ids = {h["id"] for h in chosen}
    ext = 0
    for h in ranked:
        if len(chosen) >= keep:
            break
        if h["id"] in ids:
            continue
        if h["origin"] != "class":
            if ext >= max_external:
                continue
            ext += 1
        chosen.append(h)
        ids.add(h["id"])
    return sorted(chosen, key=lambda h: -h["score"])


def web_search(query: str, course_id: str) -> list[Hit]:
    try:
        r = httpx.post(
            f"{settings.core_api_url}/internal/web/search",
            json={"query": query, "course_id": course_id},
            headers={"Authorization": f"Bearer {settings.core_api_token}"},
            timeout=15,
        )
        r.raise_for_status()
        pages = r.json().get("pages", [])
    except httpx.HTTPError:
        return []
    hits = []
    for p in pages:
        for i, c in enumerate(chunk_section(p.get("text", ""))[:3]):
            hits.append({
                "id": "web:" + hashlib.sha1(f"{p['url']}#{i}".encode()).hexdigest()[:16],
                "document_id": None,
                "origin": "web",
                "content": c,
                "locator": {"url_fragment": f"#chunk-{i}"},
                "title": p.get("title") or p["url"],
                "url": p["url"],
                "licence": None,
                "score": 0.0,
            })
    return hits


def retrieve(
    query: str,
    course_id: str,
    scope: str = "class_plus_external",
    mode: str = "hybrid_rerank",
    force_web: bool = False,
    keep: int | None = None,
) -> dict:
    n = settings.candidates_per_list
    top_k = keep or settings.keep
    use_ext = scope != "class_only"
    qv = embed_query(query)

    lists: list[tuple[float, list[Hit]]] = []
    if mode in ("dense", "hybrid", "hybrid_rerank"):
        lists.append((settings.class_weight, dense_search(qv, course_id, False, n)))
        if use_ext:
            lists.append((1.0, dense_search(qv, course_id, True, n)))
    if mode in ("sparse", "hybrid", "hybrid_rerank"):
        lists.append((settings.class_weight, sparse_search(query, course_id, False, n)))
        if use_ext:
            lists.append((1.0, sparse_search(query, course_id, True, n)))
    fused = rrf(lists)

    if mode != "hybrid_rerank":
        return {"hits": fused[:top_k], "confidence": 0.0, "used_web": False}

    cands = fused[:settings.rerank_top]
    for h, s in zip(cands, rerank_scores(query, [h["content"] for h in cands])):
        h["score"] = s
    confidence = max((h["score"] for h in cands), default=0.0)

    used_web = False
    if scope == "class_plus_web" and (force_web or confidence < settings.web_threshold):
        web = web_search(query, course_id)
        if web:
            used_web = True
            for h, s in zip(web, rerank_scores(query, [h["content"] for h in web])):
                h["score"] = s
            cands = sorted(cands + web, key=lambda h: -h["score"])
            confidence = cands[0]["score"] if cands else 0.0

    hits = apply_quota(sorted(cands, key=lambda h: -h["score"]), top_k, settings.min_class, settings.max_external)
    return {"hits": hits, "confidence": confidence, "used_web": used_web}


def topics_for_chunks(chunk_ids: list[str]) -> list[str]:
    real = [c for c in chunk_ids if not c.startswith("web:")]
    if not real:
        return []
    with get_pool().connection() as conn:
        rows = conn.execute(
            "SELECT DISTINCT topic_id::text AS t FROM chunk_topics WHERE chunk_id = ANY(%s::uuid[])",
            (real,),
        ).fetchall()
    return [r["t"] for r in rows]
