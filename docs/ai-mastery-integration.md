# AI-2 mastery integration: studygraph.mastery/1 (M8)

**Status: core-api side implemented; delivery OFF by default (`MASTERY_DELIVERY_ENABLED=false`).**
The mastery profile of the shared release candidate is approved in
[decision 0002](decisions/0002-mastery-signoff.md) (CE-1 and AI-2, 2026-12-04). Delivery stays off
until the other activation prerequisites hold (see "Activation prerequisites"). The fixture provider reports `mock: true` on both operations, which CE refuses.
[Provider handoff](ai-provider-handoff.md)

Ownership: core-api owns the attempts (immutable events), the delivery state and the stored
predictions. The AI service computes predictions; for mastery it **has no PostgreSQL access**: it
reads and writes no core table, `mastery_scores` included (decision 0002, D2). The capstone plan's
direct AI-2 reads and writes no longer apply. AI-1's restricted index and retrieval routines are a
separate boundary ([ai-indexing-integration.md §8](ai-indexing-integration.md)).

## Ownership and development permissions

Two different things: what may run in a deployment (runtime privileges) and what AI-2 may change
in the repository (development permissions). A development permission is never permission to
access an existing database, its volumes or its backups.

### 1. Schema that AI-2 may study (code and migrations only)

Columns as defined by revisions 0001, 0006 and 0007 (`services/core-api/migrations/versions/`).
The event mapping is in `services/core-api/app/mastery/delivery.py` and `protocol.py`.

| Table | Columns that matter to the model |
| --- | --- |
| `attempts` | `id` (the `event_id`), `topic_id`, `question_id`, `is_correct`, `hint_count`, `response_ms`, `submitted_at`, `stats_attempts` (the `topic_seq`) |
| `questions` | `qtype`, `difficulty` (joined through `attempts.question_id`) |
| `topic_practice_stats` | `attempts`, `correct` per learner and topic |
| `mastery_outbox` | `event_id`, `topic_id`, `topic_seq`, `status`, `batch_id`, `outcome` |
| `mastery_streams` | `state`, `batch_id`, `batch_epoch`, `batch_size`, `failure_count`, `last_error_code` |
| `mastery_model_state` | `status`, `reason`, `protocol`, `model_name`, `model_version`, `state_epoch`, `pseudonym_key_id` |
| `mastery_scores` | `mastery`, `attempts`, `next_review_at`, and the provenance columns `protocol`, `model_name`, `model_version`, `model_epoch`, `pseudonym_key_id`, `through_seq`, `attempts_seen`, `batch_id`, `received_at` |

### 2. Data AI-2 receives (the wire request, nothing else)

Per batch: `protocol`, `request_id` (the batch id), `state_epoch`, `pseudonym_namespace`,
`course_ref` and `learner_ref` (keyed pseudonyms). Per event: `event_id`, `topic_id`, `topic_seq`,
`qtype`, `difficulty`, `correct`, `hint_used` (0 or 1), `response_ms`, `telemetry_trusted` (always
false) and `submitted_at`. Never sent: user or course ids, names, e-mail addresses, answers, answer
keys, question ids or text, and passages.

### 3. Predictions AI-2 returns

`protocol`, `request_id`, `state_epoch`, `course_ref`, `learner_ref`, `mock` (must be false),
`model` (`name`, `version`), `applied_event_ids`, `duplicate_event_ids`, and one score per batch
topic: `topic_id`, `mastery`, `attempts_seen`, `through_seq`, `next_review_at`. Core-api validates
the whole response and only then writes `mastery_scores`.

### 4. Code AI-2 may change

- **AI-2 owns** (review by any one teammate): `services/ai-service/app/mastery/**`,
  `services/ai-service/app/recommendations/**`, their tests, `eval/mastery/**`,
  `eval/recommendations/**` and `docs/ai2-mastery-provider.md`.
- **AI-2 may propose, CE-1 reviews:** CE-side integration adapters and their tests
  (`services/core-api/app/mastery/**`, `services/core-api/app/dashboard/recommendations.py`),
  this document and `contracts/fixtures/mastery.json`.
- **Contract changes** (`contracts/ai-service.openapi.yaml`): one CE and one AI member, plus a
  heads-up in the team channel (`CONTRIBUTING.md`).
- **CE-1 only, approved separately:** Alembic migrations, `services/core-api/app/schema_checks.py`,
  CHECK constraints and triggers, `services/core-api/scripts/db_privileges.sql` and `db_roles.sql`,
  `infra/postgres/**`, database credentials, Compose secret wiring, the model pins and the default
  of `MASTERY_DELIVERY_ENABLED`.

### 5. Runtime database privileges (unchanged)

| Component | PostgreSQL access |
| --- | --- |
| core-api and its workers (CE-1) | the `studygraph_app` login, a member of `studygraph_ce_runtime` ([database-security.md](database-security.md)) |
| ai-service mastery and recommendations (AI-2) | **none**: no credential, no driver, no connection; its state is SQLite on `ai_mastery_state` |
| AI-1 indexer and retriever (proposed) | `EXECUTE` on one routine each, no table privileges ([ai-indexing-integration.md §8](ai-indexing-integration.md)) |

No scoped PR gives ai-service a database credential, role, routine or grant. If a model needs a
new stored field, CE-1 adds it in a migration.

## Events: the transactional outbox

- Every committed graded M7 attempt is one event; **the event id is the attempt id**.
- `attempts_outbox_enqueue` (AFTER INSERT of a graded attempt) inserts the `mastery_outbox` row and,
  if needed, the learner's `mastery_streams` row **in the attempt's own transaction**: attempt,
  practice statistics and event commit or roll back together (tested). M7 code, response schemas,
  grading snapshots and idempotent replays are unchanged; a replay inserts nothing, so it creates
  no event (tested through the M7 API). Events are written whatever `MASTERY_DELIVERY_ENABLED`
  says; nothing is lost while delivery is off.
- **Per-topic order** is `attempts.stats_attempts` (`topic_seq`): the M7 statistics upsert locks
  the (student, topic) row until commit, so the numbers are gapless and in commit order. Revision
  0007 enforces it: UNIQUE `(user_id, topic_id, stats_attempts)` for graded attempts and
  `attempts_mastery_sequence_guard`, which refuses a graded attempt whose counters are not exactly
  its statistics row's or that does not continue the previous graded attempt of the topic. The
  outbox row's composite key names the attempt's own `(id, user_id, course_id, topic_id,
  stats_attempts)`.
- **Cross-topic order is approximate.** Events of one request are listed by `submitted_at`
  (transaction start), with each topic's events in `topic_seq` order in the positions that topic
  occupies. Order-sensitive cross-topic models (e.g. DKT over a global sequence) are **not
  supported** without a revised contract (a course-level lock in M7 would change its semantics).
- Delivered, pending and failed outbox rows are all **kept** in M8. Automatic deletion of
  delivered rows waits for approved reconciliation and retention policies.
- Revision 0007 backfilled one event per graded attempt that existed before it, under a table
  lock that M7 transactions wait for ([database-migrations.md](database-migrations.md)).

## Delivery: streams and durable batches

One stream per (student, course), at most **one active batch**:

1. **Maintenance tick** (`mastery.maintain`, maintenance queue, every 30 s, database only):
   recovers expired leases (always), resumes paused streams whose access is back (always), and —
   only while delivery is enabled, the pins are complete and the model is not blocked —
   reserves due streams (`FOR NO KEY UPDATE SKIP LOCKED`, `last_dispatched_at`) and publishes
   `{"user_id": "<uuid>", "course_id": "<uuid>"}` to `mastery.deliver`. Redis carries identifiers
   only; a lost message is published again after `MASTERY_REDISPATCH_AFTER_SECONDS`; a failed
   publication releases its own reservations.
2. **Dedicated mastery worker** (`worker-mastery`, queue `mastery.deliver`, concurrency 2): slow
   model requests never block ingestion, indexing or harvest maintenance. No host port, no upload
   volume. Start-up checks: database at revision 0007, `AI_SERVICE_URL`, and while enabled
   `AI_SERVICE_TOKEN` and the complete pins. No AI request at start-up.
3. **Per task** (`app/mastery/runner.py`): capability probe (cached per process, outside any
   transaction); **claim** in one short transaction (stream `FOR NO KEY UPDATE SKIP LOCKED`,
   database wall-clock `clock_timestamp()` read *after* the lock): if the stream has no active batch,
   the batch is created first — per topic a contiguous prefix of pending events starting right
   after the last delivered `topic_seq`, ≤ min(`MASTERY_MAX_BATCH_EVENTS`, advertised
   `max_events`) — and its **identity (`batch_id`, also the request id), epoch and exact membership
   (`mastery_outbox.batch_id`, immutable by trigger) are committed before anything is sent**. The
   claim stores a fresh, renewable `claim_token` and a lease (`mastery_lease_seconds` = task hard
   limit + margin). A gap in a topic's sequence **blocks** the stream; an earlier undelivered event
   is never skipped for a later one (head-of-line blocking is intended).
4. Access is re-checked in a fresh transaction **right before sending** (active student, current
   enrollment); if revoked, the stream is `paused`, nothing is sent and the batch is kept.
5. One POST, no automatic retry, no transaction open. Then strict validation and **one
   persistence transaction**: lock order `mastery_model_state` (FOR SHARE) → stream → outbox rows
   → scores; the claim token, batch and **lease (`clock_timestamp()` after the locks)** must still
   be current, otherwise the completion is stale and changes nothing. Predictions are upserted only
   if they continue the prior accepted state (first `topic_seq` of the batch = stored `through_seq`
   + 1 in the same epoch) and never overwrite a higher `through_seq`; events become `delivered`
   with their `applied`/`duplicate` outcome; the stream returns to `ready` without a batch.

**Expired claims change nothing.** Every exit of a claim — completion, failure, block, pause,
model suspension — first locks the stream row on its state, claim token and batch, then checks
the lease with `clock_timestamp()` in a separate statement after that lock. A claim whose lease
expired (even if recovery has not run yet) cannot pause or release the stream, count a failure,
block it, mark the model incompatible or overwrite a newer claim; a late response (including a
late state mismatch) is ignored and lease recovery counts the failure once.

**Retries never change a batch.** A timeout, lost response, transport or HTTP error, protocol
violation, commit uncertainty or dead worker leaves the batch in place; the next claim resends the
**same batch id and events** (byte-identical; features come from immutable attempt and question
rows). Events committed meanwhile wait for the next batch (tested for each case).

**Lock order** (also in `app/models.py`): users → courses → enrollments → mastery_model_state →
mastery_streams → mastery_outbox → mastery_scores. A graded attempt only inserts new outbox rows
and inserts its stream row `ON CONFLICT DO NOTHING`; delivery locks streams `FOR NO KEY UPDATE`,
which does not conflict with the outbox key's `KEY SHARE` check, so an attempt never waits for a
delivery (tested: an attempt commits while a request is in flight).

**Counters and bounds.** `dispatch_count`, `claim_count`, `batch_claims` (≤
`MASTERY_MAX_BATCH_CLAIMS`, then `claim_limit_exhausted`) and `failure_count` (actual delivery
failures of the current batch, ≤ `MASTERY_MAX_FAILURES`) are separate. Backoff:
`base · 2^(n−1)` capped at `MASTERY_BACKOFF_MAX_SECONDS`, ±20 %. An expired lease counts as a
failure. Exhaustion → `blocked` (terminal), the batch's events `failed` (kept). An unavailable AI
service is detected by the probe before any claim and consumes nothing. Stored error codes are
sanitized to `^[a-z][a-z0-9_]{0,39}$`.

**Operator seams for M10** (`app/mastery/admin.py`, no endpoint in M8, admin actor required,
logged): `retry_stream` (blocked/paused → ready with the SAME batch, counters of the batch reset,
`operator_retry_count`, `last_operator_retry_at`, `last_operator_actor_id` recorded) and
`clear_model_block` (`incompatible` → `unknown`).

**At-least-once** is the guarantee. Exactly-once *effect* requires the AI service to deduplicate by
`(state_epoch, learner_ref, event_id)` — a **required external contract** that core-api cannot
enforce. A lost response is completed by the retry, which the service must answer with the events
as `duplicate_event_ids` and its current scores.

## Protocol

Both endpoints use the M5/M7 transport: bearer `AI_SERVICE_TOKEN`, `X-StudyGraph-Protocol`,
`trust_env=False` (no environment proxies), no redirects, identity encoding, exactly one
Content-Length, byte limits (`MASTERY_MAX_REQUEST_BYTES`, `MASTERY_MAX_RESPONSE_BYTES`), absolute
deadlines, strict JSON (no repeated keys, no NaN), no automatic retry, logs with fixed codes only
(never bodies, ids, pseudonyms or the key). Task failures are logged as class + SQLSTATE only.

### `GET /ai/v1/mastery/capabilities`

```json
{"protocol": "studygraph.mastery/1", "service": "ai-service", "mock": false,
 "model": {"name": "<pinned>", "version": "<pinned>"}, "state_epoch": "<pinned uuid>",
 "max_events": 100, "ordering": "per_topic"}
```

`compatible` only with exactly these keys, `mock` literally `false` (missing, null, `"false"` or 0
are refused), and the pinned protocol, model name, version and state epoch. A mismatch marks
`mastery_model_state` `incompatible` (sticky; only `clear_model_block` leaves it), which stops
dispatch and claims and hides every prediction. Probe outcomes are fenced by database time: an
older probe never overwrites a newer one, and a cached result can only ever block, never unblock.

### `POST /ai/v1/mastery/update`

Request (one student, one course, one batch):

```json
{"protocol": "studygraph.mastery/1", "request_id": "<batch uuid>", "state_epoch": "<pinned uuid>",
 "pseudonym_namespace": "<deployment>", "course_ref": "<64 hex>", "learner_ref": "<64 hex>",
 "events": [{"event_id": "<attempt uuid>", "topic_id": "<uuid>", "topic_seq": 3, "qtype": "mcq",
             "difficulty": "easy", "correct": true, "hint_used": 0, "response_ms": 5400,
             "telemetry_trusted": false, "submitted_at": "…Z"}]}
```

`learner_ref = HMAC-SHA256(MASTERY_PSEUDONYM_KEY, "studygraph.mastery/1|learner|<namespace>|<user>|<course>")`,
`course_ref` likewise. Never sent: user or course ids, names, e-mail, answers, answer keys,
question ids or text, passages. `hint_used`/`response_ms` are client telemetry, marked untrusted.

Response (all or nothing):

```json
{"protocol": "studygraph.mastery/1", "request_id": "<echo>", "state_epoch": "<echo>",
 "course_ref": "<echo>", "learner_ref": "<echo>", "mock": false,
 "model": {"name": "<pinned>", "version": "<pinned>"},
 "applied_event_ids": ["…"], "duplicate_event_ids": ["…"],
 "scores": [{"topic_id": "<uuid>", "mastery": 0.62, "attempts_seen": 14, "through_seq": 14,
             "next_review_at": null}]}
```

Rules: exact keys; echoed identities; pinned model; applied and duplicate ids canonical, without
repeats, disjoint, together exactly the batch; exactly one score per batch topic; `mastery` a
finite number in [0, 1] (bools refused); `through_seq` = the batch's last `topic_seq` of the topic;
`attempts_seen` = `through_seq` (lower → **state mismatch**, higher → violation); `next_review_at`
null or RFC 3339 with offset within [now − 1 day, now + 365 days] of database time. An identity
violation — the response names another protocol, model, version or state epoch than the probe
confirmed, or claims to be a mock — suspends the model globally (`mastery_model_state` becomes
`incompatible` with reason `response_<violation>`, sticky until `clear_model_block`), hides every
prediction and releases the stream to `ready` **with its batch and without counting a failure**,
so the same batch is resent after reconciliation. Only a **well-formed** value that explicitly
differs counts: a malformed identity field (`model` null, `{}`, a missing or non-string name or
version, an invalid model field, a malformed protocol or state epoch, a non-boolean `mock` such as
null or `"true"`) establishes no identity change and is rejected as `*_malformed`, an ordinary
failure of the batch. Any other violation (echoed request id or
references, accounting, scores, sequences, review times) is a failure of this batch only (same
batch retried, backoff, `blocked` after `MASTERY_MAX_FAILURES`), never a global block. A state mismatch stores nothing, blocks the stream and
marks the model `incompatible` (`ai_state_mismatch`): every stream stops, predictions are hidden,
all events are retained.

### `POST /ai/v1/mastery/delete` (decision 0003, D9; CE departure hook, revision 0017)

Body `{"protocol", "request_id", "state_epoch", "course_ref", "learner_ref"}`; reply echoes them with
`mock`, `deleted_topics` and `deleted_events`. The AI service deletes everything it stores for that
`learner_ref` in that epoch. It is idempotent (zeros when already gone), refuses another epoch (409
`epoch_mismatch`) and a stream stored under another `course_ref` (409 `reference_conflict`).

CE's caller is the departure hook (`app/mastery/retention.py`, revision 0017). A learner has left a
course when (user, course) has no enrollment with role `student`, however it was removed. A
deactivated account that is still enrolled has not left: its stream stays `paused`.

```
ready | paused | blocked --no student enrollment (worker-maintenance)--> deleting
deleting --POST /ai/v1/mastery/delete confirmed--> deleted (terminal, ai_state_deleted_at set)
deleting --timeout, 4xx/5xx, invalid or mock answer--> deleting (failure_count + 1, backoff, retried)
```

- **Marking.** Each maintenance run marks up to `MASTERY_RECOVERY_BATCH_SIZE` departed streams that
  are not `delivering`. A `delivering` stream is marked after its claim ends (it pauses first, since
  access is gone).
- **Sending.** Maintenance publishes a due `deleting` stream like a batch; the mastery task runs the
  usual capabilities probe and, when the model is `compatible` and delivery is enabled, sends the
  deletion. A valid, non-mock answer echoing every identity field makes the stream `deleted` and
  records the time. Anything else, a 409 included, is retried with the delivery backoff and never
  given up; an operator sees it as `failure_count` and `last_error_code` on the stream.
- **Pending and in-flight events.** Delivery claims only `ready` streams, resumes only `paused` ones
  and the operator command retries only `blocked` or `paused` ones, so no batch of a `deleting` or
  `deleted` stream is in flight or can be dispatched. Its open batch and pending events stay as they
  are: no outbox row is rewritten or renumbered.
- **Re-enrolment.** A `deleted` stream is never delivered again, also after the learner enrols
  again: their `topic_seq` numbering continues, and the AI side would report lost state. Their new
  attempts are kept as pending events and the dashboard shows the baseline, not model predictions,
  until the M10 replay of a new epoch rebuilds the stream from `topic_seq` 1. No contract change is
  needed.
- **Course deletion.** Core-api has no course-deletion operation; `mastery_streams` references the
  course, so one cannot be deleted while it has streams. A future course deletion must remove the
  enrollments first and wait until every stream is `deleted`.
- Logs carry a random request id and counts only (`mastery_stream_departed`,
  `mastery_ai_state_deleted`, `mastery_deletion_failed`), never a user, course, pseudonym or body.

## Pins, epochs and state loss

Pinned in the environment (all required while delivery is enabled; malformed values refuse start):
`MASTERY_MODEL_NAME`, `MASTERY_MODEL_VERSION`, `MASTERY_STATE_EPOCH` (UUID),
`MASTERY_PSEUDONYM_NAMESPACE` (per deployment; pseudonyms of two deployments differ even with one
key), `MASTERY_PSEUDONYM_KEY` (≥ 32 characters, secret, never logged; its keyed id is stored with
each prediction, a rotation hides older predictions). Nothing new is accepted automatically: a
different model, version or epoch, a mock, or lost remote state blocks delivery safely, hides
incompatible predictions and keeps every event. Predictions carry full provenance (protocol,
model, version, epoch, key id, `through_seq`, batch, `received_at`); legacy rows without it are
preserved and never shown as model output. A changed pin (e.g. a reviewed version upgrade) hides
predictions made under the old pin until new ones arrive; a batch built for another epoch is blocked
(`epoch_changed`); a delayed response of an old epoch is rejected (echo and pin checks).

**Reconciliation and epoch transitions (M10, decision 0005, revision 0018):**

1. Stop dispatch (`MASTERY_DELIVERY_ENABLED=false` on worker-maintenance and worker-mastery) and wait until no
   stream is `delivering` (or let the leases expire and recovery run), so no in-flight work survives.
2. Generate the new epoch (a lower-case UUID), plus a new key or namespace if those were the cause.
3. AI-2 sets `MASTERY_STATE_EPOCH` on ai-service; the AI service starts an empty state for it.
4. CE replays (`python -m app.mastery.admin replay --database NAME --actor-email EMAIL --epoch UUID
   --reason CODE --max-events N`, `--dry-run` first; `app/mastery/replay.py`). In one transaction it copies
   every graded attempt of every learner who still has a student enrollment into a **new outbox generation**
   (origin `replay`, numbered from `topic_seq = 1` in the original order) and records the replay in
   `mastery_replays` (epoch, admin, reason, counts). It skips learners who left the course, so D9's deletions
   stay deleted, and gives a re-enrolled learner's `deleted` stream a fresh start. Earlier generations are kept
   as they are: no delivered row is rewritten. It clears every stream's old batch, puts the enrolled learners'
   streams back to `ready` and the model state to `unknown`. It refuses, changing nothing, while a stream is
   `delivering`, for an epoch used before, above `--max-events`, or without an active admin. From then on new
   attempts join the new generation, and delivery reads only that generation and only under the replayed
   epoch: a process still pinned to another epoch claims nothing.
5. Update `MASTERY_STATE_EPOCH` in every CE service, recreate them, `probe` until `compatible`, then enable
   dispatch. (`clear-model-block` is only needed if a probe blocked the model meanwhile; it accepts the old
   epoch's stored predictions once the last replay was made for the pinned epoch.) A probe started before the
   switch cannot overwrite the new state (database-time fence); responses carry the epoch and are checked
   against the pin.
6. Verify: `status` shows the generation, its epoch and its delivered count; the AI `status` event count for
   the new epoch must equal it. Predictions reappear as batches complete.
7. AI-2 runs `python -m app.mastery.admin purge-epochs --keep <new epoch> --yes` on ai-service, which deletes the
   old epochs' state (D9).

Nothing replays automatically.

## Configuration

`docker-compose.yml` passes the five pins (`x-mastery-pins`) from the untracked `.env`, and only to
the services that use them:

| Service | Mastery pins | Why |
| --- | --- | --- |
| core-api | all five | The dashboard shows a prediction only when its model, version, epoch and key id equal the pins; the key id is an HMAC under the key. |
| worker-mastery | all five, and `AI_SERVICE_TOKEN` | Computes the pseudonyms, probes the model, validates responses. |
| worker-maintenance | all five, no token | Dispatches only while the pins are complete; calls no upstream. |
| ai-service | `MASTERY_STATE_EPOCH` only (the same variable) | Never the namespace or the key: it receives pseudonyms only. Its model identity comes from its parameter file. |
| every other service | none | |

An empty value means "not configured", the key included (Compose passes `""` for an unset
`${VAR:-}`): nothing is sent or shown, and a worker with `MASTERY_DELIVERY_ENABLED=true` refuses to
start. A malformed value (a short key or one with spaces, an upper-case epoch, an invalid model
field) refuses start-up of every consumer. `contracts/tests/test_compose_mastery_wiring.py` checks
this wiring without Docker; `MASTERY_DELIVERY_ENABLED` stays literally `"false"` in the tracked file.

Set once per deployment, in the untracked `.env` or the deployment's secret store:

- `MASTERY_MODEL_NAME` / `MASTERY_MODEL_VERSION`: the model ai-service serves
  (`GET /ai/v1/mastery/capabilities`), pinned only after an explicit CE-1 approval of that version.
- `MASTERY_STATE_EPOCH`: a lower-case UUID (`python3 -c 'import uuid; print(uuid.uuid4())'`; macOS
  `uuidgen` prints upper case, which both sides refuse).
- `MASTERY_PSEUDONYM_NAMESPACE`: per deployment, e.g. `studygraph-staging`.
- `MASTERY_PSEUDONYM_KEY`: `openssl rand -hex 32`; never committed, logged or reused across deployments.

Never change the epoch, namespace or key of a deployment that has delivered events. A new key or
namespace gives every learner a new `learner_ref` while `topic_seq` continues, and a new epoch starts
an empty AI state: either way the provider reports lost state (`ai_state_mismatch`) and delivery
stops until reconciliation (M10, above). A new model version is a reviewed pin upgrade: predictions
made under the old pin are hidden until new ones arrive.

## Operations

- Flags: `MASTERY_DELIVERY_ENABLED` on **worker-maintenance** (dispatch) and **worker-mastery**
  (claims and requests). Outbox rows are written by the database regardless.
- Observe: `mastery_streams` (`state`, `last_error_code`, `failure_count`, `batch_claims`),
  `mastery_outbox` (`status`, `outcome`), `mastery_model_state` (`status`, `reason`). Logs carry
  `batch_id` and fixed codes only.
- A blocked stream: inspect `last_error_code`; fix the cause; `retry-stream` (below).
- A blocked model: inspect `reason`; fix the cause; `clear-model-block` (below).
- `BROKER_VISIBILITY_TIMEOUT_SECONDS` must exceed twice `MASTERY_TASK_TIME_LIMIT_SECONDS` (validated);
  exactly one Beat schedules both M8 ticks.

### Operator commands

Run inside a core-api or worker container (the same image, `DATABASE_URL` and pins as the workers):

```sh
python -m app.mastery.admin status --database studygraph
python -m app.mastery.admin probe
python -m app.mastery.admin clear-model-block --database studygraph --actor-email ADMIN_EMAIL \
    --expect-reason model_mismatch --reason pins_fixed
python -m app.mastery.admin retry-stream --database studygraph --actor-email ADMIN_EMAIL \
    --user-id USER_UUID --course-id COURSE_UUID --reason upstream_fixed
```

- `--database` must repeat the name `DATABASE_URL` points to; the target passes the migration safety
  rules (and `MIGRATIONS_REQUIRE_DATABASE_COMMENT` when set) and must be at the schema revision of
  this code. `--actor-email` must name an active admin, checked in the same transaction as the change.
- `status` is read-only: the model state, this process's pins (the key only as `set`), and stream and
  outbox counts by state and error code. No user, course, e-mail or pseudonym is printed.
- `probe` asks the AI service with this process's pins and prints `compatible`, `incompatible` or
  `unavailable` with the reason (exit code 0 only when compatible). It **records nothing**: an
  incompatible result recorded by hand would block the model.
- `clear-model-block` is compare-and-set: it clears only while the block's reason is still
  `--expect-reason`. Repeating it prints `not blocked`. It never touches events, predictions, streams,
  pins or flags. It refuses, before connecting, `ai_state_mismatch` and the epoch codes
  (`epoch_mismatch`, `response_state_epoch_mismatch`, `epoch_changed`). It needs the complete pins in
  the process and refuses, in the same transaction, while CE's stored mastery state (scores, open
  batches, the last compatible probe) was built under another state epoch or pseudonym key than
  those pins: a rotated epoch or key is unreconciled state loss, not a configuration fix.
- `retry-stream` acts on exactly one stream (no bulk mode) and refuses a stream whose last error is
  `ai_state_mismatch` or one of the epoch codes.

| Situation | Typical codes | Recovery |
| --- | --- | --- |
| Model incompatible after a configuration mistake | `model_mismatch`, `protocol_mismatch`, `mock_service`, `response_*` other than `response_state_epoch_mismatch` | Fix the pins or the AI configuration; recreate the affected services (this also empties their probe caches); `probe` until `compatible`; `clear-model-block --expect-reason <reason>`. Events wait as they are; the next tick delivers the backlog in order. Workers cache probe results for `MASTERY_CAPABILITIES_CACHE_SECONDS` (30 s): if a worker was not recreated and the old reason returns, wait that long and clear again. |
| One stream blocked | `upstream_*`, `protocol_*`, `claim_limit_exhausted` | Fix the cause; `retry-stream` for that student and course. The same batch is resent. |
| AI learner state lost, or a state epoch changed | `ai_state_mismatch`, `epoch_mismatch`, `response_state_epoch_mismatch`, `epoch_changed` | Not `retry-stream` or `clear-model-block` alone: follow the reconciliation procedure above (a new epoch and `replay`). Development/demo may instead discard the disposable stack (database and `ai_mastery_state` volume), choose a new epoch and seed again. Until then the model stays blocked (predictions hidden; the baseline and `rule_based/1` keep working). |

## Activation prerequisites

1. AI-2 implements this protocol (non-mock, deduplication by epoch/learner/event, duplicates
   answered with current scores, per-topic ordering) and CE + AI approve it for the shared OpenAPI.
2. Team agreement that the AI service has no PostgreSQL access for mastery (decision 0002, D2); model
   identity, version and epoch agreed and pinned.
3. Pseudonym namespace and key provisioned per deployment (secret store), `AI_SERVICE_TOKEN` provisioned.
4. Revision 0007 applied; worker-mastery deployed; `MASTERY_DELIVERY_ENABLED=true` on
   worker-maintenance and worker-mastery.
5. Retention and reconciliation policies approved before any delivered-row cleanup is added.

Order, once the prerequisites hold (see "Configuration"):

1. ai-service: `MASTERY_PROVIDER=real` with the deployment's `MASTERY_STATE_EPOCH`; recreate it. From
   now on its `ai_mastery_state` volume must persist (never `down -v`).
2. The five pins in `.env`; recreate core-api, worker-mastery and worker-maintenance (delivery still off).
3. Probe the model with these pins: it must be `compatible` (not mock; same name, version and epoch).
   Otherwise fix the configuration first; never enable delivery against an incompatible model.
4. `MASTERY_DELIVERY_ENABLED=true` on worker-maintenance and worker-mastery in a reviewed, untracked
   override (never in `docker-compose.yml`); recreate both.
5. Watch `mastery_model_state`, `mastery_streams` and `mastery_outbox` ("Operations").
