"""Real AI-1 routes: studygraph.index/1, chat/1, quiz/1 and the proposed exam/1. Enabled with AI1_PROVIDER=real.

Transport rules (bearer token, protocol header, strict JSON, byte limit) are the shared ones from app/main.py,
injected by `register` exactly as for AI-2's mastery provider. Every success says mock=false; every failure is
the contract's error envelope. A profile whose configuration is incomplete, or whose models are still loading,
answers 503 and never falls back to fixture output. Blocking work (models, PostgreSQL) runs in a thread pool.

Usage metadata (model, prompt version, latency, tokens) is logged for every LLM-backed request, failures
included: a request that fails after LLM calls (generation_failed, an LLM error part-way through) logs the tokens
those calls used. When AI1_USAGE_HEADERS=1 and the request asked for it (X-StudyGraph-Usage-Profile), the same
values are also returned as the PROPOSED studygraph.usage/1 response headers, on the error response too. Logs
never contain questions, passages, answers or credentials.
"""

from __future__ import annotations

import logging
import time

from fastapi import Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from jsonschema import Draft202012Validator, FormatChecker

from .. import usage
from . import chat, config, exam, generation, indexing, quiz
from .chunking import CHUNKER_VERSION
from . import llm as llm_clients
from .llm import LLMError
from .models import ModelHub, ModelUnavailable
from .retrieval import Retriever
from .store import ChunkReader, IndexWriter, StoreError

log = logging.getLogger("ai1")

PROTOCOLS = {"index": indexing.PROTOCOL, "chat": "studygraph.chat/1", "quiz": quiz.PROTOCOL, "exam": exam.PROTOCOL}
QUIZ_CAPS = {"scopes": ["class_only"], "question_types": ["mcq", "true_false"], "max_questions": 10, "max_topics": 5}


def failure(status: int, code: str, message: str, retryable: bool, headers: dict | None = None) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message, "retryable": retryable}}, status_code=status,
                        headers=headers)


class Runtime:
    """What the routes need; tests pass fakes for the writer, reader, hub and LLM."""

    def __init__(self, settings: config.Settings, *, hub=None, writer=None, reader=None, llm=None) -> None:
        self.settings = settings
        self.hub = hub or ModelHub()
        self.writer = writer if writer is not None else (IndexWriter(settings.indexer_dsn) if settings.indexer_dsn else None)
        self.reader = reader if reader is not None else (ChunkReader(settings.retriever_dsn) if settings.retriever_dsn else None)
        self._llm = llm
        self.retriever = Retriever(self.reader, self.hub, settings.text_language) if self.reader is not None else None

    @property
    def llm(self):
        if self._llm is None:
            self._llm = llm_clients.create(self.settings)
        return self._llm

    def unavailable(self, profile: str, needs_models: bool = True) -> JSONResponse | None:
        missing = self.settings.missing(profile)
        if missing:
            log.warning("ai1 %s unconfigured: %s", profile, ", ".join(missing))
            return failure(503, "unconfigured", "The real provider is not configured for this profile.", True)
        if needs_models:
            try:
                self.hub.get()
            except ModelUnavailable as exc:
                return failure(503, exc.code, "Retrieval models are not ready.", True)
        return None

    def generation_version(self, prompt_version: str) -> str:
        embedder, _ = self.hub.get()
        return f"{prompt_version};{CHUNKER_VERSION};{embedder.version[:12]}"[:100]


def usage_headers(settings, request, profile: str, request_id: str, prompt: str, completions, started: float, *,
                  failed: str | None = None) -> dict:
    """Log the usage of one request and return the usage/1 headers when they are on and were asked for.

    Tokens are summed over all LLM calls; the model is the first call's (one model serves a deployment). A failed
    request (`failed` = its error code) is logged with what it used; it gets headers only when an LLM call was
    billed, because a failure before any LLM call has nothing to report."""
    tokens_in = sum(c.input_tokens for c in completions)
    tokens_out = sum(c.output_tokens for c in completions)
    latency = int((time.monotonic() - started) * 1000)
    model = completions[0].model if completions else settings.llm_model
    outcome = f" failed={failed}" if failed else ""
    log.info("ai1 %s request_id=%s%s model=%s prompt=%s calls=%d input_tokens=%d output_tokens=%d latency_ms=%d",
             profile, request_id, outcome, model, prompt, len(completions), tokens_in, tokens_out, latency)
    if not settings.usage_headers or not usage.requested(request) or (failed and not completions):
        return {}
    return usage.headers(request_id, model, prompt, latency, tokens_in, tokens_out)


def _llm_failure(settings, request, profile: str, request_id: str, prompt: str, exc: LLMError,
                 started: float) -> JSONResponse:
    spent = usage_headers(settings, request, profile, request_id, prompt, exc.completions, started, failed=exc.code)
    return failure(exc.status, exc.code, "The language model request did not complete.", exc.retryable, spent)


def register(app, spec, make_validator, authorize, read_payload, wire_error, *, byte_limit: int,
             runtime: Runtime | None = None) -> list[str]:
    """Add the real routes; returns the profiles served for real (for /health)."""
    rt = runtime or Runtime(config.load())
    s = rt.settings
    if runtime is None and any(not s.missing(p) for p in ("index", "chat", "quiz")):
        rt.hub.start(s)
    paths = spec["paths"]

    def schemas(path: str, method: str = "post"):
        op = paths[path][method]
        out = make_validator(op["responses"]["200"]["content"]["application/json"]["schema"])
        inp = make_validator(op["requestBody"]["content"]["application/json"]["schema"]) if method == "post" else None
        return inp, out

    _, index_caps_out = schemas("/ai/v1/index/capabilities", "get")
    _, index_out = schemas("/ai/v1/index/documents")
    index_in = Draft202012Validator(indexing.request_schema(spec), format_checker=FormatChecker())
    _, chat_caps_out = schemas("/ai/v1/chat/capabilities", "get")
    _, chat_out = schemas("/ai/v1/chat/answer")
    chat_in = Draft202012Validator(chat.request_schema(spec), format_checker=FormatChecker())
    _, quiz_caps_out = schemas("/ai/v1/quiz/capabilities", "get")
    quiz_in, quiz_out = schemas("/ai/v1/quiz/generate")

    def capabilities(profile: str, body: dict, validator):
        async def handle(request: Request):
            authorize(request, PROTOCOLS[profile])
            blocked = rt.unavailable(profile)
            if blocked is not None:
                return blocked
            if validator is not None:
                validator.validate(body)
            return JSONResponse(body)
        return handle

    index_caps = {"protocol": indexing.PROTOCOL, "service": "ai-service", "mock": False, "completion": ["sync"],
                  "max_request_bytes": byte_limit, "locators": ["page", "section"]}
    chat_caps = {"protocol": "studygraph.chat/1", "service": "ai-service", "mock": False,
                 "scopes": list(s.chat_scopes), "max_question_chars": s.max_question_chars}
    quiz_caps = {"protocol": quiz.PROTOCOL, "service": "ai-service", "mock": False, **QUIZ_CAPS}

    async def index_documents(request: Request):
        authorize(request, indexing.PROTOCOL)
        blocked = rt.unavailable("index", needs_models=False)
        if blocked is not None:
            return blocked
        payload = await read_payload(request)
        if not index_in.is_valid(payload):
            return failure(422, "invalid_request", "Request does not match the protocol schema.", False)
        try:
            ident = indexing.check_semantics(payload, request.headers.getlist("Idempotency-Key"))
            found = await run_in_threadpool(indexing.lookup, rt.writer, payload, ident)
            if found is None:
                try:
                    embedder, reranker = rt.hub.get()
                except ModelUnavailable as exc:
                    return failure(503, exc.code, "Retrieval models are not ready.", True)
                rows = await run_in_threadpool(indexing.build_chunks, payload, embedder, reranker,
                                               s.min_topic_rerank_score)
                found = await run_in_threadpool(indexing.commit, rt.writer, payload, ident, embedder, rows)
        except indexing.IndexRejected as exc:
            return failure(exc.status, exc.code, exc.message, exc.retryable)
        except StoreError as exc:
            return failure(exc.status, exc.code, "The index could not be written.", exc.retryable)
        except (ValueError, RecursionError):
            return failure(422, "invalid_request", "Request contains an unencodable value.", False)
        index_out.validate(found)
        log.info("ai1 index document_id=%s chunks=%d replayed=%s", found["document_id"], found["chunk_count"],
                 found["replayed"])
        return JSONResponse(found)

    async def chat_answer(request: Request):
        authorize(request, "studygraph.chat/1")
        blocked = rt.unavailable("chat")
        if blocked is not None:
            return blocked
        payload = await read_payload(request)
        if not chat_in.is_valid(payload):
            return failure(422, "invalid_request", "Request does not match the protocol schema.", False)
        if payload["scope"] not in s.chat_scopes:
            return failure(422, "scope_unavailable", "This scope is not enabled.", False)
        if len(payload["question"]) > s.max_question_chars:
            return failure(422, "question_too_long", "The question exceeds the advertised limit.", False)
        started = time.monotonic()
        try:
            result, completion = await chat.answer(payload, rt.retriever, rt.llm, s, run_in_threadpool)
        except LLMError as exc:
            return _llm_failure(s, request, "chat", payload["request_id"], chat.PROMPT_VERSION, exc, started)
        except StoreError as exc:
            return failure(exc.status, exc.code, "Course material could not be read.", exc.retryable)
        except ModelUnavailable as exc:
            return failure(503, exc.code, "Retrieval models are not ready.", True)
        chat_out.validate(result)
        headers = usage_headers(s, request, "chat", payload["request_id"], chat.PROMPT_VERSION,
                                [completion] if completion else [], started)
        return JSONResponse(result, headers=headers)

    def generator(profile: str, run, in_validator, out_validator, prompt_version: str):
        async def handle(request: Request):
            authorize(request, PROTOCOLS[profile])
            blocked = rt.unavailable(profile)
            if blocked is not None:
                return blocked
            payload = await read_payload(request)
            if not in_validator.is_valid(payload):
                return failure(422, "invalid_request", "Request does not match the protocol schema.", False)
            if profile == "exam" and (problem := exam.semantic_problem(payload)):
                return failure(422, problem, "The blueprint is not consistent.", False)
            started = time.monotonic()
            try:
                result, completions = await run(payload, rt.retriever, rt.llm, s, run_in_threadpool,
                                                rt.generation_version(prompt_version))
            except generation.GenerationFailed as exc:
                spent = usage_headers(s, request, profile, payload["request_id"], prompt_version, exc.completions,
                                      started, failed=exc.code)
                message = ("The course material does not support questions on a requested topic."
                           if exc.code == "insufficient_evidence" else "No valid set of questions could be generated.")
                return failure(exc.status, exc.code, message, exc.retryable, spent)
            except LLMError as exc:
                return _llm_failure(s, request, profile, payload["request_id"], prompt_version, exc, started)
            except StoreError as exc:
                return failure(exc.status, exc.code, "Course material could not be read.", exc.retryable)
            except ModelUnavailable as exc:
                return failure(503, exc.code, "Retrieval models are not ready.", True)
            out_validator.validate(result)
            headers = usage_headers(s, request, profile, payload["request_id"], prompt_version, completions, started)
            return JSONResponse(result, headers=headers)
        return handle

    routes = [
        ("/ai/v1/index/capabilities", "GET", capabilities("index", index_caps, index_caps_out), "indexCapabilities"),
        ("/ai/v1/index/documents", "POST", index_documents, "indexDocuments"),
        ("/ai/v1/chat/capabilities", "GET", capabilities("chat", chat_caps, chat_caps_out), "chatCapabilities"),
        ("/ai/v1/chat/answer", "POST", chat_answer, "chatAnswer"),
        ("/ai/v1/quiz/capabilities", "GET", capabilities("quiz", quiz_caps, quiz_caps_out), "quizCapabilities"),
        ("/ai/v1/quiz/generate", "POST",
         generator("quiz", quiz.generate_quiz, quiz_in, quiz_out, generation.PROMPT_VERSION), "quizGenerate"),
        # PROPOSED studygraph.exam/1: not in the shared contract; served only by the real provider.
        ("/ai/v1/exam/capabilities", "GET", capabilities("exam", exam.CAPABILITIES, None), "examCapabilities"),
        ("/ai/v1/exam/generate", "POST",
         generator("exam", exam.generate_exam, exam.request_validator, exam.response_validator,
                   generation.PROMPT_VERSION), "examGenerate"),
    ]
    for path, method, handler, name in routes:
        app.add_api_route(path, handler, methods=[method], name=name, include_in_schema=False)
    return ["index", "chat", "quiz", "exam"]
