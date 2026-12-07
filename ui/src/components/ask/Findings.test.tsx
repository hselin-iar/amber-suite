import { fireEvent, render, screen, within } from "@testing-library/react";
import type { Envelope, Finding } from "@/contract";
import { findingRowsOf } from "@/lib/run-data";
import { reviewEnvelope } from "@/test/fixtures";
import { FindingsArtifact } from "./FindingsArtifact";

const base = reviewEnvelope();
const proto = base.findings[0]!;
const finding = (finding_id: string, type: string, payload: Record<string, unknown>, statement: string): Finding =>
  ({ ...proto, finding_id, type, severity: "review", statement, payload, evidence_ids: [] }) as Finding;

const hidden = finding("F-H1", "suspicious_hidden_text", { document_id: "DOC-SYN", page: 3, kind: "tiny_font" }, "hidden text on p.3");
const cannot = finding("F-C1", "verdict_cannot_assess",
  { requirement_id: "REQ-SYN-1", parameter: "unmapped", required_value: "brass", offered_value: null, reason: "cannot_assess" }, "REQ-SYN-1 cannot assess");
const env = (findings: Finding[], result_id = "R-1"): Envelope => ({ ...base, result_id, findings, evidence: [] });

const show = (findings: Finding[], open = vi.fn()) => {
  render(<FindingsArtifact rows={findingRowsOf([env(findings)], [])} unread={[]} stale={[]} verifier={{}} onOpenEvidence={open} />);
  return open;
};

describe("findings, once each and grouped", () => {
  it("keeps one row per finding_id across copies and results", () => {
    const rows = findingRowsOf([env([hidden, hidden, hidden]), env([hidden], "R-2")], []);
    expect(rows).toHaveLength(1);
  });

  it("shows one plain sentence per category and expands to the findings with their sources", () => {
    const open = show([hidden, hidden, cannot]);
    const group = screen.getByRole("button", { name: /Hidden text/ });
    expect(group).toHaveTextContent(/a reader would not see.*tiny type.*1 page of 1 document/i);
    expect(screen.queryByTestId("finding-F-H1")).toBeNull();
    fireEvent.click(group);
    const row = screen.getByTestId("finding-F-H1");
    fireEvent.click(within(row).getByRole("button", { name: /DOC-SYN, p\. 3/ }));
    expect(open).toHaveBeenCalledWith({ documentId: "DOC-SYN", page: 3 });
  });

  it("says what could not be assessed and why", () => {
    show([cannot]);
    fireEvent.click(screen.getByRole("button", { name: /Could not be checked/ }));
    expect(screen.getByTestId("finding-F-C1")).toHaveTextContent(/REQ-SYN-1.*brass.*no offered value/i);
  });

  it("names an unknown type and never uses a banned word", () => {
    show([finding("F-U", "some_new_type", {}, "x")]);
    const t = screen.getByRole("button", { name: /Some new type/ }).textContent!;
    expect(t).not.toMatch(/approved|equivalent|qualified|guaranteed|awarded|accepted/i);
  });
});
