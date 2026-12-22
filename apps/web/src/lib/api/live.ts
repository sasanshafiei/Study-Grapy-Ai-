/**
 * Live API client: talks to core-api over HTTP.
 *
 * This file is also the web team's proposal for the public API. Every path
 * below is listed in contracts/core-api.web.md so the backend can implement
 * them one at a time. Until an endpoint exists, calling it here fails with a
 * readable error and the screen shows it; run in mock mode to see the full UI.
 *
 * Conventions:
 *   - Base URL comes from NEXT_PUBLIC_API_URL (default http://localhost:8000).
 *   - All paths sit under /api/v1.
 *   - The backend speaks snake_case JSON. We convert both ways here, so the
 *     rest of the app only ever sees the camelCase shapes in types.ts.
 *   - Auth is a bearer token in the Authorization header.
 */

import { getSession, setSession } from "@/lib/session";
import {
  ApiError,
  type Api,
  type AttemptResult,
  type ChatMessage,
  type Citation,
  type Exam,
  type ExamItem,
  type Job,
  type ServiceHealth,
  type ExamSummary,
  type Question,
  type Recommendation,
  type Session,
  type Source,
  type TopicMastery,
} from "./types";

const BASE = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/$/, "");
const V1 = `${BASE}/api/v1`;

// --- snake_case <-> camelCase -------------------------------------------------

type Json = null | boolean | number | string | Json[] | { [key: string]: Json };

const toCamelKey = (k: string) => k.replace(/_([a-z0-9])/g, (_, c: string) => c.toUpperCase());
const toSnakeKey = (k: string) => k.replace(/[A-Z]/g, (c) => `_${c.toLowerCase()}`);

function convertKeys(value: Json, convert: (k: string) => string): Json {
  if (Array.isArray(value)) return value.map((v) => convertKeys(v, convert));
  if (value !== null && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value).map(([k, v]) => [convert(k), convertKeys(v, convert)]),
    );
  }
  return value;
}

const fromServer = <T,>(body: unknown) => convertKeys(body as Json, toCamelKey) as T;
const toServer = (body: unknown) => JSON.stringify(convertKeys(body as Json, toSnakeKey));

// --- Requests ---------------------------------------------------------------

function authHeaders(): Record<string, string> {
  const token = getSession()?.token;
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function failure(response: Response): Promise<ApiError> {
  let message = "";
  try {
    // core-api errors are {detail, code}; older drafts used {message}.
    const body = (await response.json()) as { detail?: unknown; message?: unknown };
    if (typeof body.message === "string") message = body.message;
    else if (typeof body.detail === "string") message = body.detail;
  } catch {
    // Not JSON: fall back to the status-based message below.
  }
  if (response.status === 401) {
    setSession(null);
    return new ApiError(message || "Your session has ended. Sign in again.", 401);
  }
  if (response.status === 403) {
    return new ApiError(message || "Your account is not allowed to do that.", 403);
  }
  if (response.status === 404) {
    return new ApiError(
      message || "The server does not have this yet. The endpoint may not be built.",
      404,
    );
  }
  return new ApiError(
    message || `The server could not complete the request (status ${response.status}).`,
    response.status,
  );
}

async function send(path: string, init: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(`${V1}${path}`, {
      ...init,
      headers: { ...authHeaders(), ...init.headers },
    });
  } catch {
    throw new ApiError(
      `Could not reach the server at ${BASE}. Check that core-api is running.`,
    );
  }
  if (!response.ok) throw await failure(response);
  return response;
}

async function get<T>(path: string): Promise<T> {
  const response = await send(path, { method: "GET" });
  return fromServer<T>(await response.json());
}

async function write<T>(
  method: "POST" | "PUT" | "PATCH" | "DELETE",
  path: string,
  body?: unknown,
  extraHeaders: Record<string, string> = {},
): Promise<T> {
  const response = await send(path, {
    method,
    headers: { ...(body === undefined ? {} : { "Content-Type": "application/json" }), ...extraHeaders },
    body: body === undefined ? undefined : toServer(body),
  });
  if (response.status === 204) return undefined as T;
  return fromServer<T>(await response.json());
}

// --- Quiz bookkeeping ---------------------------------------------------------
//
// core-api answers with a quiz (quiz_id + questions whose choices are {id, text}),
// and an attempt must name the quiz and the chosen choice id. The UI works with
// plain question lists and choice texts, so we remember the mapping here.

interface ServerChoice { id: string; text: string }
interface ServerQuestion {
  id: string; topicId: string; topicName: string; type: Question["type"];
  difficulty: Question["difficulty"]; stem: string; hint: string; choices: ServerChoice[];
}
interface ServerQuiz { quizId: string; questions: ServerQuestion[]; failure: { detail: string } | null }
interface ServerAttempt {
  correct: boolean;
  correctAnswer: ServerChoice;
  explanation: string;
  citations: Omit<Citation, "marker">[];
  mastery: {
    topicId: string; topicName: string; before: number | null; after: number;
    attempts: number; trend: "first" | "up" | "down" | "steady";
  };
}

// --- Exams --------------------------------------------------------------------
//
// core-api's exam builder is richer than the web's first draft: a bank of questions that are
// approved one by one, an exam that holds items, optimistic versions (If-Match) and a finalize step
// bound to a reviewed preview. The screens keep their simple shape; this layer translates.

interface SrvChoice { id: string; text: string }
interface SrvExamItem {
  id: string; questionId: string; questionStatus: "draft" | "approved" | "retired"; questionVersion: number;
  points: number; blueprintRowId: string | null;
  question: {
    type: ExamItem["type"]; difficulty: ExamItem["difficulty"]; stem: string;
    choices: SrvChoice[] | null; topic: { id: string; name: string } | null;
    answerKey: { choiceId?: string; modelAnswer?: string; rubric?: string } | null;
    sourceRefs: { title: string | null; locatorLabel: string | null }[];
  };
}
interface SrvBlueprintRow {
  id: string; topic: { id: string; name: string } | null; type: ExamItem["type"] | null;
  difficulty: ExamItem["difficulty"] | null; count: number; pointsEach: number; assigned: number;
}
interface SrvExam {
  id: string; courseId: string; title: string; status: "draft" | "finalized" | "archived"; version: number;
  createdAt: string; itemCount: number; totalPoints: number; items: SrvExamItem[];
  blueprint: { rows: SrvBlueprintRow[] };
}
interface SrvExamSummary {
  id: string; title: string; status: SrvExam["status"]; version: number; itemCount: number;
  totalPoints: number; updatedAt: string;
}

const examCourse = new Map<string, string>(); // exam id -> course id (the web routes carry no course)
const examGenerating = new Set<string>();      // exams whose AI drafts are still being written
const examDraftError = new Map<string, string>(); // exam id -> why drafting failed (shown once)
/** crypto.randomUUID exists only in secure contexts (https, localhost); a LAN-IP demo URL has none. */
function newKey(): string {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}
const quoted = (version: number) => `"${version}"`;

function examStatus(exam: { id: string; status: SrvExam["status"] }): Exam["status"] {
  if (examGenerating.has(exam.id)) return "generating";
  return exam.status === "draft" ? "in_review" : "approved";
}

function toExamItem(item: SrvExamItem): ExamItem {
  const q = item.question;
  const choices = (q.choices ?? []).map((c) => c.text);
  const key = q.answerKey ?? {};
  const answer = key.choiceId
    ? (q.choices ?? []).find((c) => c.id === key.choiceId)?.text ?? key.choiceId
    : key.modelAnswer ?? "";
  const ref = q.sourceRefs[0];
  return {
    id: item.id,
    topicId: q.topic?.id ?? "",
    topicName: q.topic?.name ?? "General",
    type: q.type,
    difficulty: q.difficulty,
    stem: q.stem,
    choices,
    answer,
    rubric: key.rubric ?? "",
    points: item.points,
    status: item.questionStatus === "approved" ? "approved" : item.questionStatus === "retired" ? "rejected" : "pending",
    flags: [],
    citation: ref
      ? { ...NO_CITATION_BASE, title: ref.title ?? "Course material", locator: ref.locatorLabel ?? "" }
      : { ...NO_CITATION_BASE },
  };
}

function toExam(exam: SrvExam): Exam {
  const items = exam.items.map(toExamItem);
  return {
    id: exam.id,
    title: exam.title,
    status: examStatus(exam),
    createdAt: exam.createdAt,
    questionCount: exam.itemCount,
    totalPoints: exam.totalPoints,
    approvedCount: items.filter((i) => i.status === "approved").length,
    blueprint: exam.blueprint.rows.map((r) => ({
      topicId: r.topic?.id ?? "",
      type: r.type ?? "mcq",
      difficulty: r.difficulty ?? "medium",
      count: r.count,
      pointsEach: r.pointsEach,
    })),
    items,
  };
}

async function courseOfExam(examId: string): Promise<string> {
  const known = examCourse.get(examId);
  if (known) return known;
  // After a page reload the map is empty: look the exam up in the professor's courses.
  for (const course of await get<{ id: string }[]>("/courses")) {
    const list = await get<{ items: SrvExamSummary[] }>(`/courses/${course.id}/exams?status=draft&limit=100`)
      .catch(() => ({ items: [] as SrvExamSummary[] }));
    const finalized = await get<{ items: SrvExamSummary[] }>(`/courses/${course.id}/exams?status=finalized&limit=100`)
      .catch(() => ({ items: [] as SrvExamSummary[] }));
    if ([...list.items, ...finalized.items].some((e) => e.id === examId)) {
      examCourse.set(examId, course.id);
      return course.id;
    }
  }
  throw new ApiError("This exam was not found in your courses.", 404);
}

async function readExam(examId: string): Promise<SrvExam> {
  const courseId = await courseOfExam(examId);
  return get<SrvExam>(`/courses/${courseId}/exams/${examId}`);
}

/** Draft questions for every blueprint row, then put each into the exam on its matching row. */
async function draftExamQuestions(courseId: string, exam: SrvExam): Promise<void> {
  const base = `/courses/${courseId}/exams/${exam.id}`;
  // The drafts are put into the exam by this page once core-api returns them (minutes with a local model).
  // A reload or a closed tab in the meantime leaves them unattached in the bank, so ask before leaving.
  const keep = (event: BeforeUnloadEvent) => event.preventDefault();
  window.addEventListener("beforeunload", keep);
  try {
    const drafts = await write<{ questionIds: string[] }>("POST", `${base}/generate-drafts`, { rowIds: null });
    let current = exam;
    const used = new Map<string, number>();
    for (const questionId of drafts.questionIds) {
      const q = await get<{ type: string; difficulty: string; topic: { id: string } | null }>(
        `/courses/${courseId}/exam-questions/${questionId}`,
      );
      const row = current.blueprint.rows.find(
        (r) =>
          (r.topic?.id ?? null) === (q.topic?.id ?? null) &&
          (r.type === null || r.type === q.type) &&
          (r.difficulty === null || r.difficulty === q.difficulty) &&
          (used.get(r.id) ?? 0) < r.count,
      );
      if (row) used.set(row.id, (used.get(row.id) ?? 0) + 1);
      current = await write<SrvExam>(
        "POST",
        `${base}/items`,
        { questionId, points: row?.pointsEach ?? 1, position: null, blueprintRowId: row?.id ?? null },
        { "If-Match": quoted(current.version) },
      );
    }
  } catch (reason) {
    examDraftError.set(exam.id, reason instanceof Error ? reason.message : "Drafting the questions failed.");
  } finally {
    window.removeEventListener("beforeunload", keep);
    examGenerating.delete(exam.id);
  }
}

// GET /courses/{id}/dashboard, after camelCase conversion (only the fields the UI uses).
interface ServerDashboard {
  topics: {
    topicId: string; name: string; practiced: boolean; attempts: number; accuracy: number | null;
    baseline: { value: number | null } | null;
    prediction: { mastery: number; nextReviewAt: string | null } | null;
  }[];
  daily: { date: string; accuracy: number | null; attempts: number }[];
  totals: { attempts: number; accuracy: number | null };
  streak: { days: number };
  activity: { studyTime: { minutes7d: number | null; byDay: { date: string; minutes: number | null }[] | null } };
  recommendations: {
    items: {
      id: string; type: Recommendation["type"]; topicId: string; topicName: string;
      reason: { text: string };
      target: { title: string | null; origin: "class" | "external" | null; url: string | null };
    }[];
  };
}

interface SrvCell { status: "released" | "withheld"; accuracy: number | null; contributors: string | null; attempts: string | null }
interface SrvAnalytics {
  policy: { minGroupSize: number };
  weeks: {
    status: "released" | "pending_release";
    overall: SrvCell | null;
    topics: { topicId: string; name: string | null; cell: SrvCell }[] | null;
  }[];
}
/** "5-9" -> 5, "100+" -> 100: the lower bound of a privacy band. */
const bandFloor = (band: string | null | undefined) => (band ? Number.parseInt(band, 10) || 0 : 0);

const quizOf = new Map<string, { quizId: string; choices: ServerChoice[] }>();
const QUIZ_MAX_TOPICS = 5; // core-api QUIZ_MAX_TOPICS (default and maximum)

const NO_CITATION_BASE: Citation = {
  marker: 1, chunkId: "", origin: "class", title: "Course material", locator: "", url: null, snippet: "",
};

const NO_CITATION: Citation = {
  marker: 1, chunkId: "", origin: "class", title: "Course material", locator: "", url: null, snippet: "",
};

// --- Admin --------------------------------------------------------------------

type SrvRunStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";
interface SrvOverview {
  features: { indexingEnabled: boolean; chatEnabled: boolean; quizEnabled: boolean; examsEnabled: boolean };
  documents: { indexed: number };
  jobs: { parse: { failed: number }; index: { failed: number }; harvest: { failed: number } };
}
interface SrvAdminSource {
  id: string; kind: string | null; name: string | null; provider: string | null; domain: string | null;
  licence: string | null; enabled: boolean;
  documents: { indexed: number };
  lastRun: { status: SrvRunStatus; createdAt: string; finishedAt: string | null; errorCode: string | null } | null;
}
interface SrvAdminJob {
  id: string; kind: Job["kind"]; status: SrvRunStatus; createdAt: string; startedAt: string | null;
  finishedAt: string | null;
  subject: { courseId: string | null; documentId: string | null; sourceId: string | null };
  error: { code: string; message: string | null } | null;
}

function toSource(s: SrvAdminSource): Source {
  const run = s.lastRun;
  return {
    id: s.id,
    kind: (s.kind ?? "website") as Source["kind"],
    name: s.name ?? s.provider ?? s.kind ?? "Source",
    domain: s.domain ?? "",
    licence: s.licence ?? "",
    enabled: s.enabled,
    schedule: "Scheduled harvest",
    lastRunAt: run ? (run.finishedAt ?? run.createdAt) : null,
    lastRun: !run ? "never" : run.status === "succeeded" ? "ok"
      : run.status === "failed" || run.status === "cancelled" ? "failed" : "running",
    documents: s.documents.indexed,
    error: run?.errorCode ?? null,
  };
}

function toJob(j: SrvAdminJob): Job {
  return {
    id: j.id,
    kind: j.kind,
    subject: j.subject.documentId ?? j.subject.sourceId ?? j.subject.courseId ?? "",
    state: j.status === "cancelled" ? "failed" : j.status,
    startedAt: j.startedAt ?? j.createdAt,
    finishedAt: j.finishedAt,
    fetched: 0,
    indexed: 0,
    skipped: 0,
    error: j.error ? (j.error.message ?? j.error.code) : null,
  };
}

// --- The API ----------------------------------------------------------------

export const liveApi: Api = {
  mode: "live",

  async login(email, password) {
    const body = await write<{ accessToken: string; user: Session["user"] }>(
      "POST",
      "/auth/login",
      { email, password },
    );
    return { token: body.accessToken, user: body.user };
  },

  listCourses: () => get("/courses"),
  listTopics: (courseId) => get(`/courses/${courseId}/topics`),

  async getStudentDashboard(courseId) {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    const d = await get<ServerDashboard>(`/courses/${courseId}/dashboard${tz ? `?tz=${encodeURIComponent(tz)}` : ""}`);
    const mastery: TopicMastery[] = d.topics
      .filter((t) => t.practiced)
      .map((t) => ({
        topicId: t.topicId,
        topicName: t.name,
        // The learned model's estimate when there is one, else the accuracy baseline.
        mastery: t.prediction?.mastery ?? t.baseline?.value ?? t.accuracy ?? 0,
        attempts: t.attempts,
        trend: "flat",
        nextReviewAt: t.prediction?.nextReviewAt ?? null,
      }));
    const recommendations: Recommendation[] = d.recommendations.items.map((r) => ({
      id: r.id,
      type: r.type,
      topicId: r.topicId,
      topicName: r.topicName,
      title: r.target.title ?? r.topicName,
      reason: r.reason.text,
      origin: r.target.origin ?? null,
      sourceTitle: r.target.title ?? null,
      url: r.target.url ?? null,
      minutes: r.type === "practice_quiz" ? 10 : 15,
    }));
    const byDay = d.activity.studyTime.byDay ?? [];
    return {
      mastery,
      recommendations,
      accuracyByDay: d.daily.map((x) => ({ date: x.date, accuracy: x.accuracy, attempts: x.attempts })),
      // Study time is optional on the server (no client reports yet): show zero minutes per day then.
      minutesByDay: (byDay.length > 0 ? byDay : d.daily).map((x) => ({
        date: x.date,
        minutes: "minutes" in x ? (x.minutes ?? 0) : 0,
      })),
      stats: {
        questionsAnswered: d.totals.attempts,
        accuracy: d.totals.accuracy ?? 0,
        streakDays: d.streak.days,
        minutesThisWeek: d.activity.studyTime.minutes7d ?? 0,
      },
    };
  },

  /**
   * Streams an answer over server-sent events:
   *   event: token   data: {"text": "next few words"}
   *   event: done    data: {the full ChatMessage, snake_case}
   *   event: error   data: {"message": "..."}
   */
  async ask(courseId, question, scope, onText) {
    const response = await send(`/courses/${courseId}/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      // core-api accepts only {question, scope, session_id}; it rejects unknown keys,
      // so the picked documents are not sent (the scope already says class or class + external).
      body: toServer({ question, scope: scope === "class_plus_web" ? "class_plus_external" : scope }),
    });
    if (!response.body) throw new ApiError("The server sent an empty answer.");

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let text = "";
    let done: ChatMessage | null = null;

    for (;;) {
      const chunk = await reader.read();
      if (chunk.done) break;
      buffer += decoder.decode(chunk.value, { stream: true });

      let boundary = buffer.indexOf("\n\n");
      while (boundary !== -1) {
        const frame = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        boundary = buffer.indexOf("\n\n");

        let event = "message";
        const data: string[] = [];
        for (const line of frame.split("\n")) {
          if (line.startsWith("event:")) event = line.slice(6).trim();
          else if (line.startsWith("data:")) data.push(line.slice(5).trim());
        }
        if (data.length === 0) continue;
        const payload: unknown = JSON.parse(data.join("\n"));

        if (event === "token") {
          text += (payload as { text: string }).text;
          onText(text);
        } else if (event === "done") {
          done = fromServer<ChatMessage>(payload);
        } else if (event === "error") {
          throw new ApiError((payload as { message: string }).message);
        }
      }
    }

    if (!done) throw new ApiError("The answer stopped before it was finished. Ask again.");
    return done;
  },

  joinCourse: (joinCode) => write("POST", "/courses/join", { joinCode }),
  createCourse: (name, code) => write("POST", "/courses", { name, code }),

  async generateQuiz(courseId, request) {
    let topicIds = request.topicIds;
    if (topicIds.length === 0) {
      // "Leave every topic unticked to practise all of them": core-api takes 1 to 5 topics per quiz
      // (QUIZ_MAX_TOPICS), so practise a random 5 of the course's topics.
      const all = await get<{ id: string }[]>(`/courses/${courseId}/topics`);
      topicIds = all.map((t) => t.id).sort(() => Math.random() - 0.5).slice(0, QUIZ_MAX_TOPICS);
    }
    const create = (count: number) =>
      write<ServerQuiz>(
        "POST",
        `/courses/${courseId}/quizzes`,
        { ...request, topicIds, count, scope: "class_only" },
        { "Idempotency-Key": newKey() },
      );
    let quiz: ServerQuiz;
    try {
      // core-api serves at most 10 questions per quiz.
      quiz = await create(Math.min(request.count, 10));
    } catch (reason) {
      // A deployment may allow fewer (the demo overlay sets QUIZ_MAX_QUESTIONS=5): ask again with its maximum.
      const max = reason instanceof ApiError && reason.status === 422
        ? /between 1 and (\d+) questions/.exec(reason.message) : null;
      if (!max) throw reason;
      quiz = await create(Number(max[1]));
    }
    if (quiz.failure || quiz.questions.length === 0) {
      throw new ApiError(quiz.failure?.detail ?? "No questions could be made for these topics. Try again.");
    }
    return quiz.questions.map((q) => {
      quizOf.set(q.id, { quizId: quiz.quizId, choices: q.choices });
      return { ...q, choices: q.choices.map((c) => c.text) };
    });
  },

  async submitAttempt(courseId, input) {
    const known = quizOf.get(input.questionId);
    if (!known) throw new ApiError("This question is from an earlier session. Start a new practice set.");
    const choiceId = known.choices.find((c) => c.text === input.answer)?.id ?? input.answer;
    const result = await write<ServerAttempt>("POST", `/courses/${courseId}/attempts`, {
      quizId: known.quizId,
      questionId: input.questionId,
      answer: choiceId,
      hintCount: Math.min(input.hintCount, 1),
      responseMs: Math.min(input.responseMs, 3_600_000),
    });
    const m = result.mastery;
    const mapped: AttemptResult = {
      correct: result.correct,
      correctAnswer: result.correctAnswer.text,
      explanation: result.explanation,
      citation: result.citations[0] ? { ...result.citations[0], marker: 1 } : NO_CITATION,
      masteryBefore: m.before ?? m.after,
      mastery: {
        topicId: m.topicId,
        topicName: m.topicName,
        mastery: m.after,
        attempts: m.attempts,
        trend: m.trend === "up" || m.trend === "down" ? m.trend : "flat",
        nextReviewAt: null,
      },
    };
    return mapped;
  },

  listDocuments: (courseId) => get(`/courses/${courseId}/documents`),

  async uploadDocument(courseId, file) {
    const form = new FormData();
    form.append("file", file);
    // No Content-Type header: the browser sets the multipart boundary itself.
    const response = await send(`/courses/${courseId}/documents`, { method: "POST", body: form });
    return fromServer(await response.json());
  },

  deleteDocument: (documentId) => write("DELETE", `/documents/${documentId}`),

  async getClassAnalytics(courseId) {
    // core-api sends privacy-banded weekly releases (AnalyticsResponse), not the web's ClassAnalytics shape.
    const [a, courses] = await Promise.all([
      get<SrvAnalytics>(`/courses/${courseId}/analytics`).catch((e: unknown) => {
        if (e instanceof ApiError && e.status === 503) return null; // ANALYTICS_ENABLED=false
        throw e;
      }),
      get<{ id: string; studentCount: number }[]>("/courses"),
    ]);
    const week = a?.weeks.find((w) => w.status === "released");
    const overall = week?.overall?.status === "released" ? week.overall : null;
    const topics = (week?.topics ?? [])
      .filter((t) => t.cell.status === "released" && typeof t.cell.accuracy === "number")
      .map((t) => ({
        topicId: t.topicId,
        topicName: t.name ?? "Topic",
        averageMastery: t.cell.accuracy as number,
        attempts: bandFloor(t.cell.attempts),
        studentsWithData: bandFloor(t.cell.contributors),
      }));
    return {
      studentCount: courses.find((c) => c.id === courseId)?.studentCount ?? 0,
      activeThisWeek: bandFloor(overall?.contributors),
      questionsAnswered: bandFloor(overall?.attempts),
      classAccuracy: overall?.accuracy ?? 0,
      hiddenForPrivacy: topics.length === 0,
      minimumGroupSize: a?.policy.minGroupSize ?? 5,
      topics,
      hardestItems: [], // item_analysis.available is always false on core-api
    };
  },
  async listExams(courseId) {
    const list = await get<{ items: SrvExamSummary[] }>(`/courses/${courseId}/exams?limit=100`);
    return Promise.all(
      list.items.map(async (e): Promise<ExamSummary> => {
        examCourse.set(e.id, courseId);
        // The list has no approval counts: read each exam (a course has only a handful).
        const full = await get<SrvExam>(`/courses/${courseId}/exams/${e.id}`);
        const exam = toExam(full);
        return {
          id: exam.id,
          title: exam.title,
          status: exam.status,
          createdAt: e.updatedAt,
          questionCount: exam.questionCount,
          totalPoints: exam.totalPoints,
          approvedCount: exam.approvedCount,
        };
      }),
    );
  },

  async getExam(examId) {
    const exam = toExam(await readExam(examId));
    const failed = examDraftError.get(examId);
    if (failed) {
      examDraftError.delete(examId);
      throw new ApiError(`The questions could not be drafted: ${failed} Try again shows the exam as it is.`);
    }
    return exam;
  },

  async createExam(courseId, title, blueprint) {
    let exam = await write<SrvExam>(
      "POST",
      `/courses/${courseId}/exams`,
      { title, instructions: null, durationMinutes: null },
      { "Idempotency-Key": newKey() },
    );
    examCourse.set(exam.id, courseId);
    const set = await write<{ exam: SrvExam }>(
      "PUT",
      `/courses/${courseId}/exams/${exam.id}/blueprint`,
      {
        rows: blueprint.map((r) => ({
          id: null,
          topicId: r.topicId || null,
          type: r.type,
          difficulty: r.difficulty,
          bloomLevel: null,
          count: r.count,
          pointsEach: r.pointsEach,
        })),
      },
      { "If-Match": quoted(exam.version) },
    );
    exam = set.exam;
    // Drafting takes a while with a local model: the review page polls while it runs.
    examGenerating.add(exam.id);
    void draftExamQuestions(courseId, exam).catch(() => undefined);
    return toExam(exam);
  },

  async updateExamItem(examId, itemId, patch) {
    const exam = await readExam(examId);
    const courseId = exam.courseId;
    const item = exam.items.find((i) => i.id === itemId);
    if (!item) throw new ApiError("This question is no longer in the exam.", 404);
    if (patch.stem !== undefined || patch.answer !== undefined || patch.rubric !== undefined) {
      throw new ApiError("Editing question text is not available here yet. Reject it and keep the others.");
    }
    if (patch.status === "approved" && item.questionStatus !== "approved") {
      await write("POST", `/courses/${courseId}/exam-questions/${item.questionId}/approve`, {}, {
        "If-Match": quoted(item.questionVersion),
      });
    } else if (patch.status === "rejected") {
      await write("DELETE", `/courses/${courseId}/exams/${examId}/items/${itemId}`, {}, {
        "If-Match": quoted(exam.version),
      });
    } else if (patch.points !== undefined) {
      await write("PATCH", `/courses/${courseId}/exams/${examId}/items/${itemId}`, { points: patch.points }, {
        "If-Match": quoted(exam.version),
      });
    }
    return toExam(await readExam(examId));
  },

  regenerateExamItem: async () => {
    throw new ApiError("Redrafting one question is not available yet. Reject it instead.");
  },

  async approveExam(examId) {
    const exam = await readExam(examId);
    // The professor reviewed every question on this page; the preview binds that review to the
    // exact content, so a change made elsewhere in the meantime makes the finalize fail safely.
    const preview = await get<{
      previewFingerprint: string | null;
      readiness: { ready: boolean; issues: { overridable: boolean }[] } | null;
    }>(`/courses/${exam.courseId}/exams/${examId}/preview?variant=answer_key`);
    // A rejected (removed) question leaves its blueprint row short: an overridable issue that
    // core-api accepts only with an explicit reason (10-500 chars).
    const issues = preview.readiness?.issues ?? [];
    const deviates = issues.length > 0 && issues.every((i) => i.overridable);
    await write("POST", `/courses/${exam.courseId}/exams/${examId}/finalize`, {
      previewFingerprint: preview.previewFingerprint,
      blueprintDeviationReason: deviates ? "Reviewed and approved by the professor with the questions shown." : null,
    }, { "If-Match": quoted(exam.version) });
    return toExam(await readExam(examId));
  },

  async getSystemOverview() {
    const o = await get<SrvOverview>("/admin/overview");
    const service = (name: string, on: boolean, failed = 0): ServiceHealth => ({
      name,
      state: !on ? "degraded" : failed > 0 ? "degraded" : "ok",
      detail: !on ? "Turned off" : failed > 0 ? `${failed} failed jobs` : "Running",
    });
    const failedJobs = o.jobs.parse.failed + o.jobs.index.failed + o.jobs.harvest.failed;
    return {
      services: [
        service("Indexing", o.features.indexingEnabled, o.jobs.parse.failed + o.jobs.index.failed),
        service("Chat", o.features.chatEnabled),
        service("Practice", o.features.quizEnabled),
        service("Exams", o.features.examsEnabled),
      ],
      // core-api has no user or course counts for admins yet.
      counts: { users: 0, courses: 0, documentsReady: o.documents.indexed, failedJobs },
      usageByDay: [],
    };
  },
  listUsers: () =>
    get<never>("/admin/users").catch((reason: unknown) => {
      // core-api has no account management yet (CE-3): say so instead of a bare "Not Found".
      if (reason instanceof ApiError && reason.status === 404) {
        throw new ApiError("Account management is not available on this server yet. Accounts are created by signing up.", 404);
      }
      throw reason;
    }),
  createUser: (input) => write("POST", "/admin/users", input),
  updateUser: (userId, patch) => write("PATCH", `/admin/users/${userId}`, patch),
  listSources: async () => (await get<{ items: SrvAdminSource[] }>("/admin/sources?limit=100")).items.map(toSource),
  createSource: async (input) => toSource(await write<SrvAdminSource>("POST", "/admin/sources", input)),
  async updateSource(sourceId, patch) {
    await write("PUT", `/admin/sources/${sourceId}/enabled`, { enabled: patch.enabled });
    const sources = (await get<{ items: SrvAdminSource[] }>("/admin/sources?limit=100")).items.map(toSource);
    const updated = sources.find((s) => s.id === sourceId);
    if (!updated) throw new ApiError("The source changed. Reload the page.");
    return updated;
  },
  // A harvest run belongs to one course (POST /admin/harvest-runs {course_id, source_id});
  // the sources page has no course picker yet, so this stays unavailable in live mode.
  runSource: async () => {
    throw new ApiError("Running a source from this page is not available yet. Harvests run on their schedule.");
  },
  listJobs: async () => (await get<{ items: SrvAdminJob[] }>("/admin/jobs?limit=100")).items.map(toJob),
  retryJob: (jobId) => write("POST", `/admin/jobs/${jobId}/retry`),
};
