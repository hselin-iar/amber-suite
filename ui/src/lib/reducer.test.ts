/**
 * Reducer parity (DOC3-overall §3.9): the same `fixtures/events/*.json` files the Python test
 * `tests/unit/events/test_events.py::test_reducer_matches_the_shared_fixture` folds. Each file is
 * `{"events": [...], "state": fold(events)}` written by the Python reducer, so this test fails as
 * soon as the TypeScript fold differs from Python on any recorded stream.
 */
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import type { RunEvent } from "@/contract";
import { fold } from "./reducer";

const FIXTURES = join(__dirname, "..", "..", "..", "fixtures", "events");
const files = readdirSync(FIXTURES).filter((f) => f.endsWith(".json")).sort();

describe("fold matches the Python reducer on the shared fixtures", () => {
  it("finds the shared fixtures", () => {
    expect(files).toEqual(expect.arrayContaining(["pause_resume.json", "gated_handoff.json"]));
  });

  it.each(files)("%s", (file) => {
    const body = JSON.parse(readFileSync(join(FIXTURES, file), "utf8")) as {
      events: RunEvent[];
      state: unknown;
    };
    expect(fold(body.events)).toEqual(body.state);
    // order and duplicates do not matter (resume overlap), as on the Python side
    expect(fold([...body.events].reverse().concat(body.events.slice(0, 5)))).toEqual(body.state);
  });

  it("folds up to at_seq", () => {
    const body = JSON.parse(readFileSync(join(FIXTURES, "pause_resume.json"), "utf8")) as {
      events: RunEvent[];
    };
    const pausedAt = body.events.find((e) => e.kind === "run.paused")!.seq;
    const state = fold(body.events, { atSeq: pausedAt });
    expect(state.paused).toBe(true);
    expect(state.last_seq).toBe(pausedAt);
    expect(state.status).toBe("running");
  });
});
