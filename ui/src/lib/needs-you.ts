import type { InboxItem } from "@/components/NeedsYouInbox";
import type { Envelope, Finding } from "@/contract";

const termScope = (finding: Finding, requestId: string | undefined) => {
  const { bidder_id: bidder, taxonomy_code: code, polarity } = finding.payload ?? {};
  return typeof bidder === "string" && typeof code === "string" && typeof polarity === "string"
    ? { key: JSON.stringify([requestId, bidder, code]), polarity } : null;
};

const stateRank = { open: 0, answered: 1, expired: 2 };
const duplicateRank = { answered: 0, open: 1, expired: 2 };

function compareItems(a: InboxItem, b: InboxItem): number {
  return stateRank[a.state] - stateRank[b.state]
    || Number(b.blocking) - Number(a.blocking)
    || (a.deadline ?? "\uffff").localeCompare(b.deadline ?? "\uffff");
}

const normalize = (value?: string | null) => value?.trim().replace(/\s+/g, " ").toLowerCase() ?? "";

export function prioritizeChatItems(items: InboxItem[], envelopes: Envelope[]): InboxItem[] {
  const findings = new Map(envelopes.flatMap((env) => env.findings.map((f) => [f.finding_id, f] as const)));
  const requests = new Map(envelopes.map((env) => [env.run.run_id, env.request_id]));
  const findingRequests = new Map(envelopes.flatMap(
    (env) => env.findings.map((f) => [f.finding_id, env.request_id] as const),
  ));
  const terms = new Map<string, { id: string; polarity: string }[]>();
  for (const finding of findings.values()) {
    const scope = termScope(finding, findingRequests.get(finding.finding_id));
    if (scope === null) continue;
    const entries = terms.get(scope.key) ?? [];
    entries.push({ id: finding.finding_id, polarity: scope.polarity });
    terms.set(scope.key, entries);
  }
  const distinct = new Map<string, InboxItem>();
  for (const item of items) {
    const subjects = [...new Set(item.finding_ids.map((id) => findings.get(id)?.subject_key ?? id))].sort();
    const scope = requests.get(item.run_id) ?? item.run_id;
    const key = JSON.stringify([
      scope, item.owner_role, item.reason_code, normalize(item.question), normalize(item.needed),
      item.answer_schema, subjects,
    ]);
    const existing = distinct.get(key);
    if (!existing || duplicateRank[item.state] < duplicateRank[existing.state]
      || (item.state === existing.state && compareItems(item, existing) < 0)) distinct.set(key, item);
  }
  return [...distinct.values()].sort(compareItems).map((item) => {
    const related = new Set(item.finding_ids);
    for (const id of item.finding_ids) {
      const finding = findings.get(id);
      const scope = finding ? termScope(finding, findingRequests.get(id)) : null;
      if (scope === null) continue;
      for (const term of terms.get(scope.key) ?? []) {
        if (term.polarity !== scope.polarity) related.add(term.id);
      }
    }
    return { ...item, finding_ids: [...related] };
  });
}
