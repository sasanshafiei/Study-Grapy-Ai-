# Harvest precision (plan Table 6)

**Metric:** the share of fetched pages that are relevant to the topic they were fetched for.
**Target:** at least 0.80.

**Status:** the harvest has run and the rating sheets are ready, but no human ratings have been collected
yet. The figures below come from a provisional draft rating written by the model that built this harness.
They are **not** the Table 6 result. That result needs two human raters (R1 and R2) per page.

## What runs

`run_harvest.py` drives core-api's real Wikipedia path for each query, in the same order as
`app/harvest/executor.py`:

1. search, keeping `HARVEST_CANDIDATES_PER_QUERY` (5) hits;
2. page info;
3. article checks (disambiguation, missing page, content model, language);
4. fetch the revision (it can still refuse `too_short`);
5. the lexical gate (a query word of 3 or more letters must appear in the title or the lead).

A candidate that passes every step is a **fetched page**: what a real run would store and show to a
student. A page that an earlier query of the same set already fetched is recorded as `duplicate`, because
a run skips pages the course already has. It is rated once. No database is used. The run sends only the
query texts, one request a second, with a Wikimedia-compliant User-Agent.

There are two query sets:

| Set | Queries | Where they come from |
| --- | --- | --- |
| `chemistry` | 25, one per topic | `data/chemistry_topics.json`: the 4 topics of the demo course and 21 more first-year General Chemistry topics. Each query is the text derived from the topic name (`derive_query`), the default an operator approves. |
| `extracted` | 48 (10 topics × 3 to 5) | The AI-2 extractor's proposed queries for the first 10 topics of the lecture run (`eval/topics/results/lectures.json`, biology). |

```
PYTHONPATH=services/core-api python eval/harvest/run_harvest.py --set chemistry \
    --user-agent "StudyGraphEval/0.1 (https://github.com/<owner>/<repo>)" \
    --cafile "$(python -c 'import certifi; print(certifi.where())')"
```

`--cafile` is only needed where the system certificate store fails to verify (it did on Windows). The
command writes two files: `results/<set>.json` (every candidate and its outcome) and
`results/<set>_ratings_template.csv` (one blank row per fetched page and rater).

Run of 2026-12-08:

| Set | Candidates | Fetched | Duplicates | Refused | Errors |
| --- | --- | --- | --- | --- | --- |
| chemistry | 125 | 102 | 1 | 22 (disambiguation 3, not lexically relevant 14, too short 5) | 0 |
| extracted | 237 | 138 | 67 | 32 (disambiguation 2, not lexically relevant 23, too short 7) | 0 |

## How to rate (human raters)

Each rater works alone and does not look at the other rater's column or at the draft file.

1. Open `results/<set>_ratings_template.csv` in Excel, LibreOffice or Google Sheets (as UTF-8).
2. Filter the `rater` column to your label: R1 or R2.
3. For each row, read the `topic`, the `title` and the `lead`. Open the `url` when the lead is not
   enough. Then put **1** or **0** in `relevant`:
   - **1**: the article is about the topic or a part of it, and a student of this course could study the
     topic from it;
   - **0**: anything else, such as another meaning of the words (tennis "ATP"), a person, place,
     organisation or work, a list, or a different field that only shares a word.
4. Use `note` for anything borderline. Leave no cell blank: the scorer refuses blank cells.
5. Save the sheet as CSV (UTF-8) named `results/<set>_ratings.csv`. Both raters can fill the same file,
   one rater column each, or keep a file each.

Then score the sheets:

```
cd eval/harvest && python score_harvest.py results/chemistry_ratings.csv results/extracted_ratings.csv
```

A page counts as relevant when more than half of its raters give it 1. The scorer reports precision per
set and overall. It also reports rater agreement and the number of pages with only one rater.
`meets_target` is true only when every page has two raters.

## Provisional draft rating (not human)

`results/<set>_ratings_draft.csv` holds one rating per page, labelled `DRAFT`, made with the rubric above.
Its purpose is to show where precision is lost before the humans rate. It does not replace them.

| Set | Pages | Relevant (draft) | Precision (draft) |
| --- | --- | --- | --- |
| chemistry | 102 | 69 | 0.68 |
| extracted | 138 | 43 | 0.31 |

The draft precision by search rank and by kind of query:

| | chemistry | extracted |
| --- | --- | --- |
| rank 1 | 25/25 (1.00) | 10/23 (0.43) |
| ranks 2–5 | 44/77 (0.57) | 33/115 (0.29) |
| query = topic name | 69/102 (0.68) | 24/44 (0.55) |
| topic + the concept it appears with | — | 7/22 (0.32) |
| "… explained" | — | 8/27 (0.30) |
| "… worked example" | — | 3/20 (0.15) |
| "… practice questions" | — | 1/25 (0.04) |

What the draft shows, to be confirmed by the human rating:

- **The first hit is reliable and the rest are not.** For every chemistry topic, the top result was the
  topic's own article. Ranks 2 to 5 are often a neighbouring field, a person, or another sense of the
  words. Examples: "Entropy (album)", "Henry Louis Le Chatelier", "Phasor" for Phase diagrams.
- **The extractor's study phrasings do not suit Wikipedia search.** "… worked example" and "… practice
  questions" are web-search phrasings. On Wikipedia they match unrelated pages, for example
  "Back-of-the-envelope calculation" for nuclear envelope, or tennis players for ATP. The lexical gate
  lets these through, because the topic word itself is in the title or lead.
- **Short or ambiguous names need context.** "ATP", "Gene" and "Oxygen" bring in tennis, people
  (Gene Simmons, Gene Hackman), a TV network and a video game.

Possible changes, each to be measured with this harness before it is adopted:

- the extractor proposes only the name and the co-occurrence query for the Wikipedia provider;
- fewer candidates per query, for example 2;
- a stricter gate, for example requiring the whole topic name, not one word, in the title or the lead.

## Files

| File | |
| --- | --- |
| `harvest_eval.py` | query sets, the harvest loop over an injected connector, the sheet and the score (no network; tested in CI) |
| `run_harvest.py` | the live run against en.wikipedia.org through core-api's connector |
| `score_harvest.py` | precision from the filled sheets |
| `test_harvest_eval.py` | offline tests with a fake connector |
| `data/chemistry_topics.json` | the 25 chemistry topics |
| `results/` | the run of 2026-12-08, the blank sheets and the draft rating |
