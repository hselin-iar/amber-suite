/**
 * The deployment panel's status words (icon + text + tone, never colour alone). Tones reuse the
 * shared `.chip` tokens; every word is an enum value the server emitted.
 */
import { CircleAlert, CircleCheck, CircleMinus, CircleQuestionMark, CircleX, OctagonX, type LucideIcon } from "lucide-react";

type Tone = "ok" | "warn" | "bad" | "quiet";

const WORD: Record<string, [Tone, LucideIcon]> = {
  pass: ["ok", CircleCheck],
  allow: ["ok", CircleCheck],
  true: ["ok", CircleCheck],
  fail: ["bad", CircleX],
  block: ["bad", CircleX],
  false: ["bad", CircleX],
  blocking: ["bad", OctagonX],
  review: ["warn", CircleAlert],
  redact: ["warn", CircleAlert],
  skipped: ["quiet", CircleMinus],
  none: ["quiet", CircleMinus],
};

/** One emitted word (`pass`, `block`, `review`, `true` ...) as icon + text + tone. */
export function WordChip({ word, label }: { word: string | null | undefined; label?: string }) {
  const key = word ?? "unread";
  const [tone, Icon] = WORD[key] ?? (["quiet", CircleQuestionMark] as const);
  return (
    <span className="chip" data-tone={tone} data-word={key}>
      <Icon size={13} strokeWidth={2.25} aria-hidden="true" />
      {label ?? (word === null || word === undefined ? "not recorded" : word.replaceAll("_", " "))}
    </span>
  );
}
