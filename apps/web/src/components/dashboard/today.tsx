import { ArrowRight, Minus, TrendingDown, TrendingUp } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";
import type { TopicMastery } from "@/lib/api";
import { percent, plural } from "@/lib/format";

const TICKS = 41;
const SWEEP = 270;

/** A dial whose needle sweeps into place, drawn with hairline ticks. */
export function Dial({ value, caption = "mastery" }: { value: number; caption?: string }) {
  const angle = (share: number) => -SWEEP / 2 + share * SWEEP;
  return (
    <svg viewBox="0 0 200 200" className="size-44 shrink-0" role="img" aria-label={`${percent(value)} ${caption}`}>
      {Array.from({ length: TICKS }, (_, i) => {
        const share = i / (TICKS - 1);
        return (
          <line
            key={i}
            x1="100"
            x2="100"
            y1="12"
            y2={i % 5 === 0 ? 30 : 24}
            transform={`rotate(${angle(share)} 100 100)`}
            stroke={share <= value ? "var(--brand)" : "var(--cover-muted)"}
            strokeOpacity={share <= value ? 1 : 0.35}
            strokeWidth="2.5"
            strokeLinecap="round"
          />
        );
      })}
      <g className="dial-needle" style={{ transform: `rotate(${angle(value)}deg)` }}>
        <path d="M100 36V62" stroke="var(--cover-ink)" strokeWidth="3" strokeLinecap="round" />
      </g>
      <text x="100" y="108" textAnchor="middle" fill="var(--cover-ink)" fontSize="40" fontWeight="800">
        {percent(value)}
      </text>
      <text x="100" y="132" textAnchor="middle" fill="var(--cover-muted)" fontSize="13">
        {caption}
      </text>
    </svg>
  );
}

/** The one thing to do now: practise the weakest topic. */
export function FocusCard({ topic }: { topic: TopicMastery }) {
  return (
    <section className="focus-card flex flex-wrap items-center justify-between gap-x-10 gap-y-6 rounded-3xl p-7 text-cover-ink sm:p-9">
      <div className="min-w-0 flex-1 basis-72">
        <p className="text-sm font-semibold text-cover-muted">Your weakest topic right now</p>
        <h2 className="reading mt-2 text-3xl leading-tight font-semibold sm:text-4xl">{topic.topicName}</h2>
        <p className="mt-3 max-w-prose text-cover-muted">
          Based on {plural(topic.attempts, "practice answer")}. A short quiz is the quickest way to move it.
        </p>
        <div className="mt-6 flex flex-wrap items-center gap-x-5 gap-y-2">
          <Link
            href={`/student/practice?topic=${topic.topicId}`}
            className="inline-flex min-h-12 items-center gap-2 rounded-full bg-brand px-6 font-extrabold text-brand-ink transition-transform hover:-translate-y-0.5 motion-reduce:transition-none"
          >
            Practise this topic
            <ArrowRight className="size-4" aria-hidden />
          </Link>
          <Link href="/student/ask" className="inline-flex min-h-11 items-center font-semibold underline underline-offset-4">
            Ask a question
          </Link>
        </div>
      </div>
      <Dial value={topic.mastery} />
    </section>
  );
}

/** A small trend line. Decorative: the numbers are in the charts further down, with a table view. */
function Sparkline({ values }: { values: (number | null)[] }) {
  const known = values.flatMap((v, i) => (v === null ? [] : [{ v, i }]));
  if (known.length < 2) return <div className="h-10" />;
  const max = Math.max(...known.map((p) => p.v), 0.001);
  const points = known.map((p) => `${(p.i / (values.length - 1)) * 100},${36 - (p.v / max) * 32}`).join(" ");
  return (
    <svg viewBox="0 0 100 40" preserveAspectRatio="none" className="h-10 w-full" aria-hidden>
      <polygon points={`${(known[0].i / (values.length - 1)) * 100},40 ${points} ${(known[known.length - 1].i / (values.length - 1)) * 100},40`} fill="var(--series-track)" />
      <polyline points={points} fill="none" stroke="var(--series)" strokeWidth="2" vectorEffect="non-scaling-stroke" strokeLinejoin="round" />
    </svg>
  );
}

/** This week against the week before, said in words as well as shown by the arrow. */
export function weekChange(values: number[], unit: string): ReactNode {
  const sum = (list: number[]) => list.reduce((total, v) => total + v, 0);
  const change = Math.round(sum(values.slice(-7)) - sum(values.slice(-14, -7)));
  const Icon = change > 0 ? TrendingUp : change < 0 ? TrendingDown : Minus;
  return (
    <>
      <Icon className="size-3.5 shrink-0" aria-hidden />
      {change === 0 ? "Same as the week before" : `${Math.abs(change)} ${unit} ${change > 0 ? "more" : "fewer"} than the week before`}
    </>
  );
}

export function StatCard({
  label,
  value,
  values,
  note,
}: {
  label: string;
  value: string;
  values: (number | null)[];
  note: ReactNode;
}) {
  return (
    <div className="card flex min-w-0 flex-col gap-3 p-5">
      <dt className="text-sm font-semibold text-ink-2">{label}</dt>
      <dd className="text-[32px] leading-none font-extrabold text-ink">{value}</dd>
      <dd>
        <Sparkline values={values} />
      </dd>
      <dd className="flex items-center gap-1.5 text-[13px] text-ink-3">{note}</dd>
    </div>
  );
}
