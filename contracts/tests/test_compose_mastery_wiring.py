"""Static checks of the mastery wiring in docker-compose.yml (no Docker needed).

Which services receive the mastery pins and the pseudonym key, that delivery stays off in the tracked
file, and that what Compose passes for an unset .env lets every CE consumer start
(docs/ai-mastery-integration.md, "Configuration").
"""

import re
from pathlib import Path

import pytest
import yaml

from app.config import Settings
from app.mastery.pins import pins_of

ROOT = Path(__file__).resolve().parents[2]
SERVICES = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
PINS = (
    "MASTERY_MODEL_NAME", "MASTERY_MODEL_VERSION", "MASTERY_STATE_EPOCH",
    "MASTERY_PSEUDONYM_NAMESPACE", "MASTERY_PSEUDONYM_KEY",
)  # fmt: skip
CE_CONSUMERS = ("core-api", "worker-mastery", "worker-maintenance")
# Test values only: never a real key.
COMPLETE = {
    "MASTERY_MODEL_NAME": "studygraph-bkt", "MASTERY_MODEL_VERSION": "1.0.1-assist09",
    "MASTERY_STATE_EPOCH": "0b9e8f5e-1f3a-4c55-9d0a-6f1d2c3b4a59",
    "MASTERY_PSEUDONYM_NAMESPACE": "studygraph-compose-test", "MASTERY_PSEUDONYM_KEY": "k" * 48,
}  # fmt: skip
INTERPOLATION = re.compile(r"^\$\{([A-Z][A-Z0-9_]*):-([^}]*)\}$")


def environment(service: str) -> dict:
    env = SERVICES[service].get("environment") or {}
    assert isinstance(env, dict), f"{service}: use the mapping form, so merged pins stay visible"
    return env


def unset_value(value: str) -> str:
    """What Compose passes for `${VAR:-default}` while VAR is unset."""
    match = INTERPOLATION.match(value)
    assert match, value
    return match.group(2)


def test_pins_reach_exactly_the_ce_consumers():
    for service in SERVICES:
        present = {name for name in PINS if name in environment(service)}
        if service in CE_CONSUMERS:
            assert present == set(PINS), service
            for name in PINS:  # from the untracked .env, never a default in the tracked file
                assert environment(service)[name] == f"${{{name}:-}}", (service, name)
        elif service == "ai-service":
            assert present == {"MASTERY_STATE_EPOCH"}  # the same variable CE pins
        else:
            assert present == set(), service


def test_the_key_and_namespace_reach_no_other_service():
    for service, config in SERVICES.items():
        assert "env_file" not in config, f"{service}: a whole .env would pass the pseudonym key"
        if service not in CE_CONSUMERS:
            text = yaml.safe_dump(config)
            assert "MASTERY_PSEUDONYM_KEY" not in text and "MASTERY_PSEUDONYM_NAMESPACE" not in text, service


def test_delivery_and_the_real_provider_stay_off_in_the_tracked_file():
    for service in SERVICES:
        value = environment(service).get("MASTERY_DELIVERY_ENABLED")
        if service in ("worker-mastery", "worker-maintenance"):
            assert value == "false", service  # literal: activation is a reviewed override, not a .env toggle
        else:
            assert value in (None, "false"), service
    assert unset_value(environment("ai-service")["MASTERY_PROVIDER"]) == "fixture"
    assert unset_value(environment("ai-service")["RECOMMENDATIONS_PROVIDER"]) == "fixture"
    assert environment("core-api")["AI_RECOMMENDATIONS_ENABLED"] == "false"


def test_only_loopback_ports_are_published():
    for service, config in SERVICES.items():
        for port in config.get("ports") or []:
            assert isinstance(port, str) and port.startswith("127.0.0.1:"), (service, port)


def _apply(monkeypatch, service: str, values: dict[str, str] | None) -> None:
    for name, value in environment(service).items():
        if name.startswith("MASTERY_") or name == "AI_SERVICE_TOKEN":
            if isinstance(value, str) and value.startswith("${"):
                value = values.get(name, unset_value(value)) if values else unset_value(value)
            monkeypatch.setenv(name, value)


@pytest.mark.parametrize("service", CE_CONSUMERS)
def test_an_unset_env_starts_every_consumer_with_no_pins(monkeypatch, service):
    # Compose passes "" for every unset pin, the key included; that must not stop start-up.
    _apply(monkeypatch, service, None)
    assert pins_of(Settings()) is None


@pytest.mark.parametrize("service", CE_CONSUMERS)
def test_a_complete_env_gives_every_consumer_the_same_pins(monkeypatch, service):
    _apply(monkeypatch, service, COMPLETE)
    pins = pins_of(Settings())
    assert pins is not None and (pins.model_name, pins.model_version) == ("studygraph-bkt", "1.0.1-assist09")
    assert str(pins.state_epoch) == COMPLETE["MASTERY_STATE_EPOCH"] and "k" * 48 not in repr(pins)
