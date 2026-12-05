# AI-1 retrieval and generation evaluation

Assets (`data/`, original text, CC0): an 8-document introductory biology course (4 class lectures as page
documents, 4 external articles as section documents, including one deliberate class/external disagreement
on ATP yield), `gold.jsonl` (60 questions: 40 class, 20 external, each with an exact evidence span) and
`unanswerable.jsonl` (10 questions the course does not cover).

| Script | What it measures | Needs |
|---|---|---|
| `run_retrieval.py --models smoke` | Harness plumbing only (hashed vectors, term-overlap reranker). Not a quality result. | Nothing |
| `run_retrieval.py --models real --out results` | Ablation dense / sparse / hybrid (weighted RRF) / hybrid + rerank: P@3, Hit@3, R@5, MRR, latency p50/p95, per origin; best abstention threshold for `AI1_MIN_RERANK_SCORE`. | Approved model downloads |
| `run_generation.py --models real --out results` | Chat: CE acceptance, grounded rate, abstention on unanswerable, citation accuracy by origin (target >= 85 %), latency, tokens. Quiz: CE acceptance per topic (5 questions each) and one 10-question quiz (latency target < 30 s); writes `quiz_questions.csv`. | Models + an LLM: `AI1_LLM_PROVIDER=ollama AI1_OLLAMA_BASE_URL=http://127.0.0.1:11434` (local, free; raise `AI1_LLM_TIMEOUT_SECONDS`), or Claude with `ANTHROPIC_API_KEY` and `--confirm-paid` (paid) |
| `run_generation.py --only quiz --repeat 2` | Small quiz regression: each topic quiz twice plus two 10-question quizzes. | As above |
| `rating_sheet.py OUT quiz_questions.csv [exam_drafts.json]` | Two-rater packet (`packet.md`, blank `ratings_template.csv`) for `exam_rubric.md`. | Generated questions |
| `score_ratings.py ratings.csv` | Human rubric (`exam_rubric.md`): pass rate (target >= 80 %) and per-criterion rates; refuses blank cells and needs two raters per question for the target. | Ratings |

Metric definitions: a retrieved chunk is relevant when it comes from the evidence document and contains the
whitespace-normalized evidence span. P@3 is standard precision over the top 3 (with one span per question
its ceiling is 0.333); Hit@3 is the share of questions with a relevant chunk in the top 3; R@5 is the share of
evidence spans covered by the top 5; MRR uses the top 8. The ranking is the production code
(`app.ai1.retrieval.rank`) over production chunks; only storage is in memory.

`test_retrieval_eval.py` (CI) checks the gold set and runs the harness with smoke models.

Results (`results/`, local `qwen3:4b-instruct`, Apple M3 Pro):

- `report.md` / `report.json`: retrieval ablation; `generation.json` (+ `-run1`): chat and quiz runs 1 and 2.
- `quiz-fallback/`: the quiz regression after the true/false-to-multiple-choice fallback: 8 of 8 five-question
  quizzes (mean 26.2 s) and 2 of 2 ten-question quizzes (36.1 s and 46.1 s, so < 30 s is not met). Answer keys,
  checked by the AI-1 developer against the cited passages (not a rubric rating): 54 of 60 correct and supported;
  the 6 flawed keys are all true/false (unsupported or over-general statements, one wording trick, one statement
  keyed False because the passage does not state its "because" link); 4 same-fact pairs inside one quiz.
- `exam-rehearsal/exam_drafts.json`: 4 exam drafts generated through Core API on the rehearsal stack.
- `rating/`: the packet for those 64 questions. **No human ratings have been collected.**
