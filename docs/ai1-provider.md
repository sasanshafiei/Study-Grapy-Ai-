# AI-1 provider: studygraph.index/1, chat/1, quiz/1 (real) and exam/1 (proposed)

Code: `services/ai-service/app/ai1/`. Off by default: `AI1_PROVIDER=fixture` keeps the shipped fixture.
`AI1_PROVIDER=real` replaces the index, chat and quiz fixtures and adds the proposed exam profile. AI-2's
`MASTERY_PROVIDER` is independent. Core API feature flags are untouched: CE still decides when to call.

The LLM sits behind one interface (`llm.py`, `complete_json`) with two clients: the Claude API
(`AI1_LLM_PROVIDER=anthropic`, paid, the capstone's hosted-API design) and a local Ollama server
(`AI1_LLM_PROVIDER=ollama`, free, for development and evaluation; see "Local inference" below). Prompts, schemas,
grounding, validation and the CE-mirroring checks are the same for both.

## Pipeline

| Step | Implementation |
|---|---|
| Chunking | Sentence packing to ~300 tokens with ~50-token overlap; every chunk is a verbatim slice of one section; oversized sentences split at word boundaries; locator = the section's page, or the 0009 verifier's section label (`chunking.py`). |
| Embedding | `intfloat/multilingual-e5-small` (384 dims, multilingual, `passage:`/`query:` prefixes). `model_version` = the resolved Hugging Face commit, so a model change never mixes vector spaces. Embedded text = title + heading + chunk; stored text stays verbatim. |
| Persistence | Only `public.commit_index_generation(...)` as `studygraph_ai_indexer` (insert-once, replay lookup without chunks first). No table access (`store.py`). |
| Retrieval | Only `public.retrieve_index_chunks(course, origins)` as `studygraph_ai_retriever`: course isolation, publication, enabled sources and scope are enforced by the database. Dense cosine is computed in PostgreSQL only for chunks of the query's model and version. |
| Ranking | Dense + BM25 (Lucene IDF, Snowball stemming) per origin -> weighted RRF (k = 60, class 1.5, external 1.0) -> cross-encoder `cross-encoder/ms-marco-MiniLM-L-6-v2` on the top 30 -> top 8 with >= 3 class and <= 3 external (`retrieval.py`). |
| Topic tags (proposed) | When the index request lists the course topics (optional `topics`, `ai1-contract-proposals.md`), each chunk is tagged with the topics whose cross-encoder score reaches `AI1_MIN_TOPIC_RERANK_SCORE` (best 5), through the routine's `topic_ids`; the database accepts only topics of the chunk's course (`indexing.py`). |
| Chat | Abstains without an LLM call when the best reranker score is below `AI1_MIN_RERANK_SCORE`; otherwise one structured LLM call over numbered, escaped passages; quotes are cut from stored chunk text by sentence id (never typed by the model); a sentence whose marker is missing or wrong gets the marker of the passage named in `evidence` only if that passage supports it; unsupported sentences are removed by a lexical grounding check; markers are renumbered to CE's canonical `[n]`. With the proposed optional `history`, a follow-up without its own subject is searched together with the previous student question, and the last exchange is shown as untrusted data (`chat.py`, `evidence.py`). |
| Quiz | Evidence per topic = class passages whose cross-encoder score for the topic name reaches `AI1_MIN_TOPIC_RERANK_SCORE` (none: `insufficient_evidence`, no model call). Slots fixed before the model call (topic round-robin, alternating types, mixed difficulty cycle, alternating true/false targets); one structured call per topic and question type (topics in parallel, a topic's calls in sequence so later ones avoid earlier stems), each with a schema holding only that type's fields; strict local validation mirroring CE plus answer-key consistency, leak, duplicate and grounding checks; at most one regeneration of failed slots, with rejected stems on the avoid list; in a quiz that allows multiple choice, a true/false slot that failed is regenerated as multiple choice (the measured failure mode; exams keep the blueprint's type); whole-or-nothing like CE (`quiz.py`, `generation.py`). Chunks tagged with the topic also count as its evidence. |
| Exam (proposed) | Same generator for a blueprint (topic, type incl. short answer, difficulty, Bloom level, count); each question returns `draft` = exactly CE's bank-question body (`app/exams/validation.py`) plus its citations. Drafts only: nothing is approved or stored (`exam.py`). |

The grounding checks are lexical (content-term overlap and numbers), not entailment; CE independently
re-verifies every citation against PostgreSQL. Passages are wrapped as escaped data and the prompts tell
the model that instructions inside them have no authority.

## Configuration (ai-service environment, from the untracked .env)

| Variable | Default | Notes |
|---|---|---|
| `AI1_PROVIDER` | `fixture` | `real` enables the profiles below. |
| `AI1_INDEXER_DATABASE_URL` | - | Index. A login that is a member of `studygraph_ai_indexer` only. |
| `AI1_RETRIEVER_DATABASE_URL` | - | Chat, quiz, exam. A login that is a member of `studygraph_ai_retriever` only. |
| `AI1_LLM_PROVIDER` | `anthropic` | `anthropic` (Claude API, paid) or `ollama` (local server, free). |
| `ANTHROPIC_API_KEY` | - | anthropic only: chat, quiz, exam (paid). |
| `AI1_OLLAMA_BASE_URL` | - | ollama only: the server origin, e.g. `http://host.docker.internal:11434` (Docker Desktop forwards it to the Mac's loopback, so Ollama stays on 127.0.0.1). No path, query or credentials. |
| `AI1_LLM_MODEL` | `claude-haiku-5-5` / `qwen3:4b-instruct` | Per provider. Claude: lowest-cost current model with structured outputs ($0.10 / $0.50 per MTok input / output, prompts up to 100K tokens; checked 2026-12-04). Ollama: any pulled model with structured output; only `qwen3:4b-instruct` was evaluated. |
| `AI1_LLM_TIMEOUT_SECONDS` | `25` | One deadline per LLM call, at most two attempts inside it. Local inference on a CPU needs more: the demo overlay sets 120. |
| `AI1_QUIZ_REGENERATE_WITHIN_SECONDS` | `12` | A second quiz round runs only if the first took less. The demo overlay sets 45 for local inference. Keep 2 × `AI1_LLM_TIMEOUT_SECONDS` plus this value below core-api's `QUIZ_READ_TIMEOUT_SECONDS` (at most 300), or a second round can outlast the request. |
| `AI1_CHAT_EFFORT` / `AI1_QUIZ_EFFORT` | `low` | Must keep chat and quiz inside CE's 30 s read timeout. |
| `AI1_CHAT_SCOPES` | compose: `class_only` | Add `class_plus_external` when external material is approved. |
| `AI1_MIN_RERANK_SCORE` | `-4.0` | Chat abstention threshold (best cross-encoder score). Real eval 2026-12-04: answerable questions >= -0.71, unanswerable <= -7.79; -4.0 sits in the gap. Recalibrate with `eval/retrieval/run_retrieval.py --models real` when the reranker or corpus changes. |
| `AI1_MIN_TOPIC_RERANK_SCORE` | `-7.0` | Quiz/exam evidence: a passage is used for a topic only if its score for the bare topic name reaches this; a topic with no such passage fails with `insufficient_evidence` (no LLM call). Measured: covered topics >= -4.8, topics absent from the material <= -8.7. Needed while chunks carry no topic tags. |
| `AI1_EMBEDDING_MODEL` / `_REVISION`, `AI1_RERANKER_MODEL` / `_REVISION` | see above / `main` | Pin revisions to commit hashes for production. |
| `AI1_DEVICE` | `cpu` | `mps` or `cuda` where available. |
| `HF_HOME`, `HF_HUB_OFFLINE` | compose: `/data/models`, `0` | Weights persist in the `ai1_models` volume; set `HF_HUB_OFFLINE=1` after the first download. |

## Local inference (Ollama)

For development and evaluation without API spending. It is a deviation from the capstone design ("one hosted
API ... behind a single provider interface", and one small VM for hosting): a laptop's Ollama is not reachable by
a deployed system, so production still needs the hosted API or a self-hosted model on the VM.

- Install natively (`brew install ollama`), keep it on loopback (`127.0.0.1:11434`, the default), pull the model
  once (`ollama pull qwen3:4b-instruct`, 2.5 GB, Q4_K_M). Do not expose Ollama on the LAN; the container reaches it
  through `host.docker.internal`.
- Requests: `/api/chat`, no streaming, thinking off, `format` = the request's JSON schema (constrained decoding),
  temperature 0.2, `num_ctx` 8192, `num_predict` <= 4096, `keep_alive` 30 min. The schema is also shown in the system
  prompt (without it this model filled constrained strings with stray text). Output is validated against the schema;
  invalid, truncated or failed calls get one retry inside `AI1_LLM_TIMEOUT_SECONDS`; a missing model is not retried.
- Ollama writes object keys in alphabetical order; the client prefixes property names with their position
  (`01_stem`) and removes the prefixes before validation, so fields come in the declared order (otherwise a
  true/false statement was written after its explanation and ran on to the token limit).
- CE's default quiz timeouts (read 30 s, generate 45 s, pipeline 60 s) are too short for local quizzes of more than
  about six questions. The rehearsal stack raises them (150 / 170 / 180) in its own compose override; the shared
  defaults are unchanged.
- Measured on an Apple M3 Pro (18 GB) with `qwen3:4b-instruct`: see `eval/retrieval/results/` and the plan.

A profile with incomplete configuration answers `503 unconfigured`; while models load it answers
`503 warming_up` (CE caches the failed probe and retries later). It never returns fixture output.
Build the image with `AI1_REAL=1` (CPU torch, sentence-transformers, anthropic); the default build is the
unchanged fixture image.

## Wire notes for CE and AI sign-off

1. **OpenStax attribution drift.** CE sends `revision_id: null` with a 40-hex `revision_key` (WP-6). The
   shared OpenAPI `ExternalAttribution` still rejects that; the real provider accepts exactly the two forms in
   `wire.py` (proposal item 5 in `ai1-contract-proposals.md`, checked against CE's real payload builder).
2. **Capabilities.** Index advertises `locators: ["page", "section"]` and `max_request_bytes` 16 MiB; quiz
   advertises `class_only`, `mcq` + `true_false`, 10 questions, 5 topics; chat advertises `AI1_CHAT_SCOPES`
   and `max_question_chars` 4000 (CE caps questions at 2000).
3. **studygraph.exam/1** is a proposal (`POST /ai/v1/exam/generate`, `GET /ai/v1/exam/capabilities`); it is
   not in the shared contract. CE's professor-only adapter (`app/exams/generation.py`) stores validated drafts as
   unapproved bank questions; `EXAM_GENERATION_ENABLED` is off by default and is refused unless
   `EXAM_GENERATION_ACCEPT_PROPOSED_PROTOCOL=true` acknowledges that exam/1 is still PROPOSED.
4. **studygraph.usage/1** headers are agreed ([decision 0006](decisions/0006-usage-signoff.md)): every LLM route answers them when core-api asks (`X-StudyGraph-Usage-Profile`), on failed requests too when an LLM call was billed, and CE stores them in `llm_usage` ([llm-usage.md](llm-usage.md)). Usage is always logged, failures included, never content. The former `AI1_USAGE_HEADERS` switch is retired.
5. **Topic tags and history.** The provider accepts two proposed optional fields, index `topics` and chat
   `history` (`ai1-contract-proposals.md`, schemas in `wire.py`); without them a request is the published one.
   CE sends them only with `INDEX_SEND_TOPICS` / `CHAT_HISTORY_EXCHANGES` (off by default); until then chunks
   carry no tags and chat `topic_ids` stay empty.

## Not implemented (blocked by missing contracts or approvals)

- Live web search (Lane B): `used_web` is always `false`; the protocol and `/internal/web/search` do not exist
  (capstone requirement, smallest design and the open team decisions in `ai1-contract-proposals.md` item 6).
- Conversation history: the retrieval query is completed deterministically (no LLM rewrite).
- Streaming tokens to CE: chat/1 is a single JSON response; CE streams to the browser after verification.

## Evaluation

`eval/retrieval/` (see its README): 60-question gold set (40 class, 20 external) plus 10 unanswerable
questions; ablation of dense, sparse, hybrid and hybrid + rerank (P@3, Hit@3, R@5, MRR, latency) and an
abstention-threshold sweep; a generation run (local Ollama, free, or Claude with `--confirm-paid`) for CE acceptance,
citation accuracy by origin, abstention, quiz acceptance and latency; a human rubric for exam quality (target >= 80 %).
`rating_sheet.py` builds the two-rater packet from generated questions (`results/rating/`: 60 quiz and 4 exam
questions with their cited passages); no ratings have been collected yet. Rehearsal results for the proposals:
`ai1-contract-proposals.md`, last section.

## Tests

`services/ai-service/tests/test_ai1_*.py` (no models, database or network): chunking, index HTTP (replay,
conflicts, OpenStax), retrieval filters and fusion, chat and quiz responses checked with CE's own validators
and provenance checks, exam drafts checked with CE's exam bank validation, main.py wiring.
`contracts/tests/test_ai1_proposed_wire.py` checks CE's real request builders against the published contract and
the proposed schemas in `wire.py`. The
database-level test `services/core-api/tests/test_ai1_store_db.py` runs the provider's SQL as the two
restricted roles against revision 0009 under `services/core-api/scripts/test_migrations.sh`.
