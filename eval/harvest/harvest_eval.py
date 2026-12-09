"""Harvest precision (plan Table 6): the share of fetched pages that are relevant to their topic. Target >= 0.80.

`run_harvest.py` drives core-api's real Wikipedia path for each approved query, as
app/harvest/executor.py does (`_search_query`, `_candidate`):

    search (HARVEST_CANDIDATES_PER_QUERY hits) -> page info -> article checks -> fetch the revision -> lexical gate

A candidate that passes every step is what a run stores: a **fetched page**. Refused candidates are kept with
their refusal code. A page already fetched for an earlier query of the same set is not fetched again (a run
skips pages the course already has); it is recorded as `duplicate` and rated once.

This module holds what needs no network and no core-api import (so it is tested in CI with the other eval
tests): the query sets, the harvest loop over an injected connector, the rating sheet and the score.

Rating (one sheet row per fetched page and rater; see README.md):
    relevant = 1  the article is about the topic or a part of it, and a student of this course could study the
                  topic from it;
    relevant = 0  anything else: another meaning of the words, a person, place, organisation or work, a list,
                  or a different field that only shares a word.
"""

from __future__ import annotations

import csv
import json
import time
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Iterable

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TARGET = 0.80
RATERS = ("R1", "R2")
SHEET_FIELDS = ("page_key", "set", "topic", "query", "title", "url", "lead", "rater", "relevant", "note")
LEAD_CHARS = 400


@dataclass(frozen=True)
class Query:
    topic: str
    text: str


@dataclass
class Candidate:
    topic: str
    query: str
    rank: int  # 1-based position in the search results
    page_id: int
    title: str
    outcome: str  # fetched | duplicate | refused:<code> | error:<code>
    url: str = ""
    lead: str = ""


def chemistry_queries(derive: Callable[[str], str]) -> list[Query]:
    """One query per topic of data/chemistry_topics.json: the text derived from the topic name."""
    data = json.loads((HERE / "data" / "chemistry_topics.json").read_text(encoding="utf-8"))
    return [Query(name, derive(name)) for name in data["topics"]]


def extracted_queries(topics: int) -> list[Query]:
    """The AI-2 extractor's 3..5 proposed queries for the first `topics` topics of the lecture run (eval/topics)."""
    data = json.loads((ROOT / "eval" / "topics" / "results" / "lectures.json").read_text(encoding="utf-8"))
    return [Query(t["name"], q) for t in data["topics"][:topics] for q in t["queries"]]


def _lead(revision) -> str:
    sections = getattr(revision, "sections", ())
    text = sections[0].text if sections and sections[0].level == 0 else (sections[0].text if sections else "")
    return " ".join(text.split())[:LEAD_CHARS]


def harvest(connector, queries: Iterable[Query], *, per_query: int, relevant: Callable, url: Callable[[str], str],
            refused: type[Exception], provider_error: type[Exception], pause: float = 1.0,
            sleep: Callable[[float], None] = time.sleep, names: Callable | None = None) -> list[Candidate]:  # fmt: skip
    """Every candidate of every query, in the executor's order. One request at a time, `pause` seconds apart."""
    fetched: set[int] = set()
    out: list[Candidate] = []

    def call(fn, *args):
        sleep(pause)
        return fn(*args)

    for query in queries:
        try:
            hits = call(connector.search, query.text, per_query)
        except provider_error as exc:
            out.append(Candidate(query.topic, query.text, 0, 0, "", f"error:{getattr(exc, 'code', 'provider')}"))
            continue
        new = [h for h in hits if h.page_id not in fetched]
        for rank, hit in enumerate(hits, 1):
            if hit.page_id in fetched:
                out.append(Candidate(query.topic, query.text, rank, hit.page_id, hit.title, "duplicate"))
        infos = call(connector.page_info, [h.page_id for h in new]) if new else {}
        for hit in new:
            rank = hits.index(hit) + 1
            info = infos[hit.page_id]
            candidate = Candidate(query.topic, query.text, rank, hit.page_id, hit.title, "fetched")
            try:
                connector.check_article(info)
                revision = call(connector.fetch_revision, info)
                if not relevant(query.text, revision):
                    raise refused("not_lexically_relevant")
                # core-api's topic-name gate (HARVEST_REQUIRE_TOPIC_NAME): only for a query that is not the topic name
                co_term = query.text.casefold() != query.topic.casefold()
                if names is not None and co_term and not names(query.topic, revision):
                    raise refused("topic_name_missing")
            except refused as exc:
                candidate.outcome = f"refused:{getattr(exc, 'code', 'refused')}"
            except provider_error as exc:
                candidate.outcome = f"error:{getattr(exc, 'code', 'provider')}"
            else:
                fetched.add(hit.page_id)
                candidate.title = revision.title
                candidate.url = url(revision.title)
                candidate.lead = _lead(revision)
            out.append(candidate)
    return out


def summary(candidates: list[Candidate]) -> dict:
    outcomes = Counter(c.outcome for c in candidates)
    return {"queries": len({(c.topic, c.query) for c in candidates}), "candidates": len(candidates),
            "fetched": outcomes["fetched"], "duplicates": outcomes["duplicate"],
            "refused": {k.split(":", 1)[1]: v for k, v in sorted(outcomes.items()) if k.startswith("refused:")},
            "errors": {k.split(":", 1)[1]: v for k, v in sorted(outcomes.items()) if k.startswith("error:")}}  # fmt: skip


def page_key(set_name: str, candidate: Candidate) -> str:
    return f"{set_name}:{candidate.page_id}"


def write_sheet(path: Path, set_name: str, candidates: list[Candidate], raters=RATERS) -> int:
    """One blank row per fetched page and rater. Nothing is pre-filled."""
    rows = [c for c in candidates if c.outcome == "fetched"]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, SHEET_FIELDS)
        writer.writeheader()
        for c in rows:
            for rater in raters:
                writer.writerow({"page_key": page_key(set_name, c), "set": set_name, "topic": c.topic,
                                 "query": c.query, "title": c.title, "url": c.url, "lead": c.lead,
                                 "rater": rater, "relevant": "", "note": ""})  # fmt: skip
    return len(rows)


def score(rows: list[dict]) -> dict:
    """Precision per set and overall. A page counts as relevant when more than half of its raters say 1."""
    by_page: dict[str, list[int]] = defaultdict(list)
    set_of: dict[str, str] = {}
    for row in rows:
        value = str(row.get("relevant", "")).strip()
        if value not in ("0", "1"):
            raise ValueError(f"every row is rated 0 or 1 (blank cells are not scored): {row.get('page_key')}")
        by_page[row["page_key"]].append(int(value))
        set_of[row["page_key"]] = row["set"]

    def block(keys: list[str]) -> dict:
        relevant = sum(sum(by_page[k]) * 2 > len(by_page[k]) for k in keys)
        single = sum(len(by_page[k]) < 2 for k in keys)
        both = [k for k in keys if len(by_page[k]) >= 2]
        agree = sum(len(set(by_page[k])) == 1 for k in both)
        precision = relevant / len(keys) if keys else 0.0
        return {"pages": len(keys), "relevant": relevant, "precision": round(precision, 4),
                "meets_target": bool(keys) and precision >= TARGET and single == 0,
                "pages_with_one_rater": single,
                "rater_agreement": round(agree / len(both), 4) if both else None}  # fmt: skip

    sets = sorted(set(set_of.values()))
    return {"target": TARGET, "overall": block(sorted(by_page)),
            "sets": {s: block(sorted(k for k in by_page if set_of[k] == s)) for s in sets}}


def save(path: Path, set_name: str, candidates: list[Candidate], meta: dict) -> None:
    path.write_text(json.dumps({**meta, "set": set_name, "summary": summary(candidates),
                                "candidates": [asdict(c) for c in candidates]}, indent=1, ensure_ascii=False) + "\n",
                    encoding="utf-8")  # fmt: skip
