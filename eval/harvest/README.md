# Harvest precision (plan Table 6)

**Metric:** the share of fetched pages that are relevant to the topic they were fetched for.
**Target:** at least 0.80.

**Status:** the harvest has run and the rating sheets are ready, but no human ratings have been collected
yet. The figures below come from a provisional draft rating written by the model that built this harness.
They are **not** the Table 6 result. That result needs two human raters (R1 and R2) per page.

## What runs

`run_harvest.py` drives core-api's real Wikipedia path for each query, in the same order as
`app/harvest/executor.py`:

1. search, keeping `HARVEST_CANDIDATES_PER_QUERY` hits (1 since 2026-12-09, 5 before);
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
| `extracted` | 34 (10 topics × 3 to 5) | The AI-2 extractor's proposed queries (`studygraph-topics` 0.2.0) for the first 10 topics of the lecture run (`eval/topics/results/lectures.json`, biology). |

```
PYTHONPATH=services/core-api python eval/harvest/run_harvest.py --set chemistry \
    --user-agent "StudyGraphEval/0.1 (https://github.com/<owner>/<repo>)" \
    --cafile "$(python -c 'import certifi; print(certifi.where())')"
```

`--cafile` is only needed where the system certificate store fails to verify (it did on Windows). The
command writes two files: `results/<set>.json` (every candidate and its outcome) and
`results/<set>_ratings_template.csv` (one blank row per fetched page and rater).

Runs:

| Set | Queries | Candidates | Fetched | Duplicates | Refused | Errors |
| --- | --- | --- | --- | --- | --- | --- |
| chemistry, 1 per query (2026-12-09) | 25 | 25 | 25 | 0 | 0 | 0 |
| extracted 0.2.0, 1 per query (2026-12-09) | 34 | 34 | 24 | 9 | 1 (disambiguation) | 0 |
| chemistry, 5 per query (2026-12-08) | 25 | 125 | 102 | 1 | 22 (disambiguation 3, not lexically relevant 14, too short 5) | 0 |
| extracted 0.1.0, 5 per query (2026-12-08) | 48 | 237 | 138 | 67 | 32 (disambiguation 2, not lexically relevant 23, too short 7) | 0 |
| extracted 0.2.0, 5 per query (2026-12-08) | 34 | 170 | 107 | 52 | 11 (disambiguation 2, not lexically relevant 5, too short 4) | 0 |

`results/` holds the two runs of 2026-12-09, with core-api's current setting of one candidate per query: these
are the sheets to rate. The runs with five candidates are in the git history (commit d172f89 for chemistry and
extracted 0.2.0, d55bc8f for extracted 0.1.0).

## How to rate (human raters)

Each rater works alone and does not look at the other rater's column or at the draft file.

**With the rating page (easiest).** It shows one page at a time with the rubric, and works with the keys
1 (relevant), 0 (not relevant) and the arrows. Answers are kept in the browser until you download them.

```
cd eval/harvest && python -m http.server 8000 --bind 127.0.0.1
```

Open http://127.0.0.1:8000/rate.html, choose your label (R1 or R2) and a sheet, and rate every page. Then
click **Download my ratings** and put the file (`<set>_ratings_<rater>.csv`) in `results/`. The page also
opens a CSV with its file button, for example to go on with a file you downloaded before. It sends nothing
anywhere; the only link it follows is the Wikipedia article you open.

**With a spreadsheet:**

1. Open `results/<set>_ratings_template.csv` in Excel, LibreOffice or Google Sheets (as UTF-8).
2. Filter the `rater` column to your label: R1 or R2.
3. For each row, read the `topic`, the `title` and the `lead`. Open the `url` when the lead is not
   enough. Then put **1** or **0** in `relevant`:
   - **1**: the article is about the topic or a part of it, and a student of this course could study the
     topic from it;
   - **0**: anything else, such as another meaning of the words (tennis "ATP"), a person, place,
     organisation or work, a list, or a different field that only shares a word.
4. Use `note` for anything borderline. Leave no cell blank: the scorer refuses blank cells.
5. Save the sheet as CSV (UTF-8) in `results/`, for example `<set>_ratings_R1.csv`. Both raters can fill
   the same file, one rater column each, or keep a file each. The scorer takes any number of files.

Then score the sheets:

```
cd eval/harvest && python score_harvest.py results/*_ratings_R1.csv results/*_ratings_R2.csv
```

A page counts as relevant when more than half of its raters give it 1. The scorer reports precision per
set and overall. It also reports rater agreement and the number of pages with only one rater.
`meets_target` is true only when every page has two raters.

## Provisional draft rating (not human)

`results/<set>_ratings_draft.csv` holds one rating per page, labelled `DRAFT`, made with the rubric above.
Its purpose is to show where precision is lost before the humans rate. It does not replace them.

| Set | Pages | Relevant (draft) | Precision (draft) |
| --- | --- | --- | --- |
| chemistry, 1 per query (current) | 25 | 25 | **1.00** |
| extracted 0.2.0, 1 per query (current) | 24 | 16 | 0.67 |
| both, 1 per query (current) | 49 | 41 | **0.84** |
| chemistry, 5 per query | 102 | 69 | 0.68 |
| extracted 0.1.0, 5 per query | 138 | 43 | 0.31 |
| extracted 0.2.0, 5 per query | 107 | 40 | 0.37 |

The draft precision by search rank and by kind of query (extracted: the 0.1.0 run, before the fix):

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
- **The extractor's study phrasings do not suit Wikipedia search (fixed in extractor 0.2.0, below).** "… worked example" and "… practice
  questions" are web-search phrasings. On Wikipedia they match unrelated pages, for example
  "Back-of-the-envelope calculation" for nuclear envelope, or tennis players for ATP. The lexical gate
  lets these through, because the topic word itself is in the title or lead.
- **Short or ambiguous names need context.** "ATP", "Gene" and "Oxygen" bring in tennis, people
  (Gene Simmons, Gene Hackman), a TV network and a video game.

### Extractor 0.2.0

The extractor no longer proposes "… worked example" or "… practice questions". It proposes the name and the
name with each concept that shares a sentence with it. "… explained" and "… overview" only fill up to the
protocol's minimum of three queries. Topics, names and evidence are unchanged (eval/topics gives the same
precision and recall). On the extracted set, the draft precision went from 0.31 to 0.37: there are 31 fewer
pages, and 3 fewer of them are relevant. The name-with-concept queries still score low (13/56, 0.23).
They usually fetch the other concept's own article (for example "ATP glucose molecule" fetches "Glucose").
That article is a good page in itself, but not one about the topic it was fetched for. The rest of the loss
is in ranks 2 to 5 and ambiguous names ("ATP": 1 of 16 pages).

### What core-api's settings would give

This simulation reuses the fetched pages and the draft rating. A page counts only if its search rank is at most
k (`HARVEST_CANDIDATES_PER_QUERY`). Optionally, the whole topic name (same stems, same order) must also
appear in the title, or in the title or the first 200 characters of the lead. The number of topics with at
least one relevant page is in brackets. The simulation is approximate for the extracted set, because with
fewer candidates some duplicates would be fetched for their own topic.

| Candidates per query | Gate | chemistry (25 topics) | extracted 0.2.0 (10 topics) |
| --- | --- | --- | --- |
| 5 (before 2026-12-09) | one query word (current) | 0.68 (25) | 0.37 (10) |
| 5 | whole name in title | 0.82 (24) | 0.47 (7) |
| 3 | whole name in title | 0.88 (24) | 0.52 (7) |
| 2 | one query word | 0.78 (25) | 0.44 (8) |
| **1 (current)** | one query word (current) | 1.00 (25) | 0.68 (8) |
| 1 | whole name in title or lead | 1.00 (23) | 0.83 (7) |

For operator-named topics such as the chemistry set, one candidate per query, or three with the whole name in
the title, would meet 0.80 on the draft. Extracted lecture topics stay below it unless the gate is stricter
and some topics then get no page. Any change still has to be measured with the human rating.

### One candidate per query (core-api default since 2026-12-09)

core-api now keeps only the top search hit (`HARVEST_CANDIDATES_PER_QUERY=1`). Both sets were run again with
it, and every page fetched had been fetched and draft-rated before, so the draft rating carries over
unchanged. Chemistry: 25 of 25 pages relevant (1.00), with every topic covered. Extracted: 16 of 24 (0.67),
close to the simulation's 0.68. Both sets together: 41 of 49 (0.84).

The 8 extracted pages rated 0 come from two causes:

- a name-with-concept query whose top hit is the other concept's article ("enzyme carbon dioxide" fetches
  "Carbon dioxide", "human muscle cells oxygen" fetches "Human body");
- "ATP" alone hits a disambiguation page, which is refused, so ATP's only pages come from its co-term
  queries (Calvin cycle, Aerobic organism, Cellular respiration).

A course now gets at most one candidate per approved query (20 queries at most), where five per query could
fill the run's cap of 60 candidates.

### Topic-name gate for co-term queries (core-api default since 2026-12-09)

Both causes above come from queries that are not the topic name itself: an extractor candidate that adds
another concept ("enzyme carbon dioxide") or co-terms. core-api now keeps a page found by such a query only
if the whole topic name is in its title or in the first 200 characters of its lead
(`HARVEST_REQUIRE_TOPIC_NAME`, on by default; `names_topic` in `app/harvest/wikipedia.py`). Words are compared
case-folded, with plural and -ing endings folded, in the same order. A query that is the topic name is not
gated. Re-scored on the stored runs and their draft rating:

| Gate | chemistry (25 topics) | extracted 0.2.0 (10 topics) | both |
| --- | --- | --- | --- |
| one query word (before) | 25/25 = 1.00 (25) | 16/24 = 0.67 (8) | 41/49 = 0.84 |
| whole name, every query | 23/23 = 1.00 (23) | 11/12 = 0.92 (7) | 34/35 = 0.97 |
| **whole name, co-term queries only (current)** | 25/25 = 1.00 (25) | 12/13 = 0.92 (8) | 37/38 = 0.97 |

Gating every query would also drop good pages for topic-name queries ("Atomic structure" fetches "Atom").
The one page still rated 0 is "Cellular respiration" for "ATP glucose molecule" (its lead names ATP). The gate
removes 4 pages that the draft rated relevant ("Membrane models" for "plasma membrane explained", "Cell nucleus"
for "nuclear envelope eukaryotic cells", "RNA splicing" and "Translation (biology)" for two "gene ..." queries);
each of those topics keeps another page. This is a re-score of the draft, not a new run; the human rating still decides.

## Files

| File | |
| --- | --- |
| `harvest_eval.py` | query sets, the harvest loop over an injected connector, the sheet and the score (no network; tested in CI) |
| `run_harvest.py` | the live run against en.wikipedia.org through core-api's connector |
| `score_harvest.py` | precision from the filled sheets |
| `rate.html` | the rating page for the human raters (static, no network except the article links) |
| `test_harvest_eval.py` | offline tests with a fake connector |
| `data/chemistry_topics.json` | the 25 chemistry topics |
| `results/` | the runs of 2026-12-09 (one candidate per query), the blank sheets and the draft rating |
