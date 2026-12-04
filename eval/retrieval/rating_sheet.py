"""Prepare the human rating packet for exam_rubric.md: no scores are produced here, only what raters need.

    python eval/retrieval/rating_sheet.py OUT_DIR quiz_questions.csv [exam_drafts.json ...]

Inputs: quiz_questions.csv files written by run_generation.py, and saved exam/1 responses (exam drafts).
Outputs in OUT_DIR:
- packet.md: every question with a stable id, its topic, type, difficulty (and Bloom level), the keyed answer,
  the explanation and the verbatim cited passages, so a rater can judge `grounded` without the database;
- ratings_template.csv: one blank row per question and rater (R1, R2), the header score_ratings.py reads.
Raters fill 0/1 per criterion; nothing is pre-filled.
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

CRITERIA = ("correct", "grounded", "clear", "distractors", "aligned")
RATERS = ("R1", "R2")


def _maybe_json(value):
    if isinstance(value, str) and value[:1] in "[{":
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def from_quiz_csv(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    out = []
    for row in rows:
        row = {k: _maybe_json(v) for k, v in row.items()}
        choices = row.get("choices") if isinstance(row.get("choices"), list) else None
        answer = row.get("answer")
        if row["type"] == "mcq" and choices:
            key = choices[int(answer)]
        else:
            key = {"True": "True", "False": "False", "true": "True", "false": "False"}.get(str(answer), str(answer))
        out.append({"source": path.name, "topic": row.get("topic"), "type": row["type"], "difficulty": row["difficulty"],
                    "bloom_level": None, "stem": row["stem"], "choices": choices, "key": key,
                    "explanation": row.get("explanation"),
                    "quotes": [c.get("quote") for c in row.get("citations") or [] if isinstance(c, dict)]})
    return out


def from_exam_json(path: Path) -> list[dict]:
    body = json.loads(path.read_text(encoding="utf-8"))
    out = []
    for item in body["questions"]:
        d = item["draft"]
        choices = [c["text"] for c in d["choices"]] if d.get("choices") and d["type"] == "mcq" else None
        if d["type"] == "mcq":
            key = next(c["text"] for c in d["choices"] if c["id"] == d["answer_key"]["choice_id"])
        elif d["type"] == "true_false":
            key = d["answer_key"]["choice_id"].capitalize()
        else:
            key = d["answer_key"]["model_answer"] + (f" (rubric: {d['answer_key']['rubric']})" if d["answer_key"].get("rubric") else "")
        out.append({"source": path.name, "topic": d["topic_id"], "type": d["type"], "difficulty": d["difficulty"],
                    "bloom_level": d.get("bloom_level"), "stem": d["stem"], "choices": choices, "key": key,
                    "explanation": d.get("explanation") or "", "quotes": [c["quote"] for c in item["citations"]]})
    return out


def write(out_dir: Path, questions: list[dict]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    lines = ["# Question rating packet", "",
             "Rate each question with exam_rubric.md (0 or 1 per criterion) in ratings_template.csv. "
             "Judge `grounded` only against the cited passages shown here. Do not change the question ids.", ""]
    for n, q in enumerate(questions, 1):
        q["id"] = f"Q{n:03d}"
        level = f", Bloom: {q['bloom_level']}" if q["bloom_level"] else ""
        lines += [f"## {q['id']} ({q['type']}, {q['difficulty']}{level}; topic: {q['topic']}; from {q['source']})", "",
                  f"**Question.** {q['stem']}", ""]
        if q["choices"]:
            lines += [f"{chr(97 + i)}. {c}" for i, c in enumerate(q["choices"])] + [""]
        lines += [f"**Keyed answer.** {q['key']}", "", f"**Explanation.** {q['explanation']}", "", "**Cited passages.**", ""]
        lines += [f"> {quote}" for quote in q["quotes"]] + [""]
    (out_dir / "packet.md").write_text("\n".join(lines), encoding="utf-8")
    with (out_dir / "ratings_template.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["question_id", "rater", *CRITERIA, "notes"])
        for q in questions:
            for rater in RATERS:
                writer.writerow([q["id"], rater, *([""] * len(CRITERIA)), ""])


def main() -> None:
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    questions = []
    for name in sys.argv[2:]:
        path = Path(name)
        questions += from_exam_json(path) if path.suffix == ".json" else from_quiz_csv(path)
    write(Path(sys.argv[1]), questions)
    print(f"{len(questions)} questions, {len(questions) * len(RATERS)} blank rating rows -> {sys.argv[1]}")


if __name__ == "__main__":
    main()
