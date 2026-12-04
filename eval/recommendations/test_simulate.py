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
                assert sum(row["learners_by_seed"]) == row["pooled"]["learners"] <= 2 * 60


def test_static_scenarios_score_the_one_generated_weak_topic():
    rng = random.Random(21)
    for name, scenario in simulate.SCENARIOS.items():
        if scenario.get("learning"):
            continue
        for lr in (simulate.make_learner(rng, scenario) for _ in range(200)):
            assert lr.targets == {lr.weak}
            assert all(lr.truth[lr.weak] < p for t, p in lr.truth.items() if t != lr.weak), name


def test_learning_scenario_scores_the_topics_unlearned_at_the_end():
    params = mastery_model.load_params()
    medium = params.emission("mcq", "medium")
    scenario = simulate.SCENARIOS["learning (BKT learners, 4-12 answers)"]
    learners = [simulate.make_learner(random.Random(i), scenario, params) for i in range(1000)]
    for lr in learners:
        assert lr.targets == {t for t, p in lr.truth.items() if p == medium.guess}
        assert lr.targets <= set(lr.answers)  # only practised topics can be weak
    # The regression: the topic generated to be weak is often learned by the end, other topics
    # often are not, and some learners have nothing left to find.
    assert sum(lr.weak not in lr.targets for lr in learners) > 100
    assert sum(len(lr.targets - {lr.weak}) > 0 for lr in learners) > 100
    assert sum(not lr.targets for lr in learners) > 10


def _learner(targets, truth):
    topics = list(truth)
    answers = {t: [(False, "medium", simulate.START)] * 3 for t in topics}
    return simulate.Learner(topics, topics[0], truth, answers, {}, set(), frozenset(targets))


def test_score_uses_any_weak_topic_and_leaves_out_learners_without_one():
    a, b, c, d = (uuid.UUID(int=i) for i in range(1, 5))
    truth = {a: 0.25, b: 0.25, c: 0.81, d: 0.81}
    two_weak = _learner({a, b}, truth)
    none_left = _learner(set(), {a: 0.81, b: 0.81, c: 0.81, d: 0.81})
    m = simulate.score([(two_weak, [c, c, b, a]), (none_left, [a, b, c])])
    assert (m["learners"], m["learners_scored"], m["learners_without_weak_topic"]) == (2, 1, 1)
    assert m["hit_at_3"] == 1.0 and m["hit_at_1"] == 0.0  # b is the 2nd distinct topic; c is not weak
    assert m["item_hit_at_3"] == 1.0  # the third item is b
    assert m["weak_topics_per_scored_learner"] == 2.0
    assert m["hit_at_3_by_chance"] == round(1 - 20 / 56, 4)  # 3 of 8 topics at random, 2 weak
    assert m["strong_topic_share_of_top3"] == round(4 / 6, 4)  # c of [c, b, a]; all of [a, b, c] (none left)
    e = uuid.UUID(int=5)  # a topic that was not practised
    assert simulate.hit(two_weak, [c, c, c, a])  # a is the 2nd distinct topic, though the 4th item
    assert not simulate.hit(two_weak, [c, d, e, a])  # a is only the 4th distinct topic
    empty = simulate.score([(none_left, [a])])
    assert empty["learners_scored"] == 0 and empty["hit_at_3"] is None and empty["hit_at_3_ci95"] == [0.0, 0.0]


def test_paired_vectors_cover_the_same_learners_with_a_weak_topic():
    _, hits = simulate.evaluate(learners=120, seed=3)
    rng = random.Random(3 * 1000 + list(simulate.SCENARIOS).index("learning (BKT learners, 4-12 answers)"))
    params = mastery_model.load_params()
    scenario = simulate.SCENARIOS["learning (BKT learners, 4-12 answers)"]
    expected = sum(bool(simulate.make_learner(rng, scenario, params).targets) for _ in range(120))
    for setting in hits.values():
        for name, systems in setting.items():
            lengths = {len(v) for v in systems.values()}
            assert len(lengths) == 1
            if name.startswith("learning"):
                assert lengths == {expected} and expected < 120
            else:
                assert lengths == {120}
    assert simulate.paired([], []) == {"learners": 0, "diff": 0.0, "ci95": [0.0, 0.0], "a_only": 0, "b_only": 0, "p": 1.0}
