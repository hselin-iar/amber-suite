/**
 * Presentation of stored findings: one row per finding, grouped by type, with a plain-words
 * sentence per group. Words only: counts and places are read from the findings, nothing is
 * re-judged.
 */
import type { Evidence } from "@/contract";
import type { FindingRow } from "./run-data";

type P = Record<string, unknown>;

const RANK: Record<string, number> = { blocking: 0, review: 1, info: 2 };

export interface FindingGroup {
  type: string;
  title: string;
  inference: string;
  severity: string;
  rows: FindingRow[];
}

const words = (s: string) => s.replace(/_/g, " ");
const capital = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const text = (v: unknown) => (typeof v === "string" && v.trim() !== "" ? v : typeof v === "number" ? String(v) : null);

/** The cited page of a finding that carries no evidence row, only `payload.document_id` and `page`. */
export function payloadSource(row: FindingRow): { documentId: string; page: number } | null {
  const p = (row.finding.payload ?? {}) as P;
  const documentId = text(p.document_id);
  const page = Number(p.page);
  return row.evidence.length === 0 && documentId && Number.isInteger(page) && page > 0 ? { documentId, page } : null;
}

/** One evidence row per distinct source: a document page, a web address, or the calculation. */
export function distinctSources(evidence: Evidence[]): Evidence[] {
  const by = new Map<string, Evidence>();
  for (const ev of evidence) {
    const key = ev.document_id ? `${ev.document_id}#${ev.locator?.page ?? ""}` : (ev.url ?? "calculation");
    if (!by.has(key)) by.set(key, ev);
  }
  return [...by.values()];
}

function anomalyPlaces(rows: FindingRow[]): string {
  const locations = rows.flatMap((row) => {
    const payload = (row.finding.payload ?? {}) as P;
    const doc = text(payload.document_id);
    const page = Number(payload.page);
    if (doc && Number.isInteger(page) && page > 0) return [`${doc}, page ${page}`];
    return distinctSources(row.evidence).flatMap((source) =>
      source.document_id && source.locator ? [`${source.document_id}, page ${source.locator.page}`] : []);
  });
  return locations.length === 0 ? "" : ` in ${[...new Set(locations)].join("; ")}`;
}

function places(rows: FindingRow[]): string | null {
  const pages = new Set<string>();
  const docs = new Set<string>();
  for (const r of rows) {
    const own = payloadSource(r);
    const all = own ? [[own.documentId, own.page] as const] : r.evidence.flatMap((e) => (e.document_id ? [[e.document_id, e.locator?.page] as const] : []));
    for (const [doc, page] of all) {
      docs.add(doc);
      pages.add(`${doc}#${page ?? ""}`);
    }
  }
  return docs.size === 0 ? null : `${plural(pages.size, "page")} of ${plural(docs.size, "document")}`;
}

/** What could not be assessed, and why, from the compliance verdict payload. */
export function cannotAssess(payload: P): string {
  const parameter = text(payload.parameter);
  const required = [text(payload.required_value), text(payload.required_unit)].filter(Boolean).join(" ");
  const what = [
    `requirement ${text(payload.requirement_id) ?? "(not named)"}`,
    parameter && parameter !== "unmapped" ? `, ${words(parameter)}` : "",
    required ? ` (asks for ${required})` : "",
  ].join("");
  const why: string[] = [];
  const reason = text(payload.reason);
  if (reason && reason !== "cannot_assess") why.push(words(reason));
  if (payload.offered_value === null || payload.offered_value === undefined) why.push("no offered value was found in the submittal");
  if (payload.value_unverified === true) why.push("the offered value could not be verified on the page");
  if (parameter === "unmapped") why.push("the requirement does not match a parameter Amber can compare");
  return `Could not check ${what}: ${why.join("; ") || "no reason was recorded"}.`;
}

/** A statement as shown: a baseline line id becomes that line's own words, taken from the
 *  run's baseline_line findings. The stored statement is not changed. */
export function readableStatements(rows: FindingRow[]): (statement: string) => string {
  const lines = new Map<string, string>();
  for (const r of rows) {
    if (r.finding.type !== "baseline_line") continue;
    const p = (r.finding.payload ?? {}) as P;
    const id = text(p.baseline_line_id);
    const own = text(p.text);
    if (id && own) lines.set(id, `“${own.replace(/\s+/g, " ").slice(0, 90)}”`);
  }
  const byId = new Map(rows.map((r) => [r.finding.finding_id, r.finding.statement]));
  return (statement) =>
    statement
      // The reviewer names the finding it checked by id: say what that finding says.
      .replace(/ \(source_support(?:, [A-Z0-9-]+)?\)/g, "")
      .replace(/F-[A-Z0-9]{20,}/g, (id) => (byId.has(id) ? `“${byId.get(id)}”` : "another finding"))
      .replace(/bln-[0-9A-Za-z]+/g, (id) => lines.get(id) ?? "an item");
}

/** The extra plain sentence under one finding, where its statement alone does not explain it. */
export function explain(row: FindingRow): string | null {
  return row.finding.type === "verdict_cannot_assess" ? cannotAssess((row.finding.payload ?? {}) as P) : null;
}

function describeGroup(type: string, rows: FindingRow[]): { title: string; inference: string } {
  const n = rows.length;
  const where = places(rows);
  const on = where ? ` on ${where}` : "";
  const payloads = rows.map((r) => (r.finding.payload ?? {}) as P);
  if (type === "suspicious_hidden_text") {
    const KINDS: Record<string, string> = { tiny_font: "tiny type", near_white: "near-white type", off_page: "text placed off the page", zero_opacity: "fully transparent text" };
    const kinds = [...new Set(payloads.flatMap((p) => (text(p.kind) ? [KINDS[String(p.kind)] ?? words(String(p.kind))] : [])))];
    return { title: "Hidden text", inference: `Text a reader would not see${kinds.length ? ` (${kinds.join(", ")})` : ""} was found${anomalyPlaces(rows)}. Review the cited pages before relying on the document.` };
  }
  if (type === "injection_text_quoted") {
    return { title: "Instruction-like text", inference: `${plural(n, "passage")} that read like instructions to software ${n === 1 ? "was" : "were"} quoted${anomalyPlaces(rows)}. Treat ${n === 1 ? "it" : "them"} as document content only.` };
  }
  if (type === "verdict_cannot_assess") {
    return { title: "Could not be checked", inference: n === 1 ? cannotAssess(payloads[0]!) : `${plural(n, "requirement")} could not be checked against the submittal${where ? ` (${where})` : ""}; each says why below.` };
  }
  if (type === "submittal_summary") {
    const total = (k: string) => payloads.reduce((s, p) => s + (Number(p[k]) || 0), 0);
    const verdicts = new Map<string, number>();
    for (const p of payloads) for (const [k, v] of Object.entries((p.by_verdict ?? {}) as P)) verdicts.set(k, (verdicts.get(k) ?? 0) + Number(v));
    const split = [...verdicts].map(([k, v]) => `${v} ${words(k)}`).join(", ");
    return { title: "Submittal summary", inference: `${plural(total("requirements_checked"), "requirement")} checked${split ? ` (${split})` : ""}, ${total("requirements_unchecked")} not checked.` };
  }
  const title = capital(words(type));
  const say = (inference: string) => ({ title, inference });
  if (type === "line_mapping") {
    const by = new Map<string, number>();
    for (const p of payloads) {
      const status = text(p.mapping_status);
      if (status) by.set(status, (by.get(status) ?? 0) + 1);
    }
    const split = [...by].map(([k, v]) => `${v} ${k === "silent" ? "not mentioned" : words(k)}`).join(", ");
    return say(`${plural(n, "specification item")} compared with the offers${split ? `: ${split}` : ""}.`);
  }
  if (type === "exclusion" || type === "condition" || type === "qualification") {
    return say(`${plural(n, "clause")} in the offers ${n === 1 ? "says" : "say"} what is included, charged extra or conditional${on}; read ${n === 1 ? "it" : "them"} before comparing prices.`);
  }
  if (type === "adjustment") return say(`${plural(n, "item")} ${n === 1 ? "needs" : "need"} an amount added, or stay open, before prices compare like for like.`);
  if (type === "commercial_risk") return say(`${plural(n, "commercial term")} could change what you pay${on}.`);
  if (type === "baseline_line") return say(`${plural(n, "requirement")} from the specification ${n === 1 ? "forms" : "form"} the comparison list${on}.`);
  if (type === "missing_evidence") return say(`${plural(n, "statement")} had no source that could be read.`);
  if (type === "source_mismatch") return say(`The reviewer thinks ${plural(n, "reading")} may not match the quoted source; check ${n === 1 ? "it" : "them"}.`);
  if (type === "review_inconclusive") return say(`The reviewer could not decide on ${plural(n, "finding")}; a person should check ${n === 1 ? "it" : "them"}.`);
  // Any other kind: its own words, so the group always says something about this run.
  const first = readableStatements(rows)(rows[0]!.finding.statement);
  return say(n === 1 ? first : `${first} (${n - 1} more like this.)`);
}

/** Groups in order of their most severe finding. */
export function groupFindings(rows: FindingRow[]): FindingGroup[] {
  const by = new Map<string, FindingRow[]>();
  for (const r of rows) by.set(r.finding.type, [...(by.get(r.finding.type) ?? []), r]);
  const rank = (s: string) => RANK[s] ?? 9;
  return [...by]
    .map(([type, list]) => {
      const sorted = [...list].sort((a, b) => rank(a.finding.severity) - rank(b.finding.severity));
      return { type, ...describeGroup(type, sorted), severity: sorted[0]!.finding.severity, rows: sorted };
    })
    .sort((a, b) => rank(a.severity) - rank(b.severity));
}
