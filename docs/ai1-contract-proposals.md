# AI-1 proposed contract changes (need CE + AI sign-off)

Status: **PROPOSED, not approved.** Nothing here changes `contracts/ai-service.openapi.yaml`. Each item is
implemented on both sides behind a switch that is **off by default**, so with the shared defaults every request is
exactly a published request. Sign-off needs the recorded agreement of the CE and AI owners (as for decisions
0001/0002); until then the switches stay off outside disposable rehearsal stacks. No migration is needed for any item.

| # | Requirement (capstone) | Change | AI side | CE side (switch, default off) |
|---|---|---|---|---|
| 1 | R10 chunk topic tags (p.16) | index/1: optional `topics` | tags chunks (`indexing.py`) | sends the course topics (`INDEX_SEND_TOPICS`) |
| 2 | R9 query rewriting from history (p.6) | chat/1: optional `history` | uses it for follow-ups (`chat.py`) | keeps verified turns per user and course (`CHAT_HISTORY_EXCHANGES`) |
| 3 | quiz "not enough material" | none (CE reads the existing 422 body) | unchanged | 422 `quiz_insufficient_material` (always on) |
| 4 | R7 exam generation (p.10, 16, 17) | new profile exam/1 | `exam.py` | professor-only adapter (`EXAM_GENERATION_ENABLED`) |
| 5 | WP-6 OpenStax attribution | index/1: `ExternalAttribution` oneOf | accepts both forms | already sends it (WP-6) |
| 6 | R8 live web, Lane B (p.6) | chat/1 web citations + CE search proxy | not implemented | not implemented: decisions first |

The request schemas of items 1, 2 and 5 are code, not prose: `services/ai-service/app/ai1/wire.py` (standard library
only; the provider validates with it). `contracts/tests/test_ai1_proposed_wire.py` builds requests with Core API's
real builders and checks, for each item, that the published contract refuses the new field, the proposal accepts it,
and the proposal still refuses every other shape. Applying the YAML below to `contracts/ai-service.openapi.yaml`
after sign-off makes the shared file equal to `wire.py`.

## 1. Topic tags at index time (index/1)

```yaml
IndexRequest:            # each oneOf variant
  properties:
    topics:              # optional; absent = chunks without tags (today)
      type: array
      maxItems: 200
      items:
        type: object
        additionalProperties: false
        required: [topic_id, name]
        properties:
          topic_id: {$ref: '#/components/schemas/Uuid'}
          name: {type: string, minLength: 1, maxLength: 200}
```

- CE (`app/indexing/payload.py`): with `INDEX_SEND_TOPICS=true` the index worker adds the course's topics (id, name,
  at most 200, ordered by id) to the body. A course without topics sends the published body unchanged.
- Identity: `topics` is outside `content_digest` and `idempotency_key`. Completion's digest check, the fencing and
  the replay rules are unchanged; a topic edit never changes a document's identity. A replay returns the first
  (immutable) generation with the tags committed then. Topics created after a document was indexed reach it only
  through a new generation (changed content); nothing rewrites a committed generation.
- AI: a chunk is tagged with every listed topic whose cross-encoder score (topic name against chunk text) reaches
  `AI1_MIN_TOPIC_RERANK_SCORE` (best 5 at most); tags travel in the routine's existing `topic_ids`.
- Database (unchanged): `chunk_topics (topic_id, course_id)` references `topics (id, course_id)`, so a tag can only
  name a topic of the chunk's own course; `commit_index_generation` stays insert-once.
- Evidence: `test_ai1_store_db.py` (restricted indexer login, revision 0009: own-course tag stored and read back by
  the retriever; another course's tag rejects the whole commit), CE payload tests, and the rehearsal run below.

## 2. Conversation history (chat/1)

```yaml
ChatRequest:
  properties:
    history:             # optional, oldest first; absent = single-turn (today)
      type: array
      maxItems: 6
      items:
        type: object
        additionalProperties: false
        required: [role, text]
        properties:
          role: {type: string, enum: [user, assistant]}
          text: {type: string, minLength: 1, maxLength: 2000}
```

- CE (`app/chat/sessions.py`, revision 0014): every verified exchange is stored in the caller's conversation
  (`chat_sessions`, `chat_messages`; [chat-history.md](chat-history.md)). With `CHAT_HISTORY_EXCHANGES=N` (1 to 3)
  core-api sends the last N stored exchanges of that conversation: the student's question and the answer text it
  verified and delivered. Nothing a client sends is replayed as history; failed requests store nothing. History is
  read only after course access and conversation ownership were re-checked in the same request; each turn is cut to
  2000 characters. Without a `session_id` a question continues the caller's conversation in that course if it was
  active within `CHAT_HISTORY_TTL_SECONDS` (default 1800), else a new one starts. Works across core-api processes
  and restarts.
- AI: a question with at most two content words or a pronoun (it, they, this, these, ...) is searched together with
  the latest earlier student question (deterministic, no extra LLM call). The prompt shows the last exchange (each
  turn cut to 600 characters) as escaped, untrusted data, only to resolve references. Citations still come only
  from the passages retrieved for this request; history is never quoted or cited.

## 3. "Not enough course material" for quizzes (CE only, no contract change)

The provider already answers `422` with the shared Error body `{"error": {"code": "insufficient_evidence", ...}}`
(no LLM call) when no course passage relates to a requested topic. CE's quiz client recognises exactly that body
and stores failure code `insufficient_material`, shown as `422 quiz_insufficient_material`, "There is not enough
course material on these topics yet." Every other non-200 (other 422 codes, malformed bodies, 5xx) keeps the
existing `503 quiz_ai_unavailable`. `docs/quiz-api.md` lists the new row.

## 4. Exam generation (exam/1) and the CE adapter

`POST /ai/v1/exam/generate` and `GET /ai/v1/exam/capabilities` (`ai1-provider.md`, `app/ai1/exam.py`). Each draft is
exactly CE's bank-question body (`app/exams/validation.py`) plus its verbatim citations.

CE adapter (`app/exams/generation.py`), `POST /api/v1/courses/{course_id}/exams/{exam_id}/generate-drafts`
(`{"row_ids": null | [...]}`), owner professor only, behind `EXAMS_ENABLED`, `EXAM_GENERATION_ENABLED` and the explicit
`EXAM_GENERATION_ACCEPT_PROPOSED_PROTOCOL` acknowledgement (all off by default; settings refuse
`EXAM_GENERATION_ENABLED` without it, so `EXAMS_ENABLED` alone can never activate this unapproved profile):

1. Reads the exam's stored blueprint rows. Rows without a topic, type or difficulty are reported as skipped.
2. One exam/1 request (class material only, at most 50 questions).
3. Checks the complete response before storing anything: exact shapes and echoes, one question per requested slot
   with matching criteria, every draft through the bank's `parse_question` and `check_references`, every source
   reference backed by a citation, every citation verified against the course's indexed class chunks (the quiz's
   `verify_question_citations`). Any failure: `502 exam_generation_rejected`, nothing saved. The provider's 422
   `insufficient_evidence` becomes `422 exam_insufficient_material`.
4. Creates each draft through `bank.create_question`: an ordinary unapproved bank question (`status = draft`,
   `purpose = exam`, audited, counted against the bank limit).

Review, approval, fill-from-blueprint, finalization and export are the existing M9-A1 endpoints, unchanged. Students
cannot read bank questions, and retrieval reads index chunks only, never questions.

## 5. OpenStax attribution (index/1, WP-6)

Since WP-6 CE sends OpenStax attributions with `revision_id: null` and `revision_key` (the 40-hex git blob id of the
module file); the shared `ExternalAttribution` still requires an integer `revision_id` and has no `revision_key`, so
a contract-following provider refuses every OpenStax document. Narrow, backward-compatible fix:

```yaml
ExternalAttribution:
  oneOf:
    - <the current object, unchanged: Wikipedia, integer revision_id, no revision_key>
    - <the same object with>:
        required: [..., revision_key]
        properties:
          revision_id: {type: 'null'}
          revision_key: {type: string, pattern: '^[0-9a-f]{40}$'}
```

Nothing else is relaxed: a key next to a numeric revision, neither a revision nor a key, upper-case or short keys
and extra keys are still refused (`test_ai1_proposed_wire.py`). Every published (Wikipedia) request stays valid.

## 6. Live web retrieval, Lane B (decision needed; not implemented)

What the capstone asks (p.6): a live fallback at question time, used only when the indexed corpus cannot answer or
when the student turns on "Search the web". AI-1 decides when to call it (best reranker score under a tuned
threshold); **Core API owns the call** through an internal search proxy that applies the domain allowlist, caches
each query for 24 hours, caps calls per user per day and logs every call for the admin view. Results are reranked
with local hits and cited as "Web"; cited pages are queued into Lane A. The plan's cut list (p.18) names Lane B
first: if a gate slips it shrinks to a manual "Search the web" button with no automatic trigger and no write-back.
Lane A (the scheduled harvest, implemented by CE) is not live search and is never reported as such: `used_web` stays
`false` and the `class_plus_web` scope stays refused.

Smallest design that keeps every current guarantee (the cut-list version first):

- Source: CE's existing Wikipedia connector already searches with the MediaWiki API (`list=search`, free, no key,
  CC BY-SA) through the harvest transport (Wikimedia-compliant User-Agent, budgets). A live proxy can reuse it, so
  no paid search API is needed for a Wikipedia-only Lane B. A general web-search API (Tavily or Brave free tier)
  needs an account and key and is a paid service beyond the free tier.
- CE: `POST /internal/web/search` (service token, AI to CE): allowlisted provider only, fixed result count,
  plain-text snippets with URL, licence and retrieval time, 24 h cache by normalised query, per-user daily cap,
  call log. CE keeps the snippets it served for the request.
- chat/1: `class_plus_web` scope allowed when the course enables it; a web citation is
  `{origin: web, url, title, quote}` (no chunk id) and CE verifies the quote against the snippet it served;
  `used_web` reports the use. Snippets are untrusted data; class material wins on disagreement.
- AI: calls the proxy only for that scope (button) or, later, when class and external evidence are below the
  abstention threshold.

Blockers (team decisions, not code): who builds the proxy (the plan assigns "Lane B proxy and cache" to the admin
and parity milestone); consent and privacy for sending student questions to an outside service; the contact for the
required Wikimedia User-Agent (`HARVEST_USER_AGENT`); Wikipedia-only versus a keyed web-search API; and the chat/1
web citation shape above.

## Rehearsal evidence (disposable stack, `qwen3:4b-instruct` via local Ollama, 4 December 2026)

Run with `INDEX_SEND_TOPICS`, `CHAT_HISTORY_EXCHANGES=2` and `EXAM_GENERATION_ENABLED` switched on in the
rehearsal's own compose override only (before the `EXAM_GENERATION_ACCEPT_PROPOSED_PROTOCOL` acknowledgement was
added; a rerun needs it as well); every request went through Core API with real logins. Measured on an Apple
M3 Pro; times include Core API.

- **Topics (1).** New course with three topics imported before its upload. The index request carried 3 topics;
  of 7 chunks, 2 were tagged Cellular respiration and 1 Photosynthesis, committed through revision 0009's routine;
  "Genetics and inheritance" (not in the material) got no tags; no tag names another course's topic. Course A's
  existing generations (idempotency key and commit time) and chunk count were unchanged and its chunks have no
  tags. Chat: two questions answered with citations, `topic_ids` = [Cellular respiration], a subset of the cited
  chunks' tags (3.1 s, 1.4 s). One earlier attempt at the first question was answered "not enough support"
  (the model abstained); repeated, it was answered with citations.
- **History (2).** Same student, same course: "Where does it take place?" as a first question was refused
  ("not enough support", no history, 0.7 s); after "What is photosynthesis?", the same follow-up was answered
  "Photosynthesis takes place in chloroplasts [1]." with one verified citation and 4 history turns (both earlier
  exchanges; the refusal is delivered text and counts), 1.6 s. Another student of the course received no history;
  a student of another course got 404.
- **Quiz refusal (3).** A topic without course material: `422 quiz_insufficient_material` in 0.2 s, no LLM call.
- **Exam (4).** Blueprint: 2 multiple-choice (Photosynthesis, medium, understand), 1 true/false (Cellular
  respiration, easy), 1 short answer (Enzymes, medium, apply). Four runs, each 4 of 4 drafts accepted and stored
  as `draft`/`exam` bank questions (15.5 s, 12.4 s, 12.5 s, 12.1 s; the first two then stopped on bugs in the
  rehearsal script itself, since fixed). Students got 403 on the bank; the course's chunk count stayed 11. Then,
  all with the existing endpoints: approval of the 4 drafts, fill-from-blueprint (2, 1, 1), finalization with no
  readiness issues, PDF export of the student version (42 KB) and the answer key (43 KB), both valid PDF files.
  The last run's drafts are in `eval/retrieval/results/exam-rehearsal/` and in the human-rating packet; their
  keys agree with the cited passages (checked by the AI-1 developer, not a rating); nobody has rated them.
- **OpenStax (5).** Checked with CE's real builder in `test_ai1_proposed_wire.py`; no harvested OpenStax
  document was indexed on the stack (the harvest needs network access and a `HARVEST_USER_AGENT` contact).

The rehearsal's 56 earlier checks (index, chat, quiz, answers, isolation, mastery outbox with AI-2 delivery off)
still pass: 76 of 76 in all.
