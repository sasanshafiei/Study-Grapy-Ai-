# AI-1 retrieval evaluation (real models: intfloat/multilingual-e5-small, cross-encoder/ms-marco-MiniLM-L-6-v2@233902d25c44)

| mode | scope | P@3 | Hit@3 | R@5 | MRR | n |
|---|---|---|---|---|---|---|
| dense | all | 0.300 | 0.900 | 0.900 | 0.806 | 20 |
| dense | class | 0.333 | 1.000 | 1.000 | 0.906 | 16 |
| dense | external | 0.167 | 0.500 | 0.500 | 0.406 | 4 |
| sparse | all | 0.100 | 0.300 | 0.300 | 0.225 | 20 |
| sparse | class | 0.125 | 0.375 | 0.375 | 0.281 | 16 |
| sparse | external | 0.000 | 0.000 | 0.000 | 0.000 | 4 |
| hybrid | all | 0.267 | 0.800 | 0.800 | 0.775 | 20 |
| hybrid | class | 0.333 | 1.000 | 1.000 | 0.969 | 16 |
| hybrid | external | 0.000 | 0.000 | 0.000 | 0.000 | 4 |
| hybrid_rerank | all | 0.150 | 0.450 | 0.500 | 0.379 | 20 |
| hybrid_rerank | class | 0.167 | 0.500 | 0.500 | 0.438 | 16 |
| hybrid_rerank | external | 0.083 | 0.250 | 0.500 | 0.146 | 4 |

| mode | latency p50 (ms) | latency p95 (ms) |
|---|---|---|
| dense | 21.55 | 30.6 |
| sparse | 21.35 | 27.68 |
| hybrid | 21.5 | 27.83 |
| hybrid_rerank | 197.59 | 244.74 |

Abstention: best AI1_MIN_RERANK_SCORE candidate -6.4462 (balanced accuracy 0.525).
