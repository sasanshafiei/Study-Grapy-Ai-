"""Harvest precision from filled rating sheets (target >= 0.80, two raters per page).

    python eval/harvest/score_harvest.py eval/harvest/results/chemistry_ratings.csv [more.csv ...]
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

from harvest_eval import score


def main() -> None:
    rows: list[dict] = []
    for name in sys.argv[1:]:
        with Path(name).open(newline="", encoding="utf-8") as handle:
            rows.extend(csv.DictReader(handle))
    print(json.dumps(score(rows), indent=1))


if __name__ == "__main__":
    main()
