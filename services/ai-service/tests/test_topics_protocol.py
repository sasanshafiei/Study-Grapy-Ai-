"""PROPOSED studygraph.topics/1: rules beyond the schema, and the query screen kept in step with core-api."""

from __future__ import annotations

import ast
import copy
import re
import uuid

import pytest
from conftest import ROOT

from app.topics import extractor, protocol

COURSE, DOC = str(uuid.UUID(int=7)), str(uuid.UUID(int=8))
CHUNK = str(uuid.UUID(int=9))
MODEL = (extractor.MODEL_NAME, extractor.MODEL_VERSION)
REQUEST = {"protocol": protocol.PROTOCOL, "request_id": str(uuid.UUID(int=1)), "course_id": COURSE,
           "documents": [{"document_id": DOC, "content_digest": "a" * 64}], "max_topics": 20,
           "max_queries_per_topic": 5}
RESPONSE = {"protocol": protocol.PROTOCOL, "request_id": REQUEST["request_id"], "mock": False, "course_id": COURSE,
            "model": {"name": MODEL[0], "version": MODEL[1]},
            "topics": [{"name": "Limiting reactant",
                        "query_candidates": ["limiting reactant", "limiting reactant explained",
                                             "limiting reactant worked example"],
                        "evidence": [{"document_id": DOC, "chunk_id": CHUNK}]}]}


def check(response, request=REQUEST, chunks=None):
    protocol.check_response(request, response, chunks if chunks is not None else {CHUNK: DOC}, MODEL)


def test_a_valid_response_passes():
    check(RESPONSE)


@pytest.mark.parametrize("change, reason", [
    (lambda r: r.update(request_id=str(uuid.UUID(int=2))), "echo"),
    (lambda r: r.update(course_id=str(uuid.UUID(int=3))), "echo"),
    (lambda r: r["model"].update(version="9.9.9"), "model"),
    (lambda r: r["topics"].append(copy.deepcopy(r["topics"][0]) | {"name": "limiting  Reactant "}), "name"),
    (lambda r: r["topics"].append(copy.deepcopy(r["topics"][0]) | {"name": "LIMITING REACTANT"}), "repeat"),
    (lambda r: r["topics"][0].update(query_candidates=["limiting reactant", "limiting reactant explained"]), "count"),
    (lambda r: r["topics"][0]["query_candidates"].append("Limiting Reactant"), "repeat"),
    (lambda r: r["topics"][0]["query_candidates"].append("contact teacher@example.edu"), "screen"),
    (lambda r: r["topics"][0]["evidence"].append({"document_id": DOC, "chunk_id": CHUNK}), "repeat"),
    (lambda r: r["topics"][0]["evidence"][0].update(chunk_id=str(uuid.UUID(int=99))), "outside"),
    (lambda r: r["topics"][0]["evidence"][0].update(document_id=str(uuid.UUID(int=98))), "outside"),
])
def test_rule_violations_are_refused(change, reason):
    response = copy.deepcopy(RESPONSE)
    change(response)
    with pytest.raises(protocol.ProtocolError):
        check(response)


def test_limits_come_from_the_request():
    response = copy.deepcopy(RESPONSE)
    response["topics"][0]["query_candidates"].append("limiting reactant practice questions")
    with pytest.raises(protocol.ProtocolError):
        check(response, {**REQUEST, "max_queries_per_topic": 3})
    response = copy.deepcopy(RESPONSE)
    response["topics"].append({**copy.deepcopy(RESPONSE["topics"][0]), "name": "Stoichiometry",
                               "query_candidates": ["stoichiometry", "stoichiometry explained", "mole ratio"]})
    with pytest.raises(protocol.ProtocolError):
        check(response, {**REQUEST, "max_topics": 1})
    check(response)


def test_repeated_documents_are_refused():
    with pytest.raises(protocol.ProtocolError):
        protocol.validate_request({**REQUEST, "documents": REQUEST["documents"] * 2})


@pytest.mark.parametrize("query", [
    "x", " leading space", "two  spaces", "one two three four five six seven eight nine",
    "mail me@example.edu", "see https://example.org", "read wiki.example.com", "student 202412345",
    "id 123e4567-e89b-12d3-a456-426614174000", "CHEM101 exam", "BIO-1010 notes", "join code K7Q2Z9X",
    "tab\there",
])
def test_the_screen_refuses_identifiers_and_bad_text(query):
    assert protocol.query_problem(query) is not None


@pytest.mark.parametrize("query", [
    "limiting reactant worked example", "DNA replication", "C4 plants", "Le Chatelier principle explained",
    "pH and pOH", "Meselson-Stahl experiment",
])
def test_the_screen_accepts_course_concepts(query):
    assert protocol.query_problem(query) is None


def test_screen_patterns_match_core_api():
    """core-api screens queries again before approval (app/harvest/queries.py). The context-free patterns
    here must be its patterns, so nothing the AI proposes is refused there for a reason checked here."""
    source = (ROOT / "services" / "core-api" / "app" / "harvest" / "queries.py").read_text(encoding="utf-8")
    for name in ("_URL", "_EMAIL", "_DIGITS", "_UUID"):
        match = re.search(rf"^{name} = re\.compile\((r\".*\")\)$", source, re.M)
        assert match, name
        assert ast.literal_eval(match.group(1)) == getattr(protocol, name).pattern, name
    for name, ours in (("MAX_QUERY_CHARS", protocol.QUERY_CHARS[1]), ("MIN_QUERY_CHARS", protocol.QUERY_CHARS[0]),
                       ("MAX_QUERY_WORDS", protocol.MAX_QUERY_WORDS)):
        assert re.search(rf"^{name} = {ours}$", source, re.M), name
