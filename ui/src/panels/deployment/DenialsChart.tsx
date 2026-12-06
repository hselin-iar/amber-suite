"use client";
/**
 * Denials chart (§P.9): one bar per caller x rule, each the `counts_by_rule` entry an
 * `egress_blocked` finding carries (visx; Recharts is not a console dependency). Bar lengths are
 * layout only. A bar filters the decision stream; a red badge (icon + text) shows when the server
 * marked an egress finding blocking. `manifest_undeclared_call` findings are listed below.
 */
import { Group } from "@visx/group";
import { scaleLinear } from "@visx/scale";
import { OctagonX } from "lucide-react";
import type { Finding, ManifestUndeclaredCallPayload } from "@/contract";
import type { DenialBar, Typed } from "./selectors";

const BAR = 22;

export function DenialsChart({
  bars,
  undeclared,
  blocking,
  onSelect,
  width = 480,
}: {
  bars: DenialBar[];
  undeclared: Typed<ManifestUndeclaredCallPayload>[];
  blocking: Finding[];
  onSelect: (caller: string, ruleId: string) => void;
  width?: number;
}) {
  const label = 200;
  const max = Math.max(1, ...bars.map((b) => b.count));
  const x = scaleLinear<number>({ domain: [0, max], range: [0, width - label - 40] });
  return (
    <section className="side-card" data-testid="dp-denials" aria-label="Denials">
      <h3>
        Denials{" "}
        {blocking.length > 0 && (
          <span className="chip" data-tone="bad">
            <OctagonX size={13} aria-hidden="true" /> Blocking finding
          </span>
        )}
      </h3>
      {bars.length === 0 ? (
        <p className="note">No egress_blocked finding in the results in view.</p>
      ) : (
        <svg width="100%" viewBox={`0 0 ${width} ${bars.length * (BAR + 6)}`} role="group" aria-label="Blocked calls by caller and rule">
          {bars.map((b, i) => {
            const name = `${b.caller} ${b.rule_id}: ${b.count}`;
            return (
              <Group key={`${b.findingId}-${b.rule_id}`} top={i * (BAR + 6)}>
                <text x={0} y={BAR - 7} fontSize={12} fill="var(--ink)">{`${b.caller} · ${b.rule_id}`}</text>
                <rect
                  role="button"
                  tabIndex={0}
                  aria-label={name}
                  x={label}
                  y={0}
                  width={Math.max(2, x(b.count))}
                  height={BAR}
                  fill={b.severity === "blocking" ? "var(--bad-soft)" : "var(--warn-soft)"}
                  stroke="var(--rule-strong)"
                  onClick={() => onSelect(b.caller, b.rule_id)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") onSelect(b.caller, b.rule_id);
                  }}
                />
                <text x={label + Math.max(2, x(b.count)) + 6} y={BAR - 7} fontSize={12} fill="var(--ink)">{b.count}</text>
              </Group>
            );
          })}
        </svg>
      )}
      {undeclared.length > 0 && (
        <ul className="note" aria-label="Undeclared calls">
          {undeclared.map((u) => (
            <li key={u.finding.finding_id}>
              {u.payload.caller} · {u.payload.call_kind} → <span className="mono">{u.payload.destination}</span> ({u.payload.rule_id}, {u.payload.count}, seq {u.payload.first_seq}–{u.payload.last_seq})
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
