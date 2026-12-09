"""studygraph-topics 0.2.1: the deterministic extractor (app/topics/extractor.py)."""

from __future__ import annotations

import random
import uuid

from app.topics import extractor, protocol

DOC_A, DOC_B = str(uuid.UUID(int=1)), str(uuid.UUID(int=2))


def chunk(n, text, doc=DOC_A, locator=None):
    return extractor.Chunk(str(uuid.UUID(int=1000 + n)), doc, text, locator or {"page": n})


LECTURE = [
    chunk(1, "The plasma membrane is a phospholipid bilayer with embedded proteins. Small molecules such as "
             "oxygen cross the plasma membrane easily while ions need transport proteins."),
    chunk(2, "Eukaryotic cells keep their DNA inside a nucleus surrounded by a double membrane called the "
             "nuclear envelope. Nuclear pores allow RNA molecules to leave the nucleus."),
    chunk(3, "The cell theory states that every cell arises from a pre-existing cell."),
    chunk(4, "Enzymes are biological catalysts that lower the activation energy. The substrate binds to the "
             "active site of the enzyme.", doc=DOC_B),
    chunk(5, "A competitive inhibitor binds to the active site and competes with the substrate.", doc=DOC_B),
]


def names(topics):
    return [t.name for t in topics]


def run(chunks, max_topics=20, max_queries=5):
    return extractor.extract(extractor.canonical_order(chunks), max_topics, max_queries)


def test_finds_the_concepts_a_lecture_defines():
    found = set(names(run(LECTURE)))
    for expected in ("Plasma membrane", "Nuclear envelope", "Cell theory", "Active site", "Enzyme",
                     "Competitive inhibitor"):
        assert expected in found, found


def test_same_chunks_in_any_order_give_the_same_topics():
    first = run(LECTURE)
    for seed in range(5):
        shuffled = list(LECTURE)
        random.Random(seed).shuffle(shuffled)
        assert run(shuffled) == first


def test_an_unlisted_verb_inside_the_opening_phrase_is_cut():
    found = names(run([chunk(1, "The ideal gas law relates pressure and volume. The ideal gas law applies to "
                                "dilute gases.")]))
    assert "Ideal gas law" in found and not any("relates" in n or "applies" in n for n in found)


def test_a_verb_never_ends_a_name():
    # "states" (cell theory states that) and "binds" are predicates, not part of the noun phrase.
    for name in names(run(LECTURE)):
        assert not name.lower().endswith((" states", " binds", " competes", " allow")), name


def test_casing_comes_from_mid_sentence_use():
    topics = run([chunk(1, "DNA is a double helix. Cells copy their DNA before division. The Golgi apparatus "
                           "packages proteins. Proteins leave the Golgi apparatus in vesicles.")])
    found = names(topics)
    assert "DNA" in found and "Golgi apparatus" in found
    assert not any(n.endswith("packages proteins") for n in found)


def test_a_named_term_counts_once_with_its_plural():
    topics = run([chunk(1, "A mitochondrion is an organelle. Mitochondria have an inner membrane."),
                  chunk(2, "Most mitochondria contain circular DNA.")])
    assert sum(1 for n in names(topics) if n.lower().startswith("mitochondri")) == 1


def test_section_headings_are_topic_signals():
    chunks = [chunk(1, "Not all plants fix carbon in the same way.", locator={"section": "Introduction"}),
              chunk(2, "In C4 plants such as maize, carbon dioxide is first fixed into a four-carbon compound.",
                    locator={"section": "C4 plants"}),
              chunk(3, "In CAM plants such as cacti, stomata open at night to reduce water loss.",
                    locator={"section": "CAM plants"}),
              chunk(4, "Older textbooks describe the history of the discovery.", locator={"section": "History"})]
    found = names(run(chunks))
    assert "C4 plants" in found and "CAM plants" in found
    assert "Plants" not in found and "History" not in found and "Introduction" not in found


def test_frequent_words_alone_are_not_topics():
    text = "Roots absorb water and minerals. Leaves lose water through stomata. Plants need water for photosynthesis."
    assert "Water" not in names(run([chunk(1, text)]))


def test_queries_are_screened_and_bounded():
    topics = run(LECTURE, max_queries=3)
    assert topics
    for topic in topics:
        assert len(topic.query_candidates) == 3
        assert topic.query_candidates[0] == topic.name[:1].lower() + topic.name[1:] or topic.name.isupper() \
            or topic.query_candidates[0] == topic.name
        assert all(protocol.query_problem(q) is None for q in topic.query_candidates)
        assert len({protocol.compare_key(q) for q in topic.query_candidates}) == 3
    five = run(LECTURE, max_queries=5)
    assert all(3 <= len(t.query_candidates) <= 5 for t in five)


def by_name(topics):
    return {t.name: t.query_candidates for t in topics}


def test_queries_add_the_concepts_a_topic_shares_a_sentence_with():
    # 0.2.0: web-search phrasings found mostly unrelated encyclopedia pages (eval/harvest), so they are gone.
    queries = by_name(run(LECTURE))
    assert queries["Active site"][:3] == ("active site", "active site substrate", "active site enzyme")
    assert queries["Plasma membrane"][0] == "plasma membrane"
    for topic_queries in queries.values():
        assert not any(q.endswith(("worked example", "practice questions")) for q in topic_queries)


def test_study_phrasings_only_fill_up_to_the_minimum():
    queries = by_name(run(LECTURE, max_queries=5))
    assert queries["Cell theory"] == ("cell theory", "cell theory explained", "cell theory overview")
    assert all(not any(q.endswith(("explained", "overview")) for q in qs) for name, qs in queries.items()
               if len(qs) > protocol.MIN_QUERIES)  # fmt: skip


def test_identifiers_never_become_topics_or_queries():
    text = ("CHEM101 is the course code. Contact prof.smith@example.edu for help. The limiting reactant is the "
            "reactant used up first. A limiting reactant decides the theoretical yield. Visit www.example.com.")
    topics = run([chunk(1, text)])
    assert "Limiting reactant" in names(topics)
    for topic in topics:
        for text in (topic.name, *topic.query_candidates):
            assert protocol.query_problem(text) is None
            assert "chem101" not in text.lower() and "@" not in text and "example." not in text.lower()
            assert "smith" not in text.lower()


def test_evidence_is_the_chunks_that_use_the_name():
    by_id = {c.chunk_id: c for c in LECTURE}
    for topic in run(LECTURE):
        assert 1 <= len(topic.evidence) <= extractor.EVIDENCE_PER_TOPIC
        for document_id, chunk_id in topic.evidence:
            assert by_id[chunk_id].document_id == document_id
        assert len({c for _, c in topic.evidence}) == len(topic.evidence)
    membrane = next(t for t in run(LECTURE) if t.name == "Plasma membrane")
    assert membrane.evidence[0][1] == LECTURE[0].chunk_id


def test_limits_and_empty_input():
    assert run([]) == []
    assert run([chunk(1, "And then it was so.")]) == []
    assert len(run(LECTURE, max_topics=2)) == 2
    assert names(run(LECTURE, max_topics=2)) == names(run(LECTURE))[:2]


def test_names_are_unique_and_valid():
    topics = run(LECTURE)
    keys = [protocol.compare_key(t.name) for t in topics]
    assert len(keys) == len(set(keys))
    for topic in topics:
        assert protocol.NAME_CHARS[0] <= len(topic.name) <= protocol.NAME_CHARS[1]
        assert topic.name[0].isupper() or not topic.name[0].isalpha()


def test_a_numbered_heading_is_not_a_sentence_subject():
    # A PDF heading without a full stop joins the next sentence; "Week" must not become a topic from it.
    assert run([chunk(1, "Week 1 notes\nSee you on Monday. Bring a pen and some paper.")]) == []
    assert run([chunk(1, "Photosynthesis 2. See you on Monday.")]) == []
    # A real subject followed by a number in the same run still counts.
    assert names(run([chunk(1, "Ribosomes build 2 kinds of proteins.")])) == ["Ribosomes"]
