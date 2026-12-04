"""Operator commands for the provider's own state: read-only status and online backup."""

import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

from conftest import EPOCH, ce_protocol, headers, make_pins

from app.mastery import admin

PINS = make_pins()
COURSE = uuid.UUID(int=1)
BASE = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=2)


def deliver(client, user, topic, count):
    events = [ce_protocol.BatchEvent(uuid.uuid4(), topic, seq, "mcq", "medium", True, 0, 1200,
                                     BASE + timedelta(minutes=seq)) for seq in range(1, count + 1)]
    request = ce_protocol.build_request(uuid.uuid4(), user, COURSE, events, PINS)
    reply = client.post("/ai/v1/mastery/update", headers=headers(), json=request)
    assert reply.status_code == 200, reply.text
    return request["learner_ref"]


def populate(client):
    refs = [deliver(client, uuid.UUID(int=6), uuid.UUID(int=0xA), 3),
            deliver(client, uuid.UUID(int=6), uuid.UUID(int=0xB), 2),
            deliver(client, uuid.UUID(int=7), uuid.UUID(int=0xA), 1)]
    return set(refs)


def test_status_prints_aggregates_only(client, state_path, capsys):
    refs = populate(client)
    assert admin.main(["status", "--path", str(state_path)]) == 0
    out = capsys.readouterr().out
    assert f"epoch {EPOCH} (configured): 2 learner streams, 3 topics, 6 events" in out
    assert "0 topics on another parameter version" in out and "integrity: ok" in out
    assert "studygraph-bkt / 1.0.1-assist09" in out
    assert not any(ref in out for ref in refs)  # pseudonyms never printed
    assert str(uuid.UUID(int=0xA)) not in out  # nor topic ids


def test_status_is_read_only_and_refuses_a_missing_file(client, state_path, tmp_path, capsys):
    populate(client)
    before = state_path.read_bytes()
    assert admin.main(["status", "--path", str(state_path)]) == 0
    assert state_path.read_bytes() == before
    missing = tmp_path / "nothing.sqlite3"
    assert admin.main(["status", "--path", str(missing)]) == 2
    assert not missing.exists()
    assert "refused: no state file" in capsys.readouterr().err


def test_backup_is_a_complete_copy_while_the_service_runs(client, state_path, tmp_path, capsys):
    populate(client)
    out = tmp_path / "backups" / "state-1.sqlite3"
    assert admin.main(["backup", "--path", str(state_path), "--out", str(out)]) == 0
    assert "backup written" in capsys.readouterr().out
    query = "SELECT * FROM applied_events ORDER BY epoch, learner_ref, event_id"
    live, copy = sqlite3.connect(state_path), sqlite3.connect(out)
    try:
        assert copy.execute(query).fetchall() == live.execute(query).fetchall()
        assert copy.execute("SELECT * FROM topic_state ORDER BY 1, 2, 3").fetchall() == \
            live.execute("SELECT * FROM topic_state ORDER BY 1, 2, 3").fetchall()
        assert copy.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    finally:
        live.close()
        copy.close()
    assert not out.with_name(out.name + "-wal").exists()
    # The copy is inspectable with status, and the service keeps applying events afterwards.
    assert admin.main(["status", "--path", str(out)]) == 0
    assert "6 events" in capsys.readouterr().out
    deliver(client, uuid.UUID(int=8), uuid.UUID(int=0xA), 1)


def test_backup_never_overwrites(client, state_path, tmp_path, capsys):
    populate(client)
    out = tmp_path / "state-1.sqlite3"
    out.write_bytes(b"keep me")
    assert admin.main(["backup", "--path", str(state_path), "--out", str(out)]) == 2
    assert out.read_bytes() == b"keep me"
    assert "already exists" in capsys.readouterr().err


def test_status_flags_an_epoch_that_is_not_configured(client, state_path, monkeypatch, capsys):
    populate(client)
    monkeypatch.setenv("MASTERY_STATE_EPOCH", str(uuid.UUID(int=99)))
    assert admin.main(["status", "--path", str(state_path)]) == 0
    assert f"epoch {EPOCH} (NOT the configured epoch)" in capsys.readouterr().out
