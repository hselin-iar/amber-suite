/**
 * Proof card (§P.9): the latest audit's capture check (RT-10 row), its `capture_discrepancy`
 * findings and host-capture evidence. The registered `CaptureSummary` row has no read route, so its
 * fields show the not-served notice. "Run proof" is not a console control: it is
 * `make private-proof` on the host.
 */
import { NotServed } from "@/components/Notices";
import { WordChip } from "./chips";
import { shortHash, words, type ProofView } from "./selectors";

export function ProofCard({ view }: { view: ProofView }) {
  return (
    <section className="side-card" data-testid="dp-proof" aria-label="Proof">
      <h3>Proof</h3>
      <dl className="kv">
        <dt>capture check</dt>
        <dd>
          {view.captureCheck ? (
            <>
              <WordChip word={view.captureCheck.result} /> {view.captureCheck.message}{" "}
              {view.captureCheck.location && <span className="mono note">({view.captureCheck.location})</span>}
            </>
          ) : (
            "not recorded"
          )}
        </dd>
        {view.captureEvidence.map((e) => (
          <div key={e.evidence_id} style={{ display: "contents" }}>
            <dt>capture evidence</dt>
            <dd className="mono" title={e.content_hash}>{e.document_id ?? e.evidence_id} · {shortHash(e.content_hash)}</dd>
          </div>
        ))}
      </dl>
      {view.discrepancies.map((d) => (
        <div key={d.finding.finding_id} className="notice" data-tone="bad">
          <WordChip word={d.finding.severity} label={words(d.payload.discrepancy_kind)} /> non-local packets{" "}
          {d.payload.non_local_packets ?? "not recorded"} · unexplained {d.payload.unexplained_packets ?? "not recorded"}
          {d.payload.capture_id && <span className="mono"> · {d.payload.capture_id}</span>}
        </div>
      ))}
      <NotServed what="The capture summary (tool, window, host background packets, edge drop counter, file sha256)" route="CaptureSummary (no read route)" />
      <p className="note">
        A proof run is <code>make private-proof</code> on the host with the network off; this card shows what the latest audit recorded.
      </p>
    </section>
  );
}
