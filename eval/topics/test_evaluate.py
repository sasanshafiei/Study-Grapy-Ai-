"""The topic evaluation stays reproducible and above its floors (runs in CI, ai-tests.yml)."""

import json
from pathlib import Path

import pytest

import evaluate

RESULTS = Path(__file__).resolve().parent / "results"


@pytest.mark.parametrize("gold_set", ["lectures", "external"])
def test_published_results_are_what_the_code_gives(gold_set):
    published = json.loads((RESULTS / f"{gold_set}.json").read_text(encoding="utf-8"))
    assert evaluate.evaluate(gold_set) == published


@pytest.mark.parametrize("gold_set", ["lectures", "external"])
def test_floors(gold_set):
    result = evaluate.evaluate(gold_set)
    assert result["precision"] >= 0.8
    assert result["grounded"] == 1.0 and result["queries_valid"] and result["deterministic"]
    assert result["redundant"] == 0


def test_three_queries_per_topic_also_pass():
    result = evaluate.evaluate("lectures", max_queries=3)
    assert result["queries_valid"] and all(len(t["queries"]) == 3 for t in result["topics"])
