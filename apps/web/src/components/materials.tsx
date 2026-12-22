"use client";

import { ExternalLink, FileText, Search, Trash2, Upload } from "lucide-react";
import { useRef, useState, type DragEvent } from "react";
import { api, type DocumentItem, type Origin } from "@/lib/api";
import { errorMessage, plural, relativeDay } from "@/lib/format";
import { useQuery, usePolling } from "@/lib/use-query";
import { useCourse } from "@/components/shell/app-shell";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { EmptyState, ErrorNote, LoadingLines } from "@/components/ui/feedback";
import { PageHeader } from "@/components/ui/page";
import { ORIGIN, OriginTag, Status } from "@/components/ui/status";
import { useToast } from "@/components/ui/toast";

const FILTERS: { value: Origin | "all"; label: string }[] = [
  { value: "all", label: "Everything" },
  { value: "class", label: "Class materials" },
  { value: "external", label: "Fetched sources" },
];

function statusCell(document: DocumentItem) {
  switch (document.status) {
    case "ready":
      return <Status tone="good">Ready</Status>;
    case "processing":
      return <Status tone="busy">Reading</Status>;
    case "queued":
      return <Status tone="waiting">Queued</Status>;
    case "failed":
      return <Status tone="crit">Failed</Status>;
  }
}

/**
 * The materials list, shared by the student and professor sections.
 *
 * `canManage` turns on uploading and removing. Students see the same list
 * read-only, so they can tell what the answers are drawing on.
 */
export function Materials({ canManage }: { canManage: boolean }) {
  const course = useCourse();
  const toast = useToast();
  const fileInput = useRef<HTMLInputElement>(null);

  const { data, error, reload, setData } = useQuery(`documents:${course.id}`, () =>
    api.listDocuments(course.id),
  );
  const [filter, setFilter] = useState<Origin | "all">("all");
  const [search, setSearch] = useState("");
  const [dragging, setDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [toRemove, setToRemove] = useState<DocumentItem | null>(null);
  const [removing, setRemoving] = useState(false);

  // While a file is being read, the list refreshes so the status moves on.
  const working = (data ?? []).some((d) => d.status === "queued" || d.status === "processing");
  usePolling(working, reload, 1500);

  async function upload(files: FileList | null) {
    if (!files || files.length === 0) return;
    // Copy first: the input is cleared right after this call starts, which empties its live FileList.
    const list = Array.from(files);
    setUploading(true);
    setUploadError(null);
    const failures: string[] = [];
    for (const file of list) {
      try {
        await api.uploadDocument(course.id, file);
      } catch (reason) {
        failures.push(errorMessage(reason));
      }
    }
    setUploading(false);
    if (failures.length > 0) setUploadError(failures.join(" "));
    else toast(`${plural(list.length, "file")} uploaded. Reading ${list.length === 1 ? "it" : "them"} now.`);
    reload();
  }

  async function remove() {
    if (!toRemove) return;
    setRemoving(true);
    try {
      await api.deleteDocument(toRemove.id);
      setData((data ?? []).filter((d) => d.id !== toRemove.id));
      toast(`${toRemove.title} removed.`);
      setToRemove(null);
    } catch (reason) {
      toast(errorMessage(reason), "error");
    } finally {
      setRemoving(false);
    }
  }

  function onDrop(event: DragEvent) {
    event.preventDefault();
    setDragging(false);
    void upload(event.dataTransfer.files);
  }

  if (error) return <ErrorNote error={error} onRetry={reload} />;

  const documents = data ?? [];
  const term = search.trim().toLowerCase();
  const shown = documents.filter(
    (d) =>
      (filter === "all" || d.origin === filter) &&
      (!term || `${d.title} ${d.sourceName ?? ""}`.toLowerCase().includes(term)),
  );
  const readyCount = documents.filter((d) => d.status === "ready").length;
  const classCount = documents.filter((d) => d.origin === "class").length;
  const fetchedCount = documents.filter((d) => d.origin !== "class").length;

  return (
    <>
      <PageHeader
        title="Materials"
        description={
          canManage
            ? "What this course can answer from. Upload your slides and notes; StudyGraph fetches open sources for the same topics on its own."
            : "What answers in this course are built from. Your professor uploads the class material; StudyGraph fetches the open sources."
        }
        actions={
          canManage ? (
            <Button
              variant="primary"
              busy={uploading}
              icon={<Upload className="size-4" aria-hidden />}
              onClick={() => fileInput.current?.click()}
            >
              Upload files
            </Button>
          ) : null
        }
      />

      {data ? (
        <dl className="mb-5 grid gap-4 sm:grid-cols-3">
          {[
            { label: "Class materials", value: classCount, bar: ORIGIN.class.mark },
            { label: "Fetched sources", value: fetchedCount, bar: ORIGIN.external.mark },
            { label: "Ready to answer from", value: `${readyCount} of ${documents.length}`, bar: "bg-series" },
          ].map((figure) => (
            <div key={figure.label} className="card relative overflow-hidden p-5 pl-6">
              <span aria-hidden className={`absolute inset-y-4 left-0 w-1.5 rounded-r-full ${figure.bar}`} />
              <dt className="text-sm font-semibold text-ink-2">{figure.label}</dt>
              <dd className="mt-1 text-[32px] leading-none font-extrabold text-ink">{figure.value}</dd>
            </div>
          ))}
        </dl>
      ) : null}

      {canManage ? (
        <>
          <input
            ref={fileInput}
            type="file"
            multiple
            accept=".pdf,.pptx"
            className="sr-only"
            aria-label="Upload files"
            tabIndex={-1}
            onChange={(e) => {
              void upload(e.target.files);
              e.target.value = "";
            }}
          />
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={onDrop}
            className={`mb-5 flex flex-col items-center rounded-3xl border-2 border-dashed px-6 py-9 text-center transition-colors ${
              dragging ? "border-series bg-sunken" : "border-rule-strong bg-surface"
            }`}
          >
            <span className="mb-3 flex size-12 items-center justify-center rounded-2xl bg-brand text-brand-ink">
              <Upload className="size-5" aria-hidden />
            </span>
            <p className="text-ink">
              Drop PDF or PowerPoint (.pptx) files here, or{" "}
              <button
                type="button"
                onClick={() => fileInput.current?.click()}
                className="font-semibold text-ink underline underline-offset-2"
              >
                choose files
              </button>
              .
            </p>
            <p className="mt-1 text-sm text-ink-3">Up to 25 MB each.</p>
          </div>
          {uploadError ? (
            <div className="mb-5">
              <ErrorNote error={new Error(uploadError)} />
            </div>
          ) : null}
        </>
      ) : null}

      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
      <div className="flex flex-wrap items-center gap-1 rounded-full border border-rule bg-surface p-1">
        {FILTERS.map((option) => {
          const active = option.value === filter;
          const n =
            option.value === "all" ? documents.length : option.value === "class" ? classCount : fetchedCount;
          return (
            <button
              key={option.value}
              type="button"
              aria-pressed={active}
              onClick={() => setFilter(option.value)}
              className={`min-h-10 rounded-full px-4 text-sm font-semibold transition-colors ${
                active ? "bg-action text-action-ink" : "text-ink-2 hover:bg-sunken hover:text-ink"
              }`}
            >
              {option.label} <span className="tabular-nums">({n})</span>
            </button>
          );
        })}
      </div>
        <label className="relative flex min-w-0 flex-1 items-center sm:max-w-xs">
          <Search className="pointer-events-none absolute left-4 size-4 text-ink-3" aria-hidden />
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search materials"
            aria-label="Search materials"
            className="h-12 w-full rounded-full border border-rule-strong bg-surface pr-4 pl-11 text-[15px] text-ink placeholder:text-ink-3"
          />
        </label>
      </div>

      {filter === "external" ? (
        <p className="mb-4 rounded-2xl bg-sunken px-5 py-4 text-sm text-ink-2">
          These were fetched automatically from allowed open sources, matched to this course&rsquo;s topics.
          Nobody uploaded them. An admin controls which sources are used.
        </p>
      ) : null}

      {!data ? (
        <div className="card p-5">
          <LoadingLines label="Loading materials" />
        </div>
      ) : shown.length === 0 ? (
        <div className="card p-5">
          <EmptyState title={term ? "No files match your search" : "Nothing here yet"}>
            {term
              ? "Try a shorter word, or choose Everything above."
              : canManage
                ? "Upload a lecture PDF to get started. Fetched sources appear once a harvest has run."
                : "Your professor has not added materials for this filter yet."}
          </EmptyState>
        </div>
      ) : (
        <ul aria-label="Course materials" className="grid gap-4 md:grid-cols-2 2xl:grid-cols-3">
          {shown.map((document) => (
            <li key={document.id} className="card relative flex flex-col gap-4 overflow-hidden p-5">
              <span aria-hidden className={`absolute inset-x-0 top-0 h-1.5 ${ORIGIN[document.origin].mark}`} />
              <div className="flex items-start gap-3">
                <span className="flex size-11 shrink-0 items-center justify-center rounded-xl bg-sunken text-ink">
                  <FileText className="size-5" aria-hidden />
                </span>
                <div className="min-w-0">
                  <h2 className="leading-snug font-bold break-words text-ink">{document.title}</h2>
                  <p className="mt-1 text-sm text-ink-3">
                    {document.pages ? `${plural(document.pages, "page")} · ` : ""}
                    {/* Lower-case only the words: a full date keeps its capital month. */}
                    Added {relativeDay(document.addedAt).replace(/^(Today|Yesterday)/, (word) => word.toLowerCase())}
                    {document.addedBy ? ` by ${document.addedBy}` : ""}
                  </p>
                </div>
              </div>

              {document.error ? <p className="text-sm text-crit-ink">{document.error}</p> : null}
              {document.sourceName || document.licence ? (
                <p className="text-sm text-ink-2">
                  {[document.sourceName, document.licence].filter(Boolean).join(" · ")}
                </p>
              ) : null}

              <div className="mt-auto flex flex-wrap items-center gap-2 border-t border-rule pt-4">
                <OriginTag origin={document.origin} />
                {statusCell(document)}
                <span className="ml-auto flex items-center gap-2">
                  {document.url ? (
                    <a
                      href={document.url}
                      target="_blank"
                      rel="noreferrer noopener"
                      className="inline-flex min-h-9 items-center gap-1.5 text-sm font-semibold text-ink underline underline-offset-2"
                    >
                      Open
                      <ExternalLink className="size-3.5" aria-hidden />
                    </a>
                  ) : null}
                  {canManage && document.origin === "class" ? (
                    <Button
                      size="sm"
                      variant="danger"
                      icon={<Trash2 className="size-3.5" aria-hidden />}
                      aria-label={`Remove ${document.title}`}
                      onClick={() => setToRemove(document)}
                    >
                      Remove
                    </Button>
                  ) : null}
                </span>
              </div>
            </li>
          ))}
        </ul>
      )}

      <Dialog open={toRemove !== null} onClose={() => setToRemove(null)} title="Remove this file?">
        <p className="text-ink-2">
          <span className="font-semibold text-ink">{toRemove?.title}</span> will be removed from this
          course, and answers will stop citing it. This cannot be undone.
        </p>
        <div className="mt-5 flex justify-end gap-2">
          <Button onClick={() => setToRemove(null)}>Keep it</Button>
          <Button variant="danger" busy={removing} onClick={() => void remove()}>
            Remove
          </Button>
        </div>
      </Dialog>
    </>
  );
}
