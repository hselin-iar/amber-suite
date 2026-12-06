"use client";

import { useMemo, useState } from "react";
import { createColumnHelper, flexRender, tableFeatures, useTable } from "@tanstack/react-table";
import { StatusChip } from "@/components/StatusChip";
import type { LinkConfirmationDecision } from "@/contract";
import type { LinkRowModel } from "./selectors";

export interface LinkTableProps {
  links: LinkRowModel[];
  onConfirmLink?: (openItemId: string, decision: LinkConfirmationDecision) => Promise<void> | void;
}

const features = tableFeatures({});

type LinkConfirmState =
  | { status: "pending"; activity: string }
  | { status: "confirmed"; activity: string }
  | { status: "failed"; activity: string; error: string };

export function LinkTable({ links, onConfirmLink }: LinkTableProps) {
  const [selectedRowKey, setSelectedRowKey] = useState<string | null>(null);
  const [chosenActivity, setChosenActivity] = useState("");
  const [rationale, setRationale] = useState("");
  const [submissions, setSubmissions] = useState<Record<string, LinkConfirmState>>({});
  const [submitError, setSubmitError] = useState<string | null>(null);

  const columns = useMemo(() => {
    const h = createColumnHelper<typeof features, LinkRowModel>();
    return h.columns([
      h.accessor("itemId", {
        header: "Item",
        cell: (c) => <span className="mono">{c.getValue()}</span>,
      }),
      h.accessor("chainStage", {
        header: "Stage",
        cell: (c) => <span className="mono">{c.getValue()}</span>,
      }),
      h.accessor("activityRef", {
        header: "Activity",
        cell: (c) => <span className="mono">{c.getValue() ?? "unlinked"}</span>,
      }),
      h.accessor("linkBasis", { header: "Basis" }),
      h.accessor("linkStatus", {
        header: "Status",
        cell: (c) => {
          const r = c.row.original;
          const sub = submissions[r.key];
          if (sub?.status === "pending") {
            return <StatusChip status="pending" label={`pending (${sub.activity})`} />;
          }
          if (sub?.status === "confirmed") {
            return <StatusChip status="answered" label={`confirmed (${sub.activity})`} />;
          }
          if (sub?.status === "failed") {
            return <StatusChip status="blocking" label={`failed (${sub.activity})`} />;
          }
          return (
            <StatusChip
              status={r.linkStatus === "unlinked" ? "blocked" : r.weak ? "review" : "complete"}
              label={r.weak ? `${r.linkStatus} (weak)` : r.linkStatus}
            />
          );
        },
      }),
      h.display({
        id: "alternates",
        header: "Alternates / Action",
        cell: (c) => {
          const r = c.row.original;
          const sub = submissions[r.key];
          return (
            <div className="sp-kpi-row">
              {r.alternates.length > 0 && <span className="note mono">{r.alternates.join(", ")}</span>}
              {r.weak && (
                <button
                  type="button"
                  className="btn"
                  data-testid={`confirm-link-btn-${r.itemId}`}
                  disabled={sub?.status === "pending"}
                  onClick={() => {
                    setSelectedRowKey(r.key);
                    setChosenActivity(r.activityRef ?? r.alternates[0] ?? "");
                    setSubmitError(null);
                  }}
                >
                  Confirm link
                </button>
              )}
              {sub?.status === "failed" && <span className="note">{sub.error}</span>}
            </div>
          );
        },
      }),
    ]);
  }, [submissions]);

  const table = useTable({ features, columns, data: links });
  const activeRow = links.find((l) => l.key === selectedRowKey) ?? null;

  return (
    <section className="sr-card" aria-label="Schedule links">
      <div className="sr-head">
        <h3>Procurement item links</h3>
        <span className="note">Weak or unconfirmed links shaded amber</span>
      </div>
      {links.length === 0 ? (
        <p className="note">No item links recorded.</p>
      ) : (
        <div className="ledger-scroll">
          <table className="ledger">
            <thead>
              {table.getHeaderGroups().map((hg) => (
                <tr key={hg.id}>
                  {hg.headers.map((h) => (
                    <th key={h.id}>
                      {flexRender(h.column.columnDef.header, h.getContext())}
                    </th>
                  ))}
                </tr>
              ))}
            </thead>
            <tbody>
              {table.getRowModel().rows.map((row) => (
                <tr key={row.id} className={row.original.weak ? "sr-row-weak" : undefined}>
                  {row.getAllCells().map((cell) => (
                    <td key={cell.id}>
                      {flexRender(cell.column.columnDef.cell, cell.getContext())}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {activeRow && (
        <form
          className="sp-quote-box"
          data-testid="confirm-link-form"
          onSubmit={async (ev) => {
            ev.preventDefault();
            const openItemId = activeRow.openItem?.open_item_id;
            const scheduleVersionId = activeRow.scheduleVersionId;
            if (!openItemId || !scheduleVersionId || !onConfirmLink) {
              const reason = !openItemId
                ? "No LINK_UNCONFIRMED open item from server."
                : !scheduleVersionId
                  ? "No schedule_version_id recorded on envelope."
                  : "Link confirmation handler unavailable.";
              setSubmitError(reason);
              setSubmissions((prev) => ({
                ...prev,
                [activeRow.key]: { status: "failed", activity: chosenActivity, error: reason },
              }));
              return;
            }
            const rowKey = activeRow.key;
            const activity = chosenActivity;
            const payload: LinkConfirmationDecision = {
              item_id: activeRow.itemId,
              chain_stage: activeRow.chainStage as LinkConfirmationDecision["chain_stage"],
              activity_ref: activity,
              schedule_version_id: scheduleVersionId,
              rationale: rationale || undefined,
            };
            setSubmitError(null);
            setSubmissions((prev) => ({ ...prev, [rowKey]: { status: "pending", activity } }));
            setSelectedRowKey(null);
            try {
              await Promise.resolve(onConfirmLink(openItemId, payload));
              setSubmissions((prev) => ({ ...prev, [rowKey]: { status: "confirmed", activity } }));
            } catch (err) {
              const msg = err instanceof Error ? err.message : "Confirmation failed";
              setSubmissions((prev) => ({ ...prev, [rowKey]: { status: "failed", activity, error: msg } }));
            }
          }}
        >
          <strong>Confirm link for {activeRow.itemId} ({activeRow.chainStage})</strong>
          {submitError && <p className="note" role="alert">{submitError}</p>}
          <label className="field">
            <span>Activity ref</span>
            <input
              className="input mono"
              required
              value={chosenActivity}
              onChange={(e) => setChosenActivity(e.target.value)}
            />
          </label>
          <label className="field">
            <span>Rationale</span>
            <input
              className="input"
              value={rationale}
              onChange={(e) => setRationale(e.target.value)}
            />
          </label>
          <div className="sp-kpi-row">
            <button type="submit" className="btn" data-variant="primary">
              Submit confirmation
            </button>
            <button type="button" className="btn" onClick={() => setSelectedRowKey(null)}>
              Cancel
            </button>
          </div>
        </form>
      )}
    </section>
  );
}
