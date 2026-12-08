"use client";

import Link from "next/link";
import { api, type HealthState } from "@/lib/api";
import { compact, shortDate, weekday } from "@/lib/format";
import { usePolling, useQuery } from "@/lib/use-query";
import { ChartPanel, Columns, type ChartPoint } from "@/components/charts/charts";
import { buttonClass } from "@/components/ui/button";
import { ErrorNote, LoadingLines } from "@/components/ui/feedback";
import { Status, type Tone } from "@/components/ui/status";

const HEALTH: Record<HealthState, { tone: Tone; label: string }> = {
  ok: { tone: "good", label: "Healthy" },
  degraded: { tone: "warn", label: "Degraded" },
  down: { tone: "crit", label: "Down" },
};

export default function AdminHome() {
  const { data, error, loading, reload } = useQuery("overview", () => api.getSystemOverview());

  // Keep the health view current while someone is watching it.
  usePolling(Boolean(data), reload, 10_000);

  if (error) return <ErrorNote error={error} onRetry={reload} />;
  if (!data) return <LoadingLines lines={8} label="Loading system status" />;

  const requests: ChartPoint[] = data.usageByDay.map((d) => ({
    label: shortDate(d.date),
    longLabel: `${weekday(d.date)} ${shortDate(d.date)}`,
    value: d.requests,
    detail: `${compact(d.tokens)} tokens`,
  }));

  const worst = data.services.find((s) => s.state !== "ok");

  return (
    <div className={loading ? "opacity-60 transition-opacity" : "transition-opacity"}>
      <section className="focus-card rounded-3xl p-7 text-cover-ink sm:p-9">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <Status tone={worst ? HEALTH[worst.state].tone : "good"}>
              {worst ? HEALTH[worst.state].label : "Healthy"}
            </Status>
            <h1 className="reading mt-3 text-3xl leading-tight font-semibold sm:text-4xl">System overview</h1>
            <p className="mt-2 text-cover-muted">
              {worst ? `${worst.name}: ${worst.detail.toLowerCase()}.` : "Everything is running normally."}
            </p>
          </div>
          <Link href="/admin/sources" className={buttonClass("brand")}>
            Sources and jobs
          </Link>
        </div>
        <dl className="mt-8 grid grid-cols-2 gap-6 border-t border-white/10 pt-6 lg:grid-cols-4">
          {[
            { label: "Accounts", value: String(data.counts.users) },
            { label: "Courses", value: String(data.counts.courses) },
            { label: "Documents indexed", value: compact(data.counts.documentsReady) },
            { label: "Failed jobs", value: String(data.counts.failedJobs), note: data.counts.failedJobs > 0 ? "Needs attention" : "" },
          ].map((figure) => (
            <div key={figure.label}>
              <dt className="text-sm text-cover-muted">{figure.label}</dt>
              <dd className="mt-1 text-4xl leading-none font-extrabold">{figure.value}</dd>
              {figure.note ? <dd className="mt-1.5 text-sm font-semibold text-brand">{figure.note}</dd> : null}
            </div>
          ))}
        </dl>
      </section>

      <section className="mt-6" aria-labelledby="services">
        <h2 id="services" className="mb-3 text-[17px] font-bold text-ink">Services</h2>
        <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {data.services.map((service) => (
            <li key={service.name} className="card flex flex-col items-start gap-3 p-5">
              <Status tone={HEALTH[service.state].tone}>{HEALTH[service.state].label}</Status>
              <div>
                <p className="font-bold text-ink">{service.name}</p>
                <p className="mt-0.5 text-sm text-ink-2">{service.detail}</p>
              </div>
            </li>
          ))}
        </ul>
      </section>

      <div className="mt-4">
        <ChartPanel
          title="Model requests"
          description="Calls to the AI service per day, last 14 days."
          points={requests}
          valueHeading="Requests"
          format={(v) => compact(Math.round(v))}
        >
          <Columns
            points={requests}
            format={(v) => compact(Math.round(v))}
            label="Model requests per day over the last 14 days"
          />
        </ChartPanel>
      </div>
    </div>
  );
}
