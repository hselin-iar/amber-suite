/**
 * Reviewer challenges panel: reshaping only (DOC3-reviewer_challenger §P.9).
 *
 * Every value here is read from the reviewer's envelope, the run's other stored results (the
 * reviewed targets) or the run's events, as the server emitted it. Nothing computes a verdict,
 * severity, rate or class: rows are selected by the emitted finding `type`, ordered by the
 * contract's severity enum, and tallied per emitted type for display.
 */
import type {
  CheckRun,
  DisagreementPayload,
  Envelope,
  Evidence,
  Finding,
  GateFiredPayload,
  InconclusivePayload,
  JudgedPayload,
  LlmCallPayload,
  PairwisePayload,
  RunEvent,
  SecondSignal,
  Value,
} from "@/contract";
import type { RunState } from "@/lib/reducer";

export const REVIEWER_ID = "reviewer_challenger";

/**
 * `ReviewFindingType` in `src/amber/core/contract/tasks/reviewer.py` (the generated contract has
 * no TS alias for it); `tests/e2e/test_console_parity.py` fails when the two drift.
 */
export const REVIEW_FINDING_TYPES = [
  "source_mismatch",
  "partial_support",
  "polarity_mismatch",
  "equivalence_unsupported",
  "cross_specialist_inconsistency",
  "unsupported_assumption",
  "scope_creep",
  "pairwise_order_flip",
  "memo_status_mismatch",
  "missing_evidence",
  "review_inconclusive",
  "reviewer_disagreement",
  "no_challenge_raised",
  "spot_check_selected",
  "instruction_text_quoted",
] as const;
export type ReviewFindingType = (typeof REVIEW_FINDING_TYPES)[number];

/** Display words per emitted type. `no_challenge_raised` is never shown as "verified". */
export const TYPE_LABEL: Record<ReviewFindingType, string> = {
  source_mismatch: "Source mismatch",
  partial_support: "Partial support",
  polarity_mismatch: "Polarity mismatch",
  equivalence_unsupported: "Equivalence unsupported",
  cross_specialist_inconsistency: "Cross-specialist inconsistency",
  unsupported_assumption: "Unsupported assumption",
  scope_creep: "Scope creep",
  pairwise_order_flip: "Pairwise order flip",
  memo_status_mismatch: "Memo status mismatch",
  missing_evidence: "Missing evidence",
  review_inconclusive: "Review inconclusive",
  reviewer_disagreement: "Reviewer disagreement",
  no_challenge_raised: "No challenge raised",
  spot_check_selected: "Spot check selected",
  instruction_text_quoted: "Instruction text quoted",
};

/** The contract's `Finding.severity` members, most severe first (display order only). */
export const SEVERITY_ORDER = ["blocking", "review", "info"] as const satisfies readonly Finding["severity"][];
export const severityRank = (s: Finding["severity"]): number => SEVERITY_ORDER.length - SEVERITY_ORDER.indexOf(s);

/** Server marker for a price value withheld from a viewer without `price_view` (core/store/scope.py). */
export const PRICE_REDACTED = "[REDACTED:price]";
/** The run-level health row the reviewer's shell writes into `checks_run` (§P.9). */
export const HEALTH_CHECK_ID = "RV-HEALTH";

type P = Record<string, unknown>;
type ReviewPayload = Partial<JudgedPayload> &
  Partial<Pick<DisagreementPayload, "reviewer_verdict" | "checker_label" | "rule_id">> &
  Partial<Pick<PairwisePayload, "order_verdicts" | "flip" | "question" | "comparison_finding_id">> &
  Partial<Pick<InconclusivePayload, "reason" | "verdicts_seen">>;

export function isReviewType(type: string): type is ReviewFindingType {
  return (REVIEW_FINDING_TYPES as readonly string[]).includes(type);
}

/** The target as the server last returned it (its stored result), or `finding: null` if not read. */
export interface TargetRead {
  findingId: string;
  finding: Finding | null;
  resultId: string | null;
  evidence: Evidence[];
}

export interface OpenItemRef {
  open_item_id: string;
  reason_code: string;
  state: "open" | "answered" | "expired";
}

export interface ChallengeRow {
  finding: Finding;
  type: ReviewFindingType;
  label: string;
  payload: ReviewPayload;
  targets: TargetRead[];
  evidence: Evidence[];
  openItems: OpenItemRef[];
}

/** Every finding the run's stored results carry, by id, with its result and cited evidence. */
export function findingIndex(envelopes: readonly Envelope[]): Map<string, Omit<TargetRead, "findingId">> {
  const out = new Map<string, Omit<TargetRead, "findingId">>();
  for (const env of envelopes) {
    const ev = new Map(env.evidence.map((e) => [e.evidence_id, e]));
    for (const f of env.findings) {
      out.set(f.finding_id, {
        finding: f,
        resultId: env.result_id,
        evidence: f.evidence_ids.map((id) => ev.get(id)).filter((e): e is Evidence => e !== undefined),
      });
    }
  }
  return out;
}

export function challengeRows(envelope: Envelope, runEnvelopes: readonly Envelope[], state: RunState): ChallengeRow[] {
  const index = findingIndex(runEnvelopes.filter((e) => e.result_id !== envelope.result_id));
  const ownEvidence = new Map(envelope.evidence.map((e) => [e.evidence_id, e]));
  const rows: ChallengeRow[] = [];
  for (const f of envelope.findings) {
    if (!isReviewType(f.type)) continue;
    rows.push({
      finding: f,
      type: f.type,
      label: TYPE_LABEL[f.type],
      payload: (f.payload ?? {}) as ReviewPayload,
      targets: (f.target_finding_ids ?? []).map((id) => {
        const read = index.get(id);
        return { findingId: id, finding: read?.finding ?? null, resultId: read?.resultId ?? null, evidence: read?.evidence ?? [] };
      }),
      evidence: f.evidence_ids.map((id) => ownEvidence.get(id)).filter((e): e is Evidence => e !== undefined),
      openItems: envelope.open_items
        .filter((o) => o.finding_ids.includes(f.finding_id))
        .map((o) => ({
          open_item_id: o.open_item_id,
          reason_code: o.reason_code,
          state: state.open_items[o.open_item_id]?.state ?? "open",
        })),
    });
  }
  return rows.sort((a, b) => severityRank(b.finding.severity) - severityRank(a.finding.severity));
}

/** The verdict field the payload carries: `verdict`, or `reviewer_verdict` on a disagreement. */
export function verdictOf(row: ChallengeRow): string | null {
  return row.payload.verdict ?? row.payload.reviewer_verdict ?? null;
}

export interface CoverageSegment {
  type: ReviewFindingType;
  label: string;
  count: number;
}

/** Listed rows tallied per emitted type, in the contract's type order (display only). */
export function coverageSegments(rows: readonly ChallengeRow[]): CoverageSegment[] {
  return REVIEW_FINDING_TYPES.map((type) => ({
    type,
    label: TYPE_LABEL[type],
    count: rows.filter((r) => r.type === type).length,
  })).filter((s) => s.count > 0);
}

export interface Side {
  title: string;
  verdict: string | null;
  detail?: string;
}

export interface DisagreementRow {
  row: ChallengeRow;
  kind: "checker" | "order" | "trials";
  left: Side;
  right: Side;
  gates: GateFiredPayload[];
}

/** §P.9 split pane: reviewer vs checker (RC-7/RC-19), AB vs BA (pairwise flip), trial 1 vs 2. */
export function disagreementRows(rows: readonly ChallengeRow[], events: readonly RunEvent[]): DisagreementRow[] {
  const gates = events.filter((e) => e.kind === "gate.fired").map((e) => e.payload as unknown as GateFiredPayload);
  const gatesFor = (id: string) => gates.filter((g) => g.finding_ids.includes(id));
  const out: DisagreementRow[] = [];
  for (const row of rows) {
    const p = row.payload;
    if (row.type === "reviewer_disagreement") {
      const signal = (p.second_signal ?? null) as SecondSignal | null;
      out.push({
        row,
        kind: "checker",
        left: { title: "Reviewer", verdict: p.reviewer_verdict ?? null, detail: p.rubric_item },
        right: {
          title: "Checker",
          verdict: p.checker_label ?? signal?.label ?? null,
          detail: signal ? `${signal.checker_id} (${signal.family})` : undefined,
        },
        gates: gatesFor(row.finding.finding_id),
      });
    } else if (row.type === "pairwise_order_flip" && p.order_verdicts) {
      out.push({
        row,
        kind: "order",
        left: { title: "Order A then B", verdict: p.order_verdicts.ab },
        right: { title: "Order B then A", verdict: p.order_verdicts.ba },
        gates: gatesFor(row.finding.finding_id),
      });
    } else if (row.type === "review_inconclusive" && p.reason === "trials_disagree") {
      const seen = p.verdicts_seen ?? [];
      out.push({
        row,
        kind: "trials",
        left: { title: "Trial 1", verdict: seen[0] ?? null },
        right: { title: "Trial 2", verdict: seen[1] ?? null },
        gates: gatesFor(row.finding.finding_id),
      });
    }
  }
  return out;
}

export interface ModelRef {
  role: string;
  provider: string;
  model_id: string;
}

function distinctModels(events: readonly RunEvent[], keep: (e: RunEvent) => boolean): ModelRef[] {
  const seen = new Map<string, ModelRef>();
  for (const e of events) {
    if (e.kind !== "llm.call" || !keep(e)) continue;
    const p = e.payload as P;
    const m = { role: String(p.role), provider: String(p.provider), model_id: String(p.model_id) };
    seen.set(`${m.provider}/${m.model_id}/${m.role}`, m);
  }
  return [...seen.values()];
}

/** Models named on the run's `llm.call` events: the reviewer's and every other specialist's. */
export function runModels(events: readonly RunEvent[]): { reviewer: ModelRef[]; producers: ModelRef[] } {
  return {
    reviewer: distinctModels(events, (e) => e.specialist === REVIEWER_ID),
    producers: distinctModels(events, (e) => e.specialist !== null && e.specialist !== REVIEWER_ID),
  };
}

/** The `RV-HEALTH` summary row (location `run`), or null when the server did not write one. */
export function healthRow(envelope: Envelope): CheckRun | null {
  return envelope.checks_run.find((c) => c.check_id === HEALTH_CHECK_ID && c.location === "run") ?? null;
}

/** `cost_estimate` of each reviewer model call, as emitted. */
export function reviewerCallCosts(events: readonly RunEvent[]): { call_id: string; cost_estimate: LlmCallPayload["cost_estimate"] }[] {
  return events
    .filter((e) => e.kind === "llm.call" && e.specialist === REVIEWER_ID)
    .map((e) => {
      const p = e.payload as unknown as LlmCallPayload;
      return { call_id: p.call_id, cost_estimate: p.cost_estimate };
    });
}

/** Events about one target after its review, in seq order (decision and recompute, as emitted). */
export function targetEvents(events: readonly RunEvent[], findingId: string, openItemIds: readonly string[]): RunEvent[] {
  const decisions = new Set(
    events
      .filter((e) => e.kind === "open_item.answered" && openItemIds.includes(String((e.payload as P).open_item_id)))
      .map((e) => String((e.payload as P).decision_id)),
  );
  return events.filter(
    (e) =>
      (e.kind === "finding.recomputed" && (e.payload as P).finding_id === findingId) ||
      (e.kind === "decision.recorded" && decisions.has(String((e.payload as P).decision_id))),
  );
}

export type ShownValue = { kind: "value"; text: string } | { kind: "redacted" } | { kind: "missing" };

/** A value as shown: the server's price marker and `status=missing` are rendered, never guessed. */
export function shownValue(v: Pick<Value, "value" | "status">): ShownValue {
  if (v.value === PRICE_REDACTED) return { kind: "redacted" };
  if (v.status === "missing") return { kind: "missing" };
  return { kind: "value", text: typeof v.value === "string" ? v.value : JSON.stringify(v.value) };
}

export const isRedactedText = (text: string | null | undefined): boolean => text === PRICE_REDACTED;
