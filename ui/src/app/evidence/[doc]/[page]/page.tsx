"use client";
/** Evidence viewer: the cited page with its bbox highlighted, the quote and the verifier checks. */
import dynamic from "next/dynamic";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { ErrorNotice, Loading } from "@/components/Notices";
import { StatusChip } from "@/components/StatusChip";
import { documentFileUrl, useResult } from "@/lib/api";
import { evidenceHref } from "@/lib/links";

const EvidenceViewer = dynamic(() => import("@/components/EvidenceViewer"), {
  ssr: false,
  loading: () => <Loading label="Loading the page" rows={6} />,
});

export default function EvidencePage() {
  return (
    <Suspense fallback={<main className="page"><Loading label="Loading" /></main>}>
      <EvidenceView />
    </Suspense>
  );
}

function EvidenceView() {
  const { doc, page } = useParams<{ doc: string; page: string }>();
  const documentId = decodeURIComponent(doc);
  const pageNo = Number(page) || 1;
  const params = useSearchParams();
  const router = useRouter();
  const resultId = params.get("result");
  const activeId = params.get("evidence");
  const findingId = params.get("finding");
  const result = useResult(resultId);
  const env = result.data;
  const finding = env?.findings.find((f) => f.finding_id === findingId) ?? null;
  // Citations of the finding (in its order), or every citation of the result on this document.
  const chain = env
    ? finding
      ? finding.evidence_ids.map((id) => env.evidence.find((e) => e.evidence_id === id)).filter((e) => e !== undefined)
      : env.evidence.filter((e) => e.document_id === documentId)
    : [];
  const onDoc = env ? env.evidence.filter((e) => e.document_id === documentId) : [];
  const at = chain.findIndex((e) => e.evidence_id === activeId);
  const go = (i: number) => {
    const ev = chain[i];
    if (ev && resultId) router.push(evidenceHref(resultId, ev, findingId ?? undefined));
  };

  return (
    <main className="page">
      <header className="page-head">
        <div>
          <h1>Evidence</h1>
          <p className="sub">
            <span className="mono">{documentId}</span> · page {pageNo}
            {resultId && <> · result <span className="mono">{resultId}</span></>}
          </p>
        </div>
        {finding && (
          <div className="tools">
            <StatusChip status={finding.severity} />
            <span>{finding.statement}</span>
          </div>
        )}
      </header>
      {!resultId ? (
        <div className="notice">Open a citation from a finding: this view needs <code>?result=</code> and <code>?evidence=</code>.</div>
      ) : result.error ? (
        <ErrorNotice error={result.error} />
      ) : !env ? (
        <Loading label="Loading the result" />
      ) : (
        <EvidenceViewer
          file={documentFileUrl(documentId)}
          page={pageNo}
          evidence={onDoc}
          activeId={activeId}
          onSelect={(id) => {
            const ev = onDoc.find((e) => e.evidence_id === id);
            if (ev) router.replace(evidenceHref(resultId, ev, findingId ?? undefined));
          }}
          onStep={(d) => go((at < 0 ? 0 : at) + d)}
          canStep={{ prev: at > 0, next: at >= 0 && at < chain.length - 1 }}
          dispute={{ unavailable: "dispute_finding is not handled by the coordinator yet" }}
        />
      )}
      {env && finding && (
        <p className="note">
          {finding.evidence_ids.length} citation(s) on this finding · <Link href={`/runs/${encodeURIComponent(env.run.run_id)}`}>back to the run</Link>
        </p>
      )}
    </main>
  );
}
