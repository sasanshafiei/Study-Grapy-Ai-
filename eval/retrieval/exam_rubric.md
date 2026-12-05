# Exam and quiz question quality rubric (AI-1 evaluation)

Target: at least **80 %** of rated questions pass. Rate every question in `quiz_questions.csv` (written by
`run_generation.py`) or every exam draft returned by `POST /ai/v1/exam/generate`. Use at least two raters
from the course team; a question passes when the majority of raters give it 1 on **all five** criteria.

| Criterion | 1 (meets) | 0 (fails) |
|---|---|---|
| `correct` | The keyed answer is right and is the only right answer. | Wrong key, or more than one defensible answer. |
| `grounded` | The cited passages alone support the question, the answer and the explanation. | Needs outside knowledge, or the citation does not support it. |
| `clear` | Unambiguous wording a student at this level can read once and understand. | Ambiguous, trick wording, or grammatically broken. |
| `distractors` | MCQ: every wrong choice is plausible but clearly wrong per the material. True/false and short answer: the statement or prompt tests one idea. | Absurd, overlapping or partially correct distractors; double-barrelled statements. |
| `aligned` | Difficulty (and Bloom level, for exam drafts) matches what was requested. | Clearly easier/harder or a different cognitive level. |

Prepare the packet (questions, keyed answers, explanations and the verbatim cited passages) and a blank sheet:

```
python eval/retrieval/rating_sheet.py rating/ results/quiz_questions.csv exam_drafts.json
```

Raters read `rating/packet.md` and fill `rating/ratings_template.csv` (header
`question_id,rater,correct,grounded,clear,distractors,aligned,notes`, one row per question and rater, 0 or 1 per
criterion). Score with `python eval/retrieval/score_ratings.py rating/ratings_template.csv`: blank cells are refused,
and the target counts as met only when every question has at least two raters.

Status: the packet in `results/rating/` is prepared; **no human ratings have been collected yet**. Until course-team
raters fill the sheet, the 80 % target is unmeasured (the AI-side answer-key checks in the plan are automated
checks, not this rubric).
