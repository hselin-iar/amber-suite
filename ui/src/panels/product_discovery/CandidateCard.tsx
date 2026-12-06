/** Candidate card displaying recorded identity/check status, printed sort key, and completeness. */
import { StatusChip } from "@/components/StatusChip";
import type { PdCandidateCardView } from "./selectors";

export function CandidateCard({ candidate }: { candidate: PdCandidateCardView }) {
  const complText =
    candidate.requiredEvidenced !== null && candidate.requiredTotal !== null
      ? `${candidate.requiredEvidenced}/${candidate.requiredTotal} evidenced`
      : "completeness pending";

  return (
    <article className="card" data-testid={`pd-candidate-${candidate.productId}`}>
      <header className="row">
        <strong>
          #{candidate.rankPosition} {candidate.makerEntityText} — {candidate.model}
          {candidate.variant ? ` (${candidate.variant})` : ""}
        </strong>
        <StatusChip status="info" label={candidate.identityStatus} />
        <StatusChip
          status={candidate.checkStatus === "COMPLIANCE_RESULT_LINKED" ? "complete" : "pending"}
          label={candidate.checkStatus}
        />
      </header>
      <div className="meta-row">
        <span>Completeness: {complText}</span>
        {candidate.listedAs && <span> | Shortlist: {candidate.listedAs}</span>}
        <span> | Sort Key: {candidate.sortKeyPrinted}</span>
        {candidate.complianceResultId && <span> | Compliance Result: {candidate.complianceResultId}</span>}
      </div>
    </article>
  );
}
