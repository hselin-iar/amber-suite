import dynamic from "next/dynamic";
import { listenForKinds } from "@/lib/sse";
import { definePanel, type PanelEntry, type PanelProps, type SpecialistId } from "./types";

const CompliancePanel = dynamic<PanelProps>(() => import("./compliance/Panel"), { ssr: false });
const DeliveryRiskPanel = dynamic<PanelProps>(() => import("./schedule_risk/Panel"), { ssr: false });
const LevelingPanel = dynamic<PanelProps>(() => import("./bid_leveling/Panel"), { ssr: false });

/**
 * Specialist panels mounted in `/runs/[id]` (Track B panels registered one line each).
 */
export const PANELS: readonly PanelEntry[] = [
  definePanel({ specialist: "spec_submittal_compliance", title: "Compliance matrix", component: CompliancePanel }),
  definePanel({ specialist: "schedule_delivery_risk", title: "Schedule & delivery risk", component: DeliveryRiskPanel, domainEvents: ["cpm_crosscheck"] }),
  definePanel({ specialist: "bid_leveling", title: "Leveling grid", component: LevelingPanel, domainEvents: ["isolation_check"] }),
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
