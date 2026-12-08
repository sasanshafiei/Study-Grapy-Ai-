"""app/main.py wiring: fixture stays the default, AI1_PROVIDER=real never serves fixture output, AI-2 is independent."""

import importlib
import sys

import pytest
from fastapi.testclient import TestClient

from ai1_app import TOKEN, headers
from conftest import EPOCH

AI1_VARIABLES = ("AI1_INDEXER_DATABASE_URL", "AI1_RETRIEVER_DATABASE_URL", "ANTHROPIC_API_KEY",
                 "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE")
CAPABILITIES = {"index": "studygraph.index/1", "chat": "studygraph.chat/1", "quiz": "studygraph.quiz/1"}


def fresh_main(monkeypatch, **env):
    monkeypatch.setenv("AI_SERVICE_TOKEN", TOKEN)
    for name in ("AI1_PROVIDER", "MASTERY_PROVIDER", "RECOMMENDATIONS_PROVIDER", "TOPICS_PROVIDER", *AI1_VARIABLES):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    sys.modules.pop("app.main", None)
    return importlib.import_module("app.main")


@pytest.fixture(autouse=True)
def restore_main():
    yield
    sys.modules.pop("app.main", None)  # the next importer gets a default (fixture) app again


def test_fixture_mode_is_unchanged_by_default(monkeypatch):
    main = fresh_main(monkeypatch)
    client = TestClient(main.app)
    health = client.get("/health").json()
    assert health["real_profiles"] == [] and health["mock_profiles"] == ["index", "chat", "quiz", "mastery", "recommendations",
                                                                 "topics"]
    for profile, protocol in CAPABILITIES.items():
        assert client.get(f"/ai/v1/{profile}/capabilities", headers=headers(protocol)).json()["mock"] is True
    assert client.get("/ai/v1/exam/capabilities", headers=headers("studygraph.exam/1")).status_code == 404


def test_real_mode_without_configuration_fails_safe(monkeypatch):
    main = fresh_main(monkeypatch, AI1_PROVIDER="real")
    client = TestClient(main.app)
    health = client.get("/health").json()
    assert health["real_profiles"] == ["index", "chat", "quiz", "exam"] and health["mock_profiles"] == ["mastery", "recommendations", "topics"]
    for profile, protocol in {**CAPABILITIES, "exam": "studygraph.exam/1"}.items():
        reply = client.get(f"/ai/v1/{profile}/capabilities", headers=headers(protocol))
        assert reply.status_code == 503 and reply.json()["error"]["code"] == "unconfigured", profile
    reply = client.post("/ai/v1/chat/answer", json={}, headers=headers("studygraph.chat/1"))
    assert reply.status_code == 503 and "mock" not in reply.text
    assert client.get("/ai/v1/index/capabilities", headers=headers("studygraph.index/1", token="y" * 40)).status_code == 401


def test_ai1_and_ai2_switch_independently(monkeypatch, tmp_path):
    main = fresh_main(monkeypatch, AI1_PROVIDER="real", MASTERY_PROVIDER="real", MASTERY_STATE_EPOCH=EPOCH,
                      MASTERY_STATE_PATH=str(tmp_path / "m.sqlite3"), RECOMMENDATIONS_PROVIDER="real",
                      TOPICS_PROVIDER="real")
    client = TestClient(main.app)
    health = client.get("/health").json()
    assert health["real_profiles"] == ["mastery", "recommendations", "index", "chat", "quiz", "exam", "topics"]
    assert health["mock_profiles"] == [] and health["mock"] is False
    caps = client.get("/ai/v1/mastery/capabilities", headers=headers("studygraph.mastery/1")).json()
    assert caps["mock"] is False and caps["state_epoch"] == EPOCH
