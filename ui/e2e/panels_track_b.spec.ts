import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { expect, test, type Page } from "@playwright/test";
import { guardNetwork } from "./helpers";

const PDF_BYTES = readFileSync(
  fileURLToPath(new URL("../../fixtures/ingest/table60.pdf", import.meta.url)),
);

function sseBody(events: Record<string, unknown>[]): string {
  return events
    .map((ev) => `id: ${String(ev.seq)}\nevent: ${String(ev.kind)}\ndata: ${JSON.stringify(ev)}\n\n`)
    .join("");
}

function makeEvent(
  seq: number,
  runId: string,
  specialist: string,
  kind: string,
  payload: Record<string, unknown>,
) {
  return {
    seq,
    event_id: `EV-${runId}-${seq}`,
    run_id: runId,
    request_id: `REQ-${runId}`,
    correlation_id: `COR-${runId}`,
    scope_id: "SCOPE-1",
    node_id: `N-${specialist}`,
    edge_id: null,
    parent_run_id: null,
    parent_span_id: null,
    span_id: `SP-${seq}`,
    step_id: `ST-${seq}`,
    specialist,
    ts: `2026-12-01T12:00:0${seq}Z`,
    actor: specialist,
    kind,
    payload,
    payload_hash: `ph-${seq}`,
  };
}

async function mountMockRun(
  page: Page,
  opts: {
    runId: string;
    resultId: string;
    events: Record<string, unknown>[];
    envelope: Record<string, unknown>;
    onAnswer?: () => { nextEvents: Record<string, unknown>[]; nextEnvelope?: Record<string, unknown> };
  },
) {
  let currentEvents = [...opts.events];
  let currentEnvelope = opts.envelope;

  await page.route("**/api/v1/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    if (path === `/api/v1/runs/${opts.runId}/events`) {
      const afterParam = Number(url.searchParams.get("after_seq") ?? "0");
      const lastEventId = Number(route.request().headers()["last-event-id"] ?? "0");
      const afterSeq = Math.max(afterParam, lastEventId);
      const pending = currentEvents.filter((e) => Number(e.seq) > afterSeq);
      await route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        body: sseBody(pending),
      });
      return;
    }
    if (path === `/api/v1/results/${opts.resultId}`) {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(currentEnvelope),
      });
      return;
    }
    if (path === "/api/v1/documents/D-SYN-TABLE60/original") {
      await route.fulfill({
        status: 200,
        contentType: "application/pdf",
        body: PDF_BYTES,
      });
      return;
    }
    if (path === "/api/v1/controls" && route.request().method() === "POST") {
      const body = JSON.parse(route.request().postData() ?? "{}") as { command?: string };
      if (opts.onAnswer) {
        const update = opts.onAnswer();
        currentEvents = [...currentEvents, ...update.nextEvents];
        if (update.nextEnvelope) currentEnvelope = update.nextEnvelope;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ state: "applied", command: body.command ?? "answer_open_item" }),
      });
      return;
    }
    await route.fallback();
  });
}

test("compliance flow: blocking cell bbox + Q-DEV-UND stale/recomputed", async ({ page }) => {
  const external = await guardNetwork(page);
  const runId = "RUN-SC-E2E";
  const resultId = "RES-SC-E2E";
  const findingId = "F-SC-BLK";
  const openItemId = "OI-Q-DEV-UND";

  const baseEnv: Record<string, unknown> = {
    as_of: "2026-12-01",
    assumptions: [],
    checks_run: [{ check_id: "SC-J1-COVERAGE", result: "pass", location: "part2", message: "Part 2 covered" }],
    correlation_id: "COR-1",
    created_at: "2026-12-01T12:00:00Z",
    depends_on: [],
    errors: [],
    evidence: [
      {
        evidence_id: "E-REQ",
        tier: "document_table",
        side: "requirement",
        document_id: "D-SYN-TABLE60",
        document_version_hash: "sha-1",
        content_hash: "c-1",
        quote: "7 SYN-ITEM-007 0.15 211.03 3,349.71",
        verified: true,
        locator: { page: 1, bbox: [54.0, 207.2, 484.1, 216.2], table_id: "T1", row: 7, col: null },
        verifier_log: { V1: "pass", V2: "pass", V3: "pass", V4: "pass" },
      },
      {
        evidence_id: "E-OFF",
        tier: "document_table",
        side: "claim",
        document_id: "D-SYN-TABLE60",
        document_version_hash: "sha-1",
        content_hash: "c-2",
        quote: "4 SYN-ITEM-004 4.148 692.16 7,628.12",
        verified: true,
        locator: { page: 1, bbox: [54.0, 147.2, 484.1, 156.2], table_id: "T1", row: 4, col: null },
        verifier_log: { V1: "pass", V2: "pass", V3: "pass", V4: "pass" },
      },
    ],
    findings: [
      {
        finding_id: "F-REQ-1",
        type: "requirement_record",
        subject_key: "SK-R1",
        severity: "info",
        statement: "Standby rating",
        confidence: { kind: "extraction", method: "code", calibration: "uncalibrated", band: "high" },
        evidence_ids: ["E-REQ"],
        payload: {
          requirement_id: "REQ-01",
          requirement_set_id: "RS-1",
          section: "26 32 15",
          article: "2.1 Generator",
          parameter: "standby_kw",
          safety_class: true,
          must_check: true,
          obligation: "required",
          operator: "ge",
          unit: "kW",
          value: 2000,
          source_kind: "spec_part2",
          status: "active",
        },
      },
      {
        finding_id: findingId,
        type: "verdict_deviation_undisclosed",
        subject_key: "SK-V1",
        severity: "blocking",
        statement: "Undisclosed deviation",
        confidence: { kind: "judgment", method: "code", calibration: "uncalibrated", band: "high" },
        evidence_ids: ["E-REQ", "E-OFF"],
        freshness: "fresh",
        dispute_state: "none",
        payload: {
          pair_key: "REQ-01::ITEM-A",
          requirement_id: "REQ-01",
          requirement_set_id: "RS-1",
          offered_key: "ITEM-A",
          offered_item_id: "SYN-2000",
          product_id: "SYN-2000",
          parameter: "standby_kw",
          operator: "ge",
          verdict: "deviation_undisclosed",
          margin: -150,
          required_unit: "kW",
          required_value: 2000,
          required_condition: {},
          computation_id: "CMP-1",
          reason: "Undisclosed deviation",
          safety_class: true,
          must_check: true,
        },
      },
    ],
    handoff_requests: [],
    model_runtime: null,
    open_items: [
      {
        open_item_id: openItemId,
        reason_code: "DEVIATION_UNDISCLOSED",
        owner_role: "design_professional",
        from_role: "spec_submittal_compliance",
        blocking: true,
        deadline: "2026-12-10",
        question: "Confirm Q-DEV-UND disposition",
        needed: "disposition",
        answer_schema: {
          type: "object",
          required: ["disposition"],
          properties: { disposition: { type: "string", title: "Disposition" } },
        },
        finding_ids: [findingId],
      },
    ],
    request_id: "REQ-SC-E2E",
    result_id: resultId,
    review: { reviewer_role: "design_professional", status: "REQUIRED", reason_codes: ["DEVIATION_UNDISCLOSED"] },
    run: {
      run_id: runId,
      mode: "pipeline",
      prompt_version: "1.0.0",
      rule_pack_version: "1.0.0",
      profile_hash: "p1",
      duration_ms: 100,
      cost_estimate: 0,
      budget_used: { tools: 2, tokens: 0 },
      capability_downgrade: false,
      egress_log_ref: null,
      reviewer_same_family: false,
      weights_sha256: null,
    },
    schema_version: "1.0.0",
    specialist: { id: "spec_submittal_compliance", version: "1.0.0" },
    status: "needs_human",
    summary: "1 undisclosed deviation",
    valid_until: null,
  };

  const baseEvents = [
    makeEvent(1, runId, "spec_submittal_compliance", "run.planned", {
      size: "small",
      mode: "pipeline",
      profile_id: "cloud",
      profile_hash: "p1",
      budgets: { small: { tools: 10, tokens: 1000 } },
      nodes: [{ node_id: "N-SC", specialist: "spec_submittal_compliance", tool: "check_submittal", depends_on: [], budget_max: { tools: 10 } }],
      edges: [],
    }),
    makeEvent(2, runId, "spec_submittal_compliance", "finding.emitted", {
      finding_id: findingId,
      finding_ref: `${resultId}#${findingId}`,
      evidence_ids: ["E-REQ", "E-OFF"],
      producing_step_ids: ["ST-1"],
    }),
    makeEvent(3, runId, "spec_submittal_compliance", "open_item.created", {
      open_item_id: openItemId,
      reason_code: "DEVIATION_UNDISCLOSED",
      owner_role: "design_professional",
      blocking: true,
      deadline: "2026-12-10",
      finding_ids: [findingId],
      answer_schema: {
        type: "object",
        required: ["disposition"],
        properties: { disposition: { type: "string", title: "Disposition" } },
      },
    }),
    makeEvent(4, runId, "spec_submittal_compliance", "run.finished", { status: "needs_human", result_ids: [resultId] }),
  ];

  await mountMockRun(page, {
    runId,
    resultId,
    events: baseEvents,
    envelope: baseEnv,
    onAnswer: () => ({
      nextEvents: [
        makeEvent(5, runId, "spec_submittal_compliance", "open_item.answered", { open_item_id: openItemId }),
        makeEvent(6, runId, "spec_submittal_compliance", "finding.stale", {
          finding_id: findingId,
          freshness_from: "fresh",
          freshness_to: "stale",
          via: [openItemId],
          cause: { kind: "open_item", ref: openItemId, version_hash: "h2" },
        }),
        makeEvent(7, runId, "spec_submittal_compliance", "finding.recomputed", {
          finding_id: findingId,
          early_cutoff: false,
          output_hash_before: "h1",
          output_hash_after: "h2",
        }),
      ],
    }),
  });

  await page.goto(`/runs/${runId}?item=${openItemId}`);
  const cell = page.getByTestId("cell-REQ-01-ITEM-A");
  await expect(cell).toBeVisible();
  await cell.click();

  const drawer = page.getByTestId("cell-drawer");
  await expect(drawer).toBeVisible();
  const bboxLink = drawer.getByRole("link", { name: /Open PDF bbox/ }).first();
  await expect(bboxLink).toHaveAttribute("href", /\/evidence\/D-SYN-TABLE60\/1/);

  await drawer.getByRole("button", { name: "Close cell drawer" }).click();

  const itemCard = page.getByTestId(`item-${openItemId}`);
  await itemCard.getByLabel(/Disposition/).fill("R&R requested");
  await itemCard.getByRole("button", { name: "Send answer" }).click();
  await expect(itemCard.locator('[data-status="answered"]')).toBeVisible();
  await expect(page.getByTestId("cell-REQ-01-ITEM-A")).toContainText("recomputed");
  expect(external).toEqual([]);
});

test("schedule risk flow: weak link confirm + scenario claim headers + sra", async ({ page }) => {
  const external = await guardNetwork(page);
  const runId = "RUN-SR-E2E";
  const resultId = "RES-SR-E2E";

  const env: Record<string, unknown> = {
    as_of: "2026-12-01",
    assumptions: [],
    checks_run: [],
    correlation_id: "COR-SR",
    created_at: "2026-12-01T12:00:00Z",
    depends_on: [],
    errors: [],
    evidence: [],
    findings: [
      {
        finding_id: "F-H1",
        type: "schedule_health",
        subject_key: "SK-H1",
        severity: "review",
        statement: "Restricted",
        confidence: { kind: "extraction", method: "code", calibration: "uncalibrated", band: "high" },
        evidence_ids: [],
        payload: { schedule_version_id: "V1", data_date: "2026-12-01", health_status: "restricted", flagged_check_ids: ["DCMA-01"], restrict_reasons: ["Open ends"] },
      },
      {
        finding_id: "F-L1",
        type: "item_link",
        subject_key: "SK-L1",
        severity: "review",
        statement: "Weak link",
        confidence: { kind: "match", method: "code", calibration: "uncalibrated", band: "low" },
        evidence_ids: [],
        payload: { item_id: "GEN-1", activity_ref: "ACT-DEL-GEN", chain_stage: "DELIVER", link_basis: "text_only", link_status: "proposed", alternate_activity_refs: [] },
      },
      {
        finding_id: "F-C1",
        type: "delivery_risk_class",
        subject_key: "SK-C1",
        severity: "review",
        statement: "Watch",
        confidence: { kind: "judgment", method: "code", calibration: "uncalibrated", band: "medium" },
        evidence_ids: [],
        payload: { item_id: "GEN-1", risk_class: "watch", decision_date: "2026-12-15", rule_ids: ["SR-7"] },
      },
    ],
    handoff_requests: [],
    model_runtime: null,
    open_items: [],
    request_id: "REQ-SR",
    result_id: resultId,
    review: { reviewer_role: null, status: "NOT_REQUIRED" },
    run: {
      run_id: runId,
      mode: "pipeline",
      prompt_version: "1.0.0",
      rule_pack_version: "1.0.0",
      profile_hash: "p1",
      duration_ms: 100,
      cost_estimate: 0,
      budget_used: { tools: 2, tokens: 0 },
      capability_downgrade: false,
      egress_log_ref: null,
      reviewer_same_family: false,
      weights_sha256: null,
    },
    schema_version: "1.0.0",
    specialist: { id: "schedule_delivery_risk", version: "1.0.0" },
    status: "complete",
    summary: "Restricted schedule",
    valid_until: null,
  };

  await mountMockRun(page, {
    runId,
    resultId,
    envelope: env,
    events: [
      makeEvent(1, runId, "schedule_delivery_risk", "run.planned", {
        size: "small",
        mode: "pipeline",
        profile_id: "cloud",
        profile_hash: "p1",
        budgets: {},
        nodes: [{ node_id: "N-SR", specialist: "schedule_delivery_risk", tool: "assess_delivery_risk", depends_on: [], budget_max: {} }],
        edges: [],
      }),
      makeEvent(2, runId, "schedule_delivery_risk", "finding.emitted", {
        finding_id: "F-H1",
        finding_ref: `${resultId}#F-H1`,
        evidence_ids: [],
        producing_step_ids: ["ST-1"],
      }),
      makeEvent(3, runId, "schedule_delivery_risk", "run.finished", { status: "complete", result_ids: [resultId] }),
    ],
  });

  await page.goto(`/runs/${runId}`);
  const srPanel = page.getByTestId("schedule-risk-panel");
  await expect(srPanel).toBeVisible();
  await expect(srPanel.getByText("restricted", { exact: true })).toBeVisible();
  await srPanel.getByTestId("confirm-link-btn-GEN-1").click();
  await srPanel.getByRole("button", { name: "Submit confirmation" }).click();
  await expect(srPanel.getByText(/confirmed \(ACT-DEL-GEN\)/)).toBeVisible();
  expect(external).toEqual([]);
});

test("bid leveling flow: price hidden when redacted", async ({ page }) => {
  const external = await guardNetwork(page);
  const runId = "RUN-BL-HIDDEN";
  const resultId = "RES-BL-HIDDEN";

  const env: Record<string, unknown> = {
    as_of: "2026-12-01",
    assumptions: [],
    checks_run: [{ check_id: "BL-CANARY", result: "pass", location: "isolation", message: "isolated" }],
    correlation_id: "COR-BL",
    created_at: "2026-12-01T12:00:00Z",
    depends_on: [],
    errors: [],
    evidence: [],
    findings: [
      {
        finding_id: "F-RNG-H",
        type: "leveled_range",
        subject_key: "SK-RNG-H",
        severity: "info",
        statement: "[REDACTED]",
        confidence: { kind: "judgment", method: "code", calibration: "uncalibrated", band: "high" },
        evidence_ids: [],
        values: [{ field: "leveled_low_amount", status: "missing", value: null }],
        payload: {
          package_id: "PKG-1",
          bidder_id: "BID-A",
          bidder_state: "levelable",
          holds: [],
          currency: "USD",
          computation_id: "CMP-1",
          range_open: false,
          unpriced_line_count: 0,
          base_price_amount: "[REDACTED]",
          stated_adjustment_amount: "[REDACTED]",
          estimated_adjustment_low_amount: "[REDACTED]",
          estimated_adjustment_high_amount: "[REDACTED]",
          leveled_low_amount: "[REDACTED]",
          leveled_high_amount: "[REDACTED]",
        },
      },
    ],
    handoff_requests: [],
    model_runtime: null,
    open_items: [],
    request_id: "REQ-BL",
    result_id: resultId,
    review: { reviewer_role: null, status: "NOT_REQUIRED" },
    run: {
      run_id: runId,
      mode: "pipeline",
      prompt_version: "1.0.0",
      rule_pack_version: "1.0.0",
      profile_hash: "p1",
      duration_ms: 100,
      cost_estimate: 0,
      budget_used: { tools: 1, tokens: 0 },
      capability_downgrade: false,
      egress_log_ref: null,
      reviewer_same_family: false,
      weights_sha256: null,
    },
    schema_version: "1.0.0",
    specialist: { id: "bid_leveling", version: "1.0.0" },
    status: "complete",
    summary: "1 bidder",
    valid_until: null,
  };

  await mountMockRun(page, {
    runId,
    resultId,
    envelope: env,
    events: [
      makeEvent(1, runId, "bid_leveling", "run.planned", {
        size: "small",
        mode: "pipeline",
        profile_id: "cloud",
        profile_hash: "p1",
        budgets: {},
        nodes: [{ node_id: "N-BL", specialist: "bid_leveling", tool: "level_bids", depends_on: [], budget_max: {} }],
        edges: [],
      }),
      makeEvent(2, runId, "bid_leveling", "finding.emitted", {
        finding_id: "F-RNG-H",
        finding_ref: `${resultId}#F-RNG-H`,
        evidence_ids: [],
        producing_step_ids: ["ST-1"],
      }),
      makeEvent(3, runId, "bid_leveling", "run.finished", { status: "complete", result_ids: [resultId] }),
    ],
  });

  await page.goto(`/runs/${runId}`);
  const blPanel = page.getByTestId("bid-leveling-panel");
  await expect(blPanel).toBeVisible();
  await expect(blPanel.getByText("price hidden").first()).toBeVisible();
  expect(external).toEqual([]);
});

test("bid leveling flow: PLUG_BASIS_NEEDED open item stales then recomputes bidder range bar", async ({ page }) => {
  const external = await guardNetwork(page);
  const runId = "RUN-BL-PLUG";
  const resultId = "RES-BL-PLUG";
  const rangeFindingId = "F-RNG-B";
  const openItemId = "OI-PLUG-B";

  const env: Record<string, unknown> = {
    as_of: "2026-12-01",
    assumptions: [],
    checks_run: [{ check_id: "BL-CANARY", result: "pass", location: "isolation", message: "isolated" }],
    correlation_id: "COR-BL-P",
    created_at: "2026-12-01T12:00:00Z",
    depends_on: [],
    errors: [],
    evidence: [],
    findings: [
      {
        finding_id: rangeFindingId,
        type: "leveled_range",
        subject_key: "SK-RNG-B",
        severity: "review",
        statement: "BID-B needs plug basis",
        confidence: { kind: "judgment", method: "code", calibration: "uncalibrated", band: "medium" },
        evidence_ids: [],
        freshness: "fresh",
        payload: {
          package_id: "PKG-1",
          bidder_id: "BID-B",
          bidder_state: "provisional",
          holds: ["BL-4"],
          currency: "USD",
          computation_id: "CMP-BL-B",
          range_open: true,
          unpriced_line_count: 1,
          base_price_amount: 100000,
          stated_adjustment_amount: 0,
          estimated_adjustment_low_amount: 10000,
          estimated_adjustment_high_amount: 20000,
          leveled_low_amount: 110000,
          leveled_high_amount: 120000,
        },
      },
    ],
    handoff_requests: [],
    model_runtime: null,
    open_items: [
      {
        open_item_id: openItemId,
        reason_code: "PLUG_BASIS_NEEDED",
        owner_role: "estimator",
        from_role: "bid_leveling",
        blocking: true,
        deadline: "2026-12-10",
        question: "Supply P4 plug basis for unpriced switchboard line",
        needed: "plug_basis",
        answer_schema: {
          type: "object",
          required: ["plug_basis"],
          properties: { plug_basis: { type: "string", title: "Plug basis" } },
        },
        finding_ids: [rangeFindingId],
      },
    ],
    request_id: "REQ-BL-P",
    result_id: resultId,
    review: { reviewer_role: "estimator", status: "REQUIRED", reason_codes: ["PLUG_BASIS_NEEDED"] },
    run: {
      run_id: runId,
      mode: "pipeline",
      prompt_version: "1.0.0",
      rule_pack_version: "1.0.0",
      profile_hash: "p1",
      duration_ms: 100,
      cost_estimate: 0,
      budget_used: { tools: 2, tokens: 0 },
      capability_downgrade: false,
      egress_log_ref: null,
      reviewer_same_family: false,
      weights_sha256: null,
    },
    schema_version: "1.0.0",
    specialist: { id: "bid_leveling", version: "1.0.0" },
    status: "needs_human",
    summary: "Needs P4 plug",
    valid_until: null,
  };

  await mountMockRun(page, {
    runId,
    resultId,
    envelope: env,
    events: [
      makeEvent(1, runId, "bid_leveling", "run.planned", {
        size: "small",
        mode: "pipeline",
        profile_id: "cloud",
        profile_hash: "p1",
        budgets: {},
        nodes: [{ node_id: "N-BL", specialist: "bid_leveling", tool: "level_bids", depends_on: [], budget_max: {} }],
        edges: [],
      }),
      makeEvent(2, runId, "bid_leveling", "finding.emitted", {
        finding_id: rangeFindingId,
        finding_ref: `${resultId}#${rangeFindingId}`,
        evidence_ids: [],
        producing_step_ids: ["ST-1"],
      }),
      makeEvent(3, runId, "bid_leveling", "open_item.created", {
        open_item_id: openItemId,
        reason_code: "PLUG_BASIS_NEEDED",
        owner_role: "estimator",
        blocking: true,
        deadline: "2026-12-10",
        finding_ids: [rangeFindingId],
        answer_schema: {
          type: "object",
          required: ["plug_basis"],
          properties: { plug_basis: { type: "string", title: "Plug basis" } },
        },
      }),
      makeEvent(4, runId, "bid_leveling", "run.finished", { status: "needs_human", result_ids: [resultId] }),
    ],
    onAnswer: () => ({
      nextEvents: [
        makeEvent(5, runId, "bid_leveling", "open_item.answered", { open_item_id: openItemId }),
        makeEvent(6, runId, "bid_leveling", "finding.stale", {
          finding_id: rangeFindingId,
          freshness_from: "fresh",
          freshness_to: "stale",
          via: [openItemId],
          cause: { kind: "open_item", ref: openItemId, version_hash: "v2" },
        }),
        makeEvent(7, runId, "bid_leveling", "finding.recomputed", {
          finding_id: rangeFindingId,
          early_cutoff: false,
          output_hash_before: "h1",
          output_hash_after: "h2",
        }),
      ],
    }),
  });

  await page.goto(`/runs/${runId}?item=${openItemId}`);
  const bar = page.getByTestId("range-bar-BID-B");
  await expect(bar).toBeVisible();
  const itemCard = page.getByTestId(`item-${openItemId}`);
  await itemCard.getByLabel(/Plug basis/).fill("P4_human 15000 USD");
  await itemCard.getByRole("button", { name: "Send answer" }).click();
  await expect(itemCard.locator('[data-status="answered"]')).toBeVisible();
  await expect(bar).toContainText("recomputed");
  expect(external).toEqual([]);
});
