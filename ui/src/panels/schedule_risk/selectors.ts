import type {
  CheckPayload,
  CpmCrossCheckPayload,
  CpmCrosscheckEvent,
  DeliveryRiskClassPayload,
  Envelope,
  Evidence,
  Finding,
  FinishEffectPayload,
  ForecastAvailablePayload,
  GateFiredPayload,
  ItemLinkPayload,
  ItemUnlinkedPayload,
  LogicCyclePayload,
  NeedByPayload,
  OpenItem,
  ProcurementChainPayload,
  RiskAnalysisPayload,
  RunEvent,
  ScenarioResultPayload,
  ScheduleHealthPayload,
  ScheduleReadPayload,
  SlackRangePayload,
  StageRow,
} from "@/contract";
import type { RunState } from "@/lib/reducer";

export interface HealthCheckTile {
  findingId: string;
  kind: "dcma_check" | "procurement_check";
  checkId: string;
  metricValue: number | string | null;
  threshold: number | string | null;
  flagged: boolean;
  result: CheckPayload["result"];
  skipReason: string | null;
  activityRefs: string[];
  evidenceIds: string[];
}

export interface ScheduleItemSummary {
  itemId: string;
  riskClass: DeliveryRiskClassPayload["risk_class"] | null;
  heldClass: DeliveryRiskClassPayload["held_class"] | null;
  decisionDate: string | null;
  decisionNote: string | null;
  ruleIds: string[];
  chain: ProcurementChainPayload | null;
  forecast: ForecastAvailablePayload | null;
  needBy: NeedByPayload | null;
  slack: SlackRangePayload | null;
  finishEffects: FinishEffectPayload[];
  links: Array<ItemLinkPayload & { findingId: string; evidenceIds: string[] }>;
  unlinked: Array<ItemUnlinkedPayload & { findingId: string; evidenceIds: string[] }>;
  evidenceIds: string[];
  findingId: string | null;
  stale: boolean;
}

export interface LinkRowModel {
  key: string;
  findingId: string;
  itemId: string;
  activityRef: string | null;
  chainStage: string;
  linkBasis: string;
  linkStatus: string;
  weak: boolean;
  alternates: string[];
  openItem: OpenItem | null;
  scheduleVersionId: string | null;
}

export interface ScenarioRowModel {
  findingId: string;
  scenarioLabel: string;
  companyId: string | null;
  itemId: string;
  riskClass: ScenarioResultPayload["risk_class"];
  claimLowWd: number | null;
  claimHighWd: number | null;
  clockStartUsed: ScenarioResultPayload["clock_start_used"];
  clockVariant: ScenarioResultPayload["clock_variant"] | null;
  columnBasis: ScenarioResultPayload["column_basis"] | null;
  prequalScreenResult: ScenarioResultPayload["prequal_screen_result"] | null;
  prequalValidUntil: string | null;
  ruleIds: string[];
}

export interface CrossCheckRowModel {
  key: string;
  source: "finding" | "event";
  reference: string;
  computationId: string;
  comparedCount: number | null;
  maxAbsDiffWd: number;
  mismatchedCount: number;
  mismatchedActivityRefs: string[];
}

export interface ScheduleRiskPanelModel {
  health: ScheduleHealthPayload | null;
  scheduleRead: ScheduleReadPayload | null;
  checks: HealthCheckTile[];
  cycles: LogicCyclePayload[];
  traceSummaries: Array<{ seq: number; summary: string }>;
  items: ScheduleItemSummary[];
  links: LinkRowModel[];
  scenarios: ScenarioRowModel[];
  riskAnalyses: RiskAnalysisPayload[];
  crossChecks: CrossCheckRowModel[];
  gates: Array<{ seq: number; ruleId: string; effect: string; findingIds: string[] }>;
  evidenceById: Record<string, Evidence>;
  findingsById: Record<string, Finding>;
}

const WEAK_LINK_BASES = new Set(["text_only", "assumed_milestone", "unconfirmed", "fuzzy_name"]);

function asObj(v: unknown): Record<string, unknown> {
  return v !== null && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : {};
}

function emptyItem(itemId: string): ScheduleItemSummary {
  return {
    itemId,
    riskClass: null,
    heldClass: null,
    decisionDate: null,
    decisionNote: null,
    ruleIds: [],
    chain: null,
    forecast: null,
    needBy: null,
    slack: null,
    finishEffects: [],
    links: [],
    unlinked: [],
    evidenceIds: [],
    findingId: null,
    stale: false,
  };
}

export function isAssumptionStage(stage: StageRow): boolean {
  return stage.source === "assumption";
}

/**
 * Pure selector transforming stored schedule_delivery_risk findings and events into UI view models.
 * Computes zero CPM dates, floats, or risk classes.
 */
export function selectScheduleRiskPanel(
  envelope: Envelope,
  events: RunEvent[],
  state: RunState,
): ScheduleRiskPanelModel {
  const staleSet = new Set(state.stale);
  const evidenceById: Record<string, Evidence> = {};
  for (const e of envelope.evidence) evidenceById[e.evidence_id] = e;

  const findingsById: Record<string, Finding> = {};
  for (const f of envelope.findings) findingsById[f.finding_id] = f;

  const linkOpenItemsByFinding = new Map<string, OpenItem>();
  for (const oi of envelope.open_items) {
    if (oi.reason_code === "LINK_UNCONFIRMED" || oi.reason_code === "other") {
      for (const fid of oi.finding_ids) linkOpenItemsByFinding.set(fid, oi);
    }
  }

  let health: ScheduleHealthPayload | null = null;
  let scheduleRead: ScheduleReadPayload | null = null;
  const checks: HealthCheckTile[] = [];
  const cycles: LogicCyclePayload[] = [];
  const itemMap = new Map<string, ScheduleItemSummary>();
  const links: LinkRowModel[] = [];
  const scenarios: ScenarioRowModel[] = [];
  const riskAnalyses: RiskAnalysisPayload[] = [];
  const crossChecks: CrossCheckRowModel[] = [];

  const getItem = (itemId: string): ScheduleItemSummary => {
    let entry = itemMap.get(itemId);
    if (!entry) {
      entry = emptyItem(itemId);
      itemMap.set(itemId, entry);
    }
    return entry;
  };

  for (const f of envelope.findings) {
    const p = asObj(f.payload);
    const isStale = staleSet.has(f.finding_id) || f.freshness === "stale";

    if (f.type === "schedule_health") {
      health = p as unknown as ScheduleHealthPayload;
    } else if (f.type === "schedule_read") {
      scheduleRead = p as unknown as ScheduleReadPayload;
    } else if (f.type === "dcma_check" || f.type === "procurement_check") {
      const cp = p as unknown as CheckPayload;
      checks.push({
        findingId: f.finding_id,
        kind: f.type,
        checkId: cp.check_id,
        metricValue: cp.metric_value ?? null,
        threshold: cp.threshold ?? null,
        flagged: Boolean(cp.flagged),
        result: cp.result,
        skipReason: cp.skip_reason ?? null,
        activityRefs: Array.isArray(cp.activity_refs) ? cp.activity_refs : [],
        evidenceIds: f.evidence_ids,
      });
    } else if (f.type === "logic_cycle") {
      cycles.push(p as unknown as LogicCyclePayload);
    } else if (f.type === "delivery_risk_class") {
      const dp = p as unknown as DeliveryRiskClassPayload;
      if (!dp.item_id) continue;
      const item = getItem(dp.item_id);
      item.riskClass = dp.risk_class;
      item.heldClass = dp.held_class ?? null;
      item.decisionDate = dp.decision_date ?? null;
      item.decisionNote = dp.decision_note ?? null;
      item.ruleIds = Array.isArray(dp.rule_ids) ? dp.rule_ids : [];
      item.findingId = f.finding_id;
      item.stale = item.stale || isStale;
      item.evidenceIds.push(...f.evidence_ids);
    } else if (f.type === "procurement_chain") {
      const pc = p as unknown as ProcurementChainPayload;
      if (!pc.item_id) continue;
      const item = getItem(pc.item_id);
      item.chain = pc;
      item.stale = item.stale || isStale;
      item.evidenceIds.push(...f.evidence_ids);
    } else if (f.type === "forecast_available") {
      const fa = p as unknown as ForecastAvailablePayload;
      if (!fa.item_id) continue;
      const item = getItem(fa.item_id);
      item.forecast = fa;
      item.stale = item.stale || isStale;
      item.evidenceIds.push(...f.evidence_ids);
    } else if (f.type === "need_by_date") {
      const nb = p as unknown as NeedByPayload;
      if (!nb.item_id) continue;
      const item = getItem(nb.item_id);
      item.needBy = nb;
      item.evidenceIds.push(...f.evidence_ids);
    } else if (f.type === "slack_range") {
      const sr = p as unknown as SlackRangePayload;
      if (!sr.item_id) continue;
      const item = getItem(sr.item_id);
      item.slack = sr;
    } else if (f.type === "finish_effect") {
      const fe = p as unknown as FinishEffectPayload;
      if (!fe.item_id) continue;
      const item = getItem(fe.item_id);
      item.finishEffects.push(fe);
      item.evidenceIds.push(...f.evidence_ids);
    } else if (f.type === "item_link") {
      const il = p as unknown as ItemLinkPayload;
      if (!il.item_id) continue;
      const item = getItem(il.item_id);
      item.links.push({ ...il, findingId: f.finding_id, evidenceIds: f.evidence_ids });
      const weak =
        il.link_status === "proposed" &&
        (WEAK_LINK_BASES.has(String(il.link_basis)) ||
          (il.agreement !== null && il.agreement !== undefined && Number(il.agreement) < 0.7));
      links.push({
        key: `${il.item_id}-${il.chain_stage}-${il.activity_ref}`,
        findingId: f.finding_id,
        itemId: il.item_id,
        activityRef: il.activity_ref,
        chainStage: il.chain_stage,
        linkBasis: il.link_basis,
        linkStatus: il.link_status,
        weak,
        alternates: Array.isArray(il.alternate_activity_refs) ? il.alternate_activity_refs : [],
        openItem: linkOpenItemsByFinding.get(f.finding_id) ?? null,
        scheduleVersionId: scheduleRead?.schedule_version_id ?? health?.schedule_version_id ?? null,
      });
    } else if (f.type === "item_unlinked") {
      const iu = p as unknown as ItemUnlinkedPayload;
      if (!iu.item_id) continue;
      const item = getItem(iu.item_id);
      item.unlinked.push({ ...iu, findingId: f.finding_id, evidenceIds: f.evidence_ids });
      links.push({
        key: `${iu.item_id}-unlinked-${f.finding_id}`,
        findingId: f.finding_id,
        itemId: iu.item_id,
        activityRef: null,
        chainStage: iu.chain_stage ?? "DELIVER",
        linkBasis: iu.reason,
        linkStatus: "unlinked",
        weak: true,
        alternates: (iu.candidates ?? []).map((c) => c.activity_ref),
        openItem: linkOpenItemsByFinding.get(f.finding_id) ?? null,
        scheduleVersionId: scheduleRead?.schedule_version_id ?? health?.schedule_version_id ?? null,
      });
    } else if (f.type === "scenario_result") {
      const sr = p as unknown as ScenarioResultPayload;
      scenarios.push({
        findingId: f.finding_id,
        scenarioLabel: sr.scenario_label,
        companyId: sr.company_id ?? null,
        itemId: sr.item_id,
        riskClass: sr.risk_class,
        claimLowWd: sr.finish_shift_p50_wd ?? null,
        claimHighWd: sr.finish_shift_p80_wd ?? null,
        clockStartUsed: sr.clock_start_used,
        clockVariant: sr.clock_variant ?? null,
        columnBasis: sr.column_basis ?? null,
        prequalScreenResult: sr.prequal_screen_result ?? null,
        prequalValidUntil: sr.prequal_valid_until ?? null,
        ruleIds: Array.isArray(sr.rule_ids) ? sr.rule_ids : [],
      });
    } else if (f.type === "risk_analysis") {
      riskAnalyses.push(p as unknown as RiskAnalysisPayload);
    } else if (f.type === "cpm_cross_check") {
      const cc = p as unknown as CpmCrossCheckPayload;
      const refs = Array.isArray(cc.mismatched_activity_refs) ? cc.mismatched_activity_refs : [];
      crossChecks.push({
        key: `finding-${f.finding_id}`,
        source: "finding",
        reference: cc.reference,
        computationId: cc.computation_id,
        comparedCount: cc.compared_count,
        maxAbsDiffWd: cc.max_abs_diff_working_days,
        mismatchedCount: refs.length,
        mismatchedActivityRefs: refs,
      });
    }
  }

  const gates: ScheduleRiskPanelModel["gates"] = [];
  const traceSummaries: Array<{ seq: number; summary: string }> = [];

  for (const ev of events) {
    const p = asObj(ev.payload);
    if (ev.kind === "domain.schedule_delivery_risk.cpm_crosscheck") {
      const ce = p as unknown as CpmCrosscheckEvent;
      crossChecks.push({
        key: `ev-${ev.seq}`,
        source: "event",
        reference: ce.reference,
        computationId: ce.computation_id,
        comparedCount: null,
        maxAbsDiffWd: ce.max_abs_diff_working_days,
        mismatchedCount: ce.mismatched_count,
        mismatchedActivityRefs: [],
      });
    } else if (ev.kind === "gate.fired") {
      const gp = p as unknown as GateFiredPayload;
      gates.push({
        seq: ev.seq,
        ruleId: gp.rule_id,
        effect: gp.effect,
        findingIds: Array.isArray(gp.finding_ids) ? gp.finding_ids : [],
      });
    } else if (ev.kind === "tool.call" && String(p.tool ?? "").includes("trace_path")) {
      const summary = typeof p.result_summary === "string" ? p.result_summary : "";
      if (summary) traceSummaries.push({ seq: ev.seq, summary });
    }
  }

  gates.sort((a, b) => b.seq - a.seq);

  // Sort items by decision_date ascending (earliest action needed first; nulls last), per DOC3 §P.9
  const items = [...itemMap.values()].sort((a, b) => {
    if (a.decisionDate === b.decisionDate) return a.itemId.localeCompare(b.itemId);
    if (a.decisionDate === null) return 1;
    if (b.decisionDate === null) return -1;
    return a.decisionDate < b.decisionDate ? -1 : 1;
  });

  return {
    health,
    scheduleRead,
    checks,
    cycles,
    traceSummaries,
    items,
    links,
    scenarios,
    riskAnalyses,
    crossChecks,
    gates,
    evidenceById,
    findingsById,
  };
}
