"""Conformance of the topic extraction profile (decision 0004, REQ-036) in the shared document and the fixture service.

This checks the published schemas, the shipped fixture and the fixture service. AI-2's real extractor is
tested against the same fixture in services/ai-service/tests/test_topics_routes.py, and CE's adapter
against the real extractor in test_ce_topics_adapter.py.
"""

import importlib.util
import json
from copy import deepcopy
from pathlib import Path
from uuid import UUID

import pytest
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker, ValidationError

ROOT = Path(__file__).resolve().parents[2]
SPEC = yaml.safe_load((ROOT / "contracts" / "ai-service.openapi.yaml").read_text(encoding="utf-8"))
FIXTURE = json.loads((ROOT / "contracts" / "fixtures" / "topics.json").read_text(encoding="utf-8"))
PROTOCOL = "studygraph.topics/1"
CAPABILITIES, EXTRACT = "/ai/v1/topics/capabilities", "/ai/v1/topics/extract"
TOKEN = "fixture-only-test-credential-of-32-characters"
HEADERS = {"Authorization": "Bearer " + TOKEN, "X-StudyGraph-Protocol": PROTOCOL}


def schema_of(op, status=200):
    response = op["responses"][str(status)]
    if "$ref" in response:
        response = SPEC["components"]["responses"][response["$ref"].rsplit("/", 1)[1]]
    return response["content"]["application/json"]["schema"]


def check(schema, instance):
    Draft202012Validator({"components": SPEC["components"], **schema}, format_checker=FormatChecker()).validate(instance)


CAP_OP = SPEC["paths"][CAPABILITIES]["get"]
EXTRACT_OP = SPEC["paths"][EXTRACT]["post"]
REQUEST_SCHEMA = EXTRACT_OP["requestBody"]["content"]["application/json"]["schema"]


@pytest.fixture
def mock(monkeypatch):
    monkeypatch.setenv("AI_SERVICE_TOKEN", TOKEN)
    monkeypatch.delenv("TOPICS_PROVIDER", raising=False)
    module = importlib.util.spec_from_file_location("fixture_service", ROOT / "services/ai-service/app/main.py")
    service = importlib.util.module_from_spec(module)
    module.loader.exec_module(service)
    with TestClient(service.app) as client:
        yield client


def test_operations_describe_auth_headers_and_wire_types():
    for op in (CAP_OP, EXTRACT_OP):
        assert op.get("security", SPEC.get("security")) == [{"ServiceBearer": []}]
        params = {p["name"]: p for p in op["parameters"]}
        assert params["X-StudyGraph-Protocol"]["required"]
        assert params["X-StudyGraph-Protocol"]["schema"]["const"] == PROTOCOL
        assert "Idempotency-Key" not in params
        for status in (200, 400, 401, 422, 503):
            assert schema_of(op, status)
    assert schema_of(EXTRACT_OP, 409)  # content_changed
    assert "requestBody" not in CAP_OP and EXTRACT_OP["requestBody"]["required"]


def test_shipped_fixture_matches_the_schemas():
    check(schema_of(CAP_OP), FIXTURE["capabilities"])
    check(REQUEST_SCHEMA, FIXTURE["request"])
    check(schema_of(EXTRACT_OP), FIXTURE["response"])
    assert FIXTURE["capabilities"]["mock"] is False and FIXTURE["response"]["mock"] is False  # the service sets true
    assert FIXTURE["response"]["model"] == FIXTURE["capabilities"]["model"]
    assert FIXTURE["response"]["course_id"] == FIXTURE["request"]["course_id"]
    assert FIXTURE["response"]["request_id"] == FIXTURE["request"]["request_id"]


def test_fixture_evidence_is_the_listed_material():
    documents = {d["document_id"] for d in FIXTURE["request"]["documents"]}
    chunks = {m["chunk_id"]: m["document_id"] for m in FIXTURE["material"]}
    assert set(chunks.values()) <= documents
    topics = FIXTURE["response"]["topics"]
    assert len(topics) <= FIXTURE["request"]["max_topics"]
    assert len({t["name"].casefold() for t in topics}) == len(topics)
    for topic in topics:
        assert len(topic["query_candidates"]) <= FIXTURE["request"]["max_queries_per_topic"]
        for evidence in topic["evidence"]:
            assert chunks[evidence["chunk_id"]] == evidence["document_id"]


def test_schema_requires_every_request_member():
    def members(value, path=()):
        if isinstance(value, dict):
            for key, item in value.items():
                yield (*path, key)
                yield from members(item, (*path, key))
        elif isinstance(value, list):
            for i, item in enumerate(value):
                yield from members(item, (*path, i))

    for path in members(FIXTURE["request"]):
        if isinstance(path[-1], int):
            continue  # removing one whole document leaves a valid request
        incomplete = deepcopy(FIXTURE["request"])
        parent = incomplete
        for part in path[:-1]:
            parent = parent[part]
        del parent[path[-1]]
        with pytest.raises(ValidationError):
            check(REQUEST_SCHEMA, incomplete)
    with pytest.raises(ValidationError):
        check(REQUEST_SCHEMA, {**FIXTURE["request"], "unexpected": True})


@pytest.mark.parametrize("change", [
    lambda r: r.update(documents=[]),
    lambda r: r["documents"][0].update(content_digest="A1" * 32),  # digests are lowercase hex
    lambda r: r["documents"][0].update(document_id="not-a-uuid"),
    lambda r: r.update(max_topics=21),
    lambda r: r.update(max_queries_per_topic=2),
    lambda r: r.update(protocol="studygraph.topics/2"),
])  # fmt: skip
def test_schema_refuses_off_contract_requests(change):
    req = deepcopy(FIXTURE["request"])
    change(req)
    with pytest.raises(ValidationError):
        check(REQUEST_SCHEMA, req)


def test_shared_negative_vectors_follow_their_schema_flag():
    for case in FIXTURE["invalid_responses"]:
        body = deepcopy(FIXTURE["response"])
        parent = body
        for key in case["path"][:-1]:
            parent = parent[key]
        parent[case["path"][-1]] = case["value"]
        if case["schema_valid"]:  # correlation, evidence, uniqueness or identity: core-api's own check
            check(schema_of(EXTRACT_OP), body)
        else:
            with pytest.raises(ValidationError):
                check(schema_of(EXTRACT_OP), body)


def test_mock_serves_only_the_published_example(mock):
    cap = mock.get(CAPABILITIES, headers=HEADERS)
    assert cap.status_code == 200 and cap.json() == {**FIXTURE["capabilities"], "mock": True}
    reply = mock.post(EXTRACT, headers=HEADERS, json=FIXTURE["request"])
    assert reply.status_code == 200 and reply.json() == {**FIXTURE["response"], "mock": True}
    check(schema_of(EXTRACT_OP), reply.json())
    fresh = {**FIXTURE["request"], "request_id": str(UUID(int=43))}
    assert mock.post(EXTRACT, headers=HEADERS, json=fresh).json()["request_id"] == fresh["request_id"]
    other = {**FIXTURE["request"], "max_topics": 3}
    resp = mock.post(EXTRACT, headers=HEADERS, json=other)
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "fixture_unavailable"
    assert "topics" in mock.get("/health").json()["mock_profiles"]


@pytest.mark.parametrize("get", (False, True))
def test_credentials_versions_and_required_members(get, mock):
    route, method = (CAPABILITIES, "GET") if get else (EXTRACT, "POST")
    for header, value, expected in (("Authorization", "Bearer incorrect", 401),
                                    ("X-StudyGraph-Protocol", "studygraph.other/2", 400)):
        resp = mock.request(method, route, headers={**HEADERS, header: value})
        assert resp.status_code == expected
        check(schema_of(CAP_OP if get else EXTRACT_OP, expected), resp.json())
    if not get:
        req = {k: v for k, v in FIXTURE["request"].items() if k != "protocol"}
        resp = mock.post(EXTRACT, headers=HEADERS, json=req)
        assert resp.status_code == 422
        check(schema_of(EXTRACT_OP, 422), resp.json())
