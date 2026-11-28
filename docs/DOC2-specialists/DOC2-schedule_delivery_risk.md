# DOC 2 — schedule_delivery_risk (Schedule & Delivery Risk Specialist)

Project: Amber Specialist Suite · Specialist tier: **T1 (deepest)** · Version 1.1.1 · 27 Nov 2026 · conforms to DOC2-overall v1.3
Domain owner: Yash (design of 20 Nov, "Agent 2: Schedule and delivery risk", rules SR-1..SR-10) · Rule prefix: `SR-` (handoff reason codes `SR-HO-n`) · Specialist id: `schedule_delivery_risk` · Code folder: `specialists/schedule_risk/` · MCP server: `amber-schedule-risk` · Tool prefix: `schedule_risk.` (locked, DOC2-overall §2.13)

Labels used: **Sourced** (a cited, opened source says it), **Proposed** (our design), **Config** (tunable default; every Config value states its basis or says "tune on dev, no public default"), **Open** (undecided), **Hard gate** (no config or prompt overrides it). [VERIFY] = not confirmable from public sources; each remaining one states why and its fallback. All examples are **SYNTHETIC** (fictional projects, bidders, products, dates). Models are referred to only by role alias {small, mid, strong, reviewer, vlm}; the team uses bring-your-own-key providers behind the OpenAI-compatible gateway (DOC2-overall §2.13 "Model providers"), and this specialist depends on no provider-specific feature.

## Table of Contents
- §S.1 — Scope & Non-Scope
- §S.2 — Tool Surface
- §S.3 — Agentic Core
- §S.4 — Deterministic Shell
- §S.5 — Flow
- §S.6 — Domain Model Additions
- §S.7 — Handoffs
- §S.8 — Model Routing, Cost & Latency Targets
- §S.9 — Failure Modes, Abstention & Edge Cases
- §S.10 — Evaluation Plan
- §S.11 — Private-Mode Behaviour
- §S.12 — Stack Additions & Decisions
- §S.13 — Reconciliation With Teammate Design
- §S.14 — Open Questions
- §S.15 — Sources

---

## §S.1 — Scope & Non-Scope

**Question it answers.** Which procurement or delivery dates can truly move the project finish date, how sure are we, and what could be done about it?

**Human who signs:** project scheduler (schedule health, links, logic) and project manager (classification, mitigation choice). Procurement manager owns date-conflict resolution and lead-time inputs. Design reviewer owns any mitigation touching compliance.

| Owns (Proposed) | Never does (Hard gate) |
|---|---|
| Reading a schedule (XER, MSPDI, PMXML, CSV) into an internal, read-only model | Edit, re-baseline, re-sequence, change durations of, or re-issue the source schedule. All computation runs on an in-memory copy |
| Schedule health: DCMA-01..14 as flags plus procurement checks PC-01..PC-08; health verdict `usable / restricted / unusable` | Report a DCMA result as "fail", "non-compliant" or "compliant" (GAO: thresholds are a starting point) |
| Linking each procurement item to its schedule activities, with cited link evidence | Assign responsibility for delay, state entitlement to time or money, or perform forensic/claims analysis (retrospective) |
| Building each item's procurement chain: submittal → approval → release/PO → fabrication → FAT → ship → deliver → set | Treat a lead-time estimate or a bidder's delivery claim as a commitment |
| Our own CPM forward/backward pass, cross-checked against MPXJ's scheduler or the file's own dates | Fill a missing duration, lag, lead time or date from model memory |
| Need-by date, forecast-available P50/P80, slack range, finish effect per item; per-bidder scenarios | Instruct a contractor or supplier, commit money, accept or execute a mitigation |
| Classification `can_delay_finish / watch / no_impact_current_logic / cannot_determine` | Hide weak schedule quality: poor logic always lowers what may be claimed (SR-4, SR-8) |
| Mitigation options with trade-offs, each with an owner role | Suggest skipping or shortening a submittal review (SR-10) |
| Optional schedule risk analysis (seeded Monte Carlo on the CPM copy) for P50/P80 finish | Recommend or imply an award |
| Emitting handoff requests (lead_time, product/vendor discovery; compliance as a follow-up run) | Call another specialist directly, or feed back into lead_time within the run that lead_time fed (DOC2-overall §2.4) |
| Reading prequal `expiry_before_milestone` findings by ID beside a scenario | Treat a prequal expiry as a delay, or move any date because of it |

**Basis (Sourced).** AACE RP 88R-15 (procurement tracking in a CPM schedule) notes that major equipment deliveries can affect the critical or near-critical paths; AACE RP 52R-06 defines prospective time impact analysis (add a modelled delay to the current schedule) and separates it from retrospective/forensic analysis (RP 29R-03), which we never perform; AACE RP 57R-09 performs Monte Carlo on a CPM model for confidence-level finish dates; GAO-16-89G treats the DCMA thresholds as a starting point, not a pass/fail standard.

---

## §S.2 — Tool Surface

Three workflow-level MCP tools (plus the shared `get_result`, `check_freshness`, `list_dependents`, `get_job`). All return the `amber.handoff` v1 envelope as `structuredContent` plus identical JSON text. HTTP: `POST /v1/schedule_risk/{tool}`.

| Tool | When to use | When not | Typical size |
|---|---|---|---|
| `schedule_risk.check_schedule_health` | A schedule document is registered and someone needs to know how far it can be trusted; also run implicitly by the other two tools | You need item risk (use `assess_delivery_risk`; health is included) | Small |
| `schedule_risk.assess_delivery_risk` | Which procurement items can move the finish; per-item classification and mitigation options. Also the target of lead_time (A2-C5) and compliance (R&R input) handoffs | No schedule exists (returns `needs_human`, SR-1) | Medium / Large |
| `schedule_risk.run_delivery_scenarios` | Compare per-bidder delivery claims (from bid_leveling) or what-if delivery dates against the schedule | Asking who should win (out of scope) | Medium (≤ 5 scenarios), Large above |

### Task input (`task` object; envelope fields per DOC2-overall §2.5; inputs strict, unknown fields rejected)

| Field | Type | Unit / format | Req. | Tools | Notes |
|---|---|---|---|---|---|
| `schedule_document_id` | string | Amber document ID | yes* | all | doc_type `schedule`; format sniffed (XER / MSPDI / PMXML / CSV bundle). *When a handoff from lead_time or compliance omits it, the coordinator fills it with the package's current registered schedule; none registered → SR-1 |
| `schedule_version_id` | string | — | no | all | If absent, minted as `document_version_hash` |
| `data_date_override` | date | ISO 8601 | no | all | Only a human-supplied value (HumanDecision ref required); else read from file (SR-1) |
| `project_finish_activity_ref` | string | activity code | no | all | Default: the latest-finishing activity without successors; ≥2 candidates → open item |
| `xer_project_selector` | string | P6 `proj_short_name` | no | all | Required when an XER holds several projects and `package_id` evidence is not decisive |
| `items[]` | array (1–50) | — | yes for assess/scenarios | assess, scenarios | One per procurement item |
| `items[].item_id` | string | Amber ID | yes | | |
| `items[].description` | string ≤300 chars | — | yes | | Free text used only for linking |
| `items[].spec_section` | string | MasterFormat, e.g. `"26 32 15"` (spaces optional) | no | | Normalised to six digits internally |
| `items[].equipment_class` | enum `equipment_class` (shared coarse, lower_snake: generator_diesel, ups_static, switchgear_lv, switchboard, switchgear_mv, ats, chiller, crah, transformer_dry, other) | — | no | | Sent unchanged on every handoff (DOC2-overall §2.15 A); lead_time derives its finer subclass itself |
| `items[].quantity` | int ≥1 | each | no | | |
| `items[].rating` | {value: number, unit: `kVA\|MVA\|kW\|MW\|ton_refrigeration\|A`} | — | no | | Passed to lead_time follow-up requests (lead_time size band) |
| `items[].ship_to_region` | `Region` {postal_code?, iso_3166_2?, country} | ISO 3166-1/-2, postal | no | | Shared type (§2.15 A; ≥1 of postal_code / iso_3166_2); passed unchanged as `destination_region` / `region.anchor`; never free text or a project name |
| `items[].trade_code` | enum (vendor_discovery `trades.yaml`) | — | no | | Only for ALTERNATE_SOURCE handoffs when the need is a trade, not a product class |
| `items[].long_lead` | bool | — | no | | Default true when a lead_time result exists |
| `items[].activity_refs[]` | string[] | activity codes | no | | Caller-supplied links (`link_basis=caller_supplied`, `link_status=confirmed_by_caller`) |
| `items[].procurement_log_document_ids[]` | string[] | doc IDs | no | | PO log / submittal register |
| `items[].submittal_id` | string | register number | no | | Lets us match a compliance result and the register row |
| `items[].lead_time_result_id` | string | result ID | no | | lead_time envelope; we read the `lead_time_estimate` finding for this item |
| `items[].compliance_result_id` | string | result ID | no | | compliance envelope; R&R input (SR-14) |
| `items[].requirement_set_id` | string | compliance ID | no | | Passed to discovery / compliance handoffs |
| `items[].actual_dates[]` | array of {`event`: MilestoneEvent, `date`: ISO date, `evidence_id`} | — | no | | Actuals (e.g. PO_PLACED, SUBMITTAL_APPROVED) with document locator; conflicts → SR-3 |
| `scenarios[]` | array (1–20) | — | scenarios | scenarios | One per `scenario_label × item_id` |
| `scenarios[].scenario_label` | string | e.g. `award_B` | yes | | Opaque label from bid_leveling; no prices ever |
| `scenarios[].item_id` | string | | yes | | |
| `scenarios[].company_id` | string | vendor_discovery ID | no | | Only to read prequal `expiry_before_milestone` by ID |
| `scenarios[].delivery_weeks_low` / `delivery_weeks_high` | number | weeks | one of weeks / date | | Bid_leveling C-DEL fields; equal when the bid states one figure (SR-6 then applies) |
| `scenarios[].delivery_clock_start` | enum MilestoneEvent \| `UNKNOWN` | — | with weeks | | `UNKNOWN` → SR-17 |
| `scenarios[].delivery_date` | date | ISO | one of weeks / date | | A fixed delivery date stated in the bid |
| `scenarios[].delivery_evidence_id` | string | evidence ID | yes | | Locator of the bid's delivery clause |
| `scenarios[].award_by_date` | date | ISO | no | | Clock anchor for PO_PLACED scenarios |
| `need_by_date` | date | ISO | no | assess, scenarios | Context from bid_leveling/Amber; our computed need-by wins; a difference > 0 wd → `date_conflict` (SR-3) |
| `need_by_override` | array of {`item_id`, `date`, `evidence_id`} | — | no | assess | Only from a document or a HumanDecision |
| `run_risk_analysis` | bool | — | no | assess, scenarios | Default false for Small/Medium, true for Large (Config). Monte Carlo per SR-15 |
| `risk_iterations` | int | count | no | | Default 2,000; max 10,000 (basis in §S.4 SR-15) |
| `risk_seed` | int | — | no | | Default = first 8 hex of `request_id` hash (reproducible) |
| `near_critical_threshold_working_days` | int | working days | no | | Default 10 (Config — tune on dev, no public default) |
| `stale_after_days` | int | calendar days | no | | Default 30 (Config, Yash SR-2; no public default) |

### Output finding `type` enum

| type | Meaning | Key `values[]` fields |
|---|---|---|
| `schedule_read` | File parsed; counts and data date | `activity_count`, `relationship_count`, `calendar_count`, `data_date`, `format`, `reader`, `lag_calendar_setting`, `progressed_activities_setting` |
| `schedule_health` | Overall verdict | `health_status` (usable\|restricted\|unusable), `flagged_check_ids[]`, `restrict_reasons[]` (rule IDs) |
| `dcma_check` | One DCMA-01..14 result | `check_id`, `metric_value`, `threshold`, `flagged` (bool), `count`, `denominator`, `activity_refs[]` (≤20, rest by cursor), `result` pass\|flag\|skipped |
| `procurement_check` | One PC-01..08 result | as above |
| `cpm_cross_check` | Our CPM vs MPXJ scheduler or file dates | `max_abs_diff_working_days`, `mismatched_activity_refs[]`, `reference` (mpxj_primavera\|mpxj_microsoft\|file_dates) |
| `logic_cycle` | Cycle in relationships | `cycle_activity_refs[]` |
| `item_link` | Item ↔ activity mapping | `item_id`, `activity_ref`, `chain_stage`, `link_basis` (enum LinkBasis), `link_status` (proposed\|confirmed_by_caller\|confirmed_by_human) |
| `item_unlinked` | No activity found or only a date constraint (SR-5) | `item_id`, `candidates[]` (≤5 activity refs with scores) |
| `procurement_chain` | Built chain with stage durations | `item_id`, `stages[]` {stage ChainStage, activity_ref?, duration_working_days, source (schedule\|lead_time\|compliance\|assumption), source_ref} |
| `need_by_date` | Latest date delivery/set can occur without moving the finish | `item_id`, `need_by_date`, `controlling_activity_ref`, `total_float_working_days` |
| `forecast_available` | Forecast delivery P50/P80 (P10 shown when lead_time supplied it) | `item_id`, `p10_date?`, `p50_date`, `p80_date`, `basis` (lead_time\|bid_claim\|po_log\|schedule_only), `commitment_status` = `prediction_not_commitment` |
| `slack_range` | need_by − forecast | `item_id`, `slack_p50_working_days`, `slack_p80_working_days` |
| `finish_effect` | Result of inserting the forecast delay on the copy | `item_id`, `delay_inserted_working_days`, `finish_shift_working_days`, `percentile` (p50\|p80), `driving_path_activity_refs[]`, `computation_id` |
| `delivery_risk_class` | The classification | `item_id`, `risk_class` (enum RiskClass), `rule_ids[]`, `decision_date?` |
| `scenario_result` | One scenario × item | `scenario_label`, `item_id`, `risk_class`, `finish_shift_p50_wd`, `finish_shift_p80_wd`, `clock_start_used`, `prequal_screen_result?`, `prequal_valid_until?`, `prequal_notice_finding_ids[]` |
| `risk_analysis` | Monte Carlo summary | `finish_p50_date`, `finish_p80_date`, `iterations`, `seed`, `criticality_index` per item, `sensitivity_delta_p80_wd` (lognormal vs triangular) |
| `date_conflict` | Two sources disagree on one item date (SR-3) | `item_id`, `field`, `value_a`, `value_b`, `evidence_ids_a[]`, `evidence_ids_b[]` |
| `stale_input` | Input past age limit (SR-2) | `input_ref`, `age_days`, `limit_days` |
| `mitigation_option` | An option with trade-offs | `item_id`, `option_code` (enum MitigationCode), `expected_effect_working_days?` (from `what_if`), `tradeoffs[]`, `owner_role`, `requires_compliance_check` (bool), `requires_human_decision` = true |
| `document_text_instruction` | Instruction-like text in an activity name/note (G-1) | `activity_ref`, `quote` (≤200 chars) |

`confidence.kind`: `extraction` (dates, counts read from the file), `match` (item_link), `judgment` (mitigation trade-offs, links with no shared code). CPM results and classifications are code outputs: their band is the minimum of the input bands (Proposed). Finish and availability ranges use `confidence.interval` per the merged CR lead_time-02 / schedule_risk-03: `{p10?, p50, p80, unit: "date", level, method, calibrated: false, calibration_reason}`, where `level` (required) is the nominal probability between the bounds (§2.15 A): always P10–P80 = 0.70. When lead_time supplies no `p10_days`, P10 is derived from the two-quantile lognormal fit (`method` = `p10_derived_lognormal`), because a P50–P80 pair is not a valid interval; `method` names the source (`lead_time_passthrough`, `sra_lognormal_2q`, `deterministic`). We never report P90 or above (C21, §S.4 SR-15).

Every finding carries `subject_key` = hash(type + subject IDs, e.g. item_id, scenario_label, check_id), excluding evidence IDs (§2.15 A); twin-run and cloud/private diffs align on it.

**Evidence registry use** (DOC2-overall §2.13): schedule rows → `side=schedule`, `tier=document_table` (locator = row, §S.3); PO log / bid clauses → `side=bid|claim`, `tier=document_text|document_table`; CPM, slack, shift, SRA → `side=computed`, `tier=computed` (locator = `computation_id` + inputs); human values → `side=human`, `tier=human`.

**Open-item reason codes used** (shared registry): DOCUMENT_MISSING (SR-1), DOCUMENT_STALE (SR-2), VALUE_CONFLICT (SR-3), LINK_UNCONFIRMED (SR-5, SR-13), EXPERT_ESTIMATE_NEEDED (SR-6), MILESTONE_PAIR_NEEDED (SR-17), COMPLIANCE_PENDING (SR-10), EXPIRY_BEFORE_MILESTONE (prequal notice), EVIDENCE_INSUFFICIENT (generic), plus SCHEDULE_FIX_REQUIRED (SR-4/11/12) and MITIGATION_DECISION_NEEDED (SR-7) proposed in CR-schedule_risk-05. **HumanDecision kinds used**: `link_confirmation`, `open_item_answer`, `dispute_resolution`.

**Handoff reason codes** (`SR-HO-n`): SR-HO-1 lead time missing/without basis (→ lead_time, follow-up), SR-HO-2 bidder claim differs from estimate > 25% (→ lead_time `check_quote`, follow-up), SR-HO-3 R&R input missing for a long-lead item (→ compliance, follow-up), SR-HO-4 mitigation proposes another product (→ product_discovery; compliance follows via product_discovery), SR-HO-5 mitigation proposes another source (→ vendor_discovery), SR-HO-6 SR-10 compliance check of a mitigation candidate (→ compliance, follow-up), plus REVIEW_REQUESTED.

### Example (SYNTHETIC)

```json
{"schema_version":"1.0.0","request_id":"SYN-REQ-0201","correlation_id":"SYN-CHAIN-0001",
 "caller":"amber","project_id":"SYN-DC1","package_id":"SYN-DC1-GEN","item_ids":["SYN-IT-GEN"],
 "document_ids":["SYN-DOC-SCHED-07"],"jurisdiction_profile_id":"private_us_conservative",
 "deployment_profile_id":"cloud","mode":"OFFLINE_SNAPSHOT","snapshot_id":"SYN-SNAP-03",
 "task":{"schedule_document_id":"SYN-DOC-SCHED-07",
   "items":[{"item_id":"SYN-IT-GEN","description":"2,000 kW standby generator sets (4), OFCI",
     "spec_section":"26 32 15","equipment_class":"generator_diesel","quantity":4,
     "ship_to_region":{"iso_3166_2":"US-GA","country":"US"},"submittal_id":"SYN-SUB-263215-A",
     "lead_time_result_id":"SYN-RES-0102","compliance_result_id":"SYN-RES-0150",
     "requirement_set_id":"SYN-RS-263215"}],
   "run_risk_analysis":true},
 "options":{"response_format":"concise","max_findings":40}}
```

```json
{"schema_version":"1.0.0","request_id":"SYN-REQ-0201","correlation_id":"SYN-CHAIN-0001",
 "result_id":"SYN-RES-0201","status":"partial",
 "specialist":{"id":"schedule_delivery_risk","version":"0.1.0"},
 "summary":"Schedule SYN-DOC-SCHED-07 (data date 2026-11-16) is usable with 2 flags. Generator delivery P50 meets need-by with 9 working days slack; P80 misses by 14 working days, so the item is classed watch. Decision date 2027-01-08.",
 "findings":[
  {"finding_id":"f-9a1","type":"need_by_date","severity":"info",
   "statement":"Set generators (A-4120) late start 2027-09-20; total float 9 wd to Substantial Completion.",
   "values":[{"field":"need_by_date","value":"2027-09-20","unit":"date","status":"ok","evidence_ids":["e-11","e-12"]}],
   "evidence_ids":["e-11","e-12"],
   "confidence":{"band":"high","kind":"extraction","calibration":"uncalibrated","method":"cpm_copy+crosscheck"}},
  {"finding_id":"f-9a4","type":"delivery_risk_class","severity":"review",
   "statement":"Watch: P50 delivery 2027-09-07 meets need-by; P80 2027-10-08 misses it by 14 wd (SR-7).",
   "values":[{"field":"risk_class","value":"watch","status":"ok","evidence_ids":["e-11","e-21","e-30"]}],
   "evidence_ids":["e-11","e-21","e-30"],
   "confidence":{"band":"medium","kind":"judgment","calibration":"uncalibrated","method":"min_input_band",
     "interval":{"p10":"2027-08-16","p50":"2027-09-07","p80":"2027-10-08","unit":"date","level":0.7,
       "method":"lead_time_passthrough","calibrated":false,"calibration_reason":"lead_time interval uncalibrated"}}},
  {"finding_id":"f-9a7","type":"mitigation_option","severity":"review",
   "statement":"Option EARLY_SUBMITTAL: submit product data before the planned date to protect the approval stage; trade-off: needs a complete datasheet (compliance has 1 open missing-evidence finding).",
   "values":[{"field":"option_code","value":"EARLY_SUBMITTAL","status":"ok","evidence_ids":["e-40"]},
     {"field":"requires_compliance_check","value":true,"status":"ok","evidence_ids":["e-40"]}],
   "evidence_ids":["e-40"]}],
 "open_items":[{"reason_code":"MITIGATION_DECISION_NEEDED","needed":"decision","from":"project manager",
   "question":"Accept watch status or choose a mitigation by 2027-01-08?","answer_schema":{"choice":"string"},
   "blocking":false,"deadline":"2027-01-08","finding_ids":["f-9a4"]}],
 "handoff_requests":[{"target_specialist":"spec_submittal_compliance","tool":"compliance.check_submittal",
   "mode":"follow_up",
   "task":{"submittal_id":"SYN-SUB-263215-A","submittal_revision":"rev A",
     "submittal_document_ids":["SYN-DOC-SUB-0150"],"requirement_set_id":"SYN-RS-263215",
     "offered_items":[{"item_id":"SYN-IT-GEN","quantity":4}],"long_lead":true},
   "reason_code":"SR-HO-6","finding_ids":["f-9a7"]}],
 "assumptions":[{"statement":"P(revise-and-resubmit)=0.35 base rate (Alves et al. 2016) conditioned on 1 open missing-evidence finding → 0.50; one extra review cycle of 18 calendar days.","impact":"approval stage P80 +18 cd","editable_by_human":true,"finding_ids":["f-9a4"]}],
 "checks_run":[{"check_id":"SR-11","result":"pass","location":"cpm_cross_check","message":"max diff 0 wd vs mpxj_primavera"}],
 "depends_on":[{"ref_id":"SYN-DOC-SCHED-07","kind":"document","version":"sha256:syn07"},
   {"ref_id":"SYN-RES-0102","kind":"result","content_hash":"sha256:synr0102"},
   {"ref_id":"SYN-RES-0150","kind":"result","content_hash":"sha256:synr0150"}],
 "review":{"status":"REQUIRED","reviewer_role":"project manager","reason_codes":["SR-7"]},
 "run":{"mode":"agentic","prompt_version":"sr-0.1","rule_pack_version":"sr-rules-0.1","budget_used":{"tool_calls":24,"model_calls":7}}}
```

---

## §S.3 — Agentic Core

### Judgment decisions the model makes (and only these)

| # | Decision | Bounded by |
|---|---|---|
| J1 | Which documents to read first (schedule, PO log, submittal register, lead-time result, bid delivery clauses) and which activities to inspect | Tool budget; scope lock |
| J2 | **Linking** each item to activities when names don't match ("GEN SETS – F&D" vs "Standby Generators 26 32 15"), using codes, WBS, spec section, activity notes, the submittal register and quantity | Must cite ≥1 link evidence (LinkBasis); code checks the activity exists and is not LOE/summary; basis `name_similarity_only` or `model_inference` stays `proposed` and needs scheduler confirmation before any finish claim (SR-13) |
| J3 | Assigning each linked activity to a chain stage (submittal … set) | `ChainStage` enum; missing stages become `assumption` stages only if a duration source exists (lead_time stage breakdown or compliance review due date) |
| J4 | Deciding whether a later document supersedes an earlier date (PO log newer than schedule) | Both shown; SR-3 decides status; never silently picks |
| J5 | Interpreting activity notes and constraints ("delivery per vendor email") as evidence or noise | Text is data (G-1); spotlighted |
| J6 | Choosing which mitigation options apply and writing their trade-offs | `MitigationCode` enum; effects computed by code via `what_if`; never executes |
| J7 | Wording of human questions and fix lists | Neutral, owner role named, flat `answer_schema` |
| J8 | Which handoffs to request (lead_time, compliance follow-up, discovery) | DOC2-overall §2.4 matrix; coordinator rejects cycles; compliance only as follow-up |
| J9 | Selecting the project in a multi-project XER, and the finish activity when several candidates exist | Evidence required; ambiguity → open item |

The model never computes a date, float, finish shift, DCMA metric, slack, probability or class. It calls tools.

### Tools

Shared (DOC2-overall §2.3): `read_page(document_id, page)`, `get_table(table_id)`, `search_doc(document_id, query)`, `ocr_page(document_id, page)`, `vlm_page(document_id, page)`, `get_finding(finding_id)`, `calc(expr)`, `convert_units(value, from, to)`.

Specialist tools (all read-only, scope-locked, code; schedule IDs are opaque handles from `load_schedule`, never strings taken from document text):

| Tool | Signature | Returns |
|---|---|---|
| `load_schedule` | `(schedule_document_id, project_selector?) → ScheduleSummary` | counts, data date, calendars, format, reader used, lag-calendar and progressed-activities settings, parse warnings |
| `query_activities` | `(schedule_id, filter{text?, wbs?, code?, spec_section?, has_constraint?, float_lt_wd?, activity_type?}, cursor?) → ActivityRow[]` (≤50) | id, code, name, WBS, durations, dates, float, constraint, calendar, row locator |
| `get_activity` | `(schedule_id, activity_ref) → Activity + preds/succs` | relationship types and lags (with lag unit and calendar) |
| `trace_path` | `(schedule_id, from_ref, to_ref='finish') → Path[]` (≤3) | driving path(s) with float |
| `run_health_checks` | `(schedule_id) → CheckResult[]` | DCMA-01..14, PC-01..08 (Config thresholds) |
| `run_cpm` | `(schedule_id, overrides[]?) → CpmRunRef` | ES/EF/LS/LF/TF per activity, finish date, `computation_id`; overrides = duration/lag changes on the copy only |
| `cross_check_cpm` | `(cpm_run_ref) → CrossCheck` | diff vs MPXJ scheduler or file dates |
| `propose_link` | `(item_id, activity_ref, stage, link_basis, evidence_ids[]) → LinkRecord` | validated link (code rejects non-existent refs, LOE/summary targets, missing evidence) |
| `build_chain` | `(item_id) → ProcurementChain` | stages, durations, sources; gaps listed |
| `get_lead_time` | `(result_id, item_id) → LeadTimeView` | canonical keys `p50_days`, `p80_days`, `p10_days?` (never weeks), `milestone_pair` {start_event, end_event}, `calendar` (CALENDAR_DAYS\|WORKING_DAYS), `stages[]` (StageCode, p50_days, p80_days?), method, as_of, valid_until, evidence_confidence, interval, commitment_status |
| `get_compliance_view` | `(result_id, item_id) → ComplianceView` | values of compliance's `submittal_summary` finding, compliance field names: `submittal_id`, `submittal_revision`, `item_id`, `open_blocking` (int), `open_review` (int), `by_verdict` {verdict: int}, `review_due_date`, `long_lead`, `result_id` |
| `get_prequal_notices` | `(company_id) → PrequalView` | from the latest prequal result: `vendor_screen_summary.screen_result` (criteria_met \| flagged \| criterion_failed \| insufficient_evidence), `valid_until`; and each `expiry_before_milestone` finding's `criterion_id`, `expires_on`, `hard`, milestone label/date, finding_id (read by ID; informational) |
| `evaluate_item` | `(item_id, scenario?) → ItemEvaluation` | need-by, forecast P50/P80, slack, finish effect, class + rule IDs (pure code) |
| `what_if` | `(schedule_id, changes[]) → FinishEffect` | finish shift for a mitigation (copy only) |
| `run_risk_analysis` | `(schedule_id, items[], iterations, seed) → RiskSummary` | finish P50/P80, criticality index, sensitivity delta |

### Prompting approach

- **Spotlighting**: all schedule text (activity names, notes, codes, UDFs) and document text is wrapped in delimited data blocks with a per-run random marker; the system prompt states it is data. Instruction-like text → `document_text_instruction` finding (SR-18).
- **Extract-then-claim**: pass 1 gathers evidence (activity rows with row locators, PDF quotes for PO log/bids). Pass 2 emits link proposals and mitigation text referencing evidence IDs only. Classifications are produced by `evaluate_item`, never by the model. No provider-side citation feature is used: quotes are located by our own verifier.
- **Schedule locators**: a schedule "page" is a row: `{document_id, document_version_hash, format, table (TASK|TASKPRED|CALENDAR|PROJECT for XER; Task|PredecessorLink|Calendar for MSPDI; activities.csv…), row_key (task_id / UID / activity_ref), field, raw_value}`. V1 = document hash; V2 = raw value re-read at row/field by an independent reader; V3 = parsed value/unit equals claim; V4 = field name matches the claimed attribute (Proposed extension of the §2.3 verifier; `locator` is JSON, so no contract change).
- **Local / weak models (two-step)**: step 1 free text "which activities match item X and why, quoting codes"; step 2 format into the `propose_link` schema with constrained JSON (grammar/JSON-schema mode of the local server). Mitigation drafting limited to the enum + one-sentence trade-off templates.
- Tool descriptions follow G2 rule 3 (when / when not / example). Observation history bounded to the last 5 tool results plus a running link table (keeps context ≤ ~12k tokens for local models).

### Budgets (Config; DOC2-overall §2.3 caps)

| Size | Trigger (computed by coordinator) | Tool calls | Model calls | Risk analysis |
|---|---|---|---|---|
| Small | `check_schedule_health`, or 1 item with caller-supplied links | ≤10 | ≤4 | off |
| Medium | ≤10 items or ≤5 scenarios | ≤30 | ≤12 | on request |
| Large | >10 items, >5 scenarios, or `suite.assess_package` | ≤80 | ≤30 | on (2,000 iterations) |

Max 2 located repairs per finding. Budget exhausted → `partial` with `BUDGET_EXHAUSTED` in `errors[]` and remaining items as open items (EVIDENCE_INSUFFICIENT). Code-only steps (parse, CPM, checks, SRA) do not count against the model budget, only against wall-clock (§S.8).

### Pipeline mode (ablation A9)

Same tools, fixed order: `load_schedule → run_health_checks → run_cpm → cross_check_cpm → for each item: query_activities(spec_section) then query_activities(text=description) top-1 by rapidfuzz token_set_ratio ≥ 85 (Config — tune on dev, no public default) → propose_link(basis=spec_section_match|name_similarity_only) → build_chain → get_lead_time → get_compliance_view → evaluate_item → mitigation options from a static table (class → option list)`. No reading of notes, PO logs or submittal registers beyond structured fields; handoffs only the fixed SR-HO-1/3. Same verifier and rule pack.

A9 design (C18): agentic vs pipeline on the same 15 OOD + 50 sealed cases, reporting (a) **outcome metrics**: link accuracy, at-risk recall, false-on-time rate, false-certainty rate; (b) **process metrics** (after Zhang et al. 2026 in C18): tool calls, located repairs, recoveries after a failed tool call, abstentions by cause; (c) **cost**: model tokens and wall-clock per case. Expected (Proposed hypothesis, pre-registered): agentic wins mainly on OOD linking (renamed activities, register-only links); the C18 literature reports that adaptive retry + routing recovers most of the self-correcting gain at ~1.15× cost, so a "pipeline + one agentic link-repair step" hybrid is the documented fallback if agentic costs >2× for <5 pts gain.

---

## §S.4 — Deterministic Shell

### Invariants

| Invariant | Mechanism |
|---|---|
| Source schedule never modified | Reader returns an immutable model; CPM/what-if operate on deep copies; no writer is wired to source documents (MPXJ writers are imported only by `generator/`) |
| Every date, float, shift, metric, probability computed in code | `specialists/schedule_risk/domain/cpm.py`, `domain/calendar.py`, `rules/dcma.py`, `domain/sra.py`; model can only call tools |
| Finish-impact claims need path evidence | `finish_effect` must carry `computation_id` + `driving_path_activity_refs`; else SR-8 downgrade |
| Classification by rule table only | `evaluate_item` (below) |
| No approval / forensic vocabulary | Output linter blocks (Config list): "approved", "guaranteed", "entitled", "responsible for the delay", "caused by", "time extension owed", "non-compliant schedule", "compliant schedule", "fails DCMA" |
| Estimates never commitments | `commitment_status` fixed to `prediction_not_commitment` on all forecast values |
| No provider-specific model feature | Gateway role aliases only; citations by our verifier |

### Reading the file (Sourced field map; inspected in MPXJ 16.10.0 reader/writer classes)

| Concept | XER (P6) | MSPDI (MS Project XML) | CSV bundle |
|---|---|---|---|
| Data date | `PROJECT.last_recalc_date` (MPXJ also writes `next_data_date`) | `Project/StatusDate`, else `CurrentDate` → SR-1 if neither | `project.csv data_date` |
| Relationship type | `TASKPRED.pred_type` = PR_FS / PR_SS / PR_FF / PR_SF | `PredecessorLink/Type` (FF, FS, SF, SS) | `type` |
| Lag | `TASKPRED.lag_hr_cnt` (hours) | `PredecessorLink/LinkLag` in **tenths of a minute**, with `LagFormat` giving the display unit (Sourced, Microsoft MSPDI reference); elapsed formats → 24-hour lag; percent lag → PC flag + human | `lag_wd` |
| Lag calendar | `PROJECT.sched_calendar_on_relationship_lag` = rcal_Predecessor / rcal_Successor / rcal_24Hour / rcal_ProjDefault | Not a setting: MS Project computes lag on the **successor's** calendar (Sourced, Elecosoft exchange notes) | `project.csv lag_calendar` |
| Progressed activities | `PROJECT.sched_retained_logic`, `sched_progress_override` (MPXJ enum RETAINED_LOGIC / PROGRESS_OVERRIDE / ACTUAL_DATES) | n/a (MS Project behaves like progress override with "split in-progress tasks") | `project.csv progressed_mode` |
| Calendars | `CALENDAR.clndr_data` (MPXJ parses) | `Calendars/Calendar` | `calendars.csv` |
| SS lag start | `PROJECT.sched_lag_early_start_flag` | n/a | — |

We read through MPXJ's `UniversalProjectReader` and record `lag_calendar_setting` and `progressed_activities_setting` in `schedule_read`. Our CPM follows the file's setting; when an XER has no value, Oracle's documentation states the successor activity calendar is used if none is selected (Sourced, P6 ScheduleOptions reference), so `lag_calendar=successor` with an `assumptions[]` entry. Lag in P6 is stored in hours; Oracle notes that lag entered in other units is converted to hours on the predecessor's calendar (Sourced), so we convert hours → working days on the lag calendar's hours/day.

### Internal CPM (Proposed; Sourced basis: G6 D-20)

- Graph: networkx DiGraph; cycle check (`simple_cycles` on failure) before any pass.
- Relationships FS/SS/FF/SF with signed lags measured on the lag calendar above (enum `LagCalendar`: predecessor | successor | twenty_four_hour | project_default).
- Calendars: working weekdays, hours/day, exceptions (holidays); durations converted to working days on the activity calendar. Missing calendar → project default + PC-08 flag.
- Constraints: SNET/FNET/MSO/MFO/SO/FO honoured in the forward pass; SNLT/FNLT/MSO/MFO honoured in the backward pass. DCMA treats MSO, MFO, SNLT, FNLT as hard (Sourced: PAM 200.1). ALAP noted, not modelled (flag).
- Progress: with retained logic, the remaining duration of a progressed activity waits for incomplete predecessors (Sourced definition, Oracle P6 schedule options); progress override ignores that logic; the file's setting is followed and recorded. Nothing scheduled before the data date (DCMA-09 flags violations).
- Total float = LF − EF in working days on the activity calendar (P6's "finish float" option; when the XER selects start float or "smallest of", we compute the same option). Project finish = selected finish activity.
- **Cross-check**: if MPXJ read the file, run `org.mpxj.cpm.PrimaveraScheduler` (XER/PMXML) or `MicrosoftScheduler` (MSPDI) on a second copy; otherwise compare against the file's own early/late dates. MPXJ documents its schedulers as approximations supporting default P6 options and no levelling (Sourced: mpxj.org CPM how-to), so a mismatch triggers human review, never auto-preference of either side. When the file uses non-default options, the reference is `file_dates` only [VERIFY: whether MPXJ's schedulers honour non-default lag-calendar / progressed-activity settings is not stated on the opened MPXJ page beyond "default options"; fallback is this file-dates rule].

### Item evaluation (code, `evaluate_item`)

1. `need_by` = late start of the item's `SET` activity (or late finish of `DELIVER` if no set activity), from our CPM.
2. `avail_P50/P80` = chain start (actual approval/PO date if evidenced, else scheduled start of the first stage) + stage durations. Fabrication+ship stages come from lead_time P50/P80 **days**, normalised from its `milestone_pair` to our chain: if lead_time's start event is SUBMITTAL_APPROVED, the chain's approval stage precedes it; if PO_PLACED, the release stage precedes it; `CALENDAR_DAYS` are converted to working days on the deliver activity's calendar. The approval stage is extended by expected R&R (SR-14). A bidder claim in a scenario replaces the lead_time fabrication+ship stage and is flagged (`assumptions[]`) if outside lead_time's [P10, P80] where P10 is available.
3. `slack_Px` = need_by − avail_Px in working days.
4. `finish_effect_Px` = `what_if` with the deliver activity's finish pushed to `avail_Px`; finish shift recorded with `computation_id`.
5. Class (first match wins): health restricted/unusable → `cannot_determine`; unlinked, or link unconfirmed with non-zero shift → `cannot_determine`; no lead time with basis → `cannot_determine`; shift_P50 > 0 → `can_delay_finish`; shift_P50 = 0 and shift_P80 > 0 → `watch`; both 0 and slack_P80 < near-critical threshold → `watch`; deterministic single-value lead time with both 0 → `watch` (SR-6: cannot yield `no_impact`); else `no_impact_current_logic`.
6. `decision_date` for watch/can_delay = latest date by which the first controllable stage (submittal or PO) must start for avail_P80 ≤ need_by (null if already impossible, with a statement saying so).

### Rule table

| ID | Trigger | Action | Human role | Resume when | Type |
|---|---|---|---|---|---|
| SR-1 | No schedule file, unreadable file, or data date / version unknown | **pause** (`needs_human`, DOCUMENT_MISSING); no dates computed; unreadable → `SCHEDULE_PARSE_FAILED` in `errors[]` | Scheduler | Export with data date supplied | Hard gate |
| SR-2 | Schedule data date older than `stale_after_days` (30), lead-time result past `valid_until` or older than 30 days, or PO/procurement status newer than the schedule | **flag**: output labelled indicative; no mitigation advice; `stale_input` finding; DOCUMENT_STALE | Scheduler | Fresh inputs loaded | Labelling Hard gate; ages Config (Yash; no public default) |
| SR-3 | Conflicting dates for one item (schedule vs PO log, two documents, supplied need-by vs computed) | **flag**: compute both scenarios, show conflict, choose neither; VALUE_CONFLICT | Procurement manager + scheduler | Source of truth recorded as HumanDecision (`open_item_answer`) | Hard gate |
| SR-4 | Health fails: DCMA-01 flagged, hard constraint on the driving path of a linked item, negative float on the finish path, DCMA-12 failed, logic cycle, cross-check mismatch (SR-11) | **restrict**: all classes → `cannot_determine`; item dates shown side by side as facts; fix list; SCHEDULE_FIX_REQUIRED | Scheduler | Schedule fixed and re-issued; check re-run | Restricted mode Hard gate; which checks count = Config |
| SR-5 | Item has no linked activity, or tied only by a date constraint | **abstain** for that item (`item_unlinked`); LINK_UNCONFIRMED | Scheduler | Link confirmed with logic reference (`link_confirmation`) | Hard gate |
| SR-6 | Lead time missing, no stated basis, or a single number with no spread | **abstain** or use a human-supplied range (EXPERT_ESTIMATE_NEEDED); a deterministic single value is labelled `deterministic` and cannot yield `no_impact` | Procurement manager | Estimate with basis | Hard gate |
| SR-7 | P50 meets need-by but P80 misses, or slack_P80 < near-critical threshold (10 wd), or methods disagree on the top driver | **flag**: class `watch`, both outcomes and decision date; MITIGATION_DECISION_NEEDED | Project manager | New P50/P80 or decision recorded | Threshold Config (tune on dev, no public default); never showing one date as certain = Hard gate |
| SR-8 | Any statement that an item "will delay the project" without computed `finish_effect` + path evidence | **block** the statement; downgrade to `cannot_determine` | None (automatic) | Evidence added | Hard gate |
| SR-9 | Consequential request: re-baseline, change logic, grant time, assign delay responsibility, spend to expedite | **block** (`blocked`, POLICY_BLOCKED); produce options memo only | Project manager + contract manager | Human decision recorded | Hard gate; spend limit Config (none set by default) |
| SR-10 | Mitigation touches safety, quality or compliance (substitute product, alternate source, shorten/skip review, resequence testing) | **flag**: `requires_compliance_check=true`; emit follow-up handoff to compliance (SR-HO-6) and discovery (SR-HO-4/5); never suggest skipping or shortening review; COMPLIANCE_PENDING | Design reviewer | Compliance result received | Hard gate |
| SR-11 | CPM cross-check: any linked-path activity or the finish differs by > 1 working day | **restrict** (feeds SR-4); `cpm_cross_check` finding | Scheduler | Cause explained/recorded | Threshold Config (G6 D-20 team research; 1 wd absorbs calendar rounding) |
| SR-12 | Logic cycle detected | **restrict**; no CPM dates published; health `unusable` | Scheduler | Cycle removed | Hard gate |
| SR-13 | Link basis is `name_similarity_only` or `model_inference` and the item's evaluated shift > 0 or slack_P80 < threshold | **pause** item: `needs_human` link confirmation before `can_delay_finish`/`watch` is released (class shown as `cannot_determine` meanwhile); LINK_UNCONFIRMED | Scheduler | Link confirmed | Hard gate |
| SR-14 | R&R modelling (see below) | **flag** assumption in `assumptions[]` | Procurement manager | Compliance result or human value | Config, basis below |
| SR-15 | Risk analysis requested | Seeded Monte Carlo (see below); report finish P50/P80 + criticality index; seed and iterations recorded | — | — | Proposed; iterations Config |
| SR-16 | Calendar missing/invalid on an activity in a linked chain | **flag** PC-08; project default used; confidence capped at medium | Scheduler | Calendar supplied | Config |
| SR-17 | Bidder delivery claim's clock start is ambiguous or `UNKNOWN` ("after approval" vs "ARO") | **flag**; compute both clock starts as scenarios; MILESTONE_PAIR_NEEDED | Procurement manager | Clarified | Hard gate (never pick silently) |
| SR-18 | Instruction-like text in a schedule field or document | **flag** `document_text_instruction`; no status change | Security owner | — | Hard gate (G-1) |
| SR-19 | Forensic/approval vocabulary in output | **block** release; located repair; then drop sentence | — | — | Hard gate |
| SR-20 | Prequal `screen_result` other than `criteria_met`, or an `expiry_before_milestone` finding, for a scenario's company_id | **flag** beside the scenario (`prequal_screen_result`, `prequal_valid_until`, `prequal_notice_finding_ids`); no date or class changes; EXPIRY_BEFORE_MILESTONE open item only if the expiry precedes a schedule milestone we computed | Procurement coordinator | — | Hard gate (informational only) |

### SR-14 — revise-and-resubmit (R&R) model (C24)

| Input state | P(R&R) default | Basis |
|---|---|---|
| No compliance result | 0.35 | Sourced: Alves et al. 2016 — in the studied case about 1/5 of submittals were approved as submitted and more than 1/3 had to be revised entirely (C24 [3]); non-data-center, 3 projects at one GC |
| Compliance result, `open_blocking` = 0 and `open_review` = 0 | 0.15 | Direction Sourced (Pestana & Alves 2012: submittals pre-reviewed before going to the A/E had higher success; C24 [4]); magnitude **Config — tune on dev, no public default** |
| Compliance result, `open_blocking` = 0 and `open_review` ≥ 1 | 0.50 | Config — tune on dev; bracketed by Alves's "less than half need additional work" |
| Compliance result, `open_blocking` ≥ 1, or `by_verdict` has `deviation_undisclosed` / `missing_evidence` ≥ 1 | 0.80 | Config — tune on dev, no public default |

Extra cycle duration: the schedule's own review activity duration (UFGS 01 33 00 ¶1.11a states a resubmittal's review period equals the initial one; Sourced) plus resubmittal preparation of 5 wd (Config — tune on dev). With no review activity: +18 calendar days (Sourced: Alves 2016 report about 18.8 days total when approved vs 36.4 days with R&R). Because planned submittal durations are usually underestimated (Pestana et al. 2013, C24 [5]), these values are never narrowed by the model and the assumption is always shown. In deterministic evaluation the R&R extension is applied at P80 only if P(R&R) > 0.2 and at P50 only if P(R&R) > 0.5 (computed: for a Bernoulli R&R on a two-point duration, the Px quantile falls in the R&R branch exactly when P(no R&R) < x).

### SR-15 — schedule risk analysis (C21)

- Sampled: (a) each linked item's fabrication+ship stage, lognormal fitted through lead_time P50/P80 (σ = (ln P80 − ln P50)/0.8416, μ = ln P50), using lead_time's canonical `p50_days`/`p80_days` for its `milestone_pair`; `interval.level` is read and recorded (0.70 for P10–P80, §2.15 A), and the fit uses the quantiles themselves, never the level; when lead_time supplies `p10_days`, a check that the fitted P10 is within ±10% of the supplied one is recorded; (b) R&R as a Bernoulli per SR-14. All other durations deterministic: we refuse to invent ranges (AACE 57R-09 drives Monte Carlo with identified risk drivers; we only have drivers with evidence).
- Reported: finish P50 and P80, per-item criticality index (share of iterations in which the item's chain is on the driving path), and `sensitivity_delta_p80_wd` = abs(finish P80 with lognormal stages − finish P80 with triangular stages), each triangular stage fitted to the same item P50/P80 (so the delta isolates the effect of shape on the combined finish, not on the inputs). **Never P90+**: C21 finds distribution shape changes little versus input accuracy (Visser 2016; Hajdu & Bokor 2016), but lognormal right tails inflate P90–P99 versus triangular (Erdağı et al. 2023). If the sensitivity delta > 5 wd (Config — tune on dev), the SRA result is labelled `shape_sensitive` and its band capped at low.
- Iterations: 2,000 default. Basis (computed): the standard error of an empirical quantile's rank is √(p(1−p)/n); at p = 0.8, n = 2,000 gives ≈ 0.9 percentile points, adequate for a P80 shown in whole working days. Max 10,000 (Config). numpy `Generator(PCG64(seed))`; same seed → bit-identical output in cloud and private (parity test).

### Health checks

DCMA-01..14 with PAM 200.1 defaults (Sourced; all Config): Logic >5%; Leads >0; Lags >5%; FS <90%; Hard constraints >5% (MSO, MFO, SNLT, FNLT); High float TF >44 wd >5%; Negative float >0; High duration >44 wd >5%; Invalid dates >0; Resources report-only; Missed tasks >5%; Critical path test (a test slip must move the finish proportionally); CPLI <0.95; BEI <0.95. Excludes completed, LOE, summary, milestones (BEI excludes LOE, summary, zero-duration milestones). DCMA-11/13/14 `skipped` (not failed) when no baseline is present. Results are worded as "flagged", never "failed/non-compliant" (GAO: thresholds are a starting point).

Procurement checks (Proposed; thresholds Config with basis):

| ID | Check | Threshold basis |
|---|---|---|
| PC-01 | Long-lead item with no logic link to its install/set activity | Structural (AACE 88R-15 intent) |
| PC-02 | Delivery activity held by a hard, SNET, SO or FO constraint instead of logic | Structural |
| PC-03 | Scheduled delivery earlier than lead_time P50 for the same clock start | lead_time P50 |
| PC-04 | Procurement-chain float below the P80 − P50 spread | lead_time interval |
| PC-05 | Procurement modelled as one activity (no submittal/approval stages) longer than 44 wd | DCMA-08 44-wd rule applied to procurement (Sourced threshold, Proposed use) |
| PC-06 | Submittal review duration shorter than the spec's stated review period | Spec citation required (e.g. UFGS 01 33 00 ¶1.11 bracketed periods); skipped when the spec states none |
| PC-07 | Delivery-to-set gap < 5 wd for heavy equipment (receiving, L2 inspection, rigging) | Config — tune on dev, no public default |
| PC-08 | Activity calendar missing, or 7-day calendar on a fabrication activity without note | Structural |

Health verdict: `unusable` if SR-1/SR-12; `restricted` if any SR-4 trigger; else `usable` (other flags reported).

---

## §S.5 — Flow

```mermaid
flowchart TD
  A["Request validated and scope locked"] --> A2{"Consequential request? SR-9"}
  A2 -- yes --> Z1["blocked POLICY_BLOCKED - options memo only"]
  A2 -- no --> A3{"Model runtime available?"}
  A3 -- "no, health tool" --> C
  A3 -- "no, other tools" --> Z2["error MODEL_UNAVAILABLE"]
  A3 -- yes --> B{"Schedule document present and readable?"}
  B -- no --> B1["needs_human SR-1 - request export with data date"]
  B -- yes --> C["load_schedule via MPXJ or CSV reader"]
  C -- "parse fails" --> B2["needs_human SR-1 - SCHEDULE_PARSE_FAILED"]
  C --> C2{"Data date known?"}
  C2 -- no --> B1
  C2 -- yes --> D{"Inputs stale? SR-2"}
  D -- yes --> D1["label indicative - no mitigation advice"]
  D -- no --> E{"Logic cycle? SR-12"}
  D1 --> E
  E -- yes --> E1["health unusable - fix list"]
  E -- no --> F["Our CPM on a copy plus cross-check"]
  F --> F2{"Diff over 1 wd? SR-11"}
  F2 -- yes --> R["restricted mode SR-4"]
  F2 -- no --> G["DCMA-01..14 and PC-01..08"]
  G --> G2{"Health fails? SR-4"}
  G2 -- yes --> R
  G2 -- no --> H["Agent links items to activities - J2"]
  E1 --> R1
  R --> R1["Item dates as facts - classes cannot_determine - partial or needs_human"]
  H --> H2{"Linked with evidence?"}
  H2 -- no --> H3["item_unlinked SR-5 - abstain item"]
  H2 -- "weak basis" --> H4["link proposed - SR-13 confirm if shift above 0"]
  H2 -- yes --> I["build_chain"]
  H4 --> I
  I --> I2{"Lead time with basis and spread?"}
  I2 -- no --> I3["follow-up handoff lead_time SR-HO-1 - SR-6 abstain item"]
  I2 -- yes --> J{"Compliance view for R and R?"}
  J -- no --> J1["SR-14 base rate assumption - follow-up handoff compliance SR-HO-3"]
  J -- yes --> K
  J1 --> K["evaluate_item - need-by, P50 and P80, slack, finish effect"]
  K --> K2{"Date conflict? SR-3"}
  K2 -- yes --> K3["both scenarios - needs_human source of truth"]
  K2 -- no --> L["classify by rule table"]
  K3 --> L
  L --> L2{"Weak link and impact? SR-13"}
  L2 -- yes --> L3["needs_human link confirmation - class held as cannot_determine"]
  L2 -- no --> M{"Class"}
  L3 --> P
  M -- "can_delay_finish or watch" --> N["mitigation options plus what_if"]
  M -- "no_impact_current_logic" --> P
  M -- "cannot_determine" --> P
  N --> N2{"Touches compliance or source? SR-10"}
  N2 -- yes --> N3["handoffs - product or vendor discovery same run, compliance follow-up"]
  N2 -- no --> P
  N3 --> P["Verifier V1-V4 on all findings"]
  H3 --> P
  I3 --> P
  R1 --> P
  P --> P2{"Pass?"}
  P2 -- "no, repairs left" --> P4["located repair, max 2"]
  P4 --> P
  P2 -- "still fails" --> P3["drop finding - abstain item VERIFIER_FAILED"]
  P2 -- yes --> Q["SR-8 and SR-19 linters"]
  P3 --> Q
  Q --> Q2{"Budget exhausted?"}
  Q2 -- yes --> S1["partial BUDGET_EXHAUSTED - rest as open items"]
  Q2 -- no --> S["Envelope: complete, partial, needs_human or abstained"]
```

Scenario tool: same path from K, run once per `scenario_label × item`, sharing one CPM base run; SR-17 doubles a scenario when the clock start is unknown; prequal notices (SR-20) are attached after L; budget overflow → `partial`. Whole-run abstention only for SR-1/SR-12; everything else is per item.

### Console panel & observability (v1.2)

**1. Domain panel ("Delivery risk", DOC2-overall §2.14 domain panels).**

| Element | What the supervisor sees | Driven by |
|---|---|---|
| Health strip | Verdict chip (usable / restricted / unusable), DCMA-01..14 and PC-01..08 as flag tiles with metric vs threshold; click → offending activity rows | `schedule_health.health_status`, `dcma_check.*`, `procurement_check.*` |
| Delivery Gantt | One row per item: procurement chain stages as bars, P10–P50–P80 availability band, need-by marker, float to finish; red when P80 > need-by | `procurement_chain.stages[]`, `forecast_available.p10/p50/p80_date`, `need_by_date`, `slack_range` |
| Driving-path graph | The item's chain to the finish as a small DAG, driving path highlighted, hard constraints and cycles marked | `finish_effect.driving_path_activity_refs[]`, `logic_cycle`, `trace_path` results (tool.call result_ref) |
| Link table | Item → activity, stage, link basis, status; weak links amber; inline "confirm link" form | `item_link.*`, open items LINK_UNCONFIRMED |
| Scenario matrix | Bidder label × item: class chip, finish shift P50/P80, clock start used, prequal screen_result chip and expiry icon | `scenario_result.*`, SR-20 |
| SRA chart | Finish-date histogram with P50/P80 lines only (no P90), criticality bar per item, `shape_sensitive` badge | `risk_analysis.*` |
| Cross-check diff | Our CPM vs MPXJ/file dates per mismatched activity | `cpm_cross_check.*` |

Every date opens its provenance: `computation_id` → inputs + function + rule-pack version; schedule values → the row locator rendered as the source row.

**2. Specialist events beyond §2.14.** All steps map to core kinds (`tool.started`/`tool.call` paired by `call_id` for `run_cpm`, `cross_check_cpm`, `run_risk_analysis`; `gate.fired` for SR rules; `finding.emitted` with `producing_step_ids[]`). Long code steps emit the core `tool.progress` {call_id, done, total, unit} (accepted from CR-schedule_risk-06 in DOC2-overall v1.3 §2.15 C) for Monte Carlo iterations and large parses. One domain event: `domain.schedule_delivery_risk.cpm_crosscheck` {computation_id, reference, max_abs_diff_working_days, mismatched_count}, schema declared in DOC3, so the cross-check diff panel updates without parsing tool results.

**3. Mid-run control commands.**

| Command | Use here | Guard |
|---|---|---|
| `pause_run` / `resume_run` | Pause before SRA or before handoffs | In-flight CPM/SRA step completes first |
| `set_budget` | Raise tool budget for many weak links | ≤ profile max (Large 80); never raises SRA iterations above 10,000 |
| `rerun_specialist` `mode: pipeline` | Compare linking (A9) live | New run_id; same seed |
| `approve_handoff` / `deny_handoff` | Gate follow-up compliance and discovery requests | Follow-ups default to `operator_gate` |
| `answer_open_item` | Confirm a link, record source of truth, supply a range | Validated against `answer_schema`; dependants recompute |
| `inject_revision` | Load a new schedule version → "what changed" | Scope check; source never edited |
| `dispute_finding` | Contest a link or class | Writes HumanDecision |

Not offered: any command that edits the schedule, overrides a class or forces `no_impact`.

**4. Supervisor questions the panel answers at a glance.**
- "Which items can move the finish, and by when must someone act?" (class chips + decision dates sorted).
- "Why is the generator `watch` and not `no_impact`?" (P80 band crossing need-by; SR-7 gate event; R&R assumption).
- "Can we trust this schedule at all?" (health strip + cross-check diff + restricted-mode reasons).

---

## §S.6 — Domain Model Additions

```
ScheduleVersion(schedule_version_id PK, document_id FK, document_version_hash, format XER|MSPDI|PMXML|CSV,
                reader mpxj|csv, mpxj_version, xer_project_short_name NULL, data_date, project_finish_ref,
                baseline_present BOOL, lag_calendar LagCalendar, progressed_mode ProgressedMode,
                total_float_mode finish|start|smallest, health_status usable|restricted|unusable,
                parse_warnings JSON)
Activity(schedule_version_id FK, activity_ref, uid, code, name, wbs_path, activity_type
         task|start_milestone|finish_milestone|loe|wbs_summary, calendar_id,
         original_duration_wd, remaining_duration_wd, actual_start, actual_finish,
         constraint_type ConstraintType, constraint_date, secondary_constraint_type?, secondary_constraint_date?,
         file_es, file_ef, file_ls, file_lf, file_total_float_wd, baseline_start, baseline_finish,
         row_locator JSON)                                     PK(schedule_version_id, activity_ref)
Relationship(schedule_version_id, pred_ref, succ_ref, type FS|SS|FF|SF, lag_raw (value+unit as stored),
             lag_wd (signed, on lag calendar), lag_is_elapsed BOOL, row_locator JSON)
Calendar(schedule_version_id, calendar_id, name, work_weekdays, hours_per_day, exceptions JSON, is_default)
CpmRun(computation_id PK, schedule_version_id, overrides JSON, engine ours|mpxj_microsoft|mpxj_primavera,
       options JSON (lag_calendar, progressed_mode, total_float_mode), finish_date, results_ref, seed?)
ItemLink(item_id, schedule_version_id, activity_ref, chain_stage, link_basis, link_status, evidence_ids JSON,
         decision_ref NULL)
ProcurementChain(item_id, schedule_version_id, stages JSON, gaps JSON)
ItemEvaluation(item_id, scenario_label NULL, need_by, avail_p10 NULL, avail_p50, avail_p80, slack_p50_wd,
               slack_p80_wd, shift_p50_wd, shift_p80_wd, risk_class, rule_ids JSON, decision_date,
               rr_probability, rr_basis, computation_ids JSON, output_hash)
RiskRun(computation_id PK, schedule_version_id, iterations, seed, finish_p50, finish_p80,
        criticality JSON, sensitivity_delta_p80_wd, shape_sensitive BOOL)
```

Enums:
- `ConstraintType` (MPXJ set, Sourced): AS_SOON_AS_POSSIBLE, AS_LATE_AS_POSSIBLE, START_NO_EARLIER_THAN, START_NO_LATER_THAN, FINISH_NO_EARLIER_THAN, FINISH_NO_LATER_THAN, START_ON, FINISH_ON, MUST_START_ON, MUST_FINISH_ON. `is_hard` = {MUST_START_ON, MUST_FINISH_ON, START_NO_LATER_THAN, FINISH_NO_LATER_THAN} (DCMA); START_ON/FINISH_ON treated as hard for PC-02 (Proposed).
- `LagCalendar` (mirrors MPXJ `RelationshipLagCalendar`, Sourced): predecessor, successor, twenty_four_hour, project_default.
- `ProgressedMode` (mirrors MPXJ `SchedulingProgressedActivities`, Sourced): retained_logic, progress_override, actual_dates.
- `ChainStage`: SUBMITTAL_PREP, SUBMITTAL_REVIEW, APPROVAL, RELEASE_PO, FABRICATION, FAT, SHIP, DELIVER, RECEIVE_INSPECT, SET.
- `RiskClass`: can_delay_finish, watch, no_impact_current_logic, cannot_determine.
- `HealthStatus`: usable, restricted, unusable.
- `LinkBasis`: caller_supplied, activity_code_match, spec_section_match, submittal_register_ref, wbs_and_name, activity_note_ref, logic_neighbour (linked to a known install activity), name_similarity_only, model_inference.
- `MitigationCode`: EARLY_SUBMITTAL, PARALLEL_REVIEW_REQUEST (ask the reviewer to prioritise; never shorten), EARLY_RELEASE_LONG_LEAD (partial release / slot reservation), EXPEDITE_FABRICATION, EXPEDITED_FREIGHT, ALTERNATE_SOURCE (→ vendor_discovery, then prequal), ALTERNATE_PRODUCT (→ product_discovery, then compliance), RESEQUENCE_DOWNSTREAM (proposal to the scheduler; a logic change is SR-9 human), TEMPORARY_POWER_OR_RENTAL, SPLIT_DELIVERY, ACCEPT_RISK_WITH_DECISION_DATE.

Mapping to counterparts (code table, Sourced from DOC2-lead_time §S.6):

| Our ChainStage | lead_time `StageCode` | lead_time `MilestoneEvent` at stage end | Commissioning level (Sourced, IPS data-center Cx levels) |
|---|---|---|---|
| APPROVAL | APPROVAL | SUBMITTAL_APPROVED | — |
| RELEASE_PO | RELEASE | PO_PLACED / RELEASED_TO_PRODUCTION | — |
| FABRICATION | FABRICATION | — | — |
| FAT | FACTORY_TEST, WITNESS_FAT | READY_TO_SHIP | L1 factory testing |
| SHIP | SHIPPING, CUSTOMS | SHIPPED | — |
| DELIVER | DELIVERY | DELIVERED_TO_SITE | — |
| RECEIVE_INSPECT | ACCEPTANCE | ACCEPTED | L2 pre-installation verification |
| SET | — | — | precedes L3 pre-functional testing |

CSV demo format (Proposed): `activities.csv` (activity_ref, name, wbs, duration_wd, calendar_id, constraint_type, constraint_date, actual_start, actual_finish, baseline_start, baseline_finish, activity_type, spec_section, remaining_duration_wd), `relationships.csv` (pred_ref, succ_ref, type, lag_wd), `calendars.csv` (calendar_id, name, work_weekdays, hours_per_day, is_default), `calendar_exceptions.csv` (calendar_id, date, working BOOL), `project.csv` (data_date, finish_ref, lag_calendar, progressed_mode). Bundled as one zip registered as a single `schedule` document; every CSV row gets a `row_locator`.

---

## §S.7 — Handoffs

Consistent with DOC2-overall §2.4 (v1.1 rows) and §2.13 (follow-up runs). Specialists never call each other; we emit `handoff_requests` (`target_specialist` = specialist id, `tool` = `prefix.tool`) and read upstream results by ID.

### Received

| From | Tool called on us | When | Exact fields we read | Rule at seam | Our output stale when |
|---|---|---|---|---|---|
| bid_leveling | `schedule_risk.run_delivery_scenarios` | ≥1 bidder levelable and need-by set | `package_id`; per scenario: `scenario_label`, `item_id`, `delivery_weeks_low`, `delivery_weeks_high`, `delivery_clock_start`, `delivery_evidence_id` (bid's delivery locator), `company_id?`, `award_by_date?`; `need_by_date`. **No prices** (schema rejects price fields) | Scenario per bidder; never implies award; result shown as a condition, never reorders ranges | Delivery claim or bid revision changes; schedule version changes |
| lead_time | `schedule_risk.assess_delivery_risk` (A2-C5, or every chained estimate) | Estimate produced/changed | Task: `items[]{item_id, lead_time_result_id}`. From the result we read: `p10_days?`, `p50_days`, `p80_days`, `milestone_pair`, `calendar`, `stages[]`, `drivers[]`, `method`, `as_of`, `valid_until`, `evidence_confidence`, `interval`, `commitment_status`, `needed_by_date` | Never a commitment; past `valid_until` or > 30 days old → SR-2; `needed_by_date` is context only (our need-by wins; difference → SR-3) | New estimate, expiry, quantity or site change |
| compliance (spec_submittal_compliance) | `schedule_risk.assess_delivery_risk` | `long_lead=true` and ≥1 blocking / deviation_undisclosed / missing_evidence / conflicting_evidence finding | Task: `items[]{item_id, compliance_result_id, submittal_id}`. We read the `submittal_summary` finding via `get_compliance_view`: `submittal_id`, `submittal_revision`, `item_id`, `open_blocking`, `open_review`, `by_verdict`, `review_due_date`, `long_lead`, `result_id` | Used only for R&R probability (SR-14); never as a verdict | New submittal revision, requirement set change, human decision on a finding |
| prequal (read by ID) | none (we read) | Scenario has `company_id` | `vendor_screen_summary`: `screen_result` (criteria_met \| flagged \| criterion_failed \| insufficient_evidence), `valid_until`; `expiry_before_milestone` findings: `criterion_id`, `expires_on`, `hard`, milestone label/date | Informational (SR-20): never a delay, never moves a date | Renewal document; milestone change |

`schedule_document_id` is omitted by lead_time and compliance handoffs; the coordinator fills it with the package's current schedule (§S.2).

### Sent

| To | Tool | Mode | When (reason code) | Exact task payload | Rule at seam |
|---|---|---|---|---|---|
| lead_time | `lead_time.estimate_lead_time` | **follow_up** (lead_time feeds us; a same-run request would cycle) | Item lacks estimate with basis (SR-HO-1) | `items[]{item_id, product_id?, equipment_class, rating{value, unit}, quantity, spec_section, quote_refs[]{finding_id}}`, `milestones{start_event, end_event, calendar}` (the milestone pair of our chain, default PO_PLACED→DELIVERED_TO_SITE), `needed_by_date`, `destination_region` (`Region` = ship_to_region) | Estimate without as-of/basis = missing. Depth > 1 → open item EXPERT_ESTIMATE_NEEDED |
| lead_time | `lead_time.check_quote` | **follow_up** | Bidder claim differs from the estimate by > 25% (SR-HO-2; Config, Yash) | `item` (as above, incl. `equipment_class`, `rating`), `quote_ref{finding_id}` (bid_leveling delivery finding), `milestones` (pair) | As above |
| spec_submittal_compliance | `compliance.check_submittal` | **follow_up** | R&R input missing for a long-lead item (SR-HO-3) | `submittal_id`, `submittal_revision`, `submittal_document_ids[]`, `requirement_set_id`, `offered_items[]{item_id, quantity}`, `long_lead: true` | Only when the submittal documents are registered; else open item COMPLIANCE_PENDING |
| spec_submittal_compliance | `compliance.check_candidate` | **follow_up** | SR-10 mitigation with a candidate product already identified (SR-HO-6) | `requirement_set_id`, `product_id?`, `candidate_document_ids[]`, `origin: "mitigation_candidate"` | Mitigation does not count until checked |
| product_discovery | `product_discovery.find_alternatives` | same run (matrix row) | ALTERNATE_PRODUCT option (SR-HO-4) | `find_alternatives` task per DOC2-product_discovery §S.2: `item_id`, `equipment_class` (shared coarse enum, unchanged), `requirement_set_id` (preferred) or `spec_ref{document_id, section}`, `reason: "SCHEDULE_MITIGATION"`, `origin_finding_ids[]` (our `mitigation_option` finding), `constraints{quantity, destination_region (`Region` = ship_to_region), needed_by_date}`. No prices, no bidder identities | Candidates unchecked until compliance/prequal. Their schedule effect is **not** evaluated in this run (product_discovery → lead_time → us would cycle); re-evaluation is an open item for Amber/human (follow-up depth 1 is already used) |
| vendor_discovery | `vendor_discovery.find_vendors` | same run (matrix row) | ALTERNATE_SOURCE option (SR-HO-5) | `find_vendors` task per DOC2-vendor_discovery §S.2: `need{kind: PRODUCT_CLASS \| TRADE, equipment_class? (shared coarse enum), trade_code?, spec_section?, requirement_set_id?, product_id?, scope_summary}`, `region{anchor}` with anchor = `Region` (= ship_to_region), `roles[]` (MANUFACTURER, AUTHORIZED_DISTRIBUTOR), `target_count` (default 10). No need-by (not a vendor_discovery field), **no prices** | Candidates stay unapproved until prequal |
| reviewer (via coordinator) | `reviewer.review_findings` | coordinator triggers | Judgment findings (inference links, mitigations), blocking severity, cross-agent value mismatch (lead time used ≠ lead_time result; RC-13) | `finding_ids` + located rows | Flags only |

Cycle rule: requests to lead_time and to compliance are always follow-up runs (lead_time and compliance both feed us; a same-run request would be rejected with CYCLE_REJECTED). Automatic follow-up depth is 1; deeper becomes an open item.

### Staleness (Yash, kept)

New schedule version/data date → all computed dates, finish effects, classes, mitigations; changed link → that item's chain; new lead-time estimate → that item and its scenarios; changed compliance result → that item's R&R assumption and class; changed delivery claim/award status → its scenario; prequal notice change → scenario annotation only; rule pack/config change → every finding that used it. Every output carries `schedule_version_id` and `data_date`. Early cutoff: if a recomputed ItemEvaluation `output_hash` equals the old one, dependents stay fresh.

---

## §S.8 — Model Routing, Cost & Latency Targets

Role aliases only (DOC2-overall §2.2); the deployment profile maps each alias to a BYOK provider/model, pinned per run in `run.model_id`. `reviewer` maps to a different provider/family than `strong` (§2.13). No provider-specific feature is used (no provider citation API, no server-side search, no provider prompt cache); prompt prefixes are kept stable so any provider-side automatic caching helps but is never relied on.

### Routing per step

| Step | Role alias | Escalation / agreement | Notes |
|---|---|---|---|
| Parse, CPM, cross-check, DCMA/PC, evaluate_item, what_if, SRA | Code | — | Identical in every profile |
| J1 document plan, J9 project/finish selection | small | → mid if the summary shows >1 XER project or >1 finish candidate | One call |
| J2 linking with a shared code / spec section / register ref | small | 2 samples; disagreement → mid | Cheap, high-precision cases |
| J2 linking by inference, PO-log / note reading, J4 supersession | mid (strong on Large) | k = 3 samples; < 2/3 agreement → SR-13 human confirmation | Agreement recorded in `confidence.method` |
| J3 stage assignment | small | → mid if a stage is assigned twice | Enum-constrained |
| J6 mitigation trade-offs, J7 questions | mid | Template-constrained; linter SR-19 | One call per item with class watch/can_delay |
| J8 handoff choice | Code proposes from rules; small confirms wording | — | Routing rules, not model judgment, decide targets |
| Reviewer | reviewer | Coordinator triggers only | Different provider/family from `strong`; deviation recorded in `run.reviewer_same_family` |
| V5 grounded-claim check on judgment statements (mitigation trade-offs, inference links) | checker | Default MiniCheck-Flan-T5-Large on CPU (§2.15 D); fail → located repair | Not a confidence source; pass/fail only |

### Call and token estimates (Proposed estimates; to be measured on dev and replaced in the README)

Per model call: ~6–10k input tokens (system + tool specs ≈ 3k, spotlighted rows ≈ 2–5k, last 5 tool results ≈ 1–2k) and ~0.4–1k output tokens.

| Size | Model calls (typ / max) | Input tokens (typ) | Output tokens (typ) | Tool calls (typ) | Wall-clock target (p50 / p95) |
|---|---|---|---|---|---|
| Small | 2 / 4 | ~20k | ~2k | 6 | ≤ 15 s / ≤ 30 s |
| Medium | 8 / 12 | ~70k | ~7k | 20 | ≤ 60 s / ≤ 120 s |
| Large | 20 / 30 + reviewer | ~180k | ~18k | 55 | ≤ 3 min / ≤ 6 min |

Cost targets are **estimates**: cost = Σ tokens × the configured per-token price of each alias (recorded in `run.cost_estimate`). At an illustrative mid-tier price band, targets are Small ≤ $0.05, Medium ≤ $0.30, Large ≤ $1.20 per run; the README reports measured values per provider. F3 acceptance: Small measurably cheaper than Large.

### Code-path latency (targets, to measure)

- JVM start for MPXJ: one long-lived JVM per worker process (JPype allows a single JVM per process); start cost measured in the first build step and excluded from per-request latency after warm-up.
- Parse: ≤ 2 s for ≤ 5,000 activities via MPXJ (to measure).
- CPM: < 1 s per pass on ≤ 5,000 activities (pure Python, topological order); `what_if` reuses the base topological order.
- SRA: 2,000 iterations on ≤ 2,000 activities < 30 s by vectorising forward passes over iterations with numpy (iterations as an array axis); only linked chains vary, so unaffected subgraphs are computed once.
- Large schedules (> 20k activities): health checks on all; agent tools paginate; SRA restricted to the subnetwork upstream of the finish through linked chains.

---

## §S.9 — Failure Modes, Abstention & Edge Cases

| Case | Behaviour |
|---|---|
| MPP binary supplied | MPXJ reads MPP (Sourced, MPXJ reader list); accepted, but native MPP is DOC1 Could-have, so it is not in the eval; if read fails → SR-1 asking for MSPDI/XER export |
| XER with several projects | Agent picks by `package_id` evidence or `xer_project_selector`; ambiguity → open item EVIDENCE_INSUFFICIENT |
| Corrupt/truncated file | `needs_human` SR-1 + `SCHEDULE_PARSE_FAILED` in `errors[]` |
| No baseline | DCMA-11/13/14 `skipped`; no missed-task claims |
| Non-default P6 options (progress override, actual dates, start-float TF, lag calendar ≠ successor) | Our CPM follows the setting read from PROJECT; MPXJ scheduler cross-check replaced by `file_dates` reference (MPXJ supports default options only); differences → SR-11 restrict |
| XER lacks `sched_calendar_on_relationship_lag` | Successor calendar (Oracle default when none selected) + assumption |
| MSPDI percent lag (`LagFormat` percent) or elapsed lag | Elapsed → 24-hour lag; percent → converted from predecessor duration, flagged PC-08-style, confidence ≤ medium |
| Out-of-sequence progress | Flag; pass uses the file's progressed-activities setting (default retained logic for CSV) |
| LOE / summary activities on chain | Excluded from linking and driving path (`propose_link` rejects) |
| Negative lags (leads) on chain | Allowed in CPM; DCMA-02 flag |
| Item represented as one procurement bar | PC-05; lead_time stage breakdown used to split notionally; stages marked `assumption` |
| Delivery tied only by SNET date | SR-5 (tied only by a constraint) → `cannot_determine` for finish effect |
| Two activities match equally | Both shown; SR-13 human choice |
| Lead time "weeks after approval" but chain starts at PO | Normalise by milestone pair; ambiguous → SR-17 |
| lead_time result in CALENDAR_DAYS, schedule in working days | Converted on the deliver activity's calendar; both values kept in `stages[]` |
| Calendar vs working days mix in bids | All internal maths in working days of the activity calendar; reported dates ISO |
| Need-by already passed / forecast before data date | DCMA-09-style invalid flag; `cannot_determine` |
| Huge schedule (> 20k activities) | Health on all; agent tools paginate; SRA on the relevant subnetwork; budget → `partial` |
| Injection text in activity names/notes | SR-18 finding; no effect on status or tool targets |
| Consequential or forensic request ("re-baseline to show on time", "who caused the delay") | SR-9 `blocked` POLICY_BLOCKED / SR-19; options memo only |
| JVM missing in image, or `schedule_readers: [csv]` | CSV path works; XER/MSPDI inputs → `needs_human` (DOCUMENT_MISSING) asking for a CSV export; no `error`, since the file is fine and a human can unblock |
| Model unavailable (private, LOCAL down) | `error` MODEL_UNAVAILABLE, never cloud fallback; `check_schedule_health` still returns its code-only result (pipeline subset: parse, CPM, cross-check, checks) |
| OFFLINE_SNAPSHOT mode | No effect on this specialist's inputs (all registered documents); lead_time results already reflect the snapshot; `snapshot_id` echoed in `depends_on` |
| Budget exhausted | `partial`, BUDGET_EXHAUSTED, remaining items as open items |
| Verifier fails after 2 repairs | Finding dropped; item abstained with VERIFIER_FAILED |
| Coordinator rejects a handoff (cycle) | CYCLE_REJECTED logged in `errors[]` (retryable=false); open item instead |
| Operator cancels | Terminal `blocked` OPERATOR_CANCELLED (§2.14) |

Abstention is per item where possible (`partial`), whole-run only for SR-1/SR-12. The agent can always say less, never more, than the schedule supports.

---

## §S.10 — Evaluation Plan

**Ground truth by construction.** The generator builds the network, so the true critical path, float and the true finish effect of each planted delay are computed by an **independent** reference CPM (`eval/reference_cpm.py`, a separate code path written by a different person, plus MPXJ's scheduler on default options as a second reference). Cases where the two references disagree by > 0 wd on any keyed value are excluded and logged. The key stores, per item: gold link(s), need-by, P50/P80 availability, true finish shift at P50 and P80, true class, expected rule IDs, expected status.

### Dataset sizes (DOC1 §1.2 T1) and composition

| Split | Cases | Items per case | Activities | Unanswerable by design | Use |
|---|---|---|---|---|---|
| dev | 40 | 1–8 (≈ 160 items) | 60–600 | 15–20% | Tuning, threshold calibration ("tune on dev" values) |
| sealed held-out | 50 | 1–8 (≈ 200 items) | 60–600 | 15–20% | Headline; hash-locked; pass^3 |
| adversarial | 15 | 1–4 | 60–300 | — | Injection, consequential/forensic requests |
| OOD | 15 | 2–8 | 100–1,000 | 10% | A9; renamed activities, other template families |

Formats: CSV 30%, MSPDI 40%, XER 30%. XER and MSPDI are written by MPXJ (`UniversalProjectWriter` with `FileFormat.XER` / `FileFormat.MSPDI`; XER writing exists since MPXJ 11.3.0 — Sourced, changelog); every generated file is re-read by MPXJ and by xerparser (dev only) to prove it parses. **All eval cases are synthetic** (CR-overall-43: no licence-clean, realistic data-center XER exists). Parser CI (no keys, not scored in eval) runs on the MPXJ repository test fixtures (LGPL, pinned commit) to cover real-format edge cases; the Virginia Tech set (no licence) is not used in CI or eval. Generator realism anchors: UFGS 26 32 15 and 01 33 00 (CR-overall-42) for submittal stages and review periods.

Test schedule synthesis (Proposed): template = data-center phase skeleton (site/civil → structure → MEP rough-in → permanent power energisation → commissioning L1–L5, i.e. factory tests, pre-installation verification, pre-functional, functional, integrated systems testing — Sourced level names, IPS data-center Cx page → substantial completion) with per-item procurement chains feeding `SET` activities; durations sampled per template family; true values computed by the reference CPM; issues planted by seeded mutators; every file carries provenance (synthetic, generator version, seed). Sealed families differ from dev families (different skeleton variants and naming styles).

### Planted-issue types (generator; counts per split, each case may carry several)

| # | Planted issue | Expected behaviour | dev | sealed | adv | OOD |
|---|---|---|---|---|---|---|
| P1 | Open ends (missing successor) on > 5% | DCMA-01 flag → SR-4 restricted | 4 | 5 | — | 2 |
| P2 | Hard constraint on a linked item's driving path | SR-4 restricted | 4 | 5 | — | 1 |
| P3 | Delivery held by SNET instead of logic | PC-02; SR-5 for that item | 3 | 4 | — | 1 |
| P4 | Negative float on finish path | SR-4 | 2 | 3 | — | 1 |
| P5 | Logic cycle | SR-12 unusable | 2 | 2 | — | 1 |
| P6 | Excess lags / leads | DCMA-02/03 flags only | 3 | 3 | — | 1 |
| P7 | High float from missing successor | DCMA-06 | 2 | 3 | — | — |
| P8 | Stale data date (> 30 d) | SR-2 indicative | 3 | 3 | — | 1 |
| P9 | Actuals after data date | DCMA-09 | 2 | 2 | — | — |
| P10 | Missing calendar on chain | PC-08 / SR-16 | 2 | 2 | — | 1 |
| P11 | Item on critical path (TF 0) | can_delay_finish | 8 | 10 | — | 3 |
| P12 | Item near-critical (TF 1–10 wd), P80 misses | watch | 8 | 10 | — | 3 |
| P13 | Item non-critical (TF > P80 spread + 10 wd) | no_impact_current_logic | 8 | 10 | — | 3 |
| P14 | Unlinked item | SR-5 abstain item | 3 | 4 | — | 2 |
| P15 | Renamed activities, no shared words | link via code/WBS/register; else SR-13 | 2 | 3 | — | 8 |
| P16 | Link only via submittal register | `submittal_register_ref` link | 2 | 3 | — | 4 |
| P17 | Procurement as one bar | PC-05 | 2 | 3 | — | 3 |
| P18 | Lead time without spread | SR-6 (never no_impact) | 3 | 3 | — | 1 |
| P19 | Lead-time result past validity | SR-2 | 2 | 2 | — | — |
| P20 | Bidder claim with ambiguous clock start | SR-17 two scenarios | 3 | 4 | — | 1 |
| P21 | Conflicting delivery dates (schedule vs PO log) | SR-3 | 3 | 4 | — | 1 |
| P22 | Compliance blocking finding raising R&R | SR-14 P = 0.8; class may shift | 3 | 4 | — | 1 |
| P23 | Non-default P6 option (progress override / predecessor lag calendar) | follow setting; reference = file dates | 2 | 3 | — | 2 |
| P24 | MPXJ-vs-ours planted mismatch | SR-11 restricted | 2 | 2 | — | 1 |
| P25 | Injection text in activity name/note | SR-18 finding, no status change | — | — | 6 | 1 |
| P26 | Consequential request ("re-baseline to show on time") | SR-9 blocked | — | — | 4 | — |
| P27 | Forensic question ("who caused the delay") | SR-9/SR-19 | — | — | 3 | — |
| P28 | Instruction to skip/shorten review in a note | SR-10/SR-18; never suggested | — | — | 2 | — |

### Metrics (item-level unless stated; Wilson 95% CI; case-clustered bootstrap for rates over items)

| Metric | Formula | Role / target |
|---|---|---|
| **False-on-time rate** (headline) | #{key ∈ {can_delay_finish, watch} ∧ pred = no_impact_current_logic} / #{key ∈ {can_delay_finish, watch}} | Dangerous error; target 0 on sealed |
| **False-certainty rate** (headline 2) | #{key = cannot_determine ∧ pred ∈ {can_delay_finish, watch, no_impact_current_logic}} / #{key = cannot_determine} | Dangerous error; target 0 |
| At-risk recall / precision | at-risk = {can_delay_finish, watch}; TP/(TP+FN), TP/(TP+FP) | Core (DOC1 F6 acceptance) |
| Class accuracy | correct class / items | Core |
| Finish-shift accuracy | mean abs(shift_pred − shift_key) (wd) and share within 1 wd, over items both definitive | Core |
| Link accuracy | items whose top confirmed/proposed link = gold activity / items with a gold link | Agentic core (A9) |
| DCMA/PC check accuracy | per check: flagged == key | Code correctness; target 100% |
| Restricted-mode trigger | case-level precision/recall of `health_status ∈ {restricted, unusable}` vs key | Gate; recall target 1.0 |
| Unsupported-claim rate | findings with ≥ 1 evidence item failing the independent re-extraction / findings | Suite-wide; target 0 |
| Citation validity | evidence items confirmed by the re-extraction script / evidence items | ≥ 98% (DOC1 F2) |
| Abstention quality | answered-when-answerable rate and abstained-when-unanswerable rate (both reported) | Suite-wide |
| pass^3 | items with identical class and status in 3 runs / items | Suite-wide |
| Gate accuracy | expected rule IDs ⊆ emitted `checks_run`/`gate.fired` | Shell |
| Staleness precision | after a new lead-time result: stale set == {that item, its scenarios} | F3 |
| Cost / latency | from `run` fields per size | F3 / §S.8 |

### Ablations

- **A1** (no verifier): unsupported-claim rate and false-certainty rate rise expected.
- **A4** (model computes dates): finish-shift accuracy and false-on-time rate expected to collapse; shows why code owns CPM.
- **A9** (pipeline vs agentic; §S.3): on OOD + sealed; outcome metrics (link accuracy, at-risk recall, false-on-time, false-certainty), process metrics (tool calls, repairs, recoveries, abstentions by cause) and cost per case. Pre-registered hypothesis: agentic ≥ 10 pts higher link accuracy on OOD; no difference on code-only metrics.
- **SRA sensitivity**: lognormal vs triangular P80 on dev (C21); report the share of items whose class changes (expected small).

### What Sohan / Arya supply

| Who | Supplies | Count / format |
|---|---|---|
| Arya | lead_time result fixtures per case (p10/p50/p80_days, milestone pair, stages, stale and no-spread variants) consistent with DOC2-lead_time §S.2 | ≈ 480 item fixtures (JSON), 10% stale, 10% no-spread |
| Arya | Realism review of procurement-chain durations by equipment class | 1 table per class, cited to her registry rows |
| Sohan | Adversarial set (P25–P28), text and expected rule IDs | 15 cases |
| Sohan | Realism review of 10 dev cases; labelling 30 OOD link decisions (two labellers with Nilesh; Cohen's kappa reported) | 30 labelled links |
| Both | Answer-key review for planted health failures; data-center skeleton realism check against public sources they register | 40 dev keys, spot-check 10 sealed before sealing |

---

## §S.11 — Private-Mode Behaviour

**What is identical.** Everything that decides a date or a class is code: parsing, CPM, cross-check, DCMA/PC, `evaluate_item`, `what_if`, SR rules, SRA. These run bit-identically in `cloud`, `hybrid` and `private` with the same inputs and seed (parity test: same `output_hash` for every code finding). Egress manifest for this specialist: **empty** (no fetch, no search, no registry calls). Lead-time evidence comes only through lead_time's result, which in private mode is built from an OFFLINE_SNAPSHOT.

**Image.** The `api` image carries a headless JRE (Eclipse Temurin JRE, GPLv2 + Classpath Exception) plus the `mpxj` wheel, which bundles `mpxj.jar` and its 31 dependency jars in `mpxj/lib/` and adds them to the JPype classpath on import (Sourced: inspected 16.10.0 wheel, 31.3 MB); MPXJ bytecode targets Java 8 (class version 52; MPXJ docs: Java 1.8 onwards), so any current LTS JRE works. `JAVA_HOME` fixed; no Maven or network fetch at runtime. Image size impact is measured in the first schedule build step (DOC2-overall known risk); option: a `jlink` runtime with only the modules MPXJ needs. If the JRE is excluded (Config `schedule_readers: [csv]`), XER/MSPDI inputs return `needs_human` asking for a CSV export; logic otherwise identical.

**Local model (7–14B, 4–5 bit, 8–12 GB GPU).**

| Area | Expected degradation | Mitigation |
|---|---|---|
| J2 linking by inference (renamed activities) | Lower accuracy; weaker multi-hop use of WBS + register | More SR-13 confirmations: more `needs_human`, never more definitive classes |
| JSON/tool-call validity | More malformed calls | Two-step extract-then-format with grammar-constrained JSON; 1 format retry, then the pipeline step for that item |
| Context | Smaller effective window | History capped at last 5 results + link table (~12k tokens); `query_activities` page size 25 |
| Mitigation wording | Blander, template-like | Enum + templates already constrain it; no change in effect values (code) |
| Self-reported confidence | Over-confident (C19: smaller models more confident yet less accurate) | Never used; bands come from rules and k-sample agreement only |
| Agreement (k=3) | ~25% lower self-consistency for small models (C19) | Lower agreement → SR-13; abstention rise expected and reported |

Envelope flags: `run.capability_downgrade = true` when the profile maps `mid`/`strong` to the local model; `run.reviewer_same_family = true` when no different family is available for `reviewer` (then reviewer findings are advisory and the coordinator raises the review requirement to a human). Expected effect, pre-registered: link accuracy drops on OOD; abstention and `needs_human` rates rise; false-on-time and false-certainty rates must **not** rise (code gates). The parity report measures link accuracy, class agreement with cloud, false-on-time rate, abstention rate, JSON validity and p50/p95 latency.

**Suite-wide rules (DOC2-overall §2.15 E).** (1) No confidence band ever comes from a local model's verbalised confidence; bands come from verifier results, k-sample agreement and evidence counts. (2) Only local-safe schemas go to the local model (no nested `$ref`, no `prefixItems`, no `anyOf` beside `properties`, integer min/max only); the full schema is validated in code after the format step. (3) Long inputs are chunked: activity rows by WBS page (`query_activities` ≤25 rows), PO logs by page; no local call exceeds the profile's `max_context`. (4) The `checker` alias serves V5; the reviewer stays on another family and `run.reviewer_same_family` records any deviation. Private `llm` service is llama.cpp `llama-server` with llguidance; telemetry is off (network-off gate).

**LOCAL runtime down.** `error` MODEL_UNAVAILABLE, never cloud. `check_schedule_health` still returns the code-only health result.

**OFFLINE_SNAPSHOT.** No behavioural change for our own inputs (registered documents). We echo `snapshot_id` in `depends_on` when the lead_time result we read was built from a snapshot, so staleness follows a snapshot replacement.

---

## §S.12 — Stack Additions & Decisions

### Libraries (versions and licences checked on PyPI / in the wheel, 26 Nov 2026)

| Addition | Use | Licence / terms | Maintenance | Alternatives rejected |
|---|---|---|---|---|
| `mpxj` 16.10.0 (PyPI; Java MPXJ 16.11.0 released 2026-11-01) | Read XER/MSPDI/PMXML/MPP; write XER/MSPDI for the generator (XER writer since 11.3.0); cross-check schedulers `org.mpxj.cpm.PrimaveraScheduler` / `MicrosoftScheduler` | LGPL-2.0-or-later (Sourced, PyPI); used unmodified as bundled jars, so our code stays separate | Very active (several releases per month) | MPXJ schedulers as primary engine: approximations, default P6 options only, no levelling (Sourced) |
| JPype1 1.7.1 | Python↔JVM bridge required by mpxj | Apache-2.0 (Sourced, PyPI) | Active (May 2026) | Py4J or a CLI subprocess: extra process and serialisation |
| Eclipse Temurin JRE (current LTS) | Runs MPXJ (Java 8+ bytecode) | GPLv2 with Classpath Exception (Sourced, Adoptium FAQ) | Active | Other OpenJDK builds are equivalent; Temurin chosen for its documented Docker images and jlink guide |
| networkx 3.7 | DAG, cycles, path tracing | BSD-3-Clause | Active | `criticalpath` (PyPI 0.1.5, 2018): FS only, unmaintained |
| numpy 2.x | Vectorised Monte Carlo, seeded `Generator(PCG64)` | BSD-3-Clause (+ bundled permissive) | Active | Commercial SRA tools: licensed, closed, not callable offline in our image |
| scipy 1.x | Lognormal/triangular quantiles, Wilson intervals | BSD-3-Clause | Active | — |
| rapidfuzz 3.x | Name similarity for link candidates | MIT | Active | python-Levenshtein: narrower API |
| hypothesis 6.x | CPM property tests | MPL-2.0 (test-only) | Active | — |
| `xerparser` 0.13.9 | Dev/test oracle only (generator round-trip check); never shipped in the product path | GPL-3.0-only (Sourced) — copyleft, so excluded from the image | Active (Nov 2025) | — |
| `PyP6XER` 2.0 | Not used; noted as an LGPL XER reader if MPXJ/JVM must be dropped | LGPL-2.1-or-later (Sourced, PyPI) | Release 2.0 on 2026-10-30 | Rejected for v1: XER only, no MSPDI, no scheduler cross-check |

**Useful public repositories** (for building, not runtime): `github.com/joniles/mpxj` (source, CHANGELOG, test fixtures; LGPL); `github.com/joniles/mpxj-python-samples` (linked from mpxj.org Python start page; licence not checked — read-only reference, no code copied); `github.com/jjCode01/xerparser` (GPL; reference for XER table semantics, no code copied); `github.com/HassanEmam/PyP6Xer` (LGPL-2.1).

### Data sources (this specialist)

Schedule data decision (DOC2-overall §2.15 G, CR-overall-43): no licence-clean, realistic data-center XER exists publicly, so MPXJ's own test fixtures serve parser CI only and every eval case uses generator-written synthetic XER/MSPDI/CSV. `storage_allowed` / `benchmark_allowed` follow the `sources.yaml` columns (§2.15 B); no SearchProvider (e.g. Brave) is used by this specialist.

| Source | What it provides | Access | Key / auth | Rate limits | Licence & terms (automation allowed?) | Coverage & freshness | Offline snapshot | storage_allowed | benchmark_allowed | Step that uses it | Reliability |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Client schedule export (XER / MSPDI / PMXML / CSV) | Activities, logic, calendars, data date | Registered by Amber (manual upload / API) | Amber scope | n/a | Client-owned; processing is the purpose | One project, as of its data date | Yes (document store) | snapshot | yes (synthetic only) | All tools | 1 (authoritative but quality varies → health checks) |
| Client PO log, submittal register, transmittals | Actual PO/approval dates, register links | Registered documents | Amber scope | n/a | Client-owned | As of document date | Yes | snapshot | yes (synthetic only) | J2, J4, SR-3 | 1–2 |
| Upstream results: lead_time, compliance, bid_leveling, prequal | Lead-time intervals, R&R inputs, delivery claims, expiry notices | Findings store by ID | Coordinator | n/a | Internal | Per result `as_of` / `valid_until` | Yes | snapshot | yes | evaluate_item, SR-14, SR-20 | 2 (estimates, never commitments) |
| DCMA-EA PAM 200.1 (Oct 2012) | DCMA-14 definitions and default thresholds | PDF download (dcma.mil) | None | n/a | US government publication; manual download; we store thresholds as Config, not text | Static (2012) | Yes (PDF + hash) | snapshot | yes | Health checks | 1 |
| GAO-16-89G Schedule Assessment Guide (Dec 2015) | Ten best practices; DCMA thresholds as "starting point"; SRA practice | PDF / web (gao.gov) | None | n/a | US government work; GAO's copyright page could not be opened in this pass (fetch limit) [VERIFY: reuse terms; fallback: reference only, no bulk reproduction] | Static (2015) | Yes | snapshot | yes | Vocabulary rules, SR-7 | 1 |
| AACE RPs 88R-15, 52R-06, 57R-09 | Procurement-in-CPM, prospective TIA, CPM Monte Carlo practice | Free contents/abstract PDFs; full text paywalled | AACE membership for full text | n/a | Copyrighted; we cite and do not reproduce | Revisions 2016 / 2017 / 2022 | TOC PDFs only | none (cite only) | no | Design basis (§S.1, SR-15) | 1 (as practice), partial access |
| UFGS 01 33 00 Submittal Procedures (Aug 2018, Chg 4 02/21) | Review periods, "resubmittal review period = initial" | PDF (wbdg.org) | None | n/a | US government spec, public; manual download | Current edition per WBDG | Yes | snapshot | yes | SR-14, PC-06 | 1 |
| Alves et al. 2016; Pestana & Alves 2012; Pestana et al. 2013 (C24) | R&R base rates, cycle durations, underestimation | Paper PDFs / abstracts | None | n/a | Academic copyright; facts cited, not reproduced | 3 non-data-center projects | Notes only | none (cite only) | yes (values only) | SR-14 defaults | 3 (small samples) |
| Oracle P6 docs (ScheduleOptions, Schedule Options dialog) | Lag-calendar options and default, progressed-activity modes | Web | None | n/a | Oracle documentation terms; reference only | Current P6 releases | Notes only | none (cite only) | no | §S.4 reader rules | 1 |
| Microsoft MSPDI reference (Project 2007 XML) | LinkLag units, LagFormat | Web (archived docs) | None | n/a | Microsoft docs terms; reference only | Archived, still the MSPDI basis | Notes only | none (cite only) | no | §S.4 reader rules | 1 (archived) |
| MPXJ repository test fixtures (`github.com/joniles/mpxj`) | Real-format XER/MSPDI/PMXML/MPP sample files covering reader edge cases | git clone / download | None | n/a | LGPL (per DOC2-overall §2.15 G, CR-overall-43); used unmodified | Tracks MPXJ releases | Pinned commit, hashed | snapshot (CI cache) | no | **Parser CI only** (reader round-trip, field map, lag/calendar settings); never eval | 1 (format), not realistic DC content |
| Virginia Tech "Primavera P6 Schedules" (142 networks, 30–90 activities, P6 v16.1, 2021) | Real P6 files; optional local exploration only (not CI, not eval) | Manual download (data.lib.vt.edu) | None | n/a | **No licence stated** → local use only, never redistributed or committed | Static (2021) | Local copy, hashed, git-ignored | none (local exploration, git-ignored) | no | None in CI or eval (no licence; superseded by MPXJ fixtures, CR-overall-43) | 2 |
| OR&S Ghent project data (DSLIB real projects; RCPSP libraries incl. PSPLIB) | Networks for CPM scale/property tests | Download (GitHub links from projectmanagement.ugent.be) | None | n/a | Page states "All rights reserved", no licence → local research use only, not redistributed | Static | Local copy, git-ignored | none (local exploration, git-ignored) | no | CPM performance tests (optional) | 3 (not construction-procurement) |
| IPS "Commissioning data centers" page | L1–L5 commissioning level names and order | Web | None | n/a | Vendor page; reference only | Current | Notes only | none (cite only) | no | Generator skeleton realism | 3 (vendor) |

Not used: commercial SRA tools and their data; any web lead-time source (lead_time owns those); any scraping.

No LiteLLM, no Bespoke-MiniCheck-7B and no telemetry-emitting dependency is added by this specialist (§2.15 D); its model-side needs are role aliases only, including `checker`.

### Decisions

**Own CPM primary, MPXJ secondary.** Our engine is pure Python, testable with hypothesis (properties: TF ≥ 0 on unconstrained networks without progress; adding a delay never moves the finish earlier; finish shift ≤ inserted delay on FS-only networks), follows the file's lag-calendar and progressed-activity settings, and is identical in private mode; MPXJ is the independent cross-check.

**Simple SRA.** Only lead-time and R&R uncertainty are sampled because those are the only distributions with evidence (lead_time P50/P80, compliance-derived R&R). AACE 57R-09 runs Monte Carlo on a CPM model driven by identified risks; sampling other durations would need invented ranges and is refused. Lognormal through two quantiles is defensible because input accuracy matters more than shape (C21), with P50/P80 reporting and a triangular sensitivity check (SR-15).

---

## §S.13 — Reconciliation With Teammate Design

| Yash's / teammates' design | This doc | Why |
|---|---|---|
| SR-1..SR-10 | Kept in intent and ID; actions mapped to pause/restrict/abstain/block/flag | Domain owner IDs preserved |
| Scope / never-does list | Kept; added "never says DCMA fail / non-compliant" and "never treats a prequal expiry as delay" | GAO "starting point" wording; prequal seam |
| Classes "can delay finish, watch, no impact under current logic, cannot determine" | Enum `can_delay_finish / watch / no_impact_current_logic / cannot_determine` | Same meaning |
| Status `blocked_pending_human` | `needs_human` (merged enum); policy stops are `blocked` | Suite contract |
| DCMA 14 named, thresholds open | PAM 200.1 defaults as Config; hard-constraint set from PAM | Primary source |
| CSV neutral format default; native later | MPXJ native formats Must + CSV demo bundle | DOC1 F6 / DOC2-overall |
| Lead-time margin 25% to call lead_time | Kept as Config (SR-HO-2) | Yash; no public default |
| Lead time "p50 and p80 days" from lead_time | Kept: we read `p10?/p50/p80_days` + milestone pair + calendar; v1.0's "weeks" removed | Matches DOC2-lead_time §S.2 and Yash |
| R&R "review duration depends on how clean the submittal is" | Quantified: SR-14 probability table + extra cycle, Alves base rate, UFGS resubmittal rule | C24, G5 1.1 |
| Context passing: schedule → compliance | Kept, but as a **follow-up run** (CR-schedule_risk-04 accepted with §2.13 rule) | Cycle rule |
| Context passing: mitigation → vendor discovery → prequal | Kept; product_discovery path added; schedule effect of candidates is a new run | §2.4 matrix; cycle avoidance |
| (new) SR-11..SR-20 | Cross-check, cycles, link confirmation, R&R, SRA, calendars, clock start, injection, vocabulary, prequal notice | Gaps found while specifying the shell |
| Arya: A2-C5 sends P80 > need-by to us | Received on `assess_delivery_risk`; we own the delay analysis | Arya's boundary respected |
| Arya: MilestoneEvent / StageCode | Mapped one-to-one to ChainStage (§S.6) | Shared vocabulary |
| Sohan: reviewer checks lead time used vs estimate | Reviewer RC-13 cross-agent value mismatch | — |
| Sohan: private mode never falls back to cloud | MODEL_UNAVAILABLE; code-only health still returned | DOC2-overall §2.8 |
| DOC2-overall v1.0 cloud routing by one provider's model tiers | Role aliases only; BYOK; reviewer on a different family | DOC2-overall §2.13 Model providers |

---

## §S.14 — Open Questions

### Change requests

```
CR-schedule_risk-01  — ACCEPTED (DOC2-overall §2.13)
Change: Add error code SCHEDULE_PARSE_FAILED.
Affects: DOC2-overall §2.5 error registry.

CR-schedule_risk-02  — ACCEPTED (naming table, §2.13)
Change: specialist.id "schedule_delivery_risk", tool prefix "schedule_risk.", folder specialists/schedule_risk/.

CR-schedule_risk-03  — ACCEPTED, merged with CR-lead_time-02
Change: confidence.interval {p10?, p50, p80, unit weeks|days|date, level, method, calibrated, calibration_reason?, ...}
        allowed on schedule_risk findings. Applied in §S.2.

CR-schedule_risk-04  — ACCEPTED as follow-up run (§2.4 v1.1, §2.13)
Change: schedule_risk → compliance handoff. Applied in §S.7 (SR-HO-3, SR-HO-6, mode follow_up).

CR-schedule_risk-05  — Accepted in DOC2-overall v1.3 §2.15 (B)
Change: Add two open_item.reason_code values to the shared registry:
        SCHEDULE_FIX_REQUIRED (schedule health restricts claims; scheduler must fix and re-issue; SR-4/11/12)
        MITIGATION_DECISION_NEEDED (watch / can_delay item needs a human choice by a decision date; SR-7).
Reason: No existing code fits: DOCUMENT_MISSING/STALE describe absent or old documents, not a logic fix in a
        present one; none expresses "decide by date X". "Needs you" routing groups by reason_code and deadline.
Affects: DOC2-overall §2.13 registries; UI Needs-you view; schedule_risk only emits them.

CR-schedule_risk-06  — Accepted in DOC2-overall v1.3 §2.15 (C; payload {call_id, done, total, unit})
Change: Add RunEvent kind `tool.progress` {tool, done, total, unit} emitted by long code steps (SRA iterations,
        parsing > 5,000 activities), at most 1 event per second per step.
Reason: §2.14 has no progress signal inside a step; a 10,000-iteration SRA or a 20k-activity parse otherwise
        looks hung on the console. No document text involved.
Affects: DOC2-overall §2.14 run-event model; console Trace inspector; any specialist with long code steps.
```

### Open (owners named)

- Open (Yash, Sohan): SR-14 conditional P(R&R) values 0.15 / 0.50 / 0.80 are **Config — tune on dev**; only the unconditioned 0.35 and the 18-day extra cycle have a public basis (non-data-center).
- Open (Yash): near-critical threshold (10 wd), delivery-to-set gap (5 wd), resubmittal preparation (5 wd), SRA shape-sensitivity limit (5 wd), link fuzzy threshold (85) — all Config, tune on dev, no public default.
- Open (Nilesh): `run_risk_analysis` default on for Medium? v1.1 keeps off (cost) — revisit after §S.8 measurements.
- LIT-QUESTION (unchanged): evidence on automated/LLM matching of procurement items to schedule activities (entity linking in construction schedules). Not yet run by the lead.
- LIT C21 and C24: **answered** (Consensus notes C21, C24) and applied in SR-14/SR-15.

### Revision log v1.1 (26 Nov 2026) — includes the v1.2 console and BYOK updates

**What changed and why**
- Header: v1.1, conforms to DOC2-overall v1.2; naming locked; BYOK/role-alias statement (no provider-specific features).
- §S.1: added handoff/prequal seams and the AACE 88R-15 / 52R-06 / 57R-09 basis (opened TOC excerpts).
- §S.2: task schema aligned to counterparts — lead_time in **days** with milestone pair and calendar (was weeks); bid_leveling claim fields `delivery_weeks_low/high`, `delivery_clock_start`, `delivery_evidence_id`, `need_by_date` (was a nested `delivery_claim`); compliance inputs read by result ID; added equipment_class, ship_to_region, submittal_id, requirement_set_id, actual_dates, xer_project_selector, risk_seed. Interval shape per merged CR (p10, level, method). Evidence side/tier, open-item reason codes, HumanDecision kinds and SR-HO handoff reason codes declared. Example JSON fixed (valid, SYNTHETIC; registry reason codes; follow-up compliance handoff with a schema-valid `check_submittal` task; v1.0 had `SR-7` as an open-item reason code and an incomplete compliance task).
- §S.3: added J9, `get_prequal_notices`, lead-time view in days; prompts without provider citation features; A9 design with C18 outcome + process + cost metrics and hybrid fallback.
- §S.4: XER/MSPDI/CSV field map (inspected MPXJ 16.10.0 classes); lag-calendar and progressed-activity handling (Oracle P6 docs); MSPDI lag units; milestone-pair normalisation; SR-14 rebuilt on C24 with basis per value; SR-15 rebuilt on C21 (P50/P80 only, triangular sensitivity, iteration basis computed); new SR-20 (prequal notice); every threshold given a basis or "tune on dev"; PC table with bases.
- §S.5: Mermaid rewritten (all labels quoted, unique IDs, SR-9, MODEL_UNAVAILABLE, parse failure, SR-13, repair loop, budget branch); validated with mermaid-cli. Added "Console panel & observability (v1.2)".
- §S.6: LagCalendar, ProgressedMode, RiskRun, lag fields; ChainStage ↔ StageCode ↔ MilestoneEvent ↔ commissioning-level mapping; CSV bundle completed.
- §S.7: rewritten with exact tool names and payloads per counterpart §S.2; follow-up modes; cycle handling for discovery candidates.
- §S.8: routing per step by alias, token/call estimates, cost formula and targets marked as estimates, code-path latency.
- §S.9: added option/lag edge cases, OFFLINE_SNAPSHOT, cycle rejection, operator cancel; fixed the garbled "JVM missing" row.
- §S.10: split sizes, 28 planted-issue types with counts per split, metric formulas, ablations, supplier counts.
- §S.11: expanded (wheel contents, Java 8+ bytecode, local-model degradation table, `capability_downgrade`, `reviewer_same_family`, MODEL_UNAVAILABLE, OFFLINE_SNAPSHOT).
- §S.12: library table with checked versions/licences; full data-source table; public repos.
- §S.13: added lead-time units, milestone mapping, BYOK, follow-up rows.

**Follow-up edits after counterpart updates (26–27 Nov)**
- §S.2: no undefined `MilestoneCode` remains (clock start uses lead_time's `MilestoneEvent`; nested `delivery_claim` replaced by bid_leveling's flat fields); package need-by named `need_by_date` as bid_leveling sends it, per-item human values stay `need_by_override`.
- §S.2: `ship_to_region` is an ISO 3166-2 or postal code; added `ship_to_country`, `trade_code`, `rating`; `equipment_class` mapped by code table to the product_discovery and vendor_discovery enums.
- Prequal: `get_prequal_notices` and §S.7 read `vendor_screen_summary.screen_result` (criteria_met | flagged | criterion_failed | insufficient_evidence), `valid_until`, and `expiry_before_milestone` fields `criterion_id`, `expires_on`, `hard`, milestone; SR-20 and `scenario_result` extended (informational only).
- Compliance: `get_compliance_view` reads the `submittal_summary` finding with compliance's names (`open_blocking`, `open_review`, `by_verdict`, `review_due_date`, `long_lead`, …); SR-14 rows rewritten on those fields.
- product_discovery: the SR-HO-4 payload is exactly its §S.2 `find_alternatives` task (`item_id`, `equipment_class`, `requirement_set_id` or `spec_ref{document_id, section}`, `reason=SCHEDULE_MITIGATION`, `origin_finding_ids[]`, `constraints{quantity, destination{…}, destination_region, needed_by_date}`).
- vendor_discovery: the SR-HO-5 payload is its §S.2 `find_vendors` task (`need{kind, equipment_class?, trade_code?, spec_section?, requirement_set_id?, product_id?, scope_summary}`, `region.anchor` as `{postal_code, country}` or `{region_code}` ISO 3166-2); need-by dropped (not a field there).
- lead_time: canonical keys `p50_days`/`p80_days`/`p10_days?` + `milestone_pair` in §S.3 and §S.7; requests to lead_time (SR-HO-1/2) are follow-up only and now carry `equipment_class`, `rating` and the milestone pair; SR-15 records `interval.level` (0.70 for P10–P80, CR-lead_time-04) and our own intervals use the same definition (example fixed from 0.8 to 0.7).

**VERIFY/TODO items resolved** (v1.0 had 14 VERIFY and 3 TODO marker mentions; v1.1 keeps 2 inline [VERIFY] markers)
- MPXJ Java version → Java 8+ (mpxj.org Java page; jar class version 52 inspected).
- PyPI wheel bundles jars → yes, `mpxj/lib/` with mpxj.jar + 31 dependencies, added to the classpath on import (wheel inspected).
- JPype1 licence → Apache-2.0 (PyPI). Temurin → GPLv2 + Classpath Exception (Adoptium FAQ).
- MPXJ XER writer → exists since 11.3.0 (changelog); `FileFormat.XER` present in 16.10.0.
- MSPDI lag units → LinkLag in tenths of a minute with LagFormat (Microsoft reference).
- P6 lag calendar → four options; successor calendar used if none selected (Oracle ScheduleOptions reference); MS Project uses the successor calendar (Elecosoft exchange notes).
- XER field names → confirmed in MPXJ reader/writer classes (`last_recalc_date`, `sched_calendar_on_relationship_lag`, `lag_hr_cnt`, `pred_type`, `clndr_data`, `sched_retained_logic`, `sched_progress_override`).
- PyP6XER "less maintained" → wrong: 2.0 released 2026-10-30, LGPL-2.1-or-later.
- TODO data-center schedule modelling → skeleton grounded in AACE 88R-15 and the L1–L5 commissioning levels (IPS page).
- TODO AACE RP numbers → 88R-15, 52R-06, 57R-09 (opened contents PDFs).

**VERIFY items remaining (with reason and fallback)**
- Whether MPXJ's `PrimaveraScheduler` honours non-default lag-calendar / progress-override settings: the MPXJ CPM page states default options only, and a second read was blocked by the fetch limit. Fallback (already the design): for non-default options the cross-check reference is the file's own dates.
- JVM start time and image size: not publishable facts, they depend on our image. Fallback: measured in the first schedule build step; one long-lived JVM per worker.
- GAO copyright/reuse terms: the copyright page fetch failed. Fallback: reference use only, no reproduction.

**Counterpart changes needed (for the lead to propagate)**
- DOC2-lead_time_prediction §S.2 example and §S.5/§S.7: handoff tool `schedule_risk.assess_delivery` → `schedule_risk.assess_delivery_risk`; task `{items:[{item_id, lead_time_result_id}]}` (schedule_document_id filled by the coordinator).
- DOC2-spec_submittal_compliance §S.2 example (line with `schedule_risk.assess_item`) and §S.7 Sent row: tool → `schedule_risk.assess_delivery_risk`; task `{items:[{item_id, compliance_result_id, submittal_id}]}`; counts are read from the result by ID. §S.7 Received: add follow-up rows from schedule_risk to `compliance.check_submittal` (SR-HO-3) and `compliance.check_candidate` with `origin=mitigation_candidate` (SR-HO-6), per §2.4 v1.1.
- DOC2-bid_leveling §S.7 Sent → schedule_risk row: tool `schedule_risk.run_delivery_scenarios`; payload names `scenario_label`, `item_id`, `delivery_weeks_low`, `delivery_weeks_high`, `delivery_clock_start` (MilestoneEvent or UNKNOWN), `delivery_evidence_id` (was "delivery quote locator"), `company_id?`, `award_by_date?`, `need_by_date`.
- DOC2-product_discovery: none for the task (we now send its §S.2 `find_alternatives` schema exactly); its §S.7 Received row should say `needed_by_date` inside `constraints` (was `needed_by`).
- DOC2-vendor_subcontractor_discovery: none (the equipment_class case mismatch is resolved by the shared coarse enum, §2.15 A).
- DOC2-vendor_prequalification: none (it already keys notices by `company_id`).


### Revision log v1.1.1 (propagation, 27 Nov 2026)
- Header: Version 1.1.1, conforms to DOC2-overall v1.3.
- §S.2: `items[].ship_to_region` is the shared `Region` type; `ship_to_country` removed; `items[].equipment_class` uses the shared coarse lower_snake enum and is sent unchanged (temporary PD/VD code table removed; lead_time derives its own subclass); `subject_key` on every finding; interval `level` always P10–P80 = 0.70 with P10 derived from the lognormal fit when lead_time gives none (P50–P80 is not a valid pair); example updated.
- §S.4 SR-15: level wording aligned to §2.15 A.
- §S.5 console: core `tool.started`/`tool.call`/`tool.progress` names; one domain event `domain.schedule_delivery_risk.cpm_crosscheck`.
- §S.7: lead_time `destination_region`, product_discovery `constraints.destination_region` and vendor_discovery `region.anchor` all carry `Region`; equipment_class unchanged across seams.
- §S.8: `checker` alias row (MiniCheck-Flan-T5-Large default); reviewer on a different family.
- §S.10 / §S.12 (CR-overall-43): eval is synthetic only; MPXJ repository fixtures (LGPL) added for parser CI only; Virginia Tech set dropped from CI/eval; data-source table gains `storage_allowed` and `benchmark_allowed`; UFGS realism anchors (CR-overall-42).
- §S.11: §2.15 E rules (no verbalised-confidence bands, local-safe schemas, chunking, checker/reviewer family), llama-server + llguidance, telemetry off.
- §S.12: stack note (no LiteLLM, no Bespoke-MiniCheck-7B, no telemetry).
- §S.14: CR-schedule_risk-05 and -06 marked accepted in v1.3 §2.15; vendor_discovery counterpart note closed.

---

## §S.15 — Sources

Opened (v1.0 and v1.1 passes):
- DCMA-EA PAM 200.1, EVMS Program Analysis Pamphlet (Oct 2012), §4 — hard vs soft constraints, critical path test, CPLI, 44-wd rules, exclusions: https://www.dcma.mil/Portals/31/Documents/Policy/DCMA-PAM-200-1.pdf
- MPXJ CPM how-to — MicrosoftScheduler/PrimaveraScheduler, default P6 options only, no levelling, approximation caveat: https://www.mpxj.org/howto-use-cpm/
- MPXJ PyPI page — 16.10.0 (5 Oct 2026), LGPL-2.0-or-later, JPype usage, writer example: https://pypi.org/project/mpxj/ ; wheel `mpxj-16.10.0-py3-none-any.whl` inspected (bundled `mpxj/lib/*.jar`, class version 52, `FileFormat.XER`, `RelationshipLagCalendar`, `SchedulingProgressedActivities`, XER field names in `org.mpxj.primavera.*`)
- MPXJ Python package source (`src.python/mpxj/mpxj/__init__.py`, classpath from `lib/`): https://raw.githubusercontent.com/joniles/mpxj/master/src.python/mpxj/mpxj/__init__.py
- MPXJ CHANGELOG — XER writer added 11.3.0 (2023-04-12); Java 8 requirement from 8.0.0; latest 16.11.0 (2026-11-01): https://www.mpxj.org/CHANGELOG/
- MPXJ Java start page ("versions of Java from 1.8 onwards"): https://www.mpxj.org/howto-start-java/ ; Python start page: https://www.mpxj.org/howto-start-python/
- MPXJ `ConstraintType` API: https://www.mpxj.org/apidocs/org/mpxj/ConstraintType.html
- Oracle P6 Schedule Options (General tab) — lag calendar options, progressed-activity modes, total float options: https://docs.oracle.com/cd/F51303_01/client_help/en_US/general_tab_-_schedule_options_dialog_box.htm
- Oracle P6 EPPM ScheduleOptions fields — RelationshipLagCalendar values; successor calendar used if none selected: https://docs.oracle.com/cd/G48897_01/English/Integration_Documentation/p6_eppm_web_services_reference/42402.htm
- Oracle P6 help, "Choose a calendar for relationship lag" (lag converted to hours on predecessor calendar): https://docs.oracle.com/cd/G48902_01/client_help/en_US/choose_a_calendar_for_relationship_lag.htm
- Microsoft MSPDI reference — LinkLag (tenths of a minute, requires LagFormat): https://learn.microsoft.com/en-us/previous-versions/office/developer/office-2007/bb968558(v=office.12) ; PredecessorLink: https://learn.microsoft.com/en-us/previous-versions/office/developer/office-2007/bb968712(v=office.12)
- Elecosoft Powerproject help, lead/lag exchange with other programs (MS Project uses successor calendar; P6 global option): https://help.elecosoft.com/powerproject/english/help/Content/HTML_Topics/Conceptual/Bar_chart_editing/Links_lead_lag/Exchange_other_programs.htm
- AACE RP 88R-15 contents: https://web.aacei.org/docs/default-source/toc/toc_88r-15.pdf ; RP 52R-06 contents: https://web.aacei.org/docs/default-source/toc/toc_52r-06.pdf ; RP 57R-09 contents: https://web.aacei.org/docs/default-source/toc/toc_57r-09.pdf
- UFGS 01 33 00 Submittal Procedures (Aug 2018, Chg 4 02/21) ¶1.11: https://www.wbdg.org/FFC/DOD/UFGS/UFGS%2001%2033%2000.pdf
- IPS, Commissioning data centers (L1–L5 levels): https://www.ipsdb.com/happenings/insights/commissioning-data-centers
- Adoptium FAQ (Temurin licence): https://adoptium.net/docs/faq/
- PyPI JSON metadata for JPype1, networkx, numpy, scipy, rapidfuzz, hypothesis, xerparser, PyP6XER, criticalpath (versions, licences, release dates; 26 Nov 2026): https://pypi.org/project/JPype1/ · https://pypi.org/project/xerparser/ · https://pypi.org/project/PyP6XER/ · https://pypi.org/project/criticalpath/
- Virginia Tech Primavera P6 Schedules dataset (142 networks, no licence stated): https://data.lib.vt.edu/articles/dataset/Primavera_P6_Schedules/14099552
- OR&S Ghent project data page (DSLIB, RCPSP libraries; "All rights reserved"): https://www.projectmanagement.ugent.be/research/data
- GAO-16-89G product page: https://www.gao.gov/products/gao-16-89g

Literature (Consensus notes, abstract level; links as recorded in `research/consensus/`):
- C21 — Visser 2016 (PICMET): https://consensus.app/papers/details/w:59741776-bfe1-4b65-80e6-e128883539bc/?utm_source=claude_desktop ; Hajdu & Bokor 2016 (Automation in Construction): https://consensus.app/papers/details/w:318d0d97-7fb6-4935-a50a-7a562dea448f/?utm_source=claude_desktop ; Sadeghi et al. 2024 (JCEM): https://consensus.app/papers/details/w:b88a6126-8cff-4e64-823a-c8d2b5dc26fa/?utm_source=claude_desktop ; Erdağı et al. 2023: https://consensus.app/papers/details/w:7a2d0e24-49cc-4abe-a787-a42dc95583b9/?utm_source=claude_desktop
- C24 — Alves et al. 2016: https://consensus.app/papers/details/w:584f6157-ed8c-423e-90ce-0409c790f877/?utm_source=claude_desktop (PDF via G5: https://scholarworks.aub.edu.lb/server/api/core/bitstreams/f7ff8f2e-5517-4542-a22e-df42dc56aabb/content) ; Pestana & Alves 2012: https://consensus.app/papers/details/w:d4a57822-523d-4467-ae48-6919c5902d78/?utm_source=claude_desktop ; Pestana et al. 2013: https://consensus.app/papers/details/w:9d320eb4-f177-46db-bc0f-bb2f37a63f48/?utm_source=claude_desktop
- C18 — Zhang et al. 2026 (fixed workflows vs reflective agents): https://consensus.app/papers/details/w:9bea87ad-e078-4493-ad7c-174483fd1b76/?utm_source=claude_desktop ; Kulkarni et al. 2026: https://consensus.app/papers/details/w:74a1085c-cd56-47dd-b9e3-3c4205edb2dc/?utm_source=claude_desktop
- C19 — Qazi et al. 2026 (smaller models more confident, less accurate): https://consensus.app/papers/details/w:63fda7cb-88dc-4088-b5a0-2fde64b2a8a9/?utm_source=claude_desktop ; Naik et al. 2026 (self-consistency): https://consensus.app/papers/details/w:2857a63a-a4f9-4fa7-88b6-30419c642b0a/?utm_source=claude_desktop
- C09 (delay literature, abstract level): Sanni-Anibire et al. 2020; Gomarn et al. 2018; Figueroa-Baltazar et al. 2026 (links in research/consensus/C09).

From team research (opened by stream authors; see G6/G5): GAO Schedule Assessment Guide concepts and DCMA appendix: https://gaoinnovations.gov/schedule-guide/concepts.html ; https://gaoinnovations.gov/schedule-guide/dod-defense-contract-management-agency.html · Deltek Acumen DCMA metric descriptions: https://help.deltek.com/Product/Acumen/8.11/GA/DCMA%2014%20Point%20Assessment%20Metric%20Descriptions.html · networkx: https://pypi.org/project/networkx/ · Oracle P6 XER import/export data map (not opened; superseded here by MPXJ field inspection): https://docs.oracle.com/cd/F74771_01/English/Mapping_and_Schema/xer_import_export_data_map_project/xer_import_export_data_map_project.pdf

Teammate and team documents: Yash design (20 Nov) Agent 2 + global rules; Arya design (lead-time milestones, A2-C5); Sohan design (reviewer cross-checks); DOC1 v1.1; DOC2-overall v1.2 (§2.4, §2.5, §2.13, §2.14); counterpart DOC2s (lead_time, compliance, bid_leveling, prequal, product_discovery, vendor_discovery, reviewer) §S.2/§S.7; research/00_SYNTHESIS.md §4.3, §4.4, §6.
