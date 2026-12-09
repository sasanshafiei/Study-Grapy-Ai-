# LLM usage (revision 0015; `topics` feature since 0016)

core-api records one `llm_usage` row for every generative call it makes to the AI service, and admins read a
summary at `GET /api/v1/admin/usage`. Code: `services/core-api/app/usage.py` (recorder and header parsing), the
shared client `app/chat/client.py` (`_exchange`), `app/admin/observability.py` (`usage`).

## What is recorded

| Column | Source |
| --- | --- |
| `feature` | `chat` (`/ai/v1/chat/answer`), `quiz` (`/ai/v1/quiz/generate`), `exam` (`/ai/v1/exam/generate`), `recommendations` (`/ai/v1/recommendations/rank`), `topics` (`/ai/v1/topics/extract`, recorded by worker-index) |
| `course_id` | the course of the request (rows are deleted with the course) |
| `outcome`, `http_status` | `ok` (2xx), `error` (any other status, or a transport/framing failure without one), `timeout` (deadline or socket timeout) |
| `latency_ms` | measured by core-api around the whole call |
| `model`, `prompt_version`, `input_tokens`, `output_tokens`, `reported_latency_ms` | only from the PROPOSED usage/1 response headers, only while `LLM_USAGE_ACCEPT_PROPOSED_HEADERS=true`; on successful **and** failed calls (a provider that fails after its LLM calls still reports the tokens it used) |

Not recorded: capability probes, embedding/index calls, mastery delivery, the user, the question, the answer,
the prompt, or any credential. A cancelled call (the client went away) is not recorded. A failed insert is
logged as `llm_usage_not_recorded` (class and SQLSTATE only) and never changes the call's result.

## Settings

| Variable | Default | Effect |
| --- | --- | --- |
| `LLM_USAGE_ENABLED` | `true` | Record calls. Needs `scripts/db_privileges.sql` re-run after the 0015 upgrade (runtime role: row access to `llm_usage`). |
| `LLM_PRICES` | `claude-haiku-5-5=0.10/0.50` | USD per million input/output tokens per reported model, `model=in/out,...` (issue #68 point 6). A model not listed has no price. |
| `LLM_USAGE_ACCEPT_PROPOSED_HEADERS` | `false` | Ask for and store usage/1 values: the request carries `X-StudyGraph-Usage-Profile: studygraph.usage/1`. AI-1 answers when `AI1_USAGE_HEADERS=true`; AI-2's ranker and topic extractor always answer. |

usage/1 is a proposal ([ai-provider-handoff.md, "Proposed usage metadata"](ai-provider-handoff.md#proposed-usage-metadata)),
not agreed: keep `LLM_USAGE_ACCEPT_PROPOSED_HEADERS` off on shared stacks until CE-1, AI-1 and AI-2 sign off.
CE takes the six headers `X-StudyGraph-Usage-Profile`, `-Model`, `-Prompt-Version`, `-Latency-Ms`,
`-Input-Tokens`, `-Output-Tokens` only when each appears exactly once, the profile is `studygraph.usage/1`,
model and prompt match `[A-Za-z0-9][A-Za-z0-9._:/+-]{0,99}` and the numbers are plain unsigned integers below
10^9; otherwise none of them is stored. `unknown` in any of them means "not reported": none of the six is
stored for that call. `X-StudyGraph-Execution-Id` is not stored, so CE does not deduplicate by it (CE never retries
a generative call). Headers CE did not ask for are ignored. AI-2's ranker and topic extractor make no LLM call: when
asked they report their model (`studygraph-rank`, `studygraph-topics`), the model version as prompt version, `0` tokens
(a measured zero) and their own latency, so the admin view shows them as reported, not unreported. AI-1 reports on
failures too: a quiz, exam or chat that fails after LLM calls (`generation_failed`, an LLM error part-way, a refused,
truncated or unusable answer) carries the tokens those calls used on its error response, and the ai-service log line
`ai1 <profile> request_id=... failed=<code> ... input_tokens=... output_tokens=...` records them whether or not the
headers are on.

## Admin summary

`GET /api/v1/admin/usage?days=7` (1 to 90; admin only; `Cache-Control: no-store`):

```json
{
  "days": 7, "since": "2026-11-28T18:00:00+00:00", "recording": true, "headers_accepted": false,
  "features": [{"feature": "chat", "calls": 42, "ok": 40, "errors": 1, "timeouts": 1,
                "latency_ms": {"avg": 2300, "p95": 5100, "max": 9800},
                "reported_calls": 0, "input_tokens": 0, "output_tokens": 0}],
  "models": []
}
```

`models` lists the top 50 (feature, model, prompt version) groups of calls with usage/1 values.

### Cost (issue #68 point 6)

The cost of a call is its reported tokens times the price of its reported model in `LLM_PRICES` (USD per million
input and output tokens). The default is the list price of Claude Haiku 5.5 (`claude-haiku-5-5`, AI-1's default
hosted model) on 2026-12-09: **$0.10 input / $0.50 output per million tokens**, which holds for prompts of at most
100K tokens. AI-1's chat and generation prompts are far below that; Anthropic's price for longer prompts is $0.50 /
$2.50. Set `LLM_PRICES` when the model or its price changes, for example
`LLM_PRICES=claude-haiku-5-5=0.10/0.50,qwen3:4b-instruct=0/0`.

A model without a price (the local Ollama models by default) is never counted as free: its calls are listed as
unpriced and left out of the totals. Failed calls that reported tokens are priced like successful ones, because
the provider was paid for them. Prices are applied when the view is read, so changing `LLM_PRICES` re-prices the
stored period; nothing about cost is stored.

The response adds `cost_usd` and `unpriced_calls` to each feature, `cost_usd` (null when unpriced) to each model
row, and a `cost` object:

```json
"cost": {"currency": "USD",
         "prices": [{"model": "claude-haiku-5-5", "input_per_mtok": "0.10", "output_per_mtok": "0.50"}],
         "total_usd": "0.004215", "unpriced_calls": 0, "unpriced_models": []}
```

Amounts are decimal strings to the millionth of a dollar. For the semester's split, read
`/api/v1/admin/usage?days=90` (or less) and take `cost_usd` per feature: chat, quiz and exam are AI-1;
recommendations and topics are AI-2 and report 0 tokens.

## Retention

Rows are kept until their course is deleted, or until they are `LLM_USAGE_RETENTION_DAYS` old once that is set
(decision 0005, R5: after the semester's cost split, 90 days; the default 0 keeps them). The analytics maintenance
tick deletes them in bounded batches (`app/retention_expiry.py`). The downgrade of revision 0015 refuses
while rows exist.
