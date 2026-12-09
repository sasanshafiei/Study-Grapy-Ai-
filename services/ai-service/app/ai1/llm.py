"""The LLM integration behind one interface, `complete_json(system, user, schema, effort, max_tokens)`.

Two providers (AI1_LLM_PROVIDER):
- anthropic (default): Claude through the official Anthropic SDK with JSON-schema structured output
  (AI1_LLM_MODEL, default claude-haiku-5-5; ANTHROPIC_API_KEY; paid).
- ollama: a local Ollama server (AI1_OLLAMA_BASE_URL, AI1_LLM_MODEL default qwen3:4b-instruct) with Ollama's
  native schema-constrained `format`; no key, no account, no cloud inference.
Both return the same Completion and raise the same LLMError codes, so the prompts, grounding checks and
validators downstream are shared. Nothing here logs prompts, passages or keys. Tests replace the client with a
scripted double; no automated test makes a network call.
"""

from __future__ import annotations

import asyncio
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass


class LLMError(Exception):
    """`completions`: what the failed request had already been billed for (a refused, truncated or unusable answer
    still used tokens), so usage/1 and the usage log can report it. Empty when no answer came back."""

    def __init__(self, status: int, code: str, retryable: bool, completions: tuple = ()) -> None:
        super().__init__(code)
        self.status, self.code, self.retryable = status, code, retryable
        self.completions = tuple(completions)


@dataclass(frozen=True)
class Completion:
    data: dict
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int


class LLM:
    def __init__(self, model: str, timeout_seconds: float) -> None:
        import anthropic

        self.model = model
        self._anthropic = anthropic
        # The SDK retries transient failures itself; keep it to one retry inside CE's deadlines.
        self._client = anthropic.AsyncAnthropic(timeout=timeout_seconds, max_retries=1)

    async def complete_json(self, *, system: str, user: str, schema: dict, effort: str,
                            max_tokens: int = 8000) -> Completion:
        anthropic = self._anthropic
        started = time.monotonic()
        try:
            response = await self._client.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
            )
        except anthropic.RateLimitError:
            raise LLMError(429, "llm_rate_limited", True) from None
        except anthropic.APITimeoutError:
            raise LLMError(504, "llm_timeout", True) from None
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
            raise LLMError(503, "llm_unauthorized", False) from None
        except anthropic.BadRequestError:
            raise LLMError(500, "llm_request_rejected", False) from None
        except anthropic.APIStatusError as exc:
            raise LLMError(503 if exc.status_code >= 500 else 500, "llm_unavailable", True) from None
        except anthropic.APIConnectionError:
            raise LLMError(503, "llm_unavailable", True) from None
        latency = int((time.monotonic() - started) * 1000)
        usage = response.usage
        billed = Completion({}, response.model, int(usage.input_tokens or 0), int(usage.output_tokens or 0), latency)
        if response.stop_reason == "refusal":
            raise LLMError(422, "llm_refused", False, (billed,))
        if response.stop_reason == "max_tokens":
            raise LLMError(500, "llm_output_truncated", True, (billed,))
        text = next((b.text for b in response.content if b.type == "text"), None)
        try:
            data = json.loads(text) if text is not None else None
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise LLMError(500, "llm_invalid_output", True, (billed,))
        return Completion(data, billed.model, billed.input_tokens, billed.output_tokens, latency)


class OllamaLLM:
    """A local Ollama server (/api/chat, stream off, `format` = the JSON schema, thinking off).

    Bounded like the Claude client: one deadline (AI1_LLM_TIMEOUT_SECONDS) covers at most two attempts; a second
    attempt runs only after a transient failure (connection, 5xx, invalid or schema-violating JSON, truncation)
    and only if enough of the deadline is left. The parsed object must validate against the schema
    (jsonschema), then the callers apply their own grounding and CE-mirroring checks.

    Ollama emits object keys in alphabetical order, not in the schema's order (observed with 0.40: a true/false
    item came out as evidence, explanation, ..., stem, and the model kept explaining inside the stem until the
    token limit). Property names are therefore sent with a position prefix ("01_stem") and the prefix is removed
    before validation, so the model writes fields in the declared order, as hosted structured outputs do.
    """

    ATTEMPTS = 2
    MAX_OUTPUT_TOKENS = 4096  # bounds local generation time; the prompts ask for far less
    CONTEXT_TOKENS = 8192  # constant: changing num_ctx per request would reload the model

    def __init__(self, model: str, base_url: str, timeout_seconds: float) -> None:
        self.model = model
        self._url = base_url.rstrip("/") + "/api/chat"
        self._timeout = timeout_seconds
        self._clock = time.monotonic

    @classmethod
    def _ordered(cls, schema):
        if not isinstance(schema, dict):
            return schema
        out = {k: cls._ordered(v) for k, v in schema.items() if k not in ("properties", "required")}
        if isinstance(schema.get("properties"), dict):
            names = {name: f"{i:02d}_{name}" for i, name in enumerate(schema["properties"])}
            out["properties"] = {names[n]: cls._ordered(v) for n, v in schema["properties"].items()}
            if "required" in schema:
                out["required"] = [names[n] for n in schema["required"]]
        return out

    @classmethod
    def _unordered(cls, value):
        # Every schema here is closed (additionalProperties false): an unexpected key still fails validation.
        if isinstance(value, dict):
            return {(k[3:] if len(k) > 3 and k[:2].isdigit() and k[2] == "_" else k): cls._unordered(v)
                    for k, v in value.items()}
        if isinstance(value, list):
            return [cls._unordered(v) for v in value]
        return value

    @staticmethod
    def _schema_note(schema: dict) -> str:
        # Ollama's docs: also describe the format in the prompt. Without it this model fills the constrained
        # strings with stray text (observed with qwen3:4b-instruct); with it the output is clean.
        return ("\n\nRespond with one JSON object only, matching this JSON Schema exactly "
                "(no other keys, no text outside the object):\n" + json.dumps(schema, separators=(",", ":")))

    def _post(self, body: bytes, timeout: float) -> dict:
        request = urllib.request.Request(self._url, data=body, method="POST",
                                         headers={"Content-Type": "application/json", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read(8 * 1024 * 1024))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise LLMError(503, "llm_model_missing", False) from None
            raise LLMError(503 if exc.code >= 500 else 500, "llm_unavailable" if exc.code >= 500
                           else "llm_request_rejected", exc.code >= 500) from None
        except TimeoutError:
            raise LLMError(504, "llm_timeout", True) from None
        except (urllib.error.URLError, ConnectionError, OSError) as exc:
            if isinstance(getattr(exc, "reason", None), TimeoutError):
                raise LLMError(504, "llm_timeout", True) from None
            raise LLMError(503, "llm_unavailable", True) from None
        except ValueError:
            raise LLMError(500, "llm_invalid_output", True) from None

    def _parse(self, reply: dict, validator) -> dict:
        if reply.get("done_reason") == "length":
            raise LLMError(500, "llm_output_truncated", True)
        text = (reply.get("message") or {}).get("content")
        try:
            data = self._unordered(json.loads(text)) if isinstance(text, str) else None
        except ValueError:
            data = None
        if not isinstance(data, dict) or next(validator.iter_errors(data), None) is not None:
            raise LLMError(500, "llm_invalid_output", True)
        return data

    async def complete_json(self, *, system: str, user: str, schema: dict, effort: str,
                            max_tokens: int = 8000) -> Completion:
        from jsonschema import Draft202012Validator

        validator = Draft202012Validator(schema)
        wire = self._ordered(schema)
        body = json.dumps({
            "model": self.model, "stream": False, "think": False, "format": wire, "keep_alive": "30m",
            "messages": [{"role": "system", "content": system + self._schema_note(wire)},
                         {"role": "user", "content": user}],
            "options": {"temperature": 0.2, "num_ctx": self.CONTEXT_TOKENS,
                        "num_predict": min(max_tokens, self.MAX_OUTPUT_TOKENS)},
        }).encode()
        started = self._clock()
        last: LLMError | None = None
        spent_in = spent_out = 0  # tokens of attempts whose reply was unusable: part of this request's usage
        for _ in range(self.ATTEMPTS):
            remaining = self._timeout - (self._clock() - started)
            if last is not None and remaining < self._timeout / 3:
                break  # not enough of the deadline left for a useful second attempt
            reply = None
            try:
                reply = await asyncio.to_thread(self._post, body, max(remaining, 1.0))
                data = self._parse(reply, validator)
            except LLMError as exc:
                if reply is not None:
                    spent_in += int(reply.get("prompt_eval_count") or 0)
                    spent_out += int(reply.get("eval_count") or 0)
                if spent_in or spent_out:
                    exc.completions = (Completion({}, str((reply or {}).get("model") or self.model), spent_in,
                                                  spent_out, int((self._clock() - started) * 1000)),)
                if not exc.retryable:
                    raise
                last = exc
                continue
            return Completion(data, str(reply.get("model") or self.model),
                              spent_in + int(reply.get("prompt_eval_count") or 0),
                              spent_out + int(reply.get("eval_count") or 0), int((self._clock() - started) * 1000))
        raise last or LLMError(504, "llm_timeout", True)


def create(settings):
    """The configured client (settings: app.ai1.config.Settings)."""
    if settings.llm_provider == "ollama":
        return OllamaLLM(settings.llm_model, settings.ollama_base_url, settings.llm_timeout_seconds)
    return LLM(settings.llm_model, settings.llm_timeout_seconds)
