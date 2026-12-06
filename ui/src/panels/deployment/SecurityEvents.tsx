"use client";
/**
 * Security events (§P.9): `canary_detected`, `secret_pattern_detected` and `anomaly_flag` findings
 * (ids and counts only, never a canary string or a match) and the open `POLICY_DECISION_NEEDED`
 * items. Clearing goes through the item's answer form by a named human (`answer_open_item`), a
 * control the coordinator does not serve yet, so the button says so.
 */
import { Hand } from "lucide-react";
import { useState } from "react";
import { NotServed } from "@/components/Notices";
import { StatusChip } from "@/components/StatusChip";
import type { AnomalyFlagPayload, CanaryDetectedPayload, OpenItem, SecretPatternDetectedPayload } from "@/contract";
import { SERVED_COMMANDS } from "@/lib/api";
import { shown, words, type SecurityPayload, type SecurityType, type Typed } from "./selectors";

function detail(type: SecurityType, p: SecurityPayload): string {
  if (type === "canary_detected") {
    const c = p as CanaryDetectedPayload;
    return `${c.canary_set_id} / ${c.canary_id}: home ${c.home_scope_id}, found in ${c.found_scope_id} (${c.locations.map((l) => `${l.location_kind} ${l.location_ref} ×${l.count}`).join(", ")})`;
  }
  if (type === "secret_pattern_detected") {
    const s = p as SecretPatternDetectedPayload;
    return `${s.pattern_id} (${s.locations.map((l) => `${l.location_kind} ${l.location_ref} ×${l.count}`).join(", ")})`;
  }
  const a = p as AnomalyFlagPayload;
  return `${a.caller} ${words(a.anomaly_kind)}: observed ${shown(a.observed)}, limit ${shown(a.limit)}${a.destination ? `, ${a.destination}` : ""}`;
}

export function SecurityEvents({
  rows,
  items,
  itemState = () => "open",
}: {
  rows: (Typed<SecurityPayload> & { type: SecurityType })[];
  items: OpenItem[];
  /** The item's state as the run's folded events say (`open` until an answer event arrives). */
  itemState?: (openItemId: string) => string;
}) {
  const [clearing, setClearing] = useState<string | null>(null);
  const served = SERVED_COMMANDS.has("answer_open_item");
  return (
    <section className="side-card" data-testid="dp-security" aria-label="Security events">
      <h3>Security events</h3>
      {rows.length === 0 && items.length === 0 && <p className="note">No security finding or policy item in the results in view.</p>}
      <ul className="stack">
        {rows.map((r) => (
          <li key={r.finding.finding_id} data-testid={`dp-sec-${r.finding.finding_id}`}>
            <StatusChip status={r.finding.severity} /> <strong>{words(r.type)}</strong> <span className="mono">{detail(r.type, r.payload)}</span>
          </li>
        ))}
        {items.map((o) => (
          <li key={o.open_item_id} data-testid={`dp-item-${o.open_item_id}`}>
            <StatusChip status={itemState(o.open_item_id)} /> <span className="mono">{o.open_item_id}</span> {o.question} <span className="note">({o.owner_role})</span>{" "}
            <button type="button" className="btn" onClick={() => setClearing(o.open_item_id)}>
              <Hand size={14} aria-hidden="true" /> Clear
            </button>
            {clearing === o.open_item_id && !served && <NotServed what="Answering an open item (answer_open_item)" route="POST /v1/controls answer_open_item" />}
          </li>
        ))}
      </ul>
    </section>
  );
}
