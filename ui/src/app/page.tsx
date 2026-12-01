"use client";
/** Mission control: the runs this desk follows, their recorded state, Needs-you and egress. */
import { CirclePause, FolderOpen, X } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { EgressPanel } from "@/components/EgressPanel";
import { Empty } from "@/components/Notices";
import { StatusChip } from "@/components/StatusChip";
import { postControl, useHealth, useProfile, useServerRunStates } from "@/lib/api";
import { runHref, traceHref } from "@/lib/links";
import type { RunState } from "@/lib/reducer";
import { useEventStore } from "@/lib/sse";

const TERMINAL = new Set(["complete", "partial", "abstained", "needs_human", "blocked", "error"]);

export default function MissionControl() {
  const router = useRouter();
  const recent = useEventStore((s) => s.recent);
  const forget = useEventStore((s) => s.forget);
  const streams = useEventStore((s) => s.runs);
  const states = useServerRunStates(recent);
  const profile = useProfile();
  const health = useHealth();
  const [runId, setRunId] = useState("");
  const [pausing, setPausing] = useState(false);

  const rows = recent.map((id, i) => ({ id, q: states[i] }));
  const running = rows.filter((r) => r.q?.data && !TERMINAL.has(r.q.data.status) && !r.q.data.paused);
  const openItems = rows.flatMap((r) =>
    Object.entries(r.q?.data?.open_items ?? {})
      .filter(([, o]) => o.state === "open")
      .map(([oid, o]) => ({ run: r.id, id: oid, ...o })),
  );
  const byRole = new Map<string, number>();
  for (const o of openItems) byRole.set(o.owner_role, (byRole.get(o.owner_role) ?? 0) + 1);
  const egress = Object.values(streams).flatMap((s) => s.events.filter((e) => e.kind === "egress.decision"));

  const pauseAll = async () => {
    setPausing(true);
    try {
      await Promise.all(running.map((r) => postControl({ command: "pause_run", run_id: r.id })));
    } finally {
      setPausing(false);
    }
  };

  return (
    <main className="page">
      <header className="page-head">
        <div>
          <h1>Mission control</h1>
          <p className="sub">Runs this desk follows, as the coordinator recorded them. Status refreshes every 5 s; open a run to watch it live.</p>
        </div>
        <div className="tools">
          <form
            className="tools"
            onSubmit={(e) => {
              e.preventDefault();
              if (runId) router.push(runHref(runId));
              else document.getElementById("open-run")?.focus();
            }}
          >
            <label className="sr-only" htmlFor="open-run">Run id</label>
            <input id="open-run" className="input mono" placeholder="RUN-…" value={runId}
              onChange={(e) => setRunId(e.target.value.trim())} style={{ width: "22ch" }} />
            <button type="submit" className="btn">
              <FolderOpen size={15} aria-hidden="true" /> Open run
            </button>
          </form>
          <button type="button" className="btn" onClick={() => void pauseAll()} disabled={running.length === 0 || pausing}
            aria-busy={pausing} title="pause_run on every running run in view">
            <CirclePause size={15} aria-hidden="true" /> Pause all ({running.length})
          </button>
        </div>
      </header>

      <div className="split">
        <section aria-labelledby="runs-h" className="stack">
          <div className="section-head">
            <h2 id="runs-h">Runs</h2>
            <span className="note">{recent.length} on this desk</span>
          </div>
          {recent.length === 0 ? (
            <div className="sheet">
              <Empty title="No runs on this desk yet.">
                <p>
                  Open a run by its id (Amber gets it back as <code>envelope.run.run_id</code>), or press{" "}
                  <kbd className="mono">⌘K</kbd>. Every run you open stays listed here, with its live status.
                </p>
              </Empty>
            </div>
          ) : (
            <div className="ledger-scroll">
              <table className="ledger" aria-describedby="runs-h">
                <thead>
                  <tr>
                    <th className="station">Run</th>
                    <th>Status</th>
                    <th>Plan</th>
                    <th className="num">Steps</th>
                    <th className="num">Tool calls</th>
                    <th className="num">Tokens in / out</th>
                    <th className="num">Needs you</th>
                    <th><span className="sr-only">Remove</span></th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map(({ id, q }) => (
                    <RunRow key={id} id={id} state={q?.data} loading={q?.isLoading ?? true}
                      error={q?.error ? (q.error as Error).message : null} onForget={() => forget(id)} />
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <aside className="stack">
          <section className="side-card" aria-label="Needs you">
            <h3>Needs you</h3>
            {openItems.length === 0 ? (
              <p className="note">Nothing open on the runs in view.</p>
            ) : (
              <>
                <dl className="kv">
                  {[...byRole.entries()].map(([role, n]) => (
                    <div key={role} style={{ display: "contents" }}>
                      <dt>{role}</dt>
                      <dd>{n} open</dd>
                    </div>
                  ))}
                </dl>
                <Link href="/needs-you" className="btn" data-variant="primary">Answer {openItems.length} item{openItems.length === 1 ? "" : "s"}</Link>
              </>
            )}
          </section>
          <EgressPanel
            profile={profile.data ?? null}
            decisions={egress}
            onSwitchProfile={(id, confirm) =>
              postControl({ command: "switch_profile", args: confirm ? { profile_id: id, confirm } : { profile_id: id } }).then((r) => {
                void profile.refetch();
                return r;
              })
            }
          />
          <section className="side-card" aria-label="API">
            <h3>API</h3>
            {health.data ? (
              <dl className="kv">
                <dt>status</dt>
                <dd><StatusChip status={health.data.status === "ok" ? "complete" : "error"} label={health.data.status} /></dd>
                <dt>schema</dt>
                <dd className="mono">{health.data.schema_version}</dd>
                <dt>specialists</dt>
                <dd>{health.data.specialists.join(", ")}</dd>
              </dl>
            ) : health.error ? (
              <p className="note">{(health.error as Error).message}</p>
            ) : (
              <div className="skeleton" />
            )}
          </section>
        </aside>
      </div>
    </main>
  );
}

function RunRow({ id, state, loading, error, onForget }: {
  id: string; state: RunState | undefined; loading: boolean; error: string | null; onForget: () => void;
}) {
  const open = Object.values(state?.open_items ?? {}).filter((o) => o.state === "open").length;
  return (
    <tr data-testid={`run-row-${id}`}>
      <td className="station"><Link href={runHref(id)}>{id}</Link></td>
      <td>
        {state ? <StatusChip status={state.paused ? "paused" : state.status} /> : loading ? <div className="skeleton" style={{ width: 80 }} /> : <span className="note">{error}</span>}
      </td>
      <td>{state ? `${Object.keys(state.nodes).length} node(s) · ${state.size ?? "?"} · ${state.mode ?? "?"}` : ""}</td>
      <td className="num">{state && <Link href={traceHref(id, { kind: "step" })}>{state.counts.steps}</Link>}</td>
      <td className="num">{state && <Link href={traceHref(id, { kind: "tool" })}>{state.counts.tool_calls}</Link>}</td>
      <td className="num">{state && <Link href={traceHref(id, { kind: "llm" })}>{state.counts.tokens_in} / {state.counts.tokens_out}</Link>}</td>
      <td className="num">{open > 0 ? <Link href={`${runHref(id)}#open-items`} aria-label={`${open} open items on ${id}`}><StatusChip status="open" label={String(open)} /></Link> : state ? "0" : ""}</td>
      <td>
        <button type="button" className="trace-toggle" onClick={onForget} aria-label={`Remove ${id} from this desk`}>
          <X size={14} aria-hidden="true" />
        </button>
      </td>
    </tr>
  );
}
