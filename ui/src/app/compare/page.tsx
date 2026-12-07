"use client";
/** Compare two stored results side by side (cloud vs private, agentic vs pipeline). */
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useMemo, useState } from "react";
import { CompareView } from "@/components/CompareView";
import { ErrorNotice, Loading } from "@/components/Notices";
import { SpecialistMark } from "@/components/Intel";
import { StatusChip } from "@/components/StatusChip";
import { useResult, useResults } from "@/lib/api";
import { resultIdsOf } from "@/lib/run-data";
import { useEventStore, useRunStreams } from "@/lib/sse";
import { evidenceHref } from "@/lib/links";
import { AgreementMatrix } from "@/panels/deployment/AgreementMatrix";
import { LatencyBoxes } from "@/panels/deployment/LatencyBoxes";
import { ParityTable } from "@/panels/deployment/ParityTable";
import { agreementRows, latencyRows, parityLines } from "@/panels/deployment/selectors";
import "@/panels/deployment/deployment.css";

export default function ComparePage() {
  return (
    <Suspense fallback={<main className="page"><Loading label="Loading" /></main>}>
      <Compare />
    </Suspense>
  );
}

function Compare() {
  const params = useSearchParams();
  const router = useRouter();
  const [a, setA] = useState(params.get("a") ?? "");
  const [b, setB] = useState(params.get("b") ?? "");
  const left = useResult(params.get("a"));
  const right = useResult(params.get("b"));
  const [p, setP] = useState(params.get("parity") ?? "");
  const parity = useResult(params.get("parity"));
  const lines = parityLines(parity.data ?? null);
  // results the desk can already name: the finding refs of the runs in view (recorded events)
  const recent = useEventStore((st) => st.recent);
  const streams = useRunStreams(recent);
  const resultIds = useMemo(() => [...new Set(recent.flatMap((id) => resultIdsOf(streams[id]?.events ?? [])))], [recent, streams]);
  const known = useResults(resultIds);
  const go = (next: Record<string, string>) => {
    const q = new URLSearchParams(params.toString());
    for (const [k, v] of Object.entries(next)) {
      if (v) q.set(k, v);
      else q.delete(k);
    }
    router.replace(`/compare?${q.toString()}`);
  };
  return (
    <main className="page">
      <header className="page-head">
        <div>
          <h1>Compare</h1>
          <p className="sub">Two results side by side, findings aligned by subject key. Parity rows, agreement and latency come from a <code>deployment.compare_runs</code> result.</p>
        </div>
        <form className="tools" onSubmit={(e) => { e.preventDefault(); go({ a, b }); }}>
          <label className="sr-only" htmlFor="a">Result A</label>
          <input id="a" className="input mono" placeholder="R-… (A)" value={a} onChange={(e) => setA(e.target.value.trim())} />
          <label className="sr-only" htmlFor="b">Result B</label>
          <input id="b" className="input mono" placeholder="R-… (B)" value={b} onChange={(e) => setB(e.target.value.trim())} />
          <button type="submit" className="btn" data-variant="primary" disabled={!a || !b}>Compare</button>
        </form>
      </header>
      <section aria-label="Results in view" className="stack" data-testid="compare-picker">
        <h2 className="sec-h">Results on the runs in view</h2>
        {resultIds.length === 0 ? (
          <p className="note">No stored results are known to this console yet. Open a run, or paste two result ids above.</p>
        ) : (
          <ul className="pick-list">
            {resultIds.map((id, i) => {
              const env = known[i]?.data;
              return (
                <li key={id} className="pick">
                  {env ? <SpecialistMark id={env.specialist.id} /> : <span className="note">not readable</span>}
                  <span className="mono" title={id}>{id.slice(0, 14)}…</span>
                  {env && <StatusChip status={env.status} />}
                  {env && <span className="note">{env.run.mode} · {env.model_runtime ? `${env.model_runtime.location} ${env.model_runtime.model}` : "code only"}</span>}
                  <span className="pick-act">
                    <button type="button" className="btn" aria-pressed={a === id} onClick={() => setA(id)}>Use as A</button>
                    <button type="button" className="btn" aria-pressed={b === id} onClick={() => setB(id)}>Use as B</button>
                  </span>
                </li>
              );
            })}
          </ul>
        )}
      </section>
      <section aria-label="Parity" className="stack">
        <form className="tools" onSubmit={(e) => { e.preventDefault(); go({ parity: p }); }}>
          <label className="sr-only" htmlFor="parity">compare_runs result</label>
          <input id="parity" className="input mono" placeholder="R-… (compare_runs)" value={p} onChange={(e) => setP(e.target.value.trim())} />
          <button type="submit" className="btn" disabled={!p}>Show parity</button>
        </form>
        {parity.error ? (
          <ErrorNotice error={parity.error} />
        ) : parity.isLoading ? (
          <Loading label="Loading the parity result" />
        ) : parity.data ? (
          <div className="dp-panel">
            <ParityTable envelope={parity.data} />
            <AgreementMatrix rows={agreementRows(lines)} />
            <LatencyBoxes rows={latencyRows(lines)} />
          </div>
        ) : null}
      </section>
      {!params.get("a") || !params.get("b") ? (
        <div className="notice">Choose a result as A and one as B, then press Compare: findings are aligned by subject key and each side keeps its own sources. Parity (cloud against private) needs a stored <code>deployment.compare_runs</code> result id; none is known to this console yet.</div>
      ) : left.error || right.error ? (
        <ErrorNotice error={left.error ?? right.error} />
      ) : !left.data || !right.data ? (
        <Loading label="Loading both results" />
      ) : (
        <CompareView left={left.data} right={right.data}
          findingHref={(env, f) => {
            const ev = env.evidence.find((x) => x.evidence_id === f.evidence_ids[0]);
            return ev ? evidenceHref(env.result_id, ev, f.finding_id) : null;
          }} />
      )}
    </main>
  );
}
