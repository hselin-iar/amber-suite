/**
 * Panel registry: ONE line per specialist panel (shared line; each panel's track adds its own,
 * Nilesh merges). Panels live in `ui/src/panels/<specialist>/` and are built by their tracks
 * (B9, C11, A10 reviewer, A13 deployment). Lazy-load the component so a panel's libraries stay in
 * its own chunk, for example:
 *
 *   definePanel({ specialist: "lead_time_prediction", title: "Lead time", component: lazy(() => import("./lead_time/Panel")), domainEvents: [] }),
 */
import dynamic from "next/dynamic";
import { lazy } from "react";
import { listenForKinds } from "@/lib/sse";
import { definePanel, type PanelEntry, type PanelProps, type SpecialistId } from "./types";

const CompliancePanel = dynamic<PanelProps>(() => import("./compliance/Panel"), { ssr: false });
const DeliveryRiskPanel = dynamic<PanelProps>(() => import("./schedule_risk/Panel"), { ssr: false });
const LevelingPanel = dynamic<PanelProps>(() => import("./bid_leveling/Panel"), { ssr: false });

/**
 * Specialist panels mounted in `/runs/[id]` (Track B panels registered one line each).
 */
export const PANELS: readonly PanelEntry[] = [
  definePanel({ specialist: "reviewer_challenger", title: "Reviewer challenges", component: lazy(() => import("./reviewer/ReviewerPanel")), domainEvents: [] }),
  definePanel({ specialist: "private_deployment", title: "Egress & profile", component: lazy(() => import("./deployment/DeploymentPanel")), domainEvents: [] }),
  definePanel({ specialist: "spec_submittal_compliance", title: "Compliance matrix", component: CompliancePanel }),
  definePanel({ specialist: "schedule_delivery_risk", title: "Schedule & delivery risk", component: DeliveryRiskPanel, domainEvents: ["cpm_crosscheck"] }),
  definePanel({ specialist: "bid_leveling", title: "Leveling grid", component: LevelingPanel, domainEvents: ["isolation_check"] }),
  definePanel({ specialist: "lead_time_prediction", title: "Lead time", component: lazy(() => import("./lead_time/Panel")), domainEvents: [] }),
  definePanel({ specialist: "product_discovery", title: "Discovery candidates", component: lazy(() => import("./product_discovery/Panel")), domainEvents: ["candidate_verification"] }),
  definePanel({ specialist: "vendor_discovery", title: "Vendor discovery", component: lazy(() => import("./vendor_discovery/Panel")), domainEvents: ["channel_stats", "candidate_verdict"] }),
  definePanel({ specialist: "vendor_prequalification", title: "Pre-qualification", component: lazy(() => import("./prequal/Panel")), domainEvents: [] }),
];

listenForKinds(domainKinds(PANELS));

export function panelFor(specialist: string): PanelEntry | undefined {
  return PANELS.find((p) => p.specialist === specialist);
}

/** Wire kinds of every registered domain event: `domain.<specialist_id>.<short key>`. */
export function domainKinds(panels: readonly PanelEntry[] = PANELS): string[] {
  return panels.flatMap((p) => (p.domainEvents ?? []).map((k) => `domain.${p.specialist}.${k}`));
}

export { definePanel };
export type { PanelEntry, PanelProps, SpecialistId };
