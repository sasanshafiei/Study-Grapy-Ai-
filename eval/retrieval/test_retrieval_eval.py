"""The AI-1 evaluation assets and harness (smoke models only: no downloads, no network, no paid calls)."""

import asyncio
import json
import sys

import pytest
from harness import (
    DATA,
    SmokeEmbedder,
    SmokeReranker,
    build_index,
    evaluate,
    read_jsonl,
)

CORPUS = json.loads((DATA / "corpus.json").read_text(encoding="utf-8"))
GOLD = read_jsonl(DATA / "gold.jsonl")
UNANSWERABLE = read_jsonl(DATA / "unanswerable.jsonl")


def test_gold_set_shape_and_evidence_spans():
    assert len(GOLD) == 60 and sum(g["origin"] == "class" for g in GOLD) == 40
    assert len({g["id"] for g in GOLD + UNANSWERABLE}) == 70
    docs = {d["id"]: d for d in CORPUS["documents"]}
    for g in GOLD:
        for e in g["evidence"]:
            doc = docs[e["document"]]
            assert doc["origin"] == g["origin"]
            assert any(
                e["text"] in t
                for t in doc.get("pages") or [t for _, t in doc["sections"]]
            ), g["id"]


def test_harness_reports_every_mode_in_range():
    embedder = SmokeEmbedder()
    report = evaluate(
        build_index(CORPUS, embedder), embedder, SmokeReranker(), GOLD, UNANSWERABLE
    )
    assert set(report["modes"]) == {"dense", "sparse", "hybrid", "hybrid_rerank"}
    for groups in report["modes"].values():
        for group in ("all", "class", "external"):
            assert all(
                0.0 <= groups[group][m] <= 1.0 for m in ("p@3", "hit@3", "r@5", "mrr")
            )
    assert report["modes"]["hybrid_rerank"]["all"]["r@5"] >= 0.9
    assert report["abstention"]["threshold"] is not None


def test_generation_eval_refuses_without_confirmation(monkeypatch):
    import run_generation

    monkeypatch.setattr(sys, "argv", ["run_generation.py"])
    with pytest.raises(SystemExit, match="paid"):
        run_generation.main()


def test_generation_eval_plumbing_with_an_abstaining_model(monkeypatch):
    import run_generation

    class Abstains:
        model = "test"

        async def complete_json(self, **_):
            from app.ai1.llm import Completion

            return Completion(
                {"grounded": False, "evidence": [], "answer": ""}, "test", 10, 1, 1
            )

    monkeypatch.setenv("AI1_MIN_RERANK_SCORE", "-100")
    settings, retriever, llm, index = run_generation.runtime("smoke", Abstains())
    report = asyncio.run(
        run_generation.evaluate_chat(
            settings, retriever, llm, index, GOLD[:3], UNANSWERABLE[:2]
        )
    )
    s = report["summary"]
    assert (
        s["ce_acceptance"] == 1.0
        and s["abstained_on_unanswerable"] == 1.0
        and s["grounded_on_answerable"] == 0.0
    )


def test_rubric_scoring():
    from score_ratings import score

    rows = [
        {
            "question_id": "q1",
            "rater": r,
            "correct": "1",
            "grounded": "1",
            "clear": "1",
            "distractors": "1",
            "aligned": "1",
        }
        for r in "ab"
    ]
    rows += [
        {
            "question_id": "q2",
            "rater": "a",
            "correct": "1",
            "grounded": "0",
            "clear": "1",
            "distractors": "1",
            "aligned": "1",
        }
    ]
    result = score(rows)
    assert (
        result["questions"] == 2
        and result["pass_rate"] == 0.5
        and not result["meets_target"]
    )


def test_rubric_needs_filled_cells_and_two_raters():
    import pytest
    from score_ratings import score

    full = {
        "correct": "1",
        "grounded": "1",
        "clear": "1",
        "distractors": "1",
        "aligned": "1",
    }
    with pytest.raises(ValueError, match="blank cells"):
        score([{"question_id": "q1", "rater": "a", **full, "clear": ""}])
    result = score([{"question_id": "q1", "rater": "a", **full}])
    assert (
        result["pass_rate"] == 1.0
        and not result["meets_target"]
        and result["questions_with_one_rater"] == ["q1"]
    )


def test_rating_packet_holds_what_raters_need_and_no_scores(tmp_path):
    import csv
    import json

    from rating_sheet import from_exam_json, from_quiz_csv, write

    quiz = tmp_path / "quiz_questions.csv"
    with quiz.open("w", newline="", encoding="utf-8") as handle:
        w = csv.DictWriter(
            handle,
            fieldnames=[
                "topic",
                "type",
                "difficulty",
                "stem",
                "choices",
                "answer",
                "explanation",
                "citations",
            ],
        )
        w.writeheader()
        w.writerow(
            {
                "topic": "photosynthesis",
                "type": "mcq",
                "difficulty": "easy",
                "stem": "Where does it happen?",
                "choices": json.dumps(["Mitochondria", "Chloroplasts"]),
                "answer": "1",
                "explanation": "Chloroplasts.",
                "citations": json.dumps(
                    [{"quote": "Photosynthesis takes place in chloroplasts."}]
                ),
            }
        )
    exam = tmp_path / "exam.json"
    exam.write_text(
        json.dumps(
            {
                "questions": [
                    {
                        "draft": {
                            "type": "short",
                            "difficulty": "hard",
                            "bloom_level": "analyze",
                            "topic_id": "t",
                            "stem": "Explain why.",
                            "choices": None,
                            "answer_key": {"model_answer": "Because.", "rubric": None},
                            "explanation": "Because.",
                        },
                        "citations": [{"quote": "Because of light."}],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    questions = from_quiz_csv(quiz) + from_exam_json(exam)
    write(tmp_path / "rating", questions)
    packet = (tmp_path / "rating" / "packet.md").read_text(encoding="utf-8")
    assert (
        "Q001" in packet
        and "**Keyed answer.** Chloroplasts" in packet
        and "> Photosynthesis takes place" in packet
    )
    assert "Bloom: analyze" in packet and "**Keyed answer.** Because." in packet
    with (tmp_path / "rating" / "ratings_template.csv").open(
        encoding="utf-8"
    ) as handle:
        rows = list(csv.DictReader(handle))
    assert [(r["question_id"], r["rater"]) for r in rows] == [
        ("Q001", "R1"),
        ("Q001", "R2"),
        ("Q002", "R1"),
        ("Q002", "R2"),
    ]
    assert all(
        r[c] == ""
        for r in rows
        for c in ("correct", "grounded", "clear", "distractors", "aligned")
    )


def test_turkish_gold_set_shape_and_evidence_spans():
    gold_tr = read_jsonl(DATA / "gold_tr.jsonl")
    assert len(gold_tr) >= 15
    assert len({g["id"] for g in gold_tr}) == len(gold_tr)
    docs = {d["id"]: d for d in CORPUS["documents"]}
    for g in gold_tr:
        for e in g["evidence"]:
            doc = docs[e["document"]]
            assert doc["origin"] == g["origin"]
            assert any(
                e["text"] in t
                for t in doc.get("pages") or [t for _, t in doc["sections"]]
            ), g["id"]


def test_harness_runs_on_turkish_gold_set():
    gold_tr = read_jsonl(DATA / "gold_tr.jsonl")
    embedder = SmokeEmbedder()
    report = evaluate(
        build_index(CORPUS, embedder), embedder, SmokeReranker(), gold_tr, UNANSWERABLE
    )
    assert set(report["modes"]) == {"dense", "sparse", "hybrid", "hybrid_rerank"}
    for groups in report["modes"].values():
        assert all(
            0.0 <= groups["all"][m] <= 1.0 for m in ("p@3", "hit@3", "r@5", "mrr")
        )
