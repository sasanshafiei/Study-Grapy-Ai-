"""Topic extraction against a reference topic map (studygraph-topics, plan REQ-036).

Runs the extractor exactly as the real provider does (canonical chunk order, the protocol's response
check) on documents of the AI-1 evaluation corpus and scores the topic names against a reference map:
`lectures` (data/gold_biology.json: the four class lectures, page-located; the development set the
extractor was tuned on) or `external` (data/gold_external.json: four section-based articles, written
before the extractor first ran on them and not used for tuning).

- precision: share of extracted topics that name a reference topic. A name matches when its stems equal
  those of the topic or an alias, or contain them with at most one extra word ("rough endoplasmic
  reticulum" for "endoplasmic reticulum").
- recall: share of reference topics named by some extracted topic. At most max_topics of the 50 reference
  topics can be named, so recall_ceiling is reported next to it.
- redundant: extracted topics that name a reference topic already named by a better-ranked one.
- grounded: share of evidence chunks whose text contains the topic name (same stems, same order).
- queries_valid: every query passes the context-free part of core-api's screen and each topic has 3..5.
- deterministic: shuffled input order gives the identical response.

    python eval/topics/evaluate.py --gold lectures --out eval/topics/results/lectures.json
    python eval/topics/evaluate.py --gold external --out eval/topics/results/external.json
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVICE = ROOT / "services" / "ai-service"
if str(SERVICE) not in sys.path:
    sys.path.insert(0, str(SERVICE))

from app.ai1.text import section_label  # noqa: E402
from app.topics import extractor, lexicon, protocol  # noqa: E402

DATA = Path(__file__).resolve().parent / "data"
GOLD = {"lectures": DATA / "gold_biology.json", "external": DATA / "gold_external.json"}


def stems(text: str) -> tuple[str, ...]:
    words = [extractor._clean(m.group()) for m in extractor._TOKEN.finditer(text)]
    return tuple(extractor._stem(w) for w in words if w and w.casefold() not in lexicon.STOP)


def load_chunks(gold: dict) -> list[extractor.Chunk]:
    corpus = json.loads((ROOT / gold["corpus"]).read_text(encoding="utf-8"))
    chunks = []
    for doc in corpus["documents"]:
        if doc["id"] not in gold["documents"]:
            continue
        document_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "studygraph-eval/" + doc["id"]))
        # One chunk per page or section, located the way AI-1 locates them (app/ai1/chunking.py).
        parts = ([(text, {"page": n}) for n, text in enumerate(doc["pages"], 1)] if "pages" in doc else
                 [(text, {"section": section_label(heading)}) for heading, text in doc["sections"]])
        for n, (text, locator) in enumerate(parts, 1):
            chunk_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"studygraph-eval/{doc['id']}/{n}"))
            chunks.append(extractor.Chunk(chunk_id, document_id, text, locator))
    return chunks


def matches(name: tuple[str, ...], alias: tuple[str, ...]) -> bool:
    if name == alias:
        return True
    n = len(alias)
    return (0 < n < len(name) <= n + 1
            and any(name[i:i + n] == alias for i in range(len(name) - n + 1)))


def contains(text: str, name: tuple[str, ...]) -> bool:
    words = stems(text)
    n = len(name)
    return any(words[i:i + n] == name for i in range(len(words) - n + 1))


def evaluate(gold_set: str = "lectures", max_topics: int = 20, max_queries: int = 5) -> dict:
    gold = json.loads(GOLD[gold_set].read_text(encoding="utf-8"))
    chunks = load_chunks(gold)
    topics = extractor.extract(extractor.canonical_order(chunks), max_topics, max_queries)

    shuffled = list(chunks)
    random.Random(2026).shuffle(shuffled)
    again = extractor.extract(extractor.canonical_order(shuffled), max_topics, max_queries)

    reference = [(g["name"], [stems(a) for a in [g["name"], *g["aliases"]]]) for g in gold["topics"]]
    rows, named = [], set()
    for topic in topics:
        key = stems(topic.name)
        hit = next((name for name, aliases in reference if any(matches(key, a) for a in aliases)), None)
        rows.append({"name": topic.name, "reference": hit, "redundant": hit is not None and hit in named,
                     "queries": list(topic.query_candidates), "evidence": len(topic.evidence)})
        if hit is not None:
            named.add(hit)

    by_id = {c.chunk_id: c for c in chunks}
    evidence = [(t, by_id[chunk_id]) for t in topics for _, chunk_id in t.evidence]
    grounded = sum(contains(chunk.text, stems(t.name)) for t, chunk in evidence)
    queries_valid = all(protocol.MIN_QUERIES <= len(t.query_candidates) <= max_queries
                        and not any(protocol.query_problem(q) for q in t.query_candidates) for t in topics)

    correct = sum(r["reference"] is not None for r in rows)
    return {
        "model": {"name": extractor.MODEL_NAME, "version": extractor.MODEL_VERSION},
        "gold": GOLD[gold_set].name, "corpus": gold["corpus"], "documents": gold["documents"], "chunks": len(chunks),
        "reference_topics": len(reference), "max_topics": max_topics, "extracted": len(topics),
        "precision": round(correct / len(topics), 3) if topics else 0.0,
        "recall": round(len(named) / len(reference), 3),
        "recall_ceiling": round(min(max_topics, len(reference)) / len(reference), 3),
        "redundant": sum(r["redundant"] for r in rows),
        "grounded": round(grounded / len(evidence), 3) if evidence else 0.0,
        "queries_valid": queries_valid,
        "deterministic": topics == again,
        "topics": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--gold", choices=sorted(GOLD), default="lectures")
    parser.add_argument("--max-topics", type=int, default=20)
    parser.add_argument("--max-queries", type=int, default=5)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = evaluate(args.gold, args.max_topics, args.max_queries)
    text = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    summary = {k: v for k, v in result.items() if k != "topics"}
    print(json.dumps(summary, indent=2))
    for row in result["topics"]:
        print(f"{'+' if row['reference'] else '-'} {row['name']:34} {row['reference'] or ''}")


if __name__ == "__main__":
    main()
