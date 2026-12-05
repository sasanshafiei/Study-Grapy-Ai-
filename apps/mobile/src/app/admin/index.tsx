import { router, type Href } from "expo-router";
import { StyleSheet, View } from "react-native";

import { ChartPanel, Columns, type ChartPoint } from "@/components/charts";
import { Button } from "@/components/ui/button";
import { ErrorNote, LoadingLines } from "@/components/ui/feedback";
import { PageHeader, Panel, StatRow, StatTile } from "@/components/ui/page";
import { Screen } from "@/components/ui/screen";
import { Status, type Tone } from "@/components/ui/status";
import { Text } from "@/components/ui/text";
import { useTheme } from "@/hooks/use-theme";
import { api, type HealthState } from "@/lib/api";
import { compact, shortDate, weekday } from "@/lib/format";
import { setSession } from "@/lib/session";
import { usePolling, useQuery } from "@/lib/use-query";

const HEALTH: Record<HealthState, { tone: Tone; label: string }> = {
  ok: { tone: "good", label: "Healthy" },
  degraded: { tone: "warn", label: "Degraded" },
  down: { tone: "crit", label: "Down" },
};

export default function AdminHomeScreen() {
  const p = useTheme();
  const { data, error, loading, reload } = useQuery("overview", () =>
    api.getSystemOverview(),
  );

  // Keep the health view current while someone is watching it.
  usePolling(Boolean(data), reload, 10_000);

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

  const requests: ChartPoint[] = data.usageByDay.map((day) => ({
    label: shortDate(day.date),
    longLabel: `${weekday(day.date)} ${shortDate(day.date)}`,
    value: day.requests,
    detail: `${compact(day.tokens)} tokens`,
  }));

  const worst = data.services.find((service) => service.state !== "ok");

  return (
    <Screen
      refreshing={loading}
      onRefresh={reload}
      contentStyle={{ opacity: loading ? 0.6 : 1 }}
    >
      <PageHeader
        title="System overview"
        description={
          worst
            ? `${worst.name}: ${worst.detail.toLowerCase()}.`
            : "Everything is running normally."
        }
        actions={
          <>
            <Button onPress={() => router.push("/admin/sources" as Href)}>
              Sources and jobs
            </Button>
            <Button onPress={() => setSession(null)}>Sign out</Button>
          </>
        }
      />

      <StatRow>
        <StatTile label="Accounts" value={String(data.counts.users)} />
        <StatTile label="Courses" value={String(data.counts.courses)} />
        <StatTile label="Documents indexed" value={compact(data.counts.documentsReady)} />
        <StatTile
          label="Failed jobs"
          value={String(data.counts.failedJobs)}
          note={data.counts.failedJobs > 0 ? "Needs attention" : undefined}
        />
      </StatRow>

      <View style={{ marginTop: 20 }}>
        <Panel title="Services">
          {data.services.map((service, index) => (
            <View
              key={service.name}
              style={{
                flexDirection: "row",
                alignItems: "flex-start",
                gap: 10,
                paddingVertical: 12,
                borderTopWidth: index === 0 ? 0 : StyleSheet.hairlineWidth,
                borderTopColor: p.rule,
              }}
            >
              <View style={{ flex: 1 }}>
                <Text variant="label">{service.name}</Text>
                <Text variant="small" tone="ink2" style={{ marginTop: 2 }}>
                  {service.detail}
                </Text>
              </View>
              <Status tone={HEALTH[service.state].tone}>
                {HEALTH[service.state].label}
              </Status>
            </View>
          ))}
        </Panel>
      </View>

      <View style={{ marginTop: 12 }}>
        <ChartPanel
          title="Model requests"
          description="Calls to the AI service per day, last 14 days."
          points={requests}
          valueHeading="Requests"
          format={(value) => compact(Math.round(value))}
        >
          <Columns points={requests} format={(value) => compact(Math.round(value))} />
        </ChartPanel>
      </View>
    </Screen>
  );
}
