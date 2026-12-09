# Topic extraction: handoff contract (AI-2 → CE-1)

**Status:** AI-2's provider exists behind `TOPICS_PROVIDER=real` ([AI-2 provider](#ai-2-provider-behind-a-switch)),
with two changes to the exchange below, and CE's adapter exists behind `TOPIC_EXTRACTION_ENABLED`
([CE adapter](#ce-adapter-revision-0016-off-by-default)). CE and AI-2 signed off `studygraph.topics/1` in
[decision 0004](decisions/0004-topics-signoff.md) (accepted 2026-12-08). The two paths, with both changes, are in
the shared contract (`contracts/ai-service.openapi.yaml`, `topicsCapabilities` and `topicsExtract`); the
published example is `contracts/fixtures/topics.json`. Both switches are off in the tracked compose and may
be turned on together on a stack. While they are off, a course's topics come from an operator's import (`python -m app.topics.admin import`, [course-topics.md](course-topics.md)) or the demo seed. This page is the
exchange both sides build against.

## Exchange (studygraph.topics/1)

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
             "query_candidates": ["chemical equilibrium", "chemical equilibrium Le Chatelier principle"],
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

## What CE-1 must build when the endpoint exists (built: [CE adapter](#ce-adapter-revision-0016-off-by-default))

1. Client and gate: reuse the shared AI client (`app/chat/client.py`), behind `TOPIC_EXTRACTION_ENABLED` (the
   proposal-era acknowledgement was retired by decision 0004). Add `topics` to `llm_usage_feature_check`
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

The CE adapter takes the answers below. They were agreed in the sign-off
([decision 0004](decisions/0004-topics-signoff.md), T4, accepted):

- **Identity and merge:** a topic is matched by `topic_key` (NFC, collapsed whitespace, casefold). A name that
  already exists keeps its id, name, mastery, questions, attempts and approved queries. Re-extraction only adds
  topics that are new.
- **When extraction runs:** automatically, once the course's indexed class material changes. It is debounced by
  the maintenance tick, and unchanged material is never sent again.
- **Size and deadline:** 20 topics, 5 queries per topic, 200 documents, 30 s.
- **Who approves:** an operator with database access (`python -m app.harvest.admin approve-query`). An API for
  professors is not built.

## AI-2 provider (behind a switch)

`TOPICS_PROVIDER=real` serves `GET /ai/v1/topics/capabilities` and `POST /ai/v1/topics/extract`
(`services/ai-service/app/topics/`). The default, `fixture`, serves only the published example
(`contracts/fixtures/topics.json`, generated from this extractor) marked `mock: true`, which CE refuses. It needs an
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
response rules are in `app/topics/protocol.py` (a stricter subset of the shared schemas). `check_response` runs
on every response before it is sent.

### Method: `studygraph-topics` 0.2.1, deterministic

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
2. the name with each concept it shares a sentence with, most shared first ("active site substrate");
3. only when fewer than three: the name with a concept it shares only a chunk with (or a single word it
   shares a sentence with), then "… explained", then "… overview".

0.1.0 also proposed "… worked example" and "… practice questions" for every topic. Those are web-search
phrasings: on Wikipedia they fetched mostly unrelated pages (draft precision 0.15 and 0.04 in
[eval/harvest](../eval/harvest/README.md)), so 0.2.0 dropped them. The topics, names and evidence are the
same as 0.1.0; only the queries changed.

0.2.1 (from the live trial below): a subject whose word run stops at a number ("Week 1 notes", "Lecture 3") is a
heading label, not the subject of a sentence. PDF headings rarely end with a full stop, so the splitter joins them
to the next sentence; in 0.2.0 a near-empty note gave the topic "Week" instead of `insufficient_material`. Both
evaluation sets and the trial's four lectures give the same topics as 0.2.0.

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
- the plan's Table 6 metric, harvest precision (≥ 80% of fetched pages relevant), is measured in
  [eval/harvest](../eval/harvest/README.md), not here. Human ratings are still to come. On the provisional
  draft rating there, these topics' queries went from 0.31 (0.1.0) to 0.37 (0.2.0) with 5 candidates per
  query, and to 0.67 with core-api's current single candidate (chemistry topics: 1.00). The rest of the loss
  is name-with-concept queries that fetch the other concept's article, and ambiguous names ("ATP"); the
  README shows what a stricter gate would give.

Typical misses are broad words used as subjects ("Oxygen") and descriptive phrases ("Human muscle cells").
Approval stays human (item 5 above).

### Live trial (local stack, 2026-12-09)

End to end through core-api on main `6b07663`, run as in
[backend-handoff §4 step 7](backend-handoff.md#4-activation-order):

- **Setup:**
  - the `AI1_REAL=1` image (1.63 GB; the first start downloaded 558 MB of embedding and reranker weights,
    and `index/capabilities` answered 503 `warming_up` until they were in);
  - local `ai1_indexer` / `ai1_retriever` logins as in §2;
  - `AI1_PROVIDER=real`, `TOPICS_PROVIDER=real` and `DEMO_TOPIC_EXTRACTION=true`, with no LLM key.
- **Material:** the four CC0 class lectures of the AI-1 evaluation corpus, written to PDF one corpus page per
  PDF page, with the lecture title on page 1. A professor uploaded them to a new course.
- **Result:**
  - the uploads went from `pending` to `indexed` (22 chunks) in under 30 seconds;
  - the next dispatch tick (6 seconds later) gave `outcome = extracted`, `topics_created = 20`,
    `studygraph-topics` 0.2.0;
  - `GET /courses/{id}/topics` lists the 20 topics, and `propose-queries` lists each name with its 3–5
    candidates;
  - `approve-query` accepted listed texts and refused a text that is not listed;
  - later sweeps published nothing more, since the material did not change.
- **Against the offline run:**
  - 18 of the 20 names are the same;
  - "ATP" and "Gene" were replaced by "Competitive inhibitor" and "Eukaryotic cells", all four reference
    topics;
  - precision is 17/20 (0.85) in both runs, with the same three misses (Oxygen, Carbon dioxide, Human muscle
    cells);
  - 13 of the 18 shared topics have identical queries.
  - the extractor is deterministic, so the swaps come from the different input: the title lines and the
    parser's chunk boundaries and ids.
- **Failure cases** (same day, same stack):
  - *Too little material.* A new course with one note ("Week 1 notes / See you on Monday. Bring a pen and some
    paper.") gave the topic "Week" under 0.2.0, which led to the 0.2.1 fix above. Under 0.2.1 the same note gives
    `insufficient_material` with no topics, and later ticks do not retry it.
  - *Material changed while queued.* A fifth lecture was indexed, worker-index was paused once the extraction
    was claimed and queued, and the lecture was withdrawn. When the worker resumed, it re-read the material,
    found it equal to what was already extracted, and logged `outcome=unchanged`: no AI call, nothing stored.
  - *The AI side of `content_changed`.* Called directly, `POST /ai/v1/topics/extract` answers 409
    `content_changed` for a request that lists the withdrawn lecture or an unknown document, and 200 for the
    indexed lectures alone. A change inside the milliseconds between core-api's read and the AI's read cannot be
    staged by hand. core-api's handling of that 409 (`failed`, `content_changed`, retried) is covered by
    `tests/test_topics_extraction_db.py`.
- **Not covered:** real course material from a teacher.

## CE adapter (revision 0016, off by default)

Code: `services/core-api/app/topics/protocol.py` (request, capabilities and reply verification),
`client.py` (subclass of the shared `AiChatClient`: same transport, framing and usage recording) and
`extraction.py` (sweep, run, writer), with the Celery task `topics.extract_course` in `app/worker.py`. The
migration is `0016_topic_extraction.py`. CE supports both of AI-2's changes: evidence names a chunk, and a 409
`content_changed` answer is handled.

### Settings

| Variable | Default | Where | Effect |
| --- | --- | --- | --- |
| `TOPIC_EXTRACTION_ENABLED` | `false` | worker-maintenance, worker-index | sweep and run extractions |
| `TOPIC_EXTRACTION_DEADLINE_SECONDS` | `30` | worker-index | one bounded call; twice this must stay below the index soft time limit |
| `TOPIC_EXTRACTION_MAX_TOPICS` / `_QUERIES_PER_TOPIC` | `20` / `5` | worker-index | clamped to the capabilities; queries 3..5 |
| `TOPIC_EXTRACTION_RETRY_SECONDS` / `_MAX_FAILURES` | `600` / `5` | worker-maintenance | backoff after a failure of the same material |

worker-index also needs `AI_SERVICE_TOKEN` while the flag is on; its preflight refuses to start without it.
The former `TOPIC_EXTRACTION_ACCEPT_PROPOSED_PROTOCOL` acknowledgement is retired (decision 0004); a leftover
value is ignored.
`infra/demo/compose.demo.example.yml` sets the switch from `DEMO_TOPIC_EXTRACTION`.

### Flow

1. Upload, parse and index run unchanged and never wait for extraction.
2. The existing dispatch tick (worker-maintenance, database only) computes, per course, a digest over the
   indexed **class** documents and their committed generations' content digests. A course is due when that digest
   differs from the last attempt. Harvested (external) documents are never part of the material, so harvesting
   never triggers extraction. A due course is claimed and one message goes to the index queue. Several uploads
   indexed together cause one extraction, and unchanged material is never sent again.
3. worker-index probes `GET /ai/v1/topics/capabilities`. It needs: the pinned model `studygraph-topics` 0.2.1,
   `mock: false` and origins `["class"]`. It then sends ids and digests only.
4. Verification. Any violation rejects the whole reply, and nothing is stored:
   - protocol, `mock`, the request and course echo (`foreign_course`), and the pinned model;
   - the limits and names;
   - 3..5 candidates per topic that pass the context-free screen;
   - evidence only in listed documents.
   - Then, in the database: every evidence chunk belongs to that document of this course; the document is still
     an indexed class document; and the chunk belongs to the generation whose digest CE sent. Otherwise:
     `stale_evidence`.
5. Writer, one transaction. `catalogue.import_topics` locks the course row `FOR NO KEY UPDATE` and matches by
   `topic_key`. It inserts only new topics, as `origin = 'extracted'`. Existing topics are not renamed, deleted or
   re-keyed, and neither are their mastery data, questions, attempts or approved queries.
   - A topic gets the reply's candidates only if it has none yet, so re-extraction never duplicates or rewrites
     them.
   - A candidate that names the course code, the join code or a member is dropped (AI-2 cannot see those).
6. Outcomes in `topic_extractions`:
   - `extracted`;
   - `insufficient_material` (422; kept until the material changes);
   - `failed` with a code (`content_changed`, `stale_evidence`, `mock_response`, `ai_not_ready`,
     `upstream_timeout`, `http_503`, ...). Failures are retried with backoff, at most `_MAX_FAILURES` times for
     the same material.

   Each call is one `llm_usage` row with feature `topics`; the probe is not recorded.

### Approval: still human

`python -m app.harvest.admin propose-queries --course C` lists, per topic, the derived name (`topic_name`) and
the stored candidates (`extracted`), each with its screen verdict. `approve-query --course C --topic T --text
"EXACT"` accepts only a listed text, exactly, after the screens. A topic can have up to 5 approved queries
(`harvest_queries.slot` 1..5, unique approved text per topic), and the course cap
`HARVEST_MAX_QUERIES_PER_COURSE` still applies. Candidates are bound to the topic name they were extracted
for. A renamed topic's candidate approvals stop being searched until they are re-approved, the same rule as the
derived name. Nothing is approved or searched automatically.

### Tests

- `tests/test_topics_extraction_unit.py`: verifier, client, guard and wiring.
- `tests/test_topics_extraction_db.py`: sweep, persistence, unchanged and new material, mock, foreign and stale
  rejection, backoff, course isolation, screens, multi-query approval.
- `tests/test_migration_0016.py`: upgrade keeps data; downgrade refuses new state.
- `contracts/tests/test_ce_topics_adapter.py`: CE's client and verifier against AI-2's real extractor and the
  shared fixture's negative vectors.
- `contracts/tests/test_ai_topics_contract.py`: the shared schemas, the fixture and the fixture service.
