"use client";
/**
 * An agent in the working log. A tool call is one line; an agent is a workspace of its own: its
 * sigil and name, how it stands, and everything it did drawn on one time scale. Opening it steps
 * inside. Display only: the caller supplies what was recorded.
 */
import {
  BadgeCheck, Bot, Building2, CalendarClock, ChevronRight, ClipboardCheck, Layers, PackageSearch, Scale,
  SearchCheck, Server, Timer, type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { useState, type ReactNode } from "react";
import { StatusChip } from "@/components/StatusChip";
import { LANES, type Mark } from "@/lib/agent-run";

const SIGIL: Record<string, LucideIcon> = {
  bid_leveling: Scale,
  spec_submittal_compliance: ClipboardCheck,
  schedule_delivery_risk: CalendarClock,
  lead_time_prediction: Timer,
  product_discovery: PackageSearch,
  vendor_discovery: Building2,
  vendor_prequalification: BadgeCheck,
  reviewer_challenger: SearchCheck,
  private_deployment: Server,
  suite: Layers,
};

export interface AgentCardProps {
  name: string;
  /** specialist or role id: picks the sigil */
  specialist: string | null;
  kind: string;
  running: boolean;
  /** a status key StatusChip knows */
  status: string;
  time: string;
  /** one line under the name: what it is doing, or what it came back with */
  line: string;
  marks?: Mark[];
  /** what the two ends of the time scale are */
  axis?: [string, string];
  markHref?: (seq: number) => string;
  /** the inside; mounted only while open */
  children?: ReactNode;
}

/** The whole run as a small waveform on the closed card: taller for heavier work, one time scale. */
function Wave({ marks }: { marks: Mark[] }) {
  return (
    <span className="agent-wave" aria-hidden="true">
      {marks.map((m, i) => (
        <span key={`${m.seq}-${i}`} data-lane={m.lane} data-tone={m.tone} style={{ left: `min(${m.left}%, calc(100% - 2px))` }} />
      ))}
    </span>
  );
}

/** The same marks opened out into one lane per kind of work. The steps list is the keyboard path. */
function Lanes({ marks, axis, href }: { marks: Mark[]; axis?: [string, string]; href?: (seq: number) => string }) {
  return (
    <div className="agent-lanes" role="group" aria-label={`Timeline of ${marks.length} recorded actions`}>
      {LANES.map(([lane, word]) => {
        const own = marks.filter((m) => m.lane === lane);
        return (
          <div key={lane} className="agent-lane" data-empty={own.length === 0 || undefined}>
            <span className="agent-lane-name">
              {word} <span className="tabular-nums">{own.length}</span>
            </span>
            <span className="agent-track">
              {own.map((m, i) => {
                const props = {
                  className: "agent-mark",
                  "data-lane": m.lane,
                  "data-tone": m.tone,
                  title: m.label,
                  style: { left: `${m.left}%`, width: `${m.width}%` },
                };
                return href ? (
                  <Link key={`${m.seq}-${i}`} {...props} href={href(m.seq)} tabIndex={-1} aria-label={m.label} />
                ) : (
                  <span key={`${m.seq}-${i}`} {...props} />
                );
              })}
            </span>
          </div>
        );
      })}
      {axis && (
        <div className="agent-axis" aria-hidden="true">
          <span>{axis[0]}</span>
          <span>{axis[1]}</span>
        </div>
      )}
    </div>
  );
}

export function AgentCard(p: AgentCardProps) {
  const [open, setOpen] = useState(false);
  const Sigil = SIGIL[p.specialist ?? ""] ?? Bot;
  const marks = p.marks ?? [];
  return (
    <details
      className="agent"
      data-running={p.running || undefined}
      onToggle={(e) => setOpen(e.currentTarget.open)}
    >
      <summary className="agent-face">
        <span className="agent-sigil">
          <Sigil className="size-4" aria-hidden="true" />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[13px] font-semibold text-foreground first-letter:uppercase">{p.name}</span>
          <span className="agent-line text-muted-foreground">
            {p.kind} · {p.line}
          </span>
        </span>
        {marks.length > 0 && <Wave marks={marks} />}
        <span className="agent-state flex shrink-0 items-center gap-2">
          <StatusChip status={p.status} />
          <span className="font-mono text-[11px] tabular-nums text-muted-foreground">{p.time}</span>
          <ChevronRight className="agent-chevron size-3.5 text-muted-foreground" aria-hidden="true" />
        </span>
      </summary>
      {open && (
        <div className="agent-world">
          {marks.length > 0 && <Lanes marks={marks} axis={p.axis} href={p.markHref} />}
          {p.children}
        </div>
      )}
    </details>
  );
}
