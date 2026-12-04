/**
 * Heterogeneity badge (§P.9): the reviewer's recorded `heterogeneity` against the producer, as
 * icon + text; the tooltip names the models the run's `llm.call` events recorded on both sides.
 * Plain CSS badge (the console does not use shadcn).
 */
import { CircleQuestionMark, Copy, GitFork, Shuffle, Split } from "lucide-react";
import type { JudgedPayload } from "@/contract";
import type { ModelRef } from "./selectors";

type Heterogeneity = NonNullable<JudgedPayload["heterogeneity"]>;

const LABEL: Record<Heterogeneity, [typeof Split, string]> = {
  different_family: [Split, "Different family"],
  different_model_same_family: [GitFork, "Same family, different model"],
  same_model: [Copy, "Same model"],
};

const names = (models: readonly ModelRef[]) =>
  models.length === 0 ? "none recorded on this run" : models.map((m) => `${m.provider}/${m.model_id}`).join(", ");

export function HeterogeneityBadge({
  value,
  reviewer,
  producers,
}: {
  /** One recorded value, "mixed" when the rows record different values, null when none do. */
  value: Heterogeneity | "mixed" | null | undefined;
  reviewer: readonly ModelRef[];
  producers: readonly ModelRef[];
}) {
  const [Icon, text] =
    value === "mixed"
      ? [Shuffle, "Mixed heterogeneity across rows"]
      : value
        ? LABEL[value]
        : [CircleQuestionMark, "Heterogeneity not recorded"];
  const tip = `Reviewer: ${names(reviewer)} · Producer: ${names(producers)}`;
  return (
    <span className="rv-badge" data-heterogeneity={value ?? "none"} title={tip}>
      <Icon size={13} strokeWidth={2.25} aria-hidden="true" />
      {text}
      <span className="sr-only">. {tip}</span>
    </span>
  );
}
