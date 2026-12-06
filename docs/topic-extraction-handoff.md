# Topic extraction: handoff contract (AI-2 → CE-1)

**Status:** AI-2's provider exists behind `TOPICS_PROVIDER=real` ([AI-2 provider](#ai-2-provider-proposed-implemented-behind-a-switch)),
with two changes to the exchange below. The `studygraph.topics/1` protocol is still PROPOSED and not in the
shared contract, and CE has not built an adapter yet (its original note: no adapter against a non-existent
endpoint). Today a course's topics come from an operator's import (`python -m app.topics.admin import`,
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

## AI-2 provider (PROPOSED, implemented behind a switch)

`TOPICS_PROVIDER=real` serves `GET /ai/v1/topics/capabilities` and `POST /ai/v1/topics/extract`
(`services/ai-service/app/topics/`). The default, `fixture`, leaves both paths 404: like AI-1's exam/1,
the profile is not in the shared contract and has no fixture, and no CE adapter exists. It needs an
`AI1_REAL=1` image (psycopg, snowballstemmer) and `AI1_RETRIEVER_DATABASE_URL`; without the URL both paths
answer 503 `unconfigured`. It reads `public.retrieve_index_chunks(course, ['class'])` with AI-1's
retriever role and nothing else: no new role, grant, table access or migration. There is no LLM call, so
extraction costs nothing per request; 5,000 chunks take under a second.

### Two changes from the exchange above, forced by the read path

The retriever routine returns chunk ids, locators and text, but not section ordinals or content digests,
and the AI side may not read tables.

- **Evidence names a chunk:** `{"document_id", "chunk_id"}` instead of `{"document_id", "section_ordinal"}`.
  CE maps the chunk to its section with its own `chunks.section_ordinal` and checks that the chunk belongs
  to the generation whose `content_digest` it sent. That one check replaces the AI-side digest check.
- **409 `content_changed`** means a listed document has no indexed class content (not indexed, withdrawn,
  external, or another course). A re-index that lands between CE's digest check and the call is caught by
  the evidence check above, since a new generation has new chunk ids.

Further details: `max_queries_per_topic` is 3..5, at most 200 documents, `max_topics` 1..20, 1..3 evidence
chunks per topic, and 422 `insufficient_material` when the material yields no topic. Capabilities:
`{"protocol", "service", "mock": false, "model", "max_documents": 200, "max_topics": 20,
"min_queries_per_topic": 3, "max_queries_per_topic": 5, "origins": ["class"]}`. Schemas and the
response rules are in `app/topics/protocol.py`. `check_response` runs on every response before it is sent.

### Method: `studygraph-topics` 0.1.0, deterministic

The extractor (`app/topics/extractor.py`, word lists in `lexicon.py`) uses phrases of 1 to 4 words,
compared by stem. It does not use an LLM or embeddings. A phrase ranks higher when:

- the sentence opens with it as its subject ("Ribosomes build proteins");
- the sentence defines it ("ATP is the main energy currency"; a passive "Water is split" does not count);
- the text names it ("a region called the nucleoid");
- a section heading the body also uses names it;
- it is used often and in many chunks.

A single word must be named one of those ways, so a frequent word such as "water" is not a topic on
frequency alone. Overlapping phrases are merged, so the map does not list one idea twice. Names keep the
casing the text uses mid-sentence (DNA, Golgi apparatus).

Queries are:

1. the name;
2. the name with the concept it most often appears with ("active site substrate");
3. "… explained";
4. "… worked example";
5. "… practice questions".

Each query is screened with core-api's own patterns (`app/harvest/queries.py`: length, 8 words, e-mail,
URL, 5+ digits, UUID; a test keeps them identical). Anything shaped like a course or join code (CHEM101,
BIO-1010) is also dropped. Course codes, join codes and member names need CE's course context, so CE's
screen still applies before approval.

The same chunks give the same response in any order: chunks are sorted by document, locator and text,
never by database row order or chunk id.

### Evaluation (`eval/topics/evaluate.py`, in CI)

The reference maps were written by AI-2 from the text, on the CC0 biology corpus of the AI-1
evaluation (`eval/retrieval/data/corpus.json`). Precision is the share of extracted topics that name a
reference topic. Recall is the share of reference topics named. 20 topics cannot name more than the
ceiling.

| Set | Precision | Recall (ceiling) | Evidence contains the name | Queries pass the screen |
| --- | --- | --- | --- | --- |
| 4 class lectures (22 page chunks, 50 reference topics; development set, tuned on) | 0.85 | 0.34 (0.40) | 100% | 100% |
| 4 articles with headings (15 section chunks, 28 topics): first run, before any change | 0.72 | 0.43 (0.71) | 100% | 100% |
| Same articles after fixing the general bugs that run showed | 0.93 | 0.46 (0.71) | 100% | 100% |

The bugs were:

- every word of a heading was credited;
- Latin plurals were not merged with their singular;
- "-ed" words could end a name;
- "primary" was listed as a noun.

After those fixes the second set is no longer held out. `results/external_first_run.json` keeps the first
run.

Limits:

- the corpus is tiny and written for evaluation;
- there was no chemistry material to test on (the demo course's map is General Chemistry);
- the plan's Table 6 metric, harvest precision (≥ 80% of fetched pages relevant), needs real harvesting
  and a reviewer, and is not measured here.

Typical misses are broad words used as subjects ("Oxygen") and descriptive phrases ("Human muscle cells").
Approval stays human (item 5 above).
