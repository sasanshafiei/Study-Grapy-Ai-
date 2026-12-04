"""The offline fitter recovers known parameters and computes exactly what ai-service serves."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import bkt_fit
import data

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services" / "ai-service"))
from app.mastery import model  # noqa: E402


def synthetic_arrays(seed):
    df = data.synthetic(n_users=300, seed=seed)
    df["difficulty"] = df["true_difficulty"]
    return data.to_arrays(data.add_sequence(df))


def test_fit_recovers_generating_parameters():
    theta, _ = bkt_fit.fit(synthetic_arrays(seed=11))
    truth = data.SYNTHETIC_TRUTH
    expected = [truth["p_init"], truth["p_transit"], *truth["guess"].values(), *truth["slip"].values()]
    assert np.allclose(theta, expected, atol=0.05)


def test_fitter_and_service_bound_mastery_the_same_way():
    assert (bkt_fit.P_MIN, bkt_fit.P_MAX) == (model.P_MIN, model.P_MAX)


@pytest.mark.parametrize("answers", [
    [(1, "medium"), (0, "hard"), (1, "easy"), (1, "hard"), (0, "medium")],
    [(1, "easy")] * 60 + [(0, "medium")] * 8 + [(1, "hard")] * 3,  # past the old saturation at ~30
])
def test_fitter_and_service_use_the_same_update(answers):
    theta = np.array([0.3, 0.12, 0.3, 0.2, 0.12, 0.06, 0.1, 0.16])
    params = model.parse_params({**bkt_fit.to_service_params(theta, "m", "1", "test"),
                                 "guess_floor": {"mcq": 0.01, "true_false": 0.01}})  # no floor: pure fit
    frame = pd.DataFrame({"user": "u", "topic": "t", "seq": range(1, len(answers) + 1),
                          "correct": [a for a, _ in answers],
                          "difficulty": [d for _, d in answers]})
    offline = bkt_fit.observed_predictions(theta, data.to_arrays(frame))
    p, served = params.p_init, []
    for correct, difficulty in answers:
        served.append(model.predict_correct(params, p, "mcq", difficulty))
        p = model.update(params, p, "mcq", difficulty, bool(correct))
    assert np.allclose(offline, served, atol=1e-9)


def test_served_configuration_matches_the_service_with_the_mcq_floor():
    """The evaluation of the served model applies the MCQ guess floor exactly as ai-service does."""
    answers = [(1, "hard", True), (0, "hard", True), (1, "medium", False), (0, "easy", True), (1, "hard", True)]
    theta = np.array([0.75, 0.1, 0.3, 0.25, 0.08, 0.05, 0.19, 0.3])
    raw = bkt_fit.to_service_params(theta, "m", "1", "test")
    params = model.parse_params(raw)
    frame = pd.DataFrame({"user": "u", "topic": "t", "seq": range(1, len(answers) + 1),
                          "correct": [a for a, _, _ in answers], "difficulty": [d for _, d, _ in answers],
                          "qtype": ["mcq" if m else "other" for _, _, m in answers]})
    floor = raw["guess_floor"]["mcq"]
    offline = bkt_fit.observed_predictions(theta, data.to_arrays(frame), mcq_floor=floor)
    unfloored = model.parse_params({**raw, "guess_floor": {"mcq": 0.01, "true_false": 0.01}})
    p, served = params.p_init, []
    for correct, difficulty, mcq in answers:
        chosen = params if mcq else unfloored  # "other" has no chance-rate floor
        served.append(model.predict_correct(chosen, p, "mcq", difficulty))
        p = model.update(chosen, p, "mcq", difficulty, bool(correct))
    assert np.allclose(offline, served, atol=1e-9)
    assert not np.allclose(offline, bkt_fit.observed_predictions(theta, data.to_arrays(frame)))  # floor bites
    p = params.p_init
    for correct in [1, 0, 0, 1]:
        p = model.update(params, p, "mcq", "hard", bool(correct))
    assert bkt_fit.mastery_after(theta, [1, 0, 0, 1], "hard", mcq_floor=floor) == pytest.approx(p, abs=1e-12)


def test_p_init_override_changes_only_the_start():
    arrays = synthetic_arrays(seed=5)
    theta = np.array([0.75, 0.1, 0.3, 0.25, 0.08, 0.05, 0.19, 0.3])
    low = bkt_fit.forward(theta, arrays, p_init=0.3)
    assert np.allclose(low, bkt_fit.forward(np.r_[0.3, theta[1:]], arrays))
    assert bkt_fit.mastery_after(theta, [], p_init=0.3) == pytest.approx(0.3)


def test_calibration_metrics():
    import run_baseline

    y = np.array([0, 0, 1, 1, 1, 0, 1, 1])
    perfect = run_baseline.reliability(y.astype(float), y.astype(float))
    assert perfect["ece"] == 0.0
    p = np.full(len(y), 0.9)  # observed rate 5/8 in one bin
    assert run_baseline.reliability(y, p)["ece"] == pytest.approx(0.9 - 5 / 8, abs=1e-4)
    m = run_baseline.metrics(y, p)
    assert m["balanced_accuracy"] == 0.5 and m["brier"] == pytest.approx(np.mean((y - 0.9) ** 2), abs=1e-4)
    assert m["macro_f1"] < m["f1"]  # a constant "correct" prediction scores 0 on the wrong class
