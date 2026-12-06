import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { events } from "@/test/fixtures";
import { CommandPalette } from "./CommandPalette";
import { EgressPanel } from "./EgressPanel";
import { ReplayScrubber } from "./ReplayScrubber";

describe("ReplayScrubber", () => {
  const evs = events("pause_resume");
  it("steps back from live and returns to live at the head", () => {
    const onChange = vi.fn();
    const { rerender } = render(<ReplayScrubber events={evs} value={null} onChange={onChange} />);
    const last = evs[evs.length - 1]!.seq;
    expect(screen.getByText(new RegExp(`seq ${last} / ${last}`))).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Previous event" }));
    expect(onChange).toHaveBeenCalledWith(last - 1);
    rerender(<ReplayScrubber events={evs} value={3} onChange={onChange} />);
    fireEvent.change(screen.getByRole("slider"), { target: { value: String(last) } });
    expect(onChange).toHaveBeenLastCalledWith(null);
  });
});

describe("CommandPalette", () => {
  it("filters views and opens a typed run id", async () => {
    const go = vi.fn();
    const openRun = vi.fn();
    render(<CommandPalette open onOpenChange={vi.fn()}
      items={[{ id: "/audit", label: "Audit", group: "Views", onRun: go }, { id: "/compare", label: "Compare", group: "Views", onRun: vi.fn() }]}
      onFreeText={(t) => (t.startsWith("RUN-") ? { id: "o", label: `Open run ${t}`, group: "Open", onRun: openRun } : null)} />);
    const input = screen.getByPlaceholderText(/Go to a view/);
    fireEvent.change(input, { target: { value: "RUN-ABC" } });
    fireEvent.click(await screen.findByText("Open run RUN-ABC"));
    expect(openRun).toHaveBeenCalled();
  });
});

describe("EgressPanel", () => {
  const profile = { id: "private", hash: "p".repeat(64), kind: "private", web_mode: "OFFLINE_SNAPSHOT", location_policy: "LOCAL_ONLY", handoff_gate: "auto" };
  it("shows the profile and demands a typed confirmation to leave private", async () => {
    const onSwitch = vi.fn().mockResolvedValue({ state: "applied" });
    render(<EgressPanel profile={profile} decisions={[]} onSwitchProfile={onSwitch} />);
    expect(screen.getByText("LOCAL_ONLY")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Profile for new runs"), { target: { value: "cloud" } });
    const button = screen.getByRole("button", { name: "Switch" });
    fireEvent.click(button);
    expect(await screen.findByText(/to confirm leaving private/)).toBeInTheDocument();
    expect(onSwitch).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText(/type/), { target: { value: "cloud" } });
    fireEvent.click(button);
    expect(onSwitch).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText(/type/), { target: { value: "SWITCH cloud" } });
    fireEvent.click(button);
    await waitFor(() => expect(onSwitch).toHaveBeenCalledWith("cloud", "SWITCH cloud"));
    expect(await screen.findByText("New runs use cloud.")).toBeInTheDocument();
  });
  it("says a host switch takes effect after the restart", async () => {
    const onSwitch = vi.fn().mockResolvedValue({ state: "applied", detail: { state: "awaiting_host_restart" } });
    render(<EgressPanel profile={profile} decisions={[]} onSwitchProfile={onSwitch} />);
    fireEvent.change(screen.getByLabelText("Profile for new runs"), { target: { value: "cloud" } });
    fireEvent.change(screen.getByLabelText(/type/), { target: { value: "SWITCH cloud" } });
    fireEvent.click(screen.getByRole("button", { name: "Switch" }));
    expect(await screen.findByText("Switch to cloud recorded. It takes effect after the host restarts.")).toBeInTheDocument();
    expect(screen.queryByText("New runs use cloud.")).not.toBeInTheDocument();
  });
});
