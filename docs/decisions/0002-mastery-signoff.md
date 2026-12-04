# 0002 — Mastery protocol sign-off (D1–D4)

Status: proposed by AI-2; accepted when a CE member approves the pull request that adds this file (`CONTRIBUTING.md`: one CE and one AI member) · Date: 2026-12-04

## Context

The mastery path is built on both sides and tested against each other: CE-1's outbox, delivery
worker, pins and operator CLI (#41–#43), and AI-2's real provider behind `MASTERY_PROVIDER=real`
(#37, #39). It stays off until four open points are agreed by one CE and one AI member
(`CONTRIBUTING.md`, "The contract"). They were listed at the end of `docs/ai2-mastery-provider.md`
and as D1–D4 in the AI-2 readiness audit. Recommendations (D5), item analysis (D7) and retention
(D9) are separate decisions and are not settled here.

## Decision

**D1 — The `studygraph.mastery/1` profile is approved as implemented.** The mastery operations of
`contracts/ai-service.openapi.yaml` (`1.0.0-rc.1`) and their wire rules in
`docs/ai-mastery-integration.md` are the agreed contract. Index, chat and quiz stay PROPOSED.
Any later change to the mastery profile needs the same CE + AI sign-off.

**D2 — The AI service has no access to Postgres.** It never connects to the core database: it
reads no table, writes no table and is given no database credentials. Core-api sends it what an
operation needs over the internal HTTP contract, validates the response and writes every table
itself. For mastery, the AI service keeps its own learner state (SQLite on the `ai_mastery_state`
volume) and receives only pseudonymous, sequenced events; CE-1 writes `mastery_scores` and the
delivery tables. The same rule applies to every other profile (index, chat, quiz, recommendations,
analytics). `CONTRIBUTING.md` is updated accordingly.

**D3 — Lost AI state is signalled by `attempts_seen` below `through_seq`.** The protocol has only
"applied" and "duplicate" buckets, so on lost state the provider lists the batch's non-duplicate
ids under `applied_event_ids` although nothing was stored, and reports each topic's true
`attempts_seen`. CE treats that as StateMismatch: it stores nothing, blocks delivery
(`ai_state_mismatch`) and keeps every event. A third bucket waits for a future `mastery/2`.

**D4 — Pinned identity and epoch ownership.**

- Model: `studygraph-bkt` / `1.0.1-assist09`. AI-2 owns the parameter file and its version. A new
  version is a reviewed pin upgrade approved by CE-1; `1.0.0-assist09` must never be pinned.
- Epoch: CE-1 generates one lower-case UUID per deployment and stores it in the untracked `.env`
  (or the deployment's secret store); ai-service and CE read the same variable. It is never
  rotated while delivered state exists; a rotation is state loss (CE's M10; in development and
  demos, a disposable stack is discarded instead).
- Pseudonym namespace and key: CE-1, per deployment, never given to the AI service.
- Staging: CE-3 provisions these values and keeps the `ai_mastery_state` volume and its backups.

## Consequences

- With this accepted, mastery can be activated in the order of `docs/ai-mastery-integration.md`
  ("Activation prerequisites"); the first activation is a rehearsal on a disposable stack.
- The plan's description of the AI reading `questions/attempts` and writing `chunks`,
  `mastery_scores`, `recommendations` or `analytics_*` directly no longer applies.
- The proposed index profile (`docs/ai-indexing-integration.md`, "AI-1 write and replay") gives the
  AI-1 provider a restricted SQL writer for chunks. Under D2 it must change before that profile is
  approved: the provider returns the chunks and embeddings, and core-api writes them (CE-1 + AI-1).
- Still needed before a live demo, outside this decision: CE-3 sign-in (#35) and a source of
  practice attempts (CE-1's seeded quiz until AI-1 quiz generation exists).
