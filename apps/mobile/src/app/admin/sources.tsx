import { useState } from "react";
import { View } from "react-native";

import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, Input } from "@/components/ui/field";
import { EmptyState, ErrorNote, LoadingLines } from "@/components/ui/feedback";
import { PageHeader, Panel } from "@/components/ui/page";
import { Screen } from "@/components/ui/screen";
import { Status } from "@/components/ui/status";
import { Text } from "@/components/ui/text";
import { useToast } from "@/components/ui/toast";
import { useTheme } from "@/hooks/use-theme";
import { api, type Job, type Source } from "@/lib/api";
import { dateTime, errorMessage, plural } from "@/lib/format";
import { usePolling, useQuery } from "@/lib/use-query";

const JOB_KIND = {
  harvest: "Fetch from source",
  parse: "Read file",
  index: "Index",
} as const;

function lastRunCell(source: Source) {
  if (source.lastRun === "running") return <Status tone="busy">Running</Status>;
  if (source.lastRun === "never") return <Status tone="waiting">Not run yet</Status>;
  if (source.lastRun === "failed") return <Status tone="crit">Failed</Status>;
  return <Status tone="good">Succeeded</Status>;
}

function jobStateCell(job: Job) {
  if (job.state === "running") return <Status tone="busy">Running</Status>;
  if (job.state === "queued") return <Status tone="waiting">Queued</Status>;
  if (job.state === "failed") return <Status tone="crit">Failed</Status>;
  return <Status tone="good">Succeeded</Status>;
}

function AddSourceDialog({
  open,
  onClose,
  onAdded,
}: {
  open: boolean;
  onClose: () => void;
  onAdded: (source: Source) => void;
}) {
  const [name, setName] = useState("");
  const [domain, setDomain] = useState("");
  const [licence, setLicence] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function reset() {
    setName("");
    setDomain("");
    setLicence("");
    setError(null);
  }

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      const source = await api.createSource({ name, domain, licence });
      onAdded(source);
      reset();
      onClose();
    } catch (reason) {
      setError(errorMessage(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      open={open}
      onClose={() => {
        reset();
        onClose();
      }}
      title="Allow a new source"
    >
      <View style={{ gap: 14 }}>
        <Text variant="small" tone="ink2">
          StudyGraph only fetches pages from domains on this list.
        </Text>
        <Field label="Name">
          <Input
            value={name}
            onChangeText={setName}
            placeholder="LibreTexts Chemistry"
            autoComplete="off"
          />
        </Field>
        <Field label="Domain" hint="Just the domain, with no https:// and no path.">
          <Input
            value={domain}
            onChangeText={setDomain}
            placeholder="chem.libretexts.org"
            autoCapitalize="none"
            autoCorrect={false}
            autoComplete="off"
          />
        </Field>
        <Field
          label="Licence"
          hint="Recorded against everything fetched from this domain."
        >
          <Input
            value={licence}
            onChangeText={setLicence}
            placeholder="CC BY-NC-SA 4.0"
            autoComplete="off"
          />
        </Field>

        {error ? (
          <Text variant="small" tone="critInk">
            {error}
          </Text>
        ) : null}

        <View style={{ flexDirection: "row", justifyContent: "flex-end", gap: 8 }}>
          <Button
            onPress={() => {
              reset();
              onClose();
            }}
          >
            Cancel
          </Button>
          <Button
            variant="primary"
            busy={busy}
            disabled={!name.trim() || !domain.trim()}
            onPress={() => void submit()}
          >
            Allow this source
          </Button>
        </View>
      </View>
    </Dialog>
  );
}

function SourceCard({
  source,
  working,
  onToggle,
  onRun,
}: {
  source: Source;
  working: boolean;
  onToggle: () => void;
  onRun: () => void;
}) {
  const p = useTheme();
  return (
    <View
      style={{
        paddingVertical: 14,
        borderTopWidth: 1,
        borderTopColor: p.rule,
        gap: 8,
        opacity: working ? 0.6 : 1,
      }}
    >
      <View style={{ flexDirection: "row", alignItems: "flex-start", gap: 10 }}>
        <View style={{ flex: 1 }}>
          <Text variant="label">{source.name}</Text>
          <Text variant="small" tone="ink3" style={{ marginTop: 2 }}>
            {source.domain}
          </Text>
          <Text variant="tiny" tone="ink3" style={{ marginTop: 1 }}>
            {source.licence}
          </Text>
        </View>
        {!source.enabled ? <Status tone="neutral">Turned off</Status> : null}
      </View>

      <Text variant="tiny" tone="ink2">
        {source.schedule} · {plural(source.documents, "document")}
      </Text>

      <View style={{ flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: 8 }}>
        {lastRunCell(source)}
        {source.lastRunAt ? (
          <Text variant="tiny" tone="ink3">
            {dateTime(source.lastRunAt)}
          </Text>
        ) : null}
      </View>
      {source.error ? (
        <Text variant="small" tone="critInk">
          {source.error}
        </Text>
      ) : null}

      <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8 }}>
        <Button
          size="sm"
          disabled={working || !source.enabled}
          onPress={onRun}
        >
          Run now
        </Button>
        <Button
          size="sm"
          variant={source.enabled ? "danger" : "secondary"}
          disabled={working}
          onPress={onToggle}
        >
          {source.enabled ? "Turn off" : "Turn on"}
        </Button>
      </View>
    </View>
  );
}

function JobCard({
  job,
  working,
  onRetry,
}: {
  job: Job;
  working: boolean;
  onRetry: () => void;
}) {
  const p = useTheme();
  return (
    <View
      style={{
        paddingVertical: 12,
        borderTopWidth: 1,
        borderTopColor: p.rule,
        gap: 6,
        opacity: working ? 0.6 : 1,
      }}
    >
      <View style={{ flexDirection: "row", alignItems: "flex-start", gap: 10 }}>
        <View style={{ flex: 1 }}>
          <Text variant="label">{JOB_KIND[job.kind]}</Text>
          <Text variant="small" tone="ink3" style={{ marginTop: 2 }}>
            {job.subject}
          </Text>
        </View>
        {jobStateCell(job)}
      </View>

      <Text variant="tiny" tone="ink3">
        Started {dateTime(job.startedAt)}
      </Text>

      {job.state === "succeeded" || job.state === "failed" ? (
        <Text variant="small" tone="ink2">
          {job.kind === "harvest"
            ? `${plural(job.fetched, "page")} fetched, ${job.indexed} indexed, ${job.skipped} skipped`
            : `${job.indexed} chunks indexed`}
        </Text>
      ) : null}
      {job.error ? (
        <Text variant="small" tone="critInk">
          {job.error}
        </Text>
      ) : null}

      {job.state === "failed" ? (
        <View style={{ flexDirection: "row" }}>
          <Button size="sm" disabled={working} onPress={onRetry}>
            Retry
          </Button>
        </View>
      ) : null}
    </View>
  );
}

export default function SourcesScreen() {
  const toast = useToast();
  const sources = useQuery("sources", () => api.listSources());
  const jobs = useQuery("jobs", () => api.listJobs());
  const [adding, setAdding] = useState(false);
  const [working, setWorking] = useState<string | null>(null);

  const busyRun = (jobs.data ?? []).some(
    (job) => job.state === "running" || job.state === "queued",
  );
  usePolling(
    busyRun,
    () => {
      jobs.reload();
      sources.reload();
    },
    1500,
  );

  async function toggle(source: Source) {
    setWorking(source.id);
    try {
      const updated = await api.updateSource(source.id, { enabled: !source.enabled });
      sources.setData(
        (sources.data ?? []).map((item) => (item.id === updated.id ? updated : item)),
      );
      toast(
        updated.enabled
          ? `${updated.name} will be fetched on its schedule.`
          : `${updated.name} will not be fetched. Pages already indexed stay.`,
      );
    } catch (reason) {
      toast(errorMessage(reason), "error");
    } finally {
      setWorking(null);
    }
  }

  async function runNow(source: Source) {
    setWorking(source.id);
    try {
      await api.runSource(source.id);
      toast(`Fetching from ${source.name} now.`);
      jobs.reload();
      sources.reload();
    } catch (reason) {
      toast(errorMessage(reason), "error");
    } finally {
      setWorking(null);
    }
  }

  async function retry(job: Job) {
    setWorking(job.id);
    try {
      await api.retryJob(job.id);
      toast("Job restarted.");
      jobs.reload();
      sources.reload();
    } catch (reason) {
      toast(errorMessage(reason), "error");
    } finally {
      setWorking(null);
    }
  }

  if (sources.error) {
    return (
      <Screen>
        <ErrorNote error={sources.error} onRetry={sources.reload} />
      </Screen>
    );
  }

  return (
    <Screen refreshing={!sources.data} onRefresh={() => {
      sources.reload();
      jobs.reload();
    }}>
      <PageHeader
        title="Sources"
        description="Where StudyGraph is allowed to fetch material from, on its own, to go with what professors upload."
        actions={
          <Button variant="primary" onPress={() => setAdding(true)}>
            Allow a source
          </Button>
        }
      />

      <Panel flush style={{ marginBottom: 14 }}>
        {!sources.data ? (
          <View style={{ padding: 16 }}>
            <LoadingLines />
          </View>
        ) : sources.data.length === 0 ? (
          <View style={{ padding: 16 }}>
            <EmptyState title="No sources allowed yet">
              Until a source is allowed, answers can only use what professors upload.
            </EmptyState>
          </View>
        ) : (
          <View style={{ paddingHorizontal: 16 }}>
            {sources.data.map((source) => (
              <SourceCard
                key={source.id}
                source={source}
                working={working === source.id}
                onToggle={() => void toggle(source)}
                onRun={() => void runNow(source)}
              />
            ))}
          </View>
        )}
      </Panel>

      <Panel title="Recent jobs" description="Fetching, reading and indexing work." flush>
        {!jobs.data ? (
          <View style={{ padding: 16 }}>
            <LoadingLines />
          </View>
        ) : jobs.data.length === 0 ? (
          <View style={{ padding: 16 }}>
            <EmptyState title="No jobs yet">
              Jobs appear when a source runs or a file is uploaded.
            </EmptyState>
          </View>
        ) : (
          <View style={{ paddingHorizontal: 16 }}>
            {jobs.data.map((job) => (
              <JobCard
                key={job.id}
                job={job}
                working={working === job.id}
                onRetry={() => void retry(job)}
              />
            ))}
          </View>
        )}
      </Panel>

      <AddSourceDialog
        open={adding}
        onClose={() => setAdding(false)}
        onAdded={(source) => {
          sources.setData([...(sources.data ?? []), source]);
          toast(`${source.name} is now allowed.`);
        }}
      />
    </Screen>
  );
}
