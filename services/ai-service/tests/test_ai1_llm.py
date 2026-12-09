"""The local Ollama client: same interface and error codes as the Claude client, strict output checks. No network."""

import asyncio
import json

import pytest

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["grounded", "answer"],
          "properties": {"grounded": {"type": "boolean"}, "answer": {"type": "string"}}}


def _llm_module():
    import importlib

    return importlib.import_module("app.ai1.llm")


def client(replies, timeout=20.0):
    llm = _llm_module()
    c = llm.OllamaLLM("qwen3:4b-instruct", "http://127.0.0.1:11434", timeout)
    sent = []

    def post(body, timeout):
        sent.append(json.loads(body))
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    c._post = post
    return c, sent


def ok(content, **extra):
    return {"model": "qwen3:4b-instruct", "done_reason": "stop", "prompt_eval_count": 120, "eval_count": 30,
            "message": {"role": "assistant", "content": content}, **extra}


def run(c):
    return asyncio.run(c.complete_json(system="S", user="U", schema=SCHEMA, effort="low", max_tokens=8000))


def test_valid_output_is_returned_with_usage():
    c, sent = client([ok('{"00_grounded": true, "01_answer": "In the chloroplasts [1]."}')])
    done = run(c)
    assert done.data == {"grounded": True, "answer": "In the chloroplasts [1]."}
    assert (done.model, done.input_tokens, done.output_tokens) == ("qwen3:4b-instruct", 120, 30)
    body = sent[0]
    assert body["stream"] is False and body["think"] is False
    assert list(body["format"]["properties"]) == ["00_grounded", "01_answer"]
    assert body["format"]["required"] == ["00_grounded", "01_answer"] and body["format"]["additionalProperties"] is False
    system = body["messages"][0]["content"]
    assert system.startswith("S") and '"required":["00_grounded","01_answer"]' in system
    assert body["options"]["num_predict"] == 4096 and body["options"]["num_ctx"] == 8192


def test_nested_keys_keep_the_declared_order():
    # Ollama writes keys alphabetically; position prefixes make that the declared order (stem before explanation).
    schema = {"type": "object", "additionalProperties": False, "required": ["questions"], "properties": {"questions": {
        "type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["stem", "explanation"],
                                   "properties": {"stem": {"type": "string"}, "explanation": {"type": "string"}}}}}}
    llm = _llm_module()
    wire = llm.OllamaLLM._ordered(schema)
    item = wire["properties"]["00_questions"]["items"]
    assert sorted(item["properties"]) == list(item["properties"]) == ["00_stem", "01_explanation"]
    c, sent = client([ok('{"00_questions": [{"00_stem": "Plants make oxygen.", "01_explanation": "Stated."}]}')])
    done = asyncio.run(c.complete_json(system="S", user="U", schema=schema, effort="low"))
    assert done.data == {"questions": [{"stem": "Plants make oxygen.", "explanation": "Stated."}]}
    c, _ = client([ok('{"00_questions": [{"00_stem": "x", "01_explanation": "y", "02_extra": 1}]}')] * 2)
    with pytest.raises(llm.LLMError):  # an unexpected key still fails validation
        asyncio.run(c.complete_json(system="S", user="U", schema=schema, effort="low"))


@pytest.mark.parametrize("bad", ['{"grounded": "yes", "answer": "x"}', '{"answer": "x"}', "not json",
                                 '{"grounded": true, "answer": "x", "extra": 1}', "[]"])
def test_schema_violations_get_one_retry_then_fail(bad):
    llm = _llm_module()
    c, sent = client([ok(bad), ok(bad)])
    with pytest.raises(llm.LLMError) as caught:
        run(c)
    assert caught.value.code == "llm_invalid_output" and len(sent) == 2


def test_a_transient_failure_is_retried_once():
    llm = _llm_module()
    c, sent = client([llm.LLMError(503, "llm_unavailable", True), ok('{"00_grounded": false, "01_answer": ""}')])
    assert run(c).data == {"grounded": False, "answer": ""} and len(sent) == 2


def test_truncated_output_is_refused():
    llm = _llm_module()
    c, _ = client([ok('{"grounded": true, "answer": "x"}', done_reason="length")] * 2)
    with pytest.raises(llm.LLMError) as caught:
        run(c)
    assert caught.value.code == "llm_output_truncated"


def test_a_missing_model_is_not_retried():
    llm = _llm_module()
    c, sent = client([llm.LLMError(503, "llm_model_missing", False)])
    with pytest.raises(llm.LLMError) as caught:
        run(c)
    assert caught.value.code == "llm_model_missing" and len(sent) == 1


def test_no_second_attempt_without_enough_deadline_left():
    llm = _llm_module()
    c, sent = client([llm.LLMError(504, "llm_timeout", True), ok('{"grounded": true, "answer": "x"}')])
    clock = iter([0.0, 0.0, 15.0])  # start, first attempt, before the second: 15 of 20 s used
    c._clock = lambda: next(clock)
    with pytest.raises(llm.LLMError) as caught:
        run(c)
    assert caught.value.code == "llm_timeout" and len(sent) == 1


def test_provider_configuration(monkeypatch):
    from app.ai1 import config

    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE", "AI1_LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AI1_RETRIEVER_DATABASE_URL", "postgresql://r@db/x")
    monkeypatch.setenv("AI1_LLM_PROVIDER", "ollama")
    monkeypatch.delenv("AI1_OLLAMA_BASE_URL", raising=False)
    s = config.load()
    assert s.llm_model == "qwen3:4b-instruct" and s.missing("chat") == ["AI1_OLLAMA_BASE_URL"]
    monkeypatch.setenv("AI1_OLLAMA_BASE_URL", "http://host.docker.internal:11434")
    s = config.load()
    assert s.missing("chat") == [] and s.missing("quiz") == []  # no API key needed
    assert type(_llm_module().create(s)).__name__ == "OllamaLLM"
    for bad in ("ftp://h:1", "http://u:p@h:11434", "http://h:11434/api", "h:11434"):
        monkeypatch.setenv("AI1_OLLAMA_BASE_URL", bad)
        assert any("AI1_OLLAMA_BASE_URL" in p for p in config.load().missing("chat"))
    monkeypatch.delenv("AI1_OLLAMA_BASE_URL")
    monkeypatch.setenv("AI1_LLM_PROVIDER", "anthropic")
    assert config.load().missing("chat") == ["ANTHROPIC_API_KEY"]
    monkeypatch.setenv("AI1_LLM_PROVIDER", "cloud")
    assert any("AI1_LLM_PROVIDER" in p for p in config.load().missing("chat"))


def test_unusable_replies_keep_their_tokens_on_the_error():
    # usage/1 (issue #68): both attempts were billed although neither answer could be used.
    llm = _llm_module()
    c, _ = client([ok("not json"), ok('{"grounded": true, "answer": "x"}', done_reason="length")])
    with pytest.raises(llm.LLMError) as caught:
        run(c)
    (spent,) = caught.value.completions
    assert (spent.model, spent.input_tokens, spent.output_tokens) == ("qwen3:4b-instruct", 240, 60)


def test_a_retried_answer_counts_both_attempts():
    c, _ = client([ok("not json"), ok('{"00_grounded": true, "01_answer": "x"}')])
    done = run(c)
    assert (done.input_tokens, done.output_tokens) == (240, 60)


def test_no_reply_means_nothing_billed():
    llm = _llm_module()
    c, _ = client([llm.LLMError(503, "llm_unavailable", True)] * 2)
    with pytest.raises(llm.LLMError) as caught:
        run(c)
    assert caught.value.completions == ()


@pytest.mark.parametrize("stop, text, code", [("refusal", "", "llm_refused"), ("max_tokens", "{", "llm_output_truncated"),
                                             ("end_turn", "not json", "llm_invalid_output")])
def test_the_claude_client_keeps_the_tokens_of_an_unusable_answer(stop, text, code):
    from types import SimpleNamespace

    llm = _llm_module()

    class Messages:
        async def create(self, **_):
            return SimpleNamespace(stop_reason=stop, model="claude-haiku-5-5",
                                   usage=SimpleNamespace(input_tokens=900, output_tokens=50),
                                   content=[SimpleNamespace(type="text", text=text)])

    c = object.__new__(llm.LLM)
    c.model, c._anthropic = "claude-haiku-5-5", SimpleNamespace(
        RateLimitError=KeyError, APITimeoutError=KeyError, AuthenticationError=KeyError,
        PermissionDeniedError=KeyError, BadRequestError=KeyError, APIStatusError=KeyError, APIConnectionError=KeyError)
    c._client = SimpleNamespace(messages=Messages())
    with pytest.raises(llm.LLMError) as caught:
        run(c)
    (spent,) = caught.value.completions
    assert caught.value.code == code and (spent.model, spent.input_tokens, spent.output_tokens) == (
        "claude-haiku-5-5", 900, 50)
