# 0004 — Topic extraction sign-off: studygraph.topics/1 (REQ-036)

Status: **accepted**, 2026-12-08. Proposed by AI-2. CE-1 (emirbakac) delegated CE's approval of this work to
AI-2, which counts as the CE member's approval (`CONTRIBUTING.md`: one CE and one AI member). The follow-ups under
"Consequences" retire the PROPOSED gate; until they are merged, the switches stay off on shared stacks.

Date: 2026-12-08

## Context

Both sides of topic extraction are merged and switched off:

- AI-2's provider, `studygraph-topics` 0.1.0, behind `TOPICS_PROVIDER=real` (pull request #63);
- CE-1's adapter, revision 0016, behind `TOPIC_EXTRACTION_ENABLED` plus
  `TOPIC_EXTRACTION_ACCEPT_PROPOSED_PROTOCOL` (pull request #64).

[topic-extraction-handoff.md](../topic-extraction-handoff.md) lists what is still open: the two changes AI-2
made to the drafted exchange, and the CE adapter's defaults ("Open decisions"). This record settles them
so the profile can leave PROPOSED. `contracts/tests/test_ce_topics_adapter.py` runs CE's client and
verifier against AI-2's real extractor and passes.

## Decision

**T1 — The exchange is the one both sides implement.**

- `GET /ai/v1/topics/capabilities` and `POST /ai/v1/topics/extract`, bearer service token,
  `X-StudyGraph-Protocol: studygraph.topics/1`, one bounded synchronous call.
- The request carries ids and digests only: `request_id`, `course_id`, 1..200 `documents`
  (`document_id`, `content_digest`), `max_topics` 1..20, `max_queries_per_topic` 3..5.
- The reply has 1..`max_topics` topics. Names are 2..120 characters and unique ignoring case and
  whitespace. Each topic has 3..`max_queries_per_topic` query candidates and 1..5 evidence items.
- **Evidence names a chunk**, `{document_id, chunk_id}`, not a section ordinal. CE maps the chunk to its
  section and checks that it belongs to the generation whose digest CE sent (`stale_evidence` otherwise).
  This replaces the AI-side digest check: the AI's read path has no digests.
- **409 `content_changed`**: a listed document has no indexed class content. **422
  `insufficient_material`**: the material yields no topic. 503 `unconfigured`: the provider has no
  read access. Errors use the shared envelope.
- Capabilities: `mock: false`, `origins: ["class"]`, `max_documents` 200, `max_topics` 20, queries 3..5.

**T2 — Pinned model.** `studygraph-topics` / `0.1.0`. A new version is a reviewed pin upgrade approved
by CE-1, as for mastery and the ranker. CE refuses any other model and any `mock: true` reply.

*Pin upgrade, 2026-12-08:* `studygraph-topics` / `0.2.0`, approved for CE-1 (whose work AI-2 has taken over
with CE-1's permission). Only the queries changed: the web-search phrasings "… worked example" and "… practice
questions" are gone, after the harvest-precision evaluation ([eval/harvest](../../eval/harvest/README.md)).
Topics, names, evidence and the exchange are unchanged. CE's pin (`app/topics/protocol.py`) moves with it, and
`contracts/fixtures/topics.json` is regenerated from 0.2.0 (its model-mismatch vector is now 0.1.0).

**T3 — What AI-2 guarantees.**

- It reads only the listed documents' indexed **class** chunks of that course, through
  `public.retrieve_index_chunks` with AI-1's retriever login. It reads no table, and needs no new role,
  grant or migration (decision 0002, D2).
- It makes no LLM call, so extraction has no per-request cost. CE still records one `llm_usage` row with
  feature `topics` per call. When asked, topics reports usage/1 with 0 tokens (decision 0006).
- The same chunks give the same reply in any order.
- Topic names and queries pass core-api's context-free screen (`app/harvest/queries.py`; a test keeps
  the patterns identical). Anything shaped like a course or join code is also dropped. CE screens again
  for the course code, join code and member names, which the AI cannot see.

**T4 — CE's defaults, accepted as implemented.**

- **Identity and merge:** topics are matched by `topic_key` (NFC, collapsed whitespace, casefold).
  - An existing topic keeps its id, name, mastery, questions, attempts and approved queries.
  - Re-extraction only adds new topics, as `origin = 'extracted'`, and never renames or deletes.
  - A topic gets candidates only if it has none yet.
- **When it runs:** automatically once a course's indexed class material changes, debounced by the
  maintenance tick. Harvested pages never trigger it, and unchanged material is never sent again.
  - Failures are retried after 600 s, at most 5 times for the same material.
  - `insufficient_material` waits for new material.
- **Size and deadline:** 20 topics, 5 queries per topic, 200 documents, 30 s per call. A course with
  more than 200 class documents fails as `too_many_documents` until a protocol change raises the limit.
- **Approval stays human:** extracted candidates are proposals. An operator approves each exact text
  with `python -m app.harvest.admin approve-query`, up to 5 approved queries per topic under the
  course cap. Nothing is approved or searched automatically. A professor-facing approval API is not
  part of this decision.

## Consequences

- topics/1 is no longer PROPOSED once this is accepted. Both switches may be turned on together on a
  stack (`TOPICS_PROVIDER=real` on ai-service, `TOPIC_EXTRACTION_ENABLED` on worker-maintenance and
  worker-index). The provider needs the `AI1_REAL=1` image and `AI1_RETRIEVER_DATABASE_URL`.
- Follow-up CE pull request (done): the `TOPIC_EXTRACTION_ACCEPT_PROPOSED_PROTOCOL` acknowledgement is
  retired; a leftover value is ignored.
- Follow-up contract pull request (done): the two paths are in `contracts/ai-service.openapi.yaml`
  with the fixture `contracts/fixtures/topics.json`, generated from AI-2's extractor. `TOPICS_PROVIDER=fixture`
  serves it marked `mock: true`, which CE refuses.
- Extracted topics that later material no longer supports are kept: extraction never deletes. Removing
  a topic stays a manual operation.
- Quality limits stay as published in the handoff's evaluation: the reference corpus is small, there was
  no chemistry material, and harvest precision (Table 6) is measured only after real harvesting.
