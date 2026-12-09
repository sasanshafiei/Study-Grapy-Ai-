"""Revision 0015 admin operations: adding an allowed site (POST /api/v1/admin/sources, audited) and LLM usage
(llm_usage rows from the shared AI client, GET /api/v1/admin/usage).

The first tests need no database; the others run against the disposable database. Chat calls go to the
raw-socket fake AI service (tests/fake_chat_service.py); nothing contacts a real provider or model.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import httpx
import pytest

from app import usage
from app.config import Settings, llm_price_table
from app.chat.protocol import ANSWER_PATH
from app.exams.generation import GENERATE_PATH as EXAM_PATH
from app.quiz.protocol import GENERATE_PATH as QUIZ_PATH
from app.recommendations.client import RANK_PATH
from app.topics.protocol import EXTRACT_PATH as TOPICS_PATH
from tests.fake_chat_service import TOKEN, FakeChatService, answer_for
from tests.test_chat_sessions import ask, done_of, grounded, scene  # noqa: F401 - fixtures

SITES = "/api/v1/admin/sources"
USAGE_HEADERS = ("X-StudyGraph-Usage-Profile: studygraph.usage/1\r\nX-StudyGraph-Execution-Id: exec-1\r\n"
                 "X-StudyGraph-Model: llama3.2:3b\r\nX-StudyGraph-Prompt-Version: chat/2\r\n"
                 "X-StudyGraph-Latency-Ms: 640\r\nX-StudyGraph-Input-Tokens: 1200\r\nX-StudyGraph-Output-Tokens: 85\r\n")


# --- no database ----------------------------------------------------------------------------------------------


def test_llm_prices_are_parsed_strictly_and_default_to_the_hosted_model():
    assert llm_price_table(" claude-haiku-5-5 = 0.10/0.50 , qwen3:4b=0/0,") == {
        "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")), "qwen3:4b": (Decimal("0"), Decimal("0"))}
    assert llm_price_table("") == {}
    for bad in ("x", "a=1", "a=1/2,a=3/4", "a=-1/2", "a=1/2.1234567", "=1/2", "a=1e3/2", "a b=1/2"):
        with pytest.raises(ValueError):
            llm_price_table(bad)
    default = llm_price_table(Settings(_env_file=None).llm_prices)
    assert default == {"claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50"))}
    with pytest.raises(ValueError):
        Settings(_env_file=None, llm_prices="claude-haiku-5-5=cheap")


def test_usage_features_are_the_clients_own_generative_paths():
    assert usage.FEATURES == {ANSWER_PATH: "chat", QUIZ_PATH: "quiz", EXAM_PATH: "exam", RANK_PATH: "recommendations",
                              TOPICS_PATH: "topics"}  # fmt: skip


def _headers(**changes) -> httpx.Headers:
    values = {"X-StudyGraph-Usage-Profile": "studygraph.usage/1", "X-StudyGraph-Model": "llama3.2:3b",
              "X-StudyGraph-Prompt-Version": "chat/2", "X-StudyGraph-Latency-Ms": "640",
              "X-StudyGraph-Input-Tokens": "1200", "X-StudyGraph-Output-Tokens": "85"}  # fmt: skip
    values.update(changes)
    return httpx.Headers([(k, v) for k, v in values.items() if v is not None])


def test_usage_headers_are_taken_only_complete_and_well_formed():
    assert usage.reported_usage(_headers()) == usage.Reported("llama3.2:3b", "chat/2", 1200, 85, 640)
    for bad in ({"X-StudyGraph-Usage-Profile": "studygraph.usage/2"}, {"X-StudyGraph-Model": None},
                {"X-StudyGraph-Input-Tokens": "-1"}, {"X-StudyGraph-Output-Tokens": "1e3"},
                {"X-StudyGraph-Latency-Ms": "0012"}, {"X-StudyGraph-Model": " padded"},
                {"X-StudyGraph-Prompt-Version": "x" * 101}, {"X-StudyGraph-Input-Tokens": "9" * 10},
                {"X-StudyGraph-Input-Tokens": "unknown"}, {"X-StudyGraph-Model": "a b"},
                {"X-StudyGraph-Model": "unknown"}, {"X-StudyGraph-Prompt-Version": "unknown"}):  # fmt: skip
        assert usage.reported_usage(_headers(**bad)) is None, bad
    repeated = httpx.Headers(list(_headers().multi_items()) + [("X-StudyGraph-Model", "other")])
    assert usage.reported_usage(repeated) is None


# --- allowed sites --------------------------------------------------------------------------------------------


@pytest.fixture
def admin(world):
    return world.user("admin")


def _create(api, user, body):
    return api.as_user(user).client.post(SITES, json=body)


def _audit(world, entity):
    return world.rows("SELECT action, entity_kind, operation_id, details, actor_id FROM admin_audit_events "
                      "WHERE entity_id = :e ORDER BY created_at, id", e=entity)  # fmt: skip


def test_an_admin_adds_an_allowed_site_once_lists_it_and_can_switch_it_off(api, world, admin):
    created = _create(api, admin, {"name": " Chemistry LibreTexts ", "domain": " Chem.LibreTexts.org. ",
                                   "licence": "CC BY-NC-SA 4.0"})  # fmt: skip
    assert created.status_code == 201, created.text
    site = created.json()
    world.sources.append(uuid.UUID(site["id"]))
    assert created.headers["cache-control"] == "no-store"
    assert {k: site[k] for k in ("kind", "name", "domain", "licence", "enabled", "provider", "courses", "last_run")} == {
        "kind": "website", "name": "Chemistry LibreTexts", "domain": "chem.libretexts.org", "licence": "CC BY-NC-SA 4.0",
        "enabled": True, "provider": None, "courses": 0, "last_run": None}  # fmt: skip
    (event,) = _audit(world, site["id"])
    assert (event["action"], event["entity_kind"], event["operation_id"], event["actor_id"]) == (
        "source_created", "source", None, admin.id)
    assert event["details"] == {"after": {"enabled": True, "kind": "website"}}  # no domain, name or URL
    listed = api.as_user(admin).client.get(SITES).json()["items"]
    assert [i for i in listed if i["id"] == site["id"]] == [{k: v for k, v in site.items() if k != "audit_event_id"}]

    again = _create(api, admin, {"name": "Other name", "domain": "CHEM.libretexts.org", "licence": "CC BY 4.0"})
    assert (again.status_code, again.json()["code"], again.json()["source_id"]) == (409, "source_exists", site["id"])
    assert len(_audit(world, site["id"])) == 1

    off = api.as_user(admin).client.put(f"{SITES}/{site['id']}/enabled", json={"enabled": False})
    assert off.status_code == 200 and off.json()["changed"] is True and off.json()["cancelled_runs"] == 0
    assert [e["action"] for e in _audit(world, site["id"])] == ["source_created", "source_disabled"]
    assert world.scalar("SELECT enabled FROM sources WHERE id = :s", s=site["id"]) is False
    repeat = api.as_user(admin).client.put(f"{SITES}/{site['id']}/enabled", json={"enabled": False})
    assert repeat.json()["changed"] is False and len(_audit(world, site["id"])) == 2


@pytest.mark.parametrize("body, code", [
    ({"name": "X", "domain": "https://openstax.org", "licence": "CC BY"}, "invalid_domain"),
    ({"name": "X", "domain": "openstax.org/books", "licence": "CC BY"}, "invalid_domain"),
    ({"name": "X", "domain": "openstax.org:443", "licence": "CC BY"}, "invalid_domain"),
    ({"name": "X", "domain": "localhost", "licence": "CC BY"}, "invalid_domain"),
    ({"name": "X", "domain": "10.0.0.1", "licence": "CC BY"}, "invalid_domain"),
    ({"name": "X", "domain": "*.example.org", "licence": "CC BY"}, "invalid_domain"),
    ({"name": "X", "domain": "wiki.internal", "licence": "CC BY"}, "invalid_domain"),
    ({"name": "X", "domain": "bücher.de", "licence": "CC BY"}, "invalid_domain"),
    ({"name": "X", "domain": 7, "licence": "CC BY"}, "invalid_domain"),
    ({"name": " ", "domain": "openstax.org", "licence": "CC BY"}, "invalid_fields"),
    ({"name": "a" * 101, "domain": "openstax.org", "licence": "CC BY"}, "invalid_fields"),
    ({"name": "two\nlines", "domain": "openstax.org", "licence": "CC BY"}, "invalid_fields"),
    ({"name": "X", "domain": "openstax.org", "licence": None}, "invalid_fields"),
    ({"name": "X", "domain": "openstax.org"}, "invalid_fields"),
    ({"name": "X", "domain": "openstax.org", "licence": "CC BY", "enabled": False}, "invalid_fields"),
])  # fmt: skip
def test_site_requests_are_validated_without_side_effects(api, world, admin, body, code):
    before = world.scalar("SELECT count(*) FROM sources WHERE kind = 'website'")
    response = _create(api, admin, body)
    assert (response.status_code, response.json()["code"]) == (422, code)
    assert world.scalar("SELECT count(*) FROM sources WHERE kind = 'website'") == before
    assert world.scalar("SELECT count(*) FROM admin_audit_events WHERE actor_id = :a", a=admin.id) == 0


def test_only_admins_add_sites(api, world):
    for role in ("professor", "student"):
        response = _create(api, world.user(role), {"name": "X", "domain": "openstax.org", "licence": "CC BY"})
        assert response.status_code == 403
    assert world.scalar("SELECT count(*) FROM sources WHERE kind = 'website' AND domain = 'openstax.org'") == 0


# --- LLM usage ------------------------------------------------------------------------------------------------


@pytest.fixture
def fake():
    service = FakeChatService().start()
    yield service
    service.stop()


@pytest.fixture
def chat(make_api, fake):
    def build(user, **overrides):
        settings = {"chat_enabled": True, "ai_service_url": fake.url, "ai_service_token": TOKEN,
                    "chat_read_timeout_seconds": 5, "chat_probe_deadline_seconds": 2,
                    "chat_answer_deadline_seconds": 4, **overrides}  # fmt: skip
        return make_api(settings_overrides=settings).as_user(user)

    return build


def _usage_rows(world, course):
    return world.rows("SELECT feature, outcome, http_status, latency_ms, model, prompt_version, input_tokens, "
                      "output_tokens, reported_latency_ms FROM llm_usage WHERE course_id = :c ORDER BY created_at",
                      c=course)  # fmt: skip


def test_each_chat_call_is_recorded_with_the_usage_it_reports(chat, fake, scene, world):  # noqa: F811
    fake.answer, fake.answer_headers = grounded(scene), USAGE_HEADERS
    course = scene["course"]
    not_recording = chat(scene["student"], llm_usage_enabled=False)
    assert done_of(ask(not_recording, course))["grounded"] is True  # nothing recorded, so nothing asked
    accepting = chat(scene["student"])  # usage/1 is on by default (decision 0006)
    fake.answer_headers = ""  # a provider that does not report usage
    assert done_of(ask(accepting, course))["grounded"] is True
    fake.answer_headers = USAGE_HEADERS
    assert done_of(ask(accepting, course))["grounded"] is True
    fake.answer = None  # the service answers 503
    assert ask(accepting, course).status_code == 200  # the stream reports the error
    fake.error_headers = USAGE_HEADERS  # a failure after LLM calls: its tokens are kept on the error row
    assert ask(accepting, course).status_code == 200

    asked = [r.headers.get("x-studygraph-usage-profile") for r in fake.requests if r.path == "/ai/v1/chat/answer"]
    assert asked == [None] + ["studygraph.usage/1"] * 4  # every recorded call asks
    first, second, failed, failed_reported = _usage_rows(world, course)
    assert (first["feature"], first["outcome"], first["http_status"], first["model"]) == ("chat", "ok", 200, None)
    assert {k: second[k] for k in ("model", "prompt_version", "input_tokens", "output_tokens", "reported_latency_ms")} == {
        "model": "llama3.2:3b", "prompt_version": "chat/2", "input_tokens": 1200, "output_tokens": 85,
        "reported_latency_ms": 640}  # fmt: skip
    assert (failed["outcome"], failed["http_status"], failed["model"]) == ("error", 503, None)
    assert (failed_reported["outcome"], failed_reported["http_status"], failed_reported["model"],
            failed_reported["input_tokens"]) == ("error", 503, "llama3.2:3b", 1200)  # fmt: skip
    assert all(row["latency_ms"] >= 0 for row in (first, second, failed, failed_reported))
    stored = world.scalar("SELECT count(*) FROM information_schema.columns WHERE table_name = 'llm_usage' "
                          "AND column_name IN ('user_id', 'question', 'answer', 'prompt')")  # fmt: skip
    assert stored == 0  # nothing about the student or the text


def test_recording_can_be_switched_off_and_a_failed_insert_never_breaks_the_answer(chat, fake, scene, world,  # noqa: F811
                                                                                 monkeypatch, caplog):  # fmt: skip
    fake.answer = grounded(scene)
    assert done_of(ask(chat(scene["student"], llm_usage_enabled=False), scene["course"]))["grounded"] is True
    assert _usage_rows(world, scene["course"]) == []

    monkeypatch.setattr(usage, "_INSERT", usage.text("INSERT INTO llm_usage (feature) VALUES ('nonsense')"))
    assert done_of(ask(chat(scene["student"]), scene["course"]))["grounded"] is True
    assert _usage_rows(world, scene["course"]) == []
    assert "llm_usage_not_recorded feature=chat" in caplog.text and "nonsense" not in caplog.text


def test_admins_read_the_usage_summary_per_feature_and_model(chat, fake, scene, world, make_api):  # noqa: F811
    fake.answer, fake.answer_headers = grounded(scene), USAGE_HEADERS
    api = chat(scene["student"])
    for _ in range(2):
        done_of(ask(api, scene["course"]))
    fake.answer = lambda r: answer_for(r, grounded=False)
    fake.answer_headers = ""
    done_of(ask(api, scene["course"]))
    world.execute("INSERT INTO llm_usage (feature, course_id, outcome, latency_ms, created_at) "
                  "VALUES ('quiz', :c, 'timeout', 30000, now() - interval '10 days')", c=scene["course"])  # fmt: skip

    admin = world.user("admin")
    reader = make_api(settings_overrides={}).as_user(admin).client
    body = reader.get("/api/v1/admin/usage").json()
    assert (body["days"], body["recording"], body["headers_accepted"]) == (7, True, True)
    chat_row = next(f for f in body["features"] if f["feature"] == "chat")
    assert chat_row["calls"] >= 3 and chat_row["ok"] >= 3 and chat_row["reported_calls"] >= 2
    assert chat_row["input_tokens"] >= 2400 and chat_row["latency_ms"]["max"] >= chat_row["latency_ms"]["avg"] >= 0
    model = next(m for m in body["models"] if m["model"] == "llama3.2:3b" and m["feature"] == "chat")
    assert model["prompt_version"] == "chat/2" and model["calls"] >= 2 and model["avg_latency_ms"] == 640
    month = reader.get("/api/v1/admin/usage", params={"days": 30}).json()
    assert any(f["feature"] == "quiz" and f["timeouts"] >= 1 for f in month["features"])

    # Cost (issue #68 point 6): the default prices only the hosted Claude model, so the local model is unpriced.
    chat_reported = chat_row["reported_calls"]
    assert chat_row["cost_usd"] == "0.000000" and chat_row["unpriced_calls"] == chat_reported
    assert model["cost_usd"] is None
    assert body["cost"]["currency"] == "USD" and body["cost"]["total_usd"] == "0.000000"
    assert body["cost"]["prices"] == [
        {"model": "claude-haiku-5-5", "input_per_mtok": "0.10", "output_per_mtok": "0.50"}]
    assert "llama3.2:3b" in body["cost"]["unpriced_models"] and body["cost"]["unpriced_calls"] >= chat_reported

    priced = make_api(settings_overrides={"llm_prices": "llama3.2:3b=1.00/2.00"}).as_user(admin).client
    cost = priced.get("/api/v1/admin/usage").json()
    chat_cost = next(f for f in cost["features"] if f["feature"] == "chat")
    expected = (Decimal(chat_cost["input_tokens"]) + 2 * Decimal(chat_cost["output_tokens"])) / 1_000_000
    assert Decimal(chat_cost["cost_usd"]) == expected and chat_cost["unpriced_calls"] == 0  # 1200 in + 85 out a call
    row = next(m for m in cost["models"] if m["model"] == "llama3.2:3b" and m["feature"] == "chat")
    assert Decimal(row["cost_usd"]) == (Decimal(row["input_tokens"]) + 2 * Decimal(row["output_tokens"])) / 1_000_000
    assert Decimal(cost["cost"]["total_usd"]) >= expected and "llama3.2:3b" not in cost["cost"]["unpriced_models"]

    for params in ({"days": 0}, {"days": 91}, {"days": "x"}, {"limit": 5}):
        assert reader.get("/api/v1/admin/usage", params=params).status_code == 422
    for role in ("professor", "student"):
        assert make_api().as_user(world.user(role)).client.get("/api/v1/admin/usage").status_code == 403
