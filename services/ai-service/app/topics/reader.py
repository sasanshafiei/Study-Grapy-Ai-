"""Class chunks of listed documents, read through the retriever routine of revision 0009 and nothing else.

The role in AI1_RETRIEVER_DATABASE_URL (`studygraph_ai_retriever`) may only EXECUTE
public.retrieve_index_chunks(course, origins). That routine returns the chunks of the course's documents
whose status is `indexed`; no table is read. Topic extraction asks for origin `class` only: a course's
topics come from its own material, never from harvested pages. Connection handling and the mapping of
database failures to safe wire errors are AI-1's (app/ai1/store.py), so both providers fail the same way.
"""

from __future__ import annotations

from typing import Iterable

import psycopg

from ..ai1 import store
from .extractor import Chunk

READ_SQL = """
SELECT r.id::text, r.document_id::text, r.course_id::text, r.origin::text, r.text, r.locator
FROM public.retrieve_index_chunks(%(course)s::uuid, %(origins)s::text[]) AS r
"""
ORIGINS = ("class",)


def read_class_chunks(conn: psycopg.Connection, course_id: str, document_ids: Iterable[str]) -> list[Chunk]:
    wanted = set(document_ids)
    try:
        rows = conn.execute(READ_SQL, {"course": course_id, "origins": list(ORIGINS)}).fetchall()
    except psycopg.Error as exc:
        raise store._map(exc) from None
    # Defence in depth: the routine already filters by course and origin; never trust a row that disagrees.
    return [Chunk(r[0], r[1], r[4], r[5] if isinstance(r[5], dict) else {})
            for r in rows if r[2] == course_id and r[3] in ORIGINS and r[1] in wanted]


class ClassChunkReader:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def load(self, course_id: str, document_ids: Iterable[str]) -> list[Chunk]:
        try:
            with store._connect(self._dsn, 20_000, 2_000) as conn:
                conn.read_only = True
                return read_class_chunks(conn, course_id, document_ids)
        except psycopg.Error as exc:  # connecting or closing
            raise store._map(exc) from None
