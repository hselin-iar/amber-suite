/** Leads & holds tray displaying unranked leads, conflicts, inactive entities, and quarantines. */
import { StatusChip } from "@/components/StatusChip";
import type { VdLeadTrayItem } from "./selectors";

export function LeadsTray({ items }: { items: VdLeadTrayItem[] }) {
  if (items.length === 0) return null;
  return (
    <section className="card" data-testid="vd-leads-tray">
      <h4>Leads & Holds Tray</h4>
      <ul>
        {items.map((item) => (
          <li key={item.findingId} data-testid={`vd-tray-${item.findingId}`}>
            <StatusChip status={item.severity} label={item.type.replace("vendor_discovery.", "")} />
            {item.ruleIds.length > 0 && <span> [{item.ruleIds.join(", ")}]</span>}
            <span> {item.statement}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}
