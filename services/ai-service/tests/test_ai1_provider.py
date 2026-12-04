from __future__ import annotations

import hashlib
import importlib
import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

SERVICE = Path(__file__).resolve().parents[1]
ROOT = SERVICE.parents[1]
FIXTURES = ROOT / "contracts" / "fixtures"
TOKEN = "ai1-test-service-credential-0000000001"

if str(SERVICE) not in sys.path:
    sys.path.insert(0, str(SERVICE))


def _fresh_ai1_app(monkeypatch):
    monkeypatch.setenv("AI_SERVICE_TOKEN", TOKEN)
    monkeypatch.setenv("AI1_PROVIDER", "real")
    monkeypatch.setenv("MASTERY_PROVIDER", "fixture")
    for name in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[name]
    return importlib.import_module("app.main").app


def _headers(protocol: str, extra: dict | None = None) -> dict:
    h = {"Authorization": f"Bearer {TOKEN}", "X-StudyGraph-Protocol": protocol}
    if extra:
        h.update(extra)
    return h


def test_chunking_and_rrf():
    from app.ai1.chunking import chunk_section
    from app.ai1.retrieval import apply_quota, rrf

    chunks = chunk_section("First paragraph.\n\nSecond paragraph with more words.", max_words=5, overlap=1)
    assert len(chunks) >= 2

    h1 = {"id": "1", "origin": "class", "content": "a", "score": 0.0}
    h2 = {"id": "2", "origin": "external", "content": "b", "score": 0.0}
    fused = rrf([(1.5, [h1, h2]), (1.0, [h2])])
    assert fused[0]["id"] == "1"

    chosen = apply_quota(fused, keep=2, min_class=1, max_external=1)
    assert [c["id"] for c in chosen] == ["1", "2"]


def test_ai1_real_routes_contract(monkeypatch):
    app = _fresh_ai1_app(monkeypatch)
    from app.ai1 import answer, indexing, llm, questions

    monkeypatch.setattr(indexing, "embed_passages", lambda texts: [[0.1] * 384 for _ in texts])

    class DummyCursor:
        def executemany(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    class DummyResult:
        def fetchall(self):
            return []

    class DummyConn:
        def execute(self, *args, **kwargs):
            return DummyResult()

        def cursor(self):
            return DummyCursor()

        def transaction(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    class DummyPool:
        def connection(self):
            return DummyConn()

    monkeypatch.setattr(indexing, "get_pool", lambda: DummyPool())
    monkeypatch.setattr(questions, "get_pool", lambda: DummyPool())

    with TestClient(app) as client:
        r = client.get("/health")
        assert r.status_code == 200
        assert set(r.json()["real_profiles"]) == {"index", "chat", "quiz"}

        idx_fx = json.loads((FIXTURES / "index.json").read_text())
        req = idx_fx["request"]
        r = client.post(
            "/ai/v1/index/documents",
            json=req,
            headers=_headers("studygraph.index/1", {"Idempotency-Key": req["idempotency_key"]}),
        )
        assert r.status_code == 200
        assert r.json()["chunk_count"] == 2

        monkeypatch.setattr(
            answer,
            "retrieve",
            lambda *a, **kw: {
                "hits": [
                    {
                        "id": "00000000-0000-0000-0000-000000000003",
                        "document_id": "00000000-0000-0000-0000-000000000002",
                        "origin": "class",
                        "content": "A catalyst lowers the activation energy of a reaction.",
                        "locator": {"page": 1},
                        "title": "Cinétique",
                        "url": None,
                        "licence": None,
                        "score": 0.95,
                    }
                ],
                "confidence": 0.95,
                "used_web": False,
            },
        )
        monkeypatch.setattr(answer, "topics_for_chunks", lambda ids: ["00000000-0000-0000-0000-000000000004"])
        monkeypatch.setattr(answer, "rerank_scores", lambda q, texts: [0.95 for _ in texts])
        monkeypatch.setattr(
            answer,
            "complete",
            lambda *a, **kw: llm.LLMResult("A catalyst lowers the activation energy of a reaction. [1]", 10, 10, 5),
        )

        chat_fx = json.loads((FIXTURES / "chat.json").read_text())
        r = client.post("/ai/v1/chat/answer", json=chat_fx["request"], headers=_headers("studygraph.chat/1"))
        assert r.status_code == 200
        assert r.json()["grounded"] is True
