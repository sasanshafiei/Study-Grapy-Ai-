"use client";

import { useState } from "react";
import type { TopicClassStat } from "@/lib/api";
import { percent, plural } from "@/lib/format";

/**
 * Class mastery across the course, topic by topic in teaching order, with a
 * crosshair that can be dragged or moved with the arrow keys. The same numbers
 * are listed in full further down the page.
 */
export function Landscape({ topics }: { topics: TopicClassStat[] }) {
  const weakest = topics.reduce((low, t, i) => (t.averageMastery < topics[low].averageMastery ? i : low), 0);
  const [picked, setPicked] = useState(weakest);
  const index = Math.min(picked, topics.length - 1);
  const topic = topics[index];

  const x = (i: number) => (topics.length > 1 ? (i / (topics.length - 1)) * 100 : 50);
  const y = (value: number) => 100 - value * 100;
  const line = topics.map((t, i) => `${x(i)},${y(t.averageMastery)}`).join(" ");
  const summary = `${topic.topicName}: ${percent(topic.averageMastery)} average mastery`;

  return (
    <div>
      <p className="flex flex-wrap items-baseline justify-center gap-x-3 gap-y-1" aria-hidden>
        <span className="text-4xl font-extrabold text-cover-ink">{percent(topic.averageMastery)}</span>
        <span className="reading text-xl font-semibold text-cover-ink">{topic.topicName}</span>
        <span className="text-sm text-cover-muted">
          {plural(topic.attempts, "answer")} from {topic.studentsWithData} students
        </span>
      </p>

      <div className="relative mt-5 h-52 rounded-xl px-2 has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-brand">
        <div className="relative h-full">
          <svg viewBox="0 0 100 100" preserveAspectRatio="none" className="absolute inset-0 size-full overflow-visible" aria-hidden>
            <defs>
              <linearGradient id="landscape-fill" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0" stopColor="var(--mark-external)" stopOpacity="0.55" />
                <stop offset="1" stopColor="var(--mark-external)" stopOpacity="0" />
              </linearGradient>
            </defs>
            {[25, 50, 75].map((g) => (
              <line key={g} x1="0" x2="100" y1={g} y2={g} stroke="var(--cover-muted)" strokeOpacity="0.2" vectorEffect="non-scaling-stroke" />
            ))}
            <polygon points={`${x(0)},100 ${line} ${x(topics.length - 1)},100`} fill="url(#landscape-fill)" />
            <polyline points={line} fill="none" stroke="var(--mark-external)" strokeWidth="2.5" strokeLinejoin="round" vectorEffect="non-scaling-stroke" />
          </svg>
          <span aria-hidden className="absolute inset-y-0 w-px bg-brand transition-[left] duration-150 motion-reduce:transition-none" style={{ left: `${x(index)}%` }} />
          {topics.map((t, i) => (
            <span
              key={t.topicId}
              aria-hidden
              className={`absolute -translate-1/2 rounded-full ${i === index ? "size-4 border-[3px] border-cover bg-brand" : "size-2 bg-cover-ink"}`}
              style={{ left: `${x(i)}%`, top: `${y(t.averageMastery)}%` }}
            />
          ))}
        </div>
        {/* An invisible slider over the chart gives dragging, touch and keyboard control for free. */}
        <input
          type="range"
          min={0}
          max={topics.length - 1}
          step={1}
          value={index}
          onChange={(e) => setPicked(Number(e.target.value))}
          aria-label="Topic"
          aria-valuetext={summary}
          className="absolute inset-0 size-full cursor-ew-resize opacity-0"
        />
      </div>
      <p className="mt-3 text-center text-sm text-cover-muted">Drag across the chart, or use the arrow keys, to read each topic.</p>
    </div>
  );
}
