"""Chat and quiz evaluation with the real LLM: CE acceptance, citation accuracy by origin, abstention, latency.

Every answerable question is one LLM request (questions under the abstention threshold make none), plus one quiz
per class document. The client is the configured one (AI1_LLM_PROVIDER):
- ollama (local, free): AI1_LLM_PROVIDER=ollama AI1_OLLAMA_BASE_URL=http://127.0.0.1:11434
      python eval/retrieval/run_generation.py --models real --out eval/retrieval/results
- anthropic (PAID): nothing is sent unless --confirm-paid is given and ANTHROPIC_API_KEY is set; the run prints
  token totals so the cost can be checked against the Anthropic console.

The production pipeline runs unchanged (app.ai1.chat.answer, app.ai1.quiz.generate_quiz) over the in-memory
evaluation index; every response is then judged by CE's own validators (core-api chat/quiz protocol code).
Citation accuracy: a citation is accurate when its chunk contains the question's gold evidence span (strict)
and, separately, when it comes from the gold evidence document (document level). Quiz questions are written to
quiz_questions.csv for the human exam-quality rubric (exam_rubric.md).
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import logging
import os
import statistics
import sys
import time
import uuid
from pathlib import Path

from harness import COURSE, DATA, HERE, build_index, candidates, doc_uuid, load_models, percentile, read_jsonl, relevant

sys.path.insert(0, str(HERE.parents[1] / "services" / "ai-service" / "tests"))  # CE validator loader (read-only)

TOPICS = {"c1": "cell structure and organelles", "c2": "energy in cells: photosynthesis and respiration",
          "c3": "genetics, DNA and inheritance", "c4": "enzymes and enzyme inhibition"}


class MemoryReader:
    """retrieve_index_chunks over the evaluation index (one course, requested origins)."""

    def __init__(self, index) -> None:
        self.index = index

    def load(self, course_id, origins, query_vector, model, version):
        return candidates(self.index, query_vector, tuple(origins)) if course_id == COURSE else []


def runtime(models: str, llm=None):
    from app.ai1 import config
    from app.ai1 import llm as llm_clients
    from app.ai1.models import ModelHub
    from app.ai1.retrieval import Retriever

    settings = config.load()
    embedder, reranker = load_models(models)
    index = build_index(json.loads((DATA / "corpus.json").read_text(encoding="utf-8")), embedder)
    hub = ModelHub()
    hub.ready_with(embedder, reranker)
    retriever = Retriever(MemoryReader(index), hub, settings.text_language)
    return settings, retriever, llm or llm_clients.create(settings), index


async def run_sync(fn, *args):
    return await asyncio.to_thread(fn, *args)


async def evaluate_chat(settings, retriever, llm, index, gold, unanswerable, scope="class_plus_external") -> dict:
    from ai1_ce import chat_protocol, chat_verify
    from app.ai1 import chat

    limits = chat_protocol.Limits(max_answer_chars=4000, max_citations=8, max_topics=16)
    chunks = {c.chunk_id: c for c in index.chunks}
    rows, tokens = [], [0, 0]
    for item in gold + unanswerable:
        request = chat_protocol.build_request(uuid.uuid4(), uuid.UUID(COURSE), scope, item["question"], limits)
        started = time.perf_counter()
        result, completion = await chat.answer(request, retriever, llm, settings, run_sync)
        latency = (time.perf_counter() - started) * 1000
        if completion:
            tokens[0] += completion.input_tokens
            tokens[1] += completion.output_tokens
        row = {"id": item["id"], "origin": item.get("origin", "none"), "latency_ms": latency,
               "grounded": result["grounded"], "answer": result["answer"], "citations": []}
        try:
            proposed = chat_protocol.validate_answer(result, request, limits)
            for c in proposed.citations:  # CE's quote verification against the stored chunk text
                chat_verify.snippet_for(chunks[str(c.chunk_id)].text, c.quote)
            row["ce_accepted"] = True
        except Exception as exc:  # noqa: BLE001 - recorded, never hidden
            row["ce_accepted"], row["ce_reason"] = False, getattr(exc, "reason", type(exc).__name__)
        for c in result["citations"]:
            chunk = chunks[c["chunk_id"]]
            evidence = item.get("evidence", [])
            row["citations"].append({"origin": c["origin"], "strict": any(relevant(chunk, e) for e in evidence),
                                     "document": any(chunk.document_id == doc_uuid(e["document"]) for e in evidence)})
        rows.append(row)

    def rate(values):
        values = list(values)
        return round(sum(values) / len(values), 4) if values else None

    answerable = [r for r in rows if r["origin"] != "none"]
    summary = {
        "ce_acceptance": rate(r["ce_accepted"] for r in rows),
        "grounded_on_answerable": rate(r["grounded"] for r in answerable),
        "abstained_on_unanswerable": rate(not r["grounded"] for r in rows if r["origin"] == "none"),
        "latency_ms": {"p50": round(percentile([r["latency_ms"] for r in rows], 0.5)),
                       "p95": round(percentile([r["latency_ms"] for r in rows], 0.95))},
        "tokens": {"input": tokens[0], "output": tokens[1]},
    }
    for origin in ("class", "external"):
        cited = [c for r in answerable for c in r["citations"] if c["origin"] == origin]
        summary[f"citation_accuracy_{origin}"] = {"strict": rate(c["strict"] for c in cited),
                                                  "document": rate(c["document"] for c in cited), "n": len(cited)}
    return {"summary": summary, "rows": rows}


class _Rejections(logging.Handler):
    """Collects the provider's per-slot rejection log lines (reason and type), for the report."""

    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.reasons: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        message = record.getMessage()
        if "rejected:" in message:
            self.reasons.append(message.split("slot ", 1)[-1])


async def evaluate_quiz(settings, retriever, llm, out: Path | None, repeat: int = 1) -> dict:
    from ai1_ce import quiz_protocol
    from app.ai1 import quiz

    rejections = _Rejections()
    logger = logging.getLogger("ai1")  # the provider's logger (app/ai1/generation.py)
    logger.addHandler(rejections)
    logger.setLevel(logging.INFO)
    results, questions = [], []
    for doc, name in [item for _ in range(repeat) for item in TOPICS.items()]:
        topic = uuid.uuid5(uuid.NAMESPACE_URL, f"studygraph-eval/{doc}")
        request = quiz_protocol.build_request(uuid.uuid4(), uuid.UUID(COURSE), "class_only", [(topic, name)], 5,
                                              "mixed", ("mcq", "true_false"))
        started = time.perf_counter()
        try:
            body, _ = await quiz.generate_quiz(request, retriever, llm, settings, run_sync, "eval")
            quiz_protocol.validate_response(body, request)
            results.append({"topic": name, "accepted": True, "latency_ms": (time.perf_counter() - started) * 1000})
            questions += [{"topic": name, **{k: json.dumps(v) if isinstance(v, (list, dict)) else v
                                             for k, v in q.items()}} for q in body["questions"]]
        except Exception as exc:  # noqa: BLE001
            results.append({"topic": name, "accepted": False, "reason": getattr(exc, "code", type(exc).__name__),
                            "latency_ms": (time.perf_counter() - started) * 1000})
    # The capstone latency target is for a 10-question quiz (< 30 s): one such quiz over two topics.
    pair = [(uuid.uuid5(uuid.NAMESPACE_URL, f"studygraph-eval/{doc}"), TOPICS[doc]) for doc in ("c2", "c4")]
    tens = []
    for _ in range(repeat):
        request = quiz_protocol.build_request(uuid.uuid4(), uuid.UUID(COURSE), "class_only", pair, 10, "mixed",
                                              ("mcq", "true_false"))
        started = time.perf_counter()
        try:
            body, _ = await quiz.generate_quiz(request, retriever, llm, settings, run_sync, "eval")
            quiz_protocol.validate_response(body, request)
            tens.append({"accepted": True, "latency_ms": round((time.perf_counter() - started) * 1000),
                         "types": sorted(q["type"] for q in body["questions"])})
            questions += [{"topic": "10-question quiz", **{k: json.dumps(v) if isinstance(v, (list, dict)) else v
                                                            for k, v in q.items()}} for q in body["questions"]]
        except Exception as exc:  # noqa: BLE001
            tens.append({"accepted": False, "reason": getattr(exc, "code", type(exc).__name__),
                         "latency_ms": round((time.perf_counter() - started) * 1000)})
    ten = tens[0] if repeat == 1 else tens
    logger.removeHandler(rejections)
    if out and questions:
        with (out / "quiz_questions.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(questions[0]))
            writer.writeheader()
            writer.writerows(questions)
    return {"accepted": sum(r["accepted"] for r in results), "requested": len(results),
            "latency_ms_mean": round(statistics.fmean(r["latency_ms"] for r in results)), "rows": results,
            "ten_question_quiz": ten, "slot_rejections": rejections.reasons}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--models", choices=("smoke", "real"), default="real")
    parser.add_argument("--confirm-paid", action="store_true", help="required with AI1_LLM_PROVIDER=anthropic (paid)")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--only", choices=("chat", "quiz"), default=None, help="run one part (small regression sets)")
    parser.add_argument("--repeat", type=int, default=1, help="quiz part: run every quiz this many times")
    args = parser.parse_args()
    # Retrieval runs over the in-memory evaluation index (MemoryReader): no database connection is ever opened.
    os.environ.setdefault("AI1_RETRIEVER_DATABASE_URL", "postgresql://unused@127.0.0.1/eval-in-memory")
    from app.ai1 import config

    provider = config.load().llm_provider
    if provider == "anthropic" and not args.confirm_paid:
        sys.exit("Refusing to run: this evaluation makes paid Claude API requests. Re-run with --confirm-paid.")
    if provider == "anthropic" and not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("ANTHROPIC_API_KEY is not set.")
    settings, retriever, llm, index = runtime(args.models)
    if settings.missing("chat"):
        sys.exit("Incomplete configuration: " + ", ".join(settings.missing("chat")))
    gold, unanswerable = read_jsonl(DATA / "gold.jsonl"), read_jsonl(DATA / "unanswerable.jsonl")
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
    report = {"provider": settings.llm_provider, "model": settings.llm_model}
    if args.only != "quiz":
        report["chat"] = asyncio.run(evaluate_chat(settings, retriever, llm, index, gold, unanswerable))
    if args.only != "chat":
        report["quiz"] = asyncio.run(evaluate_quiz(settings, retriever, llm, args.out, args.repeat))
    print(json.dumps({"chat": report.get("chat", {}).get("summary"),
                      "quiz": {k: v for k, v in report.get("quiz", {}).items() if k != "rows"}}, indent=1))
    if args.out:
        (args.out / "generation.json").write_text(json.dumps(report, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
