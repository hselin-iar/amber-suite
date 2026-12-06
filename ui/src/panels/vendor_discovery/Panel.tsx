"use client";
/** Vendor Discovery console panel (DOC3-VD §P.9): shortlist, receipts, leads, map, funnel, pairs. */
import { useState } from "react";
import type { PanelProps } from "@/panels/types";
import { StatusChip } from "@/components/StatusChip";
import { ChannelFunnel } from "./ChannelFunnel";
import { CoverageStrip } from "./CoverageStrip";
import { DiscoveryMap } from "./DiscoveryMap";
import { DuplicatePairView } from "./DuplicatePairView";
import { LeadsTray } from "./LeadsTray";
import { ReceiptDrawer } from "./ReceiptDrawer";
import { ShortlistTable } from "./ShortlistTable";
import { selectVendorDiscoveryModel, type VdShortlistRow } from "./selectors";

export default function VendorDiscoveryPanel({ envelope, events, evidenceHref }: PanelProps) {
  const model = selectVendorDiscoveryModel(envelope, events, evidenceHref);
  const [selected, setSelected] = useState<VdShortlistRow | null>(null);
  const active = selected ?? model.shortlist[0] ?? null;

  return (
    <section className="panel" data-testid="vd-panel">
      {model.staleFindingIds.length > 0 && (
        <div className="row" data-testid="vd-freshness-events">
          {model.staleFindingIds.map((id) => (
            <StatusChip key={id} status="stale" label={`finding.stale ${id}`} />
          ))}
          {model.redirectedIds.map((oldId) => (
            <StatusChip key={`red-${oldId}`} status="superseded" label={`entity_redirect ${oldId}`} />
          ))}
        </div>
      )}
      <CoverageStrip notes={model.coverageNotes} />
      <ShortlistTable rows={model.shortlist} onSelect={setSelected} />
      <ReceiptDrawer row={active} />
      <DiscoveryMap rows={model.shortlist} />
      <ChannelFunnel stats={model.channelStats} />
      <DuplicatePairView pairs={model.duplicates} />
      <LeadsTray items={model.leadsTray} />
      <footer className="note" data-testid="vd-attribution">
        Sources: {model.attributions.join(" · ")}
      </footer>
    </section>
  );
}
