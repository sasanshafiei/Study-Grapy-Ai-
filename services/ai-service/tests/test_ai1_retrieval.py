"""Hybrid retrieval: authorization filters, model-version safety, fusion weights and the class quota."""

import pytest

from ai1_app import COURSE, OTHER_COURSE, build, index_all
from ai1_fakes import HashEmbedder, LexicalReranker, stored
from app.ai1.retrieval import CLASS_WEIGHT, MAX_EXTERNAL, MIN_CLASS, RRF_K, apply_quota, rank


@pytest.fixture
def indexed(monkeypatch):
    client, runtime, db = build(monkeypatch)
    index_all(client, db)
    return runtime, db


def test_hybrid_rerank_finds_the_supporting_chunk_within_one_course(indexed):
    runtime, _ = indexed
    result = runtime.retriever.search(COURSE, ["class", "external"], "Where does glycolysis happen?")
    top = result.items[0].chunk
    assert "Glycolysis happens in the cytoplasm" in top.text and top.origin == "class"
    assert all(item.chunk.course_id == COURSE for item in result.items)
    assert all("purple" not in item.chunk.text for item in result.items)  # course two never leaks
    assert result.best_rerank is not None


def test_scope_and_publication_filters(indexed):
    runtime, db = indexed
    assert {i.chunk.origin for i in runtime.retriever.search(COURSE, ["class"], "photosynthesis leaves").items} == {"class"}
    db.documents["00000000-0000-4000-8000-0000000000d1"].status = "stale"
    items = runtime.retriever.search(COURSE, ["class", "external"], "photosynthesis").items
    assert items and {i.chunk.origin for i in items} == {"external"}
    assert runtime.retriever.search(OTHER_COURSE, ["class"], "photosynthesis").items[0].chunk.course_id == OTHER_COURSE


def test_chunks_from_another_embedding_model_get_no_dense_score():
    e = HashEmbedder()
    chunks = [stored("a", "chloroplasts capture light", dense=None, model="old/model"),
              stored("b", "mitochondria release energy", dense=0.1)]
    result = rank("chloroplasts light", chunks, LexicalReranker(), mode="hybrid", language="english", final_k=2)
    assert [i.chunk.chunk_id for i in result.items][0] == "a"  # still reachable through BM25
    dense_only = rank("chloroplasts light", chunks, LexicalReranker(), mode="dense", language="english", final_k=2)
    assert [i.chunk.chunk_id for i in dense_only.items] == ["b"]
    assert e.dim == 384


def test_class_lists_weigh_more_in_fusion():
    chunks = [stored("ext", "enzyme catalysis lowers activation energy", origin="external", dense=0.9),
              stored("cls", "enzyme catalysis lowers activation energy", origin="class", dense=0.9)]
    result = rank("enzyme catalysis", chunks, None, mode="hybrid", language="english", final_k=2)
    by_id = {i.chunk.chunk_id: i.rrf for i in result.items}
    assert by_id["cls"] == pytest.approx(by_id["ext"] * CLASS_WEIGHT)
    assert by_id["ext"] == pytest.approx(2 * 1.0 / (RRF_K + 1))  # first in its dense and its sparse list


def test_quota_keeps_class_material_and_caps_external():
    from app.ai1.retrieval import Ranked

    items = [Ranked(stored(f"e{i}", "x", origin="external"), 10 - i, 0, 10 - i) for i in range(6)]
    items += [Ranked(stored(f"c{i}", "x"), 1 - i, 0, 1 - i) for i in range(4)]
    kept = apply_quota(items, 8)
    origins = [k.chunk.origin for k in kept]
    assert origins.count("external") <= MAX_EXTERNAL and origins.count("class") >= MIN_CLASS


@pytest.mark.parametrize("mode", ["dense", "sparse", "hybrid", "hybrid_rerank"])
def test_every_ablation_mode_ranks(indexed, mode):
    runtime, _ = indexed
    embedder, reranker = runtime.hub.get()
    query = "Which cycle fixes carbon dioxide into sugar?"
    chunks = runtime.reader.load(COURSE, ["class", "external"], embedder.embed_queries([query])[0], embedder.name,
                                 embedder.version)
    result = rank(query, chunks, reranker, mode=mode, language="english", final_k=3)
    assert "Calvin cycle" in " ".join(i.chunk.text for i in result.items)
