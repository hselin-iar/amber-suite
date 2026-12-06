"use client";
/** The cover rail: every view, with the live Needs-you tally and the active profile. */
import {
  BookOpenCheck,
  ClipboardList,
  GitCompareArrows,
  Hand,
  History,
  LayoutList,
  Network,
  Radar,
  ShieldCheck,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useProfile, useServerRunStates } from "@/lib/api";
import { useEventStore } from "@/lib/sse";

const VIEWS = [
  { href: "/", label: "Mission control", Icon: Radar },
  { href: "/needs-you", label: "Needs you", Icon: Hand, tally: true },
  { href: "/changes", label: "What changed", Icon: History },
  { href: "/audit", label: "Audit", Icon: ShieldCheck },
  { href: "/deployment", label: "Egress & profile", Icon: Network },
  { href: "/packages", label: "Readiness", Icon: ClipboardList },
  { href: "/compare", label: "Compare", Icon: GitCompareArrows },
  { href: "/scorecard", label: "Scorecard", Icon: BookOpenCheck },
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
        {VIEWS.map((v) => {
          const current = v.href === "/" ? path === "/" || path.startsWith("/runs") || path.startsWith("/evidence") : path.startsWith(v.href);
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
      </nav>
      <div className="rail-foot">
        <span>
          <LayoutList size={12} aria-hidden="true" /> profile{" "}
          <strong>{profile.data ? `${profile.data.id} · ${profile.data.location_policy}` : "…"}</strong>
        </span>
        <span>
          <span className="rail-kbd">⌘K</span> command palette
        </span>
      </div>
    </aside>
  );
}
