/**
 * The reviewer panel's own status words (icon + text, never colour alone). Tones reuse the shared
 * `.chip` tokens; the shared StatusChip is used only for statuses it maps (severity, open items).
 */
import { statusTone } from "@/components/StatusChip";
import type { Finding } from "@/contract";
import {
  CircleCheck,
  CircleDot,
  CircleQuestionMark,
  CircleMinus,
  Hand,
  MessageSquareWarning,
  type LucideIcon,
} from "lucide-react";
import type { ReviewFindingType } from "./selectors";
import { TYPE_LABEL } from "./selectors";

/** The finding's emitted type, toned by its emitted severity. */
export function TypeChip({ type, severity }: { type: ReviewFindingType; severity: Finding["severity"] }) {
  const Icon = type === "no_challenge_raised" ? CircleMinus : MessageSquareWarning;
  return (
    <span className="chip" data-tone={statusTone(severity)} data-type={type}>
      <Icon size={13} strokeWidth={2.25} aria-hidden="true" />
      {TYPE_LABEL[type]}
    </span>
  );
}

type Dispute = NonNullable<Finding["dispute_state"]>;
const DISPUTE: Record<Dispute, [string, LucideIcon, string]> = {
  none: ["quiet", CircleDot, "No dispute"],
  disputed: ["warn", Hand, "Disputed"],
  resolved: ["ok", CircleCheck, "Resolved"],
};

/** The target's `dispute_state` as its stored result says, or "not read" when the result or field is absent. */
export function DisputeChip({ state }: { state: Dispute | null }) {
  const [tone, Icon, word] = state === null ? ["quiet", CircleQuestionMark, "Dispute state not read"] as const : DISPUTE[state];
  return (
    <span className="chip" data-tone={tone} data-dispute={state ?? "unread"}>
      <Icon size={13} strokeWidth={2.25} aria-hidden="true" />
      {word}
    </span>
  );
}

/** An enum value as words (`not_supported` -> "not supported"); null shows "not recorded". */
export function words(value: string | null | undefined): string {
  return value ? value.replaceAll("_", " ") : "not recorded";
}
