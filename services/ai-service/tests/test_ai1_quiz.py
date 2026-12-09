"""studygraph.quiz/1, real provider: whole quizzes must pass CE's validator and CE's provenance row check."""

import importlib
import uuid
from types import SimpleNamespace

import pytest

from ai1_app import COURSE, TOPIC_PHOTO, TOPIC_RESP, build, headers, index_all
from ai1_ce import ce_usage, quiz_protocol, quiz_provenance
from ai1_fakes import ScriptedLLM, passages_in, slots_in
from ai1_questions import writer

PROTOCOL = "studygraph.quiz/1"
TOPICS = [(uuid.UUID(TOPIC_PHOTO), "photosynthesis chloroplasts light"), (uuid.UUID(TOPIC_RESP), "cellular respiration glycolysis")]


def setup(monkeypatch, script, env=None):
    llm = ScriptedLLM(script)
    client, runtime, db = build(monkeypatch, llm=llm, env=env)
    index_all(client, db)
    return client, db, llm


USAGE = {"X-StudyGraph-Usage-Profile": "studygraph.usage/1"}  # what core-api sends to ask for usage/1


def generate(client, count=5, difficulty="mixed", types=("mcq", "true_false"), topics=TOPICS, extra=None):
    request = quiz_protocol.build_request(uuid.uuid4(), uuid.UUID(COURSE), "class_only", list(topics), count,
                                          difficulty, tuple(types))
    return request, client.post("/ai/v1/quiz/generate", json=request, headers=headers(PROTOCOL, **(extra or {})))


def ce_accepts(db, request, reply):
    assert reply.status_code == 200, reply.text
    quiz = quiz_protocol.validate_response(reply.json(), request)
    chunks = {c["id"]: c for c in db.chunks}
    for question in quiz.questions:
        for cited in question.citations:
            c = chunks[str(cited.chunk_id)]
            doc = db.documents[c["document_id"]]
            row = SimpleNamespace(id=cited.chunk_id, document_id=uuid.UUID(c["document_id"]),
                                  chunk_course=uuid.UUID(c["course_id"]), chunk_origin=c["origin"], text=c["text"],
                                  locator=c["locator"], doc_course=uuid.UUID(doc.course_id), doc_origin=doc.origin,
                                  status=doc.status, title="Biology")
            quiz_provenance._check(row, cited.document_id, uuid.UUID(COURSE), cited.locator, cited.quote)
    return quiz


def test_quiz_passes_ce_validation_and_provenance(monkeypatch):
    client, db, llm = setup(monkeypatch, writer())
    request, reply = generate(client)
    quiz = ce_accepts(db, request, reply)
    assert [q.difficulty for q in quiz.questions] == ["easy", "medium", "hard", "easy", "medium"]
    assert {q.qtype for q in quiz.questions} == {"mcq", "true_false"}
    assert {str(q.topic_id) for q in quiz.questions} == {TOPIC_PHOTO, TOPIC_RESP}
    assert len(llm.calls) == 4  # one call per topic and question type; topics in parallel
    assert all(len({slot["type"] for slot in slots_in(call["user"])}) == 1 for call in llm.calls)


def test_repeated_stems_are_never_accepted(monkeypatch):
    def same_stem(slot, q, call):
        q["stem"] = "Which of the following statements is true?" if call == 1 else q["stem"]

    client, db, llm = setup(monkeypatch, writer(same_stem))
    request, reply = generate(client, count=3, types=("mcq",), topics=TOPICS[:1])
    quiz = ce_accepts(db, request, reply)  # slots 2 and 3 were regenerated with distinct stems
    assert len(llm.calls) == 2 and len({q.stem for q in quiz.questions}) == 3
    body = reply.json()
    assert body["model"]["name"] == "test-llm" and body["model"]["version"].startswith("sg-questions-2;sg-chunk-1;")


def test_correct_answers_are_spread_over_positions(monkeypatch):
    client, db, _ = setup(monkeypatch, writer())
    request, reply = generate(client, count=8, difficulty="easy", types=("mcq",), topics=TOPICS[:1])
    quiz = ce_accepts(db, request, reply)
    assert len({q.answer_index for q in quiz.questions}) > 1


def test_invalid_question_is_regenerated_once(monkeypatch):
    def leak(slot, q, call):
        if call == 1 and slot["slot"] == 1 and q["choices"]:
            q["stem"] = f"{q['correct_answer_text']} Is this right?"  # the answer leaks into the stem

    client, db, llm = setup(monkeypatch, writer(leak))
    request, reply = generate(client, count=2, types=("mcq",), topics=TOPICS[:1])
    ce_accepts(db, request, reply)
    assert len(llm.calls) == 2 and "<avoid>" in llm.calls[1]["user"]
    assert "slot 1:" in llm.calls[1]["user"] and "slot 2:" not in llm.calls[1]["user"]
    avoid = llm.calls[1]["user"].split("<avoid>")[1].split("</avoid>")[0]
    assert "Is this right?" in avoid  # the rejected stem is not written again


@pytest.mark.parametrize("damage", [
    lambda q: q.update(correct_answer_text="Something else entirely."),  # answer key mismatch
    lambda q: q.update(evidence=[]),  # no evidence
    lambda q: q.update(explanation="Quantum tunnelling in stomata explains it.", choices=["Quantum tunnelling in stomata", *q["choices"][1:]],
                       correct_answer_text="Quantum tunnelling in stomata"),  # unsupported by the cited text
    lambda q: q.update(choices=[q["choices"][0], q["choices"][0].upper()]),  # duplicate choices
])
def test_persistent_failures_reject_the_whole_quiz(monkeypatch, damage):
    client, _, llm = setup(monkeypatch, writer(lambda slot, q, call: damage(q) if q["choices"] else None))
    _, reply = generate(client, count=2, types=("mcq",), topics=TOPICS[:1])
    assert reply.status_code == 500 and reply.json()["error"] == {
        "code": "generation_failed", "message": "No valid set of questions could be generated.", "retryable": True}
    assert len(llm.calls) == 2


def test_a_failed_true_false_slot_is_regenerated_as_multiple_choice(monkeypatch):
    def bad_statement(slot, q, call):
        if "statement_is_true" in q:  # a statement the cited passage does not support (measured failure mode)
            q.update(stem="Quantum tunnelling in stomata powers photosynthesis.",
                     explanation="Quantum tunnelling in stomata powers photosynthesis.")

    client, db, llm = setup(monkeypatch, writer(bad_statement))
    request, reply = generate(client, count=2, difficulty="medium", topics=TOPICS[:1])
    quiz = ce_accepts(db, request, reply)  # CE accepts any requested type per question
    assert [q.qtype for q in quiz.questions] == ["mcq", "mcq"]
    assert len(llm.calls) == 3  # mcq and true/false calls, then the failed slot once more, as mcq
    assert [slot["type"] for slot in slots_in(llm.calls[2]["user"])] == ["mcq"]


def test_without_multiple_choice_a_failed_true_false_slot_stays_true_false(monkeypatch):
    def bad_statement(slot, q, call):
        if "statement_is_true" in q:  # a statement the cited passage does not support (measured failure mode)
            q.update(stem="Quantum tunnelling in stomata powers photosynthesis.",
                     explanation="Quantum tunnelling in stomata powers photosynthesis.")

    client, _, llm = setup(monkeypatch, writer(bad_statement))
    _, reply = generate(client, count=2, difficulty="medium", types=("true_false",), topics=TOPICS[:1])
    assert reply.status_code == 500 and reply.json()["error"]["code"] == "generation_failed"
    assert all(slot["type"] == "true_false" for call in llm.calls for slot in slots_in(call["user"]))


def test_true_false_shape_and_targets(monkeypatch):
    client, db, _ = setup(monkeypatch, writer())
    request, reply = generate(client, count=4, difficulty="medium", types=("true_false",), topics=TOPICS[:1])
    quiz = ce_accepts(db, request, reply)
    assert [q.answer_bool for q in quiz.questions] == [True, False, True, False]
    assert all(q["choices"] is None for q in reply.json()["questions"])


def test_each_call_gets_only_its_question_type_fields(monkeypatch):
    from app.ai1.generation import schema_for

    client, _, llm = setup(monkeypatch, writer())
    generate(client, count=4, difficulty="easy", topics=TOPICS[:1])
    assert len(llm.calls) == 2
    tf = schema_for("true_false")["properties"]["questions"]["items"]
    assert set(tf["required"]) == set(tf["properties"]) == {"slot", "stem", "statement_is_true", "hint", "explanation",
                                                            "evidence"}
    mcq = schema_for("mcq")["properties"]["questions"]["items"]
    assert {"choices", "correct_choice", "correct_answer_text"} <= set(mcq["required"])
    assert "statement_is_true" not in mcq["properties"]


def test_slot_lines_state_the_expected_shape():
    from app.ai1.generation import Slot, describe

    assert describe(Slot(1, "t", "Photosynthesis", "mcq", "easy")) == \
        "slot 1: type=mcq (4 choices, exactly one correct), difficulty=easy"
    assert describe(Slot(2, "t", "Photosynthesis", "true_false", "hard", truth=False)) == (
        "slot 2: type=true_false (one declarative statement, not a question), "
        "difficulty=hard, target=FALSE (statement_is_true false)")


def test_topic_without_support_is_refused(monkeypatch):
    client, _, llm = setup(monkeypatch, writer(), env={"AI1_MIN_TOPIC_RERANK_SCORE": "5"})
    _, reply = generate(client, count=2)
    assert reply.status_code == 422 and reply.json()["error"]["code"] == "insufficient_evidence"
    assert llm.calls == []


def test_only_passages_related_to_the_topic_reach_the_model(monkeypatch):
    # Chunks carry no topic tags yet: passages below the topic threshold (here the respiration page) are dropped
    # instead of letting the model write "photosynthesis" questions from unrelated material.
    client, _, llm = setup(monkeypatch, writer(), env={"AI1_MIN_TOPIC_RERANK_SCORE": "0.5"})
    generate(client, count=2, topics=TOPICS[:1])
    shown = [" ".join(sentences) for call in llm.calls for _, _, sentences in passages_in(call["user"])]
    assert shown and all("hotosynthesis" in text for text in shown)
    assert not any("Glycolysis" in text for text in shown)


def test_chunks_tagged_with_the_topic_are_used_even_below_the_score(monkeypatch):
    client, db, llm = setup(monkeypatch, writer(), env={"AI1_MIN_TOPIC_RERANK_SCORE": "50"})
    for c in db.chunks:  # as if CE had sent the topics at index time
        if "Photosynthesis converts" in c["text"]:
            c["topic_ids"] = [TOPIC_PHOTO]
    request, reply = generate(client, count=2, topics=TOPICS[:1])
    ce_accepts(db, request, reply)
    shown = [" ".join(sentences) for call in llm.calls for _, _, sentences in passages_in(call["user"])]
    assert shown and all("Photosynthesis converts" in text for text in shown)


def test_capabilities_pass_ce_probe(monkeypatch):
    client, _, _ = build(monkeypatch)
    reply = client.get("/ai/v1/quiz/capabilities", headers=headers(PROTOCOL))
    caps = quiz_protocol.validate_capabilities(reply.status_code, reply.json())
    assert caps.ready and quiz_protocol.negotiate_types(caps) == ("mcq", "true_false")
    assert caps.max_questions == 10 and caps.max_topics == 5


def test_usage_headers_are_opt_in_and_only_when_asked(monkeypatch):
    client, _, _ = setup(monkeypatch, writer())
    _, reply = generate(client, count=1, topics=TOPICS[:1], extra=USAGE)
    assert "X-StudyGraph-Usage-Profile" not in reply.headers  # AI1_USAGE_HEADERS off
    client, _, _ = setup(monkeypatch, writer(), env={"AI1_USAGE_HEADERS": "1"})
    _, reply = generate(client, count=1, topics=TOPICS[:1])
    assert "X-StudyGraph-Usage-Profile" not in reply.headers  # on, but core-api did not ask (issue #68, point 4)
    request, reply = generate(client, count=1, topics=TOPICS[:1], extra=USAGE)
    assert reply.headers["X-StudyGraph-Execution-Id"] == request["request_id"]
    reported = ce_usage.reported_usage(reply.headers)  # what CE stores
    assert (reported.model, reported.input_tokens, reported.output_tokens) == ("test-llm", 1000, 200)
    assert reported.prompt_version.startswith("sg-questions-")


def test_a_failed_generation_reports_the_tokens_it_used(monkeypatch, caplog):
    # Issue #68, point 1: every slot is rejected twice, so the quiz fails after two billed LLM calls.
    def leak(slot, q, call):
        q["stem"] = f"{q['correct_answer_text']} Is this right?"

    client, _, llm = setup(monkeypatch, writer(leak), env={"AI1_USAGE_HEADERS": "1"})
    with caplog.at_level("INFO", logger="ai1"):
        _, reply = generate(client, count=1, types=("mcq",), topics=TOPICS[:1], extra=USAGE)
    assert reply.status_code == 500 and reply.json()["error"]["code"] == "generation_failed"
    assert len(llm.calls) == 2
    reported = ce_usage.reported_usage(reply.headers)
    assert (reported.input_tokens, reported.output_tokens) == (2000, 400)
    assert any("failed=generation_failed" in r.message and "input_tokens=2000" in r.message for r in caplog.records)


def test_an_llm_error_part_way_reports_the_calls_before_it(monkeypatch):
    llm_error = importlib.import_module("app.ai1.llm").LLMError  # resolved at call time (conftest re-imports app)
    write = writer()

    def script(system, user, schema):
        return llm_error(429, "llm_rate_limited", True) if "cellular respiration glycolysis" in user else write(system, user, schema)

    client, _, llm = setup(monkeypatch, script, env={"AI1_USAGE_HEADERS": "1"})
    _, reply = generate(client, count=2, types=("mcq",), extra=USAGE)
    assert reply.status_code == 429 and len(llm.calls) == 2
    reported = ce_usage.reported_usage(reply.headers)  # the photosynthesis call, billed before the failure
    assert (reported.input_tokens, reported.output_tokens) == (1000, 200)


def test_a_failure_before_any_llm_call_reports_nothing(monkeypatch):
    llm_error = importlib.import_module("app.ai1.llm").LLMError
    client, _, _ = setup(monkeypatch, lambda *a: llm_error(503, "llm_unavailable", True), env={"AI1_USAGE_HEADERS": "1"})
    _, reply = generate(client, count=1, topics=TOPICS[:1], extra=USAGE)
    assert reply.status_code == 503 and "X-StudyGraph-Usage-Profile" not in reply.headers


@pytest.mark.parametrize("n_topics", [1, 2, 3])
def test_every_topic_gets_both_question_types(n_topics):
    from app.ai1 import quiz

    topics = [(uuid.uuid4(), f"topic {k}") for k in range(n_topics)]
    request = quiz_protocol.build_request(uuid.uuid4(), uuid.UUID(COURSE), "class_only", topics, 2 * n_topics,
                                          "mixed", ("mcq", "true_false"))
    slots = quiz.plan(request)
    for topic_id, _ in topics:
        assert sorted(s.qtype for s in slots if s.topic_id == str(topic_id)) == ["mcq", "true_false"]
