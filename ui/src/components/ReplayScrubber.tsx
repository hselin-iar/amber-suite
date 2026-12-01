"use client";
/**
 * Replay a run step by step: a slider over the run's seq range. The page folds the recorded
 * events up to the chosen seq (`fold(events, { atSeq })`, the same reducer the server uses for
 * `GET /v1/runs/{id}/state?at_seq=`) and renders that state; "live" follows the stream's head.
 */
import { SkipBack, SkipForward, Radio } from "lucide-react";
import type { RunEvent } from "@/contract";

export interface ReplayScrubberProps {
  events: RunEvent[];
  /** null = live (head of the stream). */
  value: number | null;
  onChange: (seq: number | null) => void;
}

export function ReplayScrubber({ events, value, onChange }: ReplayScrubberProps) {
  const first = events[0]?.seq ?? 0;
  const last = events[events.length - 1]?.seq ?? 0;
  const at = value ?? last;
  const current = events.find((e) => e.seq === at);
  const step = (d: -1 | 1) => {
    const i = events.findIndex((e) => e.seq === at) + d;
    const next = events[Math.max(0, Math.min(events.length - 1, i))];
    if (next) onChange(next.seq === last ? null : next.seq);
  };
  return (
    <div className="scrubber" role="group" aria-label="Replay">
      <button type="button" className="btn" onClick={() => step(-1)} disabled={events.length === 0 || at <= first} aria-label="Previous event">
        <SkipBack size={15} aria-hidden="true" />
      </button>
      <input
        type="range"
        className="scrubber-range"
        min={first}
        max={last}
        value={at}
        disabled={events.length === 0}
        aria-label="Replay position (seq)"
        aria-valuetext={`seq ${at} of ${last}${current ? `, ${current.kind}` : ""}`}
        onChange={(e) => {
          const seq = Number(e.target.value);
          onChange(seq >= last ? null : seq);
        }}
      />
      <button type="button" className="btn" onClick={() => step(1)} disabled={events.length === 0 || at >= last} aria-label="Next event">
        <SkipForward size={15} aria-hidden="true" />
      </button>
      <span className="scrubber-label mono">
        seq {at} / {last}
        {current ? ` · ${current.kind}` : ""}
      </span>
      <button type="button" className="btn" data-variant={value === null ? "primary" : undefined}
        aria-pressed={value === null} onClick={() => onChange(null)}>
        <Radio size={15} aria-hidden="true" /> Live
      </button>
    </div>
  );
}
