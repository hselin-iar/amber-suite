"use client";
/**
 * Why-challenged drawer (§P.9): the target's statement, values and cited evidence beside the
 * reviewer's own evidence and its TRUE / FALSE / CANNOT_TELL answer per rubric item. Every quote
 * links to its page in the evidence viewer; nothing here is re-judged.
 */
import { X } from "lucide-react";
import Link from "next/link";
import type { Evidence } from "@/contract";
import { evidenceHref, traceHref } from "@/lib/links";
import { DisputeChip, TypeChip, words } from "./chips";
import { isRedactedText, shownValue, verdictOf, type ChallengeRow, type TargetRead } from "./selectors";

function Quote({ ev, href }: { ev: Evidence; href: string | null }) {
  const text = isRedactedText(ev.quote) ? "Price withheld for this viewer" : ev.quote;
  const where = `${ev.document_id ?? "no document"} p.${ev.locator?.page ?? "?"}`;
  return (
    <blockquote className="rv-quote" data-evidence={ev.evidence_id}>
      {href ? <Link href={href}>{text}</Link> : text}
      <div className="note mono">
        {where} · {ev.evidence_id}
      </div>
    </blockquote>
  );
}

function Target({ t }: { t: TargetRead }) {
  if (!t.finding || !t.resultId) {
    return (
      <div className="note">
        Target <span className="mono">{t.findingId}</span> was not returned with this run.
      </div>
    );
  }
  const resultId = t.resultId;
  const first = t.evidence[0];
  const values = t.finding.values ?? [];
  return (
    <div data-testid={`rv-target-${t.findingId}`}>
      <p>{t.finding.statement}</p>
      <p>
        <DisputeChip state={t.finding.dispute_state ?? "none"} />{" "}
        {first && <Link href={evidenceHref(resultId, first, t.findingId)}>Open the producer finding</Link>}
      </p>
      {values.length > 0 && (
        <dl className="kv">
          {values.map((v) => {
            const shown = shownValue(v);
            const ev = t.evidence.find((e) => v.evidence_ids?.includes(e.evidence_id));
            const text = shown.kind === "value" ? shown.text : shown.kind === "redacted" ? "price withheld" : "missing";
            return (
              <div key={v.field}>
                <dt>{words(v.field)}</dt>
                <dd>{ev ? <Link href={evidenceHref(resultId, ev, t.findingId)}>{text}</Link> : text}</dd>
              </div>
            );
          })}
        </dl>
      )}
      {t.evidence.map((ev) => (
        <Quote key={ev.evidence_id} ev={ev} href={evidenceHref(resultId, ev, t.findingId)} />
      ))}
    </div>
  );
}

export function WhyChallengedDrawer({
  row,
  runId,
  reviewerHref,
  onClose,
}: {
  row: ChallengeRow;
  runId: string;
  reviewerHref: (evidenceId: string, findingId?: string) => string | null;
  onClose: () => void;
}) {
  const answers = Object.entries(row.payload.statement_answers ?? {});
  const id = row.finding.finding_id;
  return (
    <aside className="rv-drawer" aria-label="Why challenged" data-testid="rv-drawer">
      <div className="section-head">
        <h3>Why challenged</h3>
        <TypeChip type={row.type} severity={row.finding.severity} />
        <button type="button" className="chip" onClick={onClose} aria-label="Close why challenged">
          <X size={13} aria-hidden="true" /> Close
        </button>
      </div>
      <p>{row.finding.statement}</p>
      <p className="note">
        Verdict {words(verdictOf(row))} · check {words(row.payload.check_kind)} · rubric {row.payload.rubric_version ?? "not recorded"}
      </p>
      <div className="rv-split">
        <div>
          <h4>Target (producer)</h4>
          {row.targets.length === 0 ? <p className="note">No target finding.</p> : row.targets.map((t) => <Target key={t.findingId} t={t} />)}
        </div>
        <div>
          <h4>Reviewer</h4>
          {answers.length > 0 ? (
            <table className="ledger">
              <caption className="sr-only">Rubric answers</caption>
              <thead>
                <tr>
                  <th>Rubric item</th>
                  <th>Answer</th>
                </tr>
              </thead>
              <tbody>
                {answers.map(([item, answer]) => (
                  <tr key={item} aria-selected={item === row.payload.rubric_item}>
                    <td className="mono">{item}</td>
                    <td>{words(answer)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="note">No rubric answers recorded.</p>
          )}
          {row.evidence.map((ev) => (
            <Quote key={ev.evidence_id} ev={ev} href={reviewerHref(ev.evidence_id, id)} />
          ))}
          <p className="note">
            The reviewer&apos;s rationale is in the <Link href={traceHref(runId, { kind: "llm.call" })}>model calls of the trace</Link>.
          </p>
        </div>
      </div>
    </aside>
  );
}
