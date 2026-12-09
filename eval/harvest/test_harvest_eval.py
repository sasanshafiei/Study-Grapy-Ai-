"""Offline tests of the harvest-precision harness: a fake connector, no network, no core-api import."""

from __future__ import annotations

import csv
from dataclasses import dataclass

import pytest

import harvest_eval as h


class Refused(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ProviderFailure(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Hit:
    page_id: int
    title: str


@dataclass(frozen=True)
class Info:
    page_id: int
    disambiguation: bool = False


@dataclass(frozen=True)
class Section:
    level: int
    text: str


@dataclass(frozen=True)
class Revision:
    title: str
    sections: tuple


class FakeWikipedia:
    PAGES = {1: "Stoichiometry", 2: "Redfield ratio", 3: "Mercury (disambiguation)", 4: "Chemical equilibrium"}

    def __init__(self, results: dict[str, list[int]], failing: frozenset[str] = frozenset()) -> None:
        self.results = results
        self.failing = failing
        self.requests: list[tuple] = []

    def search(self, text, limit):
        self.requests.append(("search", text, limit))
        if text in self.failing:
            raise ProviderFailure("http_503")
        return [Hit(i, self.PAGES[i]) for i in self.results[text]][:limit]

    def page_info(self, ids):
        self.requests.append(("info", tuple(ids)))
        return {i: Info(i, disambiguation=i == 3) for i in ids}

    def check_article(self, info):
        if info.disambiguation:
            raise Refused("disambiguation_page")

    def fetch_revision(self, info):
        self.requests.append(("parse", info.page_id))
        title = self.PAGES[info.page_id]
        return Revision(title, (Section(0, f"{title} is a  topic\nof chemistry."),))


def lexical(query, revision):  # a stand-in for core-api's gate: a shared word of 3+ letters in the title
    return bool({w.casefold() for w in query.split() if len(w) >= 3} & {w.casefold() for w in revision.title.split()})


def run(connector, queries, per_query=5):
    return h.harvest(connector, queries, per_query=per_query, relevant=lexical, url=lambda t: "https://w/" + t,
                     refused=Refused, provider_error=ProviderFailure, pause=0.0, sleep=lambda s: None)  # fmt: skip


def test_the_harness_follows_the_executor_order_and_outcomes():
    wiki = FakeWikipedia({"Stoichiometry": [1, 2, 3], "Chemical equilibrium": [4, 1]})
    out = run(wiki, [h.Query("Stoichiometry", "Stoichiometry"), h.Query("Chemical equilibrium", "Chemical equilibrium")])
    assert [(c.page_id, c.outcome) for c in out] == [
        (1, "fetched"), (2, "refused:not_lexically_relevant"), (3, "refused:disambiguation_page"),
        (1, "duplicate"), (4, "fetched")]  # fmt: skip
    assert out[0].url == "https://w/Stoichiometry" and out[0].lead == "Stoichiometry is a topic of chemistry."
    assert [c.rank for c in out] == [1, 2, 3, 2, 1]
    # one search and one info request per query, one content request per article that passed the checks
    assert wiki.requests == [("search", "Stoichiometry", 5), ("info", (1, 2, 3)), ("parse", 1), ("parse", 2),
                             ("search", "Chemical equilibrium", 5), ("info", (4,)), ("parse", 4)]  # fmt: skip
    assert h.summary(out) == {"queries": 2, "candidates": 5, "fetched": 2, "duplicates": 1,
                              "refused": {"disambiguation_page": 1, "not_lexically_relevant": 1}, "errors": {}}


def test_the_topic_name_gate_applies_to_co_term_queries_only():
    def names(topic, revision):  # a stand-in for core-api's names_topic: the topic name in the title
        return topic.casefold() in revision.title.casefold()

    wiki = FakeWikipedia({"Stoichiometry": [1], "stoichiometry chemical equilibrium": [4]})
    queries = [h.Query("Stoichiometry", "Stoichiometry"),
               h.Query("Stoichiometry", "stoichiometry chemical equilibrium")]
    out = h.harvest(wiki, queries, per_query=5, relevant=lexical, url=lambda t: "https://w/" + t, refused=Refused,
                    provider_error=ProviderFailure, pause=0.0, sleep=lambda s: None, names=names)  # fmt: skip
    assert [(c.page_id, c.outcome) for c in out] == [(1, "fetched"), (4, "refused:topic_name_missing")]


def test_a_provider_failure_is_recorded_and_the_next_query_runs():
    wiki = FakeWikipedia({"Stoichiometry": [1]}, failing=frozenset({"Acids"}))
    out = run(wiki, [h.Query("Acids", "Acids"), h.Query("Stoichiometry", "Stoichiometry")])
    assert [c.outcome for c in out] == ["error:http_503", "fetched"]


def test_the_sheet_has_one_blank_row_per_fetched_page_and_rater(tmp_path):
    wiki = FakeWikipedia({"Stoichiometry": [1, 2]})
    out = run(wiki, [h.Query("Stoichiometry", "Stoichiometry")])
    sheet = tmp_path / "sheet.csv"
    assert h.write_sheet(sheet, "chemistry", out) == 1
    rows = list(csv.DictReader(sheet.open(encoding="utf-8")))
    assert [(r["page_key"], r["rater"], r["relevant"]) for r in rows] == [("chemistry:1", "R1", ""),
                                                                         ("chemistry:1", "R2", "")]


def _row(key, rater, value, set_name="chemistry"):
    return {"page_key": key, "set": set_name, "rater": rater, "relevant": value}


def test_score_uses_the_majority_of_two_raters_and_reports_agreement():
    rows = [_row("c:1", "R1", "1"), _row("c:1", "R2", "1"), _row("c:2", "R1", "1"), _row("c:2", "R2", "0"),
            _row("c:3", "R1", "0"), _row("c:3", "R2", "0"), _row("c:4", "R1", "1"), _row("c:4", "R2", "1"),
            _row("e:1", "R1", "1", "extracted"), _row("e:1", "R2", "1", "extracted")]  # fmt: skip
    result = h.score(rows)
    assert result["sets"]["chemistry"] == {"pages": 4, "relevant": 2, "precision": 0.5, "meets_target": False,
                                           "pages_with_one_rater": 0, "rater_agreement": 0.75}  # fmt: skip
    assert result["overall"]["pages"] == 5 and result["overall"]["precision"] == 0.6
    assert result["sets"]["extracted"]["meets_target"] is True


def test_score_refuses_blank_cells_and_flags_a_single_rater():
    with pytest.raises(ValueError, match="rated 0 or 1"):
        h.score([_row("c:1", "R1", "")])
    single = h.score([_row("c:1", "R1", "1")])["overall"]
    assert single["precision"] == 1.0 and single["pages_with_one_rater"] == 1 and single["meets_target"] is False


def test_the_query_sets():
    chemistry = h.chemistry_queries(lambda name: " ".join(name.split()))
    assert len(chemistry) == 25 and chemistry[0] == h.Query("Stoichiometry", "Stoichiometry")
    extracted = h.extracted_queries(2)
    assert len({q.topic for q in extracted}) == 2 and all(3 <= sum(q.topic == t for q in extracted) <= 5
                                                          for t in {q.topic for q in extracted})  # fmt: skip
