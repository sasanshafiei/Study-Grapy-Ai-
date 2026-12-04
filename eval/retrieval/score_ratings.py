"""Aggregate human rubric ratings (exam_rubric.md): pass rate and per-criterion rates. Target pass rate >= 0.80."""

from __future__ import annotations

import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

CRITERIA = ("correct", "grounded", "clear", "distractors", "aligned")
TARGET = 0.80


def score(rows: list[dict]) -> dict:
    by_question: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        if any(str(row.get(c, "")).strip() not in ("0", "1") for c in CRITERIA):
            raise ValueError(f"every criterion is rated 0 or 1 (blank cells are not scored): {row}")
        values = {c: int(row[c]) for c in CRITERIA}
        by_question[row["question_id"]].append(values)
    passed = 0
    for ratings in by_question.values():
        votes = sum(all(r[c] for c in CRITERIA) for r in ratings)
        passed += votes * 2 > len(ratings)
    n = len(by_question)
    rate = passed / n if n else 0.0
    single = sorted(q for q, ratings in by_question.items() if len(ratings) < 2)  # the rubric asks for two raters
    return {"questions": n, "ratings": len(rows), "pass_rate": round(rate, 4),
            "meets_target": rate >= TARGET and not single, "questions_with_one_rater": single,
            "criteria": {c: round(sum(int(r[c]) for r in rows) / len(rows), 4) for c in CRITERIA} if rows else {}}


def main() -> None:
    with Path(sys.argv[1]).open(newline="", encoding="utf-8") as handle:
        print(json.dumps(score(list(csv.DictReader(handle))), indent=1))


if __name__ == "__main__":
    main()
