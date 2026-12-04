"""Practice quizzes for studygraph.quiz/1 (capstone p.6, step 9). Class material only (CE's only quiz scope).

Slots are fixed before any model call: questions are spread round-robin over the requested topics, the negotiated
types alternate, "mixed" cycles easy/medium/hard and true/false targets alternate. A true/false slot that fails is
regenerated once as multiple choice when the request allows it (CE accepts any requested type per question). The
response is whole or nothing, exactly like CE's acceptance rule.
"""

from __future__ import annotations

from . import generation
from .generation import QUIZ_LIMITS, Slot

PROTOCOL = "studygraph.quiz/1"
LEVELS = ("easy", "medium", "hard")


def plan(request: dict) -> list[Slot]:
    topics, types = request["topics"], request["question_types"]
    rows = []
    for i in range(request["count"]):
        difficulty = LEVELS[i % 3] if request["difficulty"] == "mixed" else request["difficulty"]
        # Alternate per topic (round + topic index): every topic gets a mix, whatever the number of topics.
        qtype = types[(i // len(topics) + i % len(topics)) % len(types)]
        rows.append({"topic_id": topics[i % len(topics)]["topic_id"], "type": qtype, "difficulty": difficulty,
                     "bloom_level": None, "count": 1})
    return generation.assign_slots(topics, rows)


def question(g: generation.Generated) -> dict:
    return {"topic_id": g.slot.topic_id, "type": g.slot.qtype, "difficulty": g.slot.difficulty, "stem": g.stem,
            "choices": list(g.choices) if g.slot.qtype == "mcq" else None,
            "answer": g.answer_index if g.slot.qtype == "mcq" else g.answer_bool,
            "hint": g.hint, "explanation": g.explanation, "citations": g.citations}


async def generate_quiz(request: dict, retriever, llm, settings, run_sync, model_version: str):
    slots = plan(request)
    passages = await generation.retrieve_topics(slots, request["course_id"], retriever, settings, run_sync)
    generated, completions = await generation.generate(
        slots, passages, llm, effort=settings.quiz_effort, limits=QUIZ_LIMITS, language=settings.text_language,
        seed=request["request_id"], regenerate_within=settings.quiz_regenerate_within_seconds,
        true_false_fallback="mcq" if "mcq" in request["question_types"] else None)
    result = {"protocol": request["protocol"], "request_id": request["request_id"], "course_id": request["course_id"],
              "scope": request["scope"], "mock": False, "grounded": True,
              "model": {"name": (completions[0].model if completions else llm.model)[:100], "version": model_version},
              "questions": [question(g) for g in generated]}
    return result, completions
