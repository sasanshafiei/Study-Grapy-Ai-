"""CE1-MASTERY-3: development practice quizzes (app.seed.practice).

The packaged bank and the command's guards need no database. On the disposable database: dry run,
idempotency, who may get a quiz, the migration 0006 rules, and answers through the real attempts
route reaching the mastery outbox (one event per graded attempt, nothing else invented).
"""

from __future__ import annotations

import json
from importlib import resources
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError

from app.migration_safety import REQUIRE_COMMENT_ENV
from app.seed import admin, demo, practice
from tests.test_quiz_api import answer, keys_in

ROUND_1 = ("Stoichiometry", "Chemical equilibrium")


# --- the packaged bank and the guards (no database) -----------------------------------------------------------


def test_packaged_bank_covers_the_demo_topics_in_four_rounds():
    bank = practice.load_bank()
    assert list(bank) == admin._topic_names(None)  # the demo seed's placeholder topics, in order
    assert practice.round_count(bank) == 4
    used = []
    for number in range(1, 5):
        topics, questions = practice.round_plan(bank, number)
        assert len(topics) == 2 and len(questions) == 10
        assert [q.topic for q in questions] == [topics[0], topics[1]] * 5  # interleaved
        used += questions
    assert sorted(map(id, used)) == sorted(id(q) for qs in bank.values() for q in qs)  # each question once
    assert practice.round_plan(bank, 1)[0] == ROUND_1
    assert len({q.key for q in used if q.qtype == "mcq"}) >= 3  # the key is not always in one position
    for number in (0, 5):
        with pytest.raises(ValueError):
            practice.round_plan(bank, number)


def _bank(change) -> bytes:
    data = json.loads(resources.files("app.seed").joinpath(practice.BANK_FILE).read_bytes())
    change(data)
    return json.dumps(data).encode()


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.update(format="other/1"),
        lambda d: d["topics"]["Stoichiometry"][0].update(answer=4),
        lambda d: d["topics"]["Stoichiometry"][0].update(answer=True),
        lambda d: d["topics"]["Stoichiometry"][1].update(answer="true"),
        lambda d: d["topics"]["Stoichiometry"][0].update(qtype="short"),
        lambda d: d["topics"]["Stoichiometry"][0].update(stem=" "),
        lambda d: d["topics"]["Stoichiometry"][0].update(choices=["only one"], answer=0),
        lambda d: d["topics"]["Stoichiometry"].pop(),
        lambda d: d["topics"].pop("Thermochemistry"),
    ],
)
def test_a_malformed_bank_is_refused(change):
    with pytest.raises(ValueError):
        practice.load_bank(_bank(change))


def test_the_command_refuses_before_touching_the_database(capsys):
    argv = ["practice-quiz", "--database", "x", "--student-email", "s@example.test", "--round"]
    assert admin.main([*argv, "1"], {}) == 1  # no ENVIRONMENT
    assert "ENVIRONMENT" in capsys.readouterr().err
    assert admin.main([*argv, "5"], {"ENVIRONMENT": "development"}) == 1
    assert "between 1 and 4" in capsys.readouterr().err
    refused = (None, "", "studygraph-production", "studygraph-disposable-dev:short",  # no marker, wrong, short token
               "studygraph-disposable:" + "a" * 32)  # no kind
    for marker in refused:
        environ = {"ENVIRONMENT": "development"} | ({} if marker is None else {REQUIRE_COMMENT_ENV: marker})
        assert admin.main([*argv, "1"], environ) == 1  # not marked disposable
        assert "marked disposable" in capsys.readouterr().err
    marked = {"ENVIRONMENT": "development", REQUIRE_COMMENT_ENV: "studygraph-disposable-dev:" + "a" * 32}
    assert admin.main([*argv, "1"], marked) == 1  # no DATABASE_URL
    assert "DATABASE_URL" in capsys.readouterr().err


# --- on the disposable database ---------------------------------------------------------------------------------


@pytest.fixture
def environ(disposable_target):
    return {
        "DATABASE_URL": disposable_target.url.render_as_string(hide_password=False),
        "MIGRATIONS_REQUIRE_DATABASE_COMMENT": disposable_target.marker,
        "ENVIRONMENT": "test",
    }


def email_of(world, user_id) -> str:
    return world.scalar("SELECT email FROM users WHERE id = :u", u=user_id)


@pytest.fixture
def course(world):
    """The demo course's shape (join code, placeholder topics, an enrolled student), owned by this test's world."""
    professor = world.user("professor")
    course_id = world.course(professor, code=demo.COURSE_CODE, join_code=demo.COURSE_JOIN_CODE)
    topics = {name: world.topic(course_id, name) for name in admin._topic_names(None)}
    student = world.user("student")
    world.enroll(student, course_id)
    return SimpleNamespace(id=course_id, topics=topics, professor=professor, student=student,
                           email=email_of(world, student.id))  # fmt: skip


def run(environ, email, number, *extra, capsys):
    database = environ["DATABASE_URL"].rsplit("/", 1)[1].split("?", 1)[0]
    argv = ["practice-quiz", "--database", database, "--student-email", email, "--round", str(number), *extra]
    code = admin.main(argv, environ)
    out = capsys.readouterr()
    return code, out.out, out.err


def counts(world, course_id) -> dict:
    tables = ("quiz_sessions", "questions", "quiz_items", "attempts", "topic_practice_stats", "mastery_outbox",
              "mastery_scores")  # fmt: skip
    return {t: world.scalar(f"SELECT count(*) FROM {t} WHERE course_id = :c", c=course_id) for t in tables}


def test_only_the_database_carrying_the_marker_is_written(course, environ, world, capsys):
    before = counts(world, course.id)
    unmarked = {k: v for k, v in environ.items() if k != REQUIRE_COMMENT_ENV}
    code, _, err = run(unmarked, course.email, 1, capsys=capsys)  # the right database, but not claimed disposable
    assert code == 1 and "marked disposable" in err
    other = {**environ, REQUIRE_COMMENT_ENV: "studygraph-disposable-test:" + "0" * 32}  # this database is not it
    code, _, err = run(other, course.email, 1, capsys=capsys)
    assert code == 1 and "COMMENT" in err
    assert counts(world, course.id) == before


def test_dry_run_writes_nothing(course, environ, world, capsys):
    before = counts(world, course.id)
    code, out, _ = run(environ, course.email, 1, "--dry-run", capsys=capsys)
    assert code == 0 and "would create" in out and "dry run: nothing written" in out
    assert counts(world, course.id) == before


def test_a_round_is_one_labelled_ready_quiz_created_once(course, environ, world, capsys):
    code, out, _ = run(environ, course.email, 1, capsys=capsys)
    assert code == 0 and "created" in out
    [session] = world.rows("SELECT * FROM quiz_sessions WHERE user_id = :u", u=course.student.id)
    assert (session["status"], session["protocol"], session["service"]) == ("ready", practice.PROTOCOL, practice.SERVICE)
    assert (session["requested_count"], session["scope"]) == (10, "class_only")
    assert session["requested_topic_ids"] == [course.topics[name] for name in ROUND_1]
    questions = world.rows(
        "SELECT q.topic_id, q.status, q.purpose, q.generation, q.citations, q.generated_for_user_id "
        "FROM quiz_items i JOIN questions q ON q.id = i.question_id WHERE i.session_id = :s ORDER BY i.position",
        s=session["id"],
    )
    assert len(questions) == 10 and {(q["status"], q["purpose"]) for q in questions} == {("generated", "practice")}
    assert {q["generated_for_user_id"] for q in questions} == {course.student.id}
    assert all(q["generation"]["protocol"] == practice.PROTOCOL and q["generation"]["service"] == practice.SERVICE
               and q["citations"] == [practice.CITATION_MARKER] for q in questions)  # fmt: skip
    after = counts(world, course.id)
    assert (after["attempts"], after["mastery_outbox"], after["mastery_scores"]) == (0, 0, 0)  # nothing simulated

    code, out, _ = run(environ, course.email, 1, capsys=capsys)
    assert code == 0 and "exists" in out and str(session["id"]) in out and counts(world, course.id) == after
    with pytest.raises(IntegrityError, match="immutable"):  # the migration 0006 rules still hold
        world.execute("UPDATE questions SET text = 'changed' WHERE generated_by_session_id = :s", s=session["id"])


@pytest.mark.parametrize("who", ["unknown", "professor", "disabled", "not_enrolled"])
def test_only_an_active_enrolled_student_gets_a_quiz(course, environ, world, capsys, who):
    if who == "unknown":
        email = "nobody@example.test"
    elif who == "professor":
        email = email_of(world, course.professor.id)
    elif who == "disabled":
        disabled = world.user("student", status="disabled")
        world.enroll(disabled, course.id)
        email = email_of(world, disabled.id)
    else:
        email = email_of(world, world.user("student").id)
    before = counts(world, course.id)
    code, _, err = run(environ, email, 1, capsys=capsys)
    assert code == 1 and "nothing was written" in err and counts(world, course.id) == before


def test_missing_topics_and_a_quiz_in_generation_are_refused(course, environ, world, capsys):
    world.execute(
        "INSERT INTO quiz_sessions (user_id, course_id, status, idempotency_key, request_fingerprint, "
        "requested_topic_ids, requested_count, difficulty, scope, attempt_token, lease_expires_at) VALUES "
        "(:u, :c, 'generating', gen_random_uuid(), repeat('a', 64), ARRAY[CAST(:t AS uuid)], 1, 'easy', "
        "'class_only', gen_random_uuid(), now() + interval '1 minute')",
        u=course.student.id, c=course.id, t=course.topics["Stoichiometry"],
    )  # fmt: skip
    code, _, err = run(environ, course.email, 1, capsys=capsys)
    assert code == 1 and "being generated" in err
    world.execute("DELETE FROM topics WHERE id = :t", t=course.topics["Thermochemistry"])
    code, _, err = run(environ, course.email, 2, capsys=capsys)
    assert code == 1 and "Thermochemistry" in err
    assert world.scalar("SELECT count(*) FROM quiz_sessions WHERE user_id = :u", u=course.student.id) == 1


def test_answers_are_graded_by_the_real_route_and_reach_the_mastery_outbox(course, environ, world, make_api, capsys):
    assert run(environ, course.email, 1, capsys=capsys)[0] == 0
    quiz_id = world.scalar("SELECT id FROM quiz_sessions WHERE user_id = :u", u=course.student.id)
    api = make_api(settings_overrides={"quiz_enabled": True, "quiz_generation_enabled": False}).as_user(course.student)
    view = api.client.get(f"/api/v1/courses/{course.id}/quizzes/{quiz_id}")
    assert view.status_code == 200, view.text
    assert not keys_in(view.json()) & {"answer_key", "explanation", "citations", "generation", "grading_method"}
    questions = view.json()["questions"]
    assert len(questions) == 10

    chosen = []
    for index, question in enumerate(questions):
        key = world.scalar("SELECT answer_key ->> 'choice_id' FROM questions WHERE id = :q", q=question["id"])
        choice = key if index % 3 else next(c["id"] for c in question["choices"] if c["id"] != key)
        response = answer(api, course.id, quiz_id, question["id"], choice)
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["correct"] is (choice == key) and (body["citations"], body["citations_omitted"]) == ([], 1)
        assert body["mastery"]["method"] == "cumulative_accuracy/1"  # the baseline; no model output
        chosen.append(choice)

    events = world.rows(
        "SELECT o.topic_id, o.topic_seq, o.status, a.stats_attempts FROM mastery_outbox o "
        "JOIN attempts a ON a.id = o.event_id WHERE o.user_id = :u ORDER BY o.topic_id, o.topic_seq",
        u=course.student.id,
    )
    assert len(events) == 10 and all(e["topic_seq"] == e["stats_attempts"] for e in events)
    assert {e["status"] for e in events} == {"pending"}  # delivery is off: events wait in the outbox
    for name in ROUND_1:
        assert [e["topic_seq"] for e in events if e["topic_id"] == course.topics[name]] == [1, 2, 3, 4, 5]
    replay = answer(api, course.id, quiz_id, questions[0]["id"], chosen[0])
    assert replay.status_code == 200 and replay.json()["replayed"] is True
    assert counts(world, course.id)["mastery_outbox"] == 10 and counts(world, course.id)["mastery_scores"] == 0
