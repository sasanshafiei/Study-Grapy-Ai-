# 0005 — Mastery state reconciliation (M10) and learner-data retention

Status: R1–R4 and R5's AI-2 rules **accepted**, 2026-12-08. Proposed by AI-2. CE-1 (emirbakac) delegated CE's
approval of this work to AI-2, which counts as the CE member's approval (`CONTRIBUTING.md`: one CE and one AI
member). R5's periods for CE's own tables **accepted** 2026-12-09 under the same delegation and built
(`app/retention_expiry.py`); the LLM usage period is set once the semester's cost split is done.

Date: 2026-12-08

## Context

Decision 0002 (D10) keeps a persistent environment blocked after AI state loss "until CE's M10
reconciliation exists". Decision 0003 (D9) commits to deleting a learner's AI state when they leave a
course, but CE's unenrolment hook is not built. `docs/backend-handoff.md` lists both as one open team
item: "retention periods and the mastery reconciliation procedure". CE's M10 outline is in
[ai-mastery-integration.md](../ai-mastery-integration.md) ("Reconciliation and epoch transitions"). This
record proposes the procedure, who does each step, what the AI side guarantees, and the retention rules.

## Decision

**R1 — When reconciliation is used.** Only when the AI service's state can no longer continue CE's
sequence:

- the `ai_mastery_state` volume is lost or corrupt and there is no current backup;
- a backup older than the last delivered batch was restored;
- the epoch, the pseudonym key or the namespace was rotated.

CE sees these as `ai_state_mismatch` or one of the epoch codes. Reconciliation is **not** used for:

- **A model version upgrade.** Each topic state records the model it was computed with. On the first
  batch after an upgrade the AI side rebuilds that topic from its own stored events with the new
  parameters (`store.load_topic`). The pin upgrade itself stays a reviewed CE-1 decision (0002, D4).
- **A configuration block** (`model_mismatch`, `mock_service`, ...): `clear-model-block`.
- **One blocked stream** (`upstream_*`, `claim_limit_exhausted`): `retry-stream`.

**R2 — Always a new epoch and a full replay.** The old epoch is never patched, and partial state is
never kept. The steps, in order:

| Step | Owner | Action and check |
| --- | --- | --- |
| 1 | CE | Stop dispatch (`MASTERY_DELIVERY_ENABLED=false` on worker-maintenance and worker-mastery); wait until no stream is `delivering`. |
| 2 | CE | Generate the new epoch (lower-case UUID), plus a new key or namespace if those were the cause. |
| 3 | AI-2 | Set `MASTERY_STATE_EPOCH` on ai-service and recreate it. `admin status` must show the new configured epoch, with every stored epoch marked "NOT the configured epoch" (the new one has no events yet). Old epochs stay on the volume until step 7. |
| 4 | CE | Replay job (needs CE's migration, R3): rebuild the outbox for the new epoch from the immutable attempts, per learner and topic from `topic_seq = 1`, in the original order. |
| 5 | CE | Pin the new epoch, recreate the CE services, `probe` → `compatible`, `clear-model-block`, enable dispatch. |
| 6 | CE + AI-2 | Verify: the AI `status` event count for the new epoch equals the number of replayed events CE delivered. Predictions reappear. |
| 7 | AI-2 | `admin purge-epochs --keep <new epoch> --yes` removes the old epochs. Then delete AI state backups taken before step 3. |

While steps 1–6 run, model predictions stay hidden, and the dashboard uses the baseline and
`rule_based/1`, as with any block today.

**R3 — What the replay must contain (CE).**

- The replay must skip learners who left the course and deleted users, so it never recreates state
  that D9 deleted.
- Delivered outbox rows of the old epoch are kept and not rewritten (the M8 guard). The new epoch gets
  its own rows, for example through an epoch column on the outbox. The migration and the job are CE's;
  this record does not design them.
- The replay is bounded and audited like the other operator commands: it runs only with an admin
  actor, logs counts and never logs ids.

**R4 — What the AI side guarantees during a replay.** All of this exists today:

- It applies events exactly once per `(epoch, learner_ref, event_id)`, so a retried replay batch is a
  duplicate, not a double count.
- It processes each topic in `topic_seq` order and limits a batch to `max_events`. A replay that skips
  a sequence is reported as lost state (0002, D3), never silently applied.
- **Same answers, same scores:** the model is deterministic, so a replay of the same attempts gives the
  same per-topic state. Only the review dates move, because they are computed from the time of the
  call.
- **Throughput:** 20,000 events (200 learners × 5 topics × 20 answers, batches of 100) took 60 s on an
  ordinary laptop, through the full HTTP path, so about 330 events/s. A semester course fits in
  minutes, and CE's normal backoff and lease rules apply.
- It never reads a core table: the replay reaches it only as ordinary `/mastery/update` batches.

**R5 — Retention.**

AI-2's data, proposed for agreement here:

- **AI learner state** is kept while the learner is enrolled. It is deleted on unenrolment, through
  `POST /ai/v1/mastery/delete` from CE's departure hook (D9, revision 0017), and when the course is
  deleted, through the same call for each of the course's streams (the hook makes it once the course's
  enrollments are removed).
- **Old epochs** are purged at step 7, at most 7 days after the new epoch is `compatible`.
- **AI state backups:** keep at most the last 7. A backup taken before a deletion or an epoch change is
  never restored. It is deleted at the next backup or at step 7.

CE's tables (accepted 2026-12-09; the setting that holds each period in brackets):

| Data | Period |
| --- | --- |
| `study_events` | 180 days [`STUDY_EVENTS_RETENTION_DAYS`] |
| `mastery_scores` predictions | the latest per learner and topic only: the table holds one row each, replaced in place, so no job is needed |
| stored recommendations | 30 days after issue [`RECOMMENDATION_RETENTION_DAYS`] |
| chat history | 180 days after a conversation's last activity, or with its course [`CHAT_HISTORY_RETENTION_DAYS`] |
| `llm_usage` | until the end of the semester's cost split, then 90 days [`LLM_USAGE_RETENTION_DAYS`: 0 keeps rows until it is set] |
| harvest history / quiz quota | 30 / 14 days [`HARVEST_HISTORY_RETENTION_DAYS` / `QUIZ_QUOTA_RETENTION_DAYS`] |

## Consequences

- CE's M10 is built (revision 0018, `app/mastery/replay.py`, `python -m app.mastery.admin replay`). R3's
  "epoch column" is an outbox **generation**: each replay is a numbered row of `mastery_replays` that names
  its epoch, and its events are a new generation of the outbox, so the old epoch's rows keep their keys and
  guards. Delivery reads only the latest generation, and only under the epoch it was replayed for. A
  persistent environment is now recovered by R2 instead of by discarding the stack; development and demo
  stacks may still be discarded and seeded again (0002, D10).
- The unenrolment hook (D9) is built (revision 0017); a future course deletion removes the
  enrollments first and the hook deletes each stream. AI-2's side is built
  (`POST /ai/v1/mastery/delete`, `admin purge-epochs`).
- R5's CE periods are enforced by the analytics maintenance tick (`app/retention_expiry.py`, one bounded
  batch per table per tick, next to study-event retention). LLM usage expires once
  `LLM_USAGE_RETENTION_DAYS` is set.
