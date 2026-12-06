"use client";
/** Lead Time specialist console panel (DOC3-LT §P.9): itemized tabs over recorded estimates. */
import { useState } from "react";
import type { PanelProps } from "@/panels/types";
import { BadgePair } from "./BadgePair";
import { ClockTable } from "./ClockTable";
import { DedupeGraph } from "./DedupeGraph";
import { EvidenceScatter } from "./EvidenceScatter";
import { ExpertForm } from "./ExpertForm";
import { NeedbyRibbon } from "./NeedbyRibbon";
import { PoolStrip } from "./PoolStrip";
import { StageWaterfall } from "./StageWaterfall";
import { selectExpertItems, selectLeadTimeTabs } from "./selectors";

export default function LeadTimePanel({ envelope, events, evidenceHref }: PanelProps) {
  const tabs = selectLeadTimeTabs(envelope, events, evidenceHref);
  const expertItems = selectExpertItems(envelope);
  const [selected, setSelected] = useState(0);
  const active = tabs[selected] ?? tabs[0];

  if (!active) {
    return (
      <section className="panel" data-testid="lt-panel">
        <ExpertForm items={expertItems} />
        <div className="empty">No lead-time estimates recorded in this envelope.</div>
      </section>
    );
  }

  return (
    <section className="panel" data-testid="lt-panel">
      {tabs.length > 1 && (
        <nav aria-label="Lead time item tabs" className="row">
          {tabs.map((tab, idx) => (
            <button
              key={tab.findingId}
              type="button"
              onClick={() => setSelected(idx)}
              aria-pressed={idx === selected}
            >
              {tab.itemId}
            </button>
          ))}
        </nav>
      )}
      <header className="panel-head">
        <h3>
          {active.itemId} — {active.classKey}
        </h3>
        <BadgePair tab={active} />
      </header>
      <PoolStrip tab={active} />
      <NeedbyRibbon tab={active} />
      <EvidenceScatter
        rows={active.evidenceRows}
        findingId={active.findingId}
        evidenceHref={evidenceHref}
      />
      <StageWaterfall
        stages={active.stages}
        findingId={active.findingId}
        evidenceHref={evidenceHref}
      />
      <ClockTable conversions={active.conversions} />
      <DedupeGraph rows={active.evidenceRows} evidenceCountUsed={active.evidenceCountUsed} />
      <ExpertForm items={expertItems} />
    </section>
  );
}
