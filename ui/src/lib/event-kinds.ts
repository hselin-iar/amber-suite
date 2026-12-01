/**
 * Core RunEvent kinds (DOC2-overall §2.14, §2.15 C), as `CORE_EVENT_PAYLOADS` in
 * `src/amber/core/contract/events.py`. The SSE stream names each frame by its kind
 * (`event: <kind>`), so the EventSource listens for each one; `tests/e2e/test_console_parity.py`
 * fails when this list and the Python registry drift. Domain kinds come from the panel registry.
 */
export const CORE_EVENT_KINDS = [
  "run.planned",
  "run.started",
  "run.finished",
  "run.paused",
  "run.resumed",
  "step.started",
  "step.finished",
  "budget.changed",
  "llm.started",
  "llm.call",
  "tool.started",
  "tool.call",
  "tool.progress",
  "verifier.result",
  "gate.fired",
  "finding.emitted",
  "finding.stale",
  "finding.recomputed",
  "revision.diffed",
  "handoff.requested",
  "handoff.scheduled",
  "handoff.denied",
  "egress.decision",
  "open_item.created",
  "open_item.answered",
  "open_item.expired",
  "control.requested",
  "control.applied",
  "control.rejected",
  "decision.recorded",
  "deployment.posture_checked",
  "deployment.audit_completed",
] as const;

export type CoreEventKind = (typeof CORE_EVENT_KINDS)[number];
