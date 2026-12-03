"""Topic map v0 (General Chemistry): the import file must pass core-api's rules unchanged.

Mirrors app/topics/catalogue.py (import) and app/harvest/queries.py (query text) of core-api:
the topic name is the harvest query, so every name must also be a valid, approvable query.
"""

import json
import re
import unicodedata
from pathlib import Path

MAPS = Path(__file__).resolve().parents[1] / "app" / "topics" / "maps"
IMPORT_FILE = MAPS / "general-chemistry.v0.json"
UNITS_FILE = MAPS / "general-chemistry.v0.units.json"
QUERIES_FILE = MAPS / "general-chemistry.v0.queries.json"
HARVEST_MAX_QUERIES_PER_COURSE = 20
MAX_QUERY_WORDS = 8


def strict_load(path):
    def no_repeats(pairs):
        keys = [k for k, _ in pairs]
        assert len(keys) == len(set(keys)), f"repeated keys in {path.name}"
        return dict(pairs)

    def no_constants(value):
        raise AssertionError(f"{value} in {path.name}")

    data = path.read_bytes()
    assert len(data) <= 1024 * 1024
    return json.loads(data.decode("utf-8"), object_pairs_hook=no_repeats, parse_constant=no_constants)


def names():
    document = strict_load(IMPORT_FILE)
    assert set(document) == {"topics"} and isinstance(document["topics"], list) and document["topics"]
    assert all(isinstance(item, dict) and set(item) == {"name"} for item in document["topics"])
    return [item["name"] for item in document["topics"]]


def test_names_are_already_in_stored_form():
    for name in names():
        normalized = re.sub(r"\s+", " ", unicodedata.normalize("NFC", name)).strip()
        assert name == normalized and 1 <= len(name) <= 150
        assert not any(unicodedata.category(ch).startswith("C") for ch in name)


def test_no_two_names_differ_only_in_case_or_spacing():
    keys = [" ".join(name.split()).casefold() for name in names()]
    assert len(keys) == len(set(keys))


def test_every_name_is_an_approvable_harvest_query():
    listed = names()
    assert len(listed) <= HARVEST_MAX_QUERIES_PER_COURSE  # one approved query per topic
    for name in listed:
        assert 2 <= len(name) <= 120 and len(name.split()) <= MAX_QUERY_WORDS
        assert not re.search(r"\d{5,}|@|https?://|www\.|\.(com|org|net|edu|io|de|tr|uk)\b", name, re.I)
        assert re.search(r"\w{3,}", name), "the lexical relevance gate needs a word of >= 3 letters"


def test_units_cover_the_import_file_exactly_once_in_order():
    units = strict_load(UNITS_FILE)
    assert units["import_file"] == IMPORT_FILE.name
    grouped = [topic for unit in units["units"] for topic in unit["topics"]]
    assert grouped == names()


def derive_query(name):
    """core-api's app/harvest/queries.derive_query."""
    value = "".join(" " if unicodedata.category(ch).startswith("C") else ch for ch in unicodedata.normalize("NFC", name))
    return re.sub(r"\s+", " ", value).strip()[:120].strip()


def test_harvest_queries_are_exactly_the_approvable_text_of_every_topic():
    queries = strict_load(QUERIES_FILE)["queries"]
    assert [q["topic"] for q in queries] == names()  # one per topic, same order
    assert all(set(q) == {"topic", "query"} and q["query"] == derive_query(q["topic"]) for q in queries)
