/**
 * react-query hooks over the Amber HTTP API (DOC2-overall §2.7 route table, DOC3-overall §3.10).
 *
 * The browser only calls this origin: `/api/v1/*` is proxied server-side to the API on the local
 * host (`src/app/api/v1/[...path]/route.ts`), which adds the API key. Components never fetch; the
 * route pages call these hooks and hand the data down.
 *
 * Routes A8 serves: results, runs/{id}/events (SSE, see lib/sse.ts), runs/{id}/state, controls,
 * profile, health. Routes the table names but the server does not serve yet (readiness, findings,
 * documents, changes, decisions): their hooks exist so the views are wired, and a 404 from the
 * framework (no such route) surfaces as `RouteNotServed`, which the views render as such.
 */
import {
  useMutation,
  useQueries,
  useQuery,
  type UseQueryResult,
} from "@tanstack/react-query";
import type { Envelope } from "@/contract";
import type { RunState } from "./reducer";
import { API_BASE, resumeRun } from "./sse";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

/** The API has no such route (FastAPI's default 404 body), as opposed to "no such record". */
export class RouteNotServed extends ApiError {}

export async function getJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: { accept: "application/json", ...(init?.headers ?? {}) },
  });
  const text = await res.text();
  const body = text ? (JSON.parse(text) as Record<string, unknown>) : {};
  if (!res.ok) {
    if (res.status === 404 && "detail" in body && !("code" in body)) {
      throw new RouteNotServed(404, "ROUTE_NOT_SERVED", `${path} is not served by this API`);
    }
    const code = typeof body.code === "string" ? body.code : `HTTP_${res.status}`;
    const detail = Array.isArray(body.detail) ? body.detail.map((d) => (d as { msg?: string }).msg ?? "").join("; ") : body.detail;
    const message = typeof body.message === "string" ? body.message : typeof detail === "string" && detail ? detail : res.statusText;
    throw new ApiError(res.status, code, message);
  }
  return body as T;
}

const enc = encodeURIComponent;
const retry = (count: number, err: Error) =>
  !(err instanceof ApiError && err.status < 500) && count < 2;

// --- served routes -----------------------------------------------------------------------------

export interface Health {
  status: string;
  schema_version: string;
  specialists: string[];
}

export interface ProfileInfo {
  id: string;
  hash: string;
  kind: string;
  web_mode: string;
  location_policy: string;
  handoff_gate: string;
}

export function useHealth(): UseQueryResult<Health> {
  return useQuery({ queryKey: ["health"], queryFn: () => getJson<Health>("/health"), retry });
}

export function useProfile(): UseQueryResult<ProfileInfo> {
  return useQuery({
    queryKey: ["profile"],
    queryFn: () => getJson<ProfileInfo>("/profile"),
    retry,
  });
}

/** Server-side fold (`GET /v1/runs/{id}/state?at_seq=`), the same reducer as `lib/reducer.ts`. */
export function useServerRunState(
  runId: string | null,
  atSeq?: number,
): UseQueryResult<RunState> {
  const q = atSeq === undefined ? "" : `?at_seq=${atSeq}`;
  return useQuery({
    queryKey: ["run-state", runId, atSeq ?? null],
    queryFn: () => getJson<RunState>(`/runs/${enc(runId ?? "")}/state${q}`),
    enabled: Boolean(runId),
    retry,
  });
}

/** Mission control: the folded state of each run this desk has opened. */
export function useServerRunStates(runIds: string[]): UseQueryResult<RunState>[] {
  return useQueries({
    queries: runIds.map((id) => ({
      queryKey: ["run-state", id, null],
      queryFn: () => getJson<RunState>(`/runs/${enc(id)}/state`),
      retry,
      refetchInterval: 5000,
    })),
  });
}

/** Result ids the API holds for these runs: a question with no finding is only readable there. */
export function useRunResultIds(runIds: string[]): string[] {
  const index = useQuery({
    queryKey: ["runs-index"],
    queryFn: () => getJson<{ runs: { run_id: string; result_ids?: string[] }[] }>("/runs"),
    retry,
    refetchInterval: 5000,
  });
  const wanted = new Set(runIds);
  return (index.data?.runs ?? []).filter((r) => wanted.has(r.run_id)).flatMap((r) => r.result_ids ?? []);
}

export function useResult(resultId: string | null): UseQueryResult<Envelope> {
  return useQuery({
    queryKey: ["result", resultId],
    queryFn: () => getJson<Envelope>(`/results/${enc(resultId ?? "")}`),
    enabled: Boolean(resultId),
    retry,
    staleTime: 30_000,
  });
}

export function useResults(resultIds: string[]): UseQueryResult<Envelope>[] {
  return useQueries({
    queries: resultIds.map((id) => ({
      queryKey: ["result", id],
      queryFn: () => getJson<Envelope>(`/results/${enc(id)}`),
      retry,
      staleTime: 30_000,
    })),
  });
}

// --- controls ----------------------------------------------------------------------------------

/** The control commands of DOC2-overall §2.14. */
export const CONTROL_COMMANDS = [
  "pause_run",
  "resume_run",
  "cancel_run",
  "approve_handoff",
  "deny_handoff",
  "set_budget",
  "rerun_specialist",
  "dispute_finding",
  "answer_open_item",
  "inject_revision",
  "switch_profile",
] as const;
export type ControlCommandName = (typeof CONTROL_COMMANDS)[number];

/** The commands the coordinator handles today (`ControlName` in core/coordinator/controls.py). */
export const SERVED_COMMANDS: ReadonlySet<ControlCommandName> = new Set([
  "pause_run",
  "resume_run",
  "approve_handoff",
  "deny_handoff",
  "set_budget",
  "switch_profile",
]);

export interface ControlRequest {
  command: ControlCommandName;
  run_id?: string | null;
  args?: Record<string, unknown>;
}

export interface ControlResult {
  command_id: string;
  command: string;
  state: "applied" | "rejected";
  reason: string | null;
  detail: Record<string, unknown>;
}

export function continueChatHandoff(handoffId: string): Promise<Envelope> {
  return getJson<Envelope>(`/chat/handoffs/${enc(handoffId)}/continue`, { method: "POST" });
}

export function newCommandId(): string {
  const rand =
    typeof crypto !== "undefined" && "randomUUID" in crypto
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  return `CMD-${rand}`;
}

export async function postControl(req: ControlRequest, commandId = newCommandId()) {
  return getJson<ControlResult>("/controls", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      command_id: commandId,
      command: req.command,
      run_id: req.run_id ?? null,
      args: req.args ?? {},
    }),
  });
}

/**
 * One control command (idempotent by command_id; the coordinator audits it as control.* events).
 * On success the run's stream is reopened from its last seq, so the events the command caused
 * arrive even when the run had already finished.
 */
export function useControl() {
  return useMutation({
    mutationFn: (req: ControlRequest) => postControl(req),
    onSuccess: (_res, req) => {
      if (req.run_id) resumeRun(req.run_id);
    },
  });
}

// --- tool routes --------------------------------------------------------------------------------

/** The `Request` fields a caller chooses; ids are minted here and the server binds `caller`/`access`. */
export interface ToolRequest {
  schema_version: string;
  project_id: string;
  package_id: string | null;
  jurisdiction_profile_id: string;
  deployment_profile_id: string;
  task: Record<string, unknown>;
  /** optional Request fields a caller may set (item and document ids, mode, options such as size_hint) */
  item_ids?: string[];
  document_ids?: string[];
  mode?: string;
  snapshot_id?: string | null;
  options?: Record<string, unknown>;
}

/**
 * One call of a generated tool route (`POST /v1/{specialist}/{tool}`); the answer is the run's
 * envelope. `caller` is overwritten by the server with the authenticated caller.
 */
export async function postTool(specialist: string, tool: string, req: ToolRequest) {
  const id = newCommandId().slice(4);
  return getJson<Envelope>(`/${enc(specialist)}/${enc(tool)}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ ...req, request_id: `REQ-${id}`, correlation_id: `COR-${id}`, caller: "console" }),
  });
}

/**
 * An index of the runs the API holds (`GET /v1/runs`). The A8 coordinator does not serve it, so a
 * 404 surfaces as `RouteNotServed` and mission control falls back to the runs this desk opened.
 */
export function useRunIndex(): UseQueryResult<{ runs: { run_id: string }[] }> {
  return useQuery({
    queryKey: ["run-index"],
    queryFn: () => getJson<{ runs: { run_id: string }[] }>("/runs"),
    retry: false,
    refetchInterval: 10_000,
  });
}

/** `GET /v1/scorecard`: the eval scorecard rows, when the API serves them (A8 does not). */
export function useScorecard(): UseQueryResult<{ rows: import("@/components/Scorecard").ScorecardRow[] }> {
  return useQuery({
    queryKey: ["scorecard"],
    queryFn: () => getJson<{ rows: import("@/components/Scorecard").ScorecardRow[] }>("/scorecard"),
    retry: false,
  });
}

// --- routes in the API table that A8 does not serve yet -----------------------------------------

/** The cited document's original bytes (the console's proposal; A8 serves no document route). */
export function documentFileUrl(documentId: string): string {
  return `${API_BASE}/documents/${enc(documentId)}/original`;
}

export function useReadiness(packageId: string | null): UseQueryResult<Record<string, unknown>> {
  return useQuery({
    queryKey: ["readiness", packageId],
    queryFn: () => getJson<Record<string, unknown>>(`/packages/${enc(packageId ?? "")}/readiness`),
    enabled: Boolean(packageId),
    retry,
  });
}

export function useChanges(
  packageId: string | null,
  since?: string,
): UseQueryResult<Record<string, unknown>> {
  const q = since ? `?since=${enc(since)}` : "";
  return useQuery({
    queryKey: ["changes", packageId, since ?? null],
    queryFn: () => getJson<Record<string, unknown>>(`/packages/${enc(packageId ?? "")}/changes${q}`),
    enabled: Boolean(packageId),
    retry,
  });
}

// --- Ask Amber (chat front door) ----------------------------------------------------------------

/** The plan and tool routes this API publishes (console server route over its OpenAPI). */
export function useServedRoutes(): UseQueryResult<{ routes: import("./served-routes").ServedRoute[] }> {
  return useQuery({
    queryKey: ["served-routes"],
    queryFn: async () => {
      const res = await fetch("/api/routes", { headers: { accept: "application/json" } });
      const body = (await res.json()) as { routes?: import("./served-routes").ServedRoute[]; code?: string; message?: string };
      if (!res.ok || !body.routes) throw new ApiError(res.status, body.code ?? `HTTP_${res.status}`, body.message ?? res.statusText);
      return { routes: body.routes };
    },
    retry: false,
    staleTime: 60_000,
  });
}

export interface PackageDocument {
  document_id: string;
  title: string;
  pages: number;
  source: string;
  original: boolean;
  doc_type?: string;
  media_type?: string;
}

export interface ChatToolEvent {
  tool: string;
  status: string;
  /** same value on the "running" and the "done"/"error" event of one call */
  call_id?: string;
  summary?: string;
  detail?: string;
  model_id?: string;
  latency_ms?: number;
  artifact_id?: string;
  args?: Record<string, unknown>;
  /** the specialist run this call made, once it is known */
  run_id?: string;
  /** when this console saw the call start and end (ms since epoch) */
  startedAt?: number;
  endedAt?: number;
}

export interface ChatArtifact {
  artifact_id: string;
  url: string;
  document_id?: string;
  page?: number;
  finding_id?: string;
  caption?: string;
}

export interface ChatStreamHandlers {
  onStatus?: (ev: { step?: number; message: string }) => void;
  onDelta?: (delta: string) => void;
  onThought?: (delta: string) => void;
  onTool?: (ev: ChatToolEvent) => void;
  onRun?: (ev: { run_id: string; parent_run_id?: string; parent_node_id?: string; result_id?: string; status?: string; specialist?: string; tool?: string }) => void;
  onArtifact?: (art: ChatArtifact) => void;
  /** a part of the answer that is ready before the whole answer is */
  onSection?: (ev: { id: string; markdown: string }) => void;
  onDone?: (ev: { status: string; run_ids?: string[]; result_ids?: string[] }) => void;
  onError?: (message: string) => void;
}

export function artifactUrl(artifactId: string): string {
  return `${API_BASE}/artifacts/${enc(artifactId)}`;
}

export function documentPagePngUrl(documentId: string, page = 1): string {
  return `${API_BASE}/documents/${enc(documentId)}/pages/${page}.png`;
}

/** Upload a PDF or image file (`PNG`, `JPEG`, `WEBP`) to `POST /v1/documents`. */
export async function uploadDocument(
  file: File,
  docType = "auto",
  projectId = "PRJ-DEMO",
): Promise<PackageDocument> {
  const form = new FormData();
  form.append("file", file);
  form.append("doc_type", docType);
  form.append("project_id", projectId);
  const res = await fetch(`${API_BASE}/documents`, { method: "POST", body: form });
  const text = await res.text();
  let body: Record<string, unknown> | null = null;
  try {
    body = JSON.parse(text) as Record<string, unknown>;
  } catch {
    // a plain-text or HTML error page: reported below with its status
  }
  if (!res.ok || !body) {
    const message = body?.message ?? (text.slice(0, 200) || res.statusText);
    throw new ApiError(res.status, String(body?.code ?? `HTTP_${res.status}`), String(message));
  }
  return body as unknown as PackageDocument;
}

/** Stream conversational Amber response and spawned specialist runs from `POST /v1/chat`. */
export async function streamChat(
  req: {
    prompt: string;
    document_ids: string[];
    history?: { role: "user" | "assistant"; content: string }[];
    /** documents an earlier turn of this conversation already reviewed */
    reviewed_document_ids?: string[];
    mode?: "agentic" | "pipeline";
    size?: "small" | "medium" | "large";
    /** the one specialist the user chose; the orchestrator runs no other */
    specialist?: string | null;
  },
  handlers: ChatStreamHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(`${API_BASE}/chat`, {
    method: "POST",
    headers: { "content-type": "application/json", accept: "text/event-stream" },
    body: JSON.stringify(req),
    signal,
  });
  if (!res.ok || !res.body) {
    const text = await res.text().catch(() => "");
    let msg = res.statusText || `HTTP ${res.status}`;
    try {
      const parsed = JSON.parse(text) as { message?: string };
      if (parsed.message) msg = parsed.message;
    } catch {
      if (text) msg = text;
    }
    throw new ApiError(res.status, `HTTP_${res.status}`, msg);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  const dispatch = (rawFrame: string) => {
    let eventName = "message";
    const dataLines: string[] = [];
    for (const line of rawFrame.split("\n")) {
      if (line.startsWith("event:")) eventName = line.slice(6).trim();
      else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
    }
    if (dataLines.length === 0) return;
    const data = JSON.parse(dataLines.join("\n")) as Record<string, unknown>;
    if (eventName === "chat.status") handlers.onStatus?.({ step: typeof data.step === "number" ? data.step : undefined, message: String(data.message ?? "") });
    else if (eventName === "chat.delta") handlers.onDelta?.(String(data.delta ?? ""));
    else if (eventName === "chat.thought") handlers.onThought?.(String(data.delta ?? ""));
    else if (eventName === "chat.tool") handlers.onTool?.(data as unknown as ChatToolEvent);
    else if (eventName === "chat.run") handlers.onRun?.(data as unknown as { run_id: string; result_id?: string; status?: string });
    else if (eventName === "chat.artifact") handlers.onArtifact?.(data as unknown as ChatArtifact);
    else if (eventName === "chat.section") handlers.onSection?.(data as unknown as { id: string; markdown: string });
    else if (eventName === "chat.done") handlers.onDone?.(data as unknown as { status: string; run_ids?: string[]; result_ids?: string[] });
    else if (eventName === "chat.error") handlers.onError?.(String(data.message ?? "chat error"));
  };
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let idx = buf.indexOf("\n\n");
    while (idx !== -1) {
      const frame = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      if (frame.trim()) dispatch(frame);
      idx = buf.indexOf("\n\n");
    }
  }
  if (buf.trim()) dispatch(buf);
}

/** `GET /v1/documents`: the documents this API's runs can read (a stand-in route; A8 has none). */
export function useDocuments(): UseQueryResult<{ documents: PackageDocument[]; stand_in?: boolean }> {
  return useQuery({
    queryKey: ["documents"],
    queryFn: () => getJson<{ documents: PackageDocument[]; stand_in?: boolean }>("/documents"),
    retry: false,
    staleTime: 60_000,
  });
}

/** One call of a published run route with a caller-built body (ids included, so it can be re-called). */
export async function postRun(path: string, body: Record<string, unknown>) {
  return getJson<Envelope>(path, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

/** Non-blocking start (`POST /v1/runs/start`) returning `run_id` immediately for SSE streaming. */
export async function startRunAsync(path: string, body: Record<string, unknown>): Promise<{ run_id: string; request_id: string }> {
  return getJson<{ run_id: string; request_id: string }>("/runs/start", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ path, body }),
  });
}

/** The run index, polled fast while a request is in flight (its run id is not known until it answers). */
export function useRunIndexWatch(enabled: boolean): UseQueryResult<{ runs: { run_id: string }[] }> {
  return useQuery({
    queryKey: ["run-index"],
    queryFn: () => getJson<{ runs: { run_id: string }[] }>("/runs"),
    retry: false,
    enabled,
    refetchInterval: enabled ? 400 : false,
  });
}
