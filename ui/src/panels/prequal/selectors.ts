/** Pure selectors for the Pre-Qualification panel (DOC3-PQ §P.9). Computes zero domain values. */
import type { Envelope, RunEvent } from "@/contract";

export const TEMPLATE_GROUP: Record<string, string> = {
  licence_active_class: "Licence",
  insurance_limit: "Insurance",
  insurance_dates: "Insurance",
  additional_insured: "Insurance",
  wc_active: "WC",
  bonding_single: "Bonding",
  bonding_aggregate: "Bonding",
  emr_band: "EMR",
  emr_years_present: "EMR",
  trir_vs_benchmark: "Safety",
  dart_vs_benchmark: "Safety",
  safety_trend: "Safety",
  osha_citations: "Enforcement",
  fin_ratio: "Financial",
  fin_statement_type_age: "Financial",
  exclusion_screen: "Enforcement",
  disciplinary_screen: "Enforcement",
  litigation_disclosure: "Experience",
  experience_similar: "Experience",
  references: "Experience",
};

export interface PqCriterionRow {
  findingId: string;
  companyId: string;
  criterionId: string;
  pqcId: string;
  group: string;
  status: string;
  hard: boolean;
  infoOnly: boolean;
  expiresOn: string | null;
  href: string | null;
}

export interface PqVendorScreenView {
  companyId: string;
  screenResult: string;
  restricted: boolean;
  validUntil: string | null;
  missingItems: string[];
  countsSummary: string;
}

export interface PqExpiryItem {
  findingId: string;
  companyId: string;
  criterionId: string;
  expiresOn: string;
  milestoneLabel: string | null;
  milestoneDate: string | null;
  beforeMilestone: boolean;
  href: string | null;
}

export interface PqStatedRecomputedRow {
  findingId: string;
  metric: string;
  statedValue: string;
  recomputedValue: string;
  tolerance: string | null;
  benchmarkValue: string | null;
  href: string | null;
}

export interface PqRegistryRow {
  findingId: string;
  kind: "exclusion_hit" | "possible_match" | "not_found";
  companyId: string;
  sourceId: string;
  matchScore: number | null;
  statement: string;
  href: string | null;
}

export interface PqPanelModel {
  screens: PqVendorScreenView[];
  criteriaRows: PqCriterionRow[];
  expiries: PqExpiryItem[];
  statedVsRecomputed: PqStatedRecomputedRow[];
  registryRows: PqRegistryRow[];
  criteriaBuiltCount: number;
  dependsOnRefs: string[];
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

export function selectPrequalModel(
  envelope: Envelope,
  events: RunEvent[],
  evidenceHref: (evidenceId: string, findingId?: string) => string | null,
): PqPanelModel {
  const screens: PqVendorScreenView[] = [];
  const criteriaRows: PqCriterionRow[] = [];
  const expiries: PqExpiryItem[] = [];
  const statedVsRecomputed: PqStatedRecomputedRow[] = [];
  const registryRows: PqRegistryRow[] = [];
  let criteriaBuiltCount = 0;

  for (const f of envelope.findings) {
    const p = asObj(f.payload);
    const eid = f.evidence_ids[0];
    const href = eid ? evidenceHref(eid, f.finding_id) : null;

    if (f.type === "vendor_screen_summary") {
      const counts = asObj(p.counts);
      const countText = Object.entries(counts)
        .filter(([, v]) => typeof v === "number" && v > 0)
        .map(([k, v]) => `${k}:${v}`)
        .join(" ");
      screens.push({
        companyId: asStr(p.company_id) ?? "CMP",
        screenResult: asStr(p.screen_result) ?? "insufficient_evidence",
        restricted: Boolean(p.restricted ?? false),
        validUntil: asStr(p.valid_until),
        missingItems: Array.isArray(p.missing_items) ? p.missing_items.map(String) : [],
        countsSummary: countText || "0",
      });
    } else if (f.type === "criterion_result") {
      const template = asStr(p.template) ?? "licence_active_class";
      const expiresOn = asStr(p.expires_on);
      const companyId = asStr(p.company_id) ?? "CMP";
      const criterionId = asStr(p.criterion_id) ?? f.finding_id;
      criteriaRows.push({
        findingId: f.finding_id,
        companyId,
        criterionId,
        pqcId: asStr(p.pqc_id) ?? "PQC",
        group: TEMPLATE_GROUP[template] ?? "Other",
        status: asStr(p.criterion_status) ?? "unknown",
        hard: Boolean(p.hard ?? false),
        infoOnly: Boolean(p.info_only ?? false),
        expiresOn,
        href,
      });
      if (expiresOn) {
        expiries.push({
          findingId: f.finding_id,
          companyId,
          criterionId,
          expiresOn,
          milestoneLabel: null,
          milestoneDate: null,
          beforeMilestone: false,
          href,
        });
      }
    } else if (f.type === "expiry_before_milestone") {
      expiries.push({
        findingId: f.finding_id,
        companyId: asStr(p.company_id) ?? "CMP",
        criterionId: asStr(p.criterion_id) ?? f.finding_id,
        expiresOn: asStr(p.expires_on) ?? "-",
        milestoneLabel: asStr(p.milestone_label),
        milestoneDate: asStr(p.milestone_date),
        beforeMilestone: true,
        href,
      });
    } else if (f.type === "stated_vs_recomputed") {
      statedVsRecomputed.push({
        findingId: f.finding_id,
        metric: asStr(p.metric) ?? "TRIR",
        statedValue: p.stated_value !== undefined ? String(p.stated_value) : "-",
        recomputedValue: p.recomputed_value !== undefined ? String(p.recomputed_value) : "-",
        tolerance: p.tolerance !== undefined ? String(p.tolerance) : null,
        benchmarkValue: p.benchmark_value !== undefined ? String(p.benchmark_value) : null,
        href,
      });
    } else if (f.type === "registry_exclusion_hit" || f.type === "registry_possible_match" || f.type === "registry_not_found") {
      const kind =
        f.type === "registry_exclusion_hit"
          ? "exclusion_hit"
          : f.type === "registry_possible_match"
            ? "possible_match"
            : "not_found";
      registryRows.push({
        findingId: f.finding_id,
        kind,
        companyId: asStr(p.company_id) ?? "CMP",
        sourceId: asStr(p.registry_source_id) ?? "sam",
        matchScore: asNum(p.match_score),
        statement: f.statement,
        href,
      });
    } else if (f.type === "criteria_set_built") {
      criteriaBuiltCount += 1;
    }
  }

  const staleFindingIds: string[] = [];
  const recomputedFindingIds: string[] = [];
  for (const ev of events) {
    if (ev.kind === "finding.stale") {
      const fid = asStr(ev.payload.finding_id);
      if (fid) staleFindingIds.push(fid);
    } else if (ev.kind === "finding.recomputed") {
      const fid = asStr(ev.payload.finding_id);
      if (fid) recomputedFindingIds.push(fid);
    }
  }

  return {
    screens,
    criteriaRows,
    expiries,
    statedVsRecomputed,
    registryRows,
    criteriaBuiltCount,
    dependsOnRefs: envelope.depends_on.map((d) => `${d.kind}:${d.ref_id}`),
    staleFindingIds,
    recomputedFindingIds,
  };
}
