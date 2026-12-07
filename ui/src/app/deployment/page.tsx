"use client";
/**
 * Egress & profile (DOC3-private_deployment §P.9): the deployment panel over the check_profile and
 * audit_run results named in the URL (`?check=R-…&audit=R-…`), the events of the runs in view and
 * `GET /v1/profile`. "Check profile" and "Verify hash chain" call the existing tool routes
 * (`POST /v1/private_deployment/{check_profile,audit_run}`); each answer is an envelope whose
 * result id goes into the URL. The request's project and jurisdiction ids are typed here: the
 * console invents none.
 */
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useMemo, useState } from "react";
import { SitRep, type SitCell } from "@/components/Intel";
import { EgressPanel } from "@/components/EgressPanel";
import { ErrorNotice, Loading } from "@/components/Notices";
import type { Envelope } from "@/contract";
import { postControl, postTool, useHealth, useProfile, useResults } from "@/lib/api";
import { fold } from "@/lib/reducer";
import { useEventStore, useRunStreams } from "@/lib/sse";
import { DeploymentView } from "@/panels/deployment/DeploymentPanel";
import { chainView, decisionRows, postureRows, profileActive, securityRows } from "@/panels/deployment/selectors";

const SPECIALIST = "private_deployment";

export default function DeploymentPage() {
  return (
    <Suspense fallback={<main className="page"><Loading label="Loading" /></main>}>
      <Deployment />
    </Suspense>
  );
}

function Deployment() {
  const params = useSearchParams();
  const router = useRouter();
  const profile = useProfile();
  const health = useHealth();
  const recent = useEventStore((s) => s.recent);
  const remember = useEventStore((s) => s.remember);
  const ids = [params.get("check"), params.get("audit")].filter((x): x is string => Boolean(x));
  const results = useResults(ids);
  const envelopes = results.flatMap((r) => (r.data ? [r.data] : []));
  const runKey = [...new Set([...recent, ...envelopes.map((e) => e.run.run_id)])].join("|");
  const runIds = useMemo(() => (runKey ? runKey.split("|") : []), [runKey]);
  const streams = useRunStreams(runIds);
  const events = useMemo(() => runIds.flatMap((id) => streams[id]?.events ?? []), [runIds, streams]);
  const state = useMemo(() => fold(events), [events]);
  const [projectId, setProjectId] = useState(params.get("project") ?? "");
  const [jurisdiction, setJurisdiction] = useState(params.get("jurisdiction") ?? "");
  const [packageId, setPackageId] = useState(params.get("package") ?? "");
  const [checkError, setCheckError] = useState<unknown>(null);

  const ready = Boolean(projectId && jurisdiction && profile.data && health.data);
  const call = async (tool: string, task: Record<string, unknown>): Promise<Envelope> => {
    if (!ready || !profile.data || !health.data) throw new Error("Type the project and jurisdiction profile ids first.");
    const env = await postTool(SPECIALIST, tool, {
      schema_version: health.data.schema_version,
      project_id: projectId,
      package_id: packageId || null,
      jurisdiction_profile_id: jurisdiction,
      deployment_profile_id: profile.data.id,
      task,
    });
    remember(env.run.run_id);
    return env;
  };
  const show = (key: "check" | "audit", resultId: string) => {
    const next = new URLSearchParams(params.toString());
    next.set(key, resultId);
    router.replace(`/deployment?${next.toString()}`);
  };
  const active = profileActive(envelopes);
  const posture = postureRows(envelopes, events);
  const postureFailed = posture.filter((r) => r.result === "fail").length;
  const postureSkipped = posture.filter((r) => r.result === "skipped").length;
  const audit = envelopes.find((e) => e.checks_run.some((c) => c.check_id === "PD-5")) ?? null;
  const chain = chainView(audit, events);
  const chainPass = chain.chainCheck?.result === "pass";
  const security = securityRows(envelopes);
  const decisions = decisionRows(events);
  const kind = active?.payload.profile_kind ?? profile.data?.kind ?? "…";
  const cells: SitCell[] = [
    {
      id: "profile", label: "Profile", value: kind, unit: active?.payload.profile_id ? `· ${active.payload.profile_id}` : undefined,
      sub: profile.data ? `models ${profile.data.location_policy} · web ${active?.payload.web_mode ?? profile.data.web_mode} · handoff gate ${profile.data.handoff_gate}` : "profile not loaded",
    },
    {
      id: "posture", label: "Posture checks", value: posture.length > 0 ? posture.length - postureFailed - postureSkipped : "—", unit: posture.length > 0 ? `of ${posture.length} pass` : undefined,
      ...(posture.length === 0
        ? { status: "pending", statusLabel: "no check_profile result read" }
        : postureFailed > 0 ? { status: "fail", statusLabel: `${postureFailed} failed, fails closed` } : { status: "pass", statusLabel: "none failed" }),
      sub: posture.length > 0 ? `${postureSkipped} skipped` : "Run Check profile to read them",
    },
    {
      id: "egress", label: "Gated calls", value: audit ? String(chain.logRows ?? "—") : decisions.length, unit: audit ? "in the audited log" : "on runs in view",
      ...(audit ? { status: "pass", statusLabel: "audited" } : { status: "pending", statusLabel: "no audit read" }),
      sub: audit ? audit.summary : "Verify a run's hash chain below to read its egress log",
    },
    {
      id: "chain", label: "Hash chain", value: audit ? (chainPass ? "intact" : chain.chainCheck ? "broken" : "—") : "—",
      ...(audit && chain.chainCheck ? { status: chainPass ? "pass" : "fail", statusLabel: chainPass ? "PD-5 pass" : "PD-5 fail" } : { status: "pending", statusLabel: "not verified" }),
      sub: chain.chainCheck?.message ?? "deployment.audit_run verifies it",
    },
    {
      id: "security", label: "Security events", value: security.length, unit: "recorded",
      ...(audit || posture.length > 0 ? { status: security.length > 0 ? "review" : "ok", statusLabel: security.length > 0 ? "see below" : "none recorded" } : { status: "pending", statusLabel: "no result read" }),
      sub: "Canaries, secret patterns, anomalies",
    },
  ];
  const error = results.find((r) => r.error)?.error ?? profile.error ?? checkError;

  return (
    <main className="page">
      <header className="page-head">
        <div>
          <h1>Egress &amp; profile</h1>
          <p className="sub">The active profile, its allowlist and model registry, every gated call and the audit of a run, as the deployment results and run events recorded them.</p>
        </div>
        <form
          className="tools"
          aria-label="Request context"
          onSubmit={(e) => {
            e.preventDefault();
            setCheckError(null);
            call("check_profile", {}).then((env) => show("check", env.result_id), setCheckError);
          }}
        >
          <label className="field">
            Project id
            <input className="input mono" value={projectId} onChange={(e) => setProjectId(e.target.value.trim())} placeholder="P-…" />
          </label>
          <label className="field">
            Jurisdiction profile id
            <input className="input mono" value={jurisdiction} onChange={(e) => setJurisdiction(e.target.value.trim())} />
          </label>
          <label className="field">
            Package id (optional)
            <input className="input mono" value={packageId} onChange={(e) => setPackageId(e.target.value.trim())} />
          </label>
          <button type="submit" className="btn" disabled={!ready}>Check profile</button>
        </form>
      </header>
      <SitRep label="Boundary" cells={cells} />
      {error ? <ErrorNotice error={error} /> : null}
      {results.some((r) => r.isLoading) ? (
        <Loading label="Loading the deployment results" />
      ) : (
        <DeploymentView
          envelopes={envelopes}
          events={events}
          state={state}
          profile={profile.data ?? null}
          onAudit={ready ? (corr) => call("audit_run", { run_ref: { correlation_id: corr } }).then((env) => show("audit", env.result_id)) : undefined}
        />
      )}
      <section aria-label="Profile for new runs" className="stack" style={{ maxWidth: 420 }}>
        <EgressPanel
          profile={profile.data ?? null}
          decisions={events.filter((e) => e.kind === "egress.decision")}
          onSwitchProfile={(id, confirm) =>
            postControl({ command: "switch_profile", args: confirm ? { profile_id: id, confirm } : { profile_id: id } }).then((r) => {
              void profile.refetch();
              return r;
            })
          }
        />
      </section>
    </main>
  );
}
