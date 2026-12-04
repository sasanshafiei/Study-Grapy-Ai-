"""A FastAPI app with the real AI-1 routes and injected fakes (no models, database or network)."""

from __future__ import annotations

import importlib

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ai1_fakes import DbReader, FakeDatabase, FakeDocument, FakeWriter, HashEmbedder, LexicalReranker

TOKEN = "ai1-test-service-credential-00000000001"
COURSE = "00000000-0000-4000-8000-0000000000c1"
OTHER_COURSE = "00000000-0000-4000-8000-0000000000c2"
CLASS_DOC = "00000000-0000-4000-8000-0000000000d1"
EXTERNAL_DOC = "00000000-0000-4000-8000-0000000000d2"
OTHER_DOC = "00000000-0000-4000-8000-0000000000d3"
TOPIC_PHOTO = "00000000-0000-4000-8000-0000000000a1"
TOPIC_RESP = "00000000-0000-4000-8000-0000000000a2"

CLASS_PAGES = [
    (1, "Photosynthesis converts light energy into chemical energy. It takes place in the chloroplasts of plant "
        "cells. Chlorophyll absorbs mostly red and blue light."),
    (2, "The light-dependent reactions occur in the thylakoid membranes. They split water and release oxygen as "
        "a by-product. The Calvin cycle uses ATP and NADPH to fix carbon dioxide into sugar."),
    (3, "Cellular respiration releases the energy stored in glucose. Glycolysis happens in the cytoplasm and "
        "yields 2 ATP per glucose molecule. The Krebs cycle takes place in the mitochondrial matrix."),
]
EXTERNAL_SECTIONS = [
    (None, "Plants are photosynthetic eukaryotes that live on land and in water."),
    ("Photosynthesis", "Some popular sources claim photosynthesis happens only in leaves. Photosynthesis in "
                       "green algae also relies on chlorophyll and sunlight."),
]
OTHER_PAGES = [(1, "Photosynthesis in course two: the chloroplasts of this course are described as purple.")]

ENV = {"AI_SERVICE_TOKEN": TOKEN, "AI1_PROVIDER": "real",
       "AI1_INDEXER_DATABASE_URL": "postgresql://ai1_indexer@db.invalid/fake",
       "AI1_RETRIEVER_DATABASE_URL": "postgresql://ai1_retriever@db.invalid/fake",
       "ANTHROPIC_API_KEY": "test-placeholder-not-a-key"}


def headers(protocol: str, token: str = TOKEN, **extra) -> dict:
    return {"Authorization": f"Bearer {token}", "X-StudyGraph-Protocol": protocol, **extra}


def database() -> FakeDatabase:
    db = FakeDatabase()
    db.documents[CLASS_DOC] = FakeDocument(COURSE, "class", [
        {"ordinal": i, "locator": {"page": p}, "text": t} for i, (p, t) in enumerate(CLASS_PAGES)])
    db.documents[EXTERNAL_DOC] = FakeDocument(COURSE, "external", [
        {"ordinal": i, "locator": {"level": 0 if i == 0 else 2, "heading": h, "anchor": h}, "text": t}
        for i, (h, t) in enumerate(EXTERNAL_SECTIONS)])
    db.documents[OTHER_DOC] = FakeDocument(OTHER_COURSE, "class", [
        {"ordinal": 0, "locator": {"page": 1}, "text": OTHER_PAGES[0][1]}])
    return db


def build(monkeypatch, db: FakeDatabase | None = None, llm=None, *, ready: bool = True, env: dict | None = None,
          drop: tuple[str, ...] = ()):
    """(TestClient, runtime, db). `drop` removes configuration variables to test the unconfigured paths."""
    for name, value in {**ENV, **(env or {})}.items():
        monkeypatch.setenv(name, value)
    for name in drop:
        monkeypatch.delenv(name, raising=False)
    main = importlib.import_module("app.main")
    routes = importlib.import_module("app.ai1.routes")
    config = importlib.import_module("app.ai1.config")
    models = importlib.import_module("app.ai1.models")
    db = db or database()
    hub = models.ModelHub()
    if ready:
        hub.ready_with(HashEmbedder(), LexicalReranker())
    settings = config.load()
    runtime = routes.Runtime(settings, hub=hub, writer=FakeWriter(db) if settings.indexer_dsn else None,
                             reader=DbReader(db) if settings.retriever_dsn else None, llm=llm)
    app = FastAPI()
    app.add_exception_handler(main.WireError, main.wire_error)
    routes.register(app, main.SPEC, main.validator, main.authorize, main.read_payload, main.WireError,
                    byte_limit=main.BYTE_LIMIT, runtime=runtime)
    return TestClient(app), runtime, db


def index_all(client, db: FakeDatabase) -> None:
    """Index the three documents through the real route, then publish them as CE's job completion would."""
    from ai1_fakes import index_request

    requests = [index_request(CLASS_DOC, COURSE, CLASS_PAGES),
                index_request(EXTERNAL_DOC, COURSE, EXTERNAL_SECTIONS, origin="external", section_doc=True),
                index_request(OTHER_DOC, OTHER_COURSE, OTHER_PAGES)]
    for req in requests:
        reply = client.post("/ai/v1/index/documents", json=req,
                            headers=headers("studygraph.index/1", **{"Idempotency-Key": req["idempotency_key"]}))
        assert reply.status_code == 200, reply.text
        db.documents[req["document"]["id"]].status = "indexed"
