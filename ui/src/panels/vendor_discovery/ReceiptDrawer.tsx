/** Receipt drawer listing fetch_receipt_ids and flagging any candidate lacking a receipt. */
import Link from "next/link";
import { StatusChip } from "@/components/StatusChip";
import type { VdShortlistRow } from "./selectors";

export function ReceiptDrawer({ row }: { row: VdShortlistRow | null }) {
  if (!row) return null;
  const missingReceipt = row.fetchReceiptIds.length === 0;
  return (
    <aside className="card" data-testid="vd-receipt-drawer">
      <h4>Receipt Drawer — {row.legalName}</h4>
      {missingReceipt ? (
        <StatusChip status="error" label="Receipt invariant error: no fetch_receipt_ids recorded" />
      ) : (
        <p>Receipts: {row.fetchReceiptIds.join(", ")}</p>
      )}
      {row.href && <Link href={row.href}>Inspect stored snapshot text</Link>}
    </aside>
  );
}
