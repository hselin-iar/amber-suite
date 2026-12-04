/**
 * Panel registry: ONE line per specialist panel (shared line; each panel's track adds its own,
 * Nilesh merges). Panels live in `ui/src/panels/<specialist>/` and are built by their tracks
 * (B9, C11, A10 reviewer, A13 deployment). Lazy-load the component so a panel's libraries stay in
 * its own chunk, for example:
 *
 *   definePanel({ specialist: "lead_time_prediction", title: "Lead time", component: lazy(() => import("./lead_time/Panel")), domainEvents: [] }),
 */
import { lazy } from "react";
import { definePanel, type PanelEntry, type SpecialistId } from "./types";

export const PANELS: readonly PanelEntry[] = [
  // one line per panel, e.g. definePanel({ ... }),
  definePanel({ specialist: "reviewer_challenger", title: "Reviewer challenges", component: lazy(() => import("./reviewer/ReviewerPanel")), domainEvents: [] }),
  definePanel({ specialist: "lead_time_prediction", title: "Lead time", component: lazy(() => import("./lead_time/Panel")), domainEvents: [] }),
  definePanel({ specialist: "product_discovery", title: "Discovery candidates", component: lazy(() => import("./product_discovery/Panel")), domainEvents: ["candidate_verification"] }),
  definePanel({ specialist: "vendor_discovery", title: "Vendor discovery", component: lazy(() => import("./vendor_discovery/Panel")), domainEvents: ["channel_stats", "candidate_verdict"] }),
  definePanel({ specialist: "vendor_prequalification", title: "Pre-qualification", component: lazy(() => import("./prequal/Panel")), domainEvents: [] }),
];

export function panelFor(specialist: string): PanelEntry | undefined {
  return PANELS.find((p) => p.specialist === specialist);
}

/** Wire kinds of every registered domain event: `domain.<specialist_id>.<short key>`. */
export function domainKinds(panels: readonly PanelEntry[] = PANELS): string[] {
  return panels.flatMap((p) => (p.domainEvents ?? []).map((k) => `domain.${p.specialist}.${k}`));
}

export { definePanel };
export type { PanelEntry, SpecialistId };
