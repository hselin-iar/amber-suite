"use client";
/**
 * Handoff gates raised inline in the reply (AI Elements Confirmation): the coordinator held one
 * specialist's request to bring in another until a person decides. Release or Deny posts
 * `approve_handoff` / `deny_handoff`; the card shows only what the coordinator answered. When every
 * gate of the run is decided, the run continues by re-calling the same request (completed work is
 * not repeated), which the handler starts.
 */
import { ArrowRightLeft, CirclePlay, ShieldCheck, ShieldX } from "lucide-react";
import { useEffect, useState } from "react";
import {
  Confirmation,
  ConfirmationAccepted,
  ConfirmationAction,
  ConfirmationActions,
  ConfirmationRejected,
  ConfirmationRequest,
  ConfirmationTitle,
} from "@/components/ai-elements/confirmation";
import { Button } from "@/components/ui/button";
import { specialistLabel } from "@/lib/specialists";
import { StatusChip } from "../StatusChip";

export interface GateView {
  handoffId: string;
  timed?: boolean;
  deadlineAt?: string | null;
  reviewSeconds?: number;
  decisionSource?: "operator" | "automatic" | string | null;
  sourceSpecialist?: string | null;
  targetSpecialist?: string | null;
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

/** "<from> asks <to> (...)" is how the coordinator words a gate; anything else keeps the generic heading */
function askWords(question: string): string | null {
  const m = /^([a-z_]+) asks ([a-z_]+)\b/.exec(question);
  return m ? `${specialistLabel(m[1]!)} wants to bring in ${specialistLabel(m[2]!)}` : null;
}

function useNow(active: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => setNow(Date.now()), 250);
    return () => clearInterval(timer);
  }, [active]);
  return now;
}

function CountdownNote({ gate, now }: { gate: GateView; now: number }) {
  if (!gate.timed) {
    return (
      <p className="text-xs text-muted-foreground">
        Release lets the second specialist run with what the first one found. Deny keeps the run to what it has.
      </p>
    );
  }
  const parsed = gate.deadlineAt ? Date.parse(gate.deadlineAt) : NaN;
  const secondsLeft = Number.isFinite(parsed)
    ? Math.max(0, Math.ceil((parsed - now) / 1000))
    : (gate.reviewSeconds ?? 5);
  return (
    <p className="text-xs text-muted-foreground" role="timer" aria-live="polite">
      {secondsLeft > 0
        ? `Auto-approving in ${secondsLeft}s unless you deny it.`
        : "Five-second window elapsed — coordinator auto-approving…"}
    </p>
  );
}

export function Gates({ gates, onVerdict, onContinue, continuing, requestId }: GatesProps) {
  const [busy, setBusy] = useState<string | null>(null);
  const [note, setNote] = useState<Record<string, string>>({});
  const hasTimedPending = gates.some((g) => g.timed && g.verdict === null);
  const now = useNow(hasTimedPending);
  const decided = gates.every((g) => g.verdict !== null);
  const send = async (g: GateView, cmd: "approve_handoff" | "deny_handoff") => {
    setBusy(`${g.handoffId}:${cmd}`);
    try {
      const res = await onVerdict(g.handoffId, cmd);
      setNote((n) => ({
        ...n,
        [g.handoffId]: res.state === "applied" ? "Recorded by the coordinator." : `Not recorded: ${res.reason ?? "no reason given"}`,
      }));
    } catch (err) {
      setNote((n) => ({ ...n, [g.handoffId]: err instanceof Error ? err.message : String(err) }));
    } finally {
      setBusy(null);
    }
  };
  return (
    <div className="gates flex flex-col gap-3">
      {gates.map((g) => (
        <Confirmation
          key={g.handoffId}
          role="article"
          aria-label={`Handoff gate ${g.handoffId}`}
          data-state={g.verdict ?? "requested"}
          className="gate-card border-warn/40 bg-card data-[state=denied]:border-border data-[state=released]:border-border"
          approval={g.verdict === null ? { id: g.handoffId } : { id: g.handoffId, approved: g.verdict === "released" }}
          state={g.verdict === null ? "approval-requested" : "approval-responded"}
        >
          <div className="flex flex-wrap items-center gap-2">
            <ArrowRightLeft className="size-4 text-muted-foreground" aria-hidden="true" />
            <h4 className="text-sm font-medium">
              {g.verdict === "released" ? "Handoff released" : g.verdict === "denied" ? "Handoff denied" : askWords(g.question) ?? "A specialist wants to bring in another"}
            </h4>
            <StatusChip
              status={g.verdict ?? "requested"}
              label={
                g.verdict === null
                  ? (g.timed ? "5s review" : "waiting for you")
                  : g.decisionSource === "automatic"
                    ? "auto-approved"
                    : undefined
              }
            />
          </div>
          <ConfirmationTitle className="font-mono text-xs leading-relaxed text-muted-foreground">
            <span className="sr-only">As the coordinator recorded it: </span>{g.question}
          </ConfirmationTitle>
          <ConfirmationRequest>
            <CountdownNote gate={g} now={now} />
          </ConfirmationRequest>
          <ConfirmationAccepted>
            <p className="text-xs text-muted-foreground" role="status">
              {g.decisionSource === "automatic"
                ? "Automatically approved after 5s review window."
                : note[g.handoffId] ?? (g.timed ? "Approved by operator." : "Release recorded by the coordinator.")}
            </p>
          </ConfirmationAccepted>
          <ConfirmationRejected>
            <p className="text-xs text-muted-foreground" role="status">{note[g.handoffId] ?? "Deny recorded by the coordinator."}</p>
          </ConfirmationRejected>
          {g.verdict === null && note[g.handoffId] && <p className="text-xs text-bad" role="status">{note[g.handoffId]}</p>}
          <ConfirmationActions>
            <ConfirmationAction variant="outline" disabled={busy !== null}
              aria-busy={busy === `${g.handoffId}:deny_handoff`} onClick={() => void send(g, "deny_handoff")}>
              <ShieldX className="size-4" aria-hidden="true" /> Deny
            </ConfirmationAction>
            <ConfirmationAction disabled={busy !== null}
              aria-busy={busy === `${g.handoffId}:approve_handoff`} onClick={() => void send(g, "approve_handoff")}>
              <ShieldCheck className="size-4" aria-hidden="true" /> {g.timed ? "Approve" : "Release"}
            </ConfirmationAction>
          </ConfirmationActions>
          <span className="sr-only">gate {g.handoffId}</span>
        </Confirmation>
      ))}
      {decided && onContinue && (
        <div className="gate-continue flex flex-wrap items-center gap-3 rounded-lg border bg-card p-3">
          <Button type="button" onClick={onContinue} disabled={continuing} aria-busy={continuing}>
            <CirclePlay className="size-4" aria-hidden="true" /> Continue the run
          </Button>
          <span className="text-xs text-muted-foreground">
            Sends the same request again{requestId ? <> (<span className="font-mono">{requestId}</span>)</> : null}. The
            specialists you released run now; finished work is not repeated.
          </span>
        </div>
      )}
    </div>
  );
}
