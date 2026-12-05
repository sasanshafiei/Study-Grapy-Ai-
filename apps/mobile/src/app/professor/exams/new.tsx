import { router, type Href } from "expo-router";
import { useState } from "react";
import { View } from "react-native";

import { useCourse } from "@/components/shell/course";
import { Button } from "@/components/ui/button";
import { Field, Input, Select } from "@/components/ui/field";
import { ErrorNote, LoadingLines } from "@/components/ui/feedback";
import { PageHeader, Panel } from "@/components/ui/page";
import { Screen } from "@/components/ui/screen";
import { Text } from "@/components/ui/text";
import { useTheme } from "@/hooks/use-theme";
import {
  api,
  type BlueprintRow,
  type Difficulty,
  type QuestionType,
} from "@/lib/api";
import { plural } from "@/lib/format";
import { useQuery } from "@/lib/use-query";

const TYPES: { value: QuestionType; label: string; points: number }[] = [
  { value: "mcq", label: "Multiple choice", points: 5 },
  { value: "true_false", label: "True or false", points: 2 },
  { value: "short", label: "Short answer", points: 10 },
];

const DIFFICULTIES: { value: Difficulty; label: string }[] = [
  { value: "easy", label: "Easy" },
  { value: "medium", label: "Medium" },
  { value: "hard", label: "Hard" },
];

export default function NewExamScreen() {
  const course = useCourse();
  const p = useTheme();
  const topics = useQuery(`topics:${course.id}`, () => api.listTopics(course.id));

  const [title, setTitle] = useState("");
  const [rows, setRows] = useState<BlueprintRow[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [titleError, setTitleError] = useState<string | null>(null);

  const total = rows.reduce((n, row) => n + row.count, 0);
  const points = rows.reduce((n, row) => n + row.count * row.pointsEach, 0);

  function addRow() {
    const firstTopic = topics.data?.[0];
    if (!firstTopic) return;
    setRows((current) => [
      ...current,
      {
        topicId: firstTopic.id,
        type: "mcq",
        difficulty: "medium",
        count: 5,
        pointsEach: 5,
      },
    ]);
  }

  function patchRow(index: number, patch: Partial<BlueprintRow>) {
    setRows((current) =>
      current.map((row, i) => {
        if (i !== index) return row;
        const next = { ...row, ...patch };
        // Changing the question type resets points to that type's default.
        if (patch.type && patch.type !== row.type) {
          next.pointsEach = TYPES.find((type) => type.value === patch.type)?.points ?? row.pointsEach;
        }
        return next;
      }),
    );
  }

  function countFrom(text: string, min: number, max: number): number {
    return Math.max(min, Math.min(max, Number(text.replace(/[^0-9]/g, "")) || min));
  }

  async function create() {
    if (!title.trim()) {
      setTitleError("Give the exam a name, so you can find it later.");
      return;
    }
    if (rows.length === 0) {
      setError(new Error("Add at least one line to the blueprint."));
      return;
    }
    setBusy(true);
    setError(null);
    setTitleError(null);
    try {
      const exam = await api.createExam(course.id, title, rows);
      router.replace(`/professor/exams/${exam.id}` as Href);
    } catch (reason) {
      setError(reason);
      setBusy(false);
    }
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

  const topicOptions = topics.data.map((topic) => ({ value: topic.id, label: topic.name }));

  return (
    <Screen keyboard>
      <PageHeader
        title="Build an exam"
        description="Say what the exam should cover. StudyGraph drafts the questions from this course's materials, and you review every one before it counts."
        onBack={() => router.replace("/professor/exams" as Href)}
      />

      <View style={{ gap: 12 }}>
        <Panel>
          <Field
            label="Exam name"
            hint="Students never see this; it is how you find the exam later."
            error={titleError}
          >
            <Input
              value={title}
              onChangeText={(value) => {
                setTitle(value);
                setTitleError(null);
              }}
              placeholder="Midterm 2: Thermochemistry and Equilibrium"
            />
          </Field>
        </Panel>

        <Panel
          title="Blueprint"
          description="One line per group of questions."
          actions={
            <Button size="sm" onPress={addRow}>
              Add a line
            </Button>
          }
        >
          {rows.length === 0 ? (
            <View
              style={{
                borderWidth: 1,
                borderStyle: "dashed",
                borderColor: p.ruleStrong,
                borderRadius: 8,
                paddingHorizontal: 16,
                paddingVertical: 26,
              }}
            >
              <Text variant="small" tone="ink2" center>
                No lines yet. Add one to say which topic to cover and how many questions to
                write.
              </Text>
            </View>
          ) : (
            <View style={{ gap: 12 }}>
              {rows.map((row, index) => (
                <View
                  key={index}
                  style={{
                    borderWidth: 1,
                    borderColor: p.rule,
                    borderRadius: 8,
                    padding: 12,
                    gap: 10,
                  }}
                >
                  <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
                    <Text variant="label" style={{ flex: 1 }}>
                      Line {index + 1}
                    </Text>
                    <Button
                      size="sm"
                      variant="danger"
                      accessibilityLabel={`Remove line ${index + 1}`}
                      onPress={() =>
                        setRows((current) => current.filter((_, i) => i !== index))
                      }
                    >
                      Remove
                    </Button>
                  </View>

                  <Field label="Topic">
                    <Select
                      title="Topic"
                      value={row.topicId}
                      onChange={(value) => patchRow(index, { topicId: value })}
                      options={topicOptions}
                    />
                  </Field>

                  <Field label="Type">
                    <Select
                      title="Question type"
                      value={row.type}
                      onChange={(value) => patchRow(index, { type: value as QuestionType })}
                      options={TYPES.map((type) => ({ value: type.value, label: type.label }))}
                    />
                  </Field>

                  <Field label="Difficulty">
                    <Select
                      title="Difficulty"
                      value={row.difficulty}
                      onChange={(value) =>
                        patchRow(index, { difficulty: value as Difficulty })
                      }
                      options={DIFFICULTIES}
                    />
                  </Field>

                  <View style={{ flexDirection: "row", gap: 10 }}>
                    <View style={{ flex: 1 }}>
                      <Field label="How many">
                        <Input
                          keyboardType="number-pad"
                          value={String(row.count)}
                          onChangeText={(value) => patchRow(index, { count: countFrom(value, 1, 25) })}
                        />
                      </Field>
                    </View>
                    <View style={{ flex: 1 }}>
                      <Field label="Points each">
                        <Input
                          keyboardType="number-pad"
                          value={String(row.pointsEach)}
                          onChangeText={(value) =>
                            patchRow(index, { pointsEach: countFrom(value, 1, 50) })
                          }
                        />
                      </Field>
                    </View>
                  </View>
                </View>
              ))}
            </View>
          )}

          {rows.length > 0 ? (
            <Text variant="label" style={{ marginTop: 14 }}>
              {plural(total, "question")}, {plural(points, "point")} in total.
            </Text>
          ) : null}
        </Panel>

        {error ? <ErrorNote error={error} /> : null}

        <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8 }}>
          <Button
            variant="primary"
            busy={busy}
            disabled={rows.length === 0}
            onPress={() => void create()}
          >
            Draft the questions
          </Button>
          <Button onPress={() => router.replace("/professor/exams" as Href)}>
            Cancel
          </Button>
        </View>
      </View>
    </Screen>
  );
}
