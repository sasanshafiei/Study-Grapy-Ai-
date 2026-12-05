import { router, type Href } from "expo-router";
import { StyleSheet, View } from "react-native";

import { MeterList } from "@/components/charts";
import { useCourse } from "@/components/shell/course";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorNote, LoadingLines } from "@/components/ui/feedback";
import { PageHeader, Panel, StatRow, StatTile } from "@/components/ui/page";
import { Screen } from "@/components/ui/screen";
import { Status } from "@/components/ui/status";
import { Text } from "@/components/ui/text";
import { useTheme } from "@/hooks/use-theme";
import { api, type ItemStat } from "@/lib/api";
import { percent, plural } from "@/lib/format";
import { setSession } from "@/lib/session";
import { useQuery } from "@/lib/use-query";

/**
 * Point-biserial discrimination: how well a question separates students who
 * did well overall from those who did not. Below 0.2 the question is not
 * telling the professor much.
 */
function discriminationNote(value: number) {
  if (value >= 0.4) return <Status tone="good">Separates well</Status>;
  if (value >= 0.2) return <Status tone="warn">Weak</Status>;
  return <Status tone="crit">Not separating</Status>;
}

function ItemCard({ item, index }: { item: ItemStat; index: number }) {
  const p = useTheme();
  return (
    <View
      style={{
        paddingVertical: 12,
        borderTopWidth: index === 0 ? 0 : StyleSheet.hairlineWidth,
        borderTopColor: p.rule,
        gap: 6,
      }}
    >
      <Text variant="label">{item.stem}</Text>
      <Text variant="tiny" tone="ink3">
        {item.topicName}
      </Text>
      <View style={{ flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: 10 }}>
        <View>
          <Text variant="tiny" tone="ink2">
            Correct
          </Text>
          <Text variant="label" weight="700">
            {percent(item.correctRate)}
          </Text>
        </View>
        <View>
          <Text variant="tiny" tone="ink2">
            Answers
          </Text>
          <Text variant="label">{item.attempts}</Text>
        </View>
        <View>
          <Text variant="tiny" tone="ink2">
            Discrimination
          </Text>
          <View style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
            <Text variant="label" weight="700">
              {item.discrimination.toFixed(2)}
            </Text>
            {discriminationNote(item.discrimination)}
          </View>
        </View>
      </View>
    </View>
  );
}

export default function ProfessorHome() {
  const course = useCourse();
  const p = useTheme();
  const { data, error, loading, reload } = useQuery(`analytics:${course.id}`, () =>
    api.getClassAnalytics(course.id),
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

  const weakest = [...data.topics].sort((a, b) => a.averageMastery - b.averageMastery);

  return (
    <Screen
      refreshing={loading}
      onRefresh={reload}
      contentStyle={{ opacity: loading ? 0.6 : 1 }}
    >
      <PageHeader
        title={course.name}
        description={
          weakest[0]
            ? `The class is weakest on ${weakest[0].topicName}, averaging ${percent(weakest[0].averageMastery)}.`
            : undefined
        }
        actions={
          <>
            <Button
              variant="primary"
              onPress={() => router.push("/professor/exams/new" as Href)}
            >
              Build an exam
            </Button>
            <Button onPress={() => setSession(null)}>Sign out</Button>
          </>
        }
      />

      <StatRow>
        <StatTile
          label="Students enrolled"
          value={String(data.studentCount)}
          note={`Join code ${course.joinCode}`}
        />
        <StatTile label="Active this week" value={String(data.activeThisWeek)} />
        <StatTile
          label="Questions answered"
          value={data.questionsAnswered.toLocaleString("en-GB")}
        />
        <StatTile label="Class accuracy" value={percent(data.classAccuracy)} />
      </StatRow>

      <View
        style={{
          marginTop: 16,
          backgroundColor: p.sunken,
          borderRadius: 8,
          paddingHorizontal: 14,
          paddingVertical: 12,
        }}
      >
        <Text variant="small" tone="ink2">
          Class averages only. Individual student results are never shown, and a topic is
          hidden until at least {data.minimumGroupSize} students have answered on it.
        </Text>
      </View>

      <View style={{ marginTop: 24 }}>
        <Panel
          title="Where the class stands"
          description="Average mastery per topic, weakest first."
        >
          {data.hiddenForPrivacy ? (
            <EmptyState title="Not enough answers yet">
              Averages appear once at least {data.minimumGroupSize} students have practised.
            </EmptyState>
          ) : (
            <MeterList
              valueName="class average mastery"
              rows={weakest.map((topic) => ({
                id: topic.topicId,
                name: topic.topicName,
                value: topic.averageMastery,
                note: `${plural(topic.attempts, "answer")} from ${topic.studentsWithData} students`,
              }))}
            />
          )}
        </Panel>
      </View>

      <View style={{ marginTop: 12 }}>
        <Panel
          title="Hardest questions"
          description="Lowest correct rate first. Below 0.20 discrimination is not telling you much."
          flush
        >
          {data.hardestItems.length === 0 ? (
            <View style={{ padding: 16 }}>
              <EmptyState title="No question statistics yet">
                These appear once students have practised.
              </EmptyState>
            </View>
          ) : (
            <View style={{ paddingHorizontal: 16, paddingBottom: 4 }}>
              {data.hardestItems.map((item, index) => (
                <ItemCard key={item.questionId} item={item} index={index} />
              ))}
            </View>
          )}
        </Panel>
      </View>
    </Screen>
  );
}
