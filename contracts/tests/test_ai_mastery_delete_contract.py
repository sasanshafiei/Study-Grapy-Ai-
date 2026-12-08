"""Conformance of the mastery deletion operation (decision 0003, D9) in the shared document and fixture service.

CE's consumer is the departure hook (core-api app/mastery/retention.py): its request builder must
produce the published request and its validator must take the fixture's answer and refuse every
negative vector. AI-2's real provider is tested against the same fixture in
services/ai-service/tests/test_mastery_delete.py.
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

from app.mastery import retention
from app.mastery.pins import Pins
from app.mastery.protocol import ProtocolViolation

ROOT = Path(__file__).resolve().parents[2]
SPEC = yaml.safe_load((ROOT / "contracts" / "ai-service.openapi.yaml").read_text())
FIXTURE = json.loads((ROOT / "contracts" / "fixtures" / "mastery_delete.json").read_text())
UPDATE = json.loads((ROOT / "contracts" / "fixtures" / "mastery.json").read_text())["request"]
PROTOCOL = "studygraph.mastery/1"
DELETE, UPDATE_PATH = "/ai/v1/mastery/delete", "/ai/v1/mastery/update"
TOKEN = "fixture-only-test-credential-of-32-characters"
HEADERS = {"Authorization": "Bearer " + TOKEN, "X-StudyGraph-Protocol": PROTOCOL}
OP = SPEC["paths"][DELETE]["post"]
CAPABILITIES = json.loads((ROOT / "contracts" / "fixtures" / "mastery.json").read_text())["capabilities"]
REQUEST_SCHEMA = OP["requestBody"]["content"]["application/json"]["schema"]


def schema_of(status=200):
    response = OP["responses"][str(status)]
    if "$ref" in response:
        response = SPEC["components"]["responses"][response["$ref"].rsplit("/", 1)[1]]
    return response["content"]["application/json"]["schema"]


def check(schema, instance):
    Draft202012Validator({"components": SPEC["components"], **schema}, format_checker=FormatChecker()).validate(instance)


@pytest.fixture
def mock(monkeypatch):
    monkeypatch.setenv("AI_SERVICE_TOKEN", TOKEN)
    monkeypatch.delenv("MASTERY_PROVIDER", raising=False)
    module = importlib.util.spec_from_file_location("fixture_service", ROOT / "services/ai-service/app/main.py")
    service = importlib.util.module_from_spec(module)
    module.loader.exec_module(service)
    with TestClient(service.app) as client:
        yield client


def test_operation_describes_auth_headers_and_wire_types():
    assert OP.get("security", SPEC.get("security")) == [{"ServiceBearer": []}]
    params = {p["name"]: p for p in OP["parameters"]}
    assert params["X-StudyGraph-Protocol"]["required"] and params["X-StudyGraph-Protocol"]["schema"]["const"] == PROTOCOL
    assert "Idempotency-Key" not in params and OP["requestBody"]["required"]
    for status in (200, 400, 401, 409, 422, 503):
        assert schema_of(status)


def test_fixture_matches_the_schemas_and_names_the_published_stream():
    check(REQUEST_SCHEMA, FIXTURE["request"])
    check(schema_of(), FIXTURE["response"])
    for key in ("state_epoch", "course_ref", "learner_ref"):
        assert FIXTURE["request"][key] == UPDATE[key] == FIXTURE["response"][key]
    for key in FIXTURE["request"]:
        incomplete = {k: v for k, v in FIXTURE["request"].items() if k != key}
        with pytest.raises(ValidationError):
            check(REQUEST_SCHEMA, incomplete)
    with pytest.raises(ValidationError):
        check(REQUEST_SCHEMA, {**FIXTURE["request"], "user_id": str(UUID(int=6))})


def test_shared_negative_vectors_follow_their_schema_flag():
    for case in FIXTURE["invalid_responses"]:
        body = deepcopy(FIXTURE["response"])
        body[case["path"][0]] = case["value"]
        if case["schema_valid"]:  # identity echo: the consumer's own check
            check(schema_of(), body)
        else:
            with pytest.raises(ValidationError):
                check(schema_of(), body)


def test_mock_forgets_the_published_event(mock):
    assert mock.post(UPDATE_PATH, headers=HEADERS, json=UPDATE).status_code == 200
    reply = mock.post(DELETE, headers=HEADERS, json=FIXTURE["request"])
    assert reply.status_code == 200 and reply.json() == {**FIXTURE["response"], "mock": True}
    check(schema_of(), reply.json())
    again = mock.post(DELETE, headers=HEADERS, json={**FIXTURE["request"], "request_id": str(UUID(int=53))}).json()
    assert (again["deleted_topics"], again["deleted_events"]) == (0, 0)
    replay = mock.post(UPDATE_PATH, headers=HEADERS, json=UPDATE).json()
    assert replay["applied_event_ids"] == [UPDATE["events"][0]["event_id"]]  # applied afresh, not a duplicate


def test_mock_serves_only_the_published_stream_and_checks_credentials(mock):
    other = mock.post(DELETE, headers=HEADERS, json={**FIXTURE["request"], "learner_ref": "c" * 64})
    assert other.status_code == 422 and other.json()["error"]["code"] == "fixture_unavailable"
    for header, value, expected in (("Authorization", "Bearer incorrect", 401),
                                    ("X-StudyGraph-Protocol", "studygraph.other/2", 400)):
        resp = mock.post(DELETE, headers={**HEADERS, header: value}, json=FIXTURE["request"])
        assert resp.status_code == expected
        check(schema_of(expected), resp.json())
    resp = mock.post(DELETE, headers=HEADERS, json={k: v for k, v in FIXTURE["request"].items() if k != "protocol"})
    assert resp.status_code == 422
    check(schema_of(422), resp.json())


def ce_pins():
    return Pins(CAPABILITIES["model"]["name"], CAPABILITIES["model"]["version"], UUID(CAPABILITIES["state_epoch"]),
                "fixture-v1", b"public-conformance-example-key-0001")


def test_ce_builds_the_published_request():
    req = FIXTURE["request"]
    assert retention.build_delete_request(UUID(int=6), UUID(int=1), ce_pins(), UUID(req["request_id"])) == req


def test_ce_accepts_the_fixture_and_refuses_every_negative_vector():
    req = FIXTURE["request"]
    assert retention.validate_delete(deepcopy(FIXTURE["response"]), req) == (1, 1)
    for case in FIXTURE["invalid_responses"]:
        body = deepcopy(FIXTURE["response"])
        body[case["path"][0]] = case["value"]
        with pytest.raises(ProtocolViolation):
            retention.validate_delete(body, req)
    with pytest.raises(ProtocolViolation, match="mock_response"):
        retention.validate_delete({**FIXTURE["response"], "mock": True}, req)
