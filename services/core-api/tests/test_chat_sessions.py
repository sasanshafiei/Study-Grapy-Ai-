"""Persistent chat history and feedback (revision 0014, app/chat/sessions.py, docs/chat-history.md).

The first test needs no database; the others run the real chat endpoint against the disposable database and
the raw-socket fake AI service (tests/fake_chat_service.py), like tests/test_chat_api.py.
"""

from __future__ import annotations

import uuid

import pytest

from app.chat.protocol import Limits, build_request
from app.config import Settings
from tests.fake_chat_service import TOKEN, FakeChatService, answer_for
from tests.test_chat_api import LECTURE, QUOTE, events, only_error

COURSE = uuid.uuid4()


def test_history_is_off_by_default_and_the_published_request_is_unchanged():
    assert Settings().chat_history_exchanges == 0
    request = build_request(uuid.uuid4(), COURSE, "class_only", "Q?", Limits(8000, 16, 16), [])
    assert "history" not in request


@pytest.fixture
def fake():
    service = FakeChatService().start()
    yield service
    service.stop()


@pytest.fixture
def scene(world):
    professor = world.user("professor", name="Prof. Ada")
    student, other = world.user("student"), world.user("student")
    course = world.course(professor, "Chemistry", code="CHEM 101")
    second = world.course(professor, "Physics", code="PHYS 101")
    for user in (student, other):
        world.enroll(user, course)
    world.enroll(student, second)
    document = world.document(course, status="indexed", title="Lecture 04 - Stoichiometry.pdf")
    chunk = world.chunk(document, course, LECTURE, locator={"page": 12})
    topic = world.topic(course, "Stoichiometry")
    return {"world": world, "professor": professor, "student": student, "other": other, "course": course,
            "second": second, "document": document, "chunk": chunk, "topic": topic}  # fmt: skip


@pytest.fixture
def chat_api(make_api, fake):
    def build(user, **overrides):
        settings = {"chat_enabled": True, "ai_service_url": fake.url, "ai_service_token": TOKEN,
                    "chat_read_timeout_seconds": 5, "chat_probe_deadline_seconds": 2,
                    "chat_answer_deadline_seconds": 4, **overrides}  # fmt: skip
        return make_api(settings_overrides=settings).as_user(user)

    return build


def grounded(scene, text="The limiting reactant caps the product [1]."):
    citation = {"marker": 1, "chunk_id": str(scene["chunk"]), "document_id": str(scene["document"]),
                "origin": "class", "quote": QUOTE}  # fmt: skip
    return lambda r: answer_for(r, answer=text, citations=[citation], topic_ids=[str(scene["topic"])])


def ask(api, course, question="What limits the yield?", **extra):
    return api.client.post(f"/api/v1/courses/{course}/chat", json={"question": question, "scope": "class_only", **extra},
                           headers={"Accept": "text/event-stream"})  # fmt: skip


def done_of(response) -> dict:
    (done,) = [payload for event, payload in events(response) if event == "done"]
    return done


def sessions_of(api, course, **params):
    return api.client.get(f"/api/v1/courses/{course}/chat/sessions", params=params)


def messages_of(api, course, session, **params):
    return api.client.get(f"/api/v1/courses/{course}/chat/sessions/{session}/messages", params=params)


def rate(api, course, message, rating):
    return api.client.put(f"/api/v1/courses/{course}/chat/messages/{message}/feedback", json={"rating": rating})


def count(world, sql, **params) -> int:
    return world.scalar(f"SELECT count(*) FROM {sql}", **params)


# --- storage -------------------------------------------------------------------------------------------------------


def test_a_verified_answer_is_stored_with_its_question_and_listed_for_its_owner(chat_api, fake, scene):
    fake.answer = grounded(scene)
    api = chat_api(scene["student"])

    done = done_of(ask(api, scene["course"]))

    assert uuid.UUID(done["id"]) and uuid.UUID(done["session_id"]) and done["feedback"] is None
    (item,) = sessions_of(api, scene["course"]).json()["items"]
    assert item["id"] == done["session_id"] and item["title"] == "What limits the yield?" and item["message_count"] == 2
    listed = messages_of(api, scene["course"], done["session_id"])
    assert listed.status_code == 200 and listed.headers["cache-control"] == "no-store"
    question, answer = listed.json()["items"]
    assert question == {"id": question["id"], "role": "user", "text": "What limits the yield?", "citations": [],
                        "grounded": None, "used_web": False, "scope": "class_only", "topic_ids": [],
                        "created_at": question["created_at"], "feedback": None}  # fmt: skip
    assert answer == {key: done[key] for key in answer}  # exactly what the stream delivered
    assert answer["citations"][0]["snippet"] == QUOTE and answer["topic_ids"] == [str(scene["topic"])]


def test_a_follow_up_continues_the_conversation_and_sends_stored_history(chat_api, fake, scene):
    fake.answer = grounded(scene)
    api = chat_api(scene["student"], chat_history_exchanges=2)

    first = done_of(ask(api, scene["course"], "What is a limiting reactant?"))
    second = done_of(ask(api, scene["course"], "Why does it matter?"))
    explicit = done_of(ask(api, scene["course"], "And in a titration?", session_id=first["session_id"]))

    assert first["session_id"] == second["session_id"] == explicit["session_id"]
    payloads = [r.json() for r in fake.requests if r.path == "/ai/v1/chat/answer"]
    assert "history" not in payloads[0]
    assert payloads[1]["history"] == [{"role": "user", "text": "What is a limiting reactant?"},
                                      {"role": "assistant", "text": first["text"]}]  # fmt: skip
    assert [t["text"] for t in payloads[2]["history"] if t["role"] == "user"] == [
        "What is a limiting reactant?", "Why does it matter?"]
    assert len(messages_of(api, scene["course"], first["session_id"]).json()["items"]) == 6
    # Another course of the same student starts its own conversation and gets no history from this one.
    fake.answer = lambda r: answer_for(r, grounded=False)
    elsewhere = done_of(ask(api, scene["second"], "Unrelated?"))
    assert elsewhere["session_id"] != first["session_id"] and elsewhere["grounded"] is False
    assert "history" not in [r.json() for r in fake.requests if r.path == "/ai/v1/chat/answer"][-1]


def test_an_idle_conversation_is_not_continued_implicitly(chat_api, fake, scene):
    fake.answer = grounded(scene)
    api = chat_api(scene["student"], chat_history_exchanges=1, chat_history_ttl_seconds=60)
    first = done_of(ask(api, scene["course"]))
    scene["world"].execute("UPDATE chat_sessions SET updated_at = now() - interval '2 minutes' WHERE id = :s",
                           s=first["session_id"])  # fmt: skip

    second = done_of(ask(api, scene["course"], "A new question?"))

    assert second["session_id"] != first["session_id"]
    assert "history" not in [r.json() for r in fake.requests if r.path == "/ai/v1/chat/answer"][-1]
    assert len(sessions_of(api, scene["course"]).json()["items"]) == 2


def test_nothing_is_stored_when_the_answer_fails_or_is_rejected(chat_api, fake, scene):
    api = chat_api(scene["student"])
    fake.answer = None  # the service answers 503
    assert only_error(ask(api, scene["course"]))["code"] == "ai_unavailable"
    fake.answer = lambda r: answer_for(r, answer="Invented [1].", citations=[
        {"marker": 1, "chunk_id": str(scene["chunk"]), "document_id": str(scene["document"]), "origin": "class",
         "quote": "Words that are not in the lecture."}])  # fmt: skip
    assert only_error(ask(api, scene["course"]))["code"] == "rejected"
    assert count(scene["world"], "chat_sessions WHERE user_id = :u", u=scene["student"].id) == 0
    assert sessions_of(api, scene["course"]).json() == {"items": []}


# --- isolation -----------------------------------------------------------------------------------------------------


def test_conversations_are_visible_and_usable_only_by_their_owner(chat_api, fake, scene, world):
    fake.answer = grounded(scene)
    owner = chat_api(scene["student"])
    done = done_of(ask(owner, scene["course"]))
    session, message = done["session_id"], done["id"]

    for intruder in (scene["other"], scene["professor"]):
        api = chat_api(intruder)
        assert sessions_of(api, scene["course"]).json() == {"items": []}
        assert messages_of(api, scene["course"], session).json()["code"] == "chat_session_not_found"
        assert rate(api, scene["course"], message, "down").json()["code"] == "chat_message_not_found"
        refused = ask(api, scene["course"], session_id=session)
        assert (refused.status_code, refused.json()["code"]) == (404, "chat_session_not_found")
    # The owner, but through another course: as if it did not exist.
    assert messages_of(owner, scene["second"], session).status_code == 404
    assert rate(owner, scene["second"], message, "up").status_code == 404
    # Losing the enrolment closes the course's history too.
    world.execute("DELETE FROM enrollments WHERE user_id = :u AND course_id = :c", u=scene["student"].id,
                  c=scene["course"])  # fmt: skip
    assert sessions_of(owner, scene["course"]).json()["code"] == "course_not_found"
    assert messages_of(owner, scene["course"], session).status_code == 404
    assert rate(owner, scene["course"], message, "up").status_code == 404
    assert world.scalar("SELECT feedback FROM chat_messages WHERE id = :m", m=message) is None


def test_request_validation_happens_before_the_stream_opens(chat_api, fake, scene):
    fake.answer = grounded(scene)
    api = chat_api(scene["student"])
    for extra, code in (({"session_id": "not-a-uuid"}, "invalid_session_id"),
                        ({"session_id": str(uuid.uuid4()).upper()}, "invalid_session_id"),
                        ({"history": []}, "invalid_fields")):  # fmt: skip
        response = ask(api, scene["course"], **extra)
        assert (response.status_code, response.json()["code"]) == (422, code)
    unknown = ask(api, scene["course"], session_id=str(uuid.uuid4()))
    assert (unknown.status_code, unknown.json()["code"]) == (404, "chat_session_not_found")
    assert fake.requests == []
    assert sessions_of(api, scene["course"], limit=0).status_code == 422
    assert sessions_of(api, scene["course"], offset=1).status_code == 422


# --- feedback ------------------------------------------------------------------------------------------------------


def test_thumbs_up_and_down_on_own_answers_only(chat_api, fake, scene, world):
    fake.answer = grounded(scene)
    api = chat_api(scene["student"])
    done = done_of(ask(api, scene["course"]))
    question_id = messages_of(api, scene["course"], done["session_id"]).json()["items"][0]["id"]

    up = rate(api, scene["course"], done["id"], "up")
    assert up.status_code == 200 and up.json() == {"message_id": done["id"], "feedback": "up"}
    assert rate(api, scene["course"], done["id"], "down").json()["feedback"] == "down"
    assert messages_of(api, scene["course"], done["session_id"]).json()["items"][1]["feedback"] == "down"
    assert world.scalar("SELECT feedback_at IS NOT NULL FROM chat_messages WHERE id = :m", m=done["id"])
    assert rate(api, scene["course"], done["id"], None).json()["feedback"] is None
    assert world.scalar("SELECT feedback_at IS NULL FROM chat_messages WHERE id = :m", m=done["id"])

    assert rate(api, scene["course"], question_id, "up").status_code == 404  # questions are not rated
    for body in ({"rating": "great"}, {"rating": 1}, {}, {"rating": "up", "comment": "x"}):
        bad = api.client.put(f"/api/v1/courses/{scene['course']}/chat/messages/{done['id']}/feedback", json=body)
        assert bad.status_code == 422, body


def test_the_schema_keeps_questions_free_of_answer_fields(chat_api, fake, scene, world):
    fake.answer = grounded(scene)
    done_of(ask(chat_api(scene["student"]), scene["course"]))
    assert count(world, "chat_messages m JOIN chat_sessions s ON s.id = m.session_id WHERE s.course_id = :c",
                 c=scene["course"]) == 2  # fmt: skip
    with pytest.raises(Exception, match="check"):  # a question row cannot carry answer fields
        world.execute(
            "INSERT INTO chat_messages (session_id, role, text, scope, grounded) "
            "SELECT id, 'user', 'q', 'class_only', true FROM chat_sessions WHERE course_id = :c", c=scene["course"])
