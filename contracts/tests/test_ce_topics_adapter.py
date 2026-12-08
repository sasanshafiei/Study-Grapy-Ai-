"""CE topic extraction adapter against AI-2's real provider (studygraph.topics/1, decision 0004, REQ-036).

- End to end over HTTP (no socket: httpx.ASGITransport): CE's client probes and calls the ai-service app with
  TOPICS_PROVIDER=real and a fake chunk reader (the retriever routine's rows for chemistry lectures). The request CE
  builds passes AI-2's request schema; the real extractor's reply passes CE's verifier with 3..5 candidates per topic,
  and every evidence chunk is one CE listed. With the default TOPICS_PROVIDER=fixture the profile is absent (404)
  and CE is not ready.
- Screen parity: the context-free query screen AI-2 applies is CE's own (app/harvest/queries.py).

The ai-service package is loaded under its own name (`ai_service_app`) because core-api's package is `app`.
"""

from __future__ import annotations

import copy
import importlib
import importlib.util
import json
import sys
import uuid
from pathlib import Path

import anyio
import httpx
import pytest
from jsonschema import Draft202012Validator
from pydantic import SecretStr

from app.config import Settings
from app.harvest import queries as ce_queries
from app.topics import protocol as ce_protocol
from app.topics.client import AiTopicsClient

ROOT = Path(__file__).resolve().parents[2]
AI_APP = ROOT / "services" / "ai-service" / "app"
TOKEN = "contract-test-credential-of-at-least-32-chars"
COURSE = uuid.UUID(int=900)
DOC_A, DOC_B, OTHER = uuid.UUID(int=901), uuid.UUID(int=902), uuid.UUID(int=903)
LECTURES = {
    DOC_A: ["Chemical equilibrium is reached when the forward and reverse reaction rates are equal. Le Chatelier's "
            "principle predicts how a chemical equilibrium responds to a change in concentration or temperature.",
            "The equilibrium constant relates the concentrations of products and reactants at chemical equilibrium."],
    DOC_B: ["The limiting reactant is the reactant that is used up first. The limiting reactant determines the "
            "theoretical yield of a reaction.",
            "Activation energy is the minimum energy needed for a reaction. A catalyst lowers the activation energy."],
    OTHER: ["Nuclear fission splits a heavy nucleus. Nuclear fission releases energy."],
}  # fmt: skip


def chunk_id(document: uuid.UUID, page: int) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{document}/{page}"))


def load_ai_service(monkeypatch, provider: str):
    monkeypatch.setenv("AI_SERVICE_TOKEN", TOKEN)
    monkeypatch.setenv("TOPICS_PROVIDER", provider)
    monkeypatch.setenv("AI1_RETRIEVER_DATABASE_URL", "postgresql://retriever@db/studygraph")
    for name in ("MASTERY_PROVIDER", "RECOMMENDATIONS_PROVIDER", "AI1_PROVIDER", "MASTERY_PARAMS_PATH"):
        monkeypatch.delenv(name, raising=False)
    for name in [m for m in sys.modules if m == "ai_service_app" or m.startswith("ai_service_app.")]:
        del sys.modules[name]
    spec = importlib.util.spec_from_file_location("ai_service_app", AI_APP / "__init__.py",
                                                  submodule_search_locations=[str(AI_APP)])  # fmt: skip
    package = importlib.util.module_from_spec(spec)
    sys.modules["ai_service_app"] = package
    spec.loader.exec_module(package)
    reader = importlib.import_module("ai_service_app.topics.reader")
    extractor = importlib.import_module("ai_service_app.topics.extractor")

    class FakeReader:  # the retriever routine's class rows of this course, filtered to the listed documents
        def __init__(self, dsn):
            self.dsn = dsn

        def load(self, course_id, document_ids):
            wanted = set(document_ids)
            return [extractor.Chunk(chunk_id(d, page), str(d), body, {"page": page})
                    for d, texts in LECTURES.items() if d != OTHER and course_id == str(COURSE) and str(d) in wanted
                    for page, body in enumerate(texts, 1)]  # fmt: skip

    monkeypatch.setattr(reader, "ClassChunkReader", FakeReader)
    return importlib.import_module("ai_service_app.main").app


def client_for(app) -> AiTopicsClient:
    settings = Settings(ai_service_url="http://ai-service:8000", ai_service_token=SecretStr(TOKEN),
                        topic_extraction_enabled=True)  # fmt: skip
    return AiTopicsClient(settings, transport=httpx.ASGITransport(app=app))


def test_ce_request_real_extractor_and_ce_verification(monkeypatch):
    client = client_for(load_ai_service(monkeypatch, "real"))
    ai_protocol = importlib.import_module("ai_service_app.topics.protocol")
    request = ce_protocol.build_request(COURSE, [(DOC_A, "a" * 64), (DOC_B, "b" * 64)], 20, 5)
    Draft202012Validator(ai_protocol.REQUEST_SCHEMA).validate(request)
    ai_protocol.validate_request(request)

    async def run():
        return await client.capabilities(), await client.extract(request, COURSE)

    capabilities, reply = anyio.run(run)
    assert capabilities.ready, capabilities.reason
    assert reply.status == 200
    topics = ce_protocol.verify_response(request, reply.body)
    names = {t.name.casefold() for t in topics}
    assert {"chemical equilibrium", "limiting reactant", "activation energy"} <= names, names
    listed = {chunk_id(d, p) for d in (DOC_A, DOC_B) for p in (1, 2)}
    for topic in topics:
        assert 3 <= len(topic.query_candidates) <= 5
        assert all(str(e.chunk_id) in listed and e.document_id in (DOC_A, DOC_B) for e in topic.evidence)

    # Deterministic: the same material gives the same reply (apart from the request id).
    again = anyio.run(client.extract, {**request, "request_id": str(uuid.uuid4())}, COURSE)
    assert again.body["topics"] == reply.body["topics"]


def test_unknown_documents_and_insufficient_material_answer_the_error_envelope(monkeypatch):
    client = client_for(load_ai_service(monkeypatch, "real"))
    unknown = ce_protocol.build_request(COURSE, [(DOC_A, "a" * 64), (uuid.UUID(int=999), "c" * 64)], 20, 5)
    reply = anyio.run(client.extract, unknown, COURSE)
    assert (reply.status, ce_protocol.error_code(reply.body)) == (409, "content_changed")
    other_course = ce_protocol.build_request(uuid.UUID(int=998), [(DOC_A, "a" * 64)], 20, 5)
    reply = anyio.run(client.extract, other_course, uuid.UUID(int=998))
    assert (reply.status, ce_protocol.error_code(reply.body)) == (409, "content_changed")


def test_the_default_fixture_profile_is_a_mock_and_ce_is_not_ready(monkeypatch):
    client = client_for(load_ai_service(monkeypatch, "fixture"))
    assert anyio.run(client.capabilities).reason == "mock_service"


def test_ce_accepts_the_shared_fixture_and_rejects_its_negative_vectors():
    fixture = json.loads((ROOT / "contracts" / "fixtures" / "topics.json").read_text(encoding="utf-8"))
    assert ce_protocol.validate_capabilities(200, fixture["capabilities"]).ready
    assert len(ce_protocol.verify_response(fixture["request"], fixture["response"])) == len(fixture["response"]["topics"])
    for case in fixture["invalid_responses"]:
        body = copy.deepcopy(fixture["response"])
        parent = body
        for key in case["path"][:-1]:
            parent = parent[key]
        parent[case["path"][-1]] = case["value"]
        if case["path"][-1] == "chunk_id":
            continue  # a chunk outside the sent generation is refused against the database (stale_evidence)
        with pytest.raises(ce_protocol.Rejected):
            ce_protocol.verify_response(fixture["request"], body)


def test_ai2_screens_queries_with_ces_own_patterns(monkeypatch):
    load_ai_service(monkeypatch, "fixture")
    ai_protocol = importlib.import_module("ai_service_app.topics.protocol")
    for name in ("_URL", "_EMAIL", "_DIGITS", "_UUID"):
        assert getattr(ai_protocol, name).pattern == getattr(ce_queries, name).pattern, name
    assert (ai_protocol.MAX_QUERY_WORDS, ai_protocol.QUERY_CHARS) == (ce_queries.MAX_QUERY_WORDS,
                                                                      (ce_queries.MIN_QUERY_CHARS, ce_queries.MAX_QUERY_CHARS))
    assert (ai_protocol.MIN_QUERIES, ai_protocol.MAX_QUERIES, ai_protocol.MAX_TOPICS, ai_protocol.MAX_DOCUMENTS) == (
        ce_protocol.MIN_QUERIES, ce_protocol.MAX_QUERIES, ce_protocol.MAX_TOPICS, ce_protocol.MAX_DOCUMENTS)
