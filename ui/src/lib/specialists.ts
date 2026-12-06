/**
 * Display names for the specialist ids the contract defines (`SpecialistRef.id`), and the paint a
 * specialist keeps. Naming only: which specialists a run used, and what they did, comes from the
 * recorded plan and events, never from this table.
 */
import { preferredPaint, type Paint } from "./plan-lines";

const LABEL: Record<string, string> = {
  bid_leveling: "Bid leveling",
  spec_submittal_compliance: "Spec & submittal compliance",
  schedule_delivery_risk: "Schedule & delivery risk",
  lead_time_prediction: "Lead time",
  product_discovery: "Product discovery",
  vendor_discovery: "Vendor discovery",
  vendor_prequalification: "Vendor prequalification",
  reviewer_challenger: "Reviewer",
  private_deployment: "Private deployment",
};

/** The contract's nine specialist ids, in the order the console lists them. */
export const SPECIALIST_IDS = Object.keys(LABEL);

export function specialistLabel(id: string | null | undefined): string {
  if (!id) return "unnamed";
  return LABEL[id] ?? id.replace(/_/g, " ");
}

export function specialistPaint(id: string | null | undefined): Paint {
  return (id && preferredPaint(id)) || "blue";
}

/** `bid_leveling.level_bids` -> `level_bids` */
export function toolShort(tool: string | null | undefined): string {
  if (!tool) return "";
  const at = tool.lastIndexOf(".");
  return at >= 0 ? tool.slice(at + 1) : tool;
}
