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
