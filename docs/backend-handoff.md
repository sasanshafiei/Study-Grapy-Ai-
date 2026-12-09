# Backend handoff (CE-1 → CE-2, CE-3, AI-1, AI-2)

This is the final CE-1 handoff for the capstone backend: what is built, how to run it from a fresh clone, how to
switch features on in the right order, what the clients still have to change, and what each team still has to do.
Schema head: **revision 0016**. Authoritative API: [`contracts/core-api.v1.openapi.json`](../contracts/core-api.v1.openapi.json)
(CI fails when it drifts from the code). AI boundary: [`contracts/ai-service.openapi.yaml`](../contracts/ai-service.openapi.yaml).

Everything risky is **off by default** in `docker-compose.yml`. A demo turns features on with an untracked overlay
and `.env`, never by editing the tracked defaults.

## 1. CE-1 completion checklist

| Capstone item | Status | Where |
| --- | --- | --- |
| Course document upload, parsing (PDF **and PowerPoint .pptx**), withdrawal | done | [document-ingestion.md](document-ingestion.md), [document-processing.md](document-processing.md) |
| Indexing hand-off to AI-1, hybrid retrieval with origin-labelled citations | done (AI-1 real provider) | [ai-indexing-integration.md](ai-indexing-integration.md), [ai-chat-integration.md](ai-chat-integration.md) |
| Chat proxy (SSE), **stored chat history per user and course, thumbs up/down**, history-aware follow-ups | done (0014) | [chat-history.md](chat-history.md) |
| Practice quizzes, graded attempts | done | [quiz-api.md](quiz-api.md) |
| Dashboard, mastery delivery to AI-2, recommendations (`model_ranked/1`, `rule_based/1`) | done | [dashboard-api.md](dashboard-api.md), [ai-mastery-integration.md](ai-mastery-integration.md) |
| **Stored recommendations** with reason, target and shown/clicked/dismissed status | done (0014) | [dashboard-api.md](dashboard-api.md#stored-recommendations) |
| Study events, professor class analytics (minimum group 5) | done, analytics off pending privacy review | [study-events.md](study-events.md), [analytics-privacy.md](analytics-privacy.md) |
| Exam builder, AI drafts (PROPOSED exam/1), PDF/DOCX export | done | [exam-api.md](exam-api.md), [exam-export.md](exam-export.md) |
| Scheduled harvesting (Wikipedia, OpenStax), licence checks, missing-page detection, stale exclusion from retrieval | done | [external-harvesting.md](external-harvesting.md) |
| robots.txt | done as policy: both connectors use APIs, not page crawling; rules fixed for any future fetcher | [external-harvesting.md §13](external-harvesting.md) |
| Admin: jobs + retry, sources, enable/disable, manual harvest run, **add an allowed domain**, **LLM usage** | done (0015) | [admin-api.md](admin-api.md), [llm-usage.md](llm-usage.md) |
| Topic extraction (REQ-036): topic map + 3–5 query candidates per topic, auto-run after indexing, human approval | adapter done (0016) against AI-2's provider; topics/1 signed off (decision 0004) and in the shared contract, off in tracked compose | [topic-extraction-handoff.md](topic-extraction-handoff.md#ce-adapter-revision-0016-off-by-default) |
| Manual web search, Lane B (`class_plus_web`) | **needs a team decision**: no approved free provider or contract | §7 |
| Learner-state retention / epoch reconciliation (D9, M10) | D9 done: AI learner state is deleted when a learner leaves a course (revision 0017); M10 replay done (revision 0018, `admin replay`); R5 expiry jobs done (`app/retention_expiry.py`); the LLM usage period waits for the cost split | §7 |
| Account provisioning (professor/admin), push reminders, staging host | **CE-3** | §6 |

## 2. Run it from a fresh clone

Prerequisites: Docker with Compose. For real AI on a laptop: [Ollama](https://ollama.com) on the host with the
model pulled once by the operator (`ollama pull qwen3:4b-instruct`; that is a download, do it deliberately).

```bash
git clone https://github.com/sasanshafiei/Study-Grapy-Ai-.git studygraph && cd studygraph
cp .env.example .env            # then set the secrets below; .env is untracked, never commit it
```

Secrets and per-deployment values in `.env` (generate each with `openssl rand -hex 32` where a key is needed):

| Variable | Needed for |
| --- | --- |
| `JWT_SECRET` (>= 32 chars) | sign-in at all |
| `AI_SERVICE_TOKEN` (>= 32 chars) | any call between core-api and ai-service |
| `STUDYGRAPH_APP_DB_PASSWORD` | the runtime DB login `db-init` creates (change from the dev default outside a laptop) |
| `AI1_REAL=1`, `AI1_PROVIDER=real`, `AI1_INDEXER_DATABASE_URL`, `AI1_RETRIEVER_DATABASE_URL` | real indexing, chat, quiz, exam drafts (§3) |
| `AI1_LLM_PROVIDER=ollama`, `AI1_OLLAMA_BASE_URL=http://host.docker.internal:11434`, `AI1_LLM_TIMEOUT_SECONDS=90`, `AI1_QUIZ_REGENERATE_WITHIN_SECONDS=60`, `AI1_CHAT_SCOPES=class_only,class_plus_external` | local LLM (free) |
| `MASTERY_PROVIDER=real`, `MASTERY_STATE_EPOCH`, the pins `MASTERY_MODEL_NAME`, `MASTERY_MODEL_VERSION`, `MASTERY_PSEUDONYM_NAMESPACE`, `MASTERY_PSEUDONYM_KEY` | mastery (§4) |
| `RECOMMENDATIONS_PROVIDER=real` | AI-2 ranker |
| `TOPICS_PROVIDER=real` (with `AI1_REAL=1` and `AI1_RETRIEVER_DATABASE_URL`) | AI-2 topic extractor (§4 step 7) |
| `HARVEST_USER_AGENT` (real contact) | harvesting |
| `CORS_ALLOWED_ORIGINS` | the web client's origin, e.g. `["http://localhost:3000"]` |
| `DEMO_MASTERY_DELIVERY`, `DEMO_AI_RECOMMENDATIONS`, `DEMO_HARVEST`, `DEMO_ANALYTICS`, `DEMO_TOPIC_EXTRACTION` | the overlay's late switches (§4), `false` until their step |

Start, migrate, provision, check (order matters; never `down -v`, the `ai_mastery_state` volume must persist):

```bash
O="-f docker-compose.yml -f infra/demo/compose.demo.example.yml"
docker compose $O build                       # AI1_REAL=1 in .env builds the real AI-1 image
docker compose $O up -d db redis
docker compose run --rm migrate               # alembic upgrade head as the schema owner
docker compose run --rm db-init               # roles, studygraph_app login, grants; re-run after EVERY upgrade
docker compose run --rm migrate alembic current   # expect: 0016 (head)
docker compose $O up -d
docker compose exec core-api python -m app.ingestion.admin init-storage --database studygraph   # once
bash infra/dev/smoke.sh                       # read-only: identity, grants, workers, ports
```

[`infra/demo/compose.demo.example.yml`](../infra/demo/compose.demo.example.yml) is the secret-free overlay with the
settings of the full-system rehearsal (chat with class and external scopes, quizzes, exams with the PROPOSED
exam/1 acknowledgement, chat history, index topic tags, longer local-model deadlines, LLM usage). It is for a laptop
or a disposable staging stack: it turns on PROPOSED protocols that are not approved for a shared deployment.

**AI database logins** (CE-3 provisions them; never give AI-1 the app or owner login). As the owner:

```bash
docker compose exec db psql -U studygraph studygraph
```
```sql
CREATE ROLE ai1_indexer LOGIN INHERIT IN ROLE studygraph_ai_indexer;
\password ai1_indexer
CREATE ROLE ai1_retriever LOGIN INHERIT IN ROLE studygraph_ai_retriever;
\password ai1_retriever
```

Then `AI1_INDEXER_DATABASE_URL=postgresql://ai1_indexer:<password>@db:5432/studygraph` and the same for the
retriever, and `docker compose $O up -d ai-service`. The groups have only `EXECUTE` on
`commit_index_generation` / `retrieve_index_chunks`; no table access ([database-security.md](database-security.md)).
The first real start downloads the embedding and reranker weights into the `ai1_models` volume
(`HF_HUB_OFFLINE=0`); set `HF_HUB_OFFLINE=1` afterwards.

**Seed and accounts.**

```bash
docker compose exec -e ENVIRONMENT=development core-api python -m app.seed.admin demo --database studygraph
```

creates a General Chemistry course (join code `SEEDCHEM`), a professor, an admin, a student and placeholder
topics ([demo-seed.md](demo-seed.md)). Seeded users have **no usable password** by design. Until CE-3's provisioning
API exists, the demo workaround is: register through `POST /api/v1/auth/register` (always a student), then, on a
demo database only, as the owner: `UPDATE users SET role = 'professor' WHERE email = '...';` (or `'admin'`).
Real topic maps: `python -m app.topics.admin import` ([course-topics.md](course-topics.md)), or automatic extraction
from the indexed lectures (§4 step 7, PROPOSED).

## 3. Providers: fixture or real, Ollama or Anthropic

| Piece | Default (tracked compose) | Real | Notes |
| --- | --- | --- | --- |
| AI-1 index, chat, quiz, exam drafts | `AI1_PROVIDER=fixture` (mock; core-api refuses mock output) | `real` + `AI1_REAL=1` image + the two logins + an LLM | an incomplete real profile answers 503, never fixture output |
| LLM | — | `AI1_LLM_PROVIDER=ollama` (local, free, `qwen3:4b-instruct`) or `anthropic` (`ANTHROPIC_API_KEY`, **paid**, default `claude-haiku-5-5`) | Anthropic needs a team budget decision first. Ollama is slower and weaker (rehearsal: two answerable questions abstained) |
| AI-2 mastery | `MASTERY_PROVIDER=fixture` | `real` with the deployment's epoch | stateful: keep `ai_mastery_state` |
| AI-2 ranker | `RECOMMENDATIONS_PROVIDER=fixture` | `real` (`studygraph-rank` 0.1.0, stateless) | core-api uses it only with `AI_RECOMMENDATIONS_ENABLED=true`, else `rule_based/1` |

## 4. Activation order

**AI-2 in one command** (steps 2, 3 and 7 on a disposable stack): `bash infra/demo/ai2-on.sh`. It fills in the
missing AI-2 values in `.env` (it generates the epoch, namespace and pseudonym key once and never replaces them),
recreates the services in this order, checks `/health`, the AI `admin status` and the `probe`, and turns the late
switches on only after `compatible`. `--check` runs the checks alone and changes nothing. Topic extraction is
included only when `.env` has `AI1_REAL=1` and the retriever login.

Live trial, 2026-12-09 (Windows 10, Podman 6.2 with Docker Compose v5, fixture AI-1): `ai2-on.sh` passed (`compatible`
before any switch). A student answered the seeded practice round 1 through the attempts route; all 10 events were
delivered, the AI `status` counted the same 10, and the dashboard showed `kind: model` predictions from
`studygraph-bkt` 1.0.1-assist09 with `model_ranked/1` recommendations. On Windows, check the scripts out with LF
(`.gitattributes` does it). `infra/dev/smoke.sh` passes on the same Podman stack (16 checks, 2026-12-09; its
`docker inspect` template reads the health status in a form both Docker and Podman accept).

1. **Indexing, chat, quiz, exams**: real AI-1 provider and logins (§2, §3), `AI_SERVICE_TOKEN` on both sides; the
   overlay's `INDEXING_ENABLED`, `CHAT_ENABLED`, `QUIZ_*`, `EXAMS_*`. Check `GET /api/v1/admin/overview` (switches)
   and upload one document: it must reach `indexed` in `GET /api/v1/admin/jobs`.
2. **Mastery** ([ai-mastery-integration.md, "Activation prerequisites"](ai-mastery-integration.md#activation-prerequisites)):
   1. ai-service `MASTERY_PROVIDER=real` with `MASTERY_STATE_EPOCH`; recreate it.
   2. The five pins in `.env`; recreate core-api, worker-mastery, worker-maintenance (delivery still off).
   3. `docker compose exec core-api python -m app.mastery.admin probe` must say `compatible`.
   4. Only then `DEMO_MASTERY_DELIVERY=true`; recreate worker-maintenance and worker-mastery.
3. **Recommendations**: `RECOMMENDATIONS_PROVIDER=real`, then `DEMO_AI_RECOMMENDATIONS=true`; recreate core-api.
   `STUDY_EVENTS_ENABLED=true` (in the overlay) lets clients report shown/opened/dismissed.
4. **Harvesting** ([external-harvesting.md §10](external-harvesting.md)), all `python -m app.harvest.admin … --database studygraph`:
   `init-source --provider wikipedia --language en` (or `--provider openstax --book chemistry-2e`), `enable-source`,
   `course-opt-in --course C --source S`, `propose-queries --course C`, `approve-query --course C --topic T --text "EXACT"`.
   Then `HARVEST_USER_AGENT` with a real contact and `DEMO_HARVEST=true`; recreate worker-maintenance **and**
   worker-harvest (both need the flag). Pause by setting the flag back to false; **never** pause with
   `disable-source`, which also hides the harvested documents. An egress restriction for worker-harvest is a
   deployment prerequisite compose does not provide.
5. **Analytics**: after the privacy review, `DEMO_ANALYTICS=true` (core-api and worker-maintenance). Only completed
   UTC weeks with at least 5 students who answered practice quizzes are shown; the current week never is.
6. **LLM usage**: on by default (`LLM_USAGE_ENABLED`); `LLM_USAGE_ACCEPT_PROPOSED_HEADERS` stays off until the
   usage/1 sign-off ([llm-usage.md](llm-usage.md)).
7. **Topic extraction** (REQ-036, topics/1 signed off in decision 0004;
   [topic-extraction-handoff.md, "CE adapter"](topic-extraction-handoff.md#ce-adapter-revision-0016-off-by-default)):
   1. ai-service `TOPICS_PROVIDER=real` on the `AI1_REAL=1` image with `AI1_RETRIEVER_DATABASE_URL`; recreate it.
      Its `GET /ai/v1/topics/capabilities` (bearer token and `X-StudyGraph-Protocol: studygraph.topics/1`;
      without the header it answers 400 `protocol_mismatch`) must answer 200 with `"mock": false`.
   2. `DEMO_TOPIC_EXTRACTION=true`, then recreate worker-maintenance **and** worker-index, which both need it.
   3. Indexed class lectures trigger one extraction per course on the next dispatch tick; upload is never
      blocked. Check `SELECT outcome, error_code, topics_created FROM topic_extractions` and the course's topics.
   4. Then continue as in step 4: `propose-queries --course C` lists each topic's name and its 3–5 extracted
      candidates, and `approve-query` accepts up to 5 exact texts per topic. Nothing is approved automatically.
      `approve-query` refuses until the course has opted in to a source (`course-opt-in`).
   5. Live trial on the local stack (2026-12-09): four lectures extracted within seconds of indexing, 20 topics,
      same precision as the offline evaluation; too little material and a change while queued behave as designed
      ([topic-extraction-handoff.md, "Live trial"](topic-extraction-handoff.md#live-trial-local-stack-2026-12-09)).

## 5. API reference (compact)

All under `/api/v1` unless noted; bearer token from `POST /auth/login`. Full shapes, errors and examples: the OpenAPI.

| Area | Endpoints |
| --- | --- |
| Health | `GET /health`, `/health/db`, `/health/ready` (no prefix) |
| Auth (CE-3) | `POST /auth/register` (student), `/auth/login`, `/auth/refresh`, `/auth/password` |
| Courses | `GET/POST /courses`, `POST /courses/join` (join code), `GET /courses/{id}/topics` |
| Materials | `GET/POST /courses/{id}/documents` (PDF or .pptx, multipart field `file`), `DELETE /documents/{id}` (withdraw) |
| Chat | `POST /courses/{id}/chat` (SSE; optional `session_id`), `GET …/chat/sessions`, `GET …/chat/sessions/{sid}/messages`, `PUT …/chat/messages/{mid}/feedback` |
| Quizzes | `POST /courses/{id}/quizzes` (**`Idempotency-Key` required**), `GET …/quizzes/{qid}`, `POST /courses/{id}/attempts` (**`quiz_id` required**) |
| Student | `GET /courses/{id}/dashboard` (mastery + recommendations, each stored), `POST /courses/{id}/study-events` |
| Professor | `GET /courses/{id}/analytics`; question bank `…/exam-questions` (create, get, put, approve, retire, revisions, history); exams `…/exams` (create, get, patch, blueprint, fill-from-blueprint, generate-drafts, items, items/order, preview, preview-file, finalize, export, duplicate, archive, history) |
| Admin | `GET /admin/overview`, `GET /admin/jobs`, `POST /admin/jobs/{id}/retry`, `GET/POST /admin/sources`, `PUT /admin/sources/{id}/enabled`, `POST /admin/harvest-runs`, `GET /admin/usage` |

Exams and exam questions are **course-scoped**: `/courses/{course_id}/exams/{exam_id}/…`, never `/exams/{id}`.
Mutations use `If-Match` (ETag) or `Idempotency-Key` as the OpenAPI states.

## 6. Client fixes (CE-2 web, CE-3 mobile) and missing CE-3 endpoints

Found by the full-system rehearsal (both live clients have the same gaps):

| Client call today | Use instead |
| --- | --- |
| quiz generation without a key | send `Idempotency-Key` (else 400) |
| attempt without `quiz_id` | send `quiz_id` (else 422) |
| scope `class_plus_web` | hide it; offer `class_only` and `class_plus_external` (Lane B is not built) |
| `/exams/{id}`, item PATCH, regenerate, approve by id | the course-scoped exam and exam-question routes above |
| `PATCH /admin/sources/{id}`, `POST /admin/sources/{id}/run` | `PUT /admin/sources/{id}/enabled` `{"enabled": false}`, `POST /admin/harvest-runs` |
| `POST /admin/sources` `{name, domain, licence}` | **now exists** with that body; the answer is the API's `AdminSource` (snake_case: `kind`, `name`, `domain`, `licence`, `enabled`, `courses`, `documents`, `last_run`, plus `audit_event_id`), map it to the client's `Source` type |
| no join flow | add `POST /courses/join` |
| upload picker PDF only | accept `.pdf,.pptx` |
| chat history | list `…/chat/sessions`, open `…/messages`, pass `session_id` to continue, thumbs via `…/feedback` |
| recommendation status | report `recommendation_shown` / `_opened` / `_dismissed` study events with the item's `id` and `type` |

Missing and owned by CE-3: `/admin/users` (create professor/admin accounts, disable users), push review reminders,
a staging host with HTTPS that a phone can reach (mobile `EXPO_PUBLIC_API_URL` defaults to localhost), and the shared
`packages/api-client` generated from `contracts/core-api.v1.openapi.json` (still empty, so every fix is made twice).

## 7. Proposed or disabled features, and decisions the team must take

| Item | State | Decision needed |
| --- | --- | --- |
| Schema revisions 0014 (chat history, stored recommendations), 0015 (allowed sites, LLM usage) and 0016 (topic extraction, up to 5 approved queries per topic) | additive, data kept, downgrades refuse while rows exist | announce in the team channel before merging; deployments run `migrate`, `db-init`, `up -d` |
| chat/1 `history` (`CHAT_HISTORY_EXCHANGES`), index topic tags (`INDEX_SEND_TOPICS`), exam/1 (`EXAM_GENERATION_ACCEPT_PROPOSED_PROTOCOL`) | PROPOSED, off in tracked compose | CE + AI sign-off (proposals 1, 2, 4, 5) |
| usage/1 headers (`LLM_USAGE_ACCEPT_PROPOSED_HEADERS`, AI-1 `AI1_USAGE_HEADERS`) | PROPOSED, off; AI-2 signed off 2026-12-09 (issue #68: failed calls report their tokens, headers only when asked, AI-2 routes report 0 tokens) | CE-1 + AI-1 sign-off (the price per token is set: `LLM_PRICES`, Claude Haiku 5.5 list price, issue #68 point 6) |
| Lane B manual web search | not built; `used_web` is always `false` | build it (a `POST /internal/web/search` style contract, an approved free provider, cache, per-user caps, logging) or apply cut item 1 |
| topics/1 extraction (`TOPIC_EXTRACTION_ENABLED`, AI-2 `TOPICS_PROVIDER`) | accepted (decision 0004); in the shared contract with a fixture; AI-2 provider and CE adapter built, off in tracked compose | switching both on together on a stack with real class material |
| LLM | Ollama in the demo | stay local (documented deviation) or budget a hosted model |
| Retention (D9/M10) | AI learner state is deleted when the learner leaves the course (D9, revision 0017); chat history (180 days idle), stored recommendations (30 days) and study events (180 days) expire by the analytics tick (decision 0005, R5); LLM usage is kept until `LLM_USAGE_RETENTION_DAYS` is set | the LLM usage period after the semester's cost split |
| Class analytics | off | privacy review |
| Wikimedia User-Agent contact, egress restriction for worker-harvest | rehearsal used the repository URL; no egress rule on a laptop | an owner for the contact; CE-3 adds the egress rule on staging |
| External-link recommendation in the demo | the ranker did not surface one in the rehearsal | product decision, not ranker tuning |

Do not report a PROPOSED item as agreed; nothing here has a sign-off yet.

## 8. Demo checklist (capstone script, p.17)

Prepare one week ahead: the stack per §2 with all steps of §4 done, a course with three uploaded lectures indexed,
an approved harvest query with at least one indexed external page, approved bank questions, and at least five
students who answered practice quizzes in the **previous** week (analytics shows completed weeks only).

- [ ] **Admin (web)**: creates a professor account (**CE-3 API missing**; until then the SQL workaround of §2),
  adds an allowed domain (`POST /admin/sources`), watches a harvest run complete (`GET /admin/jobs`, `POST
  /admin/harvest-runs`), disables a failing source (`PUT /admin/sources/{id}/enabled`), checks AI usage
  (`GET /admin/usage`).
- [ ] **Professor (web)**: creates a course, uploads three lectures (PDF or .pptx), shares the join code, builds an
  exam from a blueprint (`fill-from-blueprint` with approved questions; AI drafts via `generate-drafts` are slow on
  Ollama, so prepare them before the demo), approves, finalizes, exports PDF/DOCX, opens class analytics.
- [ ] **Student (phone)**: joins with the code, asks a question in `class_plus_external` and gets class and external
  citations, takes a quiz, sees mastery change on the dashboard (after delivery and the next prediction), opens a
  recommendation, reads an earlier conversation and rates an answer. Review reminders need CE-3's push work.
- [ ] **Professor and admin (phone)**: the professor approves two bank questions (course-scoped routes), the admin
  checks source health (`GET /admin/sources`).

## 9. Health checks and troubleshooting

`curl --fail localhost:8000/health/ready`, `bash infra/dev/smoke.sh`, `docker compose ps`,
`docker compose exec core-api python -m app.mastery.admin probe` / `status --database studygraph`,
`GET /api/v1/admin/overview` and `/admin/jobs`.

| Symptom | Cause and fix |
| --- | --- |
| core-api restarts / unhealthy after a flag change | settings validation refused the combination (e.g. `EXAM_GENERATION_ENABLED` without the exam/1 acknowledgement): `docker compose logs core-api` |
| `/health/ready` 503 `not_ready`, workers exit with status 78 | schema not at 0016: `migrate`, `db-init`, `up -d` |
| `permission denied` for a table after an upgrade | `db-init` was not re-run |
| `chat_unavailable`, `quiz_generation_unavailable`, `ai_unavailable` | AI-1 still fixture (mock refused), token mismatch, or an incomplete real profile: `docker compose logs ai-service` |
| slow or timed-out answers on Ollama | Ollama running on the host? `AI1_LLM_TIMEOUT_SECONDS=90` and the overlay's longer quiz/exam deadlines |
| mastery not changing | probe not `compatible`, delivery flag off on one of the two workers, or a model block: [ai-mastery-integration.md "Operations"](ai-mastery-integration.md) |
| no harvest runs (`skipped=harvest_disabled` in maintenance logs) | flag off on a worker, missing `HARVEST_USER_AGENT`, source disabled, course not opted in, or no approved query |
| upload 415 / 422 `invalid_pptx` | only PDF and .pptx; re-save the deck as .pptx |
| no extracted topics (`topic_extractions.outcome = 'failed'`) | `error_code`: `ai_not_ready` (`TOPICS_PROVIDER` not real, mock, or model pin), `content_changed` / `stale_evidence` (re-indexed meanwhile; retried), `insufficient_material` (no topic in the lectures; waits for new material) |
| analytics 503 `analytics_unavailable` / empty weeks | flag off / fewer than 5 students or only the current week |
| a seeded user cannot sign in | intended (no usable password); §2 workaround or CE-3's provisioning |
| browser CORS error | add the exact origin to `CORS_ALLOWED_ORIGINS` |

## 10. What each team still has to do

- **CE-2 (web)**: the §6 fixes; chat history and feedback UI; recommendation status events; `.pptx` upload; admin
  allowed-site form mapped to `AdminSource`; usage view (optional); run against staging.
- **CE-3 (mobile, auth, infrastructure)**: the same client fixes on mobile; `/admin/users` provisioning (with real
  password hashes, honouring the seed's unusable-password marker); generate `packages/api-client`; staging VM with
  HTTPS using an untracked overlay like §2; AI database logins on staging; egress rule for worker-harvest; push
  review reminders.
- **AI-1**: sign-off of chat/1 history, index topic tags, exam/1 and usage/1 (emit with `AI1_USAGE_HEADERS=true`
  once agreed); the manual citation-accuracy check by origin; Lane B if the team builds it.
- **AI-2**: a first live run of the M10 reconciliation with CE (the replay is built, revision 0018); the two human
  ratings of harvest precision for Table 6 (harvest run with core-api's one candidate per query, sheets and a rating
  page ready in [eval/harvest](../eval/harvest/README.md); the recommendation
  evaluation is in eval/recommendations).
- **CE-1**: nothing open in this phase (topics/1 was signed off in decision 0004; the R5 retention jobs are built).
  When the team sets the LLM usage period (`LLM_USAGE_RETENTION_DAYS`) or decides
  Lane B, CE implements the agreed contract.
