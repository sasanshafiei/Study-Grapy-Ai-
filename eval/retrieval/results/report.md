# AI-1 retrieval evaluation (real models: intfloat/multilingual-e5-small, cross-encoder/ms-marco-MiniLM-L-6-v2@233902d25c44)

| mode | scope | P@3 | Hit@3 | R@5 | MRR | n |
|---|---|---|---|---|---|---|
| dense | all | 0.333 | 1.000 | 1.000 | 0.964 | 60 |
| dense | class | 0.333 | 1.000 | 1.000 | 0.963 | 40 |
| dense | external | 0.333 | 1.000 | 1.000 | 0.967 | 20 |
| sparse | all | 0.333 | 1.000 | 1.000 | 0.936 | 60 |
| sparse | class | 0.333 | 1.000 | 1.000 | 0.929 | 40 |
| sparse | external | 0.333 | 1.000 | 1.000 | 0.950 | 20 |
| hybrid | all | 0.261 | 0.783 | 0.833 | 0.758 | 60 |
| hybrid | class | 0.333 | 1.000 | 1.000 | 0.958 | 40 |
| hybrid | external | 0.117 | 0.350 | 0.500 | 0.356 | 20 |
| hybrid_rerank | all | 0.333 | 1.000 | 1.000 | 0.983 | 60 |
| hybrid_rerank | class | 0.333 | 1.000 | 1.000 | 0.975 | 40 |
| hybrid_rerank | external | 0.333 | 1.000 | 1.000 | 1.000 | 20 |

| mode | latency p50 (ms) | latency p95 (ms) |
|---|---|---|
| dense | 11.23 | 13.45 |
| sparse | 11.17 | 13.39 |
| hybrid | 11.19 | 13.42 |
| hybrid_rerank | 77.23 | 84.88 |

Abstention: best AI1_MIN_RERANK_SCORE candidate -0.7109 (balanced accuracy 1.0).
