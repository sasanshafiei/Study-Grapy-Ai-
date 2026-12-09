"""studygraph.topics/1 routes (decision 0004; TOPICS_PROVIDER=real) with a fake chunk reader, and the reader's
filtering against a fake database connection. No PostgreSQL is needed."""

from __future__ import annotations

import importlib
import json
import re
import sys
import uuid

import psycopg
import pytest
import yaml
from conftest import ROOT, TOKEN, headers
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker

PROTOCOL = "studygraph.topics/1"
CAPABILITIES, EXTRACT = "/ai/v1/topics/capabilities", "/ai/v1/topics/extract"
HEADERS = headers(PROTOCOL)
COURSE = str(uuid.UUID(int=500))
DOC_A, DOC_B, OTHER = str(uuid.UUID(int=501)), str(uuid.UUID(int=502)), str(uuid.UUID(int=503))

TEXTS = {
    DOC_A: ["The plasma membrane is a phospholipid bilayer. Ions cross the plasma membrane through transport "
            "proteins.",
            "Eukaryotic cells keep their DNA inside a nucleus surrounded by a double membrane called the nuclear "
            "envelope."],
    DOC_B: ["Enzymes are biological catalysts that lower the activation energy.",
            "A competitive inhibitor binds to the active site. The substrate binds to the active site."],
}


def rows():
    out = []
    for document_id, texts in TEXTS.items():
        for page, text in enumerate(texts, 1):
            out.append((str(uuid.uuid5(uuid.NAMESPACE_URL, f"{document_id}/{page}")), document_id, text,
                        {"page": page}))
    return out


class FakeReader:
    """Stands in for ClassChunkReader: the routine's rows for the course, filtered to the listed documents."""

    calls: list = []
    error = None

    def __init__(self, dsn):
        self.dsn = dsn

    def load(self, course_id, document_ids):
        from app.topics.extractor import Chunk

        FakeReader.calls.append((course_id, list(document_ids)))
        if FakeReader.error is not None:
            raise FakeReader.error
        wanted = set(document_ids)
        return [Chunk(c, d, t, loc) for c, d, t, loc in rows() if course_id == COURSE and d in wanted]


def build_app(monkeypatch, provider="real", dsn="postgresql://retriever@db/studygraph"):
    monkeypatch.setenv("AI_SERVICE_TOKEN", TOKEN)
    for name in ("MASTERY_PROVIDER", "RECOMMENDATIONS_PROVIDER", "AI1_PROVIDER"):
        monkeypatch.delenv(name, raising=False)
    if provider is None:
        monkeypatch.delenv("TOPICS_PROVIDER", raising=False)
    else:
        monkeypatch.setenv("TOPICS_PROVIDER", provider)
    if dsn is None:
        monkeypatch.delenv("AI1_RETRIEVER_DATABASE_URL", raising=False)
    else:
        monkeypatch.setenv("AI1_RETRIEVER_DATABASE_URL", dsn)
    for name in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[name]
    reader = importlib.import_module("app.topics.reader")
    monkeypatch.setattr(reader, "ClassChunkReader", FakeReader)
    FakeReader.calls, FakeReader.error = [], None
    return importlib.import_module("app.main").app


@pytest.fixture
def real(monkeypatch):
    with TestClient(build_app(monkeypatch)) as c:
        yield c


def request(**changes):
    body = {"protocol": PROTOCOL, "request_id": str(uuid.UUID(int=1)), "course_id": COURSE,
            "documents": [{"document_id": DOC_A, "content_digest": "a" * 64},
                          {"document_id": DOC_B, "content_digest": "b" * 64}],
            "max_topics": 20, "max_queries_per_topic": 5}
    body.update(changes)
    return body


SPEC = yaml.safe_load((ROOT / "contracts" / "ai-service.openapi.yaml").read_text(encoding="utf-8"))
FIXTURE = json.loads((ROOT / "contracts" / "fixtures" / "topics.json").read_text(encoding="utf-8"))


def shared_schema(path, method, status=200, request=False):
    op = SPEC["paths"][path][method]
    body = op["requestBody"] if request else op["responses"][str(status)]
    schema = body["content"]["application/json"]["schema"]
    return Draft202012Validator({"components": SPEC["components"], **schema}, format_checker=FormatChecker())


def test_default_serves_only_the_published_example_marked_mock(monkeypatch):
    with TestClient(build_app(monkeypatch, provider=None)) as c:
        assert c.get(CAPABILITIES, headers=HEADERS).json() == {**FIXTURE["capabilities"], "mock": True}
        reply = c.post(EXTRACT, headers=HEADERS, json=FIXTURE["request"])
        assert reply.status_code == 200 and reply.json() == {**FIXTURE["response"], "mock": True}
        other = c.post(EXTRACT, headers=HEADERS, json=request())
        assert other.status_code == 422 and other.json()["error"]["code"] == "fixture_unavailable"
        health = c.get("/health").json()
        assert "topics" not in health["real_profiles"] and "topics" in health["mock_profiles"]
    assert FakeReader.calls == []  # the fixture never reads the database


def test_the_fixture_is_this_extractor_output_and_follows_the_shared_contract():
    from app.topics import extractor, protocol, routes

    chunks = [extractor.Chunk(m["chunk_id"], m["document_id"], m["text"], m["locator"]) for m in FIXTURE["material"]]
    assert routes.build_response(FIXTURE["request"], chunks) == FIXTURE["response"]
    assert routes.capabilities() == FIXTURE["capabilities"]
    shared_schema(CAPABILITIES, "get").validate(FIXTURE["capabilities"])
    shared_schema(EXTRACT, "post", request=True).validate(FIXTURE["request"])
    shared_schema(EXTRACT, "post").validate(FIXTURE["response"])
    Draft202012Validator(protocol.REQUEST_SCHEMA).validate(FIXTURE["request"])
    Draft202012Validator(protocol.RESPONSE_SCHEMA).validate(FIXTURE["response"])


def test_unconfigured_answers_503_and_never_a_fixture(monkeypatch):
    with TestClient(build_app(monkeypatch, dsn=None)) as c:
        for reply in (c.get(CAPABILITIES, headers=HEADERS), c.post(EXTRACT, headers=HEADERS, json=request())):
            assert reply.status_code == 503
            assert reply.json() == {"error": {"code": "unconfigured", "message": reply.json()["error"]["message"],
                                              "retryable": True}}


def test_capabilities_and_health(real):
    reply = real.get(CAPABILITIES, headers=HEADERS)
    assert reply.status_code == 200
    assert reply.json() == {"protocol": PROTOCOL, "service": "ai-service", "mock": False,
                            "model": {"name": "studygraph-topics", "version": "0.2.1"}, "max_documents": 200,
                            "max_topics": 20, "min_queries_per_topic": 3, "max_queries_per_topic": 5,
                            "origins": ["class"]}
    assert real.get("/health").json()["real_profiles"] == ["topics"]


def test_extract_returns_grounded_topics(real):
    reply = real.post(EXTRACT, headers=HEADERS, json=request())
    assert reply.status_code == 200, reply.text
    body = reply.json()
    shared_schema(EXTRACT, "post").validate(body)
    shared_schema(CAPABILITIES, "get").validate(real.get(CAPABILITIES, headers=HEADERS).json())
    assert body["mock"] is False and body["course_id"] == COURSE and body["request_id"] == request()["request_id"]
    names = [t["name"] for t in body["topics"]]
    assert {"Plasma membrane", "Nuclear envelope", "Active site", "Competitive inhibitor"} <= set(names)
    chunk_docs = {c: d for c, d, _, _ in rows()}
    for topic in body["topics"]:
        assert 3 <= len(topic["query_candidates"]) <= 5
        for item in topic["evidence"]:
            assert chunk_docs[item["chunk_id"]] == item["document_id"]
    assert FakeReader.calls == [(COURSE, [DOC_A, DOC_B])]


def test_usage_1_is_answered_only_when_asked(real):
    from ai1_ce import ce_usage

    assert "X-StudyGraph-Usage-Profile" not in real.post(EXTRACT, headers=HEADERS, json=request()).headers
    asked = real.post(EXTRACT, headers={**HEADERS, "X-StudyGraph-Usage-Profile": "studygraph.usage/1"}, json=request())
    reported = ce_usage.reported_usage(asked.headers)
    assert (reported.model, reported.input_tokens, reported.output_tokens) == ("studygraph-topics", 0, 0)
    assert reported.prompt_version == asked.json()["model"]["version"]


def test_same_request_same_response_whatever_the_document_order(real):
    first = real.post(EXTRACT, headers=HEADERS, json=request()).json()
    swapped = request(documents=list(reversed(request()["documents"])))
    assert real.post(EXTRACT, headers=HEADERS, json=swapped).json() == first


def test_limits_from_the_request_are_kept(real):
    body = real.post(EXTRACT, headers=HEADERS, json=request(max_topics=2, max_queries_per_topic=3)).json()
    assert len(body["topics"]) == 2 and all(len(t["query_candidates"]) == 3 for t in body["topics"])


def test_a_listed_document_without_indexed_class_content_is_a_conflict(real):
    body = request(documents=[*request()["documents"], {"document_id": OTHER, "content_digest": "c" * 64}])
    reply = real.post(EXTRACT, headers=HEADERS, json=body)
    assert reply.status_code == 409
    assert reply.json()["error"]["code"] == "content_changed" and reply.json()["error"]["retryable"] is False


def test_another_course_reads_nothing(real):
    reply = real.post(EXTRACT, headers=HEADERS, json=request(course_id=str(uuid.UUID(int=999))))
    assert reply.status_code == 409


def test_material_without_topics(real, monkeypatch):
    monkeypatch.setitem(TEXTS, DOC_A, ["And so it was, then."])
    monkeypatch.setitem(TEXTS, DOC_B, ["It is what it is."])
    reply = real.post(EXTRACT, headers=HEADERS, json=request())
    assert reply.status_code == 422 and reply.json()["error"]["code"] == "insufficient_material"


@pytest.mark.parametrize("body", [
    request(max_topics=21), request(max_topics=0), request(max_queries_per_topic=2),
    request(max_queries_per_topic=6), request(documents=[]), request(course_id="not-a-uuid"),
    request(documents=[{"document_id": DOC_A, "content_digest": "A" * 64}]),
    request(documents=[{"document_id": DOC_A}]), request(extra=True),
    request(documents=[request()["documents"][0]] * 2),
])
def test_invalid_requests(real, body):
    reply = real.post(EXTRACT, headers=HEADERS, json=body)
    assert reply.status_code == 422 and reply.json()["error"]["code"] == "invalid_request"
    assert FakeReader.calls == []


def test_transport_rules(real):
    assert real.post(EXTRACT, json=request(), headers={"X-StudyGraph-Protocol": PROTOCOL}).status_code == 401
    assert real.post(EXTRACT, json=request(), headers=headers("studygraph.chat/1")).status_code == 400
    raw = json.dumps(request()).encode()
    assert real.post(EXTRACT, content=raw, headers={**HEADERS, "Content-Type": "text/plain"}).status_code == 415


def test_database_failures_map_to_safe_errors(real):
    from app.ai1.store import StoreError

    FakeReader.error = StoreError(503, "database_unavailable", True)
    reply = real.post(EXTRACT, headers=HEADERS, json=request())
    assert reply.status_code == 503
    assert reply.json()["error"] == {"code": "database_unavailable", "retryable": True,
                                     "message": "The indexed material could not be read."}


class FakeConnection:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.executed = result, error, []

    def execute(self, sql, params):
        self.executed.append((sql, params))
        if self.error is not None:
            raise self.error
        return self

    def fetchall(self):
        return self.result


def test_reader_uses_only_the_routine_and_filters_rows():
    from app.topics import reader

    good = ("c1", DOC_A, COURSE, "class", "text a", {"page": 1})
    conn = FakeConnection([good,
                           ("c2", DOC_A, str(uuid.UUID(int=4)), "class", "other course", {"page": 1}),
                           ("c3", DOC_A, COURSE, "external", "harvested", {"section": "x"}),
                           ("c4", OTHER, COURSE, "class", "unlisted document", {"page": 1}),
                           ("c5", DOC_B, COURSE, "class", "no locator", None)])
    chunks = reader.read_class_chunks(conn, COURSE, [DOC_A, DOC_B])
    assert [(c.chunk_id, c.locator) for c in chunks] == [("c1", {"page": 1}), ("c5", {})]
    sql, params = conn.executed[0]
    assert re.findall(r"(?i)\b(?:from|join)\s+([\w.]+)", sql) == ["public.retrieve_index_chunks"]
    assert params == {"course": COURSE, "origins": ["class"]}


def test_reader_maps_driver_errors():
    from app.ai1.store import StoreError
    from app.topics import reader

    with pytest.raises(StoreError) as caught:
        reader.read_class_chunks(FakeConnection(error=psycopg.OperationalError("down")), COURSE, [DOC_A])
    assert (caught.value.status, caught.value.code, caught.value.retryable) == (503, "database_unavailable", True)


def test_compose_keeps_the_fixture_default():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
    assert compose["services"]["ai-service"]["environment"]["TOPICS_PROVIDER"] == "${TOPICS_PROVIDER:-fixture}"
