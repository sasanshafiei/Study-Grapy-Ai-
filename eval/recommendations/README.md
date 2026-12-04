# Recommendation evaluation: simulated learners (plan, Table 6)

The question is whether the weak topic reaches the top 3 recommendations. The simulation compares
core-api's `rule_based/1` (CE's file, loaded unchanged) with the AI-2 ranker `studygraph-rank`
0.1.0. It tests the ranker twice: with recent answers only, and with recent answers plus the
served BKT mastery. How learners are generated and how the metrics are defined is in the
docstring of [`simulate.py`](simulate.py).

```sh
python simulate.py --learners 2000 --seed 2026 --out results/simulated.json
python simulate.py --learners 2000 --seed 2026 --seeds 5 --paired-out results/paired_5seeds.json
python -m pytest -q   # also runs in CI (ai-tests.yml)
```

## Metric (decision D8, agreed by CE-1 and AI-2: [decision 0003](../../docs/decisions/0003-recommendations-metric-retention.md))

`hit@3` asks whether a weak topic is among the first 3 **distinct** topics of the list. Both
systems run at the **same** per-topic limit (2 or 3 items per weak topic). The old metric (the
weak topic among the first 3 *items*, each system at its shipped limit) rewarded the system that
spreads fewer items over more topics, not the one that ranks better. It is kept as `item_hit_at_3`
for reference only.

**Which topics are weak.** In the four static scenarios, the topic generated to be weak; it is the
only weak topic and the lowest by construction. In the learning scenario, the practised topics
still unlearned after the learner's last answer (the final state). That can be several topics, or
none: learners with no weak topic left are left out of every hit metric and counted in
`learners_without_weak_topic`. `empty` and `strong` still use all learners. `hit_at_3_by_chance`
is what 3 random distinct topics would score for the same learners (0.375 with one weak topic out
of 8).

## Results

Equal limit of 2 items per weak topic. Each row has 2,000 learners for each of 5 seeds
(2026–2030). Paired differences pool all 10,000 learners and use the exact McNemar test,
Holm-adjusted.

| Scenario | `rule_based/1` | Ranker, recent + mastery | Difference [95% CI] | Seeds where the ranker is better (p < 0.05) |
| --- | --- | --- | --- | --- |
| Sparse (2–5 answers per topic) | 0.607 | 0.826 | **+0.219** [+0.210, +0.227] | 5 of 5 |
| Typical (4–12) | 0.900 | 0.902 | +0.003 [+0.002, +0.004] | 2 of 5 |
| Rich (10–30) | 0.905 | 0.912 | +0.007 [+0.006, +0.009] | 5 of 5 |
| Weak topic close to the others | 0.800 | 0.801 | +0.001 [−0.001, +0.003] | 0 of 5 |
| Learning (BKT learners, 4–12): 8,225 of 10,000 learners with a weak topic left | 0.967 | 0.968 | +0.001 [+0.000, +0.002] | 0 of 5 |

The limit of 3 gives the same picture: sparse +0.200, rich +0.008, and everything else within
±0.003 (`results/paired_5seeds.json`).

What the numbers support:

- **The one material gain is with sparse data, and it comes from the recent-answer rule.** The
  ranker reads a topic from 2 answers; `rule_based/1` needs 3. With recent answers only, the
  ranker gains the same +0.217. In every other scenario its difference from `rule_based/1` is 0.000 at limit 2 (at most ±0.001 at limit 3).
- **The mastery signal adds under 1 percentage point.** Its clearest effect is in the rich
  scenario (+0.007, 5 of 5 seeds). There BKT still sees answers older than the last-10 window
  that both rules use. With 10,000 paired learners, differences this small reach significance,
  but they are not practically important.
- **Learning scenario, scored on the final state.** 1,775 of the 10,000 learners have learned
  every practised topic by the end and are left out; the others have 1.3 weak topics on average.
  All three systems find a weak topic 96–97% of the time, against 0.46 for 3 random topics. Over
  recent answers only, the mastery signal adds +0.001 at limit 2 and +0.002 at limit 3 (Holm
  p = 0.023 and 0.006; significant in 0 and 1 of 5 seeds). The scenario uses the served guess and
  slip but not the served prior or learning rate, so it shows nothing about real learners. Both
  systems also put topics the learner has since learned into the top 3 (26–28% of shown topics,
  against 2–11% in the static scenarios), probably because errors made before learning stay in
  the recent window.
- **Cost of the sparse gain:** more strong topics in the top 3 (11.0% against 6.1%, seed 2026).
- When a weak topic shows in its own recent answers (at least 3, under 60% correct), every system
  finds one at least 98% of the time at limit 2 and at least 92% at limit 3 (lowest in the close
  scenario; seed 2026).

The ranker's constants were fixed before any simulation and were not tuned on it.

## Correction: learning-scenario ground truth (2026-12-04)

The first version of this PR scored the learning scenario against the topic generated to be weak.
Over the 10,000 learners (seeds 2026–2030), that topic had been learned by the end for 24.6%,
another topic was still unlearned for 28.3%, and the topic was not strictly the weakest for 46.0%.
The learning row now uses the final state (see "Which topics are weak"); it was 0.810 against
0.811 and is now 0.967 against 0.968. The static scenarios are unaffected and every one of their
numbers is identical. Two of their Holm-adjusted p-values moved slightly, because the learning
rows are in the same Holm family.

## Correction to PR #34

PR #34 reported 0.521 → 0.792 (sparse), 0.806 → 0.888 (typical), 0.849 → 0.900 (rich) and
0.593 → 0.751 (close). It also said the ranker finds visible weak topics 91–99% of the time
against 72–94%. Those numbers used the item-level metric with each system at its own limit
(`rule_based/1` 3 items per topic, the ranker 2), so most of the gap came from the limits rather
than from ranking. At equal limits only the sparse gain remains (see above). PR #34 also said the
mastery signal adds little *because* the simulated knowledge is static. In the learning scenario,
scored on the final state, the mastery signal also adds only +0.001 to +0.002. That is one
simulated scenario, and why the effect is small has not been tested. One possibility is that the
ranker takes the lower of the two estimates and the recent window already holds most of the same
evidence.
