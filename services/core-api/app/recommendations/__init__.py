"""AI recommendation ranking (studygraph.recommendations/1, decision 0003 D5): the CE adapter.

`protocol.py` is a byte-identical copy of AI-2's validator (services/ai-service/app/recommendations/
protocol.py; parity is tested in contracts/tests). `client.py` is the HTTP client, `adapter.py` builds
the candidates and evidence, validates the reply and renders `model_ranked/1`. See
docs/ai-recommendations-contract.md and docs/dashboard-api.md.
"""
