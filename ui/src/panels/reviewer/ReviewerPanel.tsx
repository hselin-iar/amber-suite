"use client";
/**
 * "Reviewer challenges" panel (DOC3-reviewer_challenger §P.9): the coverage bar, the challenge
 * list, the why-challenged drawer, the disagreement view, the heterogeneity badge and the health
 * tile, over the reviewer's envelope, the run's other stored results (its targets) and the run's
 * events. Reshaping lives in `selectors.ts`; nothing here computes a verdict, count or rate.
 */
import { useMemo, useState } from "react";
import type { PanelProps } from "@/panels/types";
import { runHref } from "@/lib/links";
import { ChallengeList } from "./ChallengeList";
import { CoverageBar } from "./CoverageBar";
import { DisagreementView } from "./DisagreementView";
import { HeterogeneityBadge } from "./HeterogeneityBadge";
import { ReviewerHealthTile } from "./ReviewerHealthTile";
import { WhyChallengedDrawer } from "./WhyChallengedDrawer";
import {
  challengeRows,
  coverageSegments,
  disagreementRows,
  healthRow,
  reviewerCallCosts,
  runModels,
  targetEvents,
  type ReviewFindingType,
} from "./selectors";
import "./reviewer.css";

export function ReviewerPanel({ envelope, events, state, evidenceHref, runEnvelopes }: PanelProps) {
  const rows = useMemo(() => challengeRows(envelope, runEnvelopes ?? [envelope], state), [envelope, runEnvelopes, state]);
  const [filter, setFilter] = useState<ReviewFindingType | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const shown = filter ? rows.filter((r) => r.type === filter) : rows;
  const current = rows.find((r) => r.finding.finding_id === selected) ?? null;
  const models = useMemo(() => runModels(events), [events]);
  const runId = envelope.run.run_id;
  const recorded = new Set(rows.flatMap((r) => (r.payload.heterogeneity ? [r.payload.heterogeneity] : [])));
  const heterogeneity = recorded.size > 1 ? "mixed" : ([...recorded][0] ?? null);
  const targetIds = new Set(rows.flatMap((r) => r.targets.map((t) => t.findingId)));
  const after = current
    ? current.targets.flatMap((t) => targetEvents(events, t.findingId, current.openItems.map((o) => o.open_item_id)))
    : [];

  return (
    <div className="rv-panel" data-testid="reviewer-panel">
      <div className="rv-head">
        <HeterogeneityBadge
          value={current ? current.payload.heterogeneity : heterogeneity}
          reviewer={models.reviewer}
          producers={models.producers}
        />
        {envelope.run.reviewer_same_family && <span className="chip" data-tone="warn">Reviewer shares the producer&apos;s model family</span>}
      </div>
      <CoverageBar segments={coverageSegments(rows)} targets={targetIds.size} filter={filter} onFilter={setFilter} />
      <ChallengeList rows={shown} selected={selected} onSelect={setSelected} />
      {current && (
        <WhyChallengedDrawer row={current} runId={runId} reviewerHref={evidenceHref} onClose={() => setSelected(null)} />
      )}
      {after.length > 0 && (
        <ul className="note" aria-label="After the review">
          {after.map((e) => (
            <li key={e.seq} data-kind={e.kind}>
              {e.kind === "decision.recorded" ? "Decision recorded" : "Target recomputed"} <span className="mono">#{e.seq}</span>
            </li>
          ))}
        </ul>
      )}
      <DisagreementView rows={disagreementRows(rows, events)} itemHref={(id) => `${runHref(runId)}?item=${encodeURIComponent(id)}#open-items`} />
      <ReviewerHealthTile health={healthRow(envelope)} costs={reviewerCallCosts(events)} />
    </div>
  );
}

export default ReviewerPanel;
