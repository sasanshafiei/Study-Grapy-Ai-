# 0003 — Recommendations protocol, evaluation metric and AI state retention (D5, D8, D9)

Status: **accepted** by CE-1 and AI-2, 2026-12-04; recorded when a CE member approves the pull
request that adds this file (`CONTRIBUTING.md`: one CE and one AI member). Team heads-up for D8.

Date: 2026-12-04

## Context

Decision 0002 settled the mastery profile (D1–D4, D10). The AI-2 readiness audit lists three more
points for CE-1 and AI-2:

- D5: the open points of the recommendations proposal ([ai-recommendations-contract.md](../ai-recommendations-contract.md));
- D8: the Table-6 "top 3" metric of the recommendation evaluation;
- D9: retention and deletion of the AI service's learner state.

CE-1 and AI-2 have agreed all three as proposed. D6 (`rule_based/1` as the demo fallback) and D7
(owner of item analysis) are team decisions and are not settled here.

## Decision

**D5 — `studygraph.recommendations/1` open points, as proposed by AI-2.**

- `max_items` is an integer from 1 to 6 (`rule_based/1` and the dashboard show at most 6).
- At most one evidence entry of each kind per topic.
- `document_id` is required for `class_material` and `external_resource` candidates and forbidden
  for the other types.
- Size limits: at most 500 evidence entries and 300 candidates per request.
- Prediction evidence carries the prediction's `next_review_at` (null when there is none). This
  makes the `review_due` reason code usable.
- Pinned model identity: `studygraph-rank` / `0.1.0`. A new version is a reviewed pin upgrade
  approved by CE-1, as for mastery.
- Core-api serves `rule_based/1` whenever the AI is unavailable, refuses, is slow or sends a reply
  that fails validation.
- The rest of the proposal stands: the AI only selects and orders candidates core-api sent, with
  reason codes from the fixed allowlist and evidence ids that core-api sent for that topic.

This agrees the protocol; it does not implement it. WP-G adds the route behind
`RECOMMENDATIONS_PROVIDER=real`, the OpenAPI entry and a fixture (contract change: one CE and one
AI member). The CE side builds the candidates and evidence, validates the reply and renders
`model_ranked/1`. `AI_RECOMMENDATIONS_ENABLED` stays refused by Settings until that exists.

**D8 — Recommendation evaluation metric.** `hit@3` is whether a weak topic is among the first 3
**distinct** topics of the list. Systems are compared at the **same** per-topic limit (2 or 3
items per weak topic), on the same simulated learners, with paired statistics over 5 seeds (exact
McNemar, Holm-adjusted). The old item-level metric is kept as `item_hit_at_3` for reference only.
Definitions and results: [eval/recommendations/README.md](../../eval/recommendations/README.md).

**D9 — Retention of AI learner state.** The AI service deletes a learner's state for a course,
keyed by (`learner_ref`, `course_ref`) in the current epoch, when the learner leaves the course.
After an epoch rotation, state stored under old epochs is dropped. The AI service still never
reads core tables (decision 0002, D2), so core-api must tell it: the deletion request is a new
operation of the mastery profile and needs its own contract change (one CE and one AI member)
before it is implemented. Backups of the `ai_mastery_state` volume follow the same rule: one taken
before a deletion is not restored after it.

## Consequences

- WP-G can start: AI-2 implements the agreed protocol; CE-1 builds the caller.
- The ranker's protocol module (`services/ai-service/app/recommendations/protocol.py`) already
  enforces the D5 bounds; it gains `next_review_at` on prediction evidence in WP-G.
- The recommendation evaluation's metric is no longer labelled "proposed".
- D9 needs a deletion operation in the mastery profile and an unenrolment hook on the CE side;
  until then no AI learner state is deleted, and the retention rule is a commitment, not a
  running feature. The AI side (`POST /ai/v1/mastery/delete` and `admin purge-epochs`) follows
  in its own contract-change pull request; the CE hook is still to build.
