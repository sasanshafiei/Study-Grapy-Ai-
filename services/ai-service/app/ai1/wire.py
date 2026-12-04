"""The PROPOSED widenings of the shared request schemas (docs/ai1-contract-proposals.md), in one place.

Standard library only, so the contract tests (contracts/tests/test_ai1_proposed_wire.py) can load this file and
check Core API's real request builders against it without the provider's model dependencies. Each function takes
the published OpenAPI document and returns the published request schema plus exactly the proposed optional
fields; a request without them must still be a published request. Nothing here is approved until CE and AI
record it.
"""

from __future__ import annotations

import copy

# index/1 item 1: the course's topics, so chunks can be tagged (outside content_digest and idempotency_key).
TOPICS_SCHEMA = {"type": "array", "maxItems": 200, "items": {
    "type": "object", "additionalProperties": False, "required": ["topic_id", "name"],
    "properties": {"topic_id": {"$ref": "#/components/schemas/Uuid"},
                   "name": {"type": "string", "minLength": 1, "maxLength": 200}}}}

# chat/1 item 2: the student's recent turns in this course, oldest first, only to resolve follow-ups.
HISTORY_SCHEMA = {"type": "array", "maxItems": 6, "items": {
    "type": "object", "additionalProperties": False, "required": ["role", "text"],
    "properties": {"role": {"type": "string", "enum": ["user", "assistant"]},
                   "text": {"type": "string", "minLength": 1, "maxLength": 2000}}}}

# index/1 item 6: OpenStax attribution as CE sends it since WP-6 (no numeric revision; a git blob id instead).
REVISION_KEY_SCHEMA = {"type": "string", "pattern": "^[0-9a-f]{40}$"}


def _request(spec: dict, path: str) -> tuple[dict, dict]:
    schema = copy.deepcopy(spec["paths"][path]["post"]["requestBody"]["content"]["application/json"]["schema"])
    return schema, copy.deepcopy(spec["components"])


def openstax_attribution(published: dict) -> dict:
    """ExternalAttribution as oneOf: the published (Wikipedia) form unchanged, or the OpenStax form, which is the
    same object with revision_id null and a required 40-hex revision_key. Nothing else is relaxed."""
    openstax = copy.deepcopy(published)
    openstax["required"] = [*published["required"], "revision_key"]
    openstax["properties"]["revision_id"] = {"type": "null"}
    openstax["properties"]["revision_key"] = copy.deepcopy(REVISION_KEY_SCHEMA)
    return {"oneOf": [copy.deepcopy(published), openstax]}


def index_request_schema(spec: dict) -> dict:
    schema, components = _request(spec, "/ai/v1/index/documents")
    components["schemas"]["ExternalAttribution"] = openstax_attribution(components["schemas"]["ExternalAttribution"])
    for variant in components["schemas"]["IndexRequest"]["oneOf"]:
        variant["properties"]["topics"] = copy.deepcopy(TOPICS_SCHEMA)
    return {"components": components, **schema}


def chat_request_schema(spec: dict) -> dict:
    schema, components = _request(spec, "/ai/v1/chat/answer")
    components["schemas"]["ChatRequest"]["properties"]["history"] = copy.deepcopy(HISTORY_SCHEMA)
    return {"components": components, **schema}
