"""Retrieval ablation on the AI-1 gold set: dense, sparse, hybrid (RRF) and hybrid + cross-encoder reranking.

    python eval/retrieval/run_retrieval.py --models smoke            # plumbing check, no downloads
    python eval/retrieval/run_retrieval.py --models real --out eval/retrieval/results
                                                                     # needs the approved model weights

Writes report.json (per question and summary) and report.md. No network beyond the model downloads that
`--models real` triggers on first use (set HF_HUB_OFFLINE=1 afterwards).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from harness import DATA, build_index, evaluate, load_models, markdown, read_jsonl


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--models", choices=("smoke", "real"), default="smoke")
    parser.add_argument(
        "--gold",
        type=Path,
        default=DATA / "gold.jsonl",
        help="path to gold queries JSONL",
    )
    parser.add_argument(
        "--out", type=Path, default=None, help="directory for report.json and report.md"
    )
    args = parser.parse_args()
    embedder, reranker = load_models(args.models)
    corpus = json.loads((DATA / "corpus.json").read_text(encoding="utf-8"))
    index = build_index(corpus, embedder)
    report = evaluate(
        index,
        embedder,
        reranker,
        read_jsonl(args.gold),
        read_jsonl(DATA / "unanswerable.jsonl"),
    )
    report["setup"] = {
        "models": args.models,
        "embedder": f"{embedder.name}@{embedder.version}",
        "reranker": reranker.name,
        "chunks": len(index.chunks),
    }
    title = f"AI-1 retrieval evaluation ({args.models} models: {embedder.name}, {reranker.name})"
    text = markdown(report, title)
    if args.models == "smoke":
        text += "\nSmoke models: these numbers check the harness only and are NOT a quality result.\n"
    print(text)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "report.json").write_text(
            json.dumps(report, indent=1), encoding="utf-8"
        )
        (args.out / "report.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
