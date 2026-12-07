"use client";
/**
 * The cited page beside the conversation (AI Elements Artifact): the source a finding points at,
 * with its region highlighted, the recorded quote and the verifier's checks. Opens from a Sources
 * chip in a finding; the full evidence page stays one link away. A citation in a chat answer has no
 * stored result: it opens the page image of the cited document.
 */
import { ExternalLink } from "lucide-react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useState } from "react";
import { Artifact, ArtifactActions, ArtifactClose, ArtifactContent, ArtifactDescription, ArtifactHeader, ArtifactTitle } from "@/components/ai-elements/artifact";
import { Button } from "@/components/ui/button";
import { documentFileUrl, useResult } from "@/lib/api";
import { evidenceHref } from "@/lib/links";
import { ErrorNotice, Loading } from "../Notices";
import { StatusChip } from "../StatusChip";
import { PageImage } from "./PageImage";

const EvidenceViewer = dynamic(() => import("@/components/EvidenceViewer"), {
  ssr: false,
  loading: () => <Loading label="Loading the page" rows={6} />,
});

export type EvidenceTarget = ResultTarget | { documentId: string; page: number };

interface ResultTarget {
  resultId: string;
  evidenceId: string;
  findingId: string;
}

const PANE = "fixed inset-0 z-40 rounded-none border-0 bg-background md:static md:z-auto md:m-3 md:ml-0 md:w-[min(46vw,760px)] md:shrink-0 md:rounded-lg md:border";

export function EvidencePane({ target, onClose }: { target: EvidenceTarget; onClose: () => void }) {
  if ("resultId" in target) return <ResultPane target={target} onClose={onClose} />;
  const { documentId, page } = target;
  return (
    <Artifact role="complementary" aria-label="Cited source" className={PANE}>
      <ArtifactHeader className="gap-3 bg-card">
        <ArtifactTitle>Source · <span className="font-mono">{documentId}</span>, page {page}</ArtifactTitle>
        <ArtifactActions>
          <ArtifactClose onClick={onClose} aria-label="Close the source" />
        </ArtifactActions>
      </ArtifactHeader>
      <ArtifactContent className="min-h-0 flex-1 overflow-auto p-4">
        <PageImage documentId={documentId} page={page} />
      </ArtifactContent>
    </Artifact>
  );
}

function ResultPane({ target, onClose }: { target: ResultTarget; onClose: () => void }) {
  const result = useResult(target.resultId);
  const env = result.data;
  const finding = env?.findings.find((f) => f.finding_id === target.findingId) ?? null;
  const chain = env && finding
    ? finding.evidence_ids.map((id) => env.evidence.find((e) => e.evidence_id === id)).filter((e) => e !== undefined)
    : [];
  const [activeId, setActiveId] = useState(target.evidenceId);
  const [keyed, setKeyed] = useState(target.evidenceId);
  if (keyed !== target.evidenceId) {
    // a different source was opened from the reply
    setKeyed(target.evidenceId);
    setActiveId(target.evidenceId);
  }
  const active = chain.find((e) => e.evidence_id === activeId) ?? chain[0] ?? env?.evidence.find((e) => e.evidence_id === activeId) ?? null;
  const at = active ? chain.findIndex((e) => e.evidence_id === active.evidence_id) : -1;
  const doc = active?.document_id ?? null;
  const onDoc = env && doc ? env.evidence.filter((e) => e.document_id === doc) : [];

  return (
    <Artifact
      role="complementary"
      aria-label="Cited source"
      className={PANE}
    >
      <ArtifactHeader className="gap-3 bg-card">
        <div className="min-w-0">
          <ArtifactTitle>Source{doc ? <> · <span className="font-mono">{doc}</span></> : null}{active?.locator ? `, page ${active.locator.page}` : ""}</ArtifactTitle>
          {finding && <ArtifactDescription className="line-clamp-2 text-xs">{finding.statement}</ArtifactDescription>}
        </div>
        <ArtifactActions>
          {active && (
            <Button asChild variant="ghost" size="sm" className="text-muted-foreground">
              <Link href={evidenceHref(target.resultId, active, target.findingId)}><ExternalLink className="size-4" aria-hidden="true" /> Full page</Link>
            </Button>
          )}
          <ArtifactClose onClick={onClose} aria-label="Close the source" />
        </ArtifactActions>
      </ArtifactHeader>
      <ArtifactContent className="min-h-0 flex-1 overflow-auto p-4">
        {result.error ? (
          <ErrorNotice error={result.error} />
        ) : !env ? (
          <Loading label="Loading the source" rows={6} />
        ) : !active ? (
          <p className="text-sm text-muted-foreground">This finding cites no source the result recorded.</p>
        ) : !doc ? (
          <div className="flex flex-col gap-2 text-sm">
            <p>This source is a web page or a calculation, not a document page.</p>
            <blockquote className="rounded-md bg-muted px-3 py-2 text-muted-foreground">{active.quote}</blockquote>
            {active.url && <p className="font-mono text-xs break-all text-muted-foreground">{active.url}</p>}
            <StatusChip status={active.verified ? "pass" : "skipped"} label={active.verified ? "quote verified" : "quote not verified"} />
          </div>
        ) : (
          <EvidenceViewer
            file={documentFileUrl(doc)}
            page={active.locator?.page ?? 1}
            evidence={onDoc}
            activeId={active.evidence_id}
            onSelect={setActiveId}
            onStep={(d) => { const ev = chain[(at < 0 ? 0 : at) + d]; if (ev) setActiveId(ev.evidence_id); }}
            canStep={{ prev: at > 0, next: at >= 0 && at < chain.length - 1 }}
            position={chain.length > 0 ? `${(at < 0 ? 0 : at) + 1} of ${chain.length}` : undefined}
            width={600}
            dispute={{ unavailable: "Disputing a finding is not handled by the coordinator yet" }}
          />
        )}
      </ArtifactContent>
    </Artifact>
  );
}
