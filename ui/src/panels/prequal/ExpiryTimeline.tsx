/** Expiry timeline highlighting expirations before package milestones. */
import Link from "next/link";
import { StatusChip } from "@/components/StatusChip";
import type { PqExpiryItem } from "./selectors";

export function ExpiryTimeline({ items }: { items: PqExpiryItem[] }) {
  if (items.length === 0) return null;
  return (
    <section className="card" data-testid="pq-expiry-timeline">
      <h4>Policy & Certificate Expiry Timeline</h4>
      <ul>
        {items.map((item) => (
          <li key={`${item.findingId}-${item.milestoneLabel ?? "date"}`}>
            <StatusChip
              status={item.beforeMilestone ? "blocked" : "info"}
              label={
                item.beforeMilestone
                  ? `expires ${item.expiresOn} before ${item.milestoneLabel ?? "milestone"}`
                  : `valid thru ${item.expiresOn}`
              }
            />
            <span> — {item.companyId} ({item.criterionId})</span>
            {item.href && <Link href={item.href}> cite</Link>}
          </li>
        ))}
      </ul>
    </section>
  );
}
