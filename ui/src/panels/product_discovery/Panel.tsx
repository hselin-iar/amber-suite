"use client";
/** Product Discovery panel (DOC3-PD §P.9): candidates, matrix, receipts, funnel, and clauses. */
import type { PanelProps } from "@/panels/types";
import { StatusChip } from "@/components/StatusChip";
import { CandidateCard } from "./CandidateCard";
import { ClauseCard } from "./ClauseCard";
import { ComparisonMatrix } from "./ComparisonMatrix";
import { LookupsList } from "./LookupsList";
import { ReceiptLedger } from "./ReceiptLedger";
import { SearchFunnel } from "./SearchFunnel";
import { selectProductDiscoveryModel } from "./selectors";

export default function ProductDiscoveryPanel({ envelope, events, evidenceHref }: PanelProps) {
  const model = selectProductDiscoveryModel(envelope, events, evidenceHref);
  return (
    <section className="panel" data-testid="pd-panel">
      {model.staleFindingIds.length > 0 && (
        <div className="row" data-testid="pd-freshness-events">
          {model.staleFindingIds.map((id) => (
            <StatusChip key={`s-${id}`} status="stale" label={`finding.stale ${id}`} />
          ))}
          {model.recomputedFindingIds.map((id) => (
            <StatusChip key={`r-${id}`} status="complete" label={`finding.recomputed ${id}`} />
          ))}
        </div>
      )}
      <ClauseCard clauses={model.clauses} />
      <ComparisonMatrix model={model} />
      <div className="card-grid" data-testid="pd-candidate-cards">
        {model.candidates.map((cand) => (
          <CandidateCard key={cand.productId} candidate={cand} />
        ))}
      </div>
      <SearchFunnel stages={model.funnel} />
      <ReceiptLedger rows={model.verifications} />
      <LookupsList lookups={model.lookups} />
    </section>
  );
}
