"""The real studygraph.recommendations/1 routes (RECOMMENDATIONS_PROVIDER=real) against the shared fixture."""

from __future__ import annotations

import copy
import importlib
import json
import sys
import uuid

import pytest
from conftest import ROOT, TOKEN, headers
from fastapi.testclient import TestClient

FIXTURE = json.loads((ROOT / "contracts" / "fixtures" / "recommendations.json").read_text(encoding="utf-8"))
PROTOCOL = "studygraph.recommendations/1"
CAPABILITIES, RANK = "/ai/v1/recommendations/capabilities", "/ai/v1/recommendations/rank"
HEADERS = headers(PROTOCOL)


def build_app(monkeypatch, recommendations="real", mastery="fixture", state_path=None):
    monkeypatch.setenv("AI_SERVICE_TOKEN", TOKEN)
    monkeypatch.delenv("MASTERY_PARAMS_PATH", raising=False)
    if recommendations is None:
        monkeypatch.delenv("RECOMMENDATIONS_PROVIDER", raising=False)
    else:
        monkeypatch.setenv("RECOMMENDATIONS_PROVIDER", recommendations)
    monkeypatch.setenv("MASTERY_PROVIDER", mastery)
    if mastery == "real":
        monkeypatch.setenv("MASTERY_STATE_EPOCH", "00000000-0000-0000-0000-000000000008")
        monkeypatch.setenv("MASTERY_STATE_PATH", str(state_path))
    for name in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[name]
    return importlib.import_module("app.main").app


@pytest.fixture
def real(monkeypatch):
    with TestClient(build_app(monkeypatch)) as c:
        yield c


def test_default_is_the_fixture(monkeypatch):
    with TestClient(build_app(monkeypatch, recommendations=None)) as c:
        assert c.get(CAPABILITIES, headers=HEADERS).json() == {**FIXTURE["capabilities"], "mock": True}
        assert "recommendations" in c.get("/health").json()["mock_profiles"]


def test_real_capabilities_and_health(real):
    reply = real.get(CAPABILITIES, headers=HEADERS)
    assert reply.status_code == 200 and reply.json() == FIXTURE["capabilities"]
    assert reply.json()["mock"] is False and reply.json()["model"] == {"name": "studygraph-rank", "version": "0.1.0"}
    health = real.get("/health").json()
    assert health["real_profiles"] == ["recommendations"]
    assert health["mock_profiles"] == ["index", "chat", "quiz", "mastery", "topics"]


def test_both_real_providers_together(monkeypatch, tmp_path):
    with TestClient(build_app(monkeypatch, mastery="real", state_path=tmp_path / "m.sqlite3")) as c:
        health = c.get("/health").json()
        assert health["real_profiles"] == ["mastery", "recommendations"]
        assert health["mock_profiles"] == ["index", "chat", "quiz", "topics"] and health["mock"] is True


def test_the_shared_fixture_is_the_real_rankers_output(real):
    reply = real.post(RANK, headers=HEADERS, json=FIXTURE["request"])
    assert reply.status_code == 200 and reply.json() == FIXTURE["response"]


def test_fresh_request_id_is_echoed_and_ranking_is_deterministic(real):
    req = {**FIXTURE["request"], "request_id": str(uuid.UUID(int=77))}
    first, second = (real.post(RANK, headers=HEADERS, json=req).json() for _ in range(2))
    assert first == second and first["request_id"] == req["request_id"]
    assert first["items"] == FIXTURE["response"]["items"]


def test_usage_1_is_answered_only_when_asked(real):
    from ai1_ce import ce_usage

    plain = real.post(RANK, headers=HEADERS, json=FIXTURE["request"])
    assert "X-StudyGraph-Usage-Profile" not in plain.headers
    asked = real.post(RANK, headers={**HEADERS, "X-StudyGraph-Usage-Profile": "studygraph.usage/1"},
                      json=FIXTURE["request"])
    assert asked.json() == plain.json()
    reported = ce_usage.reported_usage(asked.headers)  # what CE stores: model, version as prompt, a measured zero
    assert (reported.model, reported.prompt_version, reported.input_tokens, reported.output_tokens) == (
        "studygraph-rank", FIXTURE["response"]["model"]["version"], 0, 0)
    assert asked.headers["X-StudyGraph-Execution-Id"] == FIXTURE["request"]["request_id"]


def test_no_candidates_gives_no_items(real):
    req = {**FIXTURE["request"], "candidates": []}
    reply = real.post(RANK, headers=HEADERS, json=req)
    assert reply.status_code == 200 and reply.json()["items"] == []


def test_max_items_is_respected(real):
    reply = real.post(RANK, headers=HEADERS, json={**FIXTURE["request"], "max_items": 2})
    assert [i["candidate_id"] for i in reply.json()["items"]] == [i["candidate_id"] for i in FIXTURE["response"]["items"][:2]]


PROTOCOL_ONLY = {  # each passes the OpenAPI schema; only protocol.validate_request refuses it
    "two windows for one topic": lambda r: r["evidence"].append(dict(r["evidence"][0], evidence_id="e9")),
    "correct above window": lambda r: r["evidence"][0].update(correct=6),
    "repeated candidate id": lambda r: r["candidates"][1].update(candidate_id="c1"),
    "evidence id with trailing newline": lambda r: r["evidence"][0].update(evidence_id="e1\n"),
    "candidate id with trailing newline": lambda r: r["candidates"][0].update(candidate_id="c1\n"),
}


@pytest.mark.parametrize("name", PROTOCOL_ONLY)
def test_protocol_rules_beyond_the_schema_answer_422(real, name):
    req = copy.deepcopy(FIXTURE["request"])
    PROTOCOL_ONLY[name](req)
    reply = real.post(RANK, headers=HEADERS, json=req)
    assert reply.status_code == 422 and reply.json()["error"]["code"] == "invalid_request"


def test_schema_violations_answer_422(real):
    req = copy.deepcopy(FIXTURE["request"])
    req["candidates"][1]["url"] = "https://example.org"
    reply = real.post(RANK, headers=HEADERS, json=req)
    assert reply.status_code == 422 and reply.json()["error"] == {
        "code": "invalid_request", "message": "Request does not match the protocol schema.", "retryable": False}


@pytest.mark.parametrize("route,method", [(CAPABILITIES, "GET"), (RANK, "POST")])
def test_credentials_and_protocol_header(real, route, method):
    assert real.request(method, route, headers=headers(PROTOCOL, token="x" * 40)).status_code == 401
    assert real.request(method, route, headers=headers("studygraph.mastery/1")).status_code == 400


def test_shared_negative_vectors_are_rejected_by_the_response_check():
    sys.path.insert(0, str(ROOT / "services" / "ai-service"))
    from app.recommendations import protocol

    req = protocol.validate_request(copy.deepcopy(FIXTURE["request"]))
    protocol.check_response(req, FIXTURE["response"], "studygraph-rank", "0.1.0")
    for case in FIXTURE["invalid_responses"]:
        body = copy.deepcopy(FIXTURE["response"])
        parent = body
        for key in case["path"][:-1]:
            parent = parent[key]
        parent[case["path"][-1]] = case["value"]
        with pytest.raises(protocol.ProtocolError):
            protocol.check_response(req, body, "studygraph-rank", "0.1.0")
