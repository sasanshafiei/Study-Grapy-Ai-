"""Real studygraph.recommendations/1 provider routes (AI-2). Enabled with RECOMMENDATIONS_PROVIDER=real.

Configuration (environment):
- MASTERY_PARAMS_PATH   the served BKT parameter JSON (default: app/mastery/params/bkt_assist09.json);
                        the ranker turns a mastery prediction into P(correct) with the same parameters

The ranker is stateless: it reads nothing but the request, keeps nothing, and gives the same
response for the same request. Its identity (`studygraph-rank` / `0.1.0`) is what CE pins
(decision 0003, D5).

Every request passes the shared schema and then `protocol.validate_request` (the rules the schema
cannot express: one evidence of each kind per topic, `correct` <= `window`, full pattern matches).
Every response passes `protocol.check_response`, the check core-api applies, before it is sent:
a response that core-api would reject is a provider bug and is never served.

Transport rules (bearer token, protocol header, strict JSON, byte limit, error envelope) are the
shared ones from app/main.py, injected by `register` so every provider behaves the same.

When the request asks for the PROPOSED studygraph.usage/1 (core-api does while LLM_USAGE_ACCEPT_PROPOSED_HEADERS
is on), a ranked response carries its headers: model `studygraph-rank`, the model version as prompt version (there
is no prompt), 0 input and 0 output tokens (no LLM call: a measured zero) and the ranker's own latency.
"""

from __future__ import annotations

import os
import time

from fastapi import Request
from fastapi.responses import JSONResponse

from .. import usage
from ..mastery import model as mastery_model
from . import protocol, ranker

PROTOCOL = protocol.PROTOCOL


def enabled() -> bool:
    return os.environ.get("RECOMMENDATIONS_PROVIDER", "fixture").strip().lower() == "real"


def capabilities() -> dict:
    return {
        "protocol": PROTOCOL, "service": "ai-service", "mock": False,
        "model": {"name": ranker.MODEL_NAME, "version": ranker.MODEL_VERSION},
        "max_items": protocol.MAX_ITEMS, "max_evidence": protocol.MAX_EVIDENCE,
        "max_candidates": protocol.MAX_CANDIDATES,
    }  # fmt: skip


def register(app, spec, make_validator, authorize, read_payload, wire_error) -> None:
    params = mastery_model.load_params(os.environ.get("MASTERY_PARAMS_PATH") or None)
    caps = capabilities()
    paths = spec["paths"]
    cap_op = paths["/ai/v1/recommendations/capabilities"]["get"]
    rank_op = paths["/ai/v1/recommendations/rank"]["post"]
    cap_out = make_validator(cap_op["responses"]["200"]["content"]["application/json"]["schema"])
    rank_in = make_validator(rank_op["requestBody"]["content"]["application/json"]["schema"])
    rank_out = make_validator(rank_op["responses"]["200"]["content"]["application/json"]["schema"])
    cap_out.validate(caps)

    async def recommendations_capabilities(request: Request):
        authorize(request, PROTOCOL)
        return JSONResponse(caps)

    async def recommendations_rank(request: Request):
        authorize(request, PROTOCOL)
        started = time.monotonic()
        payload = await read_payload(request)
        if not rank_in.is_valid(payload):
            raise wire_error(422, "invalid_request", "Request does not match the protocol schema.")
        try:
            protocol.validate_request(payload)
        except protocol.ProtocolError:
            raise wire_error(422, "invalid_request", "Request does not follow studygraph.recommendations/1.") from None
        result = ranker.build_response(payload, params)
        try:
            protocol.check_response(payload, result, ranker.MODEL_NAME, ranker.MODEL_VERSION)
        except protocol.ProtocolError:
            raise wire_error(500, "internal_error", "The ranker produced a response outside the protocol.") from None
        rank_out.validate(result)
        headers = None
        if usage.requested(request):
            headers = usage.headers(payload["request_id"], ranker.MODEL_NAME, ranker.MODEL_VERSION,
                                    int((time.monotonic() - started) * 1000), 0, 0)
        return JSONResponse(result, headers=headers)

    app.add_api_route("/ai/v1/recommendations/capabilities", recommendations_capabilities, methods=["GET"],
                      name=cap_op["operationId"])
    app.add_api_route("/ai/v1/recommendations/rank", recommendations_rank, methods=["POST"],
                      name=rank_op["operationId"])
