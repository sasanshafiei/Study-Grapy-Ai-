"""model_ranked/1: the AI-2 ranker orders core-api's own rule_based/1 candidates (decision 0003, D5).

Flow for one dashboard request (AI_RECOMMENDATIONS_ENABLED only):
1. The dashboard snapshot (app/dashboard/student.py) collects a RankingInput: the caller's topics with
   their committed graded attempts, the predictions the dashboard shows (pins, confirmed model,
   provenance, age: the existing M8 checks), the visible class and external material (M5/M6 rules,
   app/dashboard/materials.py) and whether a practice quiz can be started. Nothing else is read.
2. build_request() turns it into a studygraph.recommendations/1 request. Candidates are exactly what
   rule_based/1 may recommend: for a practised topic review_topic, its best class document, a practice
   quiz while quizzes can be started and its best external page; for an unpractised topic with class
   material that document and a practice quiz. Evidence: per practised topic its recent window (last
   <= 10 graded attempts: counts only) and its shown prediction (mastery, model version, through_seq,
   next_review_at). Learner and course are the mastery pseudonyms (app/mastery/pins.py); no user id,
   e-mail, name, question, answer or attempt id leaves core-api. If the course is larger than the
   protocol's limits (300 candidates, 500 evidence entries), whole topics are taken in a fixed order
   (practised topics weakest first, then unpractised topics with the most material) until the next
   topic would not fit.
3. The HTTP exchange (probe + rank) runs outside any database transaction, under one absolute
   deadline (AI_RECOMMENDATIONS_DEADLINE_SECONDS).
4. The reply passes AI-2's own check_response (vendored, byte-identical) plus CE checks: at most two
   evidence ids per item (the OpenAPI bound) and `not_practised` only for a topic without attempts.
   Any violation rejects the whole reply.
5. In a fresh transaction, the caller is authorized again and every chosen candidate is checked again
   (topic still in the course, document still visible); items that lost visibility during the upstream
   call are dropped.
6. Texts, titles, URLs, licences and evidence strength are rendered from core-api's records and
   templates only. Nothing the AI sent other than the order, the candidate ids and the reason code
   (from the allowlist) reaches the response.

Any failure returns None, and the dashboard keeps rule_based/1. Only fixed reason codes are logged.
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime

import anyio
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from ..auth import CurrentUser
from ..chat.client import ChatUpstreamError
from ..dashboard import materials
from ..dashboard.access import dashboard_not_allowed, require_student
from ..dashboard.materials import Material
from ..dashboard.recommendations import MAX_ITEMS, TopicEvidence, _document_target, _rec_id
from ..errors import ApiError
from ..mastery.pins import Pins, pins_of
from ..quiz.access import short_tx
from . import protocol
from .client import MODEL_NAME, MODEL_VERSION, Capabilities

log = logging.getLogger(__name__)

BASIS = "model_ranked/1"
MAX_REQUEST_BYTES = 256 * 1024
MAX_EVIDENCE_IDS = 2  # RecommendationItem.evidence_ids maxItems in the shared OpenAPI
REASON_TEXT = {
    "low_recent_accuracy": "{wrong} of your last {window} answers in {name} were incorrect.",
    "low_prediction": "The learning model estimates that {name} needs more practice.",
    "review_due": "{name} is due for review.",
    "not_practised": "You have not practised {name} yet, and this course has material on it.",
}


@dataclass(frozen=True)
class RankingInput:
    """Everything the adapter may use, taken from the dashboard's snapshot (already authorized)."""

    user_id: uuid.UUID
    course_id: uuid.UUID
    topics: tuple[TopicEvidence, ...]
    predictions: dict  # topic id -> the dashboard's shown prediction (app/dashboard/student.py)
    class_docs: dict[uuid.UUID, Material]
    external_docs: dict[uuid.UUID, Material]
    quiz_available: bool


@dataclass(frozen=True)
class Candidate:
    candidate_id: str
    type: str
    topic: TopicEvidence
    material: Material | None = None


@dataclass
class RankRequest:
    body: dict
    candidates: dict[str, Candidate] = field(default_factory=dict)


class Fallback(Exception):
    """Serve rule_based/1; `reason` is a fixed code, safe to log."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# --- request ------------------------------------------------------------------------------------------------


def _weakness(topic: TopicEvidence, predictions: dict) -> float:
    accuracy = topic.recent_correct / topic.recent_n if topic.recent_n else 1.0
    prediction = predictions.get(topic.topic_id)
    return min(accuracy, prediction["mastery"]) if prediction else accuracy


def _ordered_topics(inp: RankingInput) -> list[TopicEvidence]:
    practised = [t for t in inp.topics if t.attempts > 0]
    practised.sort(key=lambda t: (
        _weakness(t, inp.predictions), -t.recent_n,
        -(t.last_attempt_at.timestamp() if isinstance(t.last_attempt_at, datetime) else 0.0), t.name, str(t.topic_id),
    ))  # fmt: skip
    fresh = [t for t in inp.topics if t.attempts == 0 and t.topic_id in inp.class_docs]
    fresh.sort(key=lambda t: (-inp.class_docs[t.topic_id].chunks, t.name, str(t.topic_id)))
    return practised + fresh


def _topic_candidates(inp: RankingInput, topic: TopicEvidence) -> list[tuple[str, Material | None]]:
    class_doc, external_doc = inp.class_docs.get(topic.topic_id), inp.external_docs.get(topic.topic_id)
    if topic.attempts == 0:
        return [("class_material", class_doc)] + ([("practice_quiz", None)] if inp.quiz_available else [])
    found: list[tuple[str, Material | None]] = [("review_topic", None)]
    if class_doc is not None:
        found.append(("class_material", class_doc))
    if inp.quiz_available:
        found.append(("practice_quiz", None))
    if external_doc is not None:
        found.append(("external_resource", external_doc))
    return found


def _topic_evidence(inp: RankingInput, topic: TopicEvidence) -> list[dict]:
    tid = str(topic.topic_id)
    found = []
    if topic.recent_n >= 1:
        found.append({"kind": "recent_window", "topic_id": tid, "window": topic.recent_n, "correct": topic.recent_correct})
    prediction = inp.predictions.get(topic.topic_id)
    if prediction is not None and prediction["through_seq"] >= 1:
        found.append({"kind": "prediction", "topic_id": tid, "mastery": prediction["mastery"],
                      "model_version": prediction["model"]["version"], "through_seq": prediction["through_seq"],
                      "next_review_at": prediction["next_review_at"]})  # fmt: skip
    return found


def build_request(inp: RankingInput, pins: Pins, caps: Capabilities) -> RankRequest:
    max_items = min(MAX_ITEMS, protocol.MAX_ITEMS, caps.max_items)
    max_candidates = min(protocol.MAX_CANDIDATES, caps.max_candidates)
    max_evidence = min(protocol.MAX_EVIDENCE, caps.max_evidence)
    candidates: list[dict] = []
    evidence: list[dict] = []
    chosen: dict[str, Candidate] = {}
    for topic in _ordered_topics(inp):
        cands, evs = _topic_candidates(inp, topic), _topic_evidence(inp, topic)
        if len(candidates) + len(cands) > max_candidates or len(evidence) + len(evs) > max_evidence:
            break  # deterministic bound: whole topics in priority order
        for kind, material in cands:
            cid = f"c{len(candidates) + 1}"
            entry = {"candidate_id": cid, "type": kind, "topic_id": str(topic.topic_id)}
            if material is not None:
                entry["document_id"] = str(material.document_id)
            candidates.append(entry)
            chosen[cid] = Candidate(cid, kind, topic, material)
        for ev in evs:
            evidence.append({"evidence_id": f"e{len(evidence) + 1}", **ev})
    body = {
        "protocol": protocol.PROTOCOL,
        "request_id": str(uuid.uuid4()),
        "learner_ref": pins.learner_ref(inp.user_id, inp.course_id),
        "course_ref": pins.course_ref(inp.course_id),
        "max_items": max_items,
        "evidence": evidence,
        "candidates": candidates,
    }
    try:
        protocol.validate_request(body)
    except protocol.ProtocolError:
        raise Fallback("request_invalid") from None
    return RankRequest(body, chosen)


def encode(body: dict) -> bytes:
    data = json.dumps(body, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    if len(data) > MAX_REQUEST_BYTES:
        raise Fallback("request_too_large")
    return data


# --- reply --------------------------------------------------------------------------------------------------


def check_reply(request: RankRequest, reply: object) -> list[dict]:
    """AI-2's check_response (all or nothing) plus CE's checks; returns the items in the model's order."""
    try:
        result = protocol.check_response(request.body, reply, MODEL_NAME, MODEL_VERSION)
    except protocol.ProtocolError:
        raise Fallback("invalid_response") from None
    for item in result["items"]:
        if len(item["evidence_ids"]) > MAX_EVIDENCE_IDS:
            raise Fallback("invalid_response")
        practised = request.candidates[item["candidate_id"]].topic.attempts > 0
        if (item["reason_code"] == "not_practised") == practised:
            raise Fallback("invalid_response")  # contradicts core-api's own attempt records
    return result["items"]


def recheck(factory: sessionmaker[Session], user: CurrentUser, course_id: uuid.UUID, chosen: list[Candidate]) -> set[str]:
    """Fresh transaction: authorize again (ApiError when lost) and keep the candidates still visible."""
    with short_tx(factory, read_only=True) as session:
        require_student(session, user, course_id, dashboard_not_allowed)
        topic_ids = list({c.topic.topic_id for c in chosen})
        present = set(
            session.execute(
                text("SELECT id FROM topics WHERE course_id = :c AND id = ANY(:ids)"), {"c": course_id, "ids": topic_ids}
            ).scalars()
        ) if topic_ids else set()  # fmt: skip
        visible: set[str] = set()
        for cand in chosen:
            if cand.topic.topic_id not in present:
                continue
            if cand.material is not None and not materials.visible_document(session, course_id, cand.material.document_id):
                continue
            visible.add(cand.candidate_id)
        return visible


def _render_item(cand: Candidate, reason_code: str) -> dict:
    topic = cand.topic
    if reason_code == "not_practised":
        evidence, strength = {"window": 0, "correct": 0, "attempt_ids": []}, "none"
    else:
        evidence = {"window": topic.recent_n, "correct": topic.recent_correct,
                    "attempt_ids": [str(a) for a in topic.recent_attempt_ids]}  # fmt: skip
        strength = "limited" if topic.recent_n < 5 else "moderate"
    text_ = REASON_TEXT[reason_code].format(
        name=topic.name, window=topic.recent_n, wrong=topic.recent_n - topic.recent_correct
    )
    if cand.type == "review_topic":
        target = {"kind": "topic", "topic_id": str(topic.topic_id)}
    elif cand.type == "practice_quiz":
        # as rule_based/1: easy below 40 % recent accuracy and for an unpractised topic, else medium
        medium = topic.recent_n > 0 and topic.recent_correct / topic.recent_n >= 0.4
        target = {"kind": "quiz", "topic_ids": [str(topic.topic_id)], "difficulty": "medium" if medium else "easy"}
    else:
        assert cand.material is not None
        target = _document_target(cand.material)
    reason = {"code": reason_code, "text": text_, "evidence": evidence}
    return {
        "id": _rec_id(cand.type, topic.topic_id, target, {"basis": BASIS, "code": reason_code, **evidence}),
        "type": cand.type,
        "topic_id": str(topic.topic_id),
        "topic_name": topic.name,
        "basis": BASIS,
        "evidence_strength": strength,
        "reason": reason,
        "target": target,
    }


def render(request: RankRequest, items: list[dict], visible: set[str]) -> dict:
    rendered = [
        _render_item(request.candidates[item["candidate_id"]], item["reason_code"])
        for item in items
        if item["candidate_id"] in visible
    ]
    if items and not rendered:
        raise Fallback("candidates_withdrawn")
    return {"basis": BASIS, "items": rendered[:MAX_ITEMS], "empty_reason": None if rendered else "no_rule_matched"}


# --- entry point ---------------------------------------------------------------------------------------------


async def recommend(state, user: CurrentUser, course_id: uuid.UUID, inp: RankingInput) -> dict | None:
    """model_ranked/1 recommendations, or None to keep rule_based/1. Raises only ApiError (access lost)."""
    settings = state.settings
    client = getattr(state, "recommendation_client", None)
    try:
        if client is None or not client.configured:
            raise Fallback("unconfigured")
        pins = pins_of(settings)
        if pins is None:
            raise Fallback("no_pseudonym_pins")
        with anyio.fail_after(settings.ai_recommendations_deadline_seconds):
            caps = await client.capabilities()
            if not caps.ready:
                raise Fallback(f"not_ready_{caps.reason}"[:60])
            request = build_request(inp, pins, caps)
            if not request.body["candidates"]:
                raise Fallback("no_candidates")
            reply = await client.rank(encode(request.body), course_id=course_id)
        items = check_reply(request, reply)
        chosen = [request.candidates[i["candidate_id"]] for i in items]
        visible = await run_in_threadpool(recheck, state.session_factory, user, course_id, chosen)
        result = render(request, items, visible)
    except ApiError:
        raise
    except Fallback as exc:
        log.warning("recommendations_fallback basis=rule_based/1 reason=%s", exc.reason)
        return None
    except TimeoutError:
        log.warning("recommendations_fallback basis=rule_based/1 reason=deadline")
        return None
    except ChatUpstreamError as exc:
        log.warning("recommendations_fallback basis=rule_based/1 reason=upstream_%s", exc.code)
        return None
    except Exception as exc:  # never break the dashboard; log the class only
        log.warning("recommendations_fallback basis=rule_based/1 reason=error_%s", type(exc).__name__)
        return None
    log.info("recommendations_served basis=%s items=%d", BASIS, len(result["items"]))
    return result
