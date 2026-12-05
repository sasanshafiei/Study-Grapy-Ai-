"""Chunking keeps every chunk a verbatim slice of one section, with the locator revision 0009 expects."""

import re

from ai1_fakes import HashEmbedder
from app.ai1.chunking import chunk_locator, chunk_section, chunk_sections
from app.ai1.text import section_label

E = HashEmbedder()


def words(n, start=0):
    return " ".join(f"w{i}" for i in range(start, start + n))


def test_every_chunk_is_a_verbatim_slice_and_every_section_is_covered():
    sections = [{"ordinal": 0, "locator": {"page": 3}, "text": "Short page."},
                {"ordinal": 1, "locator": {"page": 4}, "text": ". ".join(words(40, i * 40) for i in range(12)) + "."}]
    chunks = chunk_sections(sections, E.count_tokens, E.max_tokens)
    assert {c.section_ordinal for c in chunks} == {0, 1}
    for c in chunks:
        text = sections[c.section_ordinal]["text"]
        assert text[c.start:c.end] == c.text and c.text == c.text.strip() and c.text in text
        assert c.locator == {"page": sections[c.section_ordinal]["locator"]["page"]}
        assert sum(E.count_tokens([c.text])) <= E.max_tokens
    long = [c for c in chunks if c.section_ordinal == 1]
    assert len(long) > 1
    assert all(b.start < a.end for a, b in zip(long, long[1:])), "consecutive chunks overlap"
    assert all(b.start > a.start for a, b in zip(long, long[1:])), "chunking always moves forward"
    assert long[-1].end == len(sections[1]["text"])


def test_oversized_sentence_is_split_at_word_boundaries():
    text = words(400)  # one "sentence" far beyond the model limit
    spans = chunk_section(text, E.count_tokens, E.max_tokens)
    assert len(spans) >= 4
    for s, e in spans:
        piece = text[s:e]
        assert re.fullmatch(r"\S+( \S+)*", piece) and len(piece.split()) <= E.max_tokens


def test_single_line_breaks_do_not_split_sentences_but_bullets_do():
    text = "A catalyst lowers the\nactivation energy.\n- first item\n- second item"
    spans = chunk_section(text, E.count_tokens, E.max_tokens, target=4, overlap=0)
    pieces = [text[s:e] for s, e in spans]
    assert pieces[0] == "A catalyst lowers the\nactivation energy."
    assert "- first item" in pieces and "- second item" in pieces


def test_section_locators_follow_the_verifier_label():
    assert chunk_locator({"page": 7}) == {"page": 7}
    assert chunk_locator({"level": 0, "heading": None, "anchor": None}) == {"section": "Introduction"}
    assert chunk_locator({"level": 2, "heading": " Cat\u0085alysis\x07 ", "anchor": "x"}) == {"section": "Cat alysis"}
    assert section_label("H" * 50) == "H" * 40


def test_chunking_is_deterministic():
    sections = [{"ordinal": 0, "locator": {"page": 1}, "text": ". ".join(words(30, i * 30) for i in range(20))}]
    assert chunk_sections(sections, E.count_tokens, E.max_tokens) == chunk_sections(sections, E.count_tokens, E.max_tokens)
