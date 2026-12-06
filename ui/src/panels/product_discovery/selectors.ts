/** Pure selectors for the Product Discovery panel (DOC3-PD §P.9). Computes zero domain values. */
import type { Envelope, RunEvent } from "@/contract";
import type { MatrixCell } from "@/components/ComplianceMatrix";

export interface PdRequirementRow {
  id: string;
  label: string;
  source: string;
  mustMatch: boolean;
}

export interface PdCandidateCardView {
  productId: string;
  makerEntityText: string;
  model: string;
  variant: string | null;
  identityStatus: string;
  checkStatus: string;
  companyId: string | null;
  complianceResultId: string | null;
  sortKeyPrinted: string;
  listedAs: string | null;
  requiredEvidenced: number | null;
  requiredTotal: number | null;
  unknownCount: number | null;
  conflictCount: number | null;
  rankPosition: number;
}

export interface PdClauseView {
  findingId: string;
  outcome: string;
  phase: string | null;
  statement: string;
  href: string | null;
}

export interface PdVerificationEventRow {
  candidateRef: string;
  modelText: string;
  identityStatus: string;
  receiptId: string | null;
  released: boolean;
  gates: string[];
  termsDecision: string | null;
}

export interface PdFunnelStage {
  label: string;
  count: number;
  rejected: boolean;
}

export interface PdLookupRow {
  productId: string;
  sourceId: string;
  requirementId: string;
  ruleId: string;
  what: string;
}

export interface PdPanelModel {
  clauses: PdClauseView[];
  requirements: PdRequirementRow[];
  candidates: PdCandidateCardView[];
  cells: Record<string, Record<string, MatrixCell | undefined> | undefined>;
  verifications: PdVerificationEventRow[];
  funnel: PdFunnelStage[];
  lookups: PdLookupRow[];
  staleFindingIds: string[];
  recomputedFindingIds: string[];
}

function asObj(val: unknown): Record<string, unknown> {
  return val !== null && typeof val === "object" ? (val as Record<string, unknown>) : {};
}

function asStr(val: unknown): string | null {
  return typeof val === "string" && val.length > 0 ? val : null;
}

function asNum(val: unknown): number | null {
  return typeof val === "number" && Number.isFinite(val) ? val : null;
}

function chipTone(status: string): string {
  switch (status) {
    case "MET_BY_EVIDENCE":
      return "complete";
    case "NOT_MET":
      return "blocked";
    case "NEAR_MISS":
    case "CLAIMED_ONLY":
      return "review";
    case "CONFLICT_VALUE":
    case "CONFLICT_CONDITION":
      return "error";
    default:
      return "abstained";
  }
}

export function selectProductDiscoveryModel(
  envelope: Envelope,
  events: RunEvent[],
  evidenceHref: (evidenceId: string, findingId?: string) => string | null,
): PdPanelModel {
  const completenessByPid = new Map<string, Record<string, unknown>>();
  for (const f of envelope.findings) {
    if (f.type === "product_discovery.candidate_completeness") {
      const p = asObj(f.payload);
      const pid = asStr(p.product_id);
      if (pid) completenessByPid.set(pid, p);
    }
  }

  const clauses: PdClauseView[] = [];
  const requirements: PdRequirementRow[] = [];
  const candidates: PdCandidateCardView[] = [];
  const cells: Record<string, Record<string, MatrixCell | undefined> | undefined> = {};
  const lookups: PdLookupRow[] = [];

  for (const f of envelope.findings) {
    const p = asObj(f.payload);
    const eid = f.evidence_ids[0];
    const href = eid ? evidenceHref(eid, f.finding_id) : null;

    if (f.type === "product_discovery.substitution_clause") {
      clauses.push({
        findingId: f.finding_id,
        outcome: asStr(p.outcome) ?? "SILENT",
        phase: asStr(p.phase),
        statement: f.statement,
        href,
      });
    } else if (f.type === "product_discovery.requirement_extracted") {
      const rid = asStr(p.requirement_id) ?? f.finding_id;
      const source = asStr(p.source) ?? "SPEC";
      const param = asStr(p.parameter) ?? rid;
      const op = asStr(p.operator) ?? "";
      const val = p.value !== undefined && p.value !== null ? String(p.value) : "";
      const unit = asStr(p.unit) ?? "";
      requirements.push({
        id: rid,
        label: `[${source}] ${param} ${op} ${val} ${unit}`.trim(),
        source,
        mustMatch: Boolean(p.must_match ?? false),
      });
    } else if (f.type === "product_discovery.candidate_product") {
      const pid = asStr(p.product_id) ?? f.finding_id;
      const comp = completenessByPid.get(pid) ?? {};
      const sortRaw = comp.sort_key;
      const sortKeyPrinted = Array.isArray(sortRaw) ? sortRaw.map(String).join(" · ") : "-";
      candidates.push({
        productId: pid,
        makerEntityText: asStr(p.maker_entity_text) ?? "Synthetic Maker",
        model: asStr(p.model) ?? "-",
        variant: asStr(p.variant),
        identityStatus: asStr(p.identity_status) ?? "POSSIBLE_MATCH",
        checkStatus: asStr(p.check_status) ?? "DISCOVERED_UNCHECKED",
        companyId: asStr(p.company_id),
        complianceResultId: asStr(p.compliance_result_id),
        sortKeyPrinted,
        listedAs: asStr(comp.listed_as),
        requiredEvidenced: asNum(comp.required_evidenced),
        requiredTotal: asNum(comp.required_total),
        unknownCount: asNum(comp.unknown_count),
        conflictCount: asNum(comp.conflict_count),
        rankPosition: asNum(comp.rank_position) ?? candidates.length + 1,
      });
    } else if (f.type === "product_discovery.matrix_cell") {
      const rid = asStr(p.requirement_id) ?? "";
      const pid = asStr(p.product_id) ?? "";
      const rawStatus = asStr(p.status) ?? "UNKNOWN";
      const offered = p.offered_value !== undefined && p.offered_value !== null ? String(p.offered_value) : "";
      const rowMap = (cells[rid] ??= {});
      rowMap[pid] = {
        status: chipTone(rawStatus),
        label: offered ? `${rawStatus}: ${offered}` : rawStatus,
        href,
      };
    } else if (f.type === "product_discovery.human_lookup_required") {
      lookups.push({
        productId: asStr(p.product_id) ?? "-",
        sourceId: asStr(p.source_id) ?? "-",
        requirementId: asStr(p.requirement_id) ?? "-",
        ruleId: asStr(p.rule_id) ?? "-",
        what: f.statement,
      });
    }
  }

  candidates.sort((a, b) => a.rankPosition - b.rankPosition);

  const verifications: PdVerificationEventRow[] = [];
  const staleFindingIds: string[] = [];
  const recomputedFindingIds: string[] = [];
  let queries = 0;
  let hits = 0;
  let fetched = 0;

  for (const ev of events) {
    if (ev.kind === "tool.call" || ev.kind === "tool.finished") {
      const toolName = asStr(ev.payload.tool_name) ?? asStr(ev.payload.tool);
      if (toolName === "search_snapshot" || toolName === "search_web") {
        queries += 1;
        hits += asNum(ev.payload.result_count) ?? 0;
      } else if (toolName === "fetch_page") {
        fetched += 1;
      }
    } else if (ev.kind === "domain.product_discovery.candidate_verification") {
      const rawGates = ev.payload.gates;
      verifications.push({
        candidateRef: asStr(ev.payload.candidate_ref) ?? "-",
        modelText: asStr(ev.payload.model_text) ?? "-",
        identityStatus: asStr(ev.payload.identity_status) ?? "POSSIBLE_MATCH",
        receiptId: asStr(ev.payload.fetch_receipt_id),
        released: Boolean(ev.payload.released),
        gates: Array.isArray(rawGates) ? rawGates.map(String) : [],
        termsDecision: asStr(ev.payload.terms_decision),
      });
    } else if (ev.kind === "finding.stale") {
      const fid = asStr(ev.payload.finding_id);
      if (fid) staleFindingIds.push(fid);
    } else if (ev.kind === "finding.recomputed") {
      const fid = asStr(ev.payload.finding_id);
      if (fid) recomputedFindingIds.push(fid);
    }
  }

  const verifiedCount = verifications.filter((v) => v.receiptId !== null).length;
  const releasedCount = verifications.filter((v) => v.released).length;
  const funnel: PdFunnelStage[] = [
    { label: "Queries", count: queries, rejected: false },
    { label: "Hits", count: hits, rejected: false },
    { label: "Fetched", count: fetched, rejected: false },
    { label: "Proposed", count: verifications.length, rejected: false },
    { label: "Verified", count: verifiedCount, rejected: false },
    { label: "Released", count: releasedCount || candidates.length, rejected: false },
  ];

  return {
    clauses,
    requirements,
    candidates,
    cells,
    verifications,
    funnel,
    lookups,
    staleFindingIds,
    recomputedFindingIds,
  };
}
