/**
 * "Egress & profile" and Compare view parts (DOC3-private_deployment §P.9) over the synthetic
 * deployment goldens and data derived from them (`testdata.ts`).
 */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { fold } from "@/lib/reducer";
import type { PanelProps } from "@/panels/types";
import { AgreementMatrix } from "./AgreementMatrix";
import { AllowlistTable } from "./AllowlistTable";
import { DecisionStream } from "./DecisionStream";
import { DenialsChart } from "./DenialsChart";
import { DeploymentPanel } from "./DeploymentPanel";
import { EgressLogTable } from "./EgressLogTable";
import { HashChainVerify } from "./HashChainVerify";
import { LatencyBoxes } from "./LatencyBoxes";
import { ParityTable } from "./ParityTable";
import { PostureChecklist } from "./PostureChecklist";
import { ProfileHeader } from "./ProfileHeader";
import { ProofCard } from "./ProofCard";
import { SecurityEvents } from "./SecurityEvents";
import {
  agreementRows,
  allowlistRows,
  blockingEgress,
  chainView,
  decisionRows,
  denialBars,
  latencyRows,
  parityLines,
  postureRows,
  profileActive,
  proofView,
  securityRows,
  policyItems,
  undeclaredCalls,
} from "./selectors";
import {
  auditClean,
  auditCompleted,
  auditTampered,
  checkProfile,
  compareRuns,
  decisionEvents,
  postureEvent,
} from "./testdata";

vi.mock("./deployment.css", () => ({}));

const FORBIDDEN = /guaranteed|approved|secure|compliant|certified|air-gapped/i;

beforeEach(() => {
  vi.spyOn(Element.prototype, "clientHeight", "get").mockReturnValue(480);
  vi.spyOn(Element.prototype, "clientWidth", "get").mockReturnValue(960);
});
afterEach(() => vi.restoreAllMocks());

describe("ProfileHeader", () => {
  it("shows the profile_active payload with a short hash and the full hash on hover", () => {
    const env = checkProfile();
    const active = profileActive([env]);
    render(<ProfileHeader active={active} profile={null} envelope={env} />);
    const head = screen.getByTestId("dp-profile");
    expect(within(head).getByText("private", { selector: "strong" })).toBeInTheDocument();
    expect(within(head).getByRole("table", { name: "Model registry" })).toHaveTextContent("llamacpp/TBD-local-mid (LOCAL)");
    const hash = within(head).getByTestId("dp-profile-hash");
    // the short form is the first 12 hex digits; the full hash moves whenever a manifest does
    expect(hash.textContent).toBe(`${String(active!.payload.profile_hash).replace(/^sha256:/, "").slice(0, 12)}…`);
    expect(hash.getAttribute("title")).toBe(active!.payload.profile_hash);
    expect(within(head).getByText("none/none (LOCAL)")).toBeInTheDocument();
  });

  it("says the profile result is not read when no check_profile envelope is in view", () => {
    render(<ProfileHeader active={null} profile={{ id: "private", hash: "sha256:abc", kind: "private", web_mode: "OFFLINE_SNAPSHOT_ONLY", location_policy: "LOCAL_ONLY", handoff_gate: "operator" }} envelope={null} />);
    expect(screen.getByText(/No check_profile result read/)).toBeInTheDocument();
    expect(screen.getByText("private (private)")).toBeInTheDocument();
  });
});

describe("AllowlistTable", () => {
  it("shows the empty allowlist text and offers no edit control", () => {
    const active = profileActive([checkProfile()])!;
    render(<AllowlistTable entries={allowlistRows(active.payload)} kind={active.payload.profile_kind} />);
    expect(screen.getByText("Allowlist: [] (private)")).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("lists entries read-only with host:port and decision_ref", () => {
    const entries = [{ entry_id: "AE-SYN-1", kind: "model" as const, host: "api.example.invalid", port: 443, max_class: "internal" as const, expires_at: null, decision_ref: "HD-SYN-1" }];
    render(<AllowlistTable entries={entries} kind="cloud" />);
    const row = screen.getByTestId("dp-allow-AE-SYN-1");
    expect(row).toHaveTextContent("api.example.invalid:443");
    expect(row).toHaveTextContent("HD-SYN-1");
    expect(screen.queryByRole("textbox")).toBeNull();
  });
});

describe("DecisionStream", () => {
  it("lists each egress.decision with seq and row hash, links to the audit row and filters", () => {
    const rows = decisionRows(decisionEvents());
    const onFilter = vi.fn();
    render(<DecisionStream rows={rows} filter={{}} onFilter={onFilter} />);
    const blocked = screen.getByTestId("dp-dec-RUN-SYN-DC1-7-2");
    expect(blocked).toHaveTextContent("PD-2");
    expect(blocked).toHaveTextContent("vendor_discovery");
    expect(within(blocked).getByRole("link", { name: /#2/ }).getAttribute("href")).toBe("/audit?run=RUN-SYN-DC1-7&seq=2#egress-RUN-SYN-DC1-7-2");
    // seq 1 carries only the five locked fields: caller is shown as not in the event
    expect(screen.getByTestId("dp-dec-RUN-SYN-DC1-7-1")).toHaveTextContent("not in event");
    fireEvent.change(screen.getByLabelText("Decision"), { target: { value: "block" } });
    expect(onFilter).toHaveBeenCalledWith({ decision: "block" });
  });

  it("applies the filter it is given", () => {
    render(<DecisionStream rows={decisionRows(decisionEvents())} filter={{ rule_id: "PD-2" }} onFilter={() => {}} />);
    expect(screen.queryByTestId("dp-dec-RUN-SYN-DC1-7-1")).toBeNull();
    expect(screen.getByTestId("dp-dec-RUN-SYN-DC1-7-2")).toBeInTheDocument();
  });

  it("says when no decision was recorded", () => {
    render(<DecisionStream rows={[]} filter={{}} onFilter={() => {}} />);
    expect(screen.getByText(/No egress.decision events/)).toBeInTheDocument();
  });
});

describe("DenialsChart", () => {
  it("draws the emitted counts_by_rule per caller and filters on click", () => {
    const envs = [auditClean()];
    const onSelect = vi.fn();
    render(<DenialsChart bars={denialBars(envs)} undeclared={undeclaredCalls(envs)} blocking={blockingEgress(envs)} onSelect={onSelect} />);
    const bar = screen.getByRole("button", { name: "vendor_discovery PD-2: 1" });
    fireEvent.click(bar);
    expect(onSelect).toHaveBeenCalledWith("vendor_discovery", "PD-2");
    expect(screen.queryByText("Blocking finding")).toBeNull();
  });

  it("shows the blocking badge with icon and text when the server marked a finding blocking", () => {
    const env = auditClean();
    env.findings[0]!.severity = "blocking";
    render(<DenialsChart bars={denialBars([env])} undeclared={[]} blocking={blockingEgress([env])} onSelect={() => {}} />);
    expect(screen.getByText("Blocking finding")).toBeInTheDocument();
  });
});

describe("PostureChecklist", () => {
  it("shows each RT check as icon + text and lets a live event replace the stored result", () => {
    const env = checkProfile();
    render(<PostureChecklist rows={postureRows([env], [postureEvent("RUN-SYN", 4, "RT-02", "fail")])} />);
    const rt01 = screen.getByTestId("dp-posture-RT-01");
    expect(within(rt01).getByText("fail")).toBeInTheDocument();
    expect(rt01).toHaveTextContent("refs_with_issue");
    const rt02 = screen.getByTestId("dp-posture-RT-02");
    expect(within(rt02).getByText("fail")).toBeInTheDocument();
    expect(rt02).toHaveTextContent("live #4");
    expect(rt01.querySelector("svg")).not.toBeNull();
  });

  it("shows a skipped reason and the freshness time as recorded", () => {
    const env = checkProfile();
    const p = env.findings.find((f) => f.type === "runtime_posture_check" && (f.payload as { check_id: string }).check_id === "RT-10")!;
    p.payload = { ...(p.payload as object), result: "skipped", skipped_reason: "docker_desktop", fresh_until: "2026-12-01T10:01:30Z" };
    render(<PostureChecklist rows={postureRows([env], [])} />);
    const row = screen.getByTestId("dp-posture-RT-10");
    expect(row).toHaveTextContent("skipped");
    expect(row).toHaveTextContent("docker desktop");
    expect(row).toHaveTextContent("2026-12-01 10:01:30");
  });
});

describe("HashChainVerify", () => {
  it("runs the audit through the callback and shows the chain check as written", async () => {
    const onRun = vi.fn().mockResolvedValue(undefined);
    const audit = auditClean();
    render(<HashChainVerify view={chainView(audit, [auditCompleted(audit.run.run_id, true)])} audit={audit} onRun={onRun} />);
    expect(screen.getByTestId("dp-chain")).toHaveTextContent("log_rows=2: chain intact");
    expect(screen.getByTestId("dp-chain-completed")).toHaveTextContent("chain_ok true");
    fireEvent.change(screen.getByLabelText("Correlation id of the run"), { target: { value: "COR-SYN-DC1-RUN-7" } });
    fireEvent.click(screen.getByRole("button", { name: /Verify hash chain/ }));
    await waitFor(() => expect(onRun).toHaveBeenCalledWith("COR-SYN-DC1-RUN-7"));
  });

  it("shows the first bad seq of a tampered log", () => {
    const audit = auditTampered();
    render(<HashChainVerify view={chainView(audit, [])} audit={audit} />);
    const gap = screen.getByTestId("dp-chain-gap");
    expect(gap).toHaveTextContent("chain break");
    expect(gap).toHaveTextContent("first bad seq 2");
    expect(screen.getByTestId("dp-chain-values")).toHaveTextContent("log_hash_chain_ok false");
    expect(screen.queryByRole("button", { name: /Verify hash chain/ })).toBeNull();
  });
});

describe("ProofCard", () => {
  it("shows the capture check and says the capture summary is not served; no run-proof control", () => {
    render(<ProofCard view={proofView(auditClean())} />);
    const card = screen.getByTestId("dp-proof");
    expect(card).toHaveTextContent("no non-local packet");
    expect(card).toHaveTextContent("make private-proof");
    expect(within(card).getByText(/is not served by the API yet/)).toBeInTheDocument();
    expect(within(card).queryByRole("button")).toBeNull();
  });
});

describe("SecurityEvents", () => {
  it("lists security findings and policy items; clearing says the control is not served", () => {
    const env = auditClean();
    const base = env.findings[0]!;
    env.findings.push({ ...base, finding_id: "F-SYN-CAN", type: "canary_detected", severity: "blocking", payload: { canary_set_id: "SYN-CANARY-dc1", canary_id: "CAN-SYN-1", home_scope_id: "S-A", found_scope_id: "S-B", locations: [{ location_kind: "envelope", location_ref: "R-SYN-1", count: 1 }] } });
    const envs = [env, compareRuns()];
    render(<SecurityEvents rows={securityRows(envs)} items={policyItems(envs)} />);
    expect(screen.getByTestId("dp-sec-F-SYN-CAN")).toHaveTextContent("CAN-SYN-1");
    const item = screen.getByTestId("dp-item-OI-SYN-DP-PD20");
    fireEvent.click(within(item).getByRole("button", { name: /Clear/ }));
    expect(within(item).getByText(/is not served by the API yet/)).toBeInTheDocument();
  });

  it("says when nothing is open", () => {
    render(<SecurityEvents rows={[]} items={[]} />);
    expect(screen.getByText(/No security finding or policy item/)).toBeInTheDocument();
  });
});

describe("Compare parts", () => {
  it("ParityTable lists flagged rows first with icon + text and carries the PD-20 banner", () => {
    const env = compareRuns();
    render(<ParityTable envelope={env} />);
    const rows = screen.getAllByTestId(/^dp-parity-/);
    expect(rows[0]).toHaveAttribute("data-flag", "blocking");
    expect(within(rows[0]!).getByText("blocking")).toBeInTheDocument();
    const banner = screen.getByTestId("dp-pd20");
    expect(banner).toHaveTextContent("dangerous error excess");
    expect(within(banner).getByRole("link", { name: /OI-SYN-DP-PD20/ })).toBeInTheDocument();
    expect(within(banner).getByText(/is not served by the API yet/)).toBeInTheDocument();
  });

  it("AgreementMatrix shows the four emitted counts and says case traces are not served", () => {
    render(<AgreementMatrix rows={agreementRows(parityLines(compareRuns()))} />);
    const cell = screen.getByRole("button", { name: /candidate only 5/ });
    fireEvent.click(cell);
    expect(screen.getByText(/is not served by the API yet/)).toBeInTheDocument();
  });

  it("LatencyBoxes keeps cold and warm apart", () => {
    render(<LatencyBoxes rows={latencyRows(parityLines(compareRuns()))} />);
    expect(screen.getByText(/per llm call · warm/)).toBeInTheDocument();
    expect(screen.getByText(/per llm call · cold/)).toBeInTheDocument();
  });
});

describe("EgressLogTable (audit view)", () => {
  it("marks the linked row", () => {
    render(<EgressLogTable rows={decisionRows(decisionEvents())} highlight={{ run: "RUN-SYN-DC1-7", seq: 2 }} />);
    const row = document.getElementById("egress-RUN-SYN-DC1-7-2")!;
    expect(row).toHaveAttribute("aria-current", "true");
    expect(row).toHaveTextContent("sha256:0000");
  });
});

describe("DeploymentPanel", () => {
  it("renders every part over the check and audit results without a forbidden word", () => {
    const check = checkProfile();
    const audit = auditClean();
    const events = decisionEvents();
    const props: PanelProps = { envelope: check, events, state: fold([]), evidenceHref: () => null, runEnvelopes: [check, audit] };
    render(<DeploymentPanel {...props} />);
    for (const id of ["dp-profile", "dp-allowlist", "dp-stream", "dp-denials", "dp-posture", "dp-chain", "dp-proof", "dp-security"]) {
      expect(screen.getByTestId(id)).toBeInTheDocument();
    }
    expect(document.body.textContent ?? "").not.toMatch(FORBIDDEN);
    fireEvent.click(screen.getByRole("button", { name: "vendor_discovery PD-2: 1" }));
    expect(screen.queryByTestId("dp-dec-RUN-SYN-DC1-7-1")).toBeNull();
  });
});
