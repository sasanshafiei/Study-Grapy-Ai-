import json
import re
import time
from dataclasses import dataclass

import anthropic

from .config import settings

_client: anthropic.Anthropic | None = None


def get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic()
    return _client


@dataclass
class LLMResult:
    text: str
    input_tokens: int
    output_tokens: int
    latency_ms: int


def complete(system: str, user: str, max_tokens: int = 1500) -> LLMResult:
    t0 = time.time()
    r = get_client().messages.create(
        model=settings.llm_model,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
    )
    return LLMResult(
        r.content[0].text,
        r.usage.input_tokens,
        r.usage.output_tokens,
        int((time.time() - t0) * 1000),
    )


def parse_json(text: str):
    cleaned = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    return json.loads(cleaned)
