"use client";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { CommandPalette, type PaletteItem } from "@/components/CommandPalette";
import { startDemoRun, type DemoSize } from "@/lib/demo";
import { readinessHref, runHref, traceHref } from "@/lib/links";
import { useEventStore } from "@/lib/sse";

const VIEWS: [string, string][] = [
  ["/", "Ask Amber"],
  ["/mission", "Mission control"],
  ["/needs-you", "Needs you"],
  ["/changes", "What changed"],
  ["/audit", "Audit"],
  ["/deployment", "Egress & profile"],
  ["/packages", "Readiness"],
  ["/compare", "Compare"],
  ["/scorecard", "Scorecard"],
];

export function CommandMenu() {
  const [open, setOpen] = useState(false);
  const router = useRouter();
  const recent = useEventStore((s) => s.recent);
  const remember = useEventStore((s) => s.remember);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen((o) => !o);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  const items = useMemo<PaletteItem[]>(() => {
    // starts a run through the same served route as the mission-control button; on any failure the
    // start panel on "/mission" explains what this API does not serve
    const start = (size: DemoSize) => () => {
      startDemoRun(size).then(
        ({ runId }) => {
          remember(runId);
          router.push(runHref(runId));
        },
        () => router.push("/mission?start=failed"),
      );
    };
    return [
      { id: "start:medium", label: "Start demo run (medium)", group: "Actions", hint: "bid_leveling", keywords: ["new", "run"], onRun: start("medium") },
      { id: "start:large", label: "Start demo run (large, gated)", group: "Actions", hint: "bid_leveling", keywords: ["new", "run", "handoff"], onRun: start("large") },
      ...VIEWS.map(([href, label]) => ({ id: href, label, group: "Views", onRun: () => router.push(href) })),
      ...recent.flatMap((r) => [
        { id: `run:${r}`, label: `Run ${r}`, group: "Recent runs", hint: "graph", onRun: () => router.push(runHref(r)) },
        { id: `trace:${r}`, label: `Trace ${r}`, group: "Recent runs", hint: "trace", onRun: () => router.push(traceHref(r)) },
      ]),
    ];
  }, [recent, remember, router]);
  return (
    <CommandPalette
      open={open}
      onOpenChange={setOpen}
      items={items}
      onFreeText={(text) =>
        /^RUN-[A-Z0-9]+$/.test(text)
          ? { id: `open:${text}`, label: `Open run ${text}`, group: "Open", onRun: () => router.push(runHref(text)) }
          : /^P-[A-Za-z0-9-]+$/.test(text)
            ? { id: `pkg:${text}`, label: `Readiness of package ${text}`, group: "Open", onRun: () => router.push(readinessHref(text)) }
            : null
      }
    />
  );
}
