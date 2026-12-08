import type { InboxItem } from "@/components/NeedsYouInbox";
import type { Finding } from "@/contract";
import { reviewEnvelope } from "@/test/fixtures";
import { prioritizeChatItems } from "./needs-you";

const item = (id: string, fields: Partial<InboxItem> = {}): InboxItem => ({
  open_item_id: id, run_id: "RUN-1", reason_code: "VALUE_CONFLICT",
  owner_role: "procurement_lead", question: "Confirm freight treatment",
  blocking: false, deadline: null, finding_ids: ["F-A"],
  answer_schema: { note: "string" }, state: "open", ...fields,
});
const proto = reviewEnvelope().findings[0]!;
const term = (id: string, polarity: string, bidder = "BID-1"): Finding => ({
  ...proto, finding_id: id, subject_key: id, type: "condition",
  payload: { bidder_id: bidder, taxonomy_code: "X-FRT", polarity },
});

it("ranks blockers, collapses repeated asks, and cross-references contradictory terms", () => {
  const items = [
    item("OI-LOW", { question: "Check a note", finding_ids: [], deadline: "2026-12-01" }),
    item("OI-DUP"),
    item("OI-BLOCK", { blocking: true }),
    item("OI-DIFFERENT", { question: "Confirm who will pay freight", finding_ids: ["F-B"] }),
  ];
  const findings = [term("F-A", "included"), term("F-B", "excluded"), term("F-C", "excluded", "BID-2")];
  const queued = prioritizeChatItems(items, [{ ...reviewEnvelope(), findings }]);
  expect(queued.map((entry) => entry.open_item_id)).toEqual(["OI-BLOCK", "OI-LOW", "OI-DIFFERENT"]);
  expect(queued[0]?.finding_ids).toEqual(["F-A", "F-B"]);
  expect(queued[2]?.finding_ids).toEqual(["F-B", "F-A"]);
});

it("keeps distinct uncovered subjects and lets an answered copy clear its duplicate", () => {
  const items = [
    item("OI-OPEN"),
    item("OI-ANSWERED", { state: "answered" }),
    item("OI-OTHER", { finding_ids: ["F-C"] }),
  ];
  const findings = [term("F-A", "included"), { ...proto, finding_id: "F-C", payload: undefined }];
  expect(prioritizeChatItems(items, [{ ...reviewEnvelope(), findings }])
    .map((entry) => entry.open_item_id)).toEqual(["OI-OTHER", "OI-ANSWERED"]);
});
