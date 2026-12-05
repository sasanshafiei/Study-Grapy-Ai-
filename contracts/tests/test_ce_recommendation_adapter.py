"""CE recommendation adapter against AI-2's real ranker (decision 0003, D5).

- Parity: core-api's `app/recommendations/protocol.py` is a byte-identical copy of AI-2's validator, so CE
  applies exactly the response check AI-2 runs before it answers; both reject the shared negative vectors.
- End to end over HTTP (no socket: httpx.ASGITransport): CE's client probes and calls the ai-service app with
  RECOMMENDATIONS_PROVIDER=real; the request CE builds passes the shared schema and AI-2's request rules; the
  real ranker's reply passes CE's check and renders as model_ranked/1 from CE's own data only. The fixture
  service (mock: true) is refused.

The ai-service package is loaded under its own name (`ai_service_app`) because core-api's package is `app`.
"""

from __future__ import annotations

import copy
import importlib
import importlib.util
import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import anyio
import httpx
import pytest
import yaml
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import SecretStr

from app.config import Settings
from app.dashboard.materials import Material
from app.dashboard.recommendations import TopicEvidence
from app.mastery.pins import pins_of
from app.recommendations import adapter
from app.recommendations import protocol as ce_protocol
from app.recommendations.client import AiRecommendationClient

ROOT = Path(__file__).resolve().parents[2]
AI_APP = ROOT / "services" / "ai-service" / "app"
CE_PROTOCOL = ROOT / "services" / "core-api" / "app" / "recommendations" / "protocol.py"
SPEC = yaml.safe_load((ROOT / "contracts" / "ai-service.openapi.yaml").read_text())
FIXTURE = json.loads((ROOT / "contracts" / "fixtures" / "recommendations.json").read_text())
TOKEN = "contract-test-credential-of-at-least-32-chars"
NOW = datetime(2026, 12, 5, 9, tzinfo=timezone.utc)
SETTINGS = dict(
    ai_service_url="http://ai-service:8000", ai_service_token=SecretStr(TOKEN), ai_recommendations_enabled=True,
    mastery_model_name="studygraph-bkt", mastery_model_version="1.0.1-assist09",
    mastery_state_epoch="0b9e8f5e-1f3a-4c55-9d0a-6f1d2c3b4a59", mastery_pseudonym_namespace="studygraph-contract",
    mastery_pseudonym_key=SecretStr("k" * 48),
)  # fmt: skip


def load_ai_service(monkeypatch, provider: str):
    monkeypatch.setenv("AI_SERVICE_TOKEN", TOKEN)
    monkeypatch.setenv("RECOMMENDATIONS_PROVIDER", provider)
    for name in ("MASTERY_PROVIDER", "AI1_PROVIDER", "MASTERY_PARAMS_PATH"):
        monkeypatch.delenv(name, raising=False)
    for name in [m for m in sys.modules if m == "ai_service_app" or m.startswith("ai_service_app.")]:
        del sys.modules[name]
    spec = importlib.util.spec_from_file_location("ai_service_app", AI_APP / "__init__.py",
                                                  submodule_search_locations=[str(AI_APP)])  # fmt: skip
    package = importlib.util.module_from_spec(spec)
    sys.modules["ai_service_app"] = package
    spec.loader.exec_module(package)
    return importlib.import_module("ai_service_app.main").app


def client_for(app) -> AiRecommendationClient:
    return AiRecommendationClient(Settings(**SETTINGS), transport=httpx.ASGITransport(app=app))


def topic(n: int, name: str, attempts: int, window: int, correct: int) -> TopicEvidence:
    ids = tuple(uuid.uuid4() for _ in range(window))
    return TopicEvidence(uuid.UUID(int=100 + n), name, attempts, window, correct, ids, NOW if attempts else None)


def prediction(mastery: float, through: int) -> dict:
    return {"kind": "model", "mastery": mastery, "model": {"name": "studygraph-bkt", "version": "1.0.1-assist09"},
            "through_seq": through, "pending_events": 0, "stale": False, "received_at": "2026-12-05T09:00:00Z",
            "next_review_at": "2026-12-06T09:00:00Z"}  # fmt: skip


def course() -> adapter.RankingInput:
    weak = topic(1, "Kinetics", 5, 5, 1)  # 1 of 5: very weak
    shaky = topic(2, "Equilibrium", 8, 8, 6)  # recent fine, prediction low
    strong = topic(3, "Gases", 10, 10, 10)
    fresh = topic(4, "Acids", 0, 0, 0)
    lecture = Material(uuid.UUID(int=501), "Lecture 4.pdf", "class", 3)
    page = Material(uuid.UUID(int=502), "Reaction rate", "external", 1, "https://en.wikipedia.org/wiki/Reaction_rate",
                    "CC BY-SA 4.0", "wikipedia")  # fmt: skip
    intro = Material(uuid.UUID(int=503), "Lecture 1.pdf", "class", 5)
    return adapter.RankingInput(
        uuid.UUID(int=1), uuid.UUID(int=2), (weak, shaky, strong, fresh),
        {shaky.topic_id: prediction(0.2, 8), strong.topic_id: prediction(0.99, 10)},
        {weak.topic_id: lecture, fresh.topic_id: intro}, {weak.topic_id: page}, True,
    )  # fmt: skip


# --- parity -----------------------------------------------------------------------------------------------------


def test_ce_uses_ai2s_validator_byte_for_byte():
    assert CE_PROTOCOL.read_bytes() == (AI_APP / "recommendations" / "protocol.py").read_bytes()


def test_both_copies_judge_the_shared_vectors_alike(monkeypatch):
    load_ai_service(monkeypatch, "fixture")
    ai_protocol = importlib.import_module("ai_service_app.recommendations.protocol")
    request = copy.deepcopy(FIXTURE["request"])
    for module in (ce_protocol, ai_protocol):
        module.validate_request(request)
        module.check_response(request, FIXTURE["response"], "studygraph-rank", "0.1.0")
    for case in FIXTURE["invalid_responses"]:
        body = copy.deepcopy(FIXTURE["response"])
        parent = body
        for key in case["path"][:-1]:
            parent = parent[key]
        parent[case["path"][-1]] = case["value"]
        for module in (ce_protocol, ai_protocol):
            with pytest.raises(module.ProtocolError):
                module.check_response(request, body, "studygraph-rank", "0.1.0")


# --- end to end with the real ranker ----------------------------------------------------------------------------------


def test_ce_request_real_ranker_and_model_ranked_rendering(monkeypatch):
    client = client_for(load_ai_service(monkeypatch, "real"))
    inp = course()
    rank_op = SPEC["paths"]["/ai/v1/recommendations/rank"]["post"]
    schema = rank_op["requestBody"]["content"]["application/json"]["schema"]
    validator = Draft202012Validator({"components": SPEC["components"], **schema}, format_checker=FormatChecker())

    async def run():
        caps = await client.capabilities()
        assert caps.ready, caps.reason
        request = adapter.build_request(inp, pins_of(Settings(**SETTINGS)), caps)
        validator.validate(request.body)  # the shared schema
        reply = await client.rank(adapter.encode(request.body))
        return request, reply

    request, reply = anyio.run(run)
    assert reply["mock"] is False and reply["model"] == {"name": "studygraph-rank", "version": "0.1.0"}
    items = adapter.check_reply(request, reply)
    result = adapter.render(request, items, set(request.candidates))
    assert result["basis"] == "model_ranked/1" and 1 <= len(result["items"]) <= 6
    shown = [(i["topic_name"], i["type"], i["reason"]["code"]) for i in result["items"]]
    assert shown[0] == ("Kinetics", "review_topic", "low_recent_accuracy")  # very weak: review first
    assert ("Equilibrium", "practice_quiz", "low_prediction") in shown  # the prediction alone makes it weak
    assert all(name != "Gases" for name, _, _ in shown)  # strong topics are not recommended
    assert ("Acids", "practice_quiz", "not_practised") in shown
    sent = {c["candidate_id"]: c for c in request.body["candidates"]}
    for item, rendered in zip(items, result["items"]):
        cand = sent[item["candidate_id"]]
        assert rendered["type"] == cand["type"] and rendered["topic_id"] == cand["topic_id"]
        if "document_id" in cand:
            assert rendered["target"]["document_id"] == cand["document_id"]
    lecture = next(i for i in result["items"] if i["type"] == "class_material")
    assert lecture["target"] == {"kind": "document", "document_id": str(uuid.UUID(int=501)), "title": "Lecture 4.pdf",
                                 "origin": "class", "url": None, "licence": None, "provider": None}  # fmt: skip


def test_the_fixture_service_is_refused(monkeypatch):
    client = client_for(load_ai_service(monkeypatch, "fixture"))
    caps = anyio.run(client.capabilities)
    assert (caps.ready, caps.reason) == (False, "mock_service")
