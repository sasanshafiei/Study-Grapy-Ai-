"""Maximum-likelihood fit of topic-agnostic BKT with difficulty-conditioned guess and slip.

Parameter vector: [p_init, p_transit, guess_easy, guess_medium, guess_hard, slip_easy, slip_medium,
slip_hard]. The update equations are the same as services/ai-service/app/mastery/model.py, so
the fitted file can be served as is (a test in this folder checks they agree).
"""

from __future__ import annotations

import numpy as np
from scipy.optimize import minimize

from data import DIFFICULTIES

# Served fit: guess and slip at most 0.3 (Corbett & Anderson-style bounds against BKT degeneracy,
# where a "learned" student guesses or slips half the time). On ASSISTments 2009 this costs about
# 0.001 AUC against the unbounded fit, whose guess and slip run into their ceilings.
BOUNDS = [(0.01, 0.99), (0.005, 0.6)] + [(0.01, 0.3)] * 3 + [(0.01, 0.3)] * 3
WIDE_BOUNDS = [(0.01, 0.99), (0.005, 0.6)] + [(0.01, 0.45)] * 3 + [(0.01, 0.45)] * 3
START = np.array([0.4, 0.1, 0.25, 0.2, 0.15, 0.1, 0.1, 0.1])
EPS = 1e-9
# Same bounds on P(L) as services/ai-service/app/mastery/model.py (P_MIN, P_MAX): without them a
# long run of correct answers rounds P(L) to exactly 1.0 and later wrong answers cannot lower it.
P_MIN, P_MAX = 1e-4, 1.0 - 1e-4


def unpack(theta: np.ndarray) -> tuple[float, float, np.ndarray, np.ndarray]:
    return theta[0], theta[1], np.asarray(theta[2:5]), np.asarray(theta[5:8])


def forward(theta: np.ndarray, arrays: dict, mcq_floor: float | None = None,
            p_init: float | None = None) -> np.ndarray:
    """P(correct) for every observed step, predicted before that step is seen (online).

    Without `mcq_floor` this is the fitted model. With it, it is the served model: MCQ steps get
    guess = max(guess, mcq_floor) and slip = min(slip, 0.99 - guess), as in
    `BktParams.emission`. `p_init` replaces the fitted prior (sensitivity check).
    """
    fitted_init, transit, guess, slip = unpack(theta)
    correct, diff, mask = arrays["correct"], arrays["difficulty"], arrays["mask"]
    n, length = correct.shape
    learned = np.full(n, np.clip(fitted_init if p_init is None else p_init, P_MIN, P_MAX))
    out = np.zeros((n, length))
    for t in range(length):
        live = mask[:, t]
        if not live.any():
            break
        g, s = guess[diff[:, t]], slip[diff[:, t]]
        if mcq_floor is not None:
            g = np.where(arrays["mcq"][:, t], np.maximum(g, mcq_floor), g)
            s = np.minimum(s, 0.99 - g)
        p_correct = learned * (1 - s) + (1 - learned) * g
        out[:, t] = p_correct
        c = correct[:, t] == 1
        hit = np.where(c, learned * (1 - s), learned * s)
        miss = np.where(c, (1 - learned) * g, (1 - learned) * (1 - g))
        posterior = hit / (hit + miss)  # > 0: P(L) is bounded and guess, slip >= 0.01
        updated = np.clip(posterior + (1 - posterior) * transit, P_MIN, P_MAX)
        learned = np.where(live, updated, learned)
    return out


def neg_log_likelihood(theta: np.ndarray, arrays: dict) -> float:
    p = np.clip(forward(theta, arrays), EPS, 1 - EPS)
    c, m = arrays["correct"], arrays["mask"]
    ll = np.where(c == 1, np.log(p), np.log(1 - p))
    return float(-(ll * m).sum() / m.sum())


def fit(arrays: dict, bounds: list = BOUNDS, start: np.ndarray = START) -> tuple[np.ndarray, float]:
    start = np.clip(start, [lo for lo, _ in bounds], [hi - 1e-3 for _, hi in bounds])
    result = minimize(neg_log_likelihood, start, args=(arrays,), method="L-BFGS-B", bounds=bounds,
                      options={"maxiter": 200})
    return result.x, float(result.fun)


def to_service_params(theta: np.ndarray, name: str, version: str, source: str) -> dict:
    p_init, transit, guess, slip = unpack(theta)
    return {
        "model": {"name": name, "version": version},
        "source": source,
        "p_init": round(float(p_init), 6),
        "p_transit": round(float(transit), 6),
        "emissions": {d: {"guess": round(float(guess[i]), 6), "slip": round(float(slip[i]), 6)}
                      for i, d in enumerate(DIFFICULTIES)},
        "guess_floor": {"mcq": 0.25, "true_false": 0.5},
    }


def observed_predictions(theta: np.ndarray, arrays: dict, **served) -> np.ndarray:
    """Predictions aligned with the row order used to build `arrays` (chain, pos).

    `served` is passed to `forward` (mcq_floor, p_init).
    """
    return forward(theta, arrays, **served)[arrays["chain"], arrays["pos"]]


def mastery_after(theta: np.ndarray, answers: list[int], difficulty: str = "medium", mcq: bool = True,
                  mcq_floor: float | None = None, p_init: float | None = None) -> float:
    """P(L) after a run of answers on one topic (1 = correct), with the served update."""
    fitted_init, transit, guess, slip = unpack(theta)
    i = DIFFICULTIES.index(difficulty)
    g, s = float(guess[i]), float(slip[i])
    if mcq and mcq_floor is not None:
        g = max(g, mcq_floor)
        s = min(s, 0.99 - g)
    learned = float(np.clip(fitted_init if p_init is None else p_init, P_MIN, P_MAX))
    for c in answers:
        hit, miss = (learned * (1 - s), (1 - learned) * g) if c else (learned * s, (1 - learned) * (1 - g))
        posterior = hit / (hit + miss)
        learned = float(np.clip(posterior + (1 - posterior) * transit, P_MIN, P_MAX))
    return learned
