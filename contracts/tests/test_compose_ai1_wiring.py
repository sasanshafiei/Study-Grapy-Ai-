"""Static checks of the AI-1 provider wiring in docker-compose.yml (no Docker needed)."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SERVICES = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
AI1_SECRETS = ("AI1_INDEXER_DATABASE_URL", "AI1_RETRIEVER_DATABASE_URL", "ANTHROPIC_API_KEY")
INTERPOLATION = re.compile(r"^\$\{([A-Z][A-Z0-9_]*):-([^}]*)\}$")


def unset_value(value: str) -> str:
    match = INTERPOLATION.match(value)
    assert match, value
    return match.group(2)


def test_ai1_stays_the_fixture_by_default():
    ai = SERVICES["ai-service"]
    assert unset_value(ai["environment"]["AI1_PROVIDER"]) == "fixture"
    assert unset_value(ai["build"]["args"]["AI1_REAL"]) == "0"
    assert unset_value(ai["environment"]["AI1_CHAT_SCOPES"]) == "class_only"


def test_ai1_credentials_come_from_the_untracked_env_and_reach_only_ai_service():
    for service, config in SERVICES.items():
        env = config.get("environment") or {}
        present = {name for name in AI1_SECRETS if name in env}
        if service == "ai-service":
            assert present == set(AI1_SECRETS)
            for name in AI1_SECRETS:  # never a default credential in the tracked file
                assert env[name] == f"${{{name}:-}}", name
        else:
            assert present == set(), service
            assert "ANTHROPIC" not in yaml.safe_dump(config), service
