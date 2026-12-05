"""Proposed chat/1 history (app/chat/history.py): only verified exchanges, per user and course, bounded, off by default."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from app.auth import CurrentUser
from app.chat import stream
from app.chat.history import MAX_TURN_CHARS, ConversationMemory
from app.chat.protocol import Capabilities, Limits, build_request
from app.chat.stream import ChatJob
from app.chat.verify import VerifiedAnswer
from app.config import Settings

COURSE_A, COURSE_B = uuid.uuid4(), uuid.uuid4()
LIMITS = Limits(8000, 16, 16)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def student():
    return CurrentUser(id=uuid.uuid4(), role="student", status="active")


def test_off_by_default_and_the_published_request_is_unchanged():
    assert Settings().chat_history_exchanges == 0
    memory = ConversationMemory(0, 1800)
    user = student()
    memory.record(user.id, COURSE_A, "What is photosynthesis?", "Plants make sugar [1].")
    assert memory.recent(user.id, COURSE_A) == [] and len(memory) == 0
    request = build_request(uuid.uuid4(), COURSE_A, "class_only", "Q?", LIMITS, [])
    assert "history" not in request
    assert "history" not in build_request(uuid.uuid4(), COURSE_A, "class_only", "Q?", LIMITS)
    with pytest.raises(ValueError):
        Settings(chat_history_exchanges=4)


def test_turns_stay_with_their_user_and_course():
    memory = ConversationMemory(2, 1800)
    alice, bob = student(), student()
    memory.record(alice.id, COURSE_A, "What is photosynthesis?", "Plants make sugar from light [1].")
    assert memory.recent(alice.id, COURSE_A) == [
        {"role": "user", "text": "What is photosynthesis?"},
        {"role": "assistant", "text": "Plants make sugar from light [1]."},
    ]
    assert memory.recent(bob.id, COURSE_A) == []  # another student
    assert memory.recent(alice.id, COURSE_B) == []  # another course


def test_bounded_in_turns_length_time_and_keys():
    clock = Clock()
    memory = ConversationMemory(2, 600, max_keys=2, clock=clock)
    user = student()
    for i in range(3):
        memory.record(user.id, COURSE_A, f"Question {i}?", "x" * (MAX_TURN_CHARS + 5))
    turns = memory.recent(user.id, COURSE_A)
    assert [t["text"] for t in turns if t["role"] == "user"] == ["Question 1?", "Question 2?"]  # last two exchanges
    assert all(len(t["text"]) <= MAX_TURN_CHARS for t in turns)
    clock.now += 601
    assert memory.recent(user.id, COURSE_A) == [] and len(memory) == 0  # expired and dropped
    others = [student() for _ in range(3)]
    for other in others:
        memory.record(other.id, COURSE_A, "Q?", "A.")
    assert len(memory) == 2 and memory.recent(others[0].id, COURSE_A) == []  # least recently used dropped


class _Client:
    def __init__(self, fail=False):
        self.payloads = []
        self.fail = fail

    async def capabilities(self):
        return Capabilities(True, "ready", frozenset({"class_only"}), 4000)

    async def answer(self, payload):
        from tests.fake_chat_service import answer_for
        from tests.test_chat_unit import _citation

        self.payloads.append(payload)
        if self.fail:
            from app.chat.client import ChatUpstreamError

            raise ChatUpstreamError("http_503")
        return answer_for(payload, answer="It happens in chloroplasts [1].", citations=[_citation(1)])


def _run(client, user, course, question, memory):
    job = ChatJob(None, client, user, course, "class_only", question, LIMITS, 5.0, memory)
    return asyncio.run(stream.run_chat(job))


def test_the_pipeline_sends_earlier_verified_turns_and_records_only_verified_answers(monkeypatch):
    monkeypatch.setattr(stream, "authorize_read", lambda *a: None)
    monkeypatch.setattr(stream, "_verify", lambda *a: VerifiedAnswer(True, "It happens in chloroplasts [1].", (), ()))
    memory = ConversationMemory(2, 1800)
    alice, bob = student(), student()
    client = _Client()
    _run(client, alice, COURSE_A, "What is photosynthesis?", memory)
    _run(client, alice, COURSE_A, "Where does it take place?", memory)
    _run(client, bob, COURSE_A, "Where does it take place?", memory)
    _run(client, alice, COURSE_B, "Where does it take place?", memory)
    first, second, bobs, other_course = client.payloads
    assert "history" not in first
    assert second["history"] == [
        {"role": "user", "text": "What is photosynthesis?"},
        {"role": "assistant", "text": "It happens in chloroplasts [1]."},
    ]
    assert "history" not in bobs and "history" not in other_course
    failing = _Client(fail=True)
    frames = _run(failing, alice, COURSE_A, "Something unanswerable?", memory)
    assert frames[0].startswith(b"event: error")
    assert [t["text"] for t in memory.recent(alice.id, COURSE_A) if t["role"] == "user"] == [
        "What is photosynthesis?", "Where does it take place?",
    ]  # the failed request left nothing behind


def test_lost_access_means_no_history_is_read(monkeypatch):
    from app.errors import ApiError

    def denied(*args):
        raise ApiError(403, "forbidden", "No access.")

    monkeypatch.setattr(stream, "authorize_read", denied)
    memory = ConversationMemory(2, 1800)
    alice = student()
    memory.record(alice.id, COURSE_A, "What is photosynthesis?", "Plants make sugar [1].")
    client = _Client()
    frames = _run(client, alice, COURSE_A, "Where does it take place?", memory)
    assert b'"code":"access"' in frames[0] and client.payloads == []
