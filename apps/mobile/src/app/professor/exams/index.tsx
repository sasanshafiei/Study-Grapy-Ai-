import { router, type Href } from "expo-router";
import { Pressable, StyleSheet, View } from "react-native";

import { useCourse } from "@/components/shell/course";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorNote, LoadingLines } from "@/components/ui/feedback";
import { PageHeader, Panel } from "@/components/ui/page";
import { Screen } from "@/components/ui/screen";
import { Status } from "@/components/ui/status";
import { Text } from "@/components/ui/text";
import { useTheme } from "@/hooks/use-theme";
import { api, type ExamSummary } from "@/lib/api";
import { plural, relativeDay } from "@/lib/format";
import { usePolling, useQuery } from "@/lib/use-query";

function statusCell(exam: ExamSummary) {
  if (exam.status === "generating") return <Status tone="busy">Writing questions</Status>;
  if (exam.status === "approved") return <Status tone="good">Approved</Status>;
  const left = exam.questionCount - exam.approvedCount;
  return <Status tone="warn">{`${plural(left, "question")} to review`}</Status>;
}

function ExamCard({ exam, index }: { exam: ExamSummary; index: number }) {
  const p = useTheme();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={`Open ${exam.title}`}
      onPress={() => router.push(`/professor/exams/${exam.id}` as Href)}
      style={({ pressed }) => ({
        paddingHorizontal: 16,
        paddingVertical: 14,
        borderTopWidth: index === 0 ? 0 : StyleSheet.hairlineWidth,
        borderTopColor: p.rule,
        backgroundColor: pressed ? p.sunken : "transparent",
        gap: 7,
      })}
    >
      <View style={{ flexDirection: "row", alignItems: "flex-start", gap: 10 }}>
        <Text variant="label" style={{ flex: 1 }}>
          {exam.title}
        </Text>
        <Text variant="body" tone="ink3">
          ›
        </Text>
      </View>
      <View style={{ flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: 10 }}>
        {statusCell(exam)}
        <Text variant="tiny" tone="ink2">
          {plural(exam.questionCount, "question")} · {plural(exam.totalPoints, "point")}
        </Text>
        <Text variant="tiny" tone="ink3">
          {relativeDay(exam.createdAt)}
        </Text>
      </View>
    </Pressable>
  );
}

export default function ExamsScreen() {
  const course = useCourse();
  const { data, error, reload } = useQuery(`exams:${course.id}`, () =>
    api.listExams(course.id),
  );

  usePolling((data ?? []).some((exam) => exam.status === "generating"), reload, 1500);

  if (error) {
    return (
      <Screen>
        <ErrorNote error={error} onRetry={reload} />
      </Screen>
    );
  }

  return (
    <Screen refreshing={!data} onRefresh={reload}>
      <PageHeader
        title="Exams"
        description="Questions drafted from this course's materials. You approve every one before it counts."
        actions={
          <Button
            variant="primary"
            onPress={() => router.push("/professor/exams/new" as Href)}
          >
            Build an exam
          </Button>
        }
      />

      <Panel flush>
        {!data ? (
          <View style={{ padding: 16 }}>
            <LoadingLines />
          </View>
        ) : data.length === 0 ? (
          <View style={{ padding: 16 }}>
            <EmptyState
              title="No exams yet"
              action={
                <Button
                  variant="primary"
                  onPress={() => router.push("/professor/exams/new" as Href)}
                >
                  Build your first exam
                </Button>
              }
            >
              Choose the topics and how many questions you want, and StudyGraph drafts them
              from your uploaded materials.
            </EmptyState>
          </View>
        ) : (
          <View>
            {data.map((exam, index) => (
              <ExamCard key={exam.id} exam={exam} index={index} />
            ))}
          </View>
        )}
      </Panel>
    </Screen>
  );
}
