"""Run core-api's Wikipedia harvest path on a query set and write the results and the rating sheet.

    PYTHONPATH=services/core-api python eval/harvest/run_harvest.py --set chemistry \
        --user-agent "StudyGraphEval/0.1 (https://github.com/<owner>/<repo>)" [--cafile ...]

Sets: `chemistry` (data/chemistry_topics.json, one query per topic, derived from the name) and `extracted`
(the AI-2 extractor's proposed queries for the first --topics topics of eval/topics/results/lectures.json).
Needs network access to en.wikipedia.org. It sends only the query texts of the set, one request at a time,
--pause seconds apart, with a Wikimedia-compliant User-Agent (core-api's validate_user_agent). No database.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone

from harvest_eval import HERE, chemistry_queries, extracted_queries, harvest, save, summary, write_sheet

from app.config import Settings
from app.harvest.queries import derive_query
from app.harvest.transport import ProviderTransport, tls_context
from app.harvest.wikipedia import (
    CandidateRefused,
    ProviderError,
    WikipediaConnector,
    canonical_url,
    lexically_relevant,
    names_topic,
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--set", choices=("chemistry", "extracted"), required=True)
    parser.add_argument("--topics", type=int, default=10, help="extracted set: how many lecture topics")
    parser.add_argument("--user-agent", required=True)
    parser.add_argument("--pause", type=float, default=1.0)
    parser.add_argument("--cafile", help="CA bundle (e.g. certifi.where()) where the system store fails to verify")
    args = parser.parse_args()

    settings = Settings(_env_file=None, harvest_user_agent=args.user_agent)
    connector = WikipediaConnector(ProviderTransport(args.user_agent, context=tls_context(args.cafile)), settings, "en")
    connector.verify_licence()
    queries = chemistry_queries(derive_query) if args.set == "chemistry" else extracted_queries(args.topics)
    candidates = harvest(connector, queries, per_query=settings.harvest_candidates_per_query,
                         relevant=lexically_relevant, url=lambda title: canonical_url("en", title),
                         refused=CandidateRefused, provider_error=ProviderError, pause=args.pause,
                         names=names_topic if settings.harvest_require_topic_name else None)  # fmt: skip
    results = HERE / "results"
    results.mkdir(exist_ok=True)
    meta = {"source": "en.wikipedia.org", "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "candidates_per_query": settings.harvest_candidates_per_query}  # fmt: skip
    save(results / f"{args.set}.json", args.set, candidates, meta)
    pages = write_sheet(results / f"{args.set}_ratings_template.csv", args.set, candidates)
    print(summary(candidates), f"-> {pages} fetched pages to rate")


if __name__ == "__main__":
    main()
