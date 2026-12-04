"""D9 retention (decision 0003): deleting one learner's stream, and purging old epochs after a rotation."""

import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from conftest import EPOCH, ROOT, ce_protocol, fresh_app, headers, make_pins

from app.mastery import admin

PINS = make_pins()
COURSE = uuid.UUID(int=1)
ALICE, BOB = uuid.UUID(int=6), uuid.UUID(int=7)
TOPIC_A, TOPIC_B = uuid.UUID(int=0xA), uuid.UUID(int=0xB)
BASE = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=2)
OTHER_EPOCH = "00000000-0000-0000-0000-000000000009"


def events(topic, first, count):
    return [ce_protocol.BatchEvent(uuid.uuid4(), topic, seq, "mcq", "medium", seq % 2 == 1, 0, 1200,
                                   BASE + timedelta(minutes=seq)) for seq in range(first, first + count)]


def deliver(client, user, evs, pins=PINS):
    request = ce_protocol.build_request(uuid.uuid4(), user, COURSE, evs, pins)
    reply = client.post("/ai/v1/mastery/update", headers=headers(), json=request)
    assert reply.status_code == 200, reply.text
    return reply.json()


def delete_request(user, epoch=EPOCH, course_ref=None):
    return {"protocol": "studygraph.mastery/1", "request_id": str(uuid.uuid4()), "state_epoch": epoch,
            "course_ref": course_ref or PINS.course_ref(COURSE), "learner_ref": PINS.learner_ref(user, COURSE)}


def delete(client, user, **kwargs):
    return client.post("/ai/v1/mastery/delete", headers=headers(), json=delete_request(user, **kwargs))


def rows(state_path, epoch=None):
    conn = sqlite3.connect(state_path)
    try:
        where, args = ("WHERE epoch = ?", (epoch,)) if epoch else ("", ())
        return {table: conn.execute(f"SELECT COUNT(*) FROM {table} {where}", args).fetchone()[0]
                for table in ("topic_state", "applied_events")}
    finally:
        conn.close()


def test_delete_forgets_one_learner_in_one_course(client, state_path):
    deliver(client, ALICE, events(TOPIC_A, 1, 3))
    deliver(client, ALICE, events(TOPIC_B, 1, 2))
    deliver(client, BOB, events(TOPIC_A, 1, 1))
    reply = delete(client, ALICE)
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert body["deleted_topics"] == 2 and body["deleted_events"] == 5 and body["mock"] is False
    expected = delete_request(ALICE)
    assert {k: body[k] for k in ("protocol", "state_epoch", "course_ref", "learner_ref")} == {
        k: expected[k] for k in ("protocol", "state_epoch", "course_ref", "learner_ref")}
    assert rows(state_path) == {"topic_state": 1, "applied_events": 1}  # Bob is untouched


def test_delete_is_idempotent(client):
    deliver(client, ALICE, events(TOPIC_A, 1, 2))
    assert delete(client, ALICE).json()["deleted_events"] == 2
    again = delete(client, ALICE)
    assert again.status_code == 200 and (again.json()["deleted_topics"], again.json()["deleted_events"]) == (0, 0)
    never = delete(client, BOB)
    assert never.status_code == 200 and never.json()["deleted_events"] == 0


def test_after_a_delete_the_stream_starts_again_at_one(client):
    deliver(client, ALICE, events(TOPIC_A, 1, 3))
    delete(client, ALICE)
    body = deliver(client, ALICE, events(TOPIC_A, 1, 1))
    assert body["scores"][0]["attempts_seen"] == 1
    # Continuing the old numbering is the state-loss signal: CE must restart its cursor at 1.
    request = ce_protocol.build_request(uuid.uuid4(), BOB, COURSE, events(TOPIC_A, 1, 1), PINS)
    client.post("/ai/v1/mastery/update", headers=headers(), json=request)
    delete(client, BOB)
    resumed = ce_protocol.build_request(uuid.uuid4(), BOB, COURSE, events(TOPIC_A, 2, 1), PINS)
    reply = client.post("/ai/v1/mastery/update", headers=headers(), json=resumed).json()
    assert reply["scores"][0]["attempts_seen"] == 0 < reply["scores"][0]["through_seq"]


def test_delete_refuses_another_epoch_and_another_course(client, state_path):
    deliver(client, ALICE, events(TOPIC_A, 1, 2))
    wrong_epoch = delete(client, ALICE, epoch=OTHER_EPOCH)
    assert wrong_epoch.status_code == 409 and wrong_epoch.json()["error"]["code"] == "epoch_mismatch"
    wrong_course = delete(client, ALICE, course_ref="d" * 64)
    assert wrong_course.status_code == 409 and wrong_course.json()["error"]["code"] == "reference_conflict"
    assert rows(state_path) == {"topic_state": 1, "applied_events": 2}  # nothing deleted


@pytest.mark.parametrize("change", [
    lambda r: r.update(extra=True),
    lambda r: r.pop("learner_ref"),
    lambda r: r.update(learner_ref="A" * 64),
    lambda r: r.update(protocol="studygraph.mastery/2"),
])  # fmt: skip
def test_delete_validates_the_request(client, change):
    request = delete_request(ALICE)
    change(request)
    reply = client.post("/ai/v1/mastery/delete", headers=headers(), json=request)
    assert reply.status_code == 422 and reply.json()["error"]["code"] == "invalid_request"


def test_delete_needs_the_credential_and_the_protocol_header(client):
    request = delete_request(ALICE)
    assert client.post("/ai/v1/mastery/delete", headers=headers(token="x" * 40), json=request).status_code == 401
    assert client.post("/ai/v1/mastery/delete", headers=headers("studygraph.other/1"), json=request).status_code == 400


def test_deleted_learner_data_leaves_the_file(client, state_path):
    deliver(client, ALICE, events(TOPIC_A, 1, 3))
    deliver(client, BOB, events(TOPIC_A, 1, 1))
    ref = PINS.learner_ref(ALICE, COURSE).encode()
    delete(client, ALICE)
    for path in (state_path, state_path.with_name(state_path.name + "-wal")):
        if path.exists():
            assert ref not in path.read_bytes(), path.name


def test_shared_fixture_vectors_are_honest(client):
    fixture = json.loads((ROOT / "contracts/fixtures/mastery_delete.json").read_text(encoding="utf-8"))
    update = json.loads((ROOT / "contracts/fixtures/mastery.json").read_text(encoding="utf-8"))["request"]
    assert client.post("/ai/v1/mastery/update", headers=headers(), json=update).status_code == 200
    reply = client.post("/ai/v1/mastery/delete", headers=headers(), json=fixture["request"])
    assert reply.status_code == 200 and reply.json() == fixture["response"]


def test_purge_epochs_keeps_only_the_configured_epoch(client, state_path, monkeypatch, capsys):
    deliver(client, ALICE, events(TOPIC_A, 1, 2))
    with TestClient(fresh_app(monkeypatch, state_path, epoch=OTHER_EPOCH)) as rotated:
        deliver(rotated, ALICE, events(TOPIC_A, 1, 1), pins=make_pins(epoch=OTHER_EPOCH))
    assert rows(state_path, EPOCH)["applied_events"] == 2 and rows(state_path, OTHER_EPOCH)["applied_events"] == 1
    monkeypatch.setenv("MASTERY_STATE_EPOCH", OTHER_EPOCH)
    assert admin.main(["purge-epochs", "--keep", OTHER_EPOCH, "--yes", "--path", str(state_path)]) == 0
    out = capsys.readouterr().out
    assert f"purged epoch {EPOCH}: 1 topics, 2 events" in out and PINS.learner_ref(ALICE, COURSE) not in out
    assert rows(state_path, EPOCH) == {"topic_state": 0, "applied_events": 0}
    assert rows(state_path, OTHER_EPOCH)["applied_events"] == 1
    assert admin.main(["purge-epochs", "--keep", OTHER_EPOCH, "--yes", "--path", str(state_path)]) == 0
    assert "nothing to purge" in capsys.readouterr().out


@pytest.mark.parametrize("argv,message", [
    (["--keep", OTHER_EPOCH, "--yes"], "must equal MASTERY_STATE_EPOCH"),
    (["--keep", EPOCH], "add --yes"),
    (["--keep", "epoch-1", "--yes"], "canonical UUID"),
])  # fmt: skip
def test_purge_epochs_refuses_unsafe_calls(client, state_path, monkeypatch, capsys, argv, message):
    deliver(client, ALICE, events(TOPIC_A, 1, 2))
    monkeypatch.setenv("MASTERY_STATE_EPOCH", EPOCH)
    assert admin.main(["purge-epochs", *argv, "--path", str(state_path)]) == 2
    assert message in capsys.readouterr().err
    assert rows(state_path)["applied_events"] == 2


def test_purge_epochs_refuses_a_missing_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MASTERY_STATE_EPOCH", EPOCH)
    missing = tmp_path / "none.sqlite3"
    assert admin.main(["purge-epochs", "--keep", EPOCH, "--yes", "--path", str(missing)]) == 2
    assert not missing.exists()
