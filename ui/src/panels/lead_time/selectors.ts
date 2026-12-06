/** Pure view-model selectors for the Lead Time panel (DOC3-LT §P.9). Computes zero domain values. */
import type { Envelope, Evidence, Finding, OpenItem, RunEvent } from "@/contract";
import type { DeliveryRow } from "@/components/DeliveryBands";

export interface LtEvidenceRowView {
  rowId: string;
  rank: string;
  publisher: string;
  originalSourceKey: string;
  asOfEnd: string;
  lowWeeks: number;
  highWeeks: number;
  included: boolean;
  excludedReason: string | null;
  evidenceId: string | null;
}

export interface LtStageView {
  stage: string;
  durationDays: number;
  sourceRef: string;
  evidenceId: string | null;
}

export interface LtConversionView {
  quoteId: string;
  phraseQuote: string;
  fromEvent: string;
  toEvent: string;
  daysAdded: number;
  assumedRule: string | null;
}

export interface LtPoolCandidateView {
  method: string;
  p10Days: number | null;
  p50Days: number | null;
  p80Days: number | null;
  released: boolean;
}

export interface LtItemTab {
  findingId: string;
  itemId: string;
  classKey: string;
  equipmentClass: string;
  p10Days: number | null;
  p50Days: number | null;
  p80Days: number | null;
  baselineB0Days: number | null;
  poolMethod: string | null;
  confidenceBand: string;
  intervalCalibrated: boolean;
  calibrationReason: string | null;
  nComparable: number | null;
  evidenceCountUsed: number | null;
  evidenceCountExcluded: number | null;
  needByDate: string | null;
  dateP50: string | null;
  dateP80: string | null;
  datesWithheldReason: string | null;
  deliveryRow: DeliveryRow;
  pools: LtPoolCandidateView[];
  stages: LtStageView[];
  conversions: LtConversionView[];
  evidenceRows: LtEvidenceRowView[];
}

export interface LtExpertPromptView {
  openItemId: string;
  question: string;
  needed: string;
  status: "open" | "answered" | "expired";
  helpLines: string[];
  classKey: string | null;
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

function firstEvidenceId(f: Finding, evidenceById: Map<string, Evidence>): string | null {
  for (const eid of f.evidence_ids) {
    if (evidenceById.has(eid)) return eid;
  }
  return f.evidence_ids[0] ?? null;
}

export function selectLeadTimeTabs(
  envelope: Envelope,
  events: RunEvent[],
  evidenceHref: (evidenceId: string, findingId?: string) => string | null,
): LtItemTab[] {
  const evMap = new Map(envelope.evidence.map((e) => [e.evidence_id, e]));
  const liveRowsByItem = new Map<string, LtEvidenceRowView[]>();

  for (const ev of events) {
    if (ev.kind === "tool.call" || ev.kind === "tool.finished") {
      const summary = asObj(ev.payload.result_summary);
      if (asStr(summary.kind) === "LtProposeRowSummary" || asStr(summary.row_id)) {
        const itemId = asStr(summary.item_id) ?? "__all__";
        const list = liveRowsByItem.get(itemId) ?? [];
        list.push({
          rowId: asStr(summary.row_id) ?? `ROW-${list.length + 1}`,
          rank: asStr(summary.rank) ?? "R4",
          publisher: asStr(summary.publisher) ?? "Recorded Source",
          originalSourceKey: asStr(summary.original_source_key) ?? asStr(summary.publisher) ?? "source",
          asOfEnd: asStr(summary.as_of_end) ?? asStr(summary.as_of) ?? "",
          lowWeeks: asNum(summary.low_weeks) ?? 0,
          highWeeks: asNum(summary.high_weeks) ?? 0,
          included: Boolean(summary.included ?? true),
          excludedReason: asStr(summary.excluded_reason),
          evidenceId: asStr(summary.evidence_id),
        });
        liveRowsByItem.set(itemId, list);
      }
    }
  }

  return envelope.findings
    .filter((f) => f.type === "lead_time.lead_time_estimate")
    .map((finding) => {
      const p = asObj(finding.payload);
      const itemId = asStr(p.item_id) ?? finding.finding_id;
      const poolMethod = asStr(p.pool_method);
      const candidates = asObj(p.pool_candidates);
      const pools: LtPoolCandidateView[] = (["linear_pool", "quantile_average"] as const)
        .filter((m) => m in candidates && candidates[m] !== null)
        .map((m) => {
          const c = asObj(candidates[m]);
          return {
            method: m,
            p10Days: asNum(c.p10_days),
            p50Days: asNum(c.p50_days),
            p80Days: asNum(c.p80_days),
            released: poolMethod === m,
          };
        });

      const rawStages = Array.isArray(p.stages) ? p.stages : [];
      const stages: LtStageView[] = rawStages.map((s) => {
        const so = asObj(s);
        return {
          stage: asStr(so.stage) ?? "STAGE",
          durationDays: asNum(so.duration_days) ?? 0,
          sourceRef: asStr(so.source) ?? "config:stage_defaults",
          evidenceId: asStr(so.evidence_id),
        };
      });

      const rawConversions = Array.isArray(p.conversions) ? p.conversions : [];
      const conversions: LtConversionView[] = rawConversions.map((c) => {
        const co = asObj(c);
        return {
          quoteId: asStr(co.quote_id) ?? asStr(co.row_id) ?? "-",
          phraseQuote: asStr(co.phrase_quote) ?? "-",
          fromEvent: asStr(co.from_start) ?? asStr(co.from_event) ?? "-",
          toEvent: asStr(co.to_end) ?? asStr(co.to_event) ?? "-",
          daysAdded: asNum(co.days_added) ?? 0,
          assumedRule: asStr(co.assumed_rule),
        };
      });

      const rawRows = Array.isArray(p.evidence_rows) ? p.evidence_rows : [];
      const evidenceRows: LtEvidenceRowView[] =
        rawRows.length > 0
          ? rawRows.map((row, idx) => {
              const ro = asObj(row);
              return {
                rowId: asStr(ro.row_id) ?? `R-${idx + 1}`,
                rank: asStr(ro.rank) ?? "R4",
                publisher: asStr(ro.publisher) ?? "Recorded Publisher",
                originalSourceKey: asStr(ro.original_source_key) ?? asStr(ro.publisher) ?? `src-${idx}`,
                asOfEnd: asStr(ro.as_of_end) ?? "",
                lowWeeks: asNum(ro.low_weeks) ?? 0,
                highWeeks: asNum(ro.high_weeks) ?? 0,
                included: Boolean(ro.included ?? true),
                excludedReason: asStr(ro.excluded_reason),
                evidenceId: asStr(ro.evidence_id),
              };
            })
          : [...(liveRowsByItem.get(itemId) ?? []), ...(liveRowsByItem.get("__all__") ?? [])];

      const p50Date = asStr(p.date_p50_if_start);
      const p80Date = asStr(p.date_p80_if_start);
      const needBy = asStr(p.needed_by_date);
      const withheld = asStr(p.dates_withheld_reason) ?? (!p50Date || !p80Date ? "Dates withheld pending start milestone." : null);
      const eid = firstEvidenceId(finding, evMap);
      const evConf = asObj(p.evidence_confidence);
      const intervalMeta = asObj(finding.confidence.interval);

      return {
        findingId: finding.finding_id,
        itemId,
        classKey: asStr(p.class_key) ?? "-",
        equipmentClass: asStr(p.equipment_class) ?? "equipment",
        p10Days: asNum(p.p10_days),
        p50Days: asNum(p.p50_days),
        p80Days: asNum(p.p80_days),
        baselineB0Days: asNum(p.baseline_b0_days),
        poolMethod,
        confidenceBand: asStr(evConf.band) ?? finding.confidence.band,
        intervalCalibrated: Boolean(intervalMeta.calibrated ?? false),
        calibrationReason: asStr(p.calibration_reason),
        nComparable: asNum(p.n_comparable),
        evidenceCountUsed: asNum(p.evidence_count_used),
        evidenceCountExcluded: asNum(p.evidence_count_excluded),
        needByDate: needBy,
        dateP50: p50Date,
        dateP80: p80Date,
        datesWithheldReason: withheld,
        deliveryRow: {
          id: itemId,
          label: `${itemId} (${asStr(p.equipment_class) ?? "item"})`,
          p50: p50Date ?? "",
          p80: p80Date ?? "",
          need_by: needBy,
          href: eid ? evidenceHref(eid, finding.finding_id) : null,
          withheld,
        },
        pools,
        stages,
        conversions,
        evidenceRows,
      };
    });
}

export function selectExpertItems(envelope: Envelope): LtExpertPromptView[] {
  return envelope.open_items
    .filter((item: OpenItem) => item.reason_code === "EXPERT_ESTIMATE_NEEDED")
    .map((item) => {
      const schema = asObj(item.answer_schema);
      const props = asObj(schema.properties);
      const helpLines = Object.entries(props).map(([key, spec]) => {
        const desc = asStr(asObj(spec).description) ?? "Provide weeks value";
        return `${key}: ${desc}`;
      });
      return {
        openItemId: item.open_item_id,
        question: item.question,
        needed: item.needed,
        status: "open",
        helpLines,
        classKey: asStr(schema.class_key),
      };
    });
}
