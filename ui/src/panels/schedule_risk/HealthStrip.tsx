"use client";

import { useState } from "react";
import type { ScheduleHealthPayload } from "@/contract";
import { StatusChip } from "@/components/StatusChip";
import type { HealthCheckTile } from "./selectors";

export interface HealthStripProps {
  health: ScheduleHealthPayload | null;
  checks: HealthCheckTile[];
  evidenceHref: (evidenceId: string, findingId?: string) => string | null;
}

const HEALTH_TONE: Record<ScheduleHealthPayload["health_status"], string> = {
  usable: "complete",
  restricted: "partial",
  unusable: "blocked",
};

export function HealthStrip({ health, checks, evidenceHref }: HealthStripProps) {
  const [selectedCheckId, setSelectedCheckId] = useState<string | null>(null);
  const selected = checks.find((c) => c.checkId === selectedCheckId) ?? null;

  return (
    <section className="sr-card" aria-label="Schedule health checks">
      <div className="sr-head">
        <h3>Schedule health (14 DCMA + 8 PC)</h3>
        {health ? (
          <StatusChip
            status={HEALTH_TONE[health.health_status]}
            label={health.health_status}
          />
        ) : (
          <span className="note">Health check pending</span>
        )}
      </div>

      {health && (
        <div className="sp-kpi-row">
          <span className="sp-kpi mono">data date: {health.data_date}</span>
          <span className="sp-kpi mono">version: {health.schedule_version_id}</span>
          <span className="sp-kpi">flagged: {health.flagged_check_ids.length}</span>
        </div>
      )}

      {health && health.restrict_reasons.length > 0 && (
        <div className="notice" data-tone="warn">
          <div>
            <strong>Restricted reasons:</strong> {health.restrict_reasons.join(" · ")}
          </div>
        </div>
      )}

      {checks.length === 0 ? (
        <p className="note">No DCMA/procurement checks recorded.</p>
      ) : (
        <div className="sr-tiles">
          {checks.map((c) => (
            <button
              key={c.checkId}
              type="button"
              className="sr-tile"
              data-flagged={c.flagged}
              data-testid={`health-tile-${c.checkId}`}
              onClick={() => setSelectedCheckId(selectedCheckId === c.checkId ? null : c.checkId)}
            >
              <div className="sr-head">
                <strong className="mono">{c.checkId}</strong>
                <StatusChip
                  status={c.result === "pass" ? "complete" : c.result === "flag" ? "blocking" : "abstained"}
                  label={c.result}
                />
              </div>
              <span className="note mono">
                {c.metricValue ?? "—"} vs {c.threshold ?? "—"}
              </span>
              {c.skipReason && <span className="note">{c.skipReason}</span>}
            </button>
          ))}
        </div>
      )}

      {selected && (
        <div className="sp-quote-box" data-testid={`check-detail-${selected.checkId}`}>
          <div className="sr-head">
            <strong className="mono">
              {selected.checkId} offending activities ({selected.activityRefs.length})
            </strong>
            <div className="sp-kpi-row">
              {selected.evidenceIds.map((eid) => {
                const href = evidenceHref(eid, selected.findingId);
                return href ? (
                  <a key={eid} className="btn" href={href}>
                    Open evidence {eid}
                  </a>
                ) : null;
              })}
            </div>
          </div>
          {selected.activityRefs.length === 0 ? (
            <span className="note">No offending activity refs recorded.</span>
          ) : (
            <span className="mono">{selected.activityRefs.join(", ")}</span>
          )}
        </div>
      )}
    </section>
  );
}
