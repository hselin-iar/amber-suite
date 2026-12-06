"use client";

import { useState } from "react";
import type { PanelProps } from "@/panels/types";
import { StatusChip } from "@/components/StatusChip";
import { postControl } from "@/lib/api";
import type { LinkConfirmationDecision } from "@/contract";
import { CrossCheckDiff } from "./CrossCheckDiff";
import { DeliveryGantt } from "./DeliveryGantt";
import { DrivingPathGraph } from "./DrivingPathGraph";
import { HealthStrip } from "./HealthStrip";
import { LinkTable } from "./LinkTable";
import { ScenarioMatrix } from "./ScenarioMatrix";
import { SraChart } from "./SraChart";
import { selectScheduleRiskPanel } from "./selectors";
import "./panel.css";

function initialTab(): string {
  if (typeof window === "undefined") return "schedule";
  const q = new URLSearchParams(window.location.search).get("item");
  return q || "schedule";
}

export function DeliveryRiskPanel({ envelope, events, state, evidenceHref }: PanelProps) {
  const model = selectScheduleRiskPanel(envelope, events, state);
  const [activeTab, setActiveTab] = useState<string>(initialTab);

  const validTabs = new Set(["schedule", ...model.items.map((i) => i.itemId)]);
  const selectedTab = validTabs.has(activeTab) ? activeTab : "schedule";
  const visibleItems =
    selectedTab === "schedule"
      ? model.items
      : model.items.filter((i) => i.itemId === selectedTab);

  const visibleLinks =
    selectedTab === "schedule"
      ? model.links
      : model.links.filter((l) => l.itemId === selectedTab);

  const visibleScenarios =
    selectedTab === "schedule"
      ? model.scenarios
      : model.scenarios.filter((s) => s.itemId === selectedTab);

  const handleConfirmLink = async (openItemId: string, decision: LinkConfirmationDecision) => {
    const res = await postControl({
      command: "answer_open_item",
      run_id: envelope.run.run_id,
      args: { open_item_id: openItemId, answer: decision as unknown as Record<string, unknown> },
    });
    if (res.state !== "applied") {
      throw new Error(res.reason || "Link confirmation rejected by coordinator");
    }
  };

  return (
    <div className="sr-panel" data-testid="schedule-risk-panel">
      <div className="sp-kpi-row">
        {model.items.map((item) => (
          <button
            key={item.itemId}
            type="button"
            className="sp-pill-btn"
            data-testid={`risk-chip-${item.itemId}`}
            onClick={() => setActiveTab(item.itemId)}
          >
            <span className="mono">{item.itemId}</span>
            <StatusChip
              status={
                item.stale
                  ? "stale"
                  : item.riskClass === "can_delay_finish"
                    ? "blocking"
                    : item.riskClass === "watch"
                      ? "review"
                      : item.riskClass === "no_impact_current_logic"
                        ? "complete"
                        : "abstained"
              }
              label={item.stale ? `${item.riskClass ?? "pending"} (stale)` : (item.riskClass ?? "pending")}
            />
            {item.decisionDate && <span className="note mono">act by {item.decisionDate}</span>}
          </button>
        ))}
      </div>

      {model.gates.length > 0 && (
        <div className="sp-ribbon" aria-label="Schedule risk gates fired">
          {model.gates.map((g) => (
            <StatusChip
              key={`${g.seq}-${g.ruleId}`}
              status={
                g.effect === "blocked"
                  ? "blocking"
                  : g.effect === "needs_human" || g.effect === "partial"
                    ? "review"
                    : "abstained"
              }
              label={`${g.ruleId}: ${g.effect}`}
            />
          ))}
        </div>
      )}

      <div className="sr-tabs" role="tablist" aria-label="Schedule views">
        <button
          type="button"
          role="tab"
          aria-selected={selectedTab === "schedule"}
          className="sr-tab"
          onClick={() => setActiveTab("schedule")}
        >
          Schedule
        </button>
        {model.items.map((item) => (
          <button
            key={item.itemId}
            type="button"
            role="tab"
            aria-selected={selectedTab === item.itemId}
            className="sr-tab mono"
            onClick={() => setActiveTab(item.itemId)}
          >
            {item.itemId}
          </button>
        ))}
      </div>

      {selectedTab === "schedule" && (
        <>
          <HealthStrip health={model.health} checks={model.checks} evidenceHref={evidenceHref} />
          <CrossCheckDiff rows={model.crossChecks} />
          <SraChart analyses={model.riskAnalyses} />
        </>
      )}

      <DeliveryGantt items={visibleItems} evidenceHref={evidenceHref} />

      <DrivingPathGraph
        items={visibleItems}
        cycles={model.cycles}
        traceSummaries={model.traceSummaries}
        projectFinishRef={model.scheduleRead?.project_finish_ref}
      />

      <LinkTable links={visibleLinks} onConfirmLink={handleConfirmLink} />

      <ScenarioMatrix scenarios={visibleScenarios} />
    </div>
  );
}

export default DeliveryRiskPanel;
