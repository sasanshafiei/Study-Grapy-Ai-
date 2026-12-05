import { router, useLocalSearchParams, type Href } from "expo-router";
import { useState } from "react";
import { ActivityIndicator, View } from "react-native";

import { SourceCard } from "@/components/answer";
import { Button } from "@/components/ui/button";
import { Field, Input, Textarea } from "@/components/ui/field";
import { ErrorNote, LoadingLines } from "@/components/ui/feedback";
import { PageHeader, Panel } from "@/components/ui/page";
import { Screen } from "@/components/ui/screen";
import { Status } from "@/components/ui/status";
import { Text } from "@/components/ui/text";
import { useToast } from "@/components/ui/toast";
import { useTheme } from "@/hooks/use-theme";
import { api, type Exam, type ExamFlag, type ExamItem } from "@/lib/api";
import { errorMessage, plural } from "@/lib/format";
import { usePolling, useQuery } from "@/lib/use-query";

const FLAG_TEXT: Record<ExamFlag, string> = {
  possible_duplicate: "Looks close to another question in this exam",
  weak_source: "The supporting passage is thin, so check it carefully",
  ambiguous: "More than one answer could be defended",
};

const TYPE_LABEL = {
  mcq: "Multiple choice",
  true_false: "True or false",
  short: "Short answer",
} as const;

function ItemCard({
  item,
  position,
  onPatch,
  onRegenerate,
}: {
  item: ExamItem;
  position: number;
  onPatch: (patch: Parameters<typeof api.updateExamItem>[2]) => Promise<void>;
  onRegenerate: () => Promise<void>;
}) {
  const p = useTheme();
  const [editing, setEditing] = useState(false);
  const [stem, setStem] = useState(item.stem);
  const [answer, setAnswer] = useState(item.answer);
  const [rubric, setRubric] = useState(item.rubric);
  const [points, setPoints] = useState(String(item.points));
  const [busy, setBusy] = useState<"save" | "approve" | "reject" | "regenerate" | null>(null);

  async function run(kind: NonNullable<typeof busy>, work: () => Promise<void>) {
    setBusy(kind);
    try {
      await work();
    } finally {
      setBusy(null);
    }
  }

  const border =
    item.status === "approved" ? p.good : item.status === "rejected" ? p.rule : p.ruleStrong;

  return (
    <View
      style={{
        borderRadius: 8,
        borderWidth: 1,
        borderColor: border,
        backgroundColor: p.surface,
        padding: 16,
        gap: 10,
        opacity: item.status === "rejected" ? 0.6 : 1,
      }}
    >
      <View style={{ flexDirection: "row", alignItems: "flex-start", gap: 10 }}>
        <View style={{ flex: 1 }}>
          <Text variant="label">
            Q{position} · {item.topicName}
          </Text>
          <Text variant="tiny" tone="ink3" style={{ marginTop: 2 }}>
            {TYPE_LABEL[item.type]} · {item.difficulty} · {plural(item.points, "point")}
          </Text>
        </View>
        {item.status === "approved" ? (
          <Status tone="good">Approved</Status>
        ) : item.status === "rejected" ? (
          <Status tone="neutral">Rejected</Status>
        ) : (
          <Status tone="waiting">Needs review</Status>
        )}
      </View>

      {item.flags.length > 0 ? (
        <View style={{ gap: 5 }}>
          {item.flags.map((flag) => (
            <Status key={flag} tone="warn">
              {FLAG_TEXT[flag]}
            </Status>
          ))}
        </View>
      ) : null}

      {editing ? (
        <View style={{ gap: 12, marginTop: 4 }}>
          <Field label="Question">
            <Textarea
              value={stem}
              onChangeText={setStem}
              style={{ minHeight: 90 }}
            />
          </Field>
          <Field
            label={item.type === "short" ? "Model answer" : "Correct answer"}
            hint={item.type === "mcq" ? "Must match one of the choices exactly." : undefined}
          >
            <Textarea
              value={answer}
              onChangeText={setAnswer}
              style={{ minHeight: item.type === "short" ? 84 : 44 }}
            />
          </Field>
          {item.type === "short" ? (
            <Field label="Marking guidance">
              <Textarea value={rubric} onChangeText={setRubric} style={{ minHeight: 84 }} />
            </Field>
          ) : null}
          <Field label="Points">
            <Input
              keyboardType="number-pad"
              value={points}
              onChangeText={(value) => {
                const n = Number(value.replace(/[^0-9]/g, "")) || 1;
                setPoints(String(Math.max(1, Math.min(50, n))));
              }}
            />
          </Field>
          <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8 }}>
            <Button
              variant="primary"
              busy={busy === "save"}
              onPress={() =>
                void run("save", async () => {
                  await onPatch({
                    stem,
                    answer,
                    rubric,
                    points: Number(points) || 1,
                  });
                  setEditing(false);
                })
              }
            >
              Save changes
            </Button>
            <Button
              onPress={() => {
                setStem(item.stem);
                setAnswer(item.answer);
                setRubric(item.rubric);
                setPoints(String(item.points));
                setEditing(false);
              }}
            >
              Cancel
            </Button>
          </View>
        </View>
      ) : (
        <>
          <Text variant="subtitle" style={{ marginTop: 2 }}>
            {item.stem}
          </Text>

          {item.choices.length > 0 ? (
            <View style={{ gap: 6 }}>
              {item.choices.map((choice) => {
                const correct = choice === item.answer;
                return (
                  <View
                    key={choice}
                    style={{
                      flexDirection: "row",
                      alignItems: "flex-start",
                      gap: 8,
                      borderRadius: 6,
                      paddingHorizontal: 10,
                      paddingVertical: 8,
                      backgroundColor: correct ? p.goodWash : "transparent",
                    }}
                  >
                    <Text
                      variant="small"
                      weight="700"
                      style={{ color: correct ? p.goodInk : p.ink3, width: 14 }}
                    >
                      {correct ? "✓" : "·"}
                    </Text>
                    <Text
                      variant="body"
                      style={{ flex: 1, color: correct ? p.goodInk : p.ink2 }}
                      weight={correct ? "600" : undefined}
                    >
                      {choice}
                    </Text>
                  </View>
                );
              })}
            </View>
          ) : (
            <View style={{ backgroundColor: p.sunken, borderRadius: 6, padding: 10, gap: 4 }}>
              <Text variant="small" weight="600">
                Model answer
              </Text>
              <Text variant="body" tone="ink2">
                {item.answer}
              </Text>
              {item.rubric ? (
                <>
                  <Text variant="small" weight="600" style={{ marginTop: 4 }}>
                    Marking guidance
                  </Text>
                  <Text variant="small" tone="ink2">
                    {item.rubric}
                  </Text>
                </>
              ) : null}
            </View>
          )}

          <SourceCard citation={item.citation} />

          <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8, marginTop: 2 }}>
            {item.status !== "approved" ? (
              <Button
                variant="primary"
                size="sm"
                busy={busy === "approve"}
                onPress={() => void run("approve", () => onPatch({ status: "approved" }))}
              >
                Approve
              </Button>
            ) : null}
            {item.status !== "rejected" ? (
              <Button
                size="sm"
                busy={busy === "reject"}
                onPress={() => void run("reject", () => onPatch({ status: "rejected" }))}
              >
                Reject
              </Button>
            ) : null}
            <Button size="sm" onPress={() => setEditing(true)}>
              Edit
            </Button>
            <Button
              size="sm"
              busy={busy === "regenerate"}
              onPress={() => void run("regenerate", onRegenerate)}
            >
              Write another
            </Button>
          </View>
        </>
      )}
    </View>
  );
}

export default function ExamReviewScreen() {
  const params = useLocalSearchParams<{ id: string }>();
  const examId = typeof params.id === "string" ? params.id : params.id?.[0];
  const toast = useToast();
  const p = useTheme();
  const { data, error, reload, setData } = useQuery(
    examId ? `exam:${examId}` : null,
    () => api.getExam(examId as string),
  );
  const [approving, setApproving] = useState(false);

  usePolling(data?.status === "generating", reload, 1500);

  if (error) {
    return (
      <Screen>
        <ErrorNote error={error} onRetry={reload} />
      </Screen>
    );
  }
  if (!data || !examId) {
    return (
      <Screen>
        <LoadingLines lines={6} />
      </Screen>
    );
  }

  const exam: Exam = data;
  const pending = exam.items.filter((item) => item.status === "pending").length;
  const kept = exam.items.filter((item) => item.status !== "rejected");

  async function patchItem(itemId: string, patch: Parameters<typeof api.updateExamItem>[2]) {
    try {
      setData(await api.updateExamItem(examId as string, itemId, patch));
    } catch (reason) {
      toast(errorMessage(reason), "error");
    }
  }

  async function regenerate(itemId: string) {
    try {
      setData(await api.regenerateExamItem(examId as string, itemId));
      toast("A new question was drafted from your materials.");
    } catch (reason) {
      toast(errorMessage(reason), "error");
    }
  }

  async function approveExam() {
    setApproving(true);
    try {
      setData(await api.approveExam(examId as string));
      toast("Exam approved.");
    } catch (reason) {
      toast(errorMessage(reason), "error");
    } finally {
      setApproving(false);
    }
  }

  if (exam.status === "generating") {
    return (
      <Screen>
        <PageHeader
          title={exam.title}
          onBack={() => router.replace("/professor/exams" as Href)}
        />
        <Panel>
          <View style={{ flexDirection: "row", alignItems: "center", gap: 10 }}>
            <ActivityIndicator color={p.series} />
            <Text variant="body" style={{ flex: 1 }}>
              Drafting questions from this course’s materials.
            </Text>
          </View>
          <Text variant="small" tone="ink2" style={{ marginTop: 7 }}>
            This takes a few seconds. The screen updates on its own.
          </Text>
        </Panel>
      </Screen>
    );
  }

  return (
    <Screen>
      <PageHeader
        title={exam.title}
        description={
          exam.status === "approved"
            ? `Approved. ${plural(kept.length, "question")}, ${plural(exam.totalPoints, "point")}.`
            : `${plural(kept.length, "question")}, ${plural(exam.totalPoints, "point")}. ${pending} still to review.`
        }
        onBack={() => router.replace("/professor/exams" as Href)}
      />

      {exam.status === "approved" ? (
        <View
          style={{
            marginBottom: 16,
            borderRadius: 8,
            backgroundColor: p.goodWash,
            paddingHorizontal: 14,
            paddingVertical: 12,
          }}
        >
          <Text variant="body" style={{ color: p.goodInk }}>
            ✓ This exam is approved. Every question cites the passage it came from.
          </Text>
        </View>
      ) : (
        <>
          <Text
            variant="small"
            tone="ink2"
            style={{
              marginBottom: 12,
              backgroundColor: p.sunken,
              borderRadius: 8,
              paddingHorizontal: 14,
              paddingVertical: 11,
            }}
          >
            Every question was drafted from your uploaded materials and cites the passage it
            came from. Nothing is final until you approve it.
          </Text>
          <View style={{ marginBottom: 14, alignItems: "flex-start" }}>
            <Button
              variant="primary"
              busy={approving}
              disabled={pending > 0}
              onPress={() => void approveExam()}
            >
              {pending > 0 ? `Review ${plural(pending, "question")} first` : "Approve exam"}
            </Button>
          </View>
        </>
      )}

      <View style={{ gap: 12 }}>
        {exam.items.map((item, index) => (
          <ItemCard
            key={item.id}
            item={item}
            position={index + 1}
            onPatch={(patch) => patchItem(item.id, patch)}
            onRegenerate={() => regenerate(item.id)}
          />
        ))}
      </View>
    </Screen>
  );
}
