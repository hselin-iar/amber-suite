/**
 * Verifier checks on a `verifier.result` event. The contract allows a bare status or the verifier's
 * record (`{status, reason, repairable}`); views draw the status, so read it in one place.
 */
export function checkStatuses(checks: unknown): Record<string, string> {
  return Object.fromEntries(
    Object.entries((checks ?? {}) as Record<string, unknown>).map(([name, v]) => [
      name,
      String(typeof v === "object" && v !== null ? (v as { status?: unknown }).status : v),
    ]),
  );
}
