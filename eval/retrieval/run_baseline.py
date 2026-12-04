"""Ablation on the gold set: dense vs sparse vs hybrid vs hybrid+rerank.
Run (repo root): PYTHONPATH=services/ai-service python -m eval.retrieval.run_baseline eval/gold_v0.jsonl
"""
import json
import sys

from app.ai1.retrieval import retrieve


def is_gold(hit: dict, gold: list[dict]) -> int | None:
    for i, g in enumerate(gold):
        if hit["title"] == g["title"] and all(hit["locator"].get(k) == v for k, v in g["locator"].items()):
            return i
    return None


def main(path: str):
    rows = [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
    for mode in ("dense", "sparse", "hybrid", "hybrid_rerank"):
        p3, r5 = [], []
        for r in rows:
            hits = retrieve(r["question"], r["course_id"], r.get("scope", "class_plus_external"), mode=mode)["hits"]
            top3 = [is_gold(h, r["gold"]) is not None for h in hits[:3]]
            found5 = {is_gold(h, r["gold"]) for h in hits[:5]} - {None}
            p3.append(sum(top3) / 3)
            r5.append(len(found5) / len(r["gold"]))
        print(f"{mode:14s} precision@3={sum(p3)/len(p3):.3f}  recall@5={sum(r5)/len(r5):.3f}  (n={len(rows)})")


if __name__ == "__main__":
    main(sys.argv[1])
