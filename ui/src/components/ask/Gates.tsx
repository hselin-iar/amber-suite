"use client";
/**
 * Handoff gates raised inline in the thread: the coordinator held a specialist-to-specialist
 * handoff for a person. Release or Deny posts `approve_handoff` / `deny_handoff`; the card shows
 * only what the coordinator answered. When every gate of the run is decided, the run continues by
 * re-calling the same request (completed nodes are not repeated), which the handler starts.
 */
import { ArrowRightLeft, CirclePlay, ShieldCheck, ShieldX } from "lucide-react";
import { useState } from "react";
import { StatusChip } from "../StatusChip";

export interface GateView {
  handoffId: string;
  /** the open item's question as the coordinator wrote it */
  question: string;
  verdict: "released" | "denied" | null;
}

export interface GatesProps {
  gates: GateView[];
  onVerdict: (handoffId: string, verdict: "approve_handoff" | "deny_handoff") => Promise<{ state: string; reason: string | null }>;
  /** shown once every gate is decided and the run ended waiting on them */
  onContinue?: () => void;
  continuing?: boolean;
  requestId?: string;
}

export function Gates({ gates, onVerdict, onContinue, continuing, requestId }: GatesProps) {
  const [busy, setBusy] = useState<string | null>(null);
  const [note, setNote] = useState<Record<string, string>>({});
  const decided = gates.every((g) => g.verdict !== null);
  const send = async (g: GateView, cmd: "approve_handoff" | "deny_handoff") => {
    setBusy(`${g.handoffId}:${cmd}`);
    try {
      const res = await onVerdict(g.handoffId, cmd);
      setNote((n) => ({ ...n, [g.handoffId]: res.state === "applied" ? `${cmd} applied` : `rejected: ${res.reason ?? "no reason given"}` }));
    } catch (err) {
      setNote((n) => ({ ...n, [g.handoffId]: err instanceof Error ? err.message : String(err) }));
    } finally {
      setBusy(null);
    }
  };
  return (
    <div className="gates">
      {gates.map((g) => (
        <article key={g.handoffId} className="gate-card" data-state={g.verdict ?? "requested"} aria-label={`Handoff gate ${g.handoffId}`}>
          <header>
            <ArrowRightLeft size={15} aria-hidden="true" />
            <h4>{g.verdict === "released" ? "Handoff released" : g.verdict === "denied" ? "Handoff denied" : "Handoff waiting for you"}</h4>
            <StatusChip status={g.verdict ?? "requested"} />
            <span className="mono gate-id">{g.handoffId}</span>
          </header>
          <p className="gate-q">{g.question}</p>
          <div className="gate-actions">
            {g.verdict === null && <>
            <button type="button" className="btn" data-variant="primary" disabled={g.verdict !== null || busy !== null}
              aria-busy={busy === `${g.handoffId}:approve_handoff`} onClick={() => void send(g, "approve_handoff")}>
              <ShieldCheck size={15} aria-hidden="true" /> Release
            </button>
            <button type="button" className="btn" data-variant="danger" disabled={g.verdict !== null || busy !== null}
              aria-busy={busy === `${g.handoffId}:deny_handoff`} onClick={() => void send(g, "deny_handoff")}>
              <ShieldX size={15} aria-hidden="true" /> Deny
            </button>
            </>}
            {(note[g.handoffId] || g.verdict) && (
              <span className="note" role="status">
                {note[g.handoffId] ?? `${g.verdict === "released" ? "approve_handoff" : "deny_handoff"} recorded by the coordinator`}
              </span>
            )}
          </div>
        </article>
      ))}
      {decided && onContinue && (
        <div className="gate-continue">
          <button type="button" className="btn" data-variant="primary" onClick={onContinue} disabled={continuing} aria-busy={continuing}>
            <CirclePlay size={15} aria-hidden="true" /> Continue the run
          </button>
          <span className="note">
            Re-calls the same request{requestId ? <> (<span className="mono">{requestId}</span>)</> : null}; the coordinator runs the released
            handoffs and does not repeat completed nodes.
          </span>
        </div>
      )}
    </div>
  );
}
