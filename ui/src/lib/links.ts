/** Deep links (DOC2-overall §2.14: every screen is deep-linkable). */
import type { Evidence } from "@/contract";

const q = (params: Record<string, string | number | null | undefined>) => {
  const s = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== null && v !== undefined && v !== "") s.set(k, String(v));
  const out = s.toString();
  return out ? `?${out}` : "";
};

export const runHref = (runId: string, params: { node?: string } = {}) =>
  `/runs/${encodeURIComponent(runId)}${q(params)}`;

export const traceHref = (runId: string, params: { step?: number; node?: string; kind?: string } = {}) =>
  `/runs/${encodeURIComponent(runId)}/trace${q(params)}`;

/** The evidence viewer for one citation of a stored result. */
export function evidenceHref(resultId: string, ev: Pick<Evidence, "evidence_id" | "document_id" | "locator">, findingId?: string) {
  const doc = ev.document_id ?? "none";
  const page = ev.locator?.page ?? 1;
  return `/evidence/${encodeURIComponent(doc)}/${page}${q({ result: resultId, evidence: ev.evidence_id, finding: findingId })}`;
}

/** `finding_ref` on finding.emitted is `<result_id>#<finding_id>`. */
export function splitFindingRef(ref: string): { resultId: string; findingId: string } | null {
  const at = ref.indexOf("#");
  if (at <= 0) return null;
  return { resultId: ref.slice(0, at), findingId: ref.slice(at + 1) };
}

export const readinessHref = (packageId: string) => `/packages/${encodeURIComponent(packageId)}/readiness`;
