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

## Metric (decision D8, to be agreed)

`hit@3` asks whether the weak topic is among the first 3 **distinct** topics of the list. Both
systems run at the **same** per-topic limit (2 or 3 items per weak topic). The old metric (the
weak topic among the first 3 *items*, each system at its shipped limit) rewarded the system that
spreads fewer items over more topics, not the one that ranks better. It is kept as `item_hit_at_3`
for reference only.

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
| Learning (BKT learners, 4–12) | 0.810 | 0.811 | +0.002 [+0.001, +0.003] | 0 of 5 |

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
- **Learning learners do not change this,** although they are generated with the served BKT
  parameters (the case most favourable to mastery): +0.001 over recent answers only. Both systems
  also put topics the learner has since mastered into the top 3 (26–28% of shown topics, against
  2–11% in the static scenarios), because errors made before learning stay in the window.
- **Cost of the sparse gain:** more strong topics in the top 3 (11.0% against 6.1%, seed 2026).
- When the weak topic shows in its own recent answers (at least 3, under 60% correct), both
  systems find it 98–100% of the time at equal limits.

The ranker's constants were fixed before any simulation and were not tuned on it.

## Correction to PR #34

PR #34 reported 0.521 → 0.792 (sparse), 0.806 → 0.888 (typical), 0.849 → 0.900 (rich) and
0.593 → 0.751 (close). It also said the ranker finds visible weak topics 91–99% of the time
against 72–94%. Those numbers used the item-level metric with each system at its own limit
(`rule_based/1` 3 items per topic, the ranker 2), so most of the gap came from the limits rather
than from ranking. At equal limits only the sparse gain remains (see above). PR #34 also said the
mastery signal adds little *because* the simulated knowledge is static. The learning scenario
shows it adds little with BKT learners too; the likely reason is that the ranker takes the lower of the
two estimates and the recent window already holds the same evidence.
