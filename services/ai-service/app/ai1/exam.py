"""AI exam drafts: studygraph.exam/1 (PROPOSED, capstone p.6 step 11 / M9-A2).

Not part of the shared OpenAPI contract and with no CE adapter yet, so it is served only by the real provider
and documented as a proposal (docs/ai1-provider.md). An instructor-side caller sends a blueprint (rows of topic,
type, difficulty, Bloom level and count); every returned question carries `draft`, exactly the body of CE's
"create bank question" request (app/exams/validation.py: type, difficulty, bloom_level, topic_id, stem,
choices, answer_key, explanation, source_refs), and `citations`, the verbatim evidence behind it. Drafts are
for human review: nothing here approves, stores or publishes a question. Exam source_refs accept page locators
only, so evidence from section-located chunks appears in citations but not in source_refs.
"""

from __future__ import annotations

from jsonschema import Draft202012Validator, FormatChecker

from . import generation
from .generation import EXAM_LIMITS

PROTOCOL = "studygraph.exam/1"
MAX_QUESTIONS = 50
MAX_TOPICS = 20
CHOICE_IDS = "abcdef"
REGENERATE_WITHIN_SECONDS = 90.0

UUID = {"type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"}
TEXT = {"type": "string", "minLength": 1}

REQUEST_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["protocol", "request_id", "course_id", "scope", "allowed_origins", "topics", "rows"],
    "properties": {
        "protocol": {"const": PROTOCOL},
        "request_id": UUID,
        "course_id": UUID,
        "scope": {"const": "class_only"},
        "allowed_origins": {"const": ["class"]},
        "topics": {
            "type": "array", "minItems": 1, "maxItems": MAX_TOPICS,
            "items": {"type": "object", "additionalProperties": False, "required": ["topic_id", "name"],
                      "properties": {"topic_id": UUID, "name": {"type": "string", "minLength": 1, "maxLength": 150}}},
        },
        "rows": {
            "type": "array", "minItems": 1, "maxItems": MAX_QUESTIONS,
            "items": {
                "type": "object", "additionalProperties": False,
                "required": ["topic_id", "type", "difficulty", "bloom_level", "count"],
                "properties": {
                    "topic_id": UUID,
                    "type": {"enum": ["mcq", "true_false", "short"]},
                    "difficulty": {"enum": ["easy", "medium", "hard"]},
                    "bloom_level": {"enum": ["remember", "understand", "apply", "analyze", "evaluate", "create", None]},
                    "count": {"type": "integer", "minimum": 1, "maximum": MAX_QUESTIONS},
                },
            },
        },
    },
}

CITATION = {
    "type": "object", "additionalProperties": False,
    "required": ["chunk_id", "document_id", "origin", "locator", "quote"],
    "properties": {"chunk_id": UUID, "document_id": UUID, "origin": {"const": "class"},
                   "locator": {"type": "object", "minProperties": 1, "maxProperties": 1},
                   "quote": {"type": "string", "minLength": 20, "maxLength": 500}},
}

DRAFT = {
    "type": "object", "additionalProperties": False,
    "required": ["type", "difficulty", "bloom_level", "topic_id", "stem", "choices", "answer_key", "explanation",
                 "source_refs"],
    "properties": {
        "type": {"enum": ["mcq", "true_false", "short"]},
        "difficulty": {"enum": ["easy", "medium", "hard"]},
        "bloom_level": {"enum": ["remember", "understand", "apply", "analyze", "evaluate", "create", None]},
        "topic_id": UUID,
        "stem": {"type": "string", "minLength": 1, "maxLength": 4000},
        "choices": {"anyOf": [{"type": "null"}, {
            "type": "array", "minItems": 2, "maxItems": 6,
            "items": {"type": "object", "additionalProperties": False, "required": ["id", "text"],
                      "properties": {"id": {"enum": list(CHOICE_IDS)},
                                     "text": {"type": "string", "minLength": 1, "maxLength": 500}}}}]},
        "answer_key": {"oneOf": [
            {"type": "object", "additionalProperties": False, "required": ["choice_id"],
             "properties": {"choice_id": {"enum": [*CHOICE_IDS, "true", "false"]}}},
            {"type": "object", "additionalProperties": False, "required": ["model_answer", "rubric"],
             "properties": {"model_answer": {"type": "string", "minLength": 1, "maxLength": 4000},
                            "rubric": {"anyOf": [{"type": "null"}, {"type": "string", "maxLength": 4000}]}}}]},
        "explanation": {"type": "string", "minLength": 1, "maxLength": 4000},
        "source_refs": {"type": "array", "maxItems": 4, "items": {
            "type": "object", "additionalProperties": False, "required": ["document_id", "locator"],
            "properties": {"document_id": UUID, "locator": {
                "type": "object", "additionalProperties": False, "required": ["page"],
                "properties": {"page": {"type": "integer", "minimum": 1, "maximum": 2147483647}}}}}},
    },
}

RESPONSE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["protocol", "request_id", "course_id", "scope", "mock", "grounded", "model", "questions"],
    "properties": {
        "protocol": {"const": PROTOCOL},
        "request_id": UUID,
        "course_id": UUID,
        "scope": {"const": "class_only"},
        "mock": {"const": False},
        "grounded": {"const": True},
        "model": {"type": "object", "additionalProperties": False, "required": ["name", "version"],
                  "properties": {"name": {"type": "string", "minLength": 1, "maxLength": 100},
                                 "version": {"type": "string", "minLength": 1, "maxLength": 100}}},
        "questions": {"type": "array", "minItems": 1, "maxItems": MAX_QUESTIONS, "items": {
            "type": "object", "additionalProperties": False, "required": ["draft", "citations"],
            "properties": {"draft": DRAFT, "citations": {"type": "array", "minItems": 1, "maxItems": 4,
                                                         "items": CITATION}}}},
    },
}

CAPABILITIES = {"protocol": PROTOCOL, "service": "ai-service", "mock": False, "scopes": ["class_only"],
                "question_types": ["mcq", "true_false", "short"], "max_questions": MAX_QUESTIONS,
                "max_topics": MAX_TOPICS}

request_validator = Draft202012Validator(REQUEST_SCHEMA, format_checker=FormatChecker())
response_validator = Draft202012Validator(RESPONSE_SCHEMA, format_checker=FormatChecker())


def semantic_problem(request: dict) -> str | None:
    topic_ids = [t["topic_id"] for t in request["topics"]]
    if len(set(topic_ids)) != len(topic_ids):
        return "duplicate_topic"
    if any(r["topic_id"] not in topic_ids for r in request["rows"]):
        return "unknown_topic"
    if sum(r["count"] for r in request["rows"]) > MAX_QUESTIONS:
        return "too_many_questions"
    return None


def draft(g: generation.Generated) -> dict:
    s = g.slot
    if s.qtype == "mcq":
        choices = [{"id": CHOICE_IDS[i], "text": t} for i, t in enumerate(g.choices)]
        key = {"choice_id": CHOICE_IDS[g.answer_index]}
    elif s.qtype == "true_false":
        choices, key = None, {"choice_id": "true" if g.answer_bool else "false"}
    else:
        choices, key = None, {"model_answer": g.model_answer, "rubric": g.rubric}
    refs = []
    for c in g.citations:
        ref = {"document_id": c["document_id"], "locator": {"page": c["locator"]["page"]}} if "page" in c["locator"] else None
        if ref and ref not in refs:
            refs.append(ref)
    return {"type": s.qtype, "difficulty": s.difficulty, "bloom_level": s.bloom, "topic_id": s.topic_id,
            "stem": g.stem, "choices": choices, "answer_key": key, "explanation": g.explanation, "source_refs": refs}


async def generate_exam(request: dict, retriever, llm, settings, run_sync, model_version: str):
    slots = generation.assign_slots(request["topics"], request["rows"])
    passages = await generation.retrieve_topics(slots, request["course_id"], retriever, settings, run_sync)
    generated, completions = await generation.generate(
        slots, passages, llm, effort=settings.quiz_effort, limits=EXAM_LIMITS, language=settings.text_language,
        seed=request["request_id"], regenerate_within=REGENERATE_WITHIN_SECONDS)
    result = {"protocol": PROTOCOL, "request_id": request["request_id"], "course_id": request["course_id"],
              "scope": "class_only", "mock": False, "grounded": True,
              "model": {"name": (completions[0].model if completions else llm.model)[:100], "version": model_version},
              "questions": [{"draft": draft(g), "citations": g.citations} for g in generated]}
    return result, completions
