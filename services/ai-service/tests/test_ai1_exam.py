"""studygraph.exam/1 (PROPOSED): AI drafts that CE's exam bank validation accepts unchanged."""

import uuid

from ai1_app import COURSE, TOPIC_PHOTO, TOPIC_RESP, build, headers, index_all
from ai1_ce import exam_validation
from ai1_fakes import ScriptedLLM
from ai1_questions import writer
from app.ai1 import exam

TOPICS = [{"topic_id": TOPIC_PHOTO, "name": "photosynthesis chloroplasts light"},
          {"topic_id": TOPIC_RESP, "name": "cellular respiration glycolysis"}]


def request(rows, topics=TOPICS):
    return {"protocol": exam.PROTOCOL, "request_id": str(uuid.uuid4()), "course_id": COURSE, "scope": "class_only",
            "allowed_origins": ["class"], "topics": topics, "rows": rows}


def test_exam_drafts_are_valid_bank_questions(monkeypatch):
    llm = ScriptedLLM(writer())
    client, _, db = build(monkeypatch, llm=llm)
    index_all(client, db)
    rows = [{"topic_id": TOPIC_PHOTO, "type": "mcq", "difficulty": "easy", "bloom_level": "remember", "count": 2},
            {"topic_id": TOPIC_RESP, "type": "true_false", "difficulty": "medium", "bloom_level": None, "count": 1},
            {"topic_id": TOPIC_PHOTO, "type": "short", "difficulty": "hard", "bloom_level": "analyze", "count": 1}]
    reply = client.post("/ai/v1/exam/generate", json=request(rows), headers=headers(exam.PROTOCOL))
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert exam.response_validator.is_valid(body) and body["mock"] is False
    drafts = [q["draft"] for q in body["questions"]]
    assert [d["type"] for d in drafts] == ["mcq", "mcq", "true_false", "short"]
    for d in drafts:
        parsed = exam_validation.parse_question(d)  # CE's own E2 body validation
        assert parsed.qtype == d["type"] and parsed.source_refs
        assert all(set(r["locator"]) == {"page"} for r in d["source_refs"])
    assert drafts[3]["answer_key"]["model_answer"] and drafts[0]["bloom_level"] == "remember"
    assert "bloom=analyze" in "".join(c["user"] for c in llm.calls)


def test_blueprint_errors_and_capabilities(monkeypatch):
    client, _, _ = build(monkeypatch, llm=ScriptedLLM(writer()))
    bad = [{"topic_id": str(uuid.uuid4()), "type": "mcq", "difficulty": "easy", "bloom_level": None, "count": 1}]
    reply = client.post("/ai/v1/exam/generate", json=request(bad), headers=headers(exam.PROTOCOL))
    assert reply.status_code == 422 and reply.json()["error"]["code"] == "unknown_topic"
    many = [{"topic_id": TOPIC_PHOTO, "type": "mcq", "difficulty": "easy", "bloom_level": None, "count": 30}] * 2
    assert client.post("/ai/v1/exam/generate", json=request(many),
                       headers=headers(exam.PROTOCOL)).json()["error"]["code"] == "too_many_questions"
    caps = client.get("/ai/v1/exam/capabilities", headers=headers(exam.PROTOCOL)).json()
    assert caps["mock"] is False and caps["question_types"] == ["mcq", "true_false", "short"]
