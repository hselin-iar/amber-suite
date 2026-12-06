"use client";

import { StatusChip } from "@/components/StatusChip";
import type { BidLevelingPanelModel, IsolationEventModel } from "./selectors";

export interface IsolationMonitorProps {
  checks: IsolationEventModel[];
  canaryStatus: BidLevelingPanelModel["canaryStatus"];
}

export function IsolationMonitor({ checks, canaryStatus }: IsolationMonitorProps) {
  const anyViolation = checks.some((c) => c.violation);

  return (
    <section
      className={`bl-card ${anyViolation ? "bl-isolation-bad" : ""}`}
      aria-label="Bidder scope isolation monitor"
    >
      <div className="bl-head">
        <h3>Bidder scope isolation monitor</h3>
        <div className="bl-row">
          <StatusChip
            status={anyViolation ? "blocking" : "complete"}
            label={anyViolation ? "isolation violation (BL-24)" : "isolated"}
          />
          {canaryStatus && (
            <StatusChip
              status={canaryStatus.result === "pass" ? "complete" : "blocking"}
              label={`${canaryStatus.checkId}: ${canaryStatus.result}`}
            />
          )}
        </div>
      </div>

      {checks.length === 0 ? (
        <p className="note">No domain.bid_leveling.isolation_check events recorded yet.</p>
      ) : (
        <ul className="plain">
          {checks.map((c) => (
            <li key={`${c.seq}-${c.stepId}`} className="bl-row">
              <StatusChip status={c.violation ? "blocking" : "complete"} label={c.violation ? "VIOLATION" : "clean"} />
              <span className="mono">{c.stepId}</span>
              <span>bidder {c.bidderId}</span>
              <span className="note mono">scopes: {c.scopeIdsRead.join(", ")}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
