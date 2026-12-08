# AI-2 mastery provider: studygraph.mastery/1 (real implementation)

**Status: implemented behind `MASTERY_PROVIDER=real` (default `fixture`).** The open points are
settled in [decision 0002](decisions/0002-mastery-signoff.md), accepted by CE-1 and AI-2 on
2026-12-04. CE turns on `MASTERY_DELIVERY_ENABLED` only when the other activation prerequisites
hold, and then in CE's order.
Code: `services/ai-service/app/mastery/`. Offline fit and baseline: `eval/mastery/`.
Wire contract: [ai-mastery-integration.md](ai-mastery-integration.md) (unchanged).

## Model

Bayesian Knowledge Tracing, one chain per (learner, topic), with **topic-agnostic** parameters:
P(init), P(transit), and guess/slip per difficulty (easy, medium, hard). The question type
raises guess to its chance rate (mcq 0.25, true_false 0.5). `mastery` = P(learned) after the
last applied event. `hint_used` and `response_ms` are ignored (untrusted telemetry).
P(learned) is kept within [0.0001, 0.9999] (since `1.0.1-assist09`): unbounded, about 30
correct answers in a row rounded it to exactly 1.0, after which wrong answers could not lower it.

Why BKT and not item IRT or DKT: events carry no question id, cross-topic order is approximate
(DKT unsupported by the contract), and course topics are new UUIDs, so per-skill ASSISTments
parameters cannot transfer. Only what the wire carries is used, offline and online.

Parameters live in a JSON file whose `model.name`/`model.version` are what CE pins
(`MASTERY_MODEL_NAME`/`_VERSION`). The served default is `params/bkt_assist09.json`
(`studygraph-bkt` / `1.0.1-assist09`), fitted by `eval/mastery/run_baseline.py --write-params`;
`params/bkt_prior.json` keeps the literature priors (`0.1.1-prior`) for comparison. After a
parameter upgrade each topic is re-folded from its stored events, so one chain never mixes two
parameter sets. A topic records the model name and version that folded it (`name/version`), so
a renamed model that reuses a version string is re-folded too. Topics stored before this key
carried only the version, so each is re-folded once, with the same result, on its next batch.

## Offline evaluation (ASSISTments 2009-2010 skill builder, corrected)

Next-answer prediction on held-out students: 3,331 training and 832 test users, 206,531 / 52,778
answers, 145 skills; difficulty = tercile of the problem's correct rate on training users only.
Full output: `eval/mastery/results/assist09.json`. These numbers are from AI-2's run, recorded
in that file. The CE-1 review on 2026-12-04 checked the code, the tests and the synthetic run, but
did not re-run the real dataset, which is not in the repository.

**Dataset.** Download the "corrected, collapsed" skill builder CSV from
<https://sites.google.com/site/assistmentsdata/home/2009-2010-assistment-data/skill-builder-data-2009-2010>
and keep it outside the repository (for example `D:/data/assistments/`). The results above are
for `skill_builder_data_corrected_collapsed.csv`, 64,412,812 bytes, SHA-256
`162ef8d2d28bcbfea6591a282994062bd8d5eaa00636544292a0d268dca6e5da`.
Check it with `sha256sum` or `Get-FileHash -Algorithm SHA256`.
`run_baseline.py` records the hash in the results and warns when it differs.

| Model | AUC | Macro-F1 | Balanced acc. | Brier | Log loss | ECE |
| --- | --- | --- | --- | --- | --- | --- |
| Majority (constant) | 0.500 | 0.392 | 0.500 | 0.229 | 0.651 | 0.015 |
| Logistic regression, topic-agnostic (week-1 baseline) | 0.718 | 0.638 | 0.633 | 0.199 | 0.584 | 0.035 |
| Logistic regression + skill intercepts (not deployable, reference) | 0.722 | 0.640 | 0.635 | 0.198 | 0.580 | 0.032 |
| BKT, unbounded (reference) | 0.713 | 0.625 | 0.623 | 0.200 | 0.587 | 0.035 |
| BKT, guess/slip ≤ 0.3 (fitted) | 0.713 | 0.601 | 0.604 | 0.200 | 0.588 | 0.038 |
| **BKT as served (MCQ guess floor 0.25)** | **0.713** | **0.602** | **0.604** | **0.200** | **0.587** | **0.037** |

- **Choice of metrics.** F1 and accuracy on the "correct" class are left out of the table but kept in
  the JSON. 65 % of answers are correct, so the constant predictor scores F1 0.785 on that class:
  above both logistic models (0.780 and 0.782) and just below BKT (0.790), although its accuracy is
  the lowest (0.646). Macro-F1 and balanced accuracy weight both classes equally. ECE is the expected
  calibration error over 10 equal-width bins.
- **The served configuration is now evaluated (audit B4).** The last row applies the MCQ guess
  floor exactly as `BktParams.emission` does; a test checks that it matches the service.
  The floor applies only to MCQ answers, which are 7.5 % of the test answers, so it changes the
  scores by under 0.001. This shows that the floor rarely binds on ASSISTments, not what it does
  in a course whose quizzes are mostly MCQ.
- **Calibration** (`reliability_bkt_served` in the JSON). The served model overestimates the
  chance of a correct answer at the top of the scale:
  - predicted 0.68 vs observed 0.62 in the 0.6–0.7 bin;
  - predicted 0.94 vs observed 0.89 in the 0.9–1.0 bin.
  It underestimates it in the 0.2–0.5 range (for example 0.44 vs 0.49).
- **Versions.** The BKT rows are for `1.0.1-assist09`, fitted with P(learned) bounded as served.
  The earlier 1.0.0 scored AUC 0.710 and log loss 0.589, because its fit could not recover from
  saturated chains.
- **Bounds.** The unbounded fit is degenerate: easy-item guess sits at its 0.45 ceiling and
  hard-item slip is 0.44. Bounding guess and slip at 0.3 costs under 0.001 AUC.
- **Served parameters.** P(init) 0.75, P(transit) 0.10. Guess/slip: easy 0.30/0.05, medium
  0.25/0.19, hard 0.08/0.30.
- **Why BKT over the logistic model.** The logistic model is slightly stronger (0.005 AUC), but
  BKT gives an interpretable P(learned) per topic, which the dashboard and recommendations need.

### Limitations and sensitivity checks

**B2: the prior.** P(init) = 0.75 is ASSISTments' population prior and only an assumption for a
new chemistry course. The table compares it with the literature prior P(init) = 0.3
(`params/bkt_prior.json`), keeping every other served parameter
(`p_init_sensitivity` in the JSON).

| P(init) | AUC (all) | Log loss (all) | ECE (all) | ECE (first 3 answers) | Mastery after 1 correct | After correct, wrong, correct | After 5 correct |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0.75 (served) | 0.713 | 0.587 | 0.037 | 0.039 | 0.92 | 0.92 | 0.999 |
| 0.3 | 0.697 | 0.614 | 0.080 | 0.174 | 0.62 | 0.68 | 0.996 |

(The mastery columns are for MCQ items of medium difficulty.)

- On ASSISTments the fitted prior is better on every probability metric.
- The prior matters mainly for the first few answers on a topic (38 % of test answers are among a
  topic's first 3). After about 5 answers both priors give the same mastery.
- **What to do:** we keep 0.75 because it is fitted, while 0.3 would be a guess. The dashboard
  labels the value as an estimate. Once StudyGraph has attempts, refit P(init) alone on the
  topics' first answers. With 0.75, the predicted first-answer correct rate on a medium MCQ is
  0.67; an observed rate well below that means the prior is too high.

**B3: difficulty labels.** In training, difficulty is the empirical tercile of each problem's
correct rate. In serving, it is AI-1's generator label. The `difficulty_check` in the JSON shows
what poorly calibrated labels would cost:

| Difficulty labels at test time | AUC | Log loss | ECE |
| --- | --- | --- | --- |
| Empirical terciles (as fitted) | 0.713 | 0.587 | 0.037 |
| All "medium" (no label information) | 0.674 | 0.605 | 0.035 |
| Shuffled (labels uncorrelated with difficulty) | 0.653 | 0.636 | 0.058 |

- Random labels are worse than no labels.
- **What to do:** once StudyGraph attempts exist, check that the correct rate per generator label
  is ordered easy > medium > hard. If it is not, serve "medium" for every event.
- Serving "medium" for every event is a change of input, not of parameters. It still needs a new
  model version, because the outputs change.

**True/false items are not evaluated.** ASSISTments has no true/false items, so the served
`true_false` guess floor (0.5, with slip capped at 0.49) has no offline evidence. With that floor a
true/false answer, right or wrong, moves mastery less than an MCQ answer of the same difficulty.
- **What to do:** once StudyGraph attempts exist, compare predicted and observed correct rates on
  true/false items separately from MCQ.

**B5: no forgetting.** As in standard BKT, mastery drops only after wrong answers and never with
time; a topic not practised for months keeps its last value. The review schedule partly
compensates, because it asks for spaced repetitions of a topic even when its mastery is high.

## Review scheduling

Fixed expanding intervals (plan cut item 4): 1 day if the last answer was wrong or mastery
< 0.6, else 1, 2, 4, 7, 14, 30, 60 days by correct streak, anchored at the last event's
`submitted_at`, clamped to [now, now + 364 days] (overdue = due now).

## State and guarantees

SQLite at `MASTERY_STATE_PATH` on the `ai_mastery_state` volume; the AI side writes no core
table. On first start several connections may open the new file at once; switching it to WAL and
creating the tables need an exclusive lock, so each connection retries that setup for up to 30 s
instead of failing with `database is locked` (a restored backup is switched back to WAL the same
way). Exactly once per `(state_epoch, learner_ref, event_id)`; a retried batch returns its
events as `duplicate_event_ids` with the current scores. A batch commits all or nothing.

| Situation | Reply |
| --- | --- |
| Next sequence of the topic | applied |
| Same id at an already applied sequence | duplicate |
| Another id at an applied sequence / id reused elsewhere | 409 `sequence_conflict` / `event_conflict` |
| Gap after the stored sequence (state lost) | 200 with true `attempts_seen` < `through_seq`: CE's StateMismatch; nothing stored |
| Other epoch | 409 `epoch_mismatch` |
| Non-consecutive sequences inside one topic, > `max_events` | 422 |
| `POST /ai/v1/mastery/delete` for the stream (D9) | 200 with the deleted counts (0 when already gone); 409 `reference_conflict` if the stream is another course's |

## Configuration

`MASTERY_PROVIDER=real`, `MASTERY_STATE_EPOCH` (UUID, the value CE pins), `MASTERY_STATE_PATH`,
optional `MASTERY_PARAMS_PATH`, `MASTERY_MAX_EVENTS` (default 200). Index, chat and quiz stay on
the fixture service. In `docker-compose.yml` the epoch is the same `.env` variable CE pins; the AI
service never receives `MASTERY_PSEUDONYM_KEY` or `MASTERY_PSEUDONYM_NAMESPACE`
([ai-mastery-integration.md](ai-mastery-integration.md#configuration)).

## Activation runbook (AI side)

CE-1's [activation order](ai-mastery-integration.md#activation-prerequisites) is the procedure;
this section is what the AI side does and checks at each step. Run the first activation as a
rehearsal on a stack you will delete (below), never on the shared development database.

Before step 1:

- The sign-off items at the end of this document are jointly agreed by CE-1 and AI-2 (decision
  0002, D1–D4 and D10; accepted 2026-12-04).
- CE-1 has approved the model to pin: `studygraph-bkt` / **`1.0.1-assist09`**. Never pin
  `1.0.0-assist09` (saturation bug).
- The deployment's `MASTERY_STATE_EPOCH` exists in `.env` (lower-case UUID, generated once).

Step 1, ai-service in real mode (`MASTERY_PROVIDER=real` in `.env`, then
`docker compose up -d --force-recreate ai-service`):

```sh
curl -s localhost:8001/health
#   "real_profiles": ["mastery"], "mock_profiles": ["index", "chat", "quiz", "recommendations"]
docker compose exec ai-service python -m app.mastery.admin status
#   provider: real / model: studygraph-bkt / 1.0.1-assist09 / configured epoch: <the .env value>
#   integrity: ok
```

If ai-service exits at start, its log names the setting (`MASTERY_STATE_EPOCH` not a lower-case
UUID, `MASTERY_MAX_EVENTS` out of range, unreadable parameter file or state volume). From here on
the `ai_mastery_state` volume must persist: never `docker compose down -v`, never delete the volume.

Step 3, CE's `python -m app.mastery.admin probe` must print `compatible`. What an AI-side cause looks like:

| Probe reason | AI-side cause | Fix |
| --- | --- | --- |
| `mock_service` | `MASTERY_PROVIDER` is not `real` in the running container | Set it; recreate ai-service |
| `model_mismatch` | The pin differs from `status` (`MASTERY_PARAMS_PATH` set to another file, or an old pin) | Correct the pin or the parameter path; never edit a parameter file in place |
| `epoch_mismatch` | ai-service and CE read different `MASTERY_STATE_EPOCH` values | One `.env` value for both; recreate both sides. Harmless at step 3 (`probe` records nothing); once delivery has run it is state loss and no command clears it |
| `unavailable` (`probe_http_503`, connection error) | ai-service down, or its `AI_SERVICE_TOKEN` shorter than 32 characters | Fix and recreate |

After step 4 (delivery on), each answered question should raise the events count in `status` within
one maintenance tick. `0 topics on another parameter version` is expected until a parameter upgrade
(or, once, for topics stored before the key named the model as well as its version).

## Backup and restore

Back up while the service runs (SQLite online backup; consistent, includes the WAL), then copy the
file off the volume:

```sh
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
docker compose exec ai-service python -m app.mastery.admin backup --out /tmp/state-$STAMP.sqlite3
docker compose cp ai-service:/tmp/state-$STAMP.sqlite3 ./ai-mastery-backups/
docker compose exec ai-service rm /tmp/state-$STAMP.sqlite3
```

The backup refuses to overwrite a file and checks the copy with `PRAGMA integrity_check`. It holds
CE's pseudonyms and answer outcomes: keep it out of git and where `.env` is kept.

Restore only to replace a lost or corrupt volume, and only from a backup that is **current**: taken
after the last batch CE delivered (its events count equals what CE's `status` reports as delivered).
An older backup is lost state with extra steps: CE sees `attempts_seen` below its sequence, records
`ai_state_mismatch` and stops delivery, which only the state-loss procedure clears (development:
discard the stack and choose a new epoch; elsewhere CE's M10). With delivery off:

```sh
docker compose stop ai-service
docker compose cp ./ai-mastery-backups/state-<STAMP>.sqlite3 ai-service:/data/mastery/restore.sqlite3
docker compose run --rm --no-deps ai-service sh -c \
  'cd /data/mastery && rm -f state.sqlite3-wal state.sqlite3-shm && mv restore.sqlite3 state.sqlite3'
docker compose start ai-service
docker compose exec ai-service python -m app.mastery.admin status   # same counts as the backup
```

Then CE's `probe` must be `compatible` before delivery is turned back on.

## Retention (decision 0003, D9)

AI learner state is kept only while it is needed:

- **A learner leaves a course.** Core-api calls `POST /ai/v1/mastery/delete` with the stream's
  `learner_ref`, `course_ref` and the pinned epoch. The service deletes every event and topic state
  of that stream in that epoch (`learner_ref` is CE's HMAC of the user and the course, so this is
  one learner in one course) and answers with the counts. Deleting again succeeds with zeros. The
  AI service still reads no core table: it learns about the unenrolment only from this call, made
  by CE's departure hook (revision 0017) once the learner has no student enrollment in the course.
  The service keeps no record of a deletion: a later batch of the stream that starts at
  `topic_seq` 1 recreates state, and one that continues the old numbering is reported as lost
  state. CE therefore never sends a batch of a deleted stream, also after re-enrolment, until the M10
  replay of a new epoch ([ai-mastery-integration.md](ai-mastery-integration.md), `POST /ai/v1/mastery/delete`).
- **After an epoch rotation.** Once the new epoch is pinned on both sides and CE's `probe` is
  `compatible`, drop the old epochs:

  ```sh
  docker compose exec ai-service python -m app.mastery.admin purge-epochs --keep "$MASTERY_STATE_EPOCH" --yes
  ```

  It refuses unless `--keep` equals the service's `MASTERY_STATE_EPOCH`, prints counts only and
  compacts the file.
- **Deleted rows leave the file, with one exception.** The store runs with SQLite `secure_delete`
  and checkpoints the write-ahead log (`TRUNCATE`) after each deletion, so deleted rows are
  overwritten, not left in free pages (a test checks the file bytes). If another connection is
  reading at that moment (a concurrent request, `admin status` or `backup`), the checkpoint stays
  incomplete after the 30 s busy timeout and the deleted rows remain in the `-wal` file until a later
  deletion or purge completes its checkpoint. The deletion itself is committed either way.
- **Backups.** A backup taken before a deletion still holds the deleted learner. Never restore it
  over a newer deletion; delete such backups (or let them expire) instead. The restore rule above
  (only a current backup) already excludes them.

## Rehearsal (disposable stack)

Goal: answer → outbox → provider → `mastery_scores` → dashboard `prediction.kind == "model"`, twice
from an empty volume, plus one deliberate misconfiguration that CE's CLI clears.

1. A separate Compose project (`docker compose -p sg-rehearsal …`) with its own `.env`, fresh
   epoch, key and token; its database marked disposable ([demo-seed.md](demo-seed.md#development-practice-quizzes-ce1-mastery-3)).
2. Activation steps 1–3 above. Seed `demo` and `practice-quiz --round 1`; answer the ten questions.
3. Check: `status` shows one learner stream, two topics and ten events in the configured epoch; CE's
   `status` shows the batch delivered; the dashboard shows a model prediction for both topics.
4. Drill: set the model version pin to `1.0.0-assist09` on CE, recreate CE's services, answer
   once more. CE blocks with `model_mismatch` and the event waits. Restore the pin, recreate,
   `probe` → `compatible`, `clear-model-block --expect-reason model_mismatch`; the waiting event is
   delivered and `status` shows eleven events.
5. Back up, then `docker compose -p sg-rehearsal down -v` (allowed only here) and repeat from 1 with
   a new epoch.

## Tests

```sh
cd services/ai-service && python -m pytest -q tests      # drives CE's own build_request / validate_update
cd eval/mastery && python -m pytest -q test_bkt_fit.py    # parameter recovery; fitter == served model
python run_baseline.py --csv <skill_builder CSV> --out results/assist09.json --version 1.0.1-assist09
```

## Sign-off (decision 0002, accepted by CE-1 and AI-2 on 2026-12-04)

1. For mastery the AI service has no PostgreSQL access (no reads, no writes); the provider keeps
   its own SQLite state and CE-1 writes `mastery_scores` (D2, `CONTRIBUTING.md` updated). AI-1's
   restricted index routines are a separate, unchanged boundary.
2. On lost state the non-duplicate ids are listed under `applied_event_ids` although nothing was
   applied, because the protocol has no third bucket. CE discards the response on StateMismatch (D3).
3. Model identity `studygraph-bkt` / `1.0.1-assist09` from the parameter file, owned by AI-2; the
   epoch is generated and stored per deployment by CE-1 (D4).
4. After real state loss, a development or demo stack is discarded and rebuilt with a new epoch; a
   persistent environment stays blocked until CE's M10 reconciliation exists, which is not
   implemented (D10).
