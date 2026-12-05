# studygraph.recommendations/1 — agreed AI recommendation ranking

**Status: AGREED by CE-1 and AI-2 ([decision 0003](decisions/0003-recommendations-metric-retention.md),
D5). Both sides are implemented (WP-G).** The CE adapter (`services/core-api/app/recommendations/`)
renders `model_ranked/1` on the dashboard while `AI_RECOMMENDATIONS_ENABLED=true` (default `false`) and
serves `rule_based/1` otherwise and on every failure; details in [dashboard-api.md](dashboard-api.md).

## Where it lives

- Shared OpenAPI ([contracts/ai-service.openapi.yaml](../contracts/ai-service.openapi.yaml)):
  `GET /ai/v1/recommendations/capabilities` and `POST /ai/v1/recommendations/rank`, header
  `X-StudyGraph-Protocol: studygraph.recommendations/1`, the same bearer token, strict JSON, byte
  limit and error envelope as the other profiles.
- Fixture ([contracts/fixtures/recommendations.json](../contracts/fixtures/recommendations.json)):
  served with `mock: true` by default. Its response is the real ranker's output for its request.
- Real ranker: `RECOMMENDATIONS_PROVIDER=real` on ai-service serves `studygraph-rank` / `0.1.0`
  (`services/ai-service/app/recommendations/`). It is stateless: it reads only the request and
  keeps nothing. Capabilities: `max_items` 6, `max_evidence` 500, `max_candidates` 300.
- Rules the JSON schema cannot express are checked by `protocol.validate_request` (request) and
  `protocol.check_response` (response). Core-api runs both on a byte-identical copy of that module
  (`services/core-api/app/recommendations/protocol.py`; `contracts/tests/test_ce_recommendation_adapter.py`
  fails if the copies differ). A change to the validator is made in both files in one pull request.

## Principle: the AI ranks candidates, core-api decides

Core-api builds the candidate list from data it already trusts; the AI may only **select and
order** those candidates and attach a reason code. It can never introduce a target, a URL, free
text or evidence that core-api did not send.

## Request (core-api → AI)

```json
{"protocol": "studygraph.recommendations/1", "request_id": "<uuid>", "learner_ref": "<64 hex>",
 "course_ref": "<64 hex>", "max_items": 6,
 "evidence": [{"evidence_id": "e1", "kind": "recent_window", "topic_id": "<uuid>", "window": 5, "correct": 2},
              {"evidence_id": "e2", "kind": "prediction", "topic_id": "<uuid>", "mastery": 0.41,
               "model_version": "1.4.0", "through_seq": 12, "next_review_at": "2026-12-10T09:00:00Z"}],
 "candidates": [{"candidate_id": "c1", "type": "review_topic", "topic_id": "<uuid>"},
                {"candidate_id": "c2", "type": "class_material", "topic_id": "<uuid>", "document_id": "<uuid>"},
                {"candidate_id": "c3", "type": "external_resource", "topic_id": "<uuid>", "document_id": "<uuid>"},
                {"candidate_id": "c4", "type": "practice_quiz", "topic_id": "<uuid>"}]}
```

- Candidates are exactly what `rule_based/1` may recommend now: topics of the course, documents
  visible under the M5/M6 rules, `practice_quiz` only while quizzes can be started.
- Evidence is the caller's own committed attempts and valid predictions only (pseudonymous, no
  answers, no question text). Study events are not evidence.

## Response (AI → core-api)

```json
{"protocol": "studygraph.recommendations/1", "request_id": "<echo>", "mock": false,
 "model": {"name": "…", "version": "…"},
 "items": [{"candidate_id": "c2", "reason_code": "low_recent_accuracy", "evidence_ids": ["e1"]}]}
```

## Agreed bounds (decision 0003, D5)

- `max_items` 1–6; at most one evidence entry of each kind per topic;
- `document_id` required for `class_material` and `external_resource`, forbidden otherwise;
- at most 500 evidence entries and 300 candidates;
- prediction evidence also carries `next_review_at` (or null), so `review_due` can be used;
- pinned model identity `studygraph-rank` / `0.1.0`; a new version is a reviewed pin upgrade.

## Validation (all or nothing, then fall back to rule_based/1)

- exact keys, echoed request id, `mock` literally `false`, a pinned model identity;
- every `candidate_id` was sent, no repeats, at most `max_items`;
- `reason_code` from a fixed allowlist (`low_recent_accuracy`, `low_prediction`, `not_practised`,
  `review_due`); every `evidence_ids` entry was sent and refers to the candidate's topic;
- the reason code is backed by its evidence: `low_recent_accuracy` cites a `recent_window`,
  `low_prediction` a `prediction`, `review_due` a `prediction` whose `next_review_at` is not null,
  and `not_practised` cites nothing;
- ids, refs and versions match their patterns in full (a trailing newline is refused);
- no URL, title, text or id that core-api did not send; any other field rejects the response.

Core-api renders the text from templates and the persisted records (title, URL, licence), labels
items `basis: "model_ranked/1"`, keeps `evidence_strength` from its own evidence, re-checks
visibility in the response snapshot, and serves `rule_based/1` whenever the AI is unavailable,
refused or slow. The ranker `0.1.0` does not emit `review_due` (it ignores `next_review_at`); using
it is a new, reviewed pin. Interaction events (shown/opened/dismissed) stay untrusted telemetry and are not
training labels without a separate approval.
