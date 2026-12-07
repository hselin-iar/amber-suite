import type {
  AdjustmentPayload,
  BidIntakePayload,
  CommercialRiskPayload,
  DeliveryClaimPayload,
  Envelope,
  Evidence,
  Finding,
  IsolationCheckPayload,
  LeveledRangePayload,
  LineMappingPayload,
  OrderingStatementPayload,
  PriceScreenPayload,
  QuoteCheckPayload,
  RunEvent,
  ScenarioResultPayload,
  ValidityCountdownPayload,
} from "@/contract";
import type { LevelingCell, LevelingRow } from "@/components/LevelingGrid";
import type { RunState } from "@/lib/reducer";

export interface BidderModel {
  id: string;
  label: string;
}

export interface RangeBarModel {
  findingId: string;
  bidderId: string;
  bidderState: LeveledRangePayload["bidder_state"];
  holds: string[];
  currency: string;
  computationId: string;
  rangeOpen: boolean;
  unpricedLineCount: number;
  basePriceAmount: number | null;
  statedAdjustmentAmount: number | null;
  estimatedLowAmount: number | null;
  estimatedHighAmount: number | null;
  leveledLowAmount: number | null;
  leveledHighAmount: number | null;
  priceHidden: boolean;
  stale: boolean;
  recomputed: boolean;
  earlyCutoff: boolean;
  adjustmentFindingIds: string[];
  plugBases: string[];
}

export interface CommercialChipModel {
  findingId: string;
  bidderId: string;
  cCode: CommercialRiskPayload["c_code"];
  exposureLow: number | null;
  exposureTrend: number | null;
  exposureHigh: number | null;
  exposureBasis: string | null;
  escalationSeriesId: string | null;
  proxy: boolean;
  preliminary: boolean;
  suspect: boolean;
  priceHidden: boolean;
  statement: string;
}

export interface ValidityChipModel {
  findingId: string;
  bidderId: string;
  asOf: string;
  validUntilDate: string | null;
  expectedAwardDate: string | null;
  daysAtAsOf: number | null;
  daysAtAward: number | null;
  expiredAtAward: boolean;
  warn: boolean;
  dayBasis: ValidityCountdownPayload["validity_day_basis"];
}

export interface PriceScreenPoint {
  findingId: string;
  screenId: PriceScreenPayload["screen_id"];
  bidderId: string;
  baselineLineId: string | null;
  benchmarkKind: PriceScreenPayload["benchmark_kind"];
  benchmarkN: number;
  distancePct: number | null;
  threshold: number | null;
  fired: boolean;
  priceHidden: boolean;
  computationId: string;
}

export interface IsolationEventModel {
  seq: number;
  stepId: string;
  bidderId: string;
  scopeIdsRead: string[];
  violation: boolean;
}

export interface ProvenanceDetail {
  computationId: string;
  bidderId: string;
  evidence: Evidence[];
  adjustments: AdjustmentPayload[];
}

export interface BidLevelingPanelModel {
  bidders: BidderModel[];
  gridRows: LevelingRow[];
  mappingChips: Array<{
    findingId: string;
    baselineLineId: string;
    bidderId: string;
    mappingStatus: LineMappingPayload["mapping_status"];
    agreement: string;
    href: string | null;
  }>;
  rangeBars: RangeBarModel[];
  ordering: OrderingStatementPayload | null;
  commercialRisks: CommercialChipModel[];
  validityCountdowns: ValidityChipModel[];
  screens: PriceScreenPoint[];
  holdsAndGates: Array<{ seq: number; ruleId: string; effect: string; bidderId: string | null }>;
  handoffs: Array<{ key: string; targetSpecialist: string; reasonCode: string; state: string }>;
  deliveryClaims: DeliveryClaimPayload[];
  quoteChecks: QuoteCheckPayload[];
  scenarios: ScenarioResultPayload[];
  prequalChips: Array<{ bidderId: string; screenResult: string; expiry: string | null }>;
  isolationChecks: IsolationEventModel[];
  toolScopes: Array<{ seq: number; tool: string; summary: string }>;
  canaryStatus: { checkId: string; result: string; message: string } | null;
  provenanceByComputation: Record<string, ProvenanceDetail>;
  intakes: BidIntakePayload[];
  priceHidden: boolean;
}

function asObj(v: unknown): Record<string, unknown> {
  return v !== null && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : {};
}

function numOrNull(v: unknown): number | null {
  if (typeof v === "number" && Number.isFinite(v)) return v;
  if (typeof v === "string") {
    const t = v.trim();
    if (!t) return null;
    const parsed = Number(t);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

function hasPriceRedactedToken(v: unknown): boolean {
  return typeof v === "string" && v.includes("[REDACTED:price]");
}

function isRedactedFinding(f: Finding): boolean {
  if ((f.values ?? []).some((v) => v.status === "missing")) return true;
  return Object.values(asObj(f.payload)).some(hasPriceRedactedToken);
}

function amountOrHidden(v: unknown): { num: number | null; hidden: boolean } {
  if (hasPriceRedactedToken(v)) {
    return { num: null, hidden: true };
  }
  return { num: numOrNull(v), hidden: false };
}

/**
 * Pure selector reshaping bid_leveling findings, evidence, and events into UI view models.
 * Computes no totals, adjustments, ranges, ordering, or screens; redacts prices strictly.
 */
export function selectBidLevelingPanel(
  envelope: Envelope,
  events: RunEvent[],
  state: RunState,
  evidenceHref: (evidenceId: string, findingId?: string) => string | null,
): BidLevelingPanelModel {
  const staleSet = new Set(state.stale);
  const evById = new Map<string, Evidence>(envelope.evidence.map((e) => [e.evidence_id, e]));

  const staleEvents = new Set<string>();
  const recomputedEvents = new Set<string>();
  const earlyCutoffEvents = new Set<string>();
  const holdsAndGates: BidLevelingPanelModel["holdsAndGates"] = [];
  const isolationChecks: IsolationEventModel[] = [];
  const toolScopes: BidLevelingPanelModel["toolScopes"] = [];

  for (const ev of events) {
    const p = asObj(ev.payload);
    if (ev.kind === "finding.stale" && typeof p.finding_id === "string") {
      staleEvents.add(p.finding_id);
    } else if (ev.kind === "finding.recomputed" && typeof p.finding_id === "string") {
      recomputedEvents.add(p.finding_id);
      if (p.early_cutoff === true) earlyCutoffEvents.add(p.finding_id);
    } else if (ev.kind === "gate.fired") {
      holdsAndGates.push({
        seq: ev.seq,
        ruleId: String(p.rule_id ?? ""),
        effect: String(p.effect ?? ""),
        bidderId: typeof p.bidder_id === "string" ? p.bidder_id : null,
      });
    } else if (ev.kind === "domain.bid_leveling.isolation_check") {
      const ip = p as unknown as IsolationCheckPayload;
      isolationChecks.push({
        seq: ev.seq,
        stepId: ip.step_id ?? String(ev.step_id ?? ""),
        bidderId: ip.bidder_id ?? "",
        scopeIdsRead: Array.isArray(ip.scope_ids_read) ? ip.scope_ids_read : [],
        violation: Boolean(ip.violation),
      });
    } else if (ev.kind === "tool.call" && typeof p.tool === "string") {
      const summary = typeof p.result_summary === "string" ? p.result_summary : "";
      if (summary) toolScopes.push({ seq: ev.seq, tool: p.tool, summary });
    }
  }

  holdsAndGates.sort((a, b) => b.seq - a.seq);

  const bidderIds = new Set<string>();
  const lineLabels = new Map<string, string>();
  const cellsByLine = new Map<string, Record<string, LevelingCell>>();
  const adjustmentsById = new Map<string, AdjustmentPayload>();
  const adjustmentsByBidderLine = new Map<string, { adj: AdjustmentPayload; finding: Finding }>();
  const mappingChips: BidLevelingPanelModel["mappingChips"] = [];
  const rangeFindings: Array<{ finding: Finding; payload: LeveledRangePayload }> = [];
  let ordering: OrderingStatementPayload | null = null;
  const commercialRisks: CommercialChipModel[] = [];
  const validityCountdowns: ValidityChipModel[] = [];
  const screens: PriceScreenPoint[] = [];
  const deliveryClaims: DeliveryClaimPayload[] = [];
  const quoteChecks: QuoteCheckPayload[] = [];
  const scenarios: ScenarioResultPayload[] = [];
  const prequalChips: BidLevelingPanelModel["prequalChips"] = [];
  const intakes: BidIntakePayload[] = [];
  let anyPriceHidden = false;

  for (const f of envelope.findings) {
    const p = asObj(f.payload);
    const findingRedacted = isRedactedFinding(f);
    if (findingRedacted) anyPriceHidden = true;

    if (f.type === "baseline_line") {
      const lineId = String(p.baseline_line_id ?? p.line_id ?? f.finding_id);
      const label = String(p.text ?? p.description ?? p.label ?? lineId);
      lineLabels.set(lineId, label);
    } else if (f.type === "adjustment") {
      const adj = p as unknown as AdjustmentPayload;
      adjustmentsById.set(f.finding_id, adj);
      adjustmentsByBidderLine.set(`${adj.baseline_line_id}::${adj.bidder_id}`, { adj, finding: f });
      if (adj.bidder_id) bidderIds.add(adj.bidder_id);
    } else if (f.type === "line_mapping") {
      const lm = p as unknown as LineMappingPayload;
      if (!lm.baseline_line_id || !lm.bidder_id) continue;
      bidderIds.add(lm.bidder_id);
      if (!lineLabels.has(lm.baseline_line_id)) lineLabels.set(lm.baseline_line_id, lm.baseline_line_id);
      const firstEvId = f.evidence_ids[0];
      const href = firstEvId ? evidenceHref(firstEvId, f.finding_id) : null;
      mappingChips.push({
        findingId: f.finding_id,
        baselineLineId: lm.baseline_line_id,
        bidderId: lm.bidder_id,
        mappingStatus: lm.mapping_status,
        agreement: lm.agreement,
        href,
      });
      const existing = cellsByLine.get(lm.baseline_line_id) ?? {};
      const basis: LevelingCell["basis"] =
        lm.mapping_status === "silent" || lm.mapping_status === "excluded" ? "unpriced" : "stated";
      existing[lm.bidder_id] = {
        display: lm.mapping_status,
        basis,
        href,
        note: `agreement: ${lm.agreement}`,
      };
      cellsByLine.set(lm.baseline_line_id, existing);
    } else if (f.type === "leveled_range") {
      const lr = p as unknown as LeveledRangePayload;
      if (lr.bidder_id) bidderIds.add(lr.bidder_id);
      rangeFindings.push({ finding: f, payload: lr });
    } else if (f.type === "ordering_statement") {
      ordering = p as unknown as OrderingStatementPayload;
    } else if (f.type === "commercial_risk") {
      const cr = p as unknown as CommercialRiskPayload;
      if (cr.bidder_id) bidderIds.add(cr.bidder_id);
      const low = amountOrHidden(cr.exposure_low_amount);
      const trend = amountOrHidden(cr.exposure_trend_amount);
      const high = amountOrHidden(cr.exposure_high_amount);
      const hidden = findingRedacted || low.hidden || trend.hidden || high.hidden;
      if (hidden) anyPriceHidden = true;
      commercialRisks.push({
        findingId: f.finding_id,
        bidderId: cr.bidder_id,
        cCode: cr.c_code,
        exposureLow: hidden ? null : low.num,
        exposureTrend: hidden ? null : trend.num,
        exposureHigh: hidden ? null : high.num,
        exposureBasis: cr.exposure_basis ?? null,
        escalationSeriesId: cr.escalation_index_series_id ?? null,
        proxy: Boolean(cr.proxy),
        preliminary: Boolean(cr.index_values_preliminary),
        suspect: Boolean(cr.index_value_suspect),
        priceHidden: hidden,
        statement: f.statement,
      });
    } else if (f.type === "validity_countdown") {
      const vc = p as unknown as ValidityCountdownPayload;
      if (vc.bidder_id) bidderIds.add(vc.bidder_id);
      validityCountdowns.push({
        findingId: f.finding_id,
        bidderId: vc.bidder_id,
        asOf: vc.as_of,
        validUntilDate: vc.valid_until_date ?? null,
        expectedAwardDate: vc.expected_award_date ?? null,
        daysAtAsOf: vc.days_remaining_at_as_of ?? null,
        daysAtAward: vc.days_remaining_at_award ?? null,
        expiredAtAward: Boolean(vc.expired_at_award),
        warn: Boolean(vc.warn),
        dayBasis: vc.validity_day_basis,
      });
    } else if (f.type === "price_screen") {
      const ps = p as unknown as PriceScreenPayload;
      if (ps.bidder_id) bidderIds.add(ps.bidder_id);
      const dist = amountOrHidden(ps.distance_pct);
      const hidden = findingRedacted || dist.hidden;
      if (hidden) anyPriceHidden = true;
      screens.push({
        findingId: f.finding_id,
        screenId: ps.screen_id,
        bidderId: ps.bidder_id,
        baselineLineId: ps.baseline_line_id ?? null,
        benchmarkKind: ps.benchmark_kind,
        benchmarkN: ps.benchmark_n,
        distancePct: hidden ? null : dist.num,
        threshold: numOrNull(ps.threshold),
        fired: Boolean(ps.fired),
        priceHidden: hidden,
        computationId: ps.computation_id,
      });
    } else if (f.type === "delivery_claim") {
      deliveryClaims.push(p as unknown as DeliveryClaimPayload);
    } else if (f.type === "quote_check") {
      quoteChecks.push(p as unknown as QuoteCheckPayload);
    } else if (f.type === "scenario_result") {
      const sr = p as unknown as ScenarioResultPayload;
      scenarios.push(sr);
      if (sr.prequal_screen_result) {
        prequalChips.push({
          bidderId: sr.scenario_label,
          screenResult: sr.prequal_screen_result,
          expiry: sr.prequal_valid_until ?? null,
        });
      }
    } else if (f.type === "bid_intake") {
      const bi = p as unknown as BidIntakePayload;
      intakes.push(bi);
      if (bi.bidder_id) bidderIds.add(bi.bidder_id);
    }
  }

  // Merge adjustment amounts + plug bases into LevelingGrid cells (strictly honoring redaction)
  for (const [key, { adj, finding }] of adjustmentsByBidderLine.entries()) {
    const row = cellsByLine.get(adj.baseline_line_id) ?? {};
    if (!lineLabels.has(adj.baseline_line_id)) lineLabels.set(adj.baseline_line_id, adj.baseline_line_id);
    const low = amountOrHidden(adj.low_amount);
    const high = amountOrHidden(adj.high_amount);
    const hidden = isRedactedFinding(finding) || low.hidden || high.hidden;
    if (hidden) anyPriceHidden = true;
    const evId = adj.basis_evidence_ids?.[0] ?? finding.evidence_ids[0];
    const href = evId ? evidenceHref(evId, finding.finding_id) : (row[adj.bidder_id]?.href ?? null);

    let display = "price hidden";
    if (!hidden) {
      if (adj.bucket === "unpriced") display = "unpriced";
      else if (low.num !== null && high.num !== null && low.num !== high.num) {
        display = `${low.num}..${high.num} ${adj.currency}`;
      } else if (low.num !== null) {
        display = `${low.num} ${adj.currency}`;
      } else {
        display = row[adj.bidder_id]?.display ?? adj.bucket;
      }
    }
    row[adj.bidder_id] = {
      display,
      basis: adj.bucket,
      href,
      note: adj.plug_basis ? `${key} · ${adj.plug_basis}` : (row[adj.bidder_id]?.note ?? undefined),
    };
    cellsByLine.set(adj.baseline_line_id, row);
  }

  // Redact existing mapping-only cells too if price_view is false
  if (anyPriceHidden) {
    for (const row of cellsByLine.values()) {
      for (const bid of Object.keys(row)) {
        const cell = row[bid];
        if (cell && cell.display !== "unpriced") {
          row[bid] = { ...cell, display: "price hidden" };
        }
      }
    }
  }

  const bidders = [...bidderIds].sort().map((id) => ({ id, label: id }));
  const gridRows: LevelingRow[] = [...lineLabels.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([lineId, label]) => ({
      line_id: lineId,
      label,
      cells: cellsByLine.get(lineId) ?? {},
    }));

  const provenanceByComputation: Record<string, ProvenanceDetail> = {};
  const rangeBars: RangeBarModel[] = rangeFindings.map(({ finding, payload }) => {
    const low = amountOrHidden(payload.leveled_low_amount);
    const high = amountOrHidden(payload.leveled_high_amount);
    const base = amountOrHidden(payload.base_price_amount);
    const stated = amountOrHidden(payload.stated_adjustment_amount);
    const estLow = amountOrHidden(payload.estimated_adjustment_low_amount);
    const estHigh = amountOrHidden(payload.estimated_adjustment_high_amount);
    const hidden =
      isRedactedFinding(finding) ||
      low.hidden ||
      high.hidden ||
      base.hidden ||
      stated.hidden ||
      (low.num === null && high.num === null);

    const adjIds = Array.isArray(payload.adjustment_finding_ids) ? payload.adjustment_finding_ids : [];
    const adjs = adjIds.map((id) => adjustmentsById.get(id)).filter((a): a is AdjustmentPayload => a !== undefined);
    const plugBases = [...new Set(adjs.map((a) => a.plug_basis).filter((b): b is NonNullable<typeof b> => Boolean(b)))];

    if (payload.computation_id) {
      provenanceByComputation[payload.computation_id] = {
        computationId: payload.computation_id,
        bidderId: payload.bidder_id,
        evidence: finding.evidence_ids.map((id) => evById.get(id)).filter((e): e is Evidence => e !== undefined),
        adjustments: adjs,
      };
    }

    const isStale = staleSet.has(finding.finding_id) || staleEvents.has(finding.finding_id) || finding.freshness === "stale";
    return {
      findingId: finding.finding_id,
      bidderId: payload.bidder_id,
      bidderState: payload.bidder_state,
      holds: Array.isArray(payload.holds) ? payload.holds : [],
      currency: payload.currency,
      computationId: payload.computation_id,
      rangeOpen: Boolean(payload.range_open),
      unpricedLineCount: payload.unpriced_line_count ?? 0,
      basePriceAmount: hidden ? null : base.num,
      statedAdjustmentAmount: hidden ? null : stated.num,
      estimatedLowAmount: hidden ? null : estLow.num,
      estimatedHighAmount: hidden ? null : estHigh.num,
      leveledLowAmount: hidden ? null : low.num,
      leveledHighAmount: hidden ? null : high.num,
      priceHidden: hidden,
      stale: isStale,
      recomputed: recomputedEvents.has(finding.finding_id),
      earlyCutoff: earlyCutoffEvents.has(finding.finding_id),
      adjustmentFindingIds: adjIds,
      plugBases,
    };
  });

  const handoffs = Object.entries(state.handoffs).map(([key, h]) => ({
    key,
    targetSpecialist: h.target_specialist,
    reasonCode: h.reason_code,
    state: h.state,
  }));

  const canary = envelope.checks_run.find((c) => c.check_id.toLowerCase().includes("canary")) ?? null;

  return {
    bidders,
    gridRows,
    mappingChips,
    rangeBars,
    ordering,
    commercialRisks,
    validityCountdowns,
    screens,
    holdsAndGates,
    handoffs,
    deliveryClaims,
    quoteChecks,
    scenarios,
    prequalChips,
    isolationChecks,
    toolScopes,
    canaryStatus: canary ? { checkId: canary.check_id, result: canary.result, message: canary.message } : null,
    provenanceByComputation,
    intakes,
    priceHidden: anyPriceHidden,
  };
}
