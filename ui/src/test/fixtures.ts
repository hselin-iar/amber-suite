/** The shared recorded fixtures (written by the Python side), for component tests. */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { Envelope, RunEvent } from "@/contract";
import { fold } from "@/lib/reducer";

const ROOT = join(__dirname, "..", "..", "..", "fixtures", "events");

export function events(name: string): RunEvent[] {
  return (JSON.parse(readFileSync(join(ROOT, `${name}.json`), "utf8")) as { events: RunEvent[] }).events;
}

export function reviewEnvelope(): Envelope {
  return JSON.parse(readFileSync(join(ROOT, "console", "console_review.envelope.json"), "utf8")) as Envelope;
}

export function stateOf(name: string, atSeq?: number) {
  return fold(events(name), { atSeq });
}
