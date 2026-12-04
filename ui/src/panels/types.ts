/**
 * The contract between the console shell (Track A) and the specialist panels (Tracks B and C).
 *
 * A panel is a React component that renders one specialist's envelope (findings, payloads,
 * evidence) and its run events, and computes no domain value (DOC3-overall §3.11). It mounts in
 * `/runs/[id]` under the envelope's `specialist.id`. It may use the shared components
 * (`EvidenceViewer`, `NeedsYouInbox`, `LevelingGrid`, `DeliveryBands`, `ComplianceMatrix`,
 * `TraceTimeline`, `CompareView`) and link any value to its evidence with `evidenceHref`.
 */
import type { ComponentType } from "react";
import type { Envelope, RunEvent, SpecialistRef } from "@/contract";
import type { RunState } from "@/lib/reducer";

export type SpecialistId = SpecialistRef["id"];

export interface PanelProps {
  /** The specialist's stored result (`GET /v1/results/{id}`). */
  envelope: Envelope;
  /** Every event of the run this result belongs to, in seq order (live). */
  events: RunEvent[];
  /** The run's folded state (lib/reducer.ts). */
  state: RunState;
  /** Deep link to the evidence viewer for one of this envelope's evidence ids. */
  evidenceHref: (evidenceId: string, findingId?: string) => string | null;
  /**
   * Every stored result of this run the page has read, this envelope included, for a panel that
   * shows findings of another result (the reviewer's targets and their `dispute_state`).
   */
  runEnvelopes?: Envelope[];
}

export interface PanelEntry {
  specialist: SpecialistId;
  title: string;
  component: ComponentType<PanelProps>;
  /** SHORT domain event keys (`DOMAIN_EVENTS`); the registry adds `domain.<specialist>.`. */
  domainEvents?: readonly string[];
}

export function definePanel(entry: PanelEntry): PanelEntry {
  return entry;
}
