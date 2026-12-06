/** Pure view-model selectors for Vendor Discovery panel (DOC3-VD §P.9). Computes zero domain values. */
import type { Envelope, RunEvent } from "@/contract";

export interface VdShortlistRow {
  findingId: string;
  companyId: string;
  rank: number;
  sortKeyPrinted: string;
  legalName: string;
  role: string;
  roleBasis: string;
  identityStatus: string;
  entityStatus: string;
  distanceKm: number | null;
  distanceBasis: string | null;
  border: boolean;
  completenessLabel: string;
  sourceAgeDays: number | null;
  tieGroup: string | null;
  confidenceBand: string;
  fetchReceiptIds: string[];
  eastKm: number | null;
  northKm: number | null;
  precisionKm: number | null;
  href: string | null;
}

export interface VdLeadTrayItem {
  findingId: string;
  type: string;
  statement: string;
  severity: string;
  ruleIds: string[];
}

export interface VdDuplicatePairView {
  findingId: string;
  aName: string;
  bName: string;
  score: number | null;
  splinkProbability: number | null;
  sharedFields: string[];
  contradictingFields: string[];
  band: string | null;
}

export interface VdChannelStatRow {
  channel: string;
  sourceId: string;
  queried: number;
  fetched: number;
  proposed: number;
  kept: number;
  ranked: number;
  termsRestricted: boolean;
  unavailable: boolean;
}

export interface VdPanelModel {
  shortlist: VdShortlistRow[];
  leadsTray: VdLeadTrayItem[];
  duplicates: VdDuplicatePairView[];
  coverageNotes: string[];
  channelStats: VdChannelStatRow[];
  attributions: string[];
  staleFindingIds: string[];
  redirectedIds: string[];
}

function asObj(val: unknown): Record<string, unknown> {
  return val !== null && typeof val === "object" ? (val as Record<string, unknown>) : {};
}

function asStr(val: unknown): string | null {
  return typeof val === "string" && val.length > 0 ? val : null;
}

function asNum(val: unknown): number | null {
  if (typeof val === "number" && Number.isFinite(val)) return val;
  if (typeof val === "string" && val.trim().length > 0) {
    const parsed = Number(val);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

export function selectVendorDiscoveryModel(
  envelope: Envelope,
  events: RunEvent[],
  evidenceHref: (evidenceId: string, findingId?: string) => string | null,
): VdPanelModel {
  const shortlist: VdShortlistRow[] = [];
  const leadsTray: VdLeadTrayItem[] = [];
  const duplicates: VdDuplicatePairView[] = [];
  const coverageNotes: string[] = [];
  const redirectedIds: string[] = [];
  const attributions = new Set<string>(["Contains D&B Open Data via SAM.gov"]);

  const TRAY_TYPES = new Set([
    "vendor_discovery.vendor_lead_unranked",
    "vendor_discovery.identity_conflict",
    "vendor_discovery.inactive_entity",
    "vendor_discovery.source_quarantined",
    "vendor_discovery.privacy_restricted",
    "vendor_discovery.role_unverified",
  ]);

  for (const f of envelope.findings) {
    const p = asObj(f.payload);
    const eid = f.evidence_ids[0];
    const href = eid ? evidenceHref(eid, f.finding_id) : null;

    if (f.type === "vendor_discovery.vendor_candidate") {
      const comp = asObj(p.evidence_completeness);
      const evidenced = asNum(comp.evidenced);
      const required = asNum(comp.required);
      const site = asObj(p.nearest_site);
      const rawSort = p.sort_key;
      const rawReceipts = p.fetch_receipt_ids;
      shortlist.push({
        findingId: f.finding_id,
        companyId: asStr(p.company_id) ?? f.finding_id,
        rank: asNum(p.rank) ?? shortlist.length + 1,
        sortKeyPrinted: Array.isArray(rawSort) ? rawSort.map(String).join(" · ") : "-",
        legalName: asStr(p.legal_name) ?? "SYN Vendor",
        role: asStr(p.role) ?? "UNKNOWN",
        roleBasis: asStr(p.role_basis) ?? "SELF_CLAIMED",
        identityStatus: asStr(p.identity_status) ?? "UNVERIFIED",
        entityStatus: asStr(p.entity_status) ?? "STATUS_UNKNOWN",
        distanceKm: asNum(p.distance_km),
        distanceBasis: asStr(p.distance_basis),
        border: Boolean(p.border ?? false),
        completenessLabel:
          evidenced !== null && required !== null ? `${evidenced}/${required}` : "-",
        sourceAgeDays: asNum(p.source_age_days),
        tieGroup: asStr(p.tie_group),
        confidenceBand: f.confidence.band,
        fetchReceiptIds: Array.isArray(rawReceipts) ? rawReceipts.map(String) : [],
        eastKm: asNum(site.east_km),
        northKm: asNum(site.north_km),
        precisionKm: asNum(site.precision_km),
        href,
      });
    } else if (f.type === "vendor_discovery.possible_duplicate") {
      const a = asObj(p.a);
      const b = asObj(p.b);
      duplicates.push({
        findingId: f.finding_id,
        aName: asStr(a.surface_name) ?? asStr(a.entity_id) ?? "Entity A",
        bName: asStr(b.surface_name) ?? asStr(b.entity_id) ?? "Entity B",
        score: asNum(p.name_match_score),
        splinkProbability: asNum(p.splink_probability),
        sharedFields: Array.isArray(p.shared_fields) ? p.shared_fields.map(String) : [],
        contradictingFields: Array.isArray(p.contradicting_fields)
          ? p.contradicting_fields.map(String)
          : [],
        band: asStr(p.band),
      });
    } else if (f.type === "vendor_discovery.registry_coverage_note") {
      const note = asStr(p.coverage_note) ?? f.statement;
      coverageNotes.push(note);
    } else if (f.type === "vendor_discovery.entity_redirect") {
      const oldId = asStr(p.old_company_id);
      if (oldId) redirectedIds.push(oldId);
    } else if (TRAY_TYPES.has(f.type)) {
      leadsTray.push({
        findingId: f.finding_id,
        type: f.type,
        statement: f.statement,
        severity: f.severity,
        ruleIds: Array.isArray(p.rule_ids) ? p.rule_ids.map(String) : [],
      });
    }
  }

  shortlist.sort((a, b) => a.rank - b.rank);

  const channelStats: VdChannelStatRow[] = [];
  const staleFindingIds: string[] = [];

  for (const ev of events) {
    if (ev.kind === "domain.vendor_discovery.channel_stats") {
      const ep = asObj(ev.payload);
      const channel = asStr(ep.channel) ?? "OPEN_WEB";
      if (channel === "OPEN_POI_DATASET") attributions.add("Overture Maps Foundation Places");
      channelStats.push({
        channel,
        sourceId: asStr(ep.source_id) ?? channel,
        queried: asNum(ep.queried) ?? 0,
        fetched: asNum(ep.fetched) ?? 0,
        proposed: asNum(ep.proposed) ?? 0,
        kept: asNum(ep.kept) ?? 0,
        ranked: asNum(ep.ranked) ?? 0,
        termsRestricted: Boolean(ep.terms_restricted),
        unavailable: Boolean(ep.unavailable),
      });
    } else if (ev.kind === "finding.stale") {
      const fid = asStr(ev.payload.finding_id);
      if (fid) staleFindingIds.push(fid);
    }
  }

  return {
    shortlist,
    leadsTray,
    duplicates,
    coverageNotes,
    channelStats,
    attributions: Array.from(attributions),
    staleFindingIds,
    redirectedIds,
  };
}
