"""PROPOSED wire changes (docs/ai1-contract-proposals.md): Core API's real request builders against the published
contract and against the AI-1 provider's widened request schemas (services/ai-service/app/ai1/wire.py).

What this pins down, for CE + AI sign-off:
- without the proposed fields every request is exactly a published request (the flags are off by default);
- with them, the published contract refuses the request and the proposal accepts it, and nothing else changes;
- the OpenStax attribution CE sends since WP-6 is refused by the published contract and accepted by the narrow
  proposal, while the proposal still refuses every other shape (no silent relaxation).
"""

import importlib.util
import json
import uuid
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator, FormatChecker

from app.chat.protocol import Limits, build_request as chat_request
from app.indexing.payload import build_request as index_request

ROOT = Path(__file__).resolve().parents[2]
SPEC = yaml.safe_load((ROOT / "contracts" / "ai-service.openapi.yaml").read_text())
_spec = importlib.util.spec_from_file_location("ai1_wire", ROOT / "services/ai-service/app/ai1/wire.py")
wire = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wire)

COURSE, DOC = uuid.uuid4(), uuid.uuid4()
TOPICS = [{"id": uuid.uuid4(), "course_id": COURSE, "name": "Photosynthesis"},
          {"id": uuid.uuid4(), "course_id": COURSE, "name": "Cellular respiration"}]


def published(path):
    schema = SPEC["paths"][path]["post"]["requestBody"]["content"]["application/json"]["schema"]
    return Draft202012Validator({"components": SPEC["components"], **schema}, format_checker=FormatChecker())


INDEX_PUBLISHED = published("/ai/v1/index/documents")
CHAT_PUBLISHED = published("/ai/v1/chat/answer")
INDEX_PROPOSED = Draft202012Validator(wire.index_request_schema(SPEC), format_checker=FormatChecker())
CHAT_PROPOSED = Draft202012Validator(wire.chat_request_schema(SPEC), format_checker=FormatChecker())


def pdf_metadata():
    return {"id": DOC, "course_id": COURSE, "origin": "class", "kind": "notes", "title": "Lecture 4.pdf", "url": None,
            "licence": None, "language": "en", "content_hash": "a" * 64, "page_count": 2}


def pdf_sections():
    return [{"ordinal": 0, "text": "Photosynthesis happens in chloroplasts.", "locator": {"page": 1}},
            {"ordinal": 1, "text": "Respiration releases energy.", "locator": {"page": 2}}]


def external(provenance):
    metadata = {"id": DOC, "course_id": COURSE, "origin": "external", "kind": "article", "title": "Photosynthesis",
                "url": "https://openstax.org/books/biology-2e/pages/8-1", "licence": "CC BY 4.0", "language": "en",
                "content_hash": None, "page_count": None, "_provenance": provenance}
    rows = [{"ordinal": 0, "text": "Lead text.", "locator": {"anchor": None, "heading": None, "level": 0}},
            {"ordinal": 1, "text": "Light reactions.", "locator": {"anchor": "light", "heading": "Light", "level": 2}}]
    return metadata, rows


def provenance(**overrides):
    values = {"page_id": 12345, "revision_id": 678901, "revision_url": "https://en.wikipedia.org/w/index.php?oldid=678901",
              "canonical_url": "https://en.wikipedia.org/wiki/Photosynthesis",
              "licence_url": "https://creativecommons.org/licenses/by-sa/4.0/",
              "attribution": "Wikipedia contributors", "provider": "wikipedia"}
    values.update(overrides)
    return values


OPENSTAX = provenance(revision_id=None, revision_key="0123456789abcdef0123456789abcdef01234567", provider="openstax",
                      revision_url="https://github.com/openstax/osbooks-biology-bundle/blob/0123456/modules/m1/index.cnxml",
                      canonical_url="https://openstax.org/books/biology-2e/pages/8-1",
                      licence_url="https://creativecommons.org/licenses/by/4.0/", attribution="OpenStax Biology 2e")


def body(request):
    return json.loads(request.body)


def errors(validator, instance):
    return list(validator.iter_errors(instance))


def test_published_requests_stay_published_under_the_proposal():
    for request in (index_request(pdf_metadata(), pdf_sections()), index_request(*external(provenance()))):
        assert not errors(INDEX_PUBLISHED, body(request)) and not errors(INDEX_PROPOSED, body(request))
    chat = chat_request(uuid.uuid4(), COURSE, "class_only", "What is photosynthesis?", Limits(8000, 16, 16))
    assert not errors(CHAT_PUBLISHED, chat) and not errors(CHAT_PROPOSED, chat)


def test_topics_need_the_proposal_and_nothing_else():
    request = body(index_request(pdf_metadata(), pdf_sections(), TOPICS))
    refused = errors(INDEX_PUBLISHED, request)
    assert refused and not errors(INDEX_PUBLISHED, {k: v for k, v in request.items() if k != "topics"})
    assert not errors(INDEX_PROPOSED, request)
    request["topics"][0]["extra"] = 1
    assert errors(INDEX_PROPOSED, request)


def test_history_needs_the_proposal_and_nothing_else():
    history = [{"role": "user", "text": "What is photosynthesis?"},
               {"role": "assistant", "text": "Plants make sugar from light [1]."}]
    chat = chat_request(uuid.uuid4(), COURSE, "class_only", "Where does it take place?", Limits(8000, 16, 16), history)
    assert errors(CHAT_PUBLISHED, chat) and not errors(CHAT_PROPOSED, chat)
    for bad in ([{"role": "system", "text": "x"}], [{"role": "user", "text": ""}], [{"role": "user", "text": "x"}] * 7):
        assert errors(CHAT_PROPOSED, {**chat, "history": bad})


def test_openstax_attribution_is_refused_today_and_accepted_by_the_narrow_proposal():
    request = body(index_request(*external(OPENSTAX)))
    attribution = request["document"]["attribution"]
    assert attribution["revision_id"] is None and len(attribution["revision_key"]) == 40
    assert errors(INDEX_PUBLISHED, request)  # the drift the proposal resolves
    assert not errors(INDEX_PROPOSED, request)


@pytest.mark.parametrize("change", [
    {"revision_key": "0123456789abcdef0123456789abcdef01234567"},  # a key next to a numeric revision
    {"revision_id": None},  # neither a revision nor a key
    {"revision_id": None, "revision_key": "0123456789ABCDEF0123456789ABCDEF01234567"},  # not lowercase hex
    {"revision_id": None, "revision_key": "0123456789abcdef"},  # not 40 characters
    {"revision_id": None, "revision_key": "0123456789abcdef0123456789abcdef01234567", "extra": 1},
])
def test_the_proposal_relaxes_nothing_else(change):
    request = body(index_request(*external(provenance())))
    request["document"]["attribution"].update(change)
    assert errors(INDEX_PROPOSED, request)
