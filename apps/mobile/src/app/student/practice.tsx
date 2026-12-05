import { router, useLocalSearchParams, type Href } from "expo-router";
import { useRef, useState } from "react";
import { Pressable, StyleSheet, View } from "react-native";

import { SourceCard } from "@/components/answer";
import { useCourse } from "@/components/shell/course";
import { Button } from "@/components/ui/button";
import { Field, Select } from "@/components/ui/field";
import { EmptyState, ErrorNote, LoadingLines } from "@/components/ui/feedback";
import { PageHeader, Panel } from "@/components/ui/page";
import { Screen } from "@/components/ui/screen";
import { Text } from "@/components/ui/text";
import { useTheme } from "@/hooks/use-theme";
import {
  api,
  type AttemptResult,
  type Difficulty,
  type Question,
  type Topic,
} from "@/lib/api";
import { percent, plural } from "@/lib/format";
import { useQuery } from "@/lib/use-query";

const DIFFICULTIES: { value: Difficulty | "mixed"; label: string }[] = [
  { value: "mixed", label: "Mixed" },
  { value: "easy", label: "Easy" },
  { value: "medium", label: "Medium" },
  { value: "hard", label: "Hard" },
];

const COUNTS = [5, 10, 15, 20];

interface Answered {
  question: Question;
  result: AttemptResult;
}

export default function PracticeScreen() {
  const params = useLocalSearchParams<{ topic?: string }>();
  const preselected = typeof params.topic === "string" ? params.topic : undefined;

  // A recommendation can send us a topic. Re-mount the session when it does,
  // so the setup starts with that topic selected without an effect.
  return <PracticeSession key={preselected ?? "all"} preselected={preselected} />;
}

function PracticeSession({ preselected }: { preselected?: string }) {
  const course = useCourse();
  const p = useTheme();

  const topics = useQuery(`topics:${course.id}`, () => api.listTopics(course.id));

  const [chosen, setChosen] = useState<Set<string>>(() =>
    preselected ? new Set([preselected]) : new Set(),
  );

  const [count, setCount] = useState(5);
  const [difficulty, setDifficulty] = useState<Difficulty | "mixed">("mixed");

  const [questions, setQuestions] = useState<Question[] | null>(null);
  const [index, setIndex] = useState(0);
  const [picked, setPicked] = useState<string | null>(null);
  const [hintShown, setHintShown] = useState(false);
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
        topicIds: [...chosen],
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
    setIndex((current) => current + 1);
    setPicked(null);
    setHintShown(false);
    setResult(null);
    startedAt.current = Date.now();
  }

  if (topics.error) {
    return (
      <Screen>
        <ErrorNote error={topics.error} onRetry={topics.reload} />
      </Screen>
    );
  }
  if (!topics.data) {
    return (
      <Screen>
        <LoadingLines lines={5} />
      </Screen>
    );
  }

  if (done) {
    return (
      <Summary
        answered={answered}
        onAgain={() => {
          setQuestions(null);
          setDone(false);
        }}
      />
    );
  }

  if (!questions) {
    return (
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
    );
  }

  const question = questions[index];
  const progress = (index + (result ? 1 : 0)) / questions.length;

  return (
    <Screen>
      <PageHeader
        title="Practice"
        description={`Question ${index + 1} of ${questions.length}`}
        actions={
          <Button
            variant="quiet"
            onPress={() => {
              setQuestions(null);
              setAnswered([]);
            }}
          >
            End set
          </Button>
        }
      />

      <View
        accessibilityLabel="Progress through this set"
        style={{ height: 6, borderRadius: 3, backgroundColor: p.seriesTrack, marginBottom: 16, overflow: "hidden" }}
      >
        <View
          style={{ height: "100%", width: `${progress * 100}%`, backgroundColor: p.series, borderRadius: 3 }}
        />
      </View>

      <Panel>
        <Text variant="small" weight="600" tone="ink3">
          {question.topicName} · {question.difficulty}
        </Text>
        <Text variant="subtitle" style={{ marginTop: 8 }}>
          {question.stem}
        </Text>

        <View style={{ gap: 8, marginTop: 14 }}>
          {question.choices.map((choice) => {
            const isPicked = picked === choice;
            const isRight = result?.correctAnswer === choice;
            const wrongPick = result !== null && isPicked && !result.correct;

            const borderColor = result !== null && isRight
              ? p.good
              : wrongPick
                ? p.crit
                : isPicked
                  ? p.ruleStrong
                  : p.rule;
            const backgroundColor = result !== null && isRight
              ? p.goodWash
              : wrongPick
                ? p.critWash
                : isPicked
                  ? p.sunken
                  : p.surface;

            return (
              <Pressable
                key={choice}
                accessibilityRole="radio"
                accessibilityState={{ selected: isPicked, disabled: result !== null }}
                disabled={result !== null}
                onPress={() => setPicked(choice)}
                style={({ pressed }) => [
                  styles.choice,
                  {
                    borderColor,
                    backgroundColor: pressed && result === null ? p.sunken : backgroundColor,
                  },
                ]}
              >
                <View
                  style={{
                    width: 18,
                    height: 18,
                    borderRadius: 9,
                    borderWidth: 1.5,
                    borderColor: isPicked ? p.series : p.ruleStrong,
                    alignItems: "center",
                    justifyContent: "center",
                    marginTop: 2,
                  }}
                >
                  {isPicked ? (
                    <View style={{ width: 8, height: 8, borderRadius: 4, backgroundColor: p.series }} />
                  ) : null}
                </View>
                <Text variant="body" style={{ flex: 1 }}>
                  {choice}
                </Text>
                {result !== null && isRight ? (
                  <Text variant="small" weight="700" tone="goodInk">
                    ✓
                  </Text>
                ) : null}
                {wrongPick ? (
                  <Text variant="small" weight="700" tone="critInk">
                    ✕
                  </Text>
                ) : null}
              </Pressable>
            );
          })}
        </View>

        {hintShown && !result ? (
          <View
            style={{
              flexDirection: "row",
              gap: 8,
              marginTop: 14,
              backgroundColor: p.warnWash,
              borderRadius: 8,
              paddingHorizontal: 12,
              paddingVertical: 9,
            }}
          >
            <Text variant="small" style={{ color: p.warnInk }}>
              !
            </Text>
            <Text variant="small" style={{ color: p.warnInk, flex: 1 }}>
              {question.hint}
            </Text>
          </View>
        ) : null}

        {error ? (
          <View style={{ marginTop: 14 }}>
            <ErrorNote error={error} />
          </View>
        ) : null}

        {result ? <Feedback result={result} /> : null}

        <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8, marginTop: 16 }}>
          {result ? (
            <Button variant="primary" onPress={next}>
              {index + 1 >= questions.length ? "See results" : "Next question"}
            </Button>
          ) : (
            <>
              <Button
                variant="primary"
                busy={busy}
                disabled={picked === null}
                onPress={() => void check()}
              >
                Check answer
              </Button>
              {!hintShown && question.hint ? (
                <Button onPress={() => setHintShown(true)}>Show a hint</Button>
              ) : null}
            </>
          )}
        </View>
      </Panel>

      {answered.length > 0 ? (
        <Text variant="small" tone="ink3" style={{ marginTop: 12 }}>
          {plural(answered.filter((a) => a.result.correct).length, "correct answer")} so far.
        </Text>
      ) : null}
    </Screen>
  );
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
  const p = useTheme();
  return (
    <Screen>
      <PageHeader
        title="Practice"
        description="Questions are generated from this course's materials, and every answer cites where it came from."
      />
      <Panel title="Build a practice set" description="Leave every topic unticked to practise all of them.">
        <Text variant="label" style={{ marginBottom: 8 }}>
          Topics
        </Text>
        <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8 }}>
          {topics.map((topic) => {
            const active = chosen.has(topic.id);
            return (
              <Text
                key={topic.id}
                variant="small"
                accessibilityRole="checkbox"
                accessibilityState={{ checked: active }}
                onPress={() => onToggle(topic.id)}
                style={{
                  borderWidth: 1,
                  borderColor: active ? p.series : p.ruleStrong,
                  backgroundColor: active ? p.seriesTrack : p.surface,
                  borderRadius: 999,
                  paddingHorizontal: 12,
                  paddingVertical: 7,
                  color: p.ink,
                }}
              >
                {active ? "✓ " : ""}
                {topic.name}
              </Text>
            );
          })}
        </View>

        <View style={{ flexDirection: "row", gap: 12, marginTop: 16 }}>
          <View style={{ flex: 1 }}>
            <Field label="Questions">
              <Select
                title="How many questions"
                value={String(count)}
                onChange={(value) => setCount(Number(value))}
                options={COUNTS.map((n) => ({ value: String(n), label: `${n} questions` }))}
              />
            </Field>
          </View>
          <View style={{ flex: 1 }}>
            <Field label="Difficulty">
              <Select
                title="Difficulty"
                value={difficulty}
                onChange={(value) => setDifficulty(value as Difficulty | "mixed")}
                options={DIFFICULTIES}
              />
            </Field>
          </View>
        </View>

        {error ? (
          <View style={{ marginTop: 14 }}>
            <ErrorNote error={error} />
          </View>
        ) : null}

        <View style={{ marginTop: 16, alignItems: "flex-start" }}>
          <Button variant="primary" busy={busy} onPress={onStart}>
            Start practising
          </Button>
        </View>
      </Panel>
    </Screen>
  );
}

// --- Feedback after an answer ------------------------------------------------

function Feedback({ result }: { result: AttemptResult }) {
  const p = useTheme();
  const change = result.mastery.mastery - result.masteryBefore;
  const up = change >= 0;

  return (
    <View
      style={{
        marginTop: 16,
        borderRadius: 8,
        borderWidth: 1,
        borderColor: result.correct ? p.good : p.crit,
        backgroundColor: result.correct ? p.goodWash : p.critWash,
        padding: 14,
        gap: 10,
      }}
    >
      <Text variant="label" tone={result.correct ? "goodInk" : "critInk"}>
        {result.correct ? "✓ Correct" : "✕ Not quite. The right answer is marked above."}
      </Text>
      <Text variant="body">{result.explanation}</Text>
      <Text variant="small" weight="600">
        {up ? "↑" : "↓"} {result.mastery.topicName} mastery {percent(result.masteryBefore)} →{" "}
        {percent(result.mastery.mastery)}
      </Text>
      <SourceCard citation={result.citation} />
    </View>
  );
}

// --- Summary ----------------------------------------------------------------

function Summary({ answered, onAgain }: { answered: Answered[]; onAgain: () => void }) {
  const p = useTheme();
  const correct = answered.filter((a) => a.result.correct).length;
  const byTopic = new Map<
    string,
    { name: string; before: number; after: number; total: number; right: number }
  >();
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

  if (answered.length === 0) {
    return (
      <Screen>
        <PageHeader title="Practice" />
        <EmptyState title="No answers yet">Start a set to see your results here.</EmptyState>
      </Screen>
    );
  }

  return (
    <Screen>
      <PageHeader title="Practice" />
      <Panel title="Practice finished">
        <Text variant="metric">
          {correct} of {answered.length} correct
        </Text>
        <Text variant="body" tone="ink2" style={{ marginTop: 3 }}>
          {percent(correct / answered.length)} on this set.
        </Text>

        <View style={{ marginTop: 16 }}>
          {[...byTopic.entries()].map(([id, row], index) => (
            <View
              key={id}
              style={{
                paddingVertical: 10,
                borderTopWidth: index === 0 ? 0 : StyleSheet.hairlineWidth,
                borderTopColor: p.rule,
              }}
            >
              <Text variant="label">{row.name}</Text>
              <View style={{ flexDirection: "row", justifyContent: "space-between", marginTop: 3 }}>
                <Text variant="small" tone="ink2">
                  {row.right} of {row.total} correct
                </Text>
                <Text variant="small">
                  <Text variant="small" tone="ink3">
                    {percent(row.before)}
                  </Text>{" "}
                  → <Text variant="small" weight="600">{percent(row.after)}</Text>
                </Text>
              </View>
            </View>
          ))}
        </View>

        <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8, marginTop: 18 }}>
          <Button variant="primary" onPress={onAgain}>
            Practise again
          </Button>
          <Button onPress={() => router.push("/student" as Href)}>Back to today</Button>
        </View>
      </Panel>
    </Screen>
  );
}

const styles = StyleSheet.create({
  choice: {
    flexDirection: "row",
    alignItems: "flex-start",
    gap: 10,
    borderWidth: 1,
    borderRadius: 8,
    paddingHorizontal: 12,
    paddingVertical: 11,
  },
});
