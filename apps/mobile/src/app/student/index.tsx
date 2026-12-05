import { router, type Href } from "expo-router";
import { Linking, StyleSheet, View } from "react-native";

import { ChartPanel, Columns, MeterList, TrendLine, type ChartPoint } from "@/components/charts";
import { useCourse } from "@/components/shell/course";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorNote, LoadingLines } from "@/components/ui/feedback";
import { PageHeader, Panel, StatRow, StatTile } from "@/components/ui/page";
import { Screen } from "@/components/ui/screen";
import { OriginTag } from "@/components/ui/status";
import { Text } from "@/components/ui/text";
import { useTheme } from "@/hooks/use-theme";
import { api, type Recommendation, type TopicMastery } from "@/lib/api";
import { minutes, percent, plural, relativeDay, shortDate, weekday } from "@/lib/format";
import { setSession } from "@/lib/session";
import { useQuery } from "@/lib/use-query";

const ICON: Record<Recommendation["type"], string> = {
  practice_quiz: "☑",
  review_topic: "↻",
  class_material: "▤",
  external_resource: "◇",
};

function trendFlag(row: TopicMastery) {
  if (row.trend === "up") {
    return (
      <Text variant="tiny" weight="600" tone="goodInk">
        ↑ Improving
      </Text>
    );
  }
  if (row.trend === "down") {
    return (
      <Text variant="tiny" weight="600" tone="critInk">
        ↓ Slipping
      </Text>
    );
  }
  return null;
}

function RecommendationCard({ item }: { item: Recommendation }) {
  const p = useTheme();
  const external = item.type === "external_resource" && item.url;
  const action = external
    ? "Open"
    : item.type === "class_material"
      ? "Find it"
      : item.type === "review_topic"
        ? "Review"
        : "Start";

  function open() {
    if (external && item.url) {
      void Linking.openURL(item.url);
      return;
    }
    if (item.type === "class_material") {
      router.push("/student/materials" as Href);
      return;
    }
    router.push(`/student/practice?topic=${item.topicId}` as Href);
  }

  return (
    <View
      style={[
        styles.rec,
        { borderColor: p.rule, backgroundColor: p.surface },
      ]}
    >
      <Text variant="body" tone="ink2" style={{ marginTop: 2 }}>
        {ICON[item.type]}
      </Text>
      <View style={{ flex: 1, minWidth: 0 }}>
        <Text variant="label">{item.title}</Text>
        <Text variant="small" tone="ink2" style={{ marginTop: 2 }}>
          {item.reason}
        </Text>
        <View style={{ flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: 8, marginTop: 6 }}>
          {item.origin ? <OriginTag origin={item.origin} /> : null}
          {item.sourceTitle && item.sourceTitle !== item.title ? (
            <Text variant="tiny" tone="ink3" style={{ flexShrink: 1 }}>
              {item.sourceTitle}
            </Text>
          ) : null}
          <Text variant="tiny" tone="ink3">
            About {minutes(item.minutes)}
          </Text>
        </View>
      </View>
      <Button size="sm" onPress={open}>
        {action}
        {external ? " ↗" : ""}
      </Button>
    </View>
  );
}

export default function StudentHome() {
  const course = useCourse();
  const { data, error, loading, reload } = useQuery(`dashboard:${course.id}`, () =>
    api.getStudentDashboard(course.id),
  );

  if (error) {
    return (
      <Screen>
        <ErrorNote error={error} onRetry={reload} />
      </Screen>
    );
  }
  if (!data) {
    return (
      <Screen>
        <LoadingLines lines={8} />
      </Screen>
    );
  }

  const { stats, mastery, recommendations, accuracyByDay, minutesByDay } = data;
  const weakest = [...mastery].sort((a, b) => a.mastery - b.mastery)[0];

  const accuracyPoints: ChartPoint[] = accuracyByDay.map((day) => ({
    label: shortDate(day.date),
    longLabel: `${weekday(day.date)} ${shortDate(day.date)}`,
    value: day.accuracy,
    detail: day.attempts > 0 ? plural(day.attempts, "answer") : "No practice",
  }));
  const minutePoints: ChartPoint[] = minutesByDay.map((day) => ({
    label: shortDate(day.date),
    longLabel: `${weekday(day.date)} ${shortDate(day.date)}`,
    value: day.minutes,
  }));

  return (
    <Screen
      refreshing={loading}
      onRefresh={reload}
      contentStyle={{ opacity: loading ? 0.6 : 1 }}
    >
      <PageHeader
        title="Today"
        description={
          weakest
            ? `${weakest.topicName} is your weakest topic right now, at ${percent(weakest.mastery)}.`
            : "Start practising to see where you stand."
        }
        actions={<Button onPress={() => setSession(null)}>Sign out</Button>}
      />

      <StatRow>
        <StatTile label="Questions answered" value={stats.questionsAnswered.toLocaleString("en-GB")} />
        <StatTile label="Accuracy this week" value={percent(stats.accuracy)} />
        <StatTile
          label="Study streak"
          value={plural(stats.streakDays, "day")}
          note={stats.streakDays === 0 ? "Answer one question to start" : undefined}
        />
        <StatTile label="Time this week" value={minutes(stats.minutesThisWeek)} />
      </StatRow>

      <View style={{ marginTop: 24 }}>
        <Text variant="subtitle">What to do next</Text>
        <Text variant="small" tone="ink2" style={{ marginTop: 2 }}>
          Based on the questions you have been getting wrong.
        </Text>
        {recommendations.length === 0 ? (
          <View style={{ marginTop: 12 }}>
            <EmptyState title="Nothing to recommend yet">
              Answer a few practice questions and recommendations will appear here.
            </EmptyState>
          </View>
        ) : (
          <View style={{ gap: 8, marginTop: 12 }}>
            {recommendations.map((item) => (
              <RecommendationCard key={item.id} item={item} />
            ))}
          </View>
        )}
      </View>

      <View style={{ gap: 12, marginTop: 22 }}>
        <ChartPanel
          title="Accuracy"
          description="Share of practice answers correct, last 14 days."
          points={accuracyPoints}
          valueHeading="Accuracy"
          format={percent}
          emptyValue="No practice"
        >
          <TrendLine points={accuracyPoints} format={percent} max={1} emptyValue="No practice" />
        </ChartPanel>

        <ChartPanel
          title="Time spent"
          description="Minutes of practice per day, last 14 days."
          points={minutePoints}
          valueHeading="Minutes"
          format={(value) => `${Math.round(value)}`}
        >
          <Columns points={minutePoints} format={(value) => `${Math.round(value)}`} />
        </ChartPanel>
      </View>

      <View style={{ marginTop: 12 }}>
        <Panel
          title="Topic mastery"
          description="How well you know each topic, from your practice answers."
        >
          <MeterList
            valueName="mastery"
            rows={mastery.map((row) => ({
              id: row.topicId,
              name: row.topicName,
              value: row.mastery,
              note: `${plural(row.attempts, "answer")}${
                row.nextReviewAt ? ` · Review ${relativeDay(row.nextReviewAt).toLowerCase()}` : ""
              }`,
              flag: trendFlag(row),
            }))}
          />
        </Panel>
      </View>
    </Screen>
  );
}

const styles = StyleSheet.create({
  rec: {
    flexDirection: "row",
    alignItems: "flex-start",
    gap: 10,
    borderRadius: 8,
    borderWidth: 1,
    padding: 14,
  },
});
