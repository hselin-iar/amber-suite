"use client";
/** Compare two stored results side by side (cloud vs private, agentic vs pipeline). */
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { CompareView } from "@/components/CompareView";
import { ErrorNotice, Loading } from "@/components/Notices";
import { useResult } from "@/lib/api";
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
        <div className="notice">Pick two result ids. A result id is on every envelope (<code>result_id</code>) and in each finding&apos;s <code>finding_ref</code>.</div>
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
