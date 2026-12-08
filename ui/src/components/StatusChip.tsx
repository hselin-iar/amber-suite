/** A recorded status as icon + word + tone (never colour alone; DOC2-overall §2.14). */
import {
  CircleAlert,
  CircleCheck,
  CircleDashed,
  CircleDot,
  CircleMinus,
  CirclePause,
  CircleX,
  Clock,
  Hand,
  Hourglass,
  LoaderCircle,
  OctagonX,
  RefreshCw,
  type LucideIcon,
  type LucideProps,
} from "lucide-react";

export type Tone = "ok" | "run" | "warn" | "bad" | "quiet" | "stale";

const STATUS: Record<string, [Tone, LucideIcon, string]> = {
  pending: ["quiet", CircleDashed, "pending"],
  planned: ["quiet", CircleDot, "planned"],
  running: ["run", LoaderCircle, "running"],
  paused: ["warn", CirclePause, "paused"],
  complete: ["ok", CircleCheck, "complete"],
  partial: ["warn", CircleDashed, "partial"],
  abstained: ["quiet", CircleMinus, "abstained"],
  needs_human: ["warn", Hand, "needs you"],
  blocked: ["bad", OctagonX, "blocked"],
  error: ["bad", CircleAlert, "error"],
  // handoffs, open items, controls
  requested: ["warn", Hourglass, "requested"],
  scheduled: ["run", CircleDot, "scheduled"],
  denied: ["bad", CircleX, "denied"],
  released: ["ok", CircleCheck, "released"],
  open: ["warn", Hand, "open"],
  answered: ["ok", CircleCheck, "answered"],
  expired: ["quiet", Clock, "expired"],
  applied: ["ok", CircleCheck, "applied"],
  rejected: ["bad", CircleX, "rejected"],
  // findings
  info: ["quiet", CircleDot, "info"],
  review: ["warn", CircleAlert, "review"],
  blocking: ["bad", OctagonX, "blocking"],
  fresh: ["ok", CircleCheck, "fresh"],
  stale: ["stale", RefreshCw, "stale"],
  superseded: ["quiet", CircleMinus, "superseded"],
  // generic / check tones (e.g. SC-J1-COVERAGE pass/fail/skipped)
  ok: ["ok", CircleCheck, "ok"],
  bad: ["bad", CircleAlert, "bad"],
  warn: ["warn", CircleAlert, "warn"],
  pass: ["ok", CircleCheck, "pass"],
  fail: ["bad", CircleX, "fail"],
  skipped: ["quiet", CircleMinus, "skipped"],
};

export function statusTone(status: string): Tone {
  return STATUS[status]?.[0] ?? "quiet";
}

/** The status's icon alone, for drawings that place it themselves (the line plan). */
export function StatusIcon({ status, ...props }: { status: string } & LucideProps) {
  const [, Icon] = STATUS[status] ?? (["quiet", CircleDot, status] as const);
  return <Icon {...props} />;
}

export function statusWord(status: string): string {
  return STATUS[status]?.[2] ?? status;
}

export function StatusChip({ status, label }: { status: string; label?: string }) {
  const [tone, Icon, word] = STATUS[status] ?? (["quiet", CircleDot, status] as const);
  return (
    <span className="chip" data-tone={tone} data-status={status}>
      <Icon size={13} strokeWidth={2.25} aria-hidden="true" className={status === "running" ? "animate-spin" : undefined} />
      {label ?? word}
    </span>
  );
}
