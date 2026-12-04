# 0002 — Mastery protocol sign-off (D1–D4, D10)

Status: **proposed, pending joint sign-off; not yet locked.**

- **Proposed by AI-2.** Revised by CE-1 and approved by CE-1 (emirbakac) on 2026-12-04 for D1–D4 and D10 as worded here.
- **AI-2 has not yet agreed to CE-1's revisions:** the narrowed D2, the D3 clarification, the D4 staging note and D10. Until AI-2 agrees, this is not a joint CE + AI decision (`CONTRIBUTING.md`: one CE and one AI member).
- **Until then the mastery profile stays PROPOSED,** and `MASTERY_DELIVERY_ENABLED` must not be turned on.
- D4's staging line is not yet acknowledged by CE-3.
- This file was merged in this state at CE-1's request, so the proposal and the ownership rules are recorded on `main`. When AI-2 agrees, update this status line to "accepted".

Date: 2026-12-04

## Context

The mastery path is built on both sides and tested against each other: CE-1's outbox, delivery
worker, pins and operator CLI (#41–#43), and AI-2's real provider behind `MASTERY_PROVIDER=real`
(#37, #39). It stays off until four open points are agreed by one CE and one AI member
(`CONTRIBUTING.md`, "The contract"). They were listed at the end of `docs/ai2-mastery-provider.md`
and as D1–D4 in the AI-2 readiness audit. D10 (state-loss recovery for the capstone) was added by
CE-1. Recommendations (D5), item analysis (D7), the evaluation metric (D8) and retention (D9) are
separate decisions and are not settled here.

## Decision

**D1 — The `studygraph.mastery/1` profile is approved as implemented.** The mastery operations of
`contracts/ai-service.openapi.yaml` (`1.0.0-rc.1`) and their wire rules in
`docs/ai-mastery-integration.md` are the agreed contract. Index, chat and quiz stay PROPOSED.
Any later change to the mastery profile needs the same CE + AI sign-off.

**D2 — Data boundary for AI-2's components.** AI-2's mastery, recommendations and learning
analytics components must not directly read or write core PostgreSQL tables. Core API owns
authorization, database access, event construction, validation and persistence. AI-2 owns its own
SQLite mastery state (the `ai_mastery_state` volume). AI-2 receives the required data through
approved internal service contracts: for mastery, pseudonymous, sequenced events over
`studygraph.mastery/1`, after which core-api writes `mastery_scores` and the delivery tables from
validated responses. AI-2 may develop necessary CE-1 integration adapters through scoped PRs that
CE-1 reviews. Schema changes, migrations, database privileges, integrity constraints and
destructive operations remain under CE-1 ownership. `CONTRIBUTING.md` and
`docs/ai-mastery-integration.md` ("Ownership and development permissions") say what this means
in practice.

This decision does not change AI-1's index and retrieval boundary. Revision 0009's restricted
`SECURITY DEFINER` routines, `commit_index_generation` (EXECUTE for `studygraph_ai_indexer`) and
`retrieve_index_chunks` (EXECUTE for `studygraph_ai_retriever`), together with CE's invoker-rights
`verified_index_generation`, stay the documented, still-PROPOSED design in
`docs/ai-indexing-integration.md` §8 and `docs/database-security.md`. The two AI groups have no
table privileges. AI-1 and CE-1 decide whether to keep or replace that design when the index
profile is approved, with a team heads-up. This decision adds and removes no grant, routine or
role.

**D3 — Lost AI state is signalled by `attempts_seen` below `through_seq`.** The protocol has only
"applied" and "duplicate" buckets, so on lost state the provider lists the batch's non-duplicate
ids under `applied_event_ids` although nothing was stored, and reports each topic's true
`attempts_seen`. CE treats that as StateMismatch: it stores nothing, blocks delivery
(`ai_state_mismatch`) and keeps every event. A third bucket waits for a future `mastery/2`.
The applied and duplicate lists still partition the batch, so the response stays schema-valid, but
CE counts none of those ids as applied: it writes no score and does not mark the batch's events
delivered. CE does not retry automatically, because the stream and the model are blocked and
predictions are hidden. Sending the same batch again would return the same signal. Only the
state-loss procedure (D10) clears the block; the operator CLI refuses to clear
`ai_state_mismatch`.

**D4 — Pinned identity and epoch ownership.**

- Model: `studygraph-bkt` / `1.0.1-assist09`. AI-2 owns the parameter file and its version. A new
  version is a reviewed pin upgrade approved by CE-1; `1.0.0-assist09` must never be pinned.
- Epoch: CE-1 generates one lower-case UUID per deployment and stores it in the untracked `.env`
  (or the deployment's secret store); ai-service and CE read the same variable. It is never
  rotated while delivered state exists; a rotation is state loss (see D10).
- Pseudonym namespace and key: CE-1, per deployment, never given to the AI service.
- Staging (proposed to CE-3, not yet acknowledged by CE-3): CE-3 provisions these values and
  keeps the `ai_mastery_state` volume and its backups.

**D10 — State-loss recovery for the capstone.** On a development or demo stack, real AI state
loss is handled by discarding the disposable stack (CE database and `ai_mastery_state` volume),
choosing a new epoch and seeding again. A persistent environment stays blocked until CE's M10
reconciliation exists: predictions stay hidden, and the baseline and `rule_based/1` keep working.
M10 is not implemented and needs its own approved plan and migration. Until then, the operator CLI
keeps refusing to clear `ai_state_mismatch` and every epoch code.

## Consequences

- With this accepted, mastery can be activated in the order of `docs/ai-mastery-integration.md`
  ("Activation prerequisites"); the first activation is a rehearsal on a disposable stack.
- The plan's description of AI-2 reading `questions/attempts` or writing `mastery_scores`,
  `recommendations` or `analytics_*` directly no longer applies.
- AI-1's proposed index profile, including its restricted SQL writer and reader (revision 0009,
  `docs/ai-indexing-integration.md` "AI-1 write and replay"), is unaffected; AI-1 and CE-1 decide
  it.
- Still needed before a live demo, outside this decision: CE-3 sign-in (#35) and a source of
  practice attempts (CE-1's seeded quiz until AI-1 quiz generation exists).
