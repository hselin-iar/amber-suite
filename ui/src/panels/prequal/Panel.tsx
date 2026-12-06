"use client";
/** Pre-Qualification console panel (DOC3-PQ §P.9): PQC grid, screens, expiries, registry checks. */
import { useState } from "react";
import type { PanelProps } from "@/panels/types";
import { StatusChip } from "@/components/StatusChip";
import { CriteriaSetCard } from "./CriteriaSetCard";
import { ExpiryTimeline } from "./ExpiryTimeline";
import { PqcGrid } from "./PqcGrid";
import { RegistryPanel } from "./RegistryPanel";
import { ScreenChip } from "./ScreenChip";
import { StatedVsRecomputedStrip } from "./StatedVsRecomputedStrip";
import { selectPrequalModel } from "./selectors";

export default function PrequalPanel({ envelope, events, evidenceHref }: PanelProps) {
  const model = selectPrequalModel(envelope, events, evidenceHref);
  const [selectedCompany, setSelectedCompany] = useState<string | null>(null);
  const activeScreen = model.screens.find((s) => s.companyId === selectedCompany) ?? null;
  const missingSet = new Set(activeScreen?.missingItems ?? []);

  return (
    <section className="panel" data-testid="pq-panel">
      {model.staleFindingIds.length > 0 && (
        <div className="row" data-testid="pq-freshness-events">
          {model.staleFindingIds.map((id) => (
            <StatusChip key={`s-${id}`} status="stale" label={`finding.stale ${id}`} />
          ))}
          {model.recomputedFindingIds.map((id) => (
            <StatusChip key={`r-${id}`} status="complete" label={`finding.recomputed ${id}`} />
          ))}
        </div>
      )}
      <div className="row" data-testid="pq-screen-chips">
        {model.screens.map((sc) => (
          <ScreenChip
            key={sc.companyId}
            screen={sc}
            active={selectedCompany === sc.companyId}
            onToggle={() =>
              setSelectedCompany((prev) => (prev === sc.companyId ? null : sc.companyId))
            }
          />
        ))}
      </div>
      <PqcGrid
        rows={model.criteriaRows}
        highlightedCompanyId={selectedCompany}
        missingCriteria={missingSet}
      />
      <ExpiryTimeline items={model.expiries} />
      <StatedVsRecomputedStrip rows={model.statedVsRecomputed} />
      <RegistryPanel rows={model.registryRows} />
      <CriteriaSetCard
        criteriaBuiltCount={model.criteriaBuiltCount}
        dependsOnRefs={model.dependsOnRefs}
      />
    </section>
  );
}
