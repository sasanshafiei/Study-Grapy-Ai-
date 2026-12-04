"""Simulated learners with one known weak topic: does the weak topic reach the top 3? (plan, Table 6)

Each learner has a course of 8 topics: 6 practised (one weak, five stronger) and 2 not practised.
Every practised topic has a true probability of a correct answer; answers are drawn from it and
interleaved in time. From those answers we build exactly what core-api would have:
- the evidence of the agreed studygraph.recommendations/1 (last <= 10 answers per topic and,
  in the "with predictions" condition, the served BKT mastery after all answers);
- the inputs of core-api's own rule_based/1 (services/core-api/app/dashboard/recommendations.py,
  loaded unchanged with a stand-in for its database-backed materials module).
Both systems see the same materials (class 80%, external 50% of topics) and quizzes are available.

A fair comparison needs the same number of items per weak topic: rule_based/1 gives each weak
topic up to 3 items, the ranker 2 (3 if only one topic is weak), so "the weak topic is among the
first 3 items" would favour whichever system shows more topics, not which ranks better. Both
systems therefore run at the SAME per-topic limit, 2 and 3 (rule_based/1 through its PER_TOPIC
constant, the ranker through its evaluation-only `per_topic` argument). The shipped settings are
reported too, for reference only.

Metrics per scenario, on the DISTINCT topics of the list in order of first appearance:
hit@3 = a weak topic is among the first 3 distinct topics (the plan's target), hit@1 = the
first topic is a weak one, empty = no recommendation at all, strong = share of the first 3
distinct topics that are strong (true P(correct) >= 0.75, a needless recommendation).
item_hit@3 (a weak topic among the first 3 ITEMS, the old metric) is kept for comparison.
"Visible" is the share of learners with a weak topic that shows in its own last <= 10 answers (at
least 3, under 60% correct); hit@3 is also reported for them, since no rule on answers can find the
rest. hit_at_3_by_chance is what 3 distinct topics drawn at random from the 8 would score with the
same weak topics; it rises with the number of weak topics. 95% Wilson intervals.
The ranker's constants were set before this simulation (0.6 from rule_based/1, the 0.65 prior from
ASSISTments) and were not tuned on it.

The first four scenarios have static knowledge: each topic keeps one true P(correct), and the
weak topic is the only one, and the lowest, by construction. The "learning" scenario draws answers
from BKT learners instead: each topic starts learned or not and may become learned after each
answer, and one topic is generated to start lower and learn slower. It uses the served guess/slip
parameters (but not the served prior or learning rate). There the ground truth is the FINAL state:
a topic's "true" P(correct) is that of its final state on a medium item, and the weak topics are
the practised topics still unlearned after the last answer. That can be none, one or several, and
need not include the topic generated to be weak (it may have been learned). Learners with no weak
topic left are left out of every hit metric (hit@3, hit@1, item_hit@3, visible) and counted in
learners_without_weak_topic; empty and strong use all learners.

Paired statistics (--seeds): every system sees the same learners, so systems are compared per
learner. For each pair of systems, scenario and equal limit: the difference in hit@3, a paired 95%
interval, and the exact McNemar test on the learners where only one system hits (learners with a
weak topic only; every system is scored on the same learners). Each seed is a
fresh population; the pooled test uses all seeds' learners and its p-values are Holm-adjusted over
the scenarios and limits of that pair.

    python simulate.py --learners 2000 --seed 2026 --out results/simulated.json
    python simulate.py --learners 2000 --seed 2026 --seeds 5 --paired-out results/paired_5seeds.json
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import random
import sys
import types
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "ai-service"))
from app.mastery import model as mastery_model  # noqa: E402
from app.recommendations import protocol, ranker  # noqa: E402

CE_RECOMMENDATIONS = ROOT / "services" / "core-api" / "app" / "dashboard" / "recommendations.py"
TOPICS, PRACTISED = 8, 6
STRONG_AT = 0.75
SHIPPED = "as shipped (rule_based/1: 3 per topic, ranker: 2, or 3 if one topic is weak)"
SETTINGS = {"equal limit: 2 items per weak topic": 2, "equal limit: 3 items per weak topic": 3, SHIPPED: None}
SCENARIOS = {
    # attempts per practised topic, true P(correct) of the weak topic and of the others
    "sparse (2-5 answers per topic)": {"attempts": (2, 5), "weak": (0.20, 0.45), "other": (0.60, 0.95)},
    "typical (4-12 answers)": {"attempts": (4, 12), "weak": (0.20, 0.45), "other": (0.60, 0.95)},
    "rich (10-30 answers)": {"attempts": (10, 30), "weak": (0.20, 0.45), "other": (0.60, 0.95)},
    "close (weak 0.30-0.50, others 0.55-0.80)": {"attempts": (4, 12), "weak": (0.30, 0.50), "other": (0.55, 0.80)},
    # BKT learners: P(learned) at the start and P(learning) after each answer, per topic
    "learning (BKT learners, 4-12 answers)": {"attempts": (4, 12), "learning": True,
                                              "weak": {"init": (0.02, 0.15), "transit": (0.00, 0.05)},
                                              "other": {"init": (0.50, 0.90), "transit": (0.10, 0.30)}},
}
RULE, RECENT, MASTERY = "rule_based/1 (core-api today)", "ranker, recent answers only", "ranker, recent answers + mastery"
PAIRS = [(MASTERY, RULE), (RECENT, RULE), (MASTERY, RECENT)]  # (a, b): a - b


def load_rule_based():
    """Import core-api's rule_based/1 unchanged; only its Material type is provided here."""
    package = types.ModuleType("ce_dashboard")
    package.__path__ = []
    materials = types.ModuleType("ce_dashboard.materials")

    @dataclass(frozen=True)
    class Material:
        document_id: uuid.UUID
        title: str
        origin: str
        chunks: int
        url: str | None = None
        licence: str | None = None
        provider: str | None = None

    materials.Material = Material
    sys.modules.update({"ce_dashboard": package, "ce_dashboard.materials": materials})
    spec = importlib.util.spec_from_file_location("ce_dashboard.recommendations", CE_RECOMMENDATIONS)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module, Material


@dataclass
class Learner:
    topics: list[uuid.UUID]
    weak: uuid.UUID  # the topic generated to be weak
    truth: dict[uuid.UUID, float]
    answers: dict[uuid.UUID, list[tuple[bool, str, datetime]]]  # correct, difficulty, time
    class_chunks: dict[uuid.UUID, int]
    external: set[uuid.UUID]
    targets: frozenset[uuid.UUID]  # the weak topics to find: {weak}, or the final unlearned ones (learning)


def make_learner(rng: random.Random, scenario: dict, params=None) -> Learner:
    topics = [uuid.UUID(int=rng.getrandbits(128), version=4) for _ in range(TOPICS)]
    practised = topics[:PRACTISED]
    weak = practised[0]
    if scenario.get("learning"):
        truth, answers, targets = _bkt_learner(rng, scenario, params or mastery_model.load_params(), practised, weak)
    else:
        truth = {t: rng.uniform(*scenario["other"]) for t in practised}
        truth[weak] = rng.uniform(*scenario["weak"])
        queue = [t for t in practised for _ in range(rng.randint(*scenario["attempts"]))]
        rng.shuffle(queue)
        answers = {t: [] for t in practised}
        for i, topic in enumerate(queue):
            answers[topic].append((rng.random() < truth[topic], rng.choice(("easy", "medium", "hard")),
                                   START + timedelta(minutes=3 * i)))  # fmt: skip
        targets = frozenset({weak})
    rng.shuffle(topics)  # nothing in the order reveals the weak topic
    class_chunks = {t: rng.randint(1, 20) for t in topics if rng.random() < 0.8}
    external = {t for t in topics if rng.random() < 0.5}
    return Learner(topics, weak, truth, answers, class_chunks, external, targets)


START = datetime(2026, 9, 1, tzinfo=timezone.utc)


def _bkt_learner(rng: random.Random, scenario: dict, params, practised: list[uuid.UUID], weak: uuid.UUID):
    """Answers from a BKT learner with the served guess/slip (multiple choice, the recorded difficulty).

    Returns the final-state truth, the answers, and the practised topics still unlearned at the end."""
    spec = {t: scenario["weak" if t == weak else "other"] for t in practised}
    transit = {t: rng.uniform(*spec[t]["transit"]) for t in practised}
    learned = {t: rng.random() < rng.uniform(*spec[t]["init"]) for t in practised}
    queue = [t for t in practised for _ in range(rng.randint(*scenario["attempts"]))]
    rng.shuffle(queue)
    answers: dict[uuid.UUID, list] = {t: [] for t in practised}
    for i, topic in enumerate(queue):
        difficulty = rng.choice(("easy", "medium", "hard"))
        e = params.emission("mcq", difficulty)
        correct = rng.random() < ((1.0 - e.slip) if learned[topic] else e.guess)
        answers[topic].append((correct, difficulty, START + timedelta(minutes=3 * i)))
        learned[topic] = learned[topic] or rng.random() < transit[topic]
    medium = params.emission("mcq", "medium")
    truth = {t: (1.0 - medium.slip) if learned[t] else medium.guess for t in practised}
    return truth, answers, frozenset(t for t in practised if not learned[t])


def ranker_request(learner: Learner, params, with_predictions: bool) -> dict:
    evidence, candidates = [], []
    for topic, answers in learner.answers.items():
        last = answers[-protocol.RECENT_WINDOW:]
        evidence.append({"evidence_id": f"r{len(evidence)}", "kind": "recent_window", "topic_id": str(topic),
                         "window": len(last), "correct": sum(a[0] for a in last)})  # fmt: skip
        if with_predictions:
            p = params.p_init
            for correct, difficulty, _ in answers:
                p = mastery_model.update(params, p, "mcq", difficulty, correct)
            evidence.append({"evidence_id": f"p{len(evidence)}", "kind": "prediction", "topic_id": str(topic),
                             "mastery": round(p, 6), "model_version": params.version,
                             "through_seq": len(answers), "next_review_at": None})  # fmt: skip
    for topic in sorted(learner.topics, key=lambda t: (-learner.class_chunks.get(t, 0), str(t))):
        kinds = ["review_topic"] + (["class_material"] if topic in learner.class_chunks else [])
        kinds += ["practice_quiz"] + (["external_resource"] if topic in learner.external else [])
        for kind in kinds:
            cand = {"candidate_id": f"c{len(candidates)}", "type": kind, "topic_id": str(topic)}
            if kind in protocol.DOCUMENT_TYPES:
                cand["document_id"] = str(uuid.uuid5(topic, kind))
            candidates.append(cand)
    return protocol.validate_request({
        "protocol": protocol.PROTOCOL, "request_id": str(uuid.UUID(int=len(candidates), version=4)),
        "learner_ref": "0" * 64, "course_ref": "1" * 64, "max_items": 6, "evidence": evidence,
        "candidates": candidates,
    })  # fmt: skip


def ranker_topics(learner: Learner, params, with_predictions: bool, per_topic: int | None) -> list[uuid.UUID]:
    req = ranker_request(learner, params, with_predictions)
    res = ranker.build_response(req, params, per_topic)
    protocol.check_response(req, res, ranker.MODEL_NAME, ranker.MODEL_VERSION)  # every response is contract-valid
    topic = {c["candidate_id"]: uuid.UUID(c["topic_id"]) for c in req["candidates"]}
    return [topic[item["candidate_id"]] for item in res["items"]]


def rule_based_topics(learner: Learner, rules, Material, per_topic: int | None) -> list[uuid.UUID]:
    shipped = rules.PER_TOPIC
    rules.PER_TOPIC = shipped if per_topic is None else per_topic  # build() reads the module constant
    try:
        return _rule_based_topics(learner, rules, Material)
    finally:
        rules.PER_TOPIC = shipped


def _rule_based_topics(learner: Learner, rules, Material) -> list[uuid.UUID]:
    evidence = []
    for topic in learner.topics:
        answers = learner.answers.get(topic, [])
        last = answers[-rules.WINDOW:]
        evidence.append(rules.TopicEvidence(
            topic_id=topic, name=f"Topic {str(topic)[:8]}", attempts=len(answers), recent_n=len(last),
            recent_correct=sum(a[0] for a in last), recent_attempt_ids=tuple(uuid.uuid4() for _ in last),
            last_attempt_at=last[-1][2] if last else None,
        ))  # fmt: skip
    class_docs = {t: Material(uuid.uuid5(t, "class"), "Class notes", "class", n) for t, n in learner.class_chunks.items()}
    external = {t: Material(uuid.uuid5(t, "ext"), "Page", "external", 1, "https://example.org/p", "CC BY 4.0", "OpenStax")
                for t in learner.external}  # fmt: skip
    out = rules.build(evidence, class_docs, external, quiz_available=True)
    return [uuid.UUID(item["topic_id"]) for item in out["items"]]


def wilson(hits: int, n: int) -> list[float]:
    if n == 0:
        return [0.0, 0.0]
    z, p = 1.96, hits / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return [round(centre - half, 4), round(centre + half, 4)]


def observably_weak(learner: Learner) -> bool:
    """A weak topic's last <= 10 answers show it: at least 3 answers, under 60% correct."""
    for topic in learner.targets:
        last = learner.answers[topic][-protocol.RECENT_WINDOW:]
        if len(last) >= 3 and sum(a[0] for a in last) / len(last) < 0.6:
            return True
    return False


def hit(learner: Learner, topics: list[uuid.UUID]) -> bool:
    """A weak topic is among the first 3 distinct topics (hit@3)."""
    return not learner.targets.isdisjoint(distinct(topics)[:3])


def chance_hit(learner: Learner) -> float:
    """hit@3 of 3 distinct topics drawn at random from the course, for this learner's weak topics."""
    return 1.0 - math.comb(TOPICS - len(learner.targets), 3) / math.comb(TOPICS, 3)


def distinct(topics: list[uuid.UUID]) -> list[uuid.UUID]:
    """Topics in order of first appearance (an item list repeats a topic once per item)."""
    return list(dict.fromkeys(topics))


def score(results: list[tuple[Learner, list[uuid.UUID]]]) -> dict:
    """Hit metrics over the learners with a weak topic; empty and strong over all learners."""
    n = len(results)
    first3 = [(lr, distinct(topics)[:3]) for lr, topics in results]
    empty = sum(not top for _, top in first3)
    shown = [(lr, t) for lr, top in first3 for t in top]
    strong = sum(lr.truth.get(t, 0.0) >= STRONG_AT for lr, t in shown)
    scored = [(lr, topics, top) for (lr, topics), (_, top) in zip(results, first3) if lr.targets]
    m = len(scored)
    hit3 = sum(not lr.targets.isdisjoint(top) for lr, _, top in scored)
    hit1 = sum(bool(top) and top[0] in lr.targets for lr, _, top in scored)
    item_hit3 = sum(not lr.targets.isdisjoint(topics[:3]) for lr, topics, _ in scored)
    visible = [(lr, top) for lr, _, top in scored if observably_weak(lr)]
    hit3_visible = sum(not lr.targets.isdisjoint(top) for lr, top in visible)

    def share(k: int, total: int) -> float | None:
        return round(k / total, 4) if total else None

    return {"learners": n, "learners_without_weak_topic": n - m, "learners_scored": m,
            "weak_topics_per_scored_learner": share(sum(len(lr.targets) for lr, _, _ in scored), m),
            "hit_at_3": share(hit3, m), "hit_at_3_ci95": wilson(hit3, m),
            "hit_at_3_by_chance": share(round(sum(chance_hit(lr) for lr, _, _ in scored), 6), m),
            "hit_at_1": share(hit1, m), "empty": round(empty / n, 4),
            "strong_topic_share_of_top3": round(strong / len(shown), 4) if shown else 0.0,
            "item_hit_at_3": share(item_hit3, m),
            "observably_weak_share": share(len(visible), m),
            "hit_at_3_when_observably_weak": share(hit3_visible, len(visible))}  # fmt: skip


def evaluate(learners: int, seed: int) -> tuple[dict, dict]:
    """The report, and per learner with a weak topic whether each system put one in its first 3 distinct topics."""
    params = mastery_model.load_params()
    rules, Material = load_rule_based()
    report = {"seed": seed, "learners_per_scenario": learners,
              "target": "a weak topic among the first 3 distinct topics (hit_at_3); learning scenario: "
                        "the weak topics are those still unlearned at the end",
              "ranker": f"{ranker.MODEL_NAME} {ranker.MODEL_VERSION}", "mastery_params": params.version,
              "settings": {}}  # fmt: skip
    hits: dict = {}
    populations = {}
    for s, (name, scenario) in enumerate(SCENARIOS.items()):
        rng = random.Random(seed * 1000 + s)
        populations[name] = [make_learner(rng, scenario, params) for _ in range(learners)]
    for setting, limit in SETTINGS.items():
        report["settings"][setting], hits[setting] = {}, {}
        for name, population in populations.items():
            lists = {RULE: [rule_based_topics(lr, rules, Material, limit) for lr in population],
                     RECENT: [ranker_topics(lr, params, False, limit) for lr in population],
                     MASTERY: [ranker_topics(lr, params, True, limit) for lr in population]}  # fmt: skip
            report["settings"][setting][name] = {system: score(list(zip(population, out))) for system, out in lists.items()}
            hits[setting][name] = {system: [hit(lr, topics) for lr, topics in zip(population, out) if lr.targets]
                                   for system, out in lists.items()}  # fmt: skip
    return report, hits


def run(learners: int, seed: int) -> dict:
    return evaluate(learners, seed)[0]


def mcnemar_p(a_only: int, b_only: int) -> float:
    """Exact two-sided McNemar test: under no difference, the discordant learners split 50/50."""
    n = a_only + b_only
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(a_only, b_only) + 1))
    return min(1.0, 2 * tail / 2**n)


def paired(a: list[bool], b: list[bool]) -> dict:
    """hit@3 of a minus that of b on the same learners, a paired 95% interval and McNemar's p."""
    n = len(a)
    assert len(b) == n, "paired vectors must cover the same learners"
    if n == 0:
        return {"learners": 0, "diff": 0.0, "ci95": [0.0, 0.0], "a_only": 0, "b_only": 0, "p": 1.0}
    a_only = sum(x and not y for x, y in zip(a, b))
    b_only = sum(y and not x for x, y in zip(a, b))
    diff = (a_only - b_only) / n
    half = 1.96 * math.sqrt(max(0.0, (a_only + b_only) / n - diff * diff) / n)
    return {"learners": n, "diff": round(diff, 4), "ci95": [round(diff - half, 4), round(diff + half, 4)],
            "a_only": a_only, "b_only": b_only, "p": mcnemar_p(a_only, b_only)}  # fmt: skip


def holm(pvalues: list[float]) -> list[float]:
    order = sorted(range(len(pvalues)), key=pvalues.__getitem__)
    adjusted, running = [0.0] * len(pvalues), 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (len(pvalues) - rank) * pvalues[i]))
        adjusted[i] = running
    return adjusted


def run_seeds(learners: int, first_seed: int, seeds: int) -> dict:
    """Each seed a fresh population; per-seed and pooled paired comparisons at the equal limits."""
    per_seed = [evaluate(learners, first_seed + k) for k in range(seeds)]
    equal = [s for s, limit in SETTINGS.items() if limit is not None]
    out = {"seeds": [first_seed + k for k in range(seeds)], "learners_per_scenario": learners,
           "metric": "hit_at_3 (a weak topic among the first 3 distinct topics; learners with a weak topic only)",
           "test": "exact McNemar, two-sided; pooled p Holm-adjusted per pair over scenarios x limits; 0.0 = below 1e-300",
           "comparisons": {}}  # fmt: skip
    for a, b in PAIRS:
        rows = {}
        for setting in equal:
            for name in SCENARIOS:
                per = [paired(h[setting][name][a], h[setting][name][b]) for _, h in per_seed]
                pooled = paired(sum((h[setting][name][a] for _, h in per_seed), []),
                                sum((h[setting][name][b] for _, h in per_seed), []))  # fmt: skip
                hit3 = {s: [r["settings"][setting][name][s]["hit_at_3"] for r, _ in per_seed] for s in (a, b)}
                rows[(setting, name)] = {
                    "learners_by_seed": [p["learners"] for p in per],
                    "hit_at_3_by_seed": hit3, "diff_by_seed": [p["diff"] for p in per],
                    "seeds_a_better_p05": sum(p["diff"] > 0 and p["p"] < 0.05 for p in per),
                    "seeds_b_better_p05": sum(p["diff"] < 0 and p["p"] < 0.05 for p in per),
                    "pooled": pooled,
                }
        for row, adj in zip(rows.values(), holm([r["pooled"]["p"] for r in rows.values()])):
            row["pooled"]["p_holm"] = adj
        out["comparisons"][f"{a} vs {b}"] = {
            setting: {name: rows[(setting, name)] for name in SCENARIOS} for setting in equal}
    return out


def print_paired(report: dict) -> None:
    for key, settings in report["comparisons"].items():
        print(f"\n== {key}: hit@3 difference, pooled over seeds {report['seeds']}")
        print(f"{'limit':40} {'scenario':40} {'diff':>7} {'95% CI':>17} {'p_holm':>9} {'seeds +/-':>9}")
        for setting, scenarios in settings.items():
            for name, row in scenarios.items():
                p = row["pooled"]
                ci = f"{p['ci95'][0]:+.3f}..{p['ci95'][1]:+.3f}"
                p_holm = f"{p['p_holm']:9.2g}" if p["p_holm"] > 0 else "  <1e-300"  # below float range
                print(f"{setting:40} {name:40} {p['diff']:+7.3f} {ci:>17} {p_holm} "
                      f"{row['seeds_a_better_p05']:>4}/{row['seeds_b_better_p05']:<4}")  # fmt: skip


def print_table(report: dict) -> None:
    for setting, scenarios in report["settings"].items():
        print(f"\n== {setting}")
        print(f"{'scenario':44} {'system':34} {'scored':>6} {'hit@3':>7} {'95% CI':>15} {'chance':>7} {'hit@1':>7}"
              f" {'empty':>7} {'strong':>7} {'item@3':>7} {'visible':>8} {'hit@3|vis':>9}")
        for name, systems in scenarios.items():
            for system, m in systems.items():
                if not m["learners_scored"]:
                    print(f"{name:44} {system:34} {0:6d}  no learner with a weak topic")
                    continue
                ci = f"{m['hit_at_3_ci95'][0]:.3f}-{m['hit_at_3_ci95'][1]:.3f}"
                vis = m["hit_at_3_when_observably_weak"]
                print(f"{name:44} {system:34} {m['learners_scored']:6d} {m['hit_at_3']:7.3f} {ci:>15} "
                      f"{m['hit_at_3_by_chance']:7.3f} {m['hit_at_1']:7.3f} {m['empty']:7.3f} "
                      f"{m['strong_topic_share_of_top3']:7.3f} {m['item_hit_at_3']:7.3f} "
                      f"{m['observably_weak_share']:8.3f} {'-' if vis is None else f'{vis:9.3f}':>9}")  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--learners", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--seeds", type=int, default=0, help="also compare systems over this many seeds")
    parser.add_argument("--paired-out", type=Path)
    args = parser.parse_args()
    report = run(args.learners, args.seed)
    print_table(report)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.seeds:
        paired_report = run_seeds(args.learners, args.seed, args.seeds)
        print_paired(paired_report)
        if args.paired_out:
            args.paired_out.parent.mkdir(parents=True, exist_ok=True)
            args.paired_out.write_text(json.dumps(paired_report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
