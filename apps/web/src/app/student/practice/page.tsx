"use client";

import { Check, CircleCheck, CircleX, Lightbulb, TrendingDown, TrendingUp } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useRef, useState } from "react";
import {
  api,
  type AttemptResult,
  type Difficulty,
  type Question,
  type Topic,
} from "@/lib/api";
import { percent, plural } from "@/lib/format";
import { useQuery } from "@/lib/use-query";
import { SourceCard } from "@/components/answer";
import { Dial } from "@/components/dashboard/today";
import { useCourse } from "@/components/shell/app-shell";
import { Button, buttonClass } from "@/components/ui/button";
import { ErrorNote, LoadingLines } from "@/components/ui/feedback";
import { PageHeader } from "@/components/ui/page";

const DIFFICULTIES: { value: Difficulty | "mixed"; label: string }[] = [
  { value: "mixed", label: "Mixed" },
  { value: "easy", label: "Easy" },
  { value: "medium", label: "Medium" },
  { value: "hard", label: "Hard" },
];

/** The one main action on each step. The brand colour overrides the plain button. */
const MAIN_BUTTON = "!h-12 !rounded-full !border-0 !bg-brand !px-7 !font-extrabold !text-brand-ink hover:-translate-y-0.5";

interface Answered {
  question: Question;
  result: AttemptResult;
}

// --- Setup ------------------------------------------------------------------

function Setup({
  topics,
  chosen,
  onToggle,
  count,
  setCount,
  difficulty,
  setDifficulty,
  onStart,
  busy,
  error,
}: {
  topics: Topic[];
  chosen: Set<string>;
  onToggle: (id: string) => void;
  count: number;
  setCount: (n: number) => void;
  difficulty: Difficulty | "mixed";
  setDifficulty: (d: Difficulty | "mixed") => void;
  onStart: () => void;
  busy: boolean;
  error: unknown;
}) {
  const chip =
    "flex min-h-12 cursor-pointer items-center gap-3 rounded-2xl border-2 px-4 py-2 text-[15px] transition-colors has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-focus";
  const state = (on: boolean) => (on ? "border-ink bg-sunken font-bold text-ink" : "border-rule text-ink-2 hover:bg-sunken");

  const choices = <T extends string | number>(
    name: string,
    legend: string,
    options: { value: T; label: string }[],
    current: T,
    onPick: (value: T) => void,
  ) => (
    <fieldset>
      <legend className="mb-2 text-sm font-semibold text-ink">{legend}</legend>
      <div className="flex flex-wrap gap-2">
        {options.map((option) => (
          <label key={option.value} className={`${chip} ${state(current === option.value)}`}>
            <input
              type="radio"
              name={name}
              checked={current === option.value}
              onChange={() => onPick(option.value)}
              className="sr-only"
            />
            {current === option.value ? <Check className="size-4" aria-hidden /> : null}
            {option.label}
          </label>
        ))}
      </div>
    </fieldset>
  );

  return (
    <div className="card rise p-6 sm:p-8">
      <fieldset>
        <legend className="text-lg font-bold text-ink">Pick your topics</legend>
        <p className="mt-1 mb-4 text-sm text-ink-2">Leave every topic unticked to practise all of them.</p>
        <ul className="grid gap-3 sm:grid-cols-2">
          {topics.map((topic) => {
            const on = chosen.has(topic.id);
            return (
              <li key={topic.id} className="flex">
                <label className={`${chip} relative w-full ${state(on)}`}>
                  <input type="checkbox" checked={on} onChange={() => onToggle(topic.id)} className="sr-only" />
                  <span
                    aria-hidden
                    className={`flex size-6 shrink-0 items-center justify-center rounded-lg border-2 ${
                      on ? "border-ink bg-brand text-brand-ink" : "border-rule-strong"
                    }`}
                  >
                    {on ? <Check className="size-4" strokeWidth={3} /> : null}
                  </span>
                  {topic.name}
                </label>
              </li>
            );
          })}
        </ul>
      </fieldset>

      <div className="mt-7 grid gap-6 lg:grid-cols-2">
        {choices("count", "How many questions", [5, 10, 15, 20].map((n) => ({ value: n, label: String(n) })), count, setCount)}
        {choices("difficulty", "Difficulty", DIFFICULTIES, difficulty, setDifficulty)}
      </div>

      {error ? (
        <div className="mt-5">
          <ErrorNote error={error} />
        </div>
      ) : null}

      <div className="mt-8 border-t border-rule pt-6">
        <Button busy={busy} onClick={onStart} className={MAIN_BUTTON}>
          Start practising
        </Button>
      </div>
    </div>
  );
}

// --- Feedback after an answer ------------------------------------------------

function Feedback({ result }: { result: AttemptResult }) {
  const change = result.mastery.mastery - result.masteryBefore;
  const up = change >= 0;
  return (
    <div
      className={`rise mt-6 rounded-2xl border p-5 ${
        result.correct ? "border-good/40 bg-good-wash" : "border-crit/40 bg-crit-wash"
      }`}
    >
      <p
        className={`flex items-center gap-2 font-bold ${result.correct ? "text-good-ink" : "text-crit-ink"}`}
      >
        {result.correct ? (
          <CircleCheck className="size-5" aria-hidden />
        ) : (
          <CircleX className="size-5" aria-hidden />
        )}
        {result.correct ? "Correct" : "Not quite. The right answer is marked above."}
      </p>
      <p className="reading mt-2 text-ink">{result.explanation}</p>

      <p className="mt-3 flex items-center gap-1.5 text-sm font-semibold text-ink">
        {up ? (
          <TrendingUp className="size-4 text-good-ink" aria-hidden />
        ) : (
          <TrendingDown className="size-4 text-crit-ink" aria-hidden />
        )}
        {result.mastery.topicName} mastery {percent(result.masteryBefore)} &rarr;{" "}
        {percent(result.mastery.mastery)}
      </p>

      <ul className="mt-3">
        <SourceCard citation={result.citation} />
      </ul>
    </div>
  );
}

// --- Summary ----------------------------------------------------------------

function Summary({ answered, onAgain }: { answered: Answered[]; onAgain: () => void }) {
  const correct = answered.filter((a) => a.result.correct).length;
  const byTopic = new Map<string, { name: string; before: number; after: number; total: number; right: number }>();
  for (const { result } of answered) {
    const row = byTopic.get(result.mastery.topicId);
    if (row) {
      row.after = result.mastery.mastery;
      row.total += 1;
      row.right += result.correct ? 1 : 0;
    } else {
      byTopic.set(result.mastery.topicId, {
        name: result.mastery.topicName,
        before: result.masteryBefore,
        after: result.mastery.mastery,
        total: 1,
        right: result.correct ? 1 : 0,
      });
    }
  }

  return (
    <div className="rise space-y-4">
      <section className="focus-card flex flex-wrap items-center justify-between gap-6 rounded-3xl p-7 text-cover-ink sm:p-9">
        <div>
          <p className="text-sm font-semibold text-cover-muted">Practice finished</p>
          <h2 className="reading mt-2 text-4xl font-semibold">
            {correct} of {answered.length} correct
          </h2>
        </div>
        <Dial value={correct / answered.length} caption="correct" />
      </section>

      <div className="card p-6">
      <table className="table-grid w-full">
        <caption className="sr-only">Mastery change by topic</caption>
        <thead>
          <tr>
            <th scope="col">Topic</th>
            <th scope="col" className="num">Correct</th>
            <th scope="col" className="num">Mastery</th>
          </tr>
        </thead>
        <tbody>
          {[...byTopic.entries()].map(([id, row]) => (
            <tr key={id}>
              <td className="font-semibold text-ink">{row.name}</td>
              <td className="num">{row.right} of {row.total}</td>
              <td className="num">
                <span className="text-ink-3">{percent(row.before)}</span>
                <span aria-hidden> &rarr; </span>
                <span className="sr-only">to</span>
                <span className="font-semibold text-ink">{percent(row.after)}</span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <div className="mt-6 flex flex-wrap items-center gap-3">
        <Button onClick={onAgain} className={MAIN_BUTTON}>
          Practise again
        </Button>
        <Link href="/student" className={buttonClass("secondary")}>
          Back to today
        </Link>
      </div>
      </div>
    </div>
  );
}

// --- The screen --------------------------------------------------------------

function Practice() {
  const course = useCourse();
  const params = useSearchParams();
  const preselected = params.get("topic");

  const topics = useQuery(`topics:${course.id}`, () => api.listTopics(course.id));

  // A topic can arrive in the URL from a dashboard recommendation.
  const [chosen, setChosen] = useState<Set<string>>(() =>
    preselected ? new Set([preselected]) : new Set(),
  );
  const [count, setCount] = useState(5);
  const [difficulty, setDifficulty] = useState<Difficulty | "mixed">("mixed");

  const [questions, setQuestions] = useState<Question[] | null>(null);
  const [index, setIndex] = useState(0);
  const [picked, setPicked] = useState<string | null>(null);
  const [hintShown, setHintShown] = useState(false);
  /** When the current question appeared, for the response time sent with an attempt. */
  const startedAt = useRef(0);
  const [result, setResult] = useState<AttemptResult | null>(null);
  const [answered, setAnswered] = useState<Answered[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState(false);

  function toggle(id: string) {
    setChosen((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function start() {
    setBusy(true);
    setError(null);
    try {
      const set = await api.generateQuiz(course.id, {
        // Ignore ids that are not in this course (a stale ?topic= link).
        topicIds: [...chosen].filter((id) => topics.data?.some((t) => t.id === id)),
        count,
        difficulty,
      });
      setQuestions(set);
      setIndex(0);
      setPicked(null);
      setHintShown(false);
      setResult(null);
      setAnswered([]);
      setDone(false);
      startedAt.current = Date.now();
    } catch (reason) {
      setError(reason);
    } finally {
      setBusy(false);
    }
  }

  async function check() {
    if (!questions || picked === null) return;
    setBusy(true);
    setError(null);
    try {
      const outcome = await api.submitAttempt(course.id, {
        questionId: questions[index].id,
        answer: picked,
        hintCount: hintShown ? 1 : 0,
        responseMs: Date.now() - startedAt.current,
      });
      setResult(outcome);
      setAnswered((list) => [...list, { question: questions[index], result: outcome }]);
    } catch (reason) {
      setError(reason);
    } finally {
      setBusy(false);
    }
  }

  function next() {
    if (!questions) return;
    if (index + 1 >= questions.length) {
      setDone(true);
      return;
    }
    setIndex((i) => i + 1);
    setPicked(null);
    setHintShown(false);
    setResult(null);
    startedAt.current = Date.now();
  }

  if (topics.error) return <ErrorNote error={topics.error} onRetry={topics.reload} />;
  if (!topics.data) return <LoadingLines label="Loading topics" />;

  if (done) {
    return (
      <>
        <PageHeader title="Practice" />
        <Summary answered={answered} onAgain={() => { setQuestions(null); setDone(false); }} />
      </>
    );
  }

  if (!questions) {
    return (
      <>
        <PageHeader
          title="Practice"
          description="Questions are generated from this course's materials, and every answer cites where it came from."
        />
        <Setup
          topics={topics.data}
          chosen={chosen}
          onToggle={toggle}
          count={count}
          setCount={setCount}
          difficulty={difficulty}
          setDifficulty={setDifficulty}
          onStart={() => void start()}
          busy={busy}
          error={error}
        />
      </>
    );
  }

  const question = questions[index];
  const correct = answered.filter((a) => a.result.correct).length;

  return (
    <div className="mx-auto max-w-3xl">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-lg font-bold text-ink">
          Question {index + 1} of {questions.length}
        </h1>
        <div className="flex items-center gap-3">
          {answered.length > 0 ? (
            <span className="text-sm text-ink-2">{plural(correct, "correct answer")} so far</span>
          ) : null}
          <Button variant="quiet" onClick={() => { setQuestions(null); setAnswered([]); }}>
            End set
          </Button>
        </div>
      </div>

      <div
        role="progressbar"
        aria-label="Progress through this set"
        aria-valuemin={0}
        aria-valuemax={questions.length}
        aria-valuenow={answered.length}
        className="mb-5 flex gap-1.5"
      >
        {questions.map((item, i) => (
          <span
            key={item.id}
            className={`h-2 flex-1 rounded-full transition-colors ${
              i < answered.length ? "bg-series" : i === index ? "bg-ink" : "bg-series-track"
            }`}
          />
        ))}
      </div>

      {/* The key replays the entrance for each new question. */}
      <div key={question.id} className="card rise p-6 sm:p-9">
        <p className="text-sm font-semibold text-ink-3">
          {question.topicName} · {question.difficulty}
        </p>
        <h2 className="reading mt-3 text-2xl leading-snug font-semibold text-ink">{question.stem}</h2>

        <fieldset className="mt-6" disabled={result !== null}>
          <legend className="sr-only">Choose an answer</legend>
          <ul className="space-y-3">
            {question.choices.map((choice, i) => {
              const isPicked = picked === choice;
              const isRight = result?.correctAnswer === choice;
              const wrongPick = result !== null && isPicked && !result.correct;
              return (
                <li key={choice}>
                  <label
                    className={`relative flex min-h-16 items-center gap-4 rounded-2xl border-2 px-4 py-3 transition has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-focus ${
                      result === null ? "cursor-pointer hover:-translate-y-0.5 motion-reduce:transition-none" : ""
                    } ${
                      result !== null && isRight
                        ? "border-good bg-good-wash"
                        : wrongPick
                          ? "border-crit bg-crit-wash"
                          : isPicked
                            ? "border-ink bg-sunken"
                            : "border-rule hover:bg-sunken"
                    }`}
                  >
                    <input
                      type="radio"
                      name="choice"
                      value={choice}
                      checked={isPicked}
                      onChange={() => setPicked(choice)}
                      className="sr-only"
                    />
                    <span
                      aria-hidden
                      className={`flex size-9 shrink-0 items-center justify-center rounded-xl font-extrabold ${
                        isPicked ? "bg-brand text-brand-ink" : "bg-sunken text-ink"
                      }`}
                    >
                      {String.fromCharCode(65 + i)}
                    </span>
                    <span className="reading min-w-0 flex-1 text-ink">{choice}</span>
                    {result !== null && isRight ? (
                      <span className="flex items-center gap-1.5 text-sm font-bold text-good-ink">
                        <CircleCheck className="size-5" aria-hidden />
                        Correct
                      </span>
                    ) : wrongPick ? (
                      <span className="flex items-center gap-1.5 text-sm font-bold text-crit-ink">
                        <CircleX className="size-5" aria-hidden />
                        Your answer
                      </span>
                    ) : null}
                  </label>
                </li>
              );
            })}
          </ul>
        </fieldset>

        {hintShown && !result ? (
          <p className="rise mt-5 flex gap-2 rounded-2xl bg-warn-wash px-4 py-3 text-warn-ink">
            <Lightbulb className="mt-0.5 size-4 shrink-0" aria-hidden />
            <span className="min-w-0">{question.hint}</span>
          </p>
        ) : null}

        {error ? (
          <div className="mt-4">
            <ErrorNote error={error} />
          </div>
        ) : null}

        {result ? <Feedback result={result} /> : null}

        <div className="mt-7 flex flex-wrap items-center gap-3">
          {result ? (
            <Button onClick={next} className={MAIN_BUTTON}>
              {index + 1 >= questions.length ? "See results" : "Next question"}
            </Button>
          ) : (
            <>
              <Button busy={busy} disabled={picked === null} onClick={() => void check()} className={MAIN_BUTTON}>
                Check answer
              </Button>
              {!hintShown && question.hint ? (
                <Button
                  variant="secondary"
                  icon={<Lightbulb className="size-4" aria-hidden />}
                  onClick={() => setHintShown(true)}
                >
                  Show a hint
                </Button>
              ) : null}
            </>
          )}
        </div>
      </div>
    </div>
  );
}

export default function PracticePage() {
  return (
    <Suspense fallback={<LoadingLines label="Loading practice" />}>
      <Practice />
    </Suspense>
  );
}
