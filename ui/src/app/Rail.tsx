"use client";
/** The cover rail: every view, with the live Needs-you tally and the active profile. */
import {
  BookOpenCheck,
  ClipboardList,
  GitCompareArrows,
  Hand,
  History,
  LayoutList,
  MessageSquareText,
  Network,
  Radar,
  ShieldCheck,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useProfile, useServerRunStates } from "@/lib/api";
import { useEventStore } from "@/lib/sse";

/** Grouped by what the supervisor is doing: watching work, deciding, proving what ran where. */
const GROUPS = [
  {
    name: "Watch",
    views: [
      { href: "/", label: "Ask Amber", Icon: MessageSquareText },
      { href: "/mission", label: "Mission control", Icon: Radar },
      { href: "/changes", label: "What changed", Icon: History },
    ],
  },
  {
    name: "Decide",
    views: [
      { href: "/needs-you", label: "Needs you", Icon: Hand, tally: true },
      { href: "/packages", label: "Readiness", Icon: ClipboardList },
    ],
  },
  {
    name: "Prove",
    views: [
      { href: "/audit", label: "Audit", Icon: ShieldCheck },
      { href: "/deployment", label: "Egress & profile", Icon: Network },
      { href: "/compare", label: "Compare", Icon: GitCompareArrows },
      { href: "/scorecard", label: "Scorecard", Icon: BookOpenCheck },
    ],
  },
] as const;

export function Rail() {
  const path = usePathname() ?? "/";
  const recent = useEventStore((s) => s.recent);
  const states = useServerRunStates(recent);
  const open = states.reduce(
    (n, q) => n + Object.values(q.data?.open_items ?? {}).filter((i) => i.state === "open").length,
    0,
  );
  const profile = useProfile();
  return (
    <aside className="rail" aria-label="Console">
      <div className="rail-brand">
        Amber <small>console</small>
      </div>
      <nav aria-label="Views">
        {GROUPS.map((g) => (
          <div key={g.name} role="group" aria-label={g.name} className="rail-group">
            <span className="rail-group-h" aria-hidden="true">{g.name}</span>
            {g.views.map((v) => {
              const current = v.href === "/" ? path === "/" : v.href === "/mission" ? path.startsWith("/mission") || path.startsWith("/runs") || path.startsWith("/evidence") : path.startsWith(v.href);
              return (
                <Link key={v.href} href={v.href} aria-current={current ? "page" : undefined}>
                  <v.Icon size={16} aria-hidden="true" />
                  {v.label}
                  {"tally" in v && open > 0 && (
                    <span className="count" aria-label={`${open} open`}>{open}</span>
                  )}
                </Link>
              );
            })}
          </div>
        ))}
      </nav>
      <div className="rail-foot">
        <span>
          <LayoutList size={12} aria-hidden="true" /> profile{" "}
          <strong>{profile.data ? `${profile.data.id} · ${profile.data.location_policy}` : profile.isError ? "not read" : "…"}</strong>
        </span>
        <span>
          <span className="rail-kbd">⌘K</span> command palette
        </span>
      </div>
    </aside>
  );
}
