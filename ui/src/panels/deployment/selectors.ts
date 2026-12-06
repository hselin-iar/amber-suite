/**
 * "Egress & profile" and Compare view: reshaping only (DOC3-private_deployment §P.9).
 *
 * Every value is read from the deployment envelopes (`check_profile`, `audit_run`,
 * `compare_runs`), `GET /v1/profile` or the run events, as the server emitted it. Nothing here
 * computes a count, rate, delta or status: rows are selected by emitted finding `type`, event
 * `kind` or check id, and ordered by the contract's enums.
 */
import type {
  AllowEntry,
  AnomalyFlagPayload,
  AuditLogGapPayload,
  CanaryDetectedPayload,
  CaptureDiscrepancyPayload,
  CheckRun,
  EgressBlockedPayload,
  Envelope,
  Evidence,
  Finding,
  ManifestUndeclaredCallPayload,
  OpenItem,
  ParityMetricPayload,
  ParityRow,
  ProfileActivePayload,
  RunEvent,
  RuntimePostureCheckPayload,
  SecretPatternDetectedPayload,
  Value,
} from "@/contract";

export const DEPLOYMENT_ID = "private_deployment";

export interface Typed<P> {
  finding: Finding;
  payload: P;
  resultId: string;
}

/** Findings of one emitted type across the given envelopes, with their payload as typed by §P.2.4. */
export function findingsOf<P>(envelopes: readonly Envelope[], type: string): Typed<P>[] {
  return envelopes.flatMap((env) =>
    env.findings
      .filter((f) => f.type === type)
      .map((f) => ({ finding: f, payload: (f.payload ?? {}) as P, resultId: env.result_id })),
  );
}

/** The first envelope that carries a finding of `type` (the check_profile or audit_run result). */
export function envelopeWith(envelopes: readonly Envelope[], type: string): Envelope | null {
  return envelopes.find((e) => e.findings.some((f) => f.type === type)) ?? null;
}

// --- profile -------------------------------------------------------------------------------------

export function profileActive(envelopes: readonly Envelope[]): Typed<ProfileActivePayload> | null {
  return findingsOf<ProfileActivePayload>(envelopes, "profile_active")[0] ?? null;
}

export function allowlistRows(active: ProfileActivePayload | null): AllowEntry[] {
  return active?.allowlist_entries ?? [];
}

export const shortHash = (h: string | null | undefined): string => {
  if (!h) return "not recorded";
  const bare = h.startsWith("sha256:") ? h.slice(7) : h;
  return `${bare.slice(0, 12)}…`;
};

// --- decision stream ------------------------------------------------------------------------------

/** The `egress.decision` fields DOC3 §P.9 names; the core payload (L-9) guarantees only five. */
export interface DecisionRow {
  runId: string;
  eventId: string;
  seq: number;
  ts: string;
  decision: string;
  rule_id: string;
  destination_class: string;
  row_hash: string;
  caller: string | null;
  call_kind: string | null;
  data_class: string | null;
  reason_code: string | null;
  profile_hash: string | null;
}

type P = Record<string, unknown>;
const str = (v: unknown): string | null => (typeof v === "string" ? v : null);

export function decisionRows(events: readonly RunEvent[]): DecisionRow[] {
  return events
    .filter((e) => e.kind === "egress.decision")
    .map((e) => {
      const p = e.payload as P;
      return {
        runId: e.run_id,
        eventId: e.event_id,
        seq: typeof p.seq === "number" ? p.seq : e.seq,
        ts: e.ts,
        decision: String(p.decision),
        rule_id: String(p.rule_id),
        destination_class: String(p.destination_class),
        row_hash: String(p.row_hash),
        caller: str(p.caller),
        call_kind: str(p.call_kind),
        data_class: str(p.data_class),
        reason_code: str(p.reason_code),
        profile_hash: str(p.profile_hash),
      };
    });
}

export interface DecisionFilter {
  caller?: string | null;
  decision?: string | null;
  rule_id?: string | null;
}

export function filterDecisions(rows: readonly DecisionRow[], f: DecisionFilter): DecisionRow[] {
  return rows.filter(
    (r) =>
      (!f.caller || r.caller === f.caller) &&
      (!f.decision || r.decision === f.decision) &&
      (!f.rule_id || r.rule_id === f.rule_id),
  );
}

/** Distinct values of one field as emitted, for a filter's choices (sorted for display). */
export function distinct(rows: readonly DecisionRow[], key: "caller" | "decision" | "rule_id"): string[] {
  return [...new Set(rows.flatMap((r) => (r[key] ? [r[key]] : [])))].sort();
}

/** Deep link to one EgressLog row in the audit view (`seq` and `row_hash`). */
export const auditRowHref = (runId: string, seq: number): string =>
  `/audit?run=${encodeURIComponent(runId)}&seq=${seq}#egress-${encodeURIComponent(runId)}-${seq}`;

// --- denials ----------------------------------------------------------------------------------------

export interface DenialBar {
  caller: string;
  rule_id: string;
  count: number;
  severity: Finding["severity"];
  findingId: string;
}

/** One bar per caller x rule, each the `counts_by_rule` entry an `egress_blocked` finding carries. */
export function denialBars(envelopes: readonly Envelope[]): DenialBar[] {
  return findingsOf<EgressBlockedPayload>(envelopes, "egress_blocked").flatMap((t) =>
    Object.entries(t.payload.counts_by_rule ?? {}).map(([rule_id, count]) => ({
      caller: t.payload.caller,
      rule_id,
      count,
      severity: t.finding.severity,
      findingId: t.finding.finding_id,
    })),
  );
}

export function undeclaredCalls(envelopes: readonly Envelope[]): Typed<ManifestUndeclaredCallPayload>[] {
  return findingsOf<ManifestUndeclaredCallPayload>(envelopes, "manifest_undeclared_call");
}

/** The egress findings the server marked blocking (for the red badge). */
export function blockingEgress(envelopes: readonly Envelope[]): Finding[] {
  return [...findingsOf(envelopes, "egress_blocked"), ...undeclaredCalls(envelopes)]
    .map((t) => t.finding)
    .filter((f) => f.severity === "blocking");
}

// --- posture --------------------------------------------------------------------------------------

export interface PostureRow {
  check_id: string;
  result: string;
  skipped_reason: string | null;
  observed: Record<string, string | number | boolean>;
  fresh_until: string | null;
  severity: Finding["severity"] | null;
  /** `status` of the finding's values as the server set it (`stale` for old host facts). */
  valueStatus: Value["status"] | null;
  /** The latest `deployment.posture_checked` event for this check, when it came after the result. */
  liveSeq: number | null;
}

/** One row per RT check: the `runtime_posture_check` finding, overlaid by the latest live event. */
export function postureRows(envelopes: readonly Envelope[], events: readonly RunEvent[]): PostureRow[] {
  const rows = new Map<string, PostureRow>();
  for (const t of findingsOf<RuntimePostureCheckPayload>(envelopes, "runtime_posture_check")) {
    const stale = (t.finding.values ?? []).find((v) => v.status !== "ok");
    rows.set(t.payload.check_id, {
      check_id: t.payload.check_id,
      result: t.payload.result,
      skipped_reason: t.payload.skipped_reason ?? null,
      observed: t.payload.observed ?? {},
      fresh_until: t.payload.fresh_until ?? null,
      severity: t.finding.severity,
      valueStatus: stale?.status ?? (t.finding.values?.[0]?.status ?? null),
      liveSeq: null,
    });
  }
  for (const e of events) {
    if (e.kind !== "deployment.posture_checked") continue;
    const p = e.payload as P;
    const id = String(p.check_id);
    const prev = rows.get(id);
    rows.set(id, {
      check_id: id,
      result: String(p.result),
      skipped_reason: prev?.skipped_reason ?? null,
      observed: prev?.observed ?? {},
      fresh_until: prev?.fresh_until ?? null,
      severity: prev?.severity ?? null,
      valueStatus: prev?.valueStatus ?? null,
      liveSeq: e.seq,
    });
  }
  return [...rows.values()].sort((a, b) => a.check_id.localeCompare(b.check_id));
}

// --- hash chain -----------------------------------------------------------------------------------

export interface ChainView {
  /** The audit's PD-5 check row (the chain check), as written. */
  chainCheck: CheckRun | null;
  gaps: AuditLogGapPayload[];
  /** `log_rows` / `log_hash_chain_ok` values when a finding carries them. */
  logRows: Value["value"] | null;
  chainOk: Value["value"] | null;
  /** `deployment.audit_completed` {rows, chain_ok} of the audit's run, when its events were read. */
  completed: { rows: unknown; chain_ok: unknown; blocking_count: unknown } | null;
}

export function chainView(audit: Envelope | null, events: readonly RunEvent[]): ChainView {
  const values = (audit?.findings ?? []).flatMap((f) => f.values ?? []);
  const done = audit
    ? events.filter((e) => e.kind === "deployment.audit_completed" && e.run_id === audit.run.run_id).at(-1)
    : undefined;
  const p = (done?.payload ?? null) as P | null;
  return {
    chainCheck: audit?.checks_run.find((c) => c.check_id === "PD-5") ?? null,
    gaps: audit ? findingsOf<AuditLogGapPayload>([audit], "audit_log_gap").map((t) => t.payload) : [],
    logRows: values.find((v) => v.field === "log_rows")?.value ?? null,
    chainOk: values.find((v) => v.field === "log_hash_chain_ok")?.value ?? null,
    completed: p ? { rows: p.rows, chain_ok: p.chain_ok, blocking_count: p.blocking_count } : null,
  };
}

// --- proof ----------------------------------------------------------------------------------------

export interface ProofView {
  discrepancies: Typed<CaptureDiscrepancyPayload>[];
  captureEvidence: Evidence[];
  captureCheck: CheckRun | null;
}

export function proofView(audit: Envelope | null): ProofView {
  return {
    discrepancies: audit ? findingsOf<CaptureDiscrepancyPayload>([audit], "capture_discrepancy") : [],
    captureEvidence: (audit?.evidence ?? []).filter((e) => e.tier === "host_capture"),
    captureCheck: audit?.checks_run.find((c) => c.check_id === "RT-10") ?? null,
  };
}

// --- security events ------------------------------------------------------------------------------

export const SECURITY_TYPES = ["canary_detected", "secret_pattern_detected", "anomaly_flag"] as const;
export type SecurityType = (typeof SECURITY_TYPES)[number];
export type SecurityPayload = CanaryDetectedPayload | SecretPatternDetectedPayload | AnomalyFlagPayload;

export function securityRows(envelopes: readonly Envelope[]): (Typed<SecurityPayload> & { type: SecurityType })[] {
  return SECURITY_TYPES.flatMap((type) => findingsOf<SecurityPayload>(envelopes, type).map((t) => ({ ...t, type })));
}

export function policyItems(envelopes: readonly Envelope[]): OpenItem[] {
  return envelopes.flatMap((e) => e.open_items.filter((o) => o.reason_code === "POLICY_DECISION_NEEDED"));
}

// --- compare ----------------------------------------------------------------------------------------

const FLAG_ORDER: Record<ParityRow["flag"], number> = { blocking: 0, review: 1, none: 2 };

export interface ParityLine {
  row: ParityRow;
  findingId: string;
  gapKind: string | null;
  pd20Fired: boolean | null;
}

/** Parity rows as the `parity_metric` findings carry them, flagged rows first (display order). */
export function parityLines(envelope: Envelope | null): ParityLine[] {
  if (!envelope) return [];
  const gaps = findingsOf<ParityMetricPayload & { gap_kind?: string; pd20_fired?: boolean }>([envelope], "parity_gap");
  const metrics = findingsOf<ParityMetricPayload>([envelope], "parity_metric");
  const lines = metrics.map((t): ParityLine => {
    const gap = gaps.find((g) => sameRow(g.payload.row, t.payload.row));
    return { row: t.payload.row, findingId: t.finding.finding_id, gapKind: gap?.payload.gap_kind ?? null, pd20Fired: gap?.payload.pd20_fired ?? null };
  });
  // Array.prototype.sort is stable, so rows of the same flag keep the server's order
  return lines.sort((a, b) => FLAG_ORDER[a.row.flag] - FLAG_ORDER[b.row.flag]);
}

const sameRow = (a: ParityRow, b: ParityRow) =>
  a.specialist === b.specialist && a.field_type === b.field_type && a.metric === b.metric && a.scope === b.scope && a.cold === b.cold;

/** `parity_gap` findings the server marked `pd20_fired`, with the open items that cite them. */
export function pd20Gaps(envelope: Envelope | null): { gaps: Typed<{ row: ParityRow; pd20_fired?: boolean }>[]; items: OpenItem[] } {
  if (!envelope) return { gaps: [], items: [] };
  const gaps = findingsOf<{ row: ParityRow; pd20_fired?: boolean }>([envelope], "parity_gap").filter((g) => g.payload.pd20_fired === true);
  const ids = new Set(gaps.map((g) => g.finding.finding_id));
  return { gaps, items: envelope.open_items.filter((o) => o.finding_ids.some((id) => ids.has(id))) };
}

export const AGREEMENT_CELLS = ["both_right", "baseline_only", "candidate_only", "both_wrong"] as const;

export function agreementRows(lines: readonly ParityLine[]): ParityRow[] {
  return lines.map((l) => l.row).filter((r) => r.metric === "agreement_2x2" && r.counts);
}

export interface LatencyRow {
  specialist: string;
  scope: string;
  cold: boolean | null;
  p50: ParityRow | null;
  p95: ParityRow | null;
}

/** Latency rows grouped per specialist x scope x cold, p50 beside p95 (cold and warm kept apart). */
export function latencyRows(lines: readonly ParityLine[]): LatencyRow[] {
  const out = new Map<string, LatencyRow>();
  for (const { row } of lines) {
    if (row.metric !== "latency_p50_ms" && row.metric !== "latency_p95_ms") continue;
    const scope = row.scope ?? "not recorded";
    const key = `${row.specialist}|${scope}|${String(row.cold ?? null)}`;
    const cur = out.get(key) ?? { specialist: row.specialist, scope, cold: row.cold ?? null, p50: null, p95: null };
    if (row.metric === "latency_p50_ms") cur.p50 = row;
    else cur.p95 = row;
    out.set(key, cur);
  }
  return [...out.values()];
}

/** A Decimal-as-string or number field as a number for layout only (axis placement), else null. */
export function asNumber(v: number | string | null | undefined): number | null {
  if (v === null || v === undefined) return null;
  const n = typeof v === "number" ? v : Number(v);
  return Number.isFinite(n) ? n : null;
}

/** An enum value as words (`not_private_profile` -> "not private profile"); null -> "not recorded". */
export function words(value: string | null | undefined): string {
  return value ? value.replaceAll("_", " ") : "not recorded";
}

export const shown = (v: unknown): string =>
  v === null || v === undefined ? "not recorded" : typeof v === "object" ? JSON.stringify(v) : String(v);
