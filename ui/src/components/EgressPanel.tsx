"use client";
/**
 * Egress status: the active deployment profile (`GET /v1/profile`) and the egress.decision events
 * recorded on the runs in view, each mirroring a hash-chained EgressLog row. Chain verification
 * and the allowlist live in `deployment/` (A12-A13); until they are served this panel says so.
 * Switching the profile goes through the `switch_profile` control (new runs only; leaving
 * `private` needs the words `SWITCH <target>` typed as confirmation).
 */
import { ShieldAlert } from "lucide-react";
import { useState } from "react";
import type { RunEvent } from "@/contract";
import type { ProfileInfo } from "@/lib/api";
import { StatusChip } from "./StatusChip";

export interface EgressPanelProps {
  profile: ProfileInfo | null;
  decisions: RunEvent[];
  onSwitchProfile?: (
    profileId: string,
    confirm: string | null,
  ) => Promise<{ state: string; reason?: string | null; detail?: Record<string, unknown> }>;
}

type P = Record<string, unknown>;

export function EgressPanel({ profile, decisions, onSwitchProfile }: EgressPanelProps) {
  const [target, setTarget] = useState("");
  const [confirm, setConfirm] = useState("");
  const [result, setResult] = useState<string | null>(null);
  const denials = decisions.filter((e) => String((e.payload as P).decision) !== "allow");
  const lastDenial = denials[denials.length - 1];
  const leavingPrivate = profile?.kind === "private" && target !== "" && target !== profile.id;

  return (
    <section className="side-card" aria-label="Egress">
      <h3>Egress and profile</h3>
      {profile ? (
        <dl className="kv">
          <dt>profile</dt>
          <dd><strong>{profile.id}</strong> ({profile.kind})</dd>
          <dt>models</dt>
          <dd>{profile.location_policy}</dd>
          <dt>web</dt>
          <dd>{profile.web_mode}</dd>
          <dt>handoff gate</dt>
          <dd>{profile.handoff_gate}</dd>
          <dt>hash</dt>
          <dd className="mono">{profile.hash.slice(0, 12)}…</dd>
        </dl>
      ) : (
        <p className="note">Profile not loaded.</p>
      )}
      <dl className="kv">
        <dt>decisions</dt>
        <dd>{decisions.length} recorded on runs in view</dd>
        <dt>last denial</dt>
        <dd>
          {lastDenial ? (
            <>
              <StatusChip status="denied" /> {String((lastDenial.payload as P).destination_class)} ·{" "}
              <code>{String((lastDenial.payload as P).rule_id)}</code>
            </>
          ) : (
            "none recorded"
          )}
        </dd>
        <dt>chain</dt>
        <dd className="note">verification not served yet (deployment.audit)</dd>
      </dl>
      {onSwitchProfile && (
        <form
          className="switch"
          aria-label="Switch profile for new runs"
          onSubmit={(e) => {
            e.preventDefault();
            if (!target) return setResult("Type a profile id first.");
            if (leavingPrivate && confirm !== `SWITCH ${target}`) return setResult(`Type SWITCH ${target} to confirm leaving private.`);
            void onSwitchProfile(target, leavingPrivate ? confirm : null).then((r) => {
              if (r.state !== "applied") return setResult(`Not switched: ${r.reason ?? r.state}`);
              setResult(
                r.detail?.state === "awaiting_host_restart"
                  ? `Switch to ${target} recorded. It takes effect after the host restarts.`
                  : `New runs use ${target}.`,
              );
            });
          }}
        >
          <label className="field">
            Profile for new runs
            <input className="input" value={target} onChange={(e) => setTarget(e.target.value.trim())} placeholder="cloud, hybrid, private" />
          </label>
          {leavingPrivate && (
            <label className="field">
              <span><ShieldAlert size={13} aria-hidden="true" /> Leaving private: type <code>SWITCH {target}</code> to confirm</span>
              <input className="input mono" value={confirm} onChange={(e) => setConfirm(e.target.value)} />
            </label>
          )}
          <button type="submit" className="btn">
            Switch
          </button>
          {result && <p className="note" role="status">{result}</p>}
        </form>
      )}
    </section>
  );
}
