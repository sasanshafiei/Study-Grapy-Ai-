"""Stored recommendations (revision 0014, app/recommendations/store.py): served items stored once per id, status
moved forward only by the student's own study events, nothing for other students or courses.

Runs on the disposable database through the real dashboard and study-event endpoints (tests/test_dashboard_api.py
fixtures); no AI service is involved (rule_based/1).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import text

from app.recommendations import store
from tests.m8_support import graded_attempt
from tests.test_dashboard_api import _link, client, course_setup, dash, post  # noqa: F401 - fixtures


def _weak_topic(s, world):
    kinetics = s["topics"][0]
    for correct in (False, False, True):
        graded_attempt(s["engine"], s["student"].id, s["course"], kinetics, correct=correct)
    lecture = world.document(s["course"], status="indexed", title="Lecture 4.pdf")
    _link(world, s["engine"], lecture, s["course"], kinetics)
    return kinetics, lecture


def _stored(world, user, course):
    with world.engine.connect() as connection:
        return connection.execute(text(
            "SELECT recommendation_key, basis, type, topic_id, target, reason, position, status, shown_at, clicked_at, "
            "dismissed_at FROM recommendations WHERE user_id = :u AND course_id = :c ORDER BY issued_at, position"),
            {"u": user.id, "c": course}).all()  # fmt: skip


def _event(kind, item):
    return {"client_event_id": str(uuid.uuid4()), "type": kind,
            "occurred_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "recommendation_id": item["id"], "recommendation_type": item["type"], "topic_id": item["topic_id"],
            "target_document_id": item["target"].get("document_id")}  # fmt: skip


def test_served_recommendations_are_stored_once_with_reason_and_target(client, course_setup, world):  # noqa: F811
    s = course_setup
    kinetics, lecture = _weak_topic(s, world)
    items = dash(client(), s["course"]).json()["recommendations"]["items"]
    for _ in range(3):  # repeated dashboard reads with the same evidence add nothing
        assert dash(client(), s["course"]).json()["recommendations"]["items"] == items

    rows = _stored(world, s["student"], s["course"])
    assert [(r.recommendation_key, r.type, r.position, r.status) for r in rows] == [
        (i["id"], i["type"], n, "issued") for n, i in enumerate(items, start=1)]
    assert all(r.basis == "rule_based/1" and r.topic_id == kinetics for r in rows)
    assert rows[0].reason == items[0]["reason"] and rows[1].target == items[1]["target"]
    assert rows[1].target["document_id"] == str(lecture)

    # New evidence gives new ids: stored as new rows, the earlier ones stay.
    graded_attempt(s["engine"], s["student"].id, s["course"], kinetics, correct=False)
    newer = dash(client(), s["course"]).json()["recommendations"]["items"]
    assert {i["id"] for i in newer}.isdisjoint({i["id"] for i in items})
    assert len(_stored(world, s["student"], s["course"])) == len(items) + len(newer)


def test_status_moves_forward_from_the_students_own_events_only(client, course_setup, world):  # noqa: F811
    s = course_setup
    _weak_topic(s, world)
    review, material = dash(client(), s["course"]).json()["recommendations"]["items"][:2]
    c = client(study_events_enabled=True)

    assert post(c, s["course"], [_event("recommendation_shown", review), _event("recommendation_shown", material)]
                ).status_code == 200  # fmt: skip
    assert post(c, s["course"], [_event("recommendation_opened", material)]).status_code == 200
    assert post(c, s["course"], [_event("recommendation_shown", material)]).status_code == 200  # never backwards
    assert post(c, s["course"], [_event("recommendation_dismissed", review)]).status_code == 200
    first, second = _stored(world, s["student"], s["course"])[:2]
    assert (first.status, second.status) == ("dismissed", "clicked")
    assert first.shown_at and first.dismissed_at and not first.clicked_at
    assert second.shown_at <= second.clicked_at and not second.dismissed_at

    # Another student cannot move it: the event is stored for them, nothing of the first student changes.
    other = world.user("student")
    world.enroll(other, s["course"])
    assert post(client(other, study_events_enabled=True), s["course"],
                [_event("recommendation_opened", review)]).status_code == 200  # fmt: skip
    assert _stored(world, other, s["course"]) == []
    assert _stored(world, s["student"], s["course"])[0].status == "dismissed"
    # A mismatched type, or an id that was never served, changes nothing.
    assert post(c, s["course"], [{**_event("recommendation_opened", review), "recommendation_type": "practice_quiz"}]
                ).status_code == 200  # fmt: skip
    assert _stored(world, s["student"], s["course"])[0].clicked_at is None


def test_professors_and_other_courses_store_nothing(client, course_setup, world):  # noqa: F811
    s = course_setup
    _weak_topic(s, world)
    assert dash(client(s["professor"]), s["course"]).status_code == 403
    dash(client(), s["other_course"])
    assert world.scalar("SELECT count(*) FROM recommendations WHERE course_id = :c", c=s["other_course"]) == 0
    assert world.scalar("SELECT count(*) FROM recommendations WHERE user_id = :u", u=s["professor"].id) == 0


def test_a_storage_failure_never_breaks_the_dashboard(client, course_setup, world, monkeypatch, caplog):  # noqa: F811
    s = course_setup
    _weak_topic(s, world)

    def broken(*args, **kwargs):
        raise RuntimeError("database gone")

    monkeypatch.setattr(store, "require_student", broken)
    response = dash(client(), s["course"])
    assert response.status_code == 200 and response.json()["recommendations"]["items"]
    assert world.scalar("SELECT count(*) FROM recommendations WHERE user_id = :u", u=s["student"].id) == 0
    assert "recommendations_not_stored" in caplog.text and "database gone" not in caplog.text


def test_the_schema_refuses_unknown_types_statuses_and_inconsistent_steps(course_setup, world):  # noqa: F811
    s = course_setup
    base = ("INSERT INTO recommendations (user_id, course_id, recommendation_key, basis, type, topic_id, target, reason, "
            "position, status, shown_at) VALUES (:u, :c, :k, 'rule_based/1', :type, :t, '{}', '{}', 1, :status, :shown)")
    params = {"u": s["student"].id, "c": s["course"], "t": s["topics"][0]}
    bad = [{"k": "0" * 16, "type": "advert", "status": "issued", "shown": None},
           {"k": "1" * 16, "type": "review_topic", "status": "shown", "shown": None},
           {"k": "XYZ", "type": "review_topic", "status": "issued", "shown": None},
           {"k": "2" * 16, "type": "review_topic", "status": "liked", "shown": None}]  # fmt: skip
    for row in bad:
        with s["engine"].connect() as connection:
            try:
                connection.execute(text(base), {**params, **row})
            except Exception as exc:  # noqa: BLE001
                assert "check constraint" in str(exc), row
            else:
                raise AssertionError(f"accepted {row}")
            finally:
                connection.rollback()
