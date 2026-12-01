import { fireEvent, render, screen } from "@testing-library/react";
import { events } from "@/test/fixtures";
import { describe as describeEvent, TraceTimeline } from "./TraceTimeline";

// jsdom has no layout: give the scroll box a size, and render every row through overscan.
beforeAll(() => {
  vi.spyOn(Element.prototype, "clientHeight", "get").mockReturnValue(2000);
  vi.spyOn(Element.prototype, "clientWidth", "get").mockReturnValue(960);
});
afterAll(() => vi.restoreAllMocks());

describe("TraceTimeline", () => {
  const evs = events("console_review");

  it("describes what each event recorded", () => {
    const llm = evs.find((e) => e.kind === "llm.call")!;
    expect(describeEvent(llm)).toBe("mid → replay/replay-mid (LOCAL) · 1840 in / 212 out · 930 ms");
    const gate = evs.find((e) => e.kind === "gate.fired")!;
    expect(describeEvent(gate)).toBe("rule TOY-QTY-1 → needs_human");
  });

  it("renders rows in seq order, expands a payload and links a finding to its producing step", () => {
    const onSelect = vi.fn();
    render(<TraceTimeline events={evs} onSelect={onSelect} height={2000} overscan={100} />);
    expect(screen.getByTestId("trace-1")).toHaveTextContent("run.planned");
    fireEvent.click(screen.getByRole("button", { name: "Expand event 8" }));
    expect(screen.getByLabelText("Payload of event 8")).toHaveTextContent("BLOB-SYN-PROMPT-1");
    const emitted = evs.find((e) => e.kind === "finding.emitted")!;
    const row = screen.getByTestId(`trace-${emitted.seq}`);
    const cite = evs.find((e) => e.kind === "step.started" && e.payload.idempotency_key === "SK-SYN-CITE")!;
    fireEvent.click(row.querySelector(".trace-why button")!);
    expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ seq: cite.seq }));
  });

  it("marks the deep-linked step", () => {
    render(<TraceTimeline events={evs} selectedSeq={5} height={2000} overscan={100} />);
    expect(screen.getByTestId("trace-5")).toHaveAttribute("aria-selected", "true");
  });
});

describe("TraceTimeline keyboard", () => {
  it("moves between rows with the arrow keys and expands with ArrowRight", async () => {
    const evs = events("console_review");
    render(<TraceTimeline events={evs} height={2000} overscan={100} />);
    const first = screen.getByRole("button", { name: /^Event 1,/ });
    first.focus();
    fireEvent.keyDown(first, { key: "ArrowDown" });
    await new Promise((r) => requestAnimationFrame(() => r(null)));
    expect(document.activeElement).toBe(screen.getByRole("button", { name: /^Event 2,/ }));
    fireEvent.keyDown(document.activeElement!, { key: "ArrowRight" });
    expect(screen.getByLabelText("Payload of event 2")).toBeInTheDocument();
  });
});
