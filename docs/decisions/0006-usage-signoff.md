# 0006 — LLM usage metadata sign-off: studygraph.usage/1 (issue #68)

Status: **accepted**, 2026-12-09. Proposed by AI-2 in issue #68. AI-1 (jackychan935) confirmed to the team on
2026-12-09 that the issue's points are fixed. CE-1 (emirbakac) delegated CE's approval of this work to AI-2, which
counts as the CE member's approval (`CONTRIBUTING.md`: one CE and one AI member), as in decisions 0004 and 0005.

Date: 2026-12-09

## Context

usage/1 lets the ai-service report each generative call's model, prompt version, latency and tokens in response
headers, so core-api can store them in `llm_usage` and split the Claude cost per feature. Both sides were built
behind two PROPOSED switches, both off: `LLM_USAGE_ACCEPT_PROPOSED_HEADERS` (CE asks and stores) and
`AI1_USAGE_HEADERS` (AI-1 answers). AI-2's review (issue #68) found the written proposal behind the code. The
fixes are merged:

- pull request #71 (CE): failed calls keep their reported tokens, one rule for `unknown`, no model-version header;
- pull request #82 (AI-1 and AI-2): failed calls report the tokens their LLM calls used, headers only when asked,
  AI-2's ranker and topic extractor answer with 0 tokens;
- pull request #84 (CE): the reported tokens are priced for the cost split (point 6).

## Decision

**U1 — The exchange is the one both sides implement**, as written in
[ai-provider-handoff.md, "Usage metadata"](../ai-provider-handoff.md#usage-metadata):

- core-api asks with exactly one `X-StudyGraph-Usage-Profile: studygraph.usage/1`; a provider answers only when
  asked, with `X-StudyGraph-Execution-Id`, `-Model`, `-Prompt-Version`, `-Latency-Ms`, `-Input-Tokens` and
  `-Output-Tokens`, each exactly once;
- failed executions report the tokens their LLM calls used, on the error response; a failure before any LLM
  call reports nothing;
- `unknown` in any field means "not reported", and CE stores none of the values; numbers are below 10^9;
- tokens are summed over the execution's LLM calls; a provider without an LLM reports a measured `0`;
- no model-version header: the model string identifies the version.

**U2 — On by default.** core-api asks on every call it records (`LLM_USAGE_ENABLED`, on by default), and every
AI-1 and AI-2 route that core-api records answers whenever asked. Both PROPOSED switches are retired; a leftover
value is ignored. The ai-service log line with model and tokens stays, whether or not core-api asked.

**U3 — Cost.** The admin usage view prices the stored tokens with `LLM_PRICES`, USD per million input and output
tokens per model. The default is the list price of Claude Haiku 5.5 (`claude-haiku-5-5`), AI-1's default hosted
model, for prompts of at most 100K tokens. A deployment that runs another model sets `LLM_PRICES`; a model that
is not listed has no price (its cost is null, never 0).

**U4 — Not part of this decision.**

- CE does not store the execution id and does not deduplicate by it; CE never retries a generative call. A
  retrying caller needs a new decision first.
- One model serves an execution. A fallback model needs a multi-model attribution rule first.
- The `llm_usage` retention period is set by decision 0005 (R5) once the semester's cost split is done.

## Consequences

- Model, prompt version and token counts are stored for chat, quiz, exam, recommendations and topics, and the
  admin usage view shows the cost per feature and model. `headers_accepted` in that view now follows recording.
- Issue #68 is closed by the pull request that records this decision.
