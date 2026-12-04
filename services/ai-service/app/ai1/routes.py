"""Real AI-1 provider routes (index, chat, quiz). Enabled with AI1_PROVIDER=real."""

from __future__ import annotations

import hashlib
import json

from fastapi import Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from . import answer, indexing, questions

PROFILES = {
    "index": ("studygraph.index/1", "documents", indexing.index_document),
    "chat": ("studygraph.chat/1", "answer", answer.chat_answer),
    "quiz": ("studygraph.quiz/1", "generate", questions.quiz_generate),
}

CAPABILITIES = {
    "index": {
        "protocol": "studygraph.index/1",
        "service": "ai-service",
        "mock": False,
        "completion": ["sync"],
        "max_request_bytes": 16777216,
        "locators": ["page", "section"],
    },
    "chat": {
        "protocol": "studygraph.chat/1",
        "service": "ai-service",
        "mock": False,
        "scopes": ["class_only", "class_plus_external"],
        "max_question_chars": 20000,
    },
    "quiz": {
        "protocol": "studygraph.quiz/1",
        "service": "ai-service",
        "mock": False,
        "scopes": ["class_only"],
        "question_types": ["mcq", "true_false"],
        "max_questions": 10,
        "max_topics": 5,
    },
}


def _canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def register(app, spec, make_validator, authorize, read_payload, wire_error) -> None:
    paths = spec["paths"]

    for profile, (protocol, action, handler) in PROFILES.items():
        cap_path = f"/ai/v1/{profile}/capabilities"
        act_path = f"/ai/v1/{profile}/{action}"

        cap_op = paths[cap_path]["get"]
        act_op = paths[act_path]["post"]

        cap_out = make_validator(cap_op["responses"]["200"]["content"]["application/json"]["schema"])
        act_in = make_validator(act_op["requestBody"]["content"]["application/json"]["schema"])
        act_out = make_validator(act_op["responses"]["200"]["content"]["application/json"]["schema"])

        def _make_cap(proto=protocol, cap=CAPABILITIES[profile], out_v=cap_out):
            async def cap_handler(request: Request):
                authorize(request, proto)
                out_v.validate(cap)
                return JSONResponse(cap)
            return cap_handler

        def _make_act(prof=profile, proto=protocol, fn=handler, in_v=act_in, out_v=act_out):
            async def act_handler(request: Request):
                authorize(request, proto)
                payload = await read_payload(request)
                if not in_v.is_valid(payload):
                    raise wire_error(422, "invalid_request", "Request does not match the protocol schema.")
                if prof == "index":
                    document = payload["document"]
                    content = {k: payload[k] for k in ("protocol", "document", "sections")}
                    digest = hashlib.sha256(_canonical(content)).hexdigest()
                    material = "\0".join((payload["protocol"], document["id"], document["course_id"], digest))
                    key = hashlib.sha256(material.encode()).hexdigest()
                    if (
                        digest != payload["content_digest"]
                        or key != payload["idempotency_key"]
                        or request.headers.getlist("Idempotency-Key") != [key]
                    ):
                        raise wire_error(400, "inconsistent_request", "Digest and key must match content.")
                result = await run_in_threadpool(fn, payload)
                out_v.validate(result)
                return JSONResponse(result)
            return act_handler

        app.add_api_route(cap_path, _make_cap(), methods=["GET"], name=cap_op["operationId"])
        app.add_api_route(act_path, _make_act(), methods=["POST"], name=act_op["operationId"])
