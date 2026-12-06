"use client";
/**
 * "Egress & profile" (DOC3-private_deployment §P.9): profile header, live allowlist, decision
 * stream, denials chart, posture checklist, hash-chain verify, proof card and security events,
 * over the deployment results in view (check_profile, audit_run), the run events and
 * `GET /v1/profile`. Mounted at /deployment and in /runs/[id] for a private_deployment result.
 * Reshaping lives in `selectors.ts`; nothing here computes a count, rate, delta or status, and no
 * control edits the allowlist, registry, class rows or manifests.
 */
import { useMemo, useState } from "react";
import type { Envelope, RunEvent } from "@/contract";
import type { ProfileInfo } from "@/lib/api";
import type { RunState } from "@/lib/reducer";
import type { PanelProps } from "@/panels/types";
import { AllowlistTable } from "./AllowlistTable";
import { DecisionStream } from "./DecisionStream";
import { DenialsChart } from "./DenialsChart";
import { HashChainVerify } from "./HashChainVerify";
import { PostureChecklist } from "./PostureChecklist";
import { ProfileHeader } from "./ProfileHeader";
import { ProofCard } from "./ProofCard";
import { SecurityEvents } from "./SecurityEvents";
import {
  allowlistRows,
  blockingEgress,
  chainView,
  decisionRows,
  denialBars,
  envelopeWith,
  policyItems,
  postureRows,
  profileActive,
  proofView,
  securityRows,
  undeclaredCalls,
  type DecisionFilter,
} from "./selectors";
import "./deployment.css";

export interface DeploymentViewProps {
  /** The deployment results in view (check_profile, audit_run); may be empty. */
  envelopes: Envelope[];
  events: RunEvent[];
  state: RunState;
  profile?: ProfileInfo | null;
  /** Runs deployment.audit_run (route page only); the hash-chain card hides its button without it. */
  onAudit?: (correlationId: string) => Promise<void>;
}

const AUDIT_TYPES = ["egress_blocked", "audit_log_gap", "capture_discrepancy", "manifest_undeclared_call"];

/** The panel in /runs/[id]: the run's stored results are the envelopes in view. */
export function DeploymentPanel({ envelope, events, state, runEnvelopes }: PanelProps) {
  return <DeploymentView envelopes={runEnvelopes ?? [envelope]} events={events} state={state} />;
}

export function DeploymentView({ envelopes: envs, events, state, profile = null, onAudit }: DeploymentViewProps) {
  const [filter, setFilter] = useState<DecisionFilter>({});
  const active = profileActive(envs);
  const checkEnv = envelopeWith(envs, "profile_active");
  // the audit result: the one whose checks_run carries the chain check, else one with audit findings
  const audit = envs.find((e) => e.checks_run.some((c) => c.check_id === "PD-5")) ?? envs.find((e) => AUDIT_TYPES.some((t) => e.findings.some((f) => f.type === t))) ?? null;
  const decisions = useMemo(() => decisionRows(events), [events]);
  return (
    <div className="dp-panel" data-testid="deployment-panel">
      <ProfileHeader active={active} profile={profile} envelope={checkEnv} />
      <AllowlistTable entries={allowlistRows(active?.payload ?? null)} kind={active?.payload.profile_kind ?? profile?.kind ?? null} />
      <DecisionStream rows={decisions} filter={filter} onFilter={setFilter} />
      <DenialsChart
        bars={denialBars(envs)}
        undeclared={undeclaredCalls(envs)}
        blocking={blockingEgress(envs)}
        onSelect={(caller, rule_id) => setFilter({ caller, rule_id })}
      />
      <PostureChecklist rows={postureRows(envs, events)} />
      <HashChainVerify view={chainView(audit, events)} audit={audit} onRun={onAudit} />
      <ProofCard view={proofView(audit)} />
      <SecurityEvents rows={securityRows(envs)} items={policyItems(envs)} itemState={(id) => state.open_items[id]?.state ?? "open"} />
    </div>
  );
}

export default DeploymentPanel;
