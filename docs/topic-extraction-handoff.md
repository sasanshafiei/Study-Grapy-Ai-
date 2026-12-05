# Topic extraction: handoff contract (AI-2 → CE-1)

**Status (final CE-1 phase):** blocked on AI-2. There is no `/ai/v1/topics/extract` endpoint, the
`studygraph.topics/1` protocol is PROPOSED, and CE has deliberately **not** built an adapter against a
non-existent endpoint. Today a course's topics come from an operator's import (`python -m app.topics.admin import`,
[course-topics.md](course-topics.md)) or the demo seed; that is manual curation, not automatic extraction, and
is not reported as such. This page is what both sides need to agree and build.

## Proposed exchange (studygraph.topics/1)

`POST /ai/v1/topics/extract`, bearer service token, `X-StudyGraph-Protocol: studygraph.topics/1`, bounded
synchronous call (no job polling), plus `GET /ai/v1/topics/capabilities` like the other profiles.

Request (CE sends identifiers and digests, never text):

```json
{"protocol": "studygraph.topics/1", "request_id": "<uuid>", "course_id": "<uuid>",
 "documents": [{"document_id": "<uuid>", "content_digest": "<sha256 of the indexed content>"}],
 "max_topics": 20, "max_queries_per_topic": 5}
```

Response `200`:

```json
{"protocol": "studygraph.topics/1", "request_id": "<uuid>", "mock": false, "course_id": "<uuid>",
 "model": {"name": "...", "version": "..."},
 "topics": [{"name": "Chemical equilibrium",
             "query_candidates": ["chemical equilibrium", "Le Chatelier principle worked example"],
             "evidence": [{"document_id": "<uuid>", "section_ordinal": 3}]}]}
```

Errors use the shared envelope `{"error": {"code", "message", "retryable"}}`.

## What AI-2 must guarantee

- Reads only the indexed material of the listed documents of that course (digest must match, else 409
  `content_changed`); `mock: true` is never sent to a real deployment (CE refuses and stores nothing).
- 1..`max_topics` topics, names 2..120 characters, unique ignoring case and whitespace; 3..5
  `query_candidates` per topic (the plan's "3 to 5 search queries per topic"), each 2..120 characters,
  no control characters; at least one evidence item per topic naming a section of a listed document.
- Queries are public search phrases built from course concepts only: no student data, names, e-mail
  addresses, course codes, join codes or identifiers (CE screens them again; the guarantee is AI-2's).
- Deterministic for the same input and model version; usage/1 headers if that proposal is agreed.

## What CE-1 must build when the endpoint exists

1. Client and gate: reuse the shared AI client (`app/chat/client.py`), behind `TOPIC_EXTRACTION_ENABLED` and an
   `..._ACCEPT_PROPOSED_PROTOCOL` acknowledgement, like exam/1. Add `topics` to `llm_usage_feature_check`
   (migration).
2. Verification: course scope, every evidence section exists in an indexed document of the course with the sent
   digest, limits above; anything else rejects the whole response.
3. Writer: one transaction that locks the course row `FOR NO KEY UPDATE`, matches names with
   `app.topics.catalogue.topic_key`, inserts only new topics, never renames or deletes, and records that they
   were extracted (proposed `topics.origin` `manual | extracted` plus the model identity; migration).
4. Several approved queries per topic (schema change, needs CE + AI agreement): today
   `harvest_queries_course_id_topic_id_idx` allows **one** approved query per topic and the harvester only
   sends a query equal to the topic's derived name. Replace it with "at most 5 approved queries per topic,
   unique per lower-cased text", bound to the topic id and the exact approved text, so a renamed topic keeps
   its approved queries only if an operator re-approves them.
5. Approval stays human: candidates are proposals shown to the professor/admin; the existing exact-text
   approval and the harvesting screens apply unchanged. Nothing is searched automatically.

## Open decisions

Topic identity and merge rules across re-extraction, how often extraction runs (after N newly indexed
documents, or on demand), the response size and deadline, and whether professors or admins approve queries.
