"""studygraph.index/1, real provider: CE-shaped requests, replay, conflicts and safe failures."""

import json

import pytest

from ai1_app import (CLASS_DOC, CLASS_PAGES, COURSE, EXTERNAL_DOC, EXTERNAL_SECTIONS, OTHER_COURSE, TOPIC_PHOTO,
                     TOPIC_RESP, build, headers)
from ai1_fakes import index_request
from conftest import ROOT

PROTOCOL = "studygraph.index/1"


def post(client, req, key=None):
    return client.post("/ai/v1/index/documents", json=req,
                       headers=headers(PROTOCOL, **{"Idempotency-Key": key or req["idempotency_key"]}))


@pytest.fixture
def app(monkeypatch):
    return build(monkeypatch)


def test_capabilities_are_real_and_negotiate_section_locators(app):
    client, _, _ = app
    body = client.get("/ai/v1/index/capabilities", headers=headers(PROTOCOL)).json()
    assert body["mock"] is False and "sync" in body["completion"] and body["locators"] == ["page", "section"]
    assert body["max_request_bytes"] == 16777216


def test_index_commits_once_and_replays_without_models(monkeypatch):
    client, runtime, db = build(monkeypatch)
    req = index_request(CLASS_DOC, COURSE, CLASS_PAGES)
    first = post(client, req)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["replayed"] is False and body["section_count"] == 3 and "mock" not in body
    assert body["chunk_count"] == len(db.chunks) >= 3 and db.commits == 1
    stored = db.generations[CLASS_DOC]
    assert stored["model"] == "test/hash-embedder" and stored["version"] == "1"
    for c in db.chunks:  # every chunk is evidence revision 0009 accepts
        assert c["text"] in dict((p, t) for p, t in CLASS_PAGES)[c["locator"]["page"]]
        assert len(c["embedding"]) == 384
    # Replay answers from the stored generation, even while the models are unavailable.
    runtime.hub._state, runtime.hub._embedder = "loading", None
    again = post(client, req)
    assert again.status_code == 200 and again.json() == {**body, "replayed": True} and db.commits == 1


def test_changed_content_for_an_indexed_document_is_a_conflict(app):
    client, _, _ = app
    assert post(client, index_request(CLASS_DOC, COURSE, CLASS_PAGES)).status_code == 200
    changed = index_request(CLASS_DOC, COURSE, [(1, "Different text."), *CLASS_PAGES[1:]])
    reply = post(client, changed)
    assert reply.status_code == 409 and reply.json()["error"] == {
        "code": "generation_conflict", "message": "The index could not be written.", "retryable": False}


def test_course_mismatch_and_inconsistent_requests_are_refused(app):
    client, _, _ = app
    reply = post(client, index_request(CLASS_DOC, OTHER_COURSE, CLASS_PAGES))
    assert reply.status_code == 409 and reply.json()["error"]["code"] == "course_mismatch"
    req = index_request(CLASS_DOC, COURSE, CLASS_PAGES)
    assert post(client, req, key="0" * 64).status_code == 400
    tampered = {**req, "sections": [*req["sections"][:2], {**req["sections"][2], "text": "Tampered."}]}
    assert post(client, tampered).json()["error"]["code"] == "inconsistent_request"


def test_missing_live_claim_is_retryable(monkeypatch):
    client, _, db = build(monkeypatch)
    db.documents[CLASS_DOC].claim = False
    reply = post(client, index_request(CLASS_DOC, COURSE, CLASS_PAGES))
    assert reply.status_code == 409 and reply.json()["error"]["retryable"] is True


def test_section_documents_and_openstax_attribution(app):
    client, _, db = app
    openstax = {"provider": "openstax", "page_id": 3, "revision_id": None, "revision_key": "a" * 40,
                "revision_url": "https://openstax.org/books/biology/pages/8-1", "canonical_url": "https://openstax.org/books/biology",
                "licence_url": "https://creativecommons.org/licenses/by/4.0/", "attribution": "OpenStax Biology 2e."}
    req = index_request(EXTERNAL_DOC, COURSE, EXTERNAL_SECTIONS, origin="external", section_doc=True, attribution=openstax)
    reply = post(client, req)
    assert reply.status_code == 200, reply.text
    assert {json.dumps(c["locator"]) for c in db.chunks} == {'{"section": "Introduction"}', '{"section": "Photosynthesis"}'}
    # The shared OpenAPI (pre WP-6) still rejects this attribution: reported as contract drift for CE + AI sign-off.
    import app.main as main

    schema = main.SPEC["paths"]["/ai/v1/index/documents"]["post"]["requestBody"]["content"]["application/json"]["schema"]
    assert not main.validator(schema).is_valid(req)


def test_published_fixture_request_is_accepted(monkeypatch):
    from ai1_fakes import FakeDatabase, FakeDocument

    fixture = json.loads((ROOT / "contracts/fixtures/index.json").read_text())["request"]
    db = FakeDatabase()
    db.documents[fixture["document"]["id"]] = FakeDocument(fixture["document"]["course_id"], "class", fixture["sections"])
    client, _, _ = build(monkeypatch, db)
    reply = post(client, fixture)
    assert reply.status_code == 200 and reply.json()["chunk_count"] == 2


def test_unconfigured_warming_and_unauthorized(monkeypatch):
    client, _, _ = build(monkeypatch, drop=("AI1_INDEXER_DATABASE_URL",))
    reply = client.get("/ai/v1/index/capabilities", headers=headers(PROTOCOL))
    assert reply.status_code == 503 and reply.json()["error"]["code"] == "unconfigured"
    assert post(client, index_request(CLASS_DOC, COURSE, CLASS_PAGES)).json()["error"]["code"] == "unconfigured"
    client, _, _ = build(monkeypatch, ready=False)
    assert client.get("/ai/v1/index/capabilities", headers=headers(PROTOCOL)).json()["error"]["code"] == "warming_up"
    reply = post(client, index_request(CLASS_DOC, COURSE, CLASS_PAGES))
    assert reply.status_code == 503 and reply.json()["error"] == {
        "code": "warming_up", "message": "Retrieval models are not ready.", "retryable": True}
    assert client.get("/ai/v1/index/capabilities", headers=headers(PROTOCOL, token="x" * 40)).status_code == 401
    assert client.get("/ai/v1/index/capabilities", headers=headers("studygraph.chat/1")).status_code == 400


GENETICS = "00000000-0000-4000-8000-0000000000a3"


def test_listed_topics_tag_the_chunks_they_score_for(monkeypatch):
    # Proposed optional `topics` (docs/ai1-contract-proposals.md): tags go to commit_index_generation's topic_ids.
    client, _, db = build(monkeypatch, env={"AI1_MIN_TOPIC_RERANK_SCORE": "0"})
    topics = [{"topic_id": TOPIC_PHOTO, "name": "Photosynthesis"}, {"topic_id": TOPIC_RESP, "name": "Cellular respiration"},
              {"topic_id": GENETICS, "name": "Genetics"}, {"topic_id": TOPIC_PHOTO, "name": "Photosynthesis"}]
    req = {**index_request(CLASS_DOC, COURSE, CLASS_PAGES), "topics": topics}
    reply = post(client, req)
    assert reply.status_code == 200, reply.text
    tags = {}
    for c in db.chunks:
        tags.setdefault(c["locator"]["page"], set()).update(c["topic_ids"])
    assert tags == {1: {TOPIC_PHOTO}, 2: set(), 3: {TOPIC_RESP}}
    # topics are outside the document identity: the same content with other topics replays the first generation
    again = post(client, {**req, "topics": topics[:1]})
    assert again.status_code == 200 and again.json()["replayed"] is True and db.commits == 1
    # without topics nothing changes: no topic_ids are sent at all
    plain = post(client, index_request(EXTERNAL_DOC, COURSE, EXTERNAL_SECTIONS, origin="external", section_doc=True))
    assert plain.status_code == 200 and all("topic_ids" not in c for c in db.chunks if c["document_id"] == EXTERNAL_DOC)


def test_a_chunk_keeps_at_most_five_topics(monkeypatch):
    client, _, db = build(monkeypatch, env={"AI1_MIN_TOPIC_RERANK_SCORE": "0"})
    topics = [{"topic_id": f"00000000-0000-4000-8000-0000000001{i:02d}", "name": f"Photosynthesis part {i}"}
              for i in range(7)]
    assert post(client, {**index_request(CLASS_DOC, COURSE, CLASS_PAGES), "topics": topics}).status_code == 200
    assert max(len(c["topic_ids"]) for c in db.chunks) == 5


@pytest.mark.parametrize("topics", [
    [{"topic_id": "not-a-uuid", "name": "Photosynthesis"}],
    [{"topic_id": TOPIC_PHOTO, "name": ""}],
    [{"topic_id": TOPIC_PHOTO, "name": "Photosynthesis", "extra": 1}],
    [{"topic_id": TOPIC_PHOTO}],
    [{"topic_id": TOPIC_PHOTO, "name": "x"}] * 201,
])
def test_malformed_topics_are_refused(app, topics):
    client, _, db = app
    reply = post(client, {**index_request(CLASS_DOC, COURSE, CLASS_PAGES), "topics": topics})
    assert reply.status_code == 422 and reply.json()["error"]["code"] == "invalid_request" and db.commits == 0
