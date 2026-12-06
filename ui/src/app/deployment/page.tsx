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
import { ErrorNotice, Loading } from "@/components/Notices";
import type { Envelope } from "@/contract";
import { postTool, useHealth, useProfile, useResults } from "@/lib/api";
import { fold } from "@/lib/reducer";
import { useEventStore, useRunStreams } from "@/lib/sse";
import { DeploymentView } from "@/panels/deployment/DeploymentPanel";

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
    </main>
  );
}
