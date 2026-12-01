"use client";
/**
 * Run controls (DOC2-overall §2.14). Every button posts a typed control command; the coordinator
 * authorises it, applies it idempotently and records control.requested/applied/rejected, which
 * the run's stream then shows. The bar only reflects recorded state (paused, finished, pending
 * gates) and the coordinator's answer; it never changes a status itself. Commands the
 * coordinator does not handle yet are shown disabled with the reason.
 */
import { Gauge, Pause, Play, RotateCcw, ShieldCheck, ShieldX, Square } from "lucide-react";
import { useState } from "react";
import type { ControlRequest, ControlResult } from "@/lib/api";
import { SERVED_COMMANDS } from "@/lib/api";
import type { RunState } from "@/lib/reducer";
import { StatusChip } from "./StatusChip";

export interface PendingGate {
  handoff_id: string;
  label: string;
}

export interface ControlBarProps {
  runId: string;
  state: RunState;
  onCommand: (req: ControlRequest) => Promise<ControlResult>;
  /** Gates whose handoff id is known (from the envelope's POLICY_DECISION_NEEDED open items). */
  gates?: PendingGate[];
}

const TERMINAL = new Set(["complete", "partial", "abstained", "needs_human", "blocked", "error"]);
const NOT_SERVED = "not served yet (the coordinator does not handle these commands; A8 ControlName).";

export function ControlBar({ runId, state, onCommand, gates = [] }: ControlBarProps) {
  const [busy, setBusy] = useState<string | null>(null);
  const [last, setLast] = useState<ControlResult | { state: "error"; reason: string } | null>(null);
  const [budgetOpen, setBudgetOpen] = useState(false);
  const [tools, setTools] = useState("");
  const [tokens, setTokens] = useState("");
  const [gateId, setGateId] = useState("");
  const finished = TERMINAL.has(state.status);
  const pendingHandoffs = Object.values(state.handoffs).filter((h) => h.state === "requested");

  const send = async (req: ControlRequest, key: string) => {
    setBusy(key);
    try {
      setLast(await onCommand(req));
    } catch (err) {
      setLast({ state: "error", reason: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusy(null);
    }
  };

  const toggle = state.paused
    ? { command: "resume_run" as const, label: "Resume", Icon: Play }
    : { command: "pause_run" as const, label: "Pause", Icon: Pause };

  return (
    <div className="controlbar" role="toolbar" aria-label="Run controls">
      <div className="controlbar-row">
        <span className="controlbar-status">
          <StatusChip status={state.paused ? "paused" : state.status} />
        </span>
        <button
          type="button"
          className="btn"
          data-variant={state.paused ? "primary" : undefined}
          disabled={finished || busy !== null}
          aria-busy={busy === toggle.command}
          onClick={() => void send({ command: toggle.command, run_id: runId }, toggle.command)}
        >
          <toggle.Icon size={15} aria-hidden="true" /> {toggle.label}
        </button>
        <button
          type="button"
          className="btn"
          aria-expanded={budgetOpen}
          disabled={finished}
          onClick={() => setBudgetOpen((o) => !o)}
        >
          <Gauge size={15} aria-hidden="true" /> Budget
        </button>
        <span className="controlbar-result" role="status" aria-live="polite">
          {last &&
            (last.state === "applied" ? (
              <>
                <StatusChip status="applied" /> {"command" in last ? last.command : ""}
              </>
            ) : (
              <>
                <StatusChip status="rejected" /> {last.reason}
              </>
            ))}
        </span>
      </div>
      <p className="unserved" data-command="cancel_run rerun_specialist">
        <Square size={12} aria-hidden="true" /> Cancel and <RotateCcw size={12} aria-hidden="true" /> rerun: {NOT_SERVED}
      </p>
      {budgetOpen && (
        <form
          className="controlbar-row"
          aria-label="Set budget"
          onSubmit={(e) => {
            e.preventDefault();
            const args: Record<string, number> = {};
            if (tools !== "") args.tools = Number(tools);
            if (tokens !== "") args.tokens = Number(tokens);
            void send({ command: "set_budget", run_id: runId, args }, "set_budget");
          }}
        >
          <label className="field">
            Tools left
            <input className="input" inputMode="numeric" pattern="[0-9]*" value={tools}
              onChange={(e) => setTools(e.target.value)} placeholder={String(state.budget_remaining?.tools ?? "")} />
          </label>
          <label className="field">
            Tokens left
            <input className="input" inputMode="numeric" pattern="[0-9]*" value={tokens}
              onChange={(e) => setTokens(e.target.value)} placeholder={String(state.budget_remaining?.tokens ?? "")} />
          </label>
          <button type="submit" className="btn" data-variant="primary" disabled={busy !== null || (tools === "" && tokens === "")}>
            Set budget
          </button>
          <span className="note">Capped at the profile maximum for a {state.size ?? "this"} run.</span>
        </form>
      )}
      {(pendingHandoffs.length > 0 || gates.length > 0) && (
        <div className="controlbar-gates">
          <h3>Handoffs waiting for you</h3>
          <ul>
            {gates.map((g) => (
              <li key={g.handoff_id}>
                <span className="mono">{g.handoff_id}</span> <span>{g.label}</span>
                <GateButtons id={g.handoff_id} busy={busy} send={send} runId={runId} />
              </li>
            ))}
            {gates.length === 0 &&
              pendingHandoffs.map((h) => (
                <li key={`${h.target_specialist}:${h.tool}:${h.reason_code}`}>
                  <span>
                    {h.reason_code}: {h.target_specialist} <code>{h.tool}</code>
                  </span>
                </li>
              ))}
          </ul>
          {gates.length === 0 && (
            <form
              className="controlbar-row"
              aria-label="Decide a handoff by id"
              onSubmit={(e) => e.preventDefault()}
            >
              <label className="field">
                Handoff id (H-…, from the open item)
                <input className="input mono" value={gateId} onChange={(e) => setGateId(e.target.value.trim())} />
              </label>
              <GateButtons id={gateId} busy={busy} send={send} runId={runId} disabled={!gateId.startsWith("H-")} />
            </form>
          )}
        </div>
      )}
      <p className="sr-only">
        Served commands: {[...SERVED_COMMANDS].join(", ")}.
      </p>
    </div>
  );
}

function GateButtons({
  id,
  busy,
  send,
  runId,
  disabled = false,
}: {
  id: string;
  busy: string | null;
  runId: string;
  disabled?: boolean;
  send: (req: ControlRequest, key: string) => Promise<void>;
}) {
  return (
    <span className="gate-buttons">
      <button
        type="button"
        className="btn"
        data-variant="primary"
        disabled={disabled || busy !== null}
        onClick={() => void send({ command: "approve_handoff", run_id: runId, args: { handoff_id: id } }, `approve:${id}`)}
      >
        <ShieldCheck size={15} aria-hidden="true" /> Release
      </button>
      <button
        type="button"
        className="btn"
        data-variant="danger"
        disabled={disabled || busy !== null}
        onClick={() => void send({ command: "deny_handoff", run_id: runId, args: { handoff_id: id } }, `deny:${id}`)}
      >
        <ShieldX size={15} aria-hidden="true" /> Deny
      </button>
    </span>
  );
}

