import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { Envelope } from "@/contract";
import { continueChatHandoff, postControl, useResults } from "@/lib/api";
import { reviewEnvelope } from "@/test/fixtures";
import { TurnAsks } from "./TurnAsks";

vi.mock("@/lib/sse", () => ({ useRunStreams: () => ({}), resumeRun: vi.fn() }));
vi.mock("@/lib/api", () => ({
  continueChatHandoff: vi.fn(),
  postControl: vi.fn(),
  useResults: vi.fn(),
  useRunResultIds: () => [],
}));

describe("chat handoff decisions", () => {
  it.each([
    ["Release", false, true],
    ["Release", true, false],
    ["Deny", false, false],
  ] as const)("%s with live=%s continues only when released after finish", async (button, live, continues) => {
    vi.clearAllMocks();
    const base = reviewEnvelope();
    const original: Envelope = {
      ...base,
      open_items: [{
        ...base.open_items[0]!,
        needed: "Decide H-QUOTE",
        question: "bid_leveling asks lead_time_prediction (BL-HO-2)",
        reason_code: "POLICY_DECISION_NEEDED",
      }],
    };
    const next = { ...base, result_id: "RES-CONTINUED" };
    vi.mocked(useResults).mockReturnValue([{ data: original }] as ReturnType<typeof useResults>);
    vi.mocked(postControl).mockResolvedValue({
      state: "applied", detail: { live }, reason: null, command_id: "CMD-1",
      command: button === "Release" ? "approve_handoff" : "deny_handoff",
    });
    vi.mocked(continueChatHandoff).mockResolvedValue(next);
    const onContinued = vi.fn();
    const onVerdict = vi.fn();
    render(<TurnAsks
      runIds={[original.run.run_id]}
      resultIds={[original.result_id]}
      verdicts={{}}
      onVerdict={onVerdict}
      onContinued={onContinued}
    />);
    await userEvent.click(screen.getByText("Needs you"));
    await userEvent.click(screen.getByRole("button", { name: button }));
    await waitFor(() => expect(onVerdict).toHaveBeenCalledWith("H-QUOTE", button === "Release" ? "released" : "denied"));
    if (continues) {
      expect(continueChatHandoff).toHaveBeenCalledWith("H-QUOTE");
      expect(onContinued).toHaveBeenCalledWith(next, expect.any(Set), expect.any(Set));
    } else {
      expect(continueChatHandoff).not.toHaveBeenCalled();
      expect(onContinued).not.toHaveBeenCalled();
    }
  });
});
