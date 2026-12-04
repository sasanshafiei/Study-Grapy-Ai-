import random
import uuid
from collections import Counter

import simulate
from app.mastery import model as mastery_model


def test_core_rule_based_module_loads_unchanged():
    rules, Material = simulate.load_rule_based()
    assert rules.BASIS == "rule_based/1"
    topic = rules.TopicEvidence(uuid.uuid4(), "Kinetics", 3, 3, 0, (uuid.uuid4(),) * 3, None)
    out = rules.build([topic], {topic.topic_id: Material(uuid.uuid4(), "Notes", "class", 2)}, {}, True)
    assert [i["type"] for i in out["items"]] == ["review_topic", "class_material", "practice_quiz"]


def test_distinct_keeps_first_appearance_order():
    a, b, c = (uuid.UUID(int=i) for i in range(3))
    assert simulate.distinct([b, b, a, b, c, a]) == [b, a, c]


def test_both_systems_respect_the_same_per_topic_limit_and_the_shipped_one_is_restored():
    rules, Material = simulate.load_rule_based()
    params = mastery_model.load_params()
    rng = random.Random(5)
    learners = [simulate.make_learner(rng, simulate.SCENARIOS["typical (4-12 answers)"]) for _ in range(200)]
    for limit in (2, 3):
        for lr in learners:
            for topics in (simulate.rule_based_topics(lr, rules, Material, limit),
                           simulate.ranker_topics(lr, params, True, limit)):
                assert max(Counter(topics).values(), default=0) <= limit
    assert rules.PER_TOPIC == 3  # the module constant is put back after each call


def test_small_run_is_deterministic_and_contract_valid():
    first = simulate.run(learners=150, seed=11)
    assert first == simulate.run(learners=150, seed=11)  # ranker responses pass check_response inside run()
    assert set(first["settings"]) == set(simulate.SETTINGS)
    for setting in ("equal limit: 2 items per weak topic", "equal limit: 3 items per weak topic"):
        # At equal limits the ranker's clear gain is with sparse data (it reads 2 answers, rule_based/1
        # needs 3); with more data both are within each other's interval (results/simulated.json).
        sparse = first["settings"][setting]["sparse (2-5 answers per topic)"]
        assert sparse["ranker, recent answers + mastery"]["hit_at_3"] > sparse["rule_based/1 (core-api today)"]["hit_at_3"]


def test_mcnemar_paired_difference_and_holm():
    assert simulate.mcnemar_p(0, 0) == 1.0
    assert simulate.mcnemar_p(10, 0) == simulate.mcnemar_p(0, 10) == 2 / 2**10
    assert simulate.mcnemar_p(5, 5) == 1.0
    a = [True] * 30 + [False] * 10 + [True] * 50 + [False] * 10
    b = [False] * 30 + [True] * 10 + [True] * 50 + [False] * 10
    row = simulate.paired(a, b)
    assert (row["a_only"], row["b_only"], row["diff"]) == (30, 10, 0.2)
    assert row["ci95"][0] < 0.2 < row["ci95"][1] and row["p"] < 0.01
    assert simulate.holm([0.01, 0.04, 0.03]) == [0.03, 0.06, 0.06]


def test_bkt_learners_follow_the_scenario():
    params = mastery_model.load_params()
    scenario = simulate.SCENARIOS["learning (BKT learners, 4-12 answers)"]
    learners = [simulate.make_learner(random.Random(i), scenario, params) for i in range(400)]
    assert simulate.make_learner(random.Random(3), scenario, params).answers == learners[3].answers
    for lr in learners:
        assert len(lr.answers) == simulate.PRACTISED and all(4 <= len(a) <= 12 for a in lr.answers.values())
    learned = [lr.truth[lr.weak] > 0.5 for lr in learners]
    others = [lr.truth[t] > 0.5 for lr in learners for t in lr.answers if t != lr.weak]
    assert sum(learned) / len(learned) < 0.4 < 0.8 < sum(others) / len(others)


def test_paired_report_over_seeds():
    report = simulate.run_seeds(learners=60, first_seed=7, seeds=2)
    assert report["seeds"] == [7, 8]
    for settings in report["comparisons"].values():
        assert set(settings) == {s for s, limit in simulate.SETTINGS.items() if limit is not None}
        for scenarios in settings.values():
            assert set(scenarios) == set(simulate.SCENARIOS)
            for row in scenarios.values():
                assert len(row["diff_by_seed"]) == 2 and row["pooled"]["p"] <= row["pooled"]["p_holm"] <= 1.0
