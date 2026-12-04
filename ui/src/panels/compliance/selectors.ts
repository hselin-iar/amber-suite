import type {
  Envelope,
  Evidence,
  Finding,
  GateFiredPayload,
  OpenItem,
  RequirementConflictPayload,
  RequirementRecordPayload,
  RunEvent,
  SubmittalSummaryPayload,
  VerdictPayload,
} from "@/contract";
import type { RunState } from "@/lib/reducer";

export interface RequirementRowModel {
  requirementId: string;
  section: string;
  article: string;
  parameter: string;
  safetyClass: boolean;
  mustCheck: boolean;
  status: RequirementRecordPayload["status"];
  addendumRef: string | null;
  precedenceRule: string | null;
  operator: RequirementRecordPayload["operator"];
  unit: string | null;
  value: RequirementRecordPayload["value"];
  evidenceIds: string[];
  findingId: string;
}

export interface OfferedColumnModel {
  id: string;
  label: string;
  offeredItemId: string | null;
  productId: string | null;
  origin: VerdictPayload["origin"] | null;
  submittalId: string | null;
}

export type LiveCellPhase = "checking" | "final";

export interface VerdictCellModel {
  pairKey: string;
  findingId: string;
  requirementId: string;
  offeredKey: string;
  verdict: VerdictPayload["verdict"];
  margin: VerdictPayload["margin"] | null;
  requiredUnit: string | null;
  offeredValue: VerdictPayload["offered_value"] | null;
  offeredUnit: string | null;
  offeredQualifier: VerdictPayload["offered_qualifier"] | null;
  requiredValue: VerdictPayload["required_value"];
  requiredCondition: VerdictPayload["required_condition"];
  offeredCondition: VerdictPayload["offered_condition"] | null;
  valueUnverified: boolean;
  evidenceRank: number | null;
  computationId: string;
  reason: string;
  precedenceRule: string | null;
  declaredRef: string | null;
  severity: Finding["severity"];
  freshness: NonNullable<Finding["freshness"]>;
  disputeState: NonNullable<Finding["dispute_state"]>;
  confidenceBand: Finding["confidence"]["band"];
  livePhase: LiveCellPhase;
  staleCount: number;
  recomputedCount: number;
  earlyCutoff: boolean;
  requirementEvidence: Evidence[];
  offeredEvidence: Evidence[];
  allEvidence: Evidence[];
  matrixStatus: string;
  chipLabel: string;
}

export interface GateRibbonItem {
  seq: number;
  ruleId: string;
  effect: string;
  findingIds: string[];
  requirementId: string | null;
  createdAt: string;
}

export interface AddendumDiffItem {
  id: string;
  kind: "modify" | "delete" | "add" | "superseded" | "revision";
  addendumRef: string | null;
  requirementId: string | null;
  parameter: string | null;
  summary: string;
}

export interface CoverageModel {
  checkStatus: string | null;
  detail: string | null;
  visitedCount: number | null;
  skippedReasons: string[];
  uncheckedItems: OpenItem[];
  requirementsChecked: number | null;
  requirementsUnchecked: number | null;
}

export interface ComplianceSummaryModel {
  byVerdict: Record<string, number>;
  openBlocking: number;
  openReview: number;
  submittalId: string | null;
  submittalRevision: string | null;
  reviewDueDate: string | null;
  longLead: boolean;
}

export interface CompliancePanelModel {
  requirements: RequirementRowModel[];
  columns: OfferedColumnModel[];
  cellsByReqAndCol: Record<string, Record<string, VerdictCellModel>>;
  cellByPairKey: Record<string, VerdictCellModel>;
  summary: ComplianceSummaryModel;
  coverage: CoverageModel;
  gates: GateRibbonItem[];
  addendaDiffs: AddendumDiffItem[];
  conflicts: Array<{ findingId: string; parameter: string; precedenceRule: string | null; safetyClass: boolean; statement: string }>;
  checkingRequirementIds: string[];
}

const VERDICT_LABEL: Record<VerdictPayload["verdict"], string> = {
  compliant: "compliant",
  deviation_declared: "declared dev.",
  deviation_undisclosed: "undisclosed dev.",
  missing_evidence: "missing evidence",
  conflicting_evidence: "conflicting",
  cannot_assess: "cannot assess",
};

const VERDICT_MATRIX_STATUS: Record<VerdictPayload["verdict"], string> = {
  compliant: "complete",
  deviation_declared: "review",
  deviation_undisclosed: "blocking",
  missing_evidence: "partial",
  conflicting_evidence: "blocking",
  cannot_assess: "abstained",
};

function asObj(v: unknown): Record<string, unknown> {
  return v !== null && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : {};
}

export function formatMargin(margin: VerdictPayload["margin"] | null, unit: string | null): string {
  if (margin === null || margin === undefined || margin === "") return "";
  return unit ? `${String(margin)} ${unit}` : String(margin);
}

/**
 * Pure selector transforming stored compliance findings, evidence, and events into UI models.
 * Computes no verdicts, margins, or severities — reads only recorded values.
 */
export function selectCompliancePanel(
  envelope: Envelope,
  events: RunEvent[],
  state: RunState,
): CompliancePanelModel {
  const evidenceById = new Map<string, Evidence>(envelope.evidence.map((e) => [e.evidence_id, e]));
  const staleSet = new Set(state.stale);

  // Track live checking / stale / recomputed history from SSE events
  const checkingReqIds = new Set<string>();
  const staleCounts = new Map<string, number>();
  const recomputedCounts = new Map<string, number>();
  const earlyCutoffIds = new Set<string>();
  const latestLifecycle = new Map<string, "stale" | "recomputed">();
  const gates: GateRibbonItem[] = [];
  const addendaDiffs: AddendumDiffItem[] = [];

  for (const ev of events) {
    const p = asObj(ev.payload);
    if (ev.kind === "verifier.result") {
      const reqId = typeof p.requirement_id === "string" ? p.requirement_id : null;
      if (reqId) checkingReqIds.add(reqId);
    } else if (ev.kind === "gate.fired") {
      const gp = p as unknown as GateFiredPayload;
      if (gp.requirement_id) checkingReqIds.delete(gp.requirement_id);
      gates.push({
        seq: ev.seq,
        ruleId: gp.rule_id ?? "UNKNOWN",
        effect: gp.effect ?? "",
        findingIds: Array.isArray(gp.finding_ids) ? gp.finding_ids : [],
        requirementId: gp.requirement_id ?? null,
        createdAt: ev.ts,
      });
    } else if (ev.kind === "finding.stale") {
      const fid = typeof p.finding_id === "string" ? p.finding_id : "";
      if (fid) {
        if (p.freshness_to === "fresh") {
          latestLifecycle.set(fid, "recomputed");
        } else {
          staleCounts.set(fid, (staleCounts.get(fid) ?? 0) + 1);
          latestLifecycle.set(fid, "stale");
        }
      }
    } else if (ev.kind === "finding.recomputed") {
      const fid = typeof p.finding_id === "string" ? p.finding_id : "";
      if (fid) {
        recomputedCounts.set(fid, (recomputedCounts.get(fid) ?? 0) + 1);
        latestLifecycle.set(fid, "recomputed");
        if (p.early_cutoff === true) earlyCutoffIds.add(fid);
      }
    } else if (ev.kind === "revision.diffed") {
      const summary =
        typeof p.summary === "string"
          ? p.summary
          : typeof p.cause === "string"
            ? String(p.cause)
            : "Revision diff recorded";
      addendaDiffs.push({
        id: `rev-${ev.seq}`,
        kind: "revision",
        addendumRef: typeof p.addendum_ref === "string" ? p.addendum_ref : null,
        requirementId: typeof p.requirement_id === "string" ? p.requirement_id : null,
        parameter: null,
        summary,
      });
    } else if (ev.kind === "tool.call" && String(p.tool ?? "").includes("apply_addendum_op")) {
      const summaryText = typeof p.result_summary === "string" ? p.result_summary : "Addendum op applied";
      const opKind = summaryText.toLowerCase().includes("delete")
        ? "delete"
        : summaryText.toLowerCase().includes("add")
          ? "add"
          : "modify";
      addendaDiffs.push({
        id: `tool-${ev.seq}`,
        kind: opKind,
        addendumRef: typeof p.addendum_ref === "string" ? p.addendum_ref : null,
        requirementId: typeof p.requirement_id === "string" ? p.requirement_id : null,
        parameter: null,
        summary: summaryText,
      });
    }
  }

  gates.sort((a, b) => b.seq - a.seq);

  const reqs: RequirementRowModel[] = [];
  const colMap = new Map<string, OfferedColumnModel>();
  const cellsByReqAndCol: Record<string, Record<string, VerdictCellModel>> = {};
  const cellByPairKey: Record<string, VerdictCellModel> = {};
  const conflicts: CompliancePanelModel["conflicts"] = [];
  let summaryPayload: SubmittalSummaryPayload | null = null;

  for (const f of envelope.findings) {
    const payload = asObj(f.payload);
    if (f.type === "requirement_record") {
      const rr = payload as unknown as RequirementRecordPayload;
      if (!rr.requirement_id) continue;
      const row: RequirementRowModel = {
        requirementId: rr.requirement_id,
        section: rr.section ?? "",
        article: rr.article ?? "General",
        parameter: rr.parameter ?? rr.requirement_id,
        safetyClass: Boolean(rr.safety_class),
        mustCheck: Boolean(rr.must_check),
        status: rr.status ?? "active",
        addendumRef: rr.addendum_ref ?? null,
        precedenceRule: rr.precedence_rule ?? null,
        operator: rr.operator,
        unit: rr.unit ?? null,
        value: rr.value ?? null,
        evidenceIds: f.evidence_ids,
        findingId: f.finding_id,
      };
      reqs.push(row);

      if (rr.addendum_ref || rr.status === "superseded_by_addendum" || rr.status === "deleted_by_addendum") {
        addendaDiffs.push({
          id: `req-${f.finding_id}`,
          kind:
            rr.status === "deleted_by_addendum"
              ? "delete"
              : rr.status === "superseded_by_addendum"
                ? "superseded"
                : "modify",
          addendumRef: rr.addendum_ref ?? null,
          requirementId: rr.requirement_id,
          parameter: rr.parameter ?? null,
          summary: `${rr.requirement_id} (${rr.parameter}): ${rr.status}${rr.addendum_ref ? ` via ${rr.addendum_ref}` : ""}`,
        });
      }
    } else if (f.type.startsWith("verdict_")) {
      const vp = payload as unknown as VerdictPayload;
      if (!vp.requirement_id || !vp.offered_key) continue;

      if (!colMap.has(vp.offered_key)) {
        colMap.set(vp.offered_key, {
          id: vp.offered_key,
          label: vp.product_id ?? vp.offered_item_id ?? vp.offered_key,
          offeredItemId: vp.offered_item_id ?? null,
          productId: vp.product_id ?? null,
          origin: vp.origin ?? null,
          submittalId: vp.submittal_id ?? null,
        });
      }

      const allEv = f.evidence_ids
        .map((id) => evidenceById.get(id))
        .filter((x): x is Evidence => x !== undefined);
      const requirementEvidence = allEv.filter((e) => e.side === "requirement" || e.side === "baseline");
      const offeredEvidence = allEv.filter((e) => e.side !== "requirement" && e.side !== "baseline");

      const life = latestLifecycle.get(f.finding_id);
      const isStale = staleSet.has(f.finding_id) || life === "stale" || (f.freshness === "stale" && life !== "recomputed");
      const freshness: VerdictCellModel["freshness"] = isStale ? "stale" : "fresh";
      const marginText = formatMargin(vp.margin ?? null, vp.required_unit ?? null);
      const baseLabel = VERDICT_LABEL[vp.verdict] ?? vp.verdict;
      const chipLabel = marginText ? `${baseLabel} (${marginText})` : baseLabel;
      const matrixStatus = isStale
        ? "stale"
        : checkingReqIds.has(vp.requirement_id) && f.freshness !== "fresh"
          ? "running"
          : (VERDICT_MATRIX_STATUS[vp.verdict] ?? "quiet");

      const cell: VerdictCellModel = {
        pairKey: vp.pair_key || `${vp.requirement_id}::${vp.offered_key}`,
        findingId: f.finding_id,
        requirementId: vp.requirement_id,
        offeredKey: vp.offered_key,
        verdict: vp.verdict,
        margin: vp.margin ?? null,
        requiredUnit: vp.required_unit ?? null,
        offeredValue: vp.offered_value ?? null,
        offeredUnit: vp.offered_unit ?? null,
        offeredQualifier: vp.offered_qualifier ?? null,
        requiredValue: vp.required_value ?? null,
        requiredCondition: vp.required_condition,
        offeredCondition: vp.offered_condition ?? null,
        valueUnverified: Boolean(vp.value_unverified),
        evidenceRank: vp.evidence_rank ?? null,
        computationId: vp.computation_id,
        reason: vp.reason ?? f.statement,
        precedenceRule: vp.precedence_rule ?? null,
        declaredRef: vp.declared_ref ?? null,
        severity: f.severity,
        freshness,
        disputeState: f.dispute_state ?? "none",
        confidenceBand: f.confidence.band,
        livePhase: checkingReqIds.has(vp.requirement_id) ? "checking" : "final",
        staleCount: staleCounts.get(f.finding_id) ?? 0,
        recomputedCount: recomputedCounts.get(f.finding_id) ?? 0,
        earlyCutoff: earlyCutoffIds.has(f.finding_id),
        requirementEvidence,
        offeredEvidence,
        allEvidence: allEv,
        matrixStatus,
        chipLabel,
      };

      const rowCells = cellsByReqAndCol[vp.requirement_id] ?? {};
      rowCells[vp.offered_key] = cell;
      cellsByReqAndCol[vp.requirement_id] = rowCells;
      cellByPairKey[cell.pairKey] = cell;

      checkingReqIds.delete(vp.requirement_id);
    } else if (f.type === "submittal_summary") {
      summaryPayload = payload as unknown as SubmittalSummaryPayload;
    } else if (f.type === "requirement_conflict") {
      const rc = payload as unknown as RequirementConflictPayload;
      conflicts.push({
        findingId: f.finding_id,
        parameter: rc.parameter ?? "",
        precedenceRule: rc.precedence_rule ?? null,
        safetyClass: Boolean(rc.safety_class),
        statement: f.statement,
      });
    }
  }

  // Ensure every verdict requirementId appears in rows even if requirement_record finding wasn't emitted separately
  const knownReqIds = new Set(reqs.map((r) => r.requirementId));
  for (const reqId of Object.keys(cellsByReqAndCol)) {
    if (!knownReqIds.has(reqId)) {
      const firstCell = Object.values(cellsByReqAndCol[reqId]!)[0];
      if (firstCell) {
        reqs.push({
          requirementId: reqId,
          section: "",
          article: "Unassigned",
          parameter: firstCell.requiredValue !== null ? `${reqId}` : reqId,
          safetyClass: false,
          mustCheck: true,
          status: "active",
          addendumRef: null,
          precedenceRule: firstCell.precedenceRule,
          operator: "eq",
          unit: firstCell.requiredUnit,
          value: firstCell.requiredValue,
          evidenceIds: [],
          findingId: firstCell.findingId,
        });
      }
    }
  }

  // Pin safety_class requirements first, then group by article and requirementId
  reqs.sort((a, b) => {
    if (a.safetyClass !== b.safetyClass) return a.safetyClass ? -1 : 1;
    const art = a.article.localeCompare(b.article);
    if (art !== 0) return art;
    return a.requirementId.localeCompare(b.requirementId);
  });

  // Derive fallback summary counts purely by reading the stored by_verdict dict if present
  const summary: ComplianceSummaryModel = {
    byVerdict: summaryPayload?.by_verdict ?? {},
    openBlocking: summaryPayload?.open_blocking ?? 0,
    openReview: summaryPayload?.open_review ?? 0,
    submittalId: summaryPayload?.submittal_id ?? null,
    submittalRevision: summaryPayload?.submittal_revision ?? null,
    reviewDueDate: summaryPayload?.review_due_date ?? null,
    longLead: Boolean(summaryPayload?.long_lead),
  };

  const covCheck = envelope.checks_run.find((c) => c.check_id === "SC-J1-COVERAGE") ?? null;
  const skippedReasons: string[] = [];
  if (covCheck?.message) {
    for (const part of covCheck.message.split(";")) {
      const trimmed = part.trim();
      if (trimmed.toLowerCase().includes("skip")) skippedReasons.push(trimmed);
    }
  }

  const coverage: CoverageModel = {
    checkStatus: covCheck?.result ?? null,
    detail: covCheck?.message ?? null,
    visitedCount: summaryPayload ? summaryPayload.requirements_checked : null,
    skippedReasons,
    uncheckedItems: envelope.open_items.filter((o) => o.reason_code === "REQUIREMENT_UNCHECKED"),
    requirementsChecked: summaryPayload?.requirements_checked ?? null,
    requirementsUnchecked: summaryPayload?.requirements_unchecked ?? null,
  };

  return {
    requirements: reqs,
    columns: [...colMap.values()],
    cellsByReqAndCol,
    cellByPairKey,
    summary,
    coverage,
    gates,
    addendaDiffs,
    conflicts,
    checkingRequirementIds: [...checkingReqIds],
  };
}
