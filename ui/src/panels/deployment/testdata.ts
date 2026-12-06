/**
 * Test-only data for the deployment panel, all SYNTHETIC. The envelopes are the committed Python
 * goldens (`fixtures/deployment/{check_profile,audit_run}.envelope.json`); the tamper audit, the
 * compare_runs envelope (rows of `fixtures/deployment/parity_report.json`) and the run events are
 * derived from them here, field for field, so nothing is invented beyond the synthetic ids.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { Envelope, Finding, ParityReport, ParityRow, RunEvent } from "@/contract";

const ROOT = join(__dirname, "..", "..", "..", "..", "fixtures", "deployment");
const read = <T,>(name: string): T => JSON.parse(readFileSync(join(ROOT, name), "utf8")) as T;

export const checkProfile = (): Envelope => read<Envelope>("check_profile.envelope.json");
export const auditClean = (): Envelope => read<Envelope>("audit_run.envelope.json");
export const parityReport = (): ParityReport => read<ParityReport>("parity_report.json");

const H = (n: number) => `sha256:${String(n).padStart(64, "0")}`;

function finding(base: Finding, over: Partial<Finding>): Finding {
  return { ...base, ...over };
}

/** DP-PI-LOG-02: a row's destination edited, so the chain breaks at seq 2. */
export function auditTampered(): Envelope {
  const env = auditClean();
  const base = env.findings[0]!;
  const gap = finding(base, {
    finding_id: "F-SYN-DP-GAP-1",
    type: "audit_log_gap",
    severity: "blocking",
    statement: "EgressLog chain breaks at seq 2.",
    payload: {
      gap_kind: "chain_break",
      first_bad_seq: 2,
      rows_checked: 2,
      log_hash_chain_ok: false,
      run_key: "corr:COR-SYN-DC1-RUN-7",
      profile_id: "private",
    },
    values: [
      { ...base.values![0]!, field: "log_rows", value: 2 },
      { ...base.values![0]!, field: "log_hash_chain_ok", value: false },
    ],
  });
  return {
    ...env,
    result_id: "R-SYN-DP-AUDIT-TAMPER",
    status: "blocked",
    findings: [gap, ...env.findings],
    checks_run: env.checks_run.map((c) =>
      c.check_id === "PD-5" ? { ...c, result: "fail", message: "log_rows=2: chain break at seq 2" } : c,
    ),
  };
}

/** A compare_runs envelope: one parity_metric finding per report row, plus a PD-20 gap. */
export function compareRuns(): Envelope {
  const env = auditClean();
  const report = parityReport();
  const base = env.findings[0]!;
  const metric = (row: ParityRow, i: number): Finding =>
    finding(base, {
      finding_id: `F-SYN-DP-PAR-${i}`,
      type: "parity_metric",
      severity: row.flag === "blocking" ? "blocking" : row.flag === "review" ? "review" : "info",
      statement: `${row.metric} for ${row.specialist}`,
      payload: { case_set_hash: report.case_set_hash, baseline_eval_run_id: "EVAL-SYN-CLOUD-1", candidate_eval_run_id: "EVAL-SYN-PRIVATE-1", row },
      values: [],
    });
  const rows: ParityRow[] = [
    ...report.rows,
    { ...report.rows[0]!, metric: "dangerous_error_rate", baseline_value: "2", candidate_value: "3", delta: "1", tolerance: "candidate<=baseline", flag: "blocking" },
    { ...report.rows[0]!, metric: "agreement_2x2", baseline_value: null, candidate_value: null, delta: null, delta_ci95: null, tolerance: null, counts: { both_right: 100, baseline_only: 8, candidate_only: 5, both_wrong: 7 } },
    { ...report.rows[0]!, metric: "latency_p50_ms", baseline_value: "900", candidate_value: "1400", delta: "500", delta_ci95: null, tolerance: null, scope: "per_llm_call", cold: false },
    { ...report.rows[0]!, metric: "latency_p95_ms", baseline_value: "1800", candidate_value: "2600", delta: "800", delta_ci95: null, tolerance: null, scope: "per_llm_call", cold: false },
    { ...report.rows[0]!, metric: "latency_p50_ms", baseline_value: "900", candidate_value: "5200", delta: "4300", delta_ci95: null, tolerance: null, scope: "per_llm_call", cold: true },
  ];
  const findings = rows.map(metric);
  const danger = rows.length - 5;
  const gap = finding(findings[danger]!, {
    finding_id: "F-SYN-DP-PD20",
    type: "parity_gap",
    statement: "dangerous_error_excess for bid_leveling",
    payload: { ...(findings[danger]!.payload as object), gap_kind: "dangerous_error_excess", pd20_fired: true },
  });
  return {
    ...env,
    result_id: "R-SYN-DP-COMPARE-1",
    status: "blocked",
    findings: [...findings, gap],
    checks_run: [],
    open_items: [
      {
        open_item_id: "OI-SYN-DP-PD20",
        reason_code: "POLICY_DECISION_NEEDED",
        finding_ids: [gap.finding_id],
        question: "Keep bid_leveling not validated for private, or set its capability with a reason.",
        owner_role: "it_security_owner",
        from_role: "integration_owner",
        blocking: true,
        answer_schema: {},
        due: null,
        state: "open",
      } as unknown as Envelope["open_items"][number],
    ],
  };
}

function ev(runId: string, seq: number, kind: string, payload: Record<string, unknown>): RunEvent {
  return {
    event_id: `EV-SYN-DP-${runId}-${seq}`,
    run_id: runId,
    seq,
    ts: `2026-12-01T10:00:${String(seq).padStart(2, "0")}Z`,
    kind,
    actor: "system",
    specialist: "private_deployment",
    node_id: null,
    payload,
    payload_hash: H(seq),
  } as unknown as RunEvent;
}

/** The audited run's two egress rows (audit_run golden: seq 1 local model, seq 2 PD-2 block). */
export function decisionEvents(runId = "RUN-SYN-DC1-7"): RunEvent[] {
  return [
    ev(runId, 1, "egress.decision", { destination_class: "local", decision: "allow", rule_id: "PD-0", seq: 1, row_hash: H(101) }),
    ev(runId, 2, "egress.decision", {
      destination_class: "external",
      decision: "block",
      rule_id: "PD-2",
      seq: 2,
      row_hash: H(102),
      caller: "vendor_discovery",
      call_kind: "fetch",
    }),
  ];
}

export function postureEvent(runId: string, seq: number, checkId: string, result: string): RunEvent {
  return ev(runId, seq, "deployment.posture_checked", { check_id: checkId, result, profile_hash: H(5) });
}

export function auditCompleted(runId: string, chainOk: boolean): RunEvent {
  return ev(runId, 9, "deployment.audit_completed", { run_ref: { correlation_id: "COR-SYN-DC1-RUN-7" }, rows: 2, chain_ok: chainOk, blocking_count: chainOk ? 0 : 1 });
}
