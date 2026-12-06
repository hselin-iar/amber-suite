"use client";

import { DeliveryBands, type DeliveryRow } from "@/components/DeliveryBands";
import { StatusChip } from "@/components/StatusChip";
import { isAssumptionStage, type ScheduleItemSummary } from "./selectors";

export interface DeliveryGanttProps {
  items: ScheduleItemSummary[];
  evidenceHref: (evidenceId: string, findingId?: string) => string | null;
}

export function DeliveryGantt({ items, evidenceHref }: DeliveryGanttProps) {
  if (items.length === 0) {
    return (
      <section className="sr-card" aria-label="Delivery Gantt">
        <h3>Procurement chains & availability</h3>
        <p className="note">No procurement items recorded on this envelope.</p>
      </section>
    );
  }

  const bandRows: DeliveryRow[] = items.map((item) => {
    const firstEvId = item.evidenceIds[0];
    const href = firstEvId ? evidenceHref(firstEvId, item.findingId ?? undefined) : null;
    if (!item.forecast) {
      return {
        id: item.itemId,
        label: item.itemId,
        p50: "",
        p80: "",
        need_by: item.needBy?.need_by_date ?? null,
        href,
        withheld: "forecast withheld: clock start or chain incomplete",
      };
    }
    return {
      id: item.itemId,
      label: item.itemId,
      p50: item.forecast.p50_date,
      p80: item.forecast.p80_date,
      need_by: item.needBy?.need_by_date ?? null,
      href,
    };
  });

  return (
    <section className="sr-card" aria-label="Delivery Gantt">
      <div className="sr-head">
        <h3>Procurement chains & P50–P80 availability</h3>
        <span className="note">Hatched stages indicate assumptions; red highlights P80 past need-by</span>
      </div>

      <DeliveryBands rows={bandRows} />

      <div className="stack">
        {items.map((item) => {
          const p80Late =
            Boolean(item.forecast?.p80_date && item.needBy?.need_by_date) &&
            item.forecast!.p80_date > item.needBy!.need_by_date;
          return (
            <div key={item.itemId} className="sp-quote-box" data-testid={`gantt-item-${item.itemId}`}>
              <div className="sr-head">
                <strong className="mono">{item.itemId}</strong>
                <div className="sp-kpi-row">
                  {item.riskClass && (
                    <StatusChip
                      status={
                        item.riskClass === "can_delay_finish"
                          ? "blocking"
                          : item.riskClass === "watch"
                            ? "review"
                            : item.riskClass === "no_impact_current_logic"
                              ? "complete"
                              : "abstained"
                      }
                      label={item.riskClass}
                    />
                  )}
                  {p80Late && <span className="sr-row-late">P80 &gt; need-by ({item.needBy?.need_by_date})</span>}
                  {item.slack && (
                    <span className="note mono">
                      slack P50 {item.slack.slack_p50_working_days} wd · P80 {item.slack.slack_p80_working_days} wd
                    </span>
                  )}
                  {item.forecast?.rr_probability !== null && item.forecast?.rr_probability !== undefined && (
                    <span className="note">
                      R&amp;R p={String(item.forecast.rr_probability)} ({item.forecast.rr_basis ?? "assumption"})
                    </span>
                  )}
                </div>
              </div>
              {item.chain && (
                <div className="sr-stage-strip">
                  {item.chain.stages.map((st, idx) => (
                    <span
                      key={`${st.stage}-${idx}`}
                      className="sr-stage"
                      data-assumption={isAssumptionStage(st)}
                      title={`source: ${st.source}${st.source_ref ? ` (${st.source_ref})` : ""}`}
                    >
                      <strong className="mono">{st.stage}</strong> {String(st.duration_working_days)} wd [{st.source}]
                    </span>
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}
