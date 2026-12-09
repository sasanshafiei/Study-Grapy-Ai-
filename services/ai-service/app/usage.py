"""The PROPOSED studygraph.usage/1 response headers (docs/ai-provider-handoff.md "Proposed usage metadata").

Shared by AI-1's LLM routes and AI-2's ranker and topic extractor. A provider answers only when the request asked
with exactly one `X-StudyGraph-Usage-Profile: studygraph.usage/1` (core-api asks only while
LLM_USAGE_ACCEPT_PROPOSED_HEADERS is on). Values: the model string (it identifies the version), the prompt
version, the provider's own latency and the input/output tokens summed over the execution's LLM calls. A provider
without an LLM reports `0` tokens, a measured zero. The execution id is the request_id core-api sent. Nothing here
carries a user, course, question or prompt.
"""

from __future__ import annotations

PROFILE = "studygraph.usage/1"
REQUEST_HEADER = "X-StudyGraph-Usage-Profile"


def requested(request) -> bool:
    """True when the caller asked for usage/1 exactly once (a repeated or other value is not a request)."""
    return request.headers.getlist(REQUEST_HEADER) == [PROFILE]


def headers(execution_id: str, model: str, prompt_version: str, latency_ms: int, input_tokens: int,
            output_tokens: int) -> dict[str, str]:
    return {REQUEST_HEADER: PROFILE, "X-StudyGraph-Execution-Id": execution_id,
            "X-StudyGraph-Model": model, "X-StudyGraph-Prompt-Version": prompt_version,
            "X-StudyGraph-Latency-Ms": str(int(latency_ms)), "X-StudyGraph-Input-Tokens": str(int(input_tokens)),
            "X-StudyGraph-Output-Tokens": str(int(output_tokens))}
