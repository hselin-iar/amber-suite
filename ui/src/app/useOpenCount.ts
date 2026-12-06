"use client";
import { useServerRunStates } from "@/lib/api";
import { useEventStore } from "@/lib/sse";

/** Open items across the runs this desk follows, as the coordinator recorded them. */
export function useOpenCount(): number {
  const recent = useEventStore((s) => s.recent);
  const states = useServerRunStates(recent);
  return states.reduce((n, q) => n + Object.values(q.data?.open_items ?? {}).filter((i) => i.state === "open").length, 0);
}
