"use client";

import { ClipboardList } from "lucide-react";
import Link from "next/link";
import { api, type ExamSummary } from "@/lib/api";
import { plural, relativeDay } from "@/lib/format";
import { usePolling, useQuery } from "@/lib/use-query";
import { useCourse } from "@/components/shell/app-shell";
import { buttonClass } from "@/components/ui/button";
import { EmptyState, ErrorNote, LoadingLines } from "@/components/ui/feedback";
import { PageHeader } from "@/components/ui/page";
import { Status } from "@/components/ui/status";

function statusCell(exam: ExamSummary) {
  if (exam.status === "generating") return <Status tone="busy">Writing questions</Status>;
  if (exam.status === "approved") return <Status tone="good">Approved</Status>;
  const left = exam.questionCount - exam.approvedCount;
  return <Status tone="warn">{plural(left, "question")} to review</Status>;
}

export default function ExamsPage() {
  const course = useCourse();
  const { data, error, reload } = useQuery(`exams:${course.id}`, () => api.listExams(course.id));

  usePolling((data ?? []).some((e) => e.status === "generating"), reload, 1500);

  if (error) return <ErrorNote error={error} onRetry={reload} />;

  return (
    <>
      <PageHeader
        title="Exams"
        description="Questions drafted from this course's materials. You approve every one before it counts."
        actions={
          <Link href="/professor/exams/new" className={buttonClass("brand")}>
            <ClipboardList className="size-4" aria-hidden />
            Build an exam
          </Link>
        }
      />

      {!data ? (
        <div className="card p-5">
          <LoadingLines label="Loading exams" />
        </div>
      ) : data.length === 0 ? (
        <div className="card p-5">
          <EmptyState
            title="No exams yet"
            action={
              <Link href="/professor/exams/new" className={buttonClass("brand")}>
                Build your first exam
              </Link>
            }
          >
            Choose the topics and how many questions you want, and StudyGraph drafts them from your uploaded
            materials.
          </EmptyState>
        </div>
      ) : (
        <ul aria-label="Exams in this course" className="grid gap-4 md:grid-cols-2 2xl:grid-cols-3">
          {data.map((exam) => (
            <li key={exam.id} className="card relative flex flex-col gap-4 p-6 transition-transform hover:-translate-y-0.5 motion-reduce:transition-none">
              <div className="flex flex-wrap items-center justify-between gap-2">
                {statusCell(exam)}
                <span className="text-sm text-ink-3">Created {relativeDay(exam.createdAt).replace(/^(Today|Yesterday)/, (word) => word.toLowerCase())}</span>
              </div>
              {/* The link stretches over the card, so the whole card is clickable. */}
              <h2 className="reading text-xl leading-snug font-semibold text-ink">
                <Link href={`/professor/exams/${exam.id}`} className="after:absolute after:inset-0 after:rounded-[1.25rem]">
                  {exam.title}
                </Link>
              </h2>
              <p className="text-sm text-ink-2">
                {plural(exam.questionCount, "question")} · {plural(exam.totalPoints, "point")}
              </p>
              <div className="mt-auto">
                <p className="mb-1.5 flex justify-between text-[13px] text-ink-3">
                  <span>Approved questions</span>
                  <span className="tabular-nums">
                    {exam.approvedCount} of {exam.questionCount}
                  </span>
                </p>
                <div aria-hidden className="h-2 overflow-hidden rounded-full bg-series-track">
                  <div className="h-full rounded-full bg-series" style={{ width: `${exam.questionCount ? (exam.approvedCount / exam.questionCount) * 100 : 0}%` }} />
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
