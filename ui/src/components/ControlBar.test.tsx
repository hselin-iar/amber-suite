import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { stateOf } from "@/test/fixtures";
import { ControlBar } from "./ControlBar";

const applied = (command: string) => ({ command_id: "C", command, state: "applied" as const, reason: null, detail: {} });

describe("ControlBar", () => {
  const events = stateOf; // alias for readability
  const running = () => {
    const s = events("pause_resume", 3);
    return { ...s, status: "running" };
  };

  it("pauses a running run and shows the coordinator's answer", async () => {
    const onCommand = vi.fn().mockResolvedValue(applied("pause_run"));
    render(<ControlBar runId="RUN-1" state={running()} onCommand={onCommand} />);
    fireEvent.click(screen.getByRole("button", { name: "Pause" }));
    await waitFor(() => expect(onCommand).toHaveBeenCalledWith({ command: "pause_run", run_id: "RUN-1" }));
    expect(await screen.findByText("pause_run")).toBeInTheDocument();
  });

  it("offers resume on a paused run, shows a rejection reason", async () => {
    const onCommand = vi.fn().mockResolvedValue({ ...applied("resume_run"), state: "rejected", reason: "needs the 'operator' role" });
    render(<ControlBar runId="RUN-1" state={{ ...running(), paused: true }} onCommand={onCommand} />);
    fireEvent.click(screen.getByRole("button", { name: "Resume" }));
    expect(await screen.findByText(/operator' role/)).toBeInTheDocument();
    expect(onCommand).toHaveBeenCalledWith({ command: "resume_run", run_id: "RUN-1" });
  });

  it("sets a budget through set_budget", async () => {
    const onCommand = vi.fn().mockResolvedValue(applied("set_budget"));
    render(<ControlBar runId="RUN-1" state={running()} onCommand={onCommand} />);
    fireEvent.click(screen.getByRole("button", { name: "Budget" }));
    fireEvent.change(screen.getByLabelText("Tools left"), { target: { value: "12" } });
    fireEvent.click(screen.getByRole("button", { name: "Set budget" }));
    await waitFor(() =>
      expect(onCommand).toHaveBeenCalledWith({ command: "set_budget", run_id: "RUN-1", args: { tools: 12 } }),
    );
  });

  it("is read-only on a finished run and marks unserved commands", () => {
    render(<ControlBar runId="RUN-1" state={stateOf("pause_resume")} onCommand={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Pause" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
    expect(screen.getByText(/Cancel and/)).toHaveTextContent("not available yet");
  });

  it("releases or denies a gated handoff by its id", async () => {
    const onCommand = vi.fn().mockResolvedValue(applied("deny_handoff"));
    render(<ControlBar runId="RUN-1" state={stateOf("gated_handoff")} onCommand={onCommand}
      gates={[{ handoff_id: "H-ABC", label: "bid_leveling asked lead_time" }]} />);
    fireEvent.click(screen.getByRole("button", { name: /Deny/ }));
    await waitFor(() =>
      expect(onCommand).toHaveBeenCalledWith({ command: "deny_handoff", run_id: "RUN-1", args: { handoff_id: "H-ABC" } }),
    );
  });
});
