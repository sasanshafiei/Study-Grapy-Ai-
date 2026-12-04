"""M9-A2 exam drafts over the PROPOSED studygraph.exam/1 (app/exams/generation.py) on real PostgreSQL.

The adapter only reuses the bank: drafts are created through bank.create_question as unapproved questions after
the complete AI response passed parse_question, check_references and citation verification. Off by default.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

import pytest

from app.config import Settings
from tests import exam_support as ex
from tests.exam_support import ExamClient, match, row
from tests.fake_chat_service import Recorded, http_response, json_response
from tests.fake_quiz_service import TOKEN, FakeQuizService

TEXT1 = "Two moles of hydrogen react with one mole of oxygen to form two moles of water in this reaction."
TEXT2 = "Raising the temperature raises the reaction rate because more collisions exceed the activation energy."


def exam_capabilities() -> dict:
    return {"protocol": "studygraph.exam/1", "service": "ai-service", "mock": False, "scopes": ["class_only"],
            "question_types": ["mcq", "true_false", "short"], "max_questions": 50, "max_topics": 20}


@dataclass
class FakeExamService(FakeQuizService):
    capabilities: dict = field(default_factory=exam_capabilities)

    def _reply(self, request: Recorded) -> bytes:
        with self._lock:
            if self.raw:
                return self.raw.pop(0)
        if request.headers.get("authorization") != f"Bearer {self.token}":
            return json_response(401, {"error": {"code": "unauthorized", "message": "no", "retryable": False}})
        if request.method == "GET" and request.path == "/ai/v1/exam/capabilities":
            return json_response(200, self.capabilities)
        if request.method == "POST" and request.path == "/ai/v1/exam/generate":
            return json_response(200, self.generate(request.json()))
        return json_response(404, {"error": {"code": "not_found", "message": "no", "retryable": False}})

    def exam_requests(self) -> list[dict]:
        return [r.json() for r in self.requests if r.path == "/ai/v1/exam/generate"]


def draft_for(row_spec: dict, n: int, source: dict) -> dict:
    qtype = row_spec["type"]
    if qtype == "mcq":
        choices, key = [{"id": "a", "text": "2 mol"}, {"id": "b", "text": "1 mol"}, {"id": "c", "text": "4 mol"}], {"choice_id": "a"}
    elif qtype == "true_false":
        choices, key = None, {"choice_id": "true"}
    else:
        choices, key = None, {"model_answer": "Two moles of water.", "rubric": None}
    draft = {"type": qtype, "difficulty": row_spec["difficulty"], "bloom_level": row_spec["bloom_level"],
             "topic_id": row_spec["topic_id"], "stem": f"Question {n} about water formation?", "choices": choices,
             "answer_key": key, "explanation": "Two moles of hydrogen form two moles of water.",
             "source_refs": [{"document_id": source["document_id"], "locator": source["locator"]}]}
    return {"draft": draft, "citations": [source]}


def response_for(request: dict, source: dict, **overrides) -> dict:
    questions = [draft_for(r, n, source) for r in request["rows"] for n in range(r["count"])]
    return {"protocol": request["protocol"], "request_id": request["request_id"], "course_id": request["course_id"],
            "scope": "class_only", "mock": False, "grounded": True,
            "model": {"name": "qwen3:4b-instruct", "version": "test"}, "questions": questions, **overrides}


@pytest.fixture
def fake():
    service = FakeExamService().start()
    try:
        yield service
    finally:
        service.release()
        service.stop()


@pytest.fixture
def ws(world, make_api, fake):
    professor = world.user("professor")
    course = world.course(professor, code="CHEM 101")
    student = world.user("student")
    world.enroll(student, course)
    topic = world.topic(course, "Stoichiometry")
    document = world.document(course, status="indexed", title="Lecture 3.pdf")
    chunk = world.chunk(document, course, TEXT1)
    source = {"chunk_id": str(chunk), "document_id": str(document), "origin": "class", "locator": {"page": 1},
              "quote": TEXT1[:60]}
    fake.generate = lambda request: response_for(request, source)

    def api(user=professor, **overrides):
        settings = {**ex.ENABLED, "exam_generation_enabled": True, "exam_generation_accept_proposed_protocol": True,
                    "ai_service_url": fake.url, "ai_service_token": TOKEN,
                    "quiz_probe_deadline_seconds": 2, "exam_generate_deadline_seconds": 5, **overrides}  # fmt: skip
        return make_api(settings_overrides=settings).as_user(user)

    harness = api()
    x = ExamClient(harness, course)
    exam = x.exam()
    blueprint = [row(2, topic_id=str(topic), type="mcq", difficulty="medium", bloom_level="apply"),
                 row(1, topic_id=str(topic), type="true_false", difficulty="easy"),
                 row(1, type="short")]  # no topic: cannot be generated
    r = harness.client.put(x.e_path(exam["id"], "/blueprint"), json={"rows": blueprint}, headers=match(exam["version"]))
    assert r.status_code == 200, r.text
    exam = r.json()["exam"]
    return {"world": world, "api": api, "x": x, "c": harness.client, "course": course, "topic": topic, "exam": exam,
            "student": student, "source": source, "document": document, "chunk": chunk}  # fmt: skip


def generate(ws, client=None, row_ids=None):
    return (client or ws["c"]).post(ws["x"].e_path(ws["exam"]["id"], "/generate-drafts"), json={"row_ids": row_ids})


def bank(ws, status="draft"):
    return ws["c"].get(ws["x"].q_path(), params={"status": status}).json()["items"]


def test_off_by_default():
    assert Settings().exam_generation_enabled is False
    assert Settings().exam_generation_accept_proposed_protocol is False
    with pytest.raises(ValueError, match="requires EXAMS_ENABLED"):
        Settings(exam_generation_enabled=True)
    # EXAMS_ENABLED alone never activates the PROPOSED exam/1 protocol, and neither does the generation switch.
    assert Settings(exams_enabled=True).exam_generation_enabled is False
    with pytest.raises(ValueError, match="PROPOSED and unapproved"):
        Settings(exams_enabled=True, exam_generation_enabled=True)
    with pytest.raises(ValueError, match="requires EXAMS_ENABLED"):
        Settings(exam_generation_enabled=True, exam_generation_accept_proposed_protocol=True)
    # The acknowledgement alone turns nothing on.
    assert Settings(exams_enabled=True, exam_generation_accept_proposed_protocol=True).exam_generation_enabled is False
    on = Settings(exams_enabled=True, exam_generation_enabled=True, exam_generation_accept_proposed_protocol=True)
    assert on.exam_generation_enabled is True


def test_drafts_are_saved_as_unapproved_bank_questions_and_reviewed_by_the_professor(ws, fake):
    r = generate(ws)
    assert r.status_code == 201, r.text
    body = r.json()
    assert len(body["question_ids"]) == 3 and body["model"]["name"] == "qwen3:4b-instruct"
    assert [s["reason"] for s in body["skipped_rows"]] == ["criteria_incomplete"]
    (sent,) = fake.exam_requests()
    assert sent["protocol"] == "studygraph.exam/1" and sent["allowed_origins"] == ["class"]
    assert [(r["type"], r["count"]) for r in sent["rows"]] == [("mcq", 2), ("true_false", 1)]
    assert sent["topics"] == [{"topic_id": str(ws["topic"]), "name": "Stoichiometry"}]
    drafts = bank(ws)
    assert sorted(q["id"] for q in drafts) == sorted(body["question_ids"]) and all(q["status"] == "draft" for q in drafts)
    one = ws["c"].get(ws["x"].q_path(body["question_ids"][0])).json()
    assert [(s["document_id"], s["locator"], s["available"]) for s in one["source_refs"]] == [
        (str(ws["document"]), {"page": 1}, True)]
    assert ws["world"].scalar("SELECT count(*) FROM questions WHERE course_id = :c AND status = 'approved'",
                              c=ws["course"]) == 0  # fmt: skip
    # Review stays with the professor: approve, then the existing fill-from-blueprint uses only approved questions.
    for q in drafts:
        ws["x"].approve(ws["c"].get(ws["x"].q_path(q["id"])).json())
    exam = ws["c"].get(ws["x"].e_path(ws["exam"]["id"])).json()
    filled = ws["c"].post(ws["x"].e_path(exam["id"], "/fill-from-blueprint"), json={"row_ids": None},
                          headers=match(exam["version"]))  # fmt: skip
    assert filled.status_code == 200 and [f["added"] for f in filled.json()["filled"]] == [2, 1, 0]


def test_students_never_see_drafts_or_answer_keys(ws):
    assert generate(ws).status_code == 201
    student = ws["api"](user=ws["student"]).client
    r = student.get(ws["x"].q_path())
    assert r.status_code == 403
    r = student.post(ws["x"].e_path(ws["exam"]["id"], "/generate-drafts"), json={"row_ids": None})
    assert r.status_code == 403
    # drafts are bank rows, never index chunks: retrieval cannot return them
    assert ws["world"].scalar("SELECT count(*) FROM chunks WHERE course_id = :c", c=ws["course"]) == 1


@pytest.mark.parametrize("problem", ["quote", "foreign_chunk", "count", "criteria", "draft", "uncited_ref"])
def test_an_invalid_response_saves_nothing(ws, fake, problem):
    source = dict(ws["source"])
    world = ws["world"]

    def respond(request):
        body = response_for(request, source)
        if problem == "count":
            body["questions"].pop()
        elif problem == "criteria":
            body["questions"][0]["draft"]["difficulty"] = "hard"
        elif problem == "draft":
            body["questions"][0]["draft"]["choices"][1]["text"] = "2 mol"  # duplicate choice: parse_question refuses
        elif problem == "uncited_ref":
            body["questions"][0]["draft"]["source_refs"][0]["locator"] = {"page": 2}
        return body

    if problem == "quote":
        source["quote"] = "A sentence that the lecture notes never contain anywhere at all."
    elif problem == "foreign_chunk":
        other = world.course(world.user("professor"))
        foreign = world.document(other, status="indexed")
        source.update(chunk_id=str(world.chunk(foreign, other, TEXT1)), document_id=str(foreign))
    fake.generate = respond
    r = generate(ws)
    assert r.status_code == 502 and r.json()["code"] == "exam_generation_rejected", r.text
    assert bank(ws) == []


def test_upstream_errors(ws, fake):
    fake.capabilities = {**exam_capabilities(), "mock": True}
    r = generate(ws)
    assert r.status_code == 503 and r.json()["code"] == "exam_generation_unavailable"
    fake.capabilities = exam_capabilities()
    refusal = b'{"error": {"code": "insufficient_evidence", "message": "m", "retryable": false}}'
    other = b'{"error": {"code": "invalid_request", "message": "m", "retryable": false}}'
    for raw, status, code in ((http_response(422, refusal), 422, "exam_insufficient_material"),
                              (http_response(422, other), 503, "exam_generation_unavailable"),
                              (http_response(500, b"{}"), 503, "exam_generation_unavailable")):  # fmt: skip
        fake.raw.extend([json_response(200, exam_capabilities()), raw])  # a fresh app probes first
        r = generate(ws, client=ws["api"]().client)
        assert (r.status_code, r.json()["code"]) == (status, code)
    assert bank(ws) == []


def test_flags_rows_and_bounds(ws):
    r = ws["api"](exam_generation_enabled=False).client.post(
        ws["x"].e_path(ws["exam"]["id"], "/generate-drafts"), json={"row_ids": None})
    assert r.status_code == 503 and r.json()["code"] == "exam_generation_unavailable"
    short_row = ws["exam"]["blueprint"]["rows"][2]["id"]
    r = generate(ws, row_ids=[short_row])
    assert r.status_code == 422 and r.json()["code"] == "nothing_to_generate"
    r = generate(ws, row_ids=[str(uuid.uuid4())])
    assert r.status_code == 422 and r.json()["code"] == "invalid_blueprint"
    r = ws["c"].post(ws["x"].e_path(str(uuid.uuid4()), "/generate-drafts"), json={"row_ids": None})
    assert r.status_code == 404 and r.json()["code"] == "exam_not_found"
    r = ws["c"].post(ws["x"].e_path(ws["exam"]["id"], "/generate-drafts"), json={})
    assert r.status_code == 422 and r.json()["code"] == "invalid_fields"
