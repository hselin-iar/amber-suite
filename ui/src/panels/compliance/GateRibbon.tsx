"use client";

import { StatusChip } from "@/components/StatusChip";
import type { GateRibbonItem } from "./selectors";

export interface GateRibbonProps {
  gates: GateRibbonItem[];
  onSelectRequirement?: (requirementId: string) => void;
}

export function GateRibbon({ gates, onSelectRequirement }: GateRibbonProps) {
  return (
    <section className="sp-card" aria-label="SC rules fired">
      <div className="sp-head">
        <h3>SC gates fired</h3>
        <span className="note">newest first</span>
      </div>
      {gates.length === 0 ? (
        <p className="note">No compliance rules fired.</p>
      ) : (
        <div className="sp-ribbon">
          {gates.map((g) => (
            <button
              key={`${g.seq}-${g.ruleId}`}
              type="button"
              className="sp-pill-btn"
              onClick={() => g.requirementId && onSelectRequirement?.(g.requirementId)}
              disabled={!g.requirementId}
            >
              <StatusChip
                status={
                  g.effect === "blocked"
                    ? "blocking"
                    : g.effect === "needs_human" || g.effect === "partial"
                      ? "review"
                      : "abstained"
                }
                label={g.ruleId}
              />
              <span>{g.effect}</span>
              {g.requirementId && <span className="mono">({g.requirementId})</span>}
            </button>
          ))}
        </div>
      )}
    </section>
  );
}
