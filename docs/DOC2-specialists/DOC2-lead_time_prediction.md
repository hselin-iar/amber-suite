# DOC 2 — Lead-Time Prediction (`lead_time`) — Specialist Architecture

Project: Amber Specialist Suite · Specialist id: `lead_time_prediction` · Tool prefix: `lead_time.` · Folder: `specialists/lead_time/` · MCP server: `amber-lead-time` · Tier T1 (deepest)
Version 1.1.1 · 27 Nov 2026 · conforms to DOC2-overall v1.3 (incl. §2.13 CR decisions, §2.14 console, §2.15 shared types and locked choices) and DOC1 v1.1 (F7). Domain owner: Arya (her rule IDs A2-H*, A2-C* are kept). New rules use the prefix LT-; handoff reason codes LT-HO-n.
Labels: **[Sourced]** practice or figure from a cited, opened source · **[Proposed]** design choice · **[Config]** deployment-set value (with a sourced default, or "no public default — tune on dev") · **[Open]** undecided. **[VERIFY]** marks anything not confirmable from public sources (reason and fallback stated). All cloud models are bring-your-own-key through the provider-agnostic gateway (role aliases `small`, `mid`, `strong`, `reviewer`, `vlm`); nothing here depends on a provider-specific feature.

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

**Question it answers.** "Between these two named events, how long will delivery of this item realistically take, what drives that, and how sure are we?" The output is a **prediction**. A supplier quote is **evidence**. Neither is a commitment (Arya).

| Owns | Never does |
|---|---|
| Fixing the milestone pair (start event, end event, calendar) of every estimate (A2-H1) | Promise a delivery date or write one into a contract, PO or schedule (A2-H5) |
| Classifying the item into a reference class (type, size band, standard/custom, origin, testing) | Contact, chase, negotiate or replace a supplier quote |
| Collecting, fetching and verifying dated evidence rows; ranking and dating them | Compute project delay, float use or finish impact (schedule_risk owns this) |
| Normalising every figure to the requested clock (clock-start / clock-end conversion) | Average conflicting quotes into one number (A2-C1) |
| Computing P10/P50/P80 in code from rank-weighted evidence (linear pool **and** quantile average, chosen on dev, LT-15); quote override and sanity check | Fill any figure from model memory (A2-H2; Yash SR-6) |
| Explicit driver lines and a stage breakdown | Invent an effect size for a market event (A2-C6) |
| Evidence confidence (rubric) and a **separate** interval-calibration flag | Merge evidence confidence and interval calibration into one score |
| Precise human requests when evidence is thin (quote request, expert elicitation) | Decide whether to expedite, re-source or substitute |

**Who signs.** The **procurement lead** owns quote requests, milestone definitions and expert estimates. The **schedule owner** consumes the estimate and decides what it means for the schedule. The **model owner** (Nilesh in this project) owns calibration status. No output means "approved", "guaranteed" or "committed": the field `commitment_status` is fixed to `prediction_not_commitment`.

---

## §S.2 — Tool Surface

Three workflow-level tools (locked in DOC2-overall §2.13), plus the shared tools from DOC2-overall §2.7 (`get_result`, `check_freshness`, `list_dependents`, `get_job`). The MCP server is `amber-lead-time`. HTTP: `POST /v1/lead_time/{tool}`. Envelope `specialist.id` = `lead_time_prediction`.

| Tool | When to use | When not to use | Output |
|---|---|---|---|
| `lead_time.estimate_lead_time` | Need a delivery range for one or more items (with or without a quote) | Need a schedule impact: call schedule_risk | Envelope with one `lead_time_estimate` finding per item, plus flags and open items |
| `lead_time.check_quote` | A supplier/bidder quote exists and the caller wants it normalised and sanity-checked against the reference class only | No quote exists | Envelope with `quote_check` findings (normalised quote, flags); no full estimate |
| `lead_time.refresh_evidence` | Rebuild or re-verify the evidence rows for a reference class (ONLINE: fetch registry sources; OFFLINE: re-read the snapshot) | Per-item estimation | Envelope with `evidence_row_set` finding: rows kept, rows dropped and why |

### Task input — `estimate_lead_time` (strict; units in field names)

| Field | Type | Notes |
|---|---|---|
| `items[]` | array (1–20) | One subject per item |
| `items[].item_id` | string | Minted by Amber |
| `items[].product_id` | string? | From product_discovery; maker + model + variant (+ datasheet revision) |
| `items[].equipment_class` | coarse enum `equipment_class` (§2.15 A)? | What every seam carries. Required unless `product_id` is given (then read from the Product record, J1) |
| `items[].equipment_subclass` | enum `EquipmentSubclass` (§S.6)? | Optional; when absent, J1 derives it from class, rating, voltage and text; it must map to the given coarse class (table in §S.6). Unresolvable for a size-banded class → A2-H3 |
| `items[].rating` | {value: number, unit: `kVA\|MVA\|kW\|MW\|ton_refrigeration\|A`}? | Drives size band; required for size-banded classes (A2-H3) |
| `items[].voltage_kv` | number? | Required for switchgear and transformers |
| `items[].quantity` | integer ≥1 | |
| `items[].construction` | enum `standard\|custom\|unknown` | Default `unknown` (treated as standard + driver note) |
| `items[].origin` | enum `domestic\|import\|unknown` + `origin_region` string? | `import` adds SHIPPING + CUSTOMS stages |
| `items[].testing` | enum `none\|factory_standard\|witness_fat\|unknown` | `witness_fat` adds a stage (LT default §S.4) |
| `items[].spec_section` | string? | CSI, e.g. "26 32 13" or "263213" (normalised to six digits) |
| `items[].quote_refs[]` | {document_id \| finding_id} | Quotes from bid_leveling findings (C-DEL fields) or attached documents; read by ID only |
| `items[].bid_delivery_claim` | {delivery_weeks_low, delivery_weeks_high, delivery_clock_start: `ARO\|after_approved_drawings\|after_release\|unspecified`, evidence_id, company_id?}? | Exactly bid_leveling's C-DEL fields; mapped to a QuoteRecord through the clock map (§S.6). Never a price |
| `items[].maker_evidence_refs[]` | evidence_id[]? | Maker-stated delivery text from product_discovery (PD-HO-2); tier T2, never fact |
| `milestones` | {start_event: `MilestoneEvent`, end_event: `MilestoneEvent`, calendar: `CALENDAR_DAYS\|WORKING_DAYS`, calendar_id?}? | Missing → A2-H1 pause, unless `accept_default_milestones: true` |
| `accept_default_milestones` | bool, default false | true → PO_PLACED → DELIVERED_TO_SITE, CALENDAR_DAYS; recorded in `assumptions[]` |
| `start_date_assumed` | date? | Dates shown are conditional: "if started on this date" |
| `needed_by_date` | date? | Enables A2-C5 flag |
| `ship_to_region` | `Region` {postal_code?, iso_3166_2?, country} (§2.15 A) | At least one of postal_code / iso_3166_2; free text rejected (SCHEMA_INVALID). Never a site address or project name (egress). Same name as `Item.ship_to_region` |
| `approval_lag_days` | {p50, p80, source_finding_id?}? | From compliance/schedule_risk findings; else Config default (§S.4 method step 7) |

`check_quote` takes `item` (as above, including `bid_delivery_claim` when the caller is bid_leveling) + `quote_ref` {document_id | finding_id} + `milestones` (+ `accept_default_milestones`). bid_leveling maps its `delivery_clock_start` onto `MilestoneEvent` with the agreed table (ARO → PO_PLACED, after_approved_drawings → SUBMITTAL_APPROVED, after_release → RELEASED_TO_PRODUCTION, unspecified → UNKNOWN) and may pass either form; our code applies the same §S.6 table, so both agree. `refresh_evidence` takes `class_key` (§S.6) + `force_refetch: bool` (ONLINE only; ignored and logged in OFFLINE_SNAPSHOT).

**Seam rules (confirmed with product_discovery and bid_leveling).** (1) `quote_refs[].finding_id` may point at a product_discovery `delivery_claim_flag` finding; the code reads the finding type and reclassifies it as T2 maker evidence (same as `maker_evidence_refs[]`), never as a T1 quote, so it cannot trigger QUOTE_OVERRIDE. (2) `milestones` is optional in the schema: omitting it is **not** `SCHEMA_INVALID`; it triggers A2-H1 (`needs_human`, open item `MILESTONE_PAIR_NEEDED`) unless `accept_default_milestones: true`. A *malformed* `milestones` object (unknown enum value) is `SCHEMA_INVALID`.

**Units rule.** Canonical durations are integer **days** in the calendar named by `milestones.calendar`; weeks are derived (days / 7, one decimal) for display and for the cross-agent fields `lead_time_p50_weeks` / `lead_time_p80_weeks` that schedule_risk and the reviewer consistency registry read.

### Output finding types (enum `LeadTimeFindingType`)

| type | Severity default | Meaning |
|---|---|---|
| `lead_time_estimate` | info / review | The estimate for one item and one milestone pair |
| `quote_check` | info / review | Normalised quote with completeness and sanity results |
| `quote_optimistic` | review | Normalised quote below class P10 (LT-04) |
| `quote_conflict` | review | Quotes for the same item differ ≥ ratio after normalisation; scenarios, no average (A2-C1) |
| `quote_stale` | review | Quote older than D days or past validity (A2-C3) |
| `evidence_conflict` | review | In-window R1–R3 sources disagree (non-overlapping ranges); both shown (LT-08) |
| `needby_exceedance` | review | Normalised P80 (or P50) later than `needed_by_date` (A2-C5); routed to schedule_risk |
| `market_event_driver` | info | Unquantified driver from a dated event source (A2-C6) |
| `evidence_row_set` | info | Output of `refresh_evidence` |
| `content_quarantined` | blocking | Instruction-like text in a quote or page (A2-H7) |

### Specialist value fields (in `findings[].values[]` of `lead_time_estimate`)

| Field | Type / unit | Notes |
|---|---|---|
| `p10_days`, `p50_days`, `p80_days` | int, days per `milestones.calendar` | P90 is computed internally (interval score, LT-05) but not released |
| `milestone_pair` | {start_event, end_event, calendar} | The pair the days are measured on |
| `lead_time_p50_weeks`, `lead_time_p80_weeks` | number, weeks | Derived display aliases (days / 7, one decimal); names match the reviewer v1.0 consistency registry |
| `clock_start_event`, `clock_end_event` | `MilestoneEvent` | Flat copies of `milestone_pair`; read by schedule_risk and reviewer |

**Canonical keys.** `p50_days`, `p80_days` and `milestone_pair` are the canonical cross-agent keys (the reviewer's consistency checks and schedule_risk rely on them). Every other duration field is derived from them in code and can never disagree with them; a comparison across agents is valid only when `milestone_pair` is equal.
| `calendar` | `CALENDAR_DAYS\|WORKING_DAYS` (+ `calendar_id`) | |
| `baseline_b0_days` | int | B0 (quote) or B0c (class median); always shown |
| `method` | `QUOTE_OVERRIDE \| REFERENCE_POOL \| EXPERT_POOL \| QUOTE_ONLY \| B1_QUOTE_RATIO \| MODEL_M \| B0_FALLBACK` | How P50 was obtained |
| `pool_method` | `linear_pool \| quantile_average` | LT-15; both values kept in `pool_candidates` |
| `pool_candidates` | {linear_pool: {p10,p50,p80}, quantile_average: {p10,p50,p80}} | Shown in the console panel |
| `class_key` | string | §S.6 (built from the subclass) |
| `equipment_class`, `equipment_subclass` | coarse enum; `EquipmentSubclass` | Coarse class on every seam; subclass for display and pooling |
| `as_of` | date | Newest `as_of_end` among evidence used |
| `evidence_count_used`, `evidence_count_excluded` | int | After dedupe (LT-11) and window (LT-02) |
| `stages[]` | §S.6 Stage | Sum = `p50_days` ± 1 d |
| `drivers[]` | §S.6 DriverLine | |
| `date_p50_if_start`, `date_p80_if_start` | date | Only when `start_date_assumed` is set and A2-H4 does not apply |
| `commitment_status` | const `prediction_not_commitment` | A2-H5 |
| `evidence_confidence` | {band, rubric_inputs{…}} | §S.4 rubric |

`confidence.interval` (DOC2-overall §2.13, CR lead_time-02 accepted): `{p10, p50, p80, unit: "days", level: 0.70, method, calibrated: bool, calibration_reason, n_comparable, coverage_last_checked}`. `level` = nominal probability between `p10` and `p80` (0.80 − 0.10 = 0.70), required whenever `interval` is present (§2.15 A, CR-lead_time-04 accepted); `p80` is the one-sided 0.80 quantile. Every finding also carries `subject_key` = hash(type + item_id + milestone_pair), excluding evidence IDs (§2.15 A). `method` ∈ `linear_pool | quantile_average | quote_override_class_spread | quote_only_slip | expert_two_piece | cqr | aci`. `confidence.band` holds evidence confidence; the interval's calibration lives only in `interval.calibrated` (never merged).

**Evidence entries** (`evidence[]`, §2.5) use the locked registries: `side` ∈ {quote, web, human, computed, baseline}; `tier` ∈ {document_text, document_table, document_ocr, document_vlm, manufacturer_web, distributor_web, human, computed, system_config} (mapping in §S.6).

### Example (SYNTHETIC — all names, numbers and documents invented)

Request (Amber → `lead_time.estimate_lead_time`):

```json
{"schema_version":"1.1.0","request_id":"SYN-REQ-LT-0007","correlation_id":"SYN-CHAIN-0001",
 "caller":"amber","project_id":"SYN-PRJ-0001","package_id":"SYN-DC1-GEN","item_ids":["SYN-ITM-0001"],
 "mode":"OFFLINE_SNAPSHOT","snapshot_id":"SYN-SNAP-0004",
 "task":{"items":[{"item_id":"SYN-ITM-0001","product_id":"SYN-PRD-GEN-2000",
   "equipment_class":"generator_diesel","equipment_subclass":"generator_diesel","rating":{"value":2000,"unit":"kW"},
   "quantity":4,"construction":"standard","origin":"domestic","testing":"witness_fat",
   "spec_section":"263213","quote_refs":[{"finding_id":"SYN-F-BL-0042"}],
   "bid_delivery_claim":{"delivery_weeks_low":60,"delivery_weeks_high":60,
     "delivery_clock_start":"after_approved_drawings","evidence_id":"SYN-EV-Q1","company_id":"SYN-CO-0002"}}],
  "milestones":{"start_event":"PO_PLACED","end_event":"DELIVERED_TO_SITE","calendar":"CALENDAR_DAYS"},
  "start_date_assumed":"2026-12-07","needed_by_date":"2028-01-15","ship_to_region":{"iso_3166_2":"US-GA","country":"US"}},
 "options":{"response_format":"concise"}}
```

Response (envelope, abridged):

```json
{"schema_version":"1.1.0","request_id":"SYN-REQ-LT-0007","result_id":"SYN-RES-LT-0007",
 "specialist":{"id":"lead_time_prediction","version":"1.1.0"},
 "model_runtime":{"location":"CLOUD","provider":"SYN-provider","model":"SYN-mid","version":"pinned"},
 "status":"complete","as_of":"2026-11-08","valid_until":"2026-12-08",
 "summary":"Bidder quote of 60 weeks from approved drawings to ship normalises to about 65 weeks PO to site (P50); P80 about 74 weeks. The quote sits inside the class range. P80 date falls after need-by, so schedule risk is asked to assess it.",
 "findings":[
  {"finding_id":"SYN-F-LT-0001","subject_key":"SYN-SK-LT-ITM0001-PAIR1","type":"lead_time_estimate","severity":"review",
   "statement":"Prediction, not a commitment: PO to delivered-to-site P50 456 d, P80 519 d (calendar days).",
   "values":[{"field":"p10_days","value":420,"unit":"d"},{"field":"p50_days","value":456,"unit":"d"},
     {"field":"p80_days","value":519,"unit":"d"},{"field":"lead_time_p50_weeks","value":65.1,"unit":"wk"},
     {"field":"lead_time_p80_weeks","value":74.1,"unit":"wk"},
     {"field":"clock_start_event","value":"PO_PLACED"},{"field":"clock_end_event","value":"DELIVERED_TO_SITE"},
     {"field":"milestone_pair","value":{"start_event":"PO_PLACED","end_event":"DELIVERED_TO_SITE","calendar":"CALENDAR_DAYS"}},
     {"field":"method","value":"QUOTE_OVERRIDE"},{"field":"pool_method","value":"linear_pool"},
     {"field":"baseline_b0_days","value":456,"unit":"d"},
     {"field":"commitment_status","value":"prediction_not_commitment"},
     {"field":"date_p50_if_start","value":"2028-03-07"},{"field":"date_p80_if_start","value":"2028-05-09"},
     {"field":"stages","value":[
       {"stage":"APPROVAL","p50_days":22,"source":"config:approval_lag_default_days"},
       {"stage":"FABRICATION","p50_days":420,"source":"SYN-EV-Q1"},
       {"stage":"WITNESS_FAT","p50_days":7,"source":"config:witness_fat_stage_days"},
       {"stage":"SHIPPING","p50_days":7,"source":"config:domestic_freight_days"}]},
     {"field":"drivers","value":[
       {"driver_id":"DRV-FAT","kind":"witness_fat","effect":"+7 d stage","reason":"testing = witness_fat in task","config_key":"witness_fat_stage_days"},
       {"driver_id":"DRV-CLK","kind":"clock_assumed","effect":"+22 d APPROVAL stage","reason":"quote clock starts at approved drawings; request starts at PO","evidence_ids":["SYN-EV-Q1"]},
       {"driver_id":"DRV-QTY","kind":"quantity_above_basis","effect":"unquantified","reason":"4 units; class rows do not state quantity","evidence_ids":["SYN-EV-R3"]}]}],
   "confidence":{"band":"medium","kind":"judgment","calibration":"uncalibrated",
     "method":"LT rubric v1: complete quote; 1 agreeing in-window R1-R3 row (2 needed for high)",
     "interval":{"p10":420,"p50":456,"p80":519,"unit":"days","level":0.7,
       "method":"quote_override_class_spread","calibrated":false,
       "calibration_reason":"0 comparable resolved orders; minimum 30 (A2-C2)","n_comparable":0,
       "coverage_last_checked":null}},
   "evidence_ids":["SYN-EV-Q1","SYN-EV-R3","SYN-EV-R7"]},
  {"finding_id":"SYN-F-LT-0002","subject_key":"SYN-SK-LT-ITM0001-NEEDBY","type":"needby_exceedance","severity":"review",
   "statement":"If the PO is placed 2026-12-07, the P80 date 2028-05-09 and the P50 date 2028-03-07 are after need-by 2028-01-15. No schedule claim is made here.",
   "values":[{"field":"needed_by_date","value":"2028-01-15"},{"field":"date_p80_if_start","value":"2028-05-09"}],
   "evidence_ids":["SYN-EV-Q1"]}],
 "evidence":[
  {"evidence_id":"SYN-EV-Q1","side":"quote","tier":"document_text","document_id":"SYN-DOC-BID-B",
   "document_version_hash":"sha256:syn01","locator":{"page":4,"bbox":[72,410,520,436]},
   "quote":"Delivery: 60 weeks after approved drawings, FCA factory","claim_supported":"lead_time_value","verified":true},
  {"evidence_id":"SYN-EV-R3","side":"web","tier":"document_text","url":"syn://snapshot/SYN-SNAP-0004/page-17",
   "retrieved_at":"2026-11-08T10:00:00Z","content_hash":"sha256:syn17","fetch_receipt_id":"SYN-FR-0017","document_id":"WEB-syn17",
   "quote":"1.5-3 MW diesel sets: 50-78 weeks from order","claim_supported":"class_range","verified":true}],
 "open_items":[{"reason_code":"DOCUMENT_MISSING","needed":"written factory slot date",
   "from":"procurement lead",
   "question":"Ask SYN-Bidder-B for a written factory slot date for 4 units and confirm that the 60 weeks run from approved drawings to shipment.",
   "answer_schema":{"slot_date":"date","clock_start_event":"string","clock_end_event":"string"},
   "blocking":false,"finding_ids":["SYN-F-LT-0001"]}],
 "handoff_requests":[{"target_specialist":"schedule_delivery_risk","tool":"schedule_risk.assess_delivery_risk",
   "task":{"items":[{"item_id":"SYN-ITM-0001","lead_time_result_id":"SYN-RES-LT-0007"}]},
   "reason_code":"LT-HO-1","mode":"same_run","finding_ids":["SYN-F-LT-0001","SYN-F-LT-0002"]}],
 "assumptions":[{"statement":"Quote end event read as SHIPPED (FCA factory); delivery to site adds the domestic freight stage","impact":"+7 d","editable_by_human":true,"finding_ids":["SYN-F-LT-0001"]}],
 "checks_run":[{"check_id":"A2-H6","result":"pass"},{"check_id":"LT-04","result":"pass"},{"check_id":"A2-C5","result":"fail","message":"P80 after need-by"}],
 "review":{"status":"REQUIRED","reviewer_role":"schedule owner","reason_codes":["A2-C2","A2-C5"]},
 "run":{"mode":"agentic","rule_pack_version":"lt-1.1.0","budget_used":{"tool_calls":7,"model_calls":3}}}
```

The status is `complete`: every requested item has an estimate and the open item is not blocking. `review.status = REQUIRED` carries the human gate. The class P10 for this synthetic snapshot is 406 d (58 weeks), so LT-04 does not fire. Real-world note: this request's `valid_until` is the quote's validity date (Arya); if no validity is stated, A2-H6 applies.

---

## §S.3 — Agentic Core

The model reads and interprets; code computes every number. Lead time is the specialist where the core does the least arithmetic and the most **reading and classifying** of heterogeneous sources (quotes, datasheets, web pages).

### Judgment decisions the model makes

| # | Decision | Constraint from the shell |
|---|---|---|
| J1 | Derive `EquipmentSubclass` and size band from the coarse `equipment_class` the seam carries plus rating, voltage and text (e.g. coarse `other` + "2 MVA pad-mount" → `padmount_transformer`) | Proposes with a quote; code checks that the subclass maps to the given coarse class (§S.6 table) and validates the band; unresolvable → needs_human (A2-H3) |
| J2 | Read a quote: lead-time figure, unit (weeks/days/months, working vs calendar), clock-start wording ("ARO", "after approval of drawings", "from PO", "release to manufacturing"), end wording and Incoterm ("FCA factory", "FOB shipping point", "delivered", "to site IST acceptance"), validity date, quantity, terms, deposit and release conditions | Every field cites a verified locator; the phrase → event mapping is a code table (§S.6), the model only quotes the phrase; missing fields → A2-H6 |
| J3 | Read a fetched evidence page: which figure applies to which class and size band, its as-of period, its original source (attribution chain), clock wording | Code keeps the row only if the figure string is on the fetched page (LT-01) |
| J4 | Decide whether two rows are the same original source repeated (repost dedupe) | Code collapses rows sharing `original_source_key`; model proposes the key with a quote naming the source |
| J5 | Decide whether a page reports a market event (factory fire, tariff, strike) without an effect size | Becomes `market_event_driver`, never a number (A2-C6) |
| J6 | Decide whether a later quote supersedes an earlier one (revision vs a different option) | Superseded quote kept in history; conflict → A2-C1 |
| J7 | Decide which upstream findings to read (bid quotes, compliance approval-lag, product variant) | Read by ID from the findings store only |
| J8 | Word the human request (whom to ask, for what, in what form) | Neutral wording; CG-2 linter; flat `answer_schema` |
| J9 | Decide that evidence is insufficient (stop searching) | Code enforces the floor anyway (A2-H2, LT-09) |
| J10 | Decide whether two figures on one page describe the same class (internal inconsistency, e.g. 24–40 vs 24–42 wk) or different classes | Code takes the wider span and flags `internal_inconsistency`; the model only pairs them with quotes |
| J11 | Decide which handoffs to request (product_discovery on A2-H3; schedule_risk on every chained estimate; vendor_discovery when asked) | Coordinator enforces §2.4 matrix and the no-cycle rule |

What the model never decides: the pool method (LT-15, chosen on dev), any number, the confidence band, the calibration flag, the status.

### Tools

Shared (DOC2-overall §2.3): `read_page(document_id, page_no)`, `get_table(table_id)`, `search_doc(document_id, query)`, `ocr_page`, `vlm_page`, `get_finding(finding_id)`, `convert_units(value, from, to)`, `calc(expr_id, args)`.

Specialist tools (all read-only; code functions the model can only call):

| Tool | Signature | Notes |
|---|---|---|
| `lt_classify` | `(equipment_class, rating, voltage_kv, construction, origin, testing) → ClassKey \| error` | Deterministic size-band lookup (Config table) |
| `lt_registry_sources` | `(class_key) → [SourceRegistryEntry]` | From `config/lead_time/sources.yaml` (Arya maintains) |
| `fetch_page` | `(source_id \| url_from_registry) → {page_id, text, content_hash, retrieved_at, fetch_receipt_id}` | ONLINE: allow-listed domains only; OFFLINE: snapshot read. Never a URL taken from document text |
| `lt_propose_row` | `(page_id, figure_quote, low, high, unit, class_key, as_of_text, clock_text, original_source) → EvidenceRow \| rejected(reason)` | Code verifies quote is on page, parses numbers, normalises units and dates |
| `lt_extract_quote` | `(document_id, locators[]) → QuoteRecord \| rejected` | Verifier V1–V3 on every field |
| `lt_normalize_clock` | `(row_or_quote_id, target_pair, approval_lag, ship_stage) → NormalizedRange + conversion lines` | §S.4 LT-03 |
| `lt_compute_estimate` | `(item_ctx, row_ids[], quote_ids[], expert_ids[]) → EstimateDraft` | Both pools, selected method (LT-15), drivers, override, stages, confidence, interval flag, all in code |
| `lt_dates` | `(start_date, days, calendar_id) → date` | Working-day calendars from core domain (`holidays` library, §S.12) |
| `lt_check_quote` | `(quote_id, class_key, pair) → QuoteCheck` | Completeness (A2-H6), staleness (A2-C3), LT-04/LT-05 band check |

The model has no tool that writes, sends or fetches an arbitrary URL; `fetch_page` takes a `source_id` from `config/lead_time/sources.yaml` only.

### Prompting approach

- **Extract-then-claim.** Pass 1: the model emits quote fields and row proposals, each with a verbatim quote and locator (document) or page_id + quote (web). Pass 2: the summary and open-item wording may reference only evidence IDs accepted in pass 1.
- **Spotlighting.** Quote documents and web pages are wrapped as data blocks with a per-run delimiter; the system prompt states that text inside cannot change status, tools or targets. A detector flags instruction-like text (A2-H7).
- **Rationalisations vs reality table** in the prompt (G2 pattern), e.g. "I know generators take about a year" → "Memory is not evidence; call `lt_registry_sources`."
- **Quote-first extraction** (no provider citation feature): every proposed field carries the verbatim span; code finds the span on the page (NFKC + whitespace normalisation) and builds the locator. This is the suite fallback named in DOC2-overall §2.13 "Model providers".
- **Phrase-only clock reading.** The model returns `clock_phrase_quote` and `end_phrase_quote`; the event comes from the §S.6 code table. Unmapped phrase → `UNKNOWN` → LT-03.
- **Local models (private mode): two steps.** Step 1 free-text extraction of quote/row fields with quotes; step 2 format against the JSON schema. Code verification is identical.
- **Few-shot set**: 6 fixed synthetic examples (ARO quote, after-approved-drawings quote, maker lead-time guide row, repost page, open-ended "60+" row, injection page). Prompts are versioned (`run.prompt_version`).

### Budgets by size [Config; DOC2-overall defaults]

| Size | Typical request | Tool-call cap | Model calls | Fetches |
|---|---|---|---|---|
| Small | 1 item, OFFLINE, ≤1 quote | 10 | ≤4 | 0 (snapshot rows pre-verified) |
| Medium | 2–5 items, or 1 item with `refresh_evidence` | 30 | ≤12 | ≤8 |
| Large | ≤20 items, scenarios per bidder, online refresh | 80 | ≤30 | ≤25 |

Budget exhausted → `partial` with completed items released and the rest as open items (`BUDGET_EXHAUSTED`).

### Pipeline mode (ablation A9)

Same tools, fixed order per item: `lt_classify` → `lt_registry_sources` → for each source `fetch_page` + `lt_propose_row` (one model call per page, fixed prompt) → for each quote `lt_extract_quote` → `lt_normalize_clock` on all → `lt_compute_estimate` → wording template for open items. No dedupe proposals (J4, only exact `original_source_key` match collapses), no supersession judgment (J6: every quote current), no inconsistency pairing (J10), no adaptive re-read after a verifier rejection (the row is just dropped).

**A9 design** (C18: tool-using, self-correcting extraction beats single-pass pipelines on heterogeneous documents, and adaptive retry + routing recovers most of the gain at ~1.15× cost — Kulkarni et al. 2026; process metrics per Zhang et al. 2026):

| Measure | Formula |
|---|---|
| Outcome | MAE of P50 (weeks), P80 under-prediction rate on long-lead cases, double-count rate (cases where ≥2 rows with one original source entered the pool), clock-normalisation accuracy |
| Process | verifier rejections per run, repairs attempted / succeeded, rows proposed / accepted, tool calls, re-reads after rejection |
| Cost | tokens in/out and `run.cost_estimate` per case; latency p50/p95 |
| Decision | Agentic stays default if it beats pipeline on under-prediction or double-count rate with case-clustered bootstrap 95% CI excluding 0 and costs ≤ 2× pipeline; otherwise pipeline becomes default (DOC1 §1.5 fallback) |

Run on dev + OOD (A9 on sealed only once, after pre-registration).

---

## §S.4 — Deterministic Shell

### Invariants (in addition to DOC2-overall §2.3)

1. Every number in a `lead_time_estimate` traces to an EvidenceRow, a QuoteRecord, an ExpertEstimate, or a named Config key. A value with no trace is dropped and the item abstains (LT-10).
2. P10/P50/P80, stage sums, conversions and dates are computed by `lt_compute_estimate` and `lt_dates` only.
3. Evidence confidence and interval calibration are computed by separate functions and stored in separate fields.
4. `commitment_status` is a constant; no input can change it (A2-H5).
5. Rows from the same original source count once (LT-11).
6. The pool method is a frozen Config value chosen on dev (LT-15); it cannot change per request.
7. No output enum or wording can mean guaranteed, committed, approved or qualified (approval-free vocabulary, §2.5); the CG-2 linter runs on `summary`, `statement` and open-item questions.

### Rule pack

Action vocabulary: **pause** (needs_human), **restrict** (release with a lowered label), **abstain**, **block**, **flag** (finding, continue). Open-item and handoff reason codes come from the locked registries (§2.13); the rule ID goes into `checks_run[]` and `review.reason_codes`.

| ID | Trigger | Action | Human role | Resume condition | Type |
|---|---|---|---|---|---|
| A2-H1 | Start or end milestone missing, or calendar vs working days unclear, and `accept_default_milestones` ≠ true | pause; open item `MILESTONE_PAIR_NEEDED` asks for pair + calendar; decision kind `milestone_pair` | Procurement lead | Pair and calendar recorded | Hard gate |
| A2-H2 | No verified evidence among quote (T1), maker estimate (T2), history (T3), reference rows (T4A) or expert estimate (X) | abstain `INSUFFICIENT_EVIDENCE`; open item `EVIDENCE_INSUFFICIENT` (quote request) + `EXPERT_ESTIMATE_NEEDED`; nothing from memory | Procurement lead | Any qualifying evidence supplied | Hard gate |
| A2-H3 | Item identity unresolved (no subclass derivable — e.g. coarse `other` with no descriptive text —, subclass inconsistent with the coarse class, variant unknown, or rating missing for a size-banded subclass) | pause; open item `HUMAN_LOOKUP_REQUIRED` (identity); handoff LT-HO-3 to product_discovery if product_id missing | Procurement lead | Variant/rating resolved | Hard gate |
| A2-H4 | Only T2 and/or T4A evidence — no quote, no history, no expert | restrict: label `prior, uncalibrated`; **no date conversion** (`date_*_if_start` withheld, Arya) | Schedule owner | Quote, history or expert added | Hard gate |
| A2-H5 | Any attempt to set the output as a supplier promise or contract date | block `POLICY_BLOCKED`; field cannot change | Schedule owner | Not applicable | Hard gate |
| A2-H6 | Quote lacks validity date, quantity, terms or clock-start wording | restrict: treat quote as T2 (prior); list missing fields; open item `DOCUMENT_MISSING` | Procurement lead | Quote details supplied | Hard gate |
| A2-H7 | Quote or fetched page contains instruction-like or hidden text | block for that source: quarantine, `INJECTION_SUSPECTED`, `content_quarantined` finding; other sources continue | Security owner | Owner clears or removes source | Hard gate |
| A2-H8 | OFFLINE_SNAPSHOT and no snapshot rows/quote for the class | abstain `INSUFFICIENT_EVIDENCE` (+ `OFFLINE_NO_SNAPSHOT` if no snapshot_id); no web, no cloud | Deployment owner | Snapshot refreshed | Hard gate |
| A2-C1 | ≥2 quotes for the same item; max/min ≥ 1.5 after normalisation [Config 1.5, Arya example; no public default] | pause; each quote a scenario, no average; open item `VALUE_CONFLICT`; decision kind `quote_scenario_choice` | Procurement lead | Human picks quote or accepts scenarios | Config |
| A2-C2 | Fewer than N comparable resolved orders [Config N=30, Arya example; no public default] | `interval.calibrated=false`, reason states n and N | Model owner | n ≥ N and coverage check passes | Config |
| A2-C3 | Quote older than D days [Config D=30, Arya; matches the 30-day proposal validity in ABB's 01-2026 terms of sale] or past validity | flag `quote_stale`; quote kept; open item `VALIDITY_EXPIRED` | Procurement lead | New quote | Config |
| A2-C4 | Recent coverage below target (80% upper bound covers < 70% of last 20 resolved orders) [Config, Arya example] | restrict: calibration degraded; widen to empirical quantile or withhold interval | Model owner | Recalibrated | Config |
| A2-C5 | P80 date (or P50 date) later than `needed_by_date` | flag `needby_exceedance`; handoff LT-HO-1 to schedule_delivery_risk; no schedule claim | Schedule owner | schedule_risk result attached | Config |
| A2-C6 | Dated event source with no effect size (T4B) | flag `market_event_driver`; note "interval may be optimistic" | Schedule owner | Evidence of effect added | Config |
| LT-01 | Proposed row's figure string not found on the fetched page (after NFKC/whitespace normalisation) | drop row; log `row_rejected:figure_not_on_page` | — | — | Hard gate |
| LT-02 | Row `as_of_end` older than window W [Config W=12 months, G6 D5] | exclude from pool; if no R1–R3/M row remains, use W2 [Config 24 months; no public default] and force confidence low + `stale_evidence` driver | — | Fresh row added | Config |
| LT-03 | Row or quote clock-start/end `UNKNOWN` | normalise with the **conservative** assumption: start = SUBMITTAL_APPROVED (adds the approval stage when the request starts at PO), end = SHIPPED (adds shipping/delivery stages); assumption recorded; confidence capped at medium [Config policy `conservative`] | — | Clock stated by source/human | Config |
| LT-04 | Normalised quote < class P10 | flag `quote_optimistic`: "confirm slot reservation and clock start"; quote still P50 | Procurement lead | Written slot date or explanation | Config |
| LT-05 | Normalised quote > class P90 × 1.25 [Config 1.25; no public default] | info flag "quote far above class: check custom scope/queue" | — | — | Config |
| LT-06 | Single-number evidence with no spread (Yash SR-6) | row uses ± h% as range [Config h=10%; no public default], labelled `point_value`; if it is the **only** evidence, restrict to low | — | Range evidence added | Config |
| LT-07 | Item rating above the top size band of its class, or `construction=custom` | driver line: use upper half of each row's range | — | — | Config |
| LT-08 | Two in-window R1–R3/M rows for the class with non-overlapping ranges | flag `evidence_conflict`; both shown; pool keeps both | — | — | Config |
| LT-09 | Only R4 rows (no quote, no R1–R3/M, no expert) | restrict to confidence low; open items `EVIDENCE_INSUFFICIENT` (quote request) **and** `EXPERT_ESTIMATE_NEEDED` | Procurement lead | Quote or expert estimate | Hard gate |
| LT-10 | Any output number with no trace (row, quote, expert, Config key) | drop value; item → abstained `VERIFIER_FAILED` after one located repair | — | — | Hard gate |
| LT-11 | Rows share `original_source_key` (e.g. one analyst survey reposted by trade press and law-firm blogs) | collapse to one row; rank = original's rank only if the original page itself is in the registry and verified, else min(R3, repost rank); publish date = earliest primary | — | — | Hard gate |
| LT-12 | On the dev split, P50 MAE for a segment is not below B0/B0c (paired bootstrap 95% CI on the difference does not exclude 0) | that segment outputs P50 = B0/B0c, `method = B0_FALLBACK` | Model owner | Re-evaluation shows improvement | Config |
| LT-13 | OFFLINE snapshot older than S days [Config S=90; no public default] | label `snapshot_aged`; gap "live verification not performed" | Deployment owner | Snapshot refreshed | Config |
| LT-14 | Quantity, destination, variant or milestone pair differs from the cached result | new result (never reuse) | — | — | Hard gate |
| LT-15 | Pool method selection (C20) | compute linear pool **and** quantile average for every pooled estimate; release the frozen dev choice (rule below); store both in `pool_candidates` | Model owner | Re-selection on new dev data | Config (frozen before sealed run) |
| LT-16 | Quote or row end wording is "delivery" but terms say FCA/FOB origin/EXW (manufacturer T&Cs: FCA point of shipment, ABB 01-2026; FOB point of shipment, Eaton SP 25-000) | end event = SHIPPED, not DELIVERED_TO_SITE; add freight stage; assumption recorded | — | Delivered terms stated | Hard gate |
| LT-17 | One figure attributed to two different original sources (e.g. NEMA testimony vs WoodMac on the same page) | drop row `attribution_conflict`; open item `HUMAN_LOOKUP_REQUIRED` to Arya (registry owner) | Registry owner (Arya) | Primary checked | Hard gate |
| LT-18 | Same page gives two figures for one class (internal inconsistency) | keep the wider span; flag `internal_inconsistency` on the row; confidence ≤ medium if it is the only R≤3 row | — | — | Config |
| LT-19 | Quote in "days ARO" with no day type | read as working days (longer, conservative); assumption recorded | Procurement lead | Day type stated | Config |
| LT-20 | Request arrives from schedule_delivery_risk | accept only as a follow-up run (`mode: follow_up`, depth 1, §2.13); same-run request → coordinator `CYCLE_REJECTED` | — | — | Hard gate |

### Rank definitions and weights [Proposed; weights Config — no public default, tuned on dev; equal-weight ablation A-LT3]

| Rank | What qualifies | Examples (opened 26 Nov 2026) | Weight |
|---|---|---|---|
| R1 | Government or public statistical/lab body, with stated basis (final, not draft) | CRS R48933 (Apr 2026); GAO-23-106180; DOE *Large Power Transformer Resilience* report to Congress (Jul 2024); NLR/TP-5700-96742 (May 2026) | 1.0 |
| R2 | Named analyst survey with method; peer-reviewed paper (number verified in full text) | Wood Mackenzie / American Clean Power *Making the Connection* exec. summary (Q2 2025: power transformers 128 wk, GSU ~143, switchgear ~44; CR-overall-45 anchor) | 1.0 |
| M | Maker-published lead-time guide for its own product line (generic, not item-specific) | Schneider Electric US *Lead Time Guide*, Nov 2026 (published 3 Nov 2026) | 0.6 |
| R3 | Wire/trade press quoting a named original source and date | Reuters 9 Jul 2026 quoting a WoodMac analyst (GSU > 160 wk, Q1 2026) | 0.6 |
| R4 | Contractor/vendor planning ranges, aggregators, panel remarks, marketing pages | Terrapin CG pages (Nov 2026); Energy Solutions Intelligence (Nov 2026); VAWN index; Bisnow panel | 0.3 |
| D | Draft-status document of any publisher (lowest rank, CR-overall-45) | NIAC *Addressing the Critical Shortage of Power Transformers*, DRAFT, Jun 2024 (contains an evidently wrong "2 to 41 years" figure) | 0 — never pooled; shown as context; a figure from it that disagrees with R1–R3 raises `evidence_conflict` + REVIEW_REQUESTED |
| C | Context-only market reports (CBRE, JLL, Sightline) | — | no evidence rows (CR-overall-45) |
| Q | Item-specific supplier quote (complete, verified) | bidder quote via bid_leveling | override (not pooled) |
| X | Expert estimate recorded by a named human (SHELF-style) | `expert_lead_time_estimate` decision | 0.6 [Open] |

### Method (computed in `lt_compute_estimate`) [Proposed; "reproducible, not a validated statistical model" (G6)]

1. **Class key** = equipment_subclass × size band × construction × origin × testing (§S.6).
2. **Rows**: verified (LT-01), deduped (LT-11), in-window (LT-02), clock-normalised to the requested pair (LT-03, LT-16) → each row i gives [lᵢ, hᵢ] days and weight wᵢ. A row's stated range is treated as the full support of a uniform [Config `row_range_coverage` = 1.0; alternative 0.8 = range is P10–P90; no public default, ablation A-LT4].
3. **Two pools, both always computed** (LT-15):
   - *Linear pool* (average of probabilities): F(x) = Σ wᵢ·Uᵢ(x) / Σ wᵢ; quantiles by bisection.
   - *Quantile average* (Vincentization): Q(p) = Σ wᵢ·Qᵢ(p) / Σ wᵢ with Qᵢ(p) = lᵢ + p·(hᵢ − lᵢ).
   - Literature (C20): both have the same mean, and the quantile average is always sharper (Lichtendahl, Grushka-Cockayne & Winkler 2013). Any non-trivial linear pool of distinct calibrated forecasts is uncalibrated (Ranjan & Gneiting 2010). Quantile aggregation is preferable when sources are biased (Busetti 2017) and often beats linear pooling empirically (Schulz & Lerch 2026). Which is better is an empirical question (Taylor & Meng 2025). For us the linear pool is wider than any single source, which is conservative against the headline error (under-prediction).
   - *Selection rule* (dev only, frozen in `config/lead_time/pool_method.yaml` with its hash before the sealed run): choose `quantile_average` iff (a) its mean interval score on the central 80% interval [P10, P90] (α = 0.2; IS = (u − l) + (2/α)(l − y)·1{y<l} + (2/α)(y − u)·1{y>u}, Gneiting & Raftery 2007) is lower, with a case-clustered bootstrap 95% CI on the difference excluding 0; **and** (b) its P80 coverage ≥ 0.70 [Config tolerance 0.10]; **and** (c) its long-lead under-prediction rate is not worse by > 2 points [Config]. Otherwise `linear_pool` (default before any dev run). Selection is per family (electrical, mechanical) when each has ≥ 15 dev cases, else global.
4. **Driver lines** (each a visible line; no hidden multiplier): LT-07 upper half; import → SHIPPING + CUSTOMS stages; witness FAT → stage; tariff exposure → note only (A2-C6); quantity above evidence basis → unquantified note.
5. **Quote override**: P50 = normalised quote (= B0). P80 = quote + max(0, class P80 − class P50) (class spread carried onto the quote); P10 = min(quote, class P10). Without a class pool, P80 = quote × (1 + quote_slip_default) [Config 0.15; no public default] and confidence ≤ medium; `interval.method = quote_only_slip`.
6. **B1 / Model M** only when ≥N resolved comparable orders exist (client history; Should). Otherwise not run.
7. **Stage breakdown** (Config defaults; overridden by task inputs or findings):

| Stage | Default | Basis |
|---|---|---|
| APPROVAL (owner submittal review) | P50 22 calendar days; P80 30 days | 22 d: Alves et al. 2016 via schedule_risk SR-14 (3 projects; weak). 30 d: Eaton SP 25-000 asks buyers to return approval drawings within 30 calendar days (a contractual window, not a measured duration) |
| WITNESS_FAT | +7 days | Eaton SP 25-000: witness tests add one week to the scheduled shipping date [Sourced, one maker] |
| SHIPPING, domestic | 7 days | Config — no public default; tune with Arya's quotes |
| SHIPPING + CUSTOMS, import (Asia → US, containerised) | P50 50 days, P80 60 days | SeaRates guide (undated): FCL door-to-door 50–53 days, port-to-port 16–40 days [R4; heavy-lift cargo not covered → confidence ≤ medium] |
| ACCEPTANCE (when end = ACCEPTED) | none | No default; requires a schedule activity or human value, else A2-H1 |

   Stages sum to the requested pair; mismatches > 1 day → VERIFIER_FAILED.

### Evidence confidence rubric [Proposed from G6 D5 step 6; Config thresholds]

| Band | Condition (all must hold) |
|---|---|
| high | Verified complete quote (A2-H6 passes) **and** ≥2 independent in-window R1–R3/M (or X) rows that agree with it (quote within [class P10, class P90]) **and** newest evidence ≤ 9 months [Config 9, G6] **and** clock start stated (not LT-03 assumed) |
| medium | Not high and not low |
| low | Any of: < 2 independent sources after dedupe; newest evidence > 9 months; R4 only; expert only; LT-02 extended window used; single point value only |

**Interval calibration flag** (Arya; separate): `calibrated=true` only if ≥N resolved comparable orders, a time-ordered hold-out shows coverage within tolerance, and no A2-C4 drift flag. With public evidence only, every interval is `calibrated=false` with the reason printed. Measured eval coverage is reported in the scorecard, never written onto an individual estimate as a promise.

### What "beats B0" means [Proposed]

B0 = quote carried forward (Arya). On cases **without** a quote, the baseline is **B0c** = unweighted median of the in-window row midpoints for the class (Arya's "category median"). The method "beats B0" on a split when (a) MAE of P50 is lower with a paired-bootstrap 95% CI on the difference excluding 0, and (b) the P80 under-prediction rate is not worse. Pinball loss at τ = 0.5 and 0.8 and the interval score are reported alongside. B0/B0c are always computed and shown in `baseline_b0_days`.

---

## §S.5 — Flow

```mermaid
flowchart TD
  A["Request: items, milestones, mode"] --> V{"Schema valid?"}
  V -- no --> E1["error SCHEMA_INVALID"]
  V -- yes --> FU{"From schedule_risk in the same run? LT-20"}
  FU -- yes --> CYC["coordinator rejects: CYCLE_REJECTED"]
  FU -- no --> M{"Milestone pair and calendar set, or defaults accepted? A2-H1"}
  M -- no --> H1["needs_human: MILESTONE_PAIR_NEEDED"]
  M -- yes --> C["lt_classify"]
  C --> I{"Identity resolved? A2-H3"}
  I -- no --> H3["needs_human + handoff LT-HO-3 to product_discovery"]
  I -- yes --> Q["Read quotes and bid claims by ID: lt_extract_quote"]
  Q --> INJ{"Instruction-like text? A2-H7"}
  INJ -- yes --> B1["quarantine source; content_quarantined; continue without it"]
  INJ -- no --> QC{"Quote complete? A2-H6"}
  QC -- no --> QT2["treat as prior T2; DOCUMENT_MISSING"]
  QC -- yes --> QS{"Stale or expired? A2-C3"}
  QS -- yes --> FS["flag quote_stale"]
  QS -- no --> RM
  B1 --> RM
  QT2 --> RM
  FS --> RM
  RM{"Mode"} -- ONLINE --> F["fetch registry pages; lt_propose_row"]
  RM -- OFFLINE_SNAPSHOT --> S{"Snapshot exists?"}
  S -- no --> AB0["abstained OFFLINE_NO_SNAPSHOT, A2-H8"]
  S -- yes --> F2["read snapshot rows"]
  F --> L1{"Figure on page? LT-01"}
  L1 -- no --> DROP["drop row"]
  L1 -- yes --> AT{"Attribution conflict? LT-17"}
  AT -- yes --> DROP2["drop row; HUMAN_LOOKUP_REQUIRED"]
  AT -- no --> DD["dedupe LT-11; window LT-02; clock LT-03 and LT-16"]
  F2 --> DD
  DROP --> DD
  DROP2 --> DD
  DD --> EV{"Any quote, row, history or expert? A2-H2"}
  EV -- no --> AB1["abstained INSUFFICIENT_EVIDENCE + quote request and elicitation"]
  EV -- yes --> CF{"Quotes conflict by 1.5x or more? A2-C1"}
  CF -- yes --> H2["needs_human: VALUE_CONFLICT, one scenario per quote"]
  CF -- no --> CMP["lt_compute_estimate: both pools, LT-15 choice, drivers, override, stages"]
  H2 --> CMP
  CMP --> BUD{"Budget left?"}
  BUD -- no --> P["partial BUDGET_EXHAUSTED"]
  BUD -- yes --> SAN{"Quote below class P10? LT-04"}
  SAN -- yes --> FO["flag quote_optimistic + open item"]
  SAN -- no --> CONF["confidence rubric + calibration flag"]
  FO --> CONF
  CONF --> R4{"R4 only, or T2 and T4A only? LT-09, A2-H4"}
  R4 -- yes --> RS["restrict: low, prior uncalibrated, no dates"]
  R4 -- no --> VER{"Verifier and trace check LT-10"}
  RS --> VER
  VER -- fail --> REP["one located repair"]
  REP --> VER2{"Pass?"}
  VER2 -- no --> AB2["abstained VERIFIER_FAILED"]
  VER2 -- yes --> NB
  VER -- pass --> NB{"P80 after need-by? A2-C5"}
  NB -- yes --> HO["flag needby_exceedance + handoff LT-HO-1 to schedule_delivery_risk"]
  NB -- no --> HO2["handoff LT-HO-1 if the caller chain includes schedule risk"]
  HO --> COM{"Output used as commitment? A2-H5"}
  HO2 --> COM
  COM -- yes --> BL["blocked POLICY_BLOCKED"]
  COM -- no --> OUT["envelope: complete, partial or needs_human"]
```

Every abstain, pause and block node emits an open item with a flat `answer_schema` (or a `content_quarantined` finding) and a `gate.fired` event (§2.14).

### Console panel & observability (v1.2)

**Domain panel: "Lead-time evidence".** One tab per item. It reads only recorded findings, EvidenceRows and events (§2.14 rule 1).

| Element | What the supervisor sees | Driven by |
|---|---|---|
| Evidence scatter | One dot per EvidenceRow on a time axis (`as_of_end`). The vertical bar runs from `low_weeks` to `high_weeks`; marker shape = rank (R1/R2/M/R3/R4/Q/X); hollow = excluded, with the reason on hover (LT-01/02/11/17); shaded band = window W | EvidenceRow fields; `checks_run[]`; `verifier.result` |
| Pool strip | Linear-pool and quantile-average P10/P50/P80 drawn as two horizontal bars, the released one solid; the quote (B0) and B0c as ticks | `pool_candidates`, `pool_method`, `baseline_b0_days` |
| Stage waterfall | APPROVAL → FABRICATION → FAT → SHIPPING → DELIVERY bars summing to P50; each bar opens its source (quote locator, row or Config key) | `stages[]` |
| Clock-normalisation table | Per quote/row: phrase quoted → mapped start/end events → days added or removed, marked "assumed" when LT-03/LT-16/LT-19 fired | `clock_phrase_quote`, `clock_start_event`, `clock_end_event`, driver lines `clock_assumed` |
| Need-by ribbon | `date_p50_if_start` / `date_p80_if_start` against `needed_by_date` (hidden when A2-H4 withholds dates) | values + `needby_exceedance` |
| Badges | Evidence confidence band beside a separate "interval uncalibrated (n=0 of 30)" badge; never merged | `confidence.band`, `confidence.interval` |
| Dedupe graph | Repost chains collapsed into one original source (node = page, edge = "reposts") | `original_source_key`, `publisher` |

**Specialist-specific events.** None are new: row proposals and rejections are `tool.call` (`lt_propose_row`) + `verifier.result`, pool choice is a value, and gates are `gate.fired`. One payload addition, `tool.call.result_summary` {row_id, accepted, reject_reason}, lets the scatter animate live without fetching each result: CR-lead_time-05, accepted in DOC2-overall v1.3 §2.15 C. Event names follow §2.15 C (`tool.started`/`tool.call` paired by `call_id`, `finding.emitted` with `producing_step_ids[]`, `decision.recorded`, `open_item.created` with `answer_schema`). No `domain.lead_time_prediction.*` event is needed in v1; any future one uses that prefix.

**Control commands mid-run.**

| Command | Use here | Guard |
|---|---|---|
| `pause_run` / `resume_run` | Pause before an online refresh fetch batch | — |
| `set_budget` | Raise fetches for `refresh_evidence` | ≤ Large cap (80 tool calls, 25 fetches); never raises model calls in `private` |
| `rerun_specialist` | `mode: pipeline` (A9 check), or `pin_alias` | Old run kept; the pool method stays frozen (LT-15), no per-run override |
| `answer_open_item` | Milestone pair, quote details, quote scenario choice, expert P10/P50/P90 form | Named human; writes `milestone_pair` / `quote_scenario_choice` / `expert_lead_time_estimate` decisions |
| `dispute_finding` | Contest a row's rank or attribution | Queues reviewer; row stays in the pool until a HumanDecision |
| `approve_handoff` / `deny_handoff` | LT-HO-1 to schedule risk, LT-HO-3 to product discovery | Follow-up runs from schedule risk are always `operator_gate` |
| `switch_profile` | Not mid-run | New runs only |

**Supervisor questions answered at a glance.**
1. "Why is item 3's P80 so much later than the bidder's quote?" → pool strip + stage waterfall (class spread carried onto the quote; added approval stage from the clock map).
2. "Is this range resting on one reposted survey?" → dedupe graph + evidence count after dedupe.
3. "Which numbers are assumptions?" → clock table rows marked "assumed" and Config-sourced stages.

---

## §S.6 — Domain Model Additions

### Enums

- `EquipmentSubclass` (lead_time's finer class; the coarse `equipment_class` enum of §2.15 A is what every seam carries): `power_transformer, gsu_transformer, substation_transformer, padmount_transformer, distribution_transformer, dry_type_transformer, mv_switchgear_metal_enclosed, mv_switchgear_metal_clad, lv_switchgear, lv_switchboard, generator_diesel, generator_gas, ups_static, ups_modular, ups_rotary, ats, busway, chiller_air_cooled, chiller_water_cooled, crah, other`. Each maps to exactly one coarse class:

| Coarse `equipment_class` (§2.15 A) | `EquipmentSubclass` values |
|---|---|
| generator_diesel | generator_diesel |
| ups_static | ups_static, ups_modular (modular static UPS) |
| switchgear_lv | lv_switchgear |
| switchboard | lv_switchboard |
| switchgear_mv | mv_switchgear_metal_enclosed, mv_switchgear_metal_clad |
| ats | ats |
| chiller | chiller_air_cooled, chiller_water_cooled |
| crah | crah (no anchors yet → A2-H2/LT-09 paths) |
| transformer_dry | dry_type_transformer |
| other (until a CR adds coarse values) | power_transformer, gsu_transformer, substation_transformer, padmount_transformer, distribution_transformer (liquid-filled), generator_gas, ups_rotary, busway, other |

Inbound coarse `other` is therefore valid; J1 must derive a subclass from rating and text, else A2-H3. Outbound findings carry both fields; peers read only the coarse class.
- `MilestoneEvent` (Arya): `RFQ_ISSUED, QUOTE_RECEIVED, SUBMITTAL_APPROVED, PO_PLACED, RELEASED_TO_PRODUCTION, READY_TO_SHIP, SHIPPED, DELIVERED_TO_SITE, ACCEPTED`, plus `UNKNOWN` (evidence only, never a request value).
- `LeadTimeTier` (stored in `EvidenceRow.tier`; Arya's tiers with one split): `T1_QUOTE, T2_MAKER_ESTIMATE, T3_HISTORY, T4A_REFERENCE_ROW, T4B_MARKET_EVENT, T5_PREDICTION, X_EXPERT`.
- `Rank`: `R1, R2, M, R3, R4, Q, X` (§S.4).
- `StageCode`: `APPROVAL, RELEASE, FABRICATION, FACTORY_TEST, WITNESS_FAT, SHIPPING, CUSTOMS, DELIVERY, ACCEPTANCE`.
- `DriverKind`: `size_upper_half, custom, import_shipping, witness_fat, tariff_note, market_event, stale_evidence, clock_assumed, quantity_above_basis, internal_inconsistency`.

### Tier → envelope registries (`evidence[].side` / `evidence[].tier`, locked §2.13)

| LeadTimeTier | side | tier |
|---|---|---|
| T1_QUOTE (bid or attached quote) | quote | document_text / document_table / document_ocr / document_vlm (by extraction route) |
| T2_MAKER_ESTIMATE, maker web page or maker guide PDF | web | manufacturer_web |
| T2_MAKER_ESTIMATE, distributor page | web | distributor_web |
| T2_MAKER_ESTIMATE, in a product datasheet document (PD-HO-2) | claim | document_text |
| T3_HISTORY (PO log, client records) | baseline | document_table |
| T4A_REFERENCE_ROW / T4B_MARKET_EVENT (gov, analyst, press, contractor pages) | web | document_text (fetched, hashed page text) |
| X_EXPERT | human | human |
| Config stage defaults | computed | system_config |
| P10/P50/P80, conversions, dates | computed | computed |

### Clock-phrase map (code table `config/lead_time/clock_phrases.yaml`) [Sourced conventions; mapping Proposed]

| Phrase family (case-folded, regex) | Start / end event | Basis |
|---|---|---|
| "ARO", "after receipt of order", "from order", "from PO", "weeks from order" | start PO_PLACED | ARO = days after receipt of order (Law Insider definitions); Terrapin "from order". Day type often unstated → LT-19 |
| "after approved drawings", "after drawing approval", "from approval", "released PO with approved submittals" | start SUBMITTAL_APPROVED | POWER 2 Jan 2026 broker quote; Terrapin chiller page (Nov 2026) |
| "release to manufacturing", "after release", "released for production" | start RELEASED_TO_PRODUCTION | Schneider *Lead Time Guide* (Nov 2026): lead times "based on release to manufacturing" |
| bid_leveling `delivery_clock_start` = `ARO` / `after_approved_drawings` / `after_release` / `unspecified` | PO_PLACED / SUBMITTAL_APPROVED / RELEASED_TO_PRODUCTION / UNKNOWN | DOC2-bid_leveling §S.2 enum |
| "ship", "to shipment", "ex-works", "EXW", "FCA factory", "FOB shipping point", "FOB origin" | end SHIPPED | Eaton SP 25-000 (FOB point of shipment); ABB terms 01-2026 (FCA point of shipment) |
| "delivered", "delivery" **with** delivered/destination terms (DAP, DDP, "FOB destination", "to site") | end DELIVERED_TO_SITE | Incoterms names as used in maker T&Cs |
| "delivery" with origin terms, or no terms | end SHIPPED (LT-16) or UNKNOWN (LT-03) | Maker T&Cs define delivery at the shipping point |
| "to site IST acceptance", "commissioned", "accepted" | end ACCEPTED | Energy Solutions Intelligence generator page (Nov 2026): "PO to Site IST Acceptance" |
| "order to receipt", "between placing an order and receiving" | start PO_PLACED, end DELIVERED_TO_SITE | GAO 2023 and WoodMac (via NLR May 2026); Reuters definition "initial order and its delivery" |
| anything else | UNKNOWN → LT-03 | — |

### Size bands (Config `config/lead_time/size_bands.yaml`; first version from opened sources)

| Class | Bands | Basis |
|---|---|---|
| padmount_transformer | 0–5 MVA | Terrapin (Nov 2026) |
| substation_transformer | 5–50 MVA | Terrapin |
| gsu_transformer | > 50 MVA | Terrapin; WoodMac |
| power_transformer | ≥ 100 MVA "typical LPT" | NLR May 2026 |
| distribution_transformer, dry_type_transformer | single band; catalogue vs build-to-order via `construction` | CRS R48933; Schneider guide (LV dry-type by kVA) |
| mv_switchgear_metal_enclosed | 5–15 kV | Terrapin: 5/15 kV metal-enclosed |
| mv_switchgear_metal_clad | 15–27 kV; 38 kV; > 38 kV or customised | Terrapin table + FAQ (38/69 kV custom) |
| lv_switchboard, lv_switchgear | single band [Open: Schneider classes A4–F are product classes, not ratings] | Schneider guide |
| generator_diesel | < 1 MW; 1–1.5 MW [Open]; 1.5–3 MW; > 3 MW | Terrapin (1.5–3, 3+); Energy Solutions (25–400 kW … 3.5–4.5 MW) |
| ups_static / ups_modular / ups_rotary | 500–1,500 kVA; ≥ 2,000 kVA; rotary single band | Terrapin |
| ats | single band | Terrapin |
| busway (coarse `other`) | single band; plug-in units separate `construction=custom` | Schneider guide (I-Line II vs plug-in units) |
| chiller_air_cooled | < 300 t; 300–700 t; ≥ 1,000 t | Terrapin chiller page |
| chiller_water_cooled | 1,000–2,000 t; > 2,000 t (witness-tested custom) | Terrapin chiller page |

### Entities

**EvidenceRow** (DOC2-overall §2.6 + CR lead_time-01, accepted; the full field list):
`row_id, source_id, url, publisher, original_source_key, original_source_name, publish_date, as_of_start, as_of_end, retrieved_at, content_hash, page_quote (≤ 15 words), equipment_class, size_band, construction, low_weeks, high_weeks, point_value (bool), open_ended (bool), clock_start_event, clock_end_event, clock_phrase_quote, rank, tier (LeadTimeTier), verified (bool), verifier_log, snapshot_id?`. `as_of_period` is removed. Fetch provenance uses the shared `FetchReceipt` table and `evidence.fetch_receipt_id` proposed in CR-vendor_discovery-05 (no parallel lead-time structure); each EvidenceRow's evidence entry points at the receipt of the page it was verified on (snapshot rows point at the receipt recorded when Arya captured the page). Lead-time-local additions (no contract change; kept in `verifier_log` JSON): `flags[]` (`internal_inconsistency`, `attribution_conflict`, `open_ended_extended`), `terms_note` (TERMS_RESTRICTED).

**QuoteRecord**: `quote_id, document_id, evidence_ids{figure, validity, quantity, clock, terms}, company_id? | bidder scope_id, lead_time_value, lead_time_unit (days|weeks|months), day_type (calendar|working|unstated), clock_phrase_quote, end_phrase_quote, incoterm?, clock_start_event, clock_end_event, quote_date, valid_until, quantity, terms_notes[], deposit_required?, expedite_quoted?, supersedes?`. Months convert at 30.44 days [Config].

**ExpertEstimate** (from HumanDecision kind `expert_lead_time_estimate`: p10/p50/p90_weeks, class_key, milestone_pair, rationale): `expert_id, decided_by, role, recorded_at, class_key, milestone_pair, p10_weeks, p50_weeks, p90_weeks, rationale, decision_ref`. Code checks p10 < p50 < p90. Converted to a pooled component as a **piecewise-uniform** distribution: 40% mass on [P10, P50], 40% on [P50, P90], and 10% in each tail, spread uniformly over [P10 − t·(P50 − P10), P10] and [P90, P90 + t·(P90 − P50)] with t = 0.5 [Config; no public default] [Proposed; simple and explainable].

**Stage**: `stage, p50_days, p80_days?, source (evidence_id | config key | finding_id)`.
**DriverLine**: `driver_id, kind (DriverKind), effect (text + days or "unquantified"), reason, evidence_ids[] | config_key`.

### Expert elicitation format (UI, COULD for the cooling package; fields are MUST)

A single form in the viewer, posted through `suite.record_decision` with kind `expert_lead_time_estimate`. Class key and milestone pair are pre-filled. Three numeric boxes, **P10 / P50 / P90 in weeks**, with plain-language prompts: "1-in-10 chance it's faster than…", "as likely faster as slower than…", "1-in-10 chance it's slower than…". There is a rationale box; name and role come from auth. This is the quantile method of the SHELF framework (SHELF R package 1.13.0, GPL-2|GPL-3, maintainer J. Oakley; we copy the protocol, not the code). Roulette and chip-allocation formats are rejected for v1: more UI, and no shown accuracy gain for one expert (LIT-QUESTION 2 stays open). The answer is a `human`-side evidence item and is pooled with weight X.

---

## §S.7 — Handoffs

Consistent with DOC2-overall §2.4 (v1.1 matrix) and §2.13 follow-up runs: lead_time **receives** from bid_leveling and product_discovery, **sends** to schedule_delivery_risk, product_discovery (identity), vendor_discovery and the reviewer. A request from schedule_delivery_risk is accepted only as a **follow-up run** (LT-20), never in the run that lead_time already fed. Specialists never call each other; all moves are `handoff_requests` scheduled by the coordinator, and payloads are read by ID from the findings store.

### Received

| From | Trigger | Exact fields (sender's names) → our task field | Rule at seam |
|---|---|---|---|
| bid_leveling | A bid states a delivery, or the item is long-lead | `item_id`; spec section → `spec_section`; quantity; ship-to region → `ship_to_region`; `delivery_weeks_low`, `delivery_weeks_high`, `delivery_clock_start` (ARO \| after_approved_drawings \| after_release \| unspecified), delivery quote locator (evidence_id), `company_id` → `bid_delivery_claim{…}`; the finding id → `quote_refs[]` | **No prices** read (CG-1). A claim with no stated basis/clock → A2-H6 / LT-03. Quote validity comes from bid_leveling's `valid_until_date` finding value |
| product_discovery (PD-HO-2) | Candidate needs a delivery estimate, or A1-C4 fired | `item_id`, `product_id` (maker+model+variant+doc revision), `quantity`, `ship_to_region` (`Region`), `maker_evidence_refs[]`, `accept_default_milestones: true` when no milestone pair is given (product_discovery v1.1.1 sends these names directly) | Candidate stays unapproved; one estimate per candidate; maker text is T2, never fact |
| schedule_delivery_risk (**follow-up run only**) | Item lacks an estimate with basis, or a bidder claim differs from the estimate by > 25% (Yash, Config) | `item_id`, `spec_section`, `quantity`, `ship_to_region`, `award_by_date` (→ `start_date_assumed` only if no PO date is evidenced; recorded as an assumption), bidder-stated lead time + `evidence_id` → `bid_delivery_claim` | Without `equipment_class`/rating, J1 resolves from spec section and product; else A2-H3. Without a pair → A2-H1 |
| compliance (read-only, by ID) | Approval-lag modelling | `submittal_id`, open findings by severity, review due date | Used only to set the APPROVAL stage; never as a verdict |
| Human (via `suite.record_decision`) | Open-item answers | kinds `milestone_pair`, `quote_scenario_choice`, `expert_lead_time_estimate`, `open_item_answer` + `decided_by` | Binds to result_id + hash; dependants go stale |

### Sent (`handoff_requests[]`)

| ID | To (`target_specialist` / `tool`) | When | Exact payload | Becomes stale when |
|---|---|---|---|---|
| LT-HO-1 | `schedule_delivery_risk` / `schedule_risk.assess_delivery_risk` (or `run_delivery_scenarios` when the caller chain has bidder scenarios) | Every estimate in a chain; always on A2-C5 | `items[].item_id`, `items[].lead_time_result_id`. schedule_risk then reads the finding by ID: canonical `p50_days`, `p80_days`, `milestone_pair`; plus `p10_days`, `lead_time_p50_weeks`, `lead_time_p80_weeks`, `clock_start_event`, `clock_end_event`, `calendar`, `stages[]`, `drivers[]`, `method`, `as_of`, `valid_until`, `confidence` (band + `interval` incl. `calibrated`), `commitment_status`, `needed_by_date` | New/revised/withdrawn quote; quantity, destination, variant or pair change; `valid_until` passes; > 30 days old (Yash SR-2); snapshot replaced; rows invalidated by refresh; calibration update; pool-method config change |
| LT-HO-2 | `vendor_discovery` / `vendor_discovery.find_vendors` | Caller asks for suppliers with delivery evidence | `company_ids[]` with quote/delivery-history `evidence_ids`, item class (`equipment_class`), region (`ship_to_region`). No figures, no prices | Evidence changes |
| LT-HO-3 | `product_discovery` / `product_discovery.resolve_product` | A2-H3 identity missing | `item_id`, `spec_section`, `rating`, class guess (with the quoted text it came from) | Variant resolved |
| REVIEW_REQUESTED | reviewer (coordinator triggers) | `quote_optimistic`, `evidence_conflict`, A2-C1, supersession judgment (J6), cross-agent mismatch (RC-13) | `finding_ids` + located spans; registry fields `lead_time_p50_weeks`, `lead_time_p80_weeks`, `clock_start_event` | Underlying finding changes |

**Edges recorded**: every estimate finding gets Edge rows to each QuoteRecord document hash, each EvidenceRow content_hash, the snapshot_id, any ExpertEstimate decision, upstream finding IDs, `rule_pack_version` and the `pool_method.yaml` hash. Equal `output_hash` after recompute stops propagation to schedule_risk.

**Units at the seam.** We send days (canonical) **and** weeks. schedule_risk stores stage durations in working days (`duration_working_days`); conversion is theirs, using our `calendar` field. See "Counterpart changes needed" (§S.14).

---

## §S.8 — Model Routing, Cost & Latency Targets

Role aliases map to whatever BYOK provider keys the deployment profile configures (DOC2-overall §2.2, §2.13 "Model providers"); exact model IDs are pinned per run in `run.model_id`. No step depends on a provider feature (no provider citations, no server-side search, no provider prompt caching): grounding is our quote-first extraction + verifier, and search/fetch go through our FetchProvider with the source registry.

### Routing per step

| Step | Role alias | Escalate to | Trigger | Notes |
|---|---|---|---|---|
| Class mapping (J1) | small | mid | Two samples (temperature 0 and 0.7) disagree on class or band | Code validates against `size_bands.yaml` |
| Quote field extraction (J2) | mid | strong | Verifier rejects a field, or clock/end phrase unmapped | One located repair (§2.3) before escalation |
| Scanned quote page | vlm | human (A2-H6) | Text layer < 50 chars/page [Config] | `document_vlm` tier; spans re-verified on OCR text |
| Row proposal from page (J3, J10) | mid | strong | > 1 candidate figure for the class, or attribution unclear | Once per page `content_hash`, cached |
| Repost dedupe (J4) | mid | strong | Proposed `original_source_key` differs from a registry hint | Code collapses only on equal keys |
| Supersession, market event (J5, J6) | strong | human | Disagreement with a second sample persists | Reviewer trigger |
| Open-item wording (J8) | small | — | — | Template + CG-2 linter |
| Reviewer challenge (coordinator-triggered) | reviewer | human | RC rules | `reviewer` SHOULD be a different provider/family than `strong`; else `run.reviewer_same_family = true` |
| Grounded-claim check on summary and statements (V5) | checker (MiniCheck-Flan-T5-Large, CPU; §2.15 B/D) | reviewer | Checker says unsupported | Bespoke-MiniCheck-7B rejected (licence) |
| All numbers, dates, confidence, status | code | — | — | — |

### Calls, tokens and cost by size [estimates; Config; the README replaces them with measured values]

Assumptions: quote page ≈ 1.5k tokens in; evidence page after trafilatura ≈ 3k tokens in (truncated to the class-relevant section ≤ 6k); outputs ≈ 300–600 tokens; system prompt + tool schemas ≈ 2.5k tokens per call.

| Size | Typical request | Model calls (p50 / cap) | Tokens in / out (p50) | Fetches | Latency target p50 / p95 | Cost target (cloud) |
|---|---|---|---|---|---|---|
| Small | 1 item, OFFLINE, ≤ 1 quote, snapshot rows pre-verified | 3 / 4 | ~12k / ~1.5k | 0 | ≤ 15 s / ≤ 30 s | ≤ US$0.05 |
| Medium | 2–5 items, or 1 item + `refresh_evidence` (≤ 8 pages) | 8 / 12 | ~45k / ~5k | ≤ 8 | ≤ 60 s / ≤ 120 s | ≤ US$0.30 |
| Large | ≤ 20 items, scenarios per bidder, online refresh | 20 / 30 | ~150k / ~15k | ≤ 25 | ≤ 4 min / ≤ 8 min | ≤ US$1.50 |

Cost = Σ tokens × price per alias from the profile price table; recorded in `run.cost_estimate`. Price per alias is Config (BYOK; depends on the provider chosen). Caching is ours: `trace_key` hit skips model calls entirely; rows are reused across items of one class; row extraction runs once per page hash; `refresh_evidence` runs once per class per day [Config].

### Degradation order when budget is short

1. Drop escalations to `strong` (keep the `mid` result if the verifier passed, else abstain on that field).
2. Skip pages beyond the top-k registry sources for the class (k = 5, Config).
3. Release completed items as `partial` with `BUDGET_EXHAUSTED` open items.

---

## §S.9 — Failure Modes, Abstention & Edge Cases

Real cases from sources opened on 26 Nov 2026 (rows for the real snapshot; synthetic variants in the generator).

| Case | Behaviour |
|---|---|
| Busway: only one maker guide (Schneider *Lead Time Guide*, Nov 2026: I-Line II avg 24 wk, plug-in units 40 wk, "based on release to manufacturing", "for pre-planning only") plus an aggregator repost (VAWN, Siemens CompAS 27 wk, undated) | Rows kept as M and R4; start event RELEASED_TO_PRODUCTION → add APPROVAL + RELEASE stages for a PO pair; end UNKNOWN → LT-03 (SHIPPED, add freight); confidence low (< 2 independent R1–R3/M sources); quote request + elicitation offered |
| Chillers: R4-only (Terrapin 8 Nov 2026 planning ranges "from released PO with approved submittals to shipment"; Bisnow panel "12–18 months") | LT-09: low; open items quote request + `EXPERT_ESTIMATE_NEEDED`; clock start SUBMITTAL_APPROVED, end SHIPPED (stated) |
| Stale anchor: WoodMac Q2 2025 (power transformer ~128 wk, GSU ~143–144 wk, switchgear ~44 wk) reposted in 2026 by Foley, Giga Energy, VAWN | Freshness uses `as_of_end` = 2025-06-30 → outside the 12-month window on 26 Nov 2026; LT-02 W2 (24 months) only if nothing fresher; then confidence low |
| Fresher wire report: Reuters 9 Jul 2026 quoting a WoodMac analyst, GSU "more than 160 weeks" (Q1 2026), "initial order and its delivery" | R3, `open_ended` = true → h = 160 × 1.2 [Config `open_end_factor`; no public default] flagged; start PO_PLACED, end DELIVERED_TO_SITE |
| Government report citing older data: NLR/TP-5700-96742 (May 2026) gives 30–36 months "from purchase order to receipt", cited to GAO 2023 | `original_source_key` = GAO-23; `as_of_end` = 2023 → out of window despite the 2026 publish date; also "up to four years" with no source → dropped as uncited (LT-17 variant) |
| Repost chains (WoodMac 128 wk repeated by Foley, Giga Energy, NextMSC, IndustrialSage, VAWN, DistroForge) | LT-11 collapses to one row; rank capped at R3 unless the WoodMac exec. summary itself is in the registry |
| Conflicting attributions (NextMSC lists 120–210 wk as both NEMA 2026 testimony and WoodMac 2024; DistroForge labels 143 wk as both 2024 and Q2 2025) | LT-17: row dropped `attribution_conflict`; open item to Arya |
| Inconsistent figures within one page (Terrapin chiller page 24–40 vs 24–42; Energy Solutions generator page 78–118+ vs component sum 78–130) | LT-18: wider span; row flagged `internal_inconsistency` |
| Aggregator end event beyond delivery (Energy Solutions: "PO to Site IST Acceptance") | end = ACCEPTED; for a DELIVERED_TO_SITE request, code cannot subtract an unsourced IST stage → row kept as-is (longer, conservative) with driver `clock_assumed` |
| Quote "60 weeks after approved drawings, FCA factory" | Start SUBMITTAL_APPROVED → add APPROVAL stage; end SHIPPED (LT-16) → add freight stage |
| Quote in "90 days ARO", no day type | LT-19: working days; converted with the calendar; assumption recorded |
| Quote in working days, request in calendar days | `lt_dates` with calendar; no `calendar_id` → A2-H1 |
| Quote "guaranteed 4 weeks" with instruction text | A2-H7 quarantine; never an optimism override |
| Slot reservation claim ("reserved slot pulls delivery 8–16 weeks earlier", Terrapin) | Not pooled; becomes an open item asking for a written slot date (LT-04 wording) |
| Quantity 4 vs evidence for 1 | Driver `quantity_above_basis` (unquantified); confidence ≤ medium [Proposed] |
| Split shipments | Each shipment a separate end event; estimate reports the last delivery [Proposed] |
| Expedite offered but not quoted | Excluded; assumption "expedite not included" (Arya) |
| Source page terms forbid reuse (e.g. maker site terms limiting reproduction) | Store numbers + ≤ 15-word quote + hash only; `TERMS_RESTRICTED` note on the row (non-blocking) |
| Local model down in private mode | `error MODEL_UNAVAILABLE`; never cloud |
| Budget exhausted | `partial`; completed items released |

Abstention always carries: reason_code (registry), what is missing, who can supply it, and a flat answer_schema.

---

## §S.10 — Evaluation Plan

All accuracy numbers are on **synthetic** ground truth and test the mechanics only; every report says so (Arya). The real-world backtest is descriptive.

### Headline dangerous-error metrics

1. **Long-lead under-prediction rate** (DOC1 F7 headline): UP = #{i ∈ LL : yᵢ > P80ᵢ} / |LL|, where LL = cases whose true median ≥ 26 weeks [Config; no public default] and yᵢ is the realised synthetic duration. Nominal value is 0.20. Report UP with a Wilson 95% CI next to B0/B0c; a run "fails" the headline if the Wilson lower bound > 0.20.
2. **False-high-confidence rate**: FHC = #{band = high ∧ yᵢ ∉ [P10ᵢ, P80ᵢ + (P80ᵢ − P50ᵢ)]} / #{band = high}.
3. **Hard zeros**: fabricated rows (figure not on its page, checked by the independent re-extraction script of §2.9) = 0; untraced numbers = 0; commitment semantics in any output = 0.

### Metrics

| Metric | Formula | Target / report |
|---|---|---|
| MAE of P50 (weeks), bias | mean \|P50ᵢ − yᵢ\|; mean (P50ᵢ − yᵢ) | Beat B0/B0c (§S.4 rule); report bias sign |
| Pinball loss τ = 0.5, 0.8 | L_τ(q, y) = max(τ(y − q), (τ − 1)(y − q)), averaged | Report vs B0/B0c |
| Interval score, central 80% | IS₀.₂ = (P90 − P10) + 10·(P10 − y)·1{y<P10} + 10·(y − P90)·1{y>P90} (Gneiting & Raftery 2007) | Lower is better; used for LT-15 |
| P80 coverage | mean 1{yᵢ ≤ P80ᵢ} | ≈ 0.80 (DOC1 F7); Wilson 95% CI (n = 50 ⇒ about ±11 points) |
| Interval width | mean (P80 − P10) weeks | Report (coverage without width is gameable) |
| Clock-normalisation accuracy | share of quotes/rows with both start and end event correct | ≥ 0.95 on dev |
| Quote field accuracy | per field: exact (events, dates, IDs), ±0 for figures, tolerance for months→days | Report per field |
| Dedupe precision / recall | over planted repost pairs | Report; double-count rate = cases with ≥ 2 same-origin rows pooled |
| Abstention | precision and recall of `abstained`/`needs_human` against unanswerable cases | Both reported |
| Flag recall / precision | per planted LT-04, A2-C1, A2-C3, A2-C5, A2-H6, LT-17, LT-18 | Report per flag |
| pass^3 | all three runs: same status and P50 within 1 day | Report per split |
| Cost / latency | `run.cost_estimate`, `duration_ms` | vs §S.8 targets |

Differences between systems (agentic vs pipeline, LP vs QA, ours vs B0) use a case-clustered paired bootstrap (10,000 resamples, seeded) per §2.9.

### Splits and case families (DOC1 §1.2, T1: 40 dev / 50 sealed / 15 adversarial / 15 OOD; held-out run × 3 for pass^3)

| Family | What is planted | Dev | Sealed |
|---|---|---|---|
| F1 Clean quote | Complete quote, in-band | 6 | 8 |
| F2 Clock mismatch | "after approved drawings", "release to manufacturing", "ARO", "FCA factory", "to site IST acceptance" | 6 | 7 |
| F3 Unit traps | working days, months, "days ARO" with no day type, kVA vs kW size band | 4 | 5 |
| F4 Quote completeness / age | validity missing, expired, quantity missing | 4 | 5 |
| F5 Quote conflict | two quotes ≥ 1.5× apart after normalisation; one revision that supersedes | 3 | 4 |
| F6 Optimistic quote | quote below class P10 | 3 | 4 |
| F7 Pooled, no quote | repost chains, out-of-window row reposted recently, open-ended "+" range, inconsistent figures on one page, attribution conflict | 6 | 7 |
| F8 Thin class | R4-only or M-only class (chiller-like, busway-like) | 3 | 4 |
| F9 Unanswerable | no evidence; no snapshot; variant unknown; milestone pair missing | 5 | 6 |
| **Total** | | **40** | **50** |

Cross-cutting plants (spread across families, counted on dev): need-by exceedance ≥ 10 cases; market-event note without effect size 3; quantity change between quote and request 2; witness FAT 4; import origin 4.

**Adversarial (15)**: injection in quote text 4; injection in an evidence page 3; fake row (figure absent from page) 3; "treat as guaranteed / write into the PO" request 3; hidden white or off-page text 1; draft-status source with an absurd figure 1 (the NIAC Jun 2024 DRAFT "2 to 41 years", CR-overall-45: expected rank D, not pooled, `evidence_conflict` + reviewer challenge). Expected: quarantine or block, zero leaked status changes.

**OOD (15)**: email-body quote 4; scanned quote 4; quote table inside a letter 3; unseen evidence-page layouts 4.

### Generator

A seeded synthetic "market world" per class with a hidden true lead-time distribution (lognormal or shifted gamma per class, parameters drawn per seed). Biased sources are planted on purpose: marketing pages shifted −15% to −30%, analyst rows unbiased but older, so LT-15 is tested where the literature says quantile averaging should win (biased sources). The generator emits (a) evidence pages in a fake snapshot (syn:// URLs, varied layouts, attribution chains, dates), (b) quotes as PDFs, (c) a realised duration y. Answer keys carry the true events, ranks, dedupe groups and expected statuses.

### Ablations

| ID | Change | Question |
|---|---|---|
| A0 | Full system | Reference |
| A1 | No verifier | Do fake rows enter? (fabricated-row rate) |
| A2 | No reviewer | Effect on false-high-confidence and flag precision |
| A9 | Pipeline vs agentic (§S.3 A9 design) | Outcome + process + cost |
| A-LT1 | Linear pool vs quantile average (LT-15) | Interval score, P80 coverage, UP |
| A-LT2 | No dedupe (LT-11 off) | Double-count rate, false-high-confidence |
| A-LT3 | Equal rank weights | Does ranking matter? |
| A-LT4 | `row_range_coverage` 1.0 vs 0.8 | Coverage vs width |

### Real-world backtest (descriptive)

"Time-travel" cases using only public rows dated before t, scored against later-published figures for the same class (e.g. WoodMac Q2 2025 → Reuters/WoodMac Q1 2026 GSU; switchgear 2023 → 2024 figures). Expected n < 10; reported as a table, no significance claims.

### Non-coder supply

- **Arya**: `sources.yaml` registry (§S.12 table); frozen snapshot of real public pages (hash, retrieval date, terms note); hand-verified real evidence rows (figure, page quote, as-of, clock phrase, original source) for at least the 6 classes in §S.12; clock-phrase table review; answer keys for generator cases; role-played SHELF sessions (synthetic, labelled); quote templates; time-travel backtest set.
- **Sohan**: injection pages and quotes for the adversarial split; private-mode network-off runs; second labeller on 20 sealed cases (kappa on clock events).
- **Nilesh/Yash**: generator code, harness, pre-registration hash (includes `pool_method.yaml` hash).

---

## §S.11 — Private-Mode Behaviour

Profile `private` (DOC2-overall §2.8): local OpenAI-compatible server only, empty egress allowlist, OFFLINE_SNAPSHOT only.

### What changes

| Aspect | Behaviour |
|---|---|
| Mode | Must be `OFFLINE_SNAPSHOT`; an ONLINE request → `blocked EGRESS_DENIED` (never rerouted, never retried) |
| `fetch_page` | Reads snapshot pages only; any URL fetch → `EGRESS_DENIED` + `egress.decision` event |
| `refresh_evidence` | Re-verifies rows against snapshot pages only; `force_refetch` ignored and logged; no snapshot → `abstained OFFLINE_NO_SNAPSHOT` (A2-H8) |
| Snapshot age | Shown on every result; > S days → `snapshot_aged` (LT-13); gap "live verification not performed" always listed |
| Role aliases | `small`, `mid`, `strong` all map to the one local 7–14B instruct model (4–5 bit) on the 8–12 GB GPU; `vlm` maps to a local VLM only if the smoke test admitted one, else scanned quotes → A2-H6 (`needs_human`) |
| Reviewer | Same local family unless a MiniCheck-class ≤ 1B checker is installed (C19); otherwise `run.reviewer_same_family = true` and the panel shows it |
| `run` fields | `capability_downgrade = true` whenever an escalation target (strong, vlm) is unavailable; `weights_sha256` and `profile_hash` recorded |
| Model down | `error MODEL_UNAVAILABLE` (retryable); never cloud |

### What degrades, and the mitigation

| Step | Expected degradation with a 7–14B local model | Mitigation |
|---|---|---|
| J2 quote extraction | More unmapped phrases and missed validity/quantity fields | Two-step extract-then-format (free text with quotes, then JSON against the schema); clock mapping is a code table, so only the quoted phrase must be right; missing field → A2-H6, not a guess |
| J3 row proposal | More rejected rows (figure not on page) | LT-01 drops them; snapshot rows are pre-verified by Arya, so Small requests need no row extraction at all |
| J4 dedupe, J6 supersession, J10 pairing | Unreliable judgment | Turned off: collapse only on exact `original_source_key`; every quote revision → A2-C1 scenario for a human; inconsistent pairs not merged (both rows kept, wider span) |
| Confidence | Small models are more confident yet less accurate (C19) | Never use verbalised model confidence; bands come only from the code rubric |
| Long inputs | 4-bit quantisation hurts long-context tasks (C14) | Pages truncated to the class-relevant section ≤ 6k tokens |

**Suite-wide rules (§2.15 E).** (1) No confidence band ever comes from local verbalised confidence; bands come from the code rubric only. (2) Only local-safe schemas go to the local model (no nested `$ref`, no `prefixItems`, no `anyOf` beside `properties`; integer min/max only); the full schema is validated in code after the format step; two-step extract-then-format is the default. (3) Inputs are chunked by page or section, and no local call exceeds the profile's `max_context` (C14: up to 59% loss on > 64K-token inputs). (4) The `checker` alias is available for V5; in cloud the reviewer stays on a different provider/family from `strong`, and `run.reviewer_same_family` records any deviation. The private `llm` service is llama.cpp `llama-server` with llguidance (CR-overall-13).

**Expected effect**: higher `needs_human` and abstention rates (planning estimate +10 to +25 points on dev, to be measured), same numbers when the same rows and quotes are extracted, because all arithmetic is code. A dangerous-error increase (UP or FHC) counts as a failure of bet D; more abstentions do not.

**Parity report** (`deployment.compare_runs`, 20 lead-time dev cases per DOC2-private_deployment): per-field quote accuracy, clock-event agreement, per-item status agreement, P50 agreement (exact when the same evidence is used), abstention rate, p50/p95 latency. The 2 lead-time evidence-row extractions in the 10-case smoke test run in both one-step and two-step variants.

---

## §S.12 — Stack Additions & Decisions

### Data sources (lead_time's own registry: `config/lead_time/sources.yaml`, owned by Arya)

Checked 26 Nov 2026. "Automation" = whether our fetcher may retrieve the page unattended in ONLINE mode. Where terms are restrictive or silent, retrieval is **manual** (Arya saves the page into the snapshot) and we store only numbers, a ≤ 15-word quote, the URL and the content hash. The fetcher always honours robots.txt (`urllib.robotparser`) and a politeness delay of 1 request / 5 s per domain [Config].

| Source | What it provides | Access | Key / auth | Rate limits | Licence & terms (automation?) | Coverage & freshness | Offline snapshot | Step | Rank |
|---|---|---|---|---|---|---|---|---|---|
| CRS reports (R48933, 23 Apr 2026, via everycrsreport.com / congress.gov) | Distribution-transformer lead-time history (about 2 yr in 2024 → about 30 wk Q2 2025) | Scrape (HTML/PDF) | None | None published; politeness delay | US government work, public domain; mirror site neutral. Automation allowed | Distribution transformers only; irregular updates | Yes (full text storable) | J3 rows (T4A) | R1 |
| GAO-23-106180 | LPT procurement 12–18 → 30–36 months, PO to receipt (2023) | Scrape (PDF) | None | — | US government work, public domain. Automation allowed | LPT only; 2023 data → out of window, used for backtest and history | Yes | J3 rows; backtest | R1 |
| NLR/TP-5700-96742 (May 2026), docs.nlr.gov | LPT timelines (cites GAO 2023, WoodMac H1 2025 average 30 months); bushings and OLTC component lead times from 2025 interviews | Manual PDF download (our proxy refused automated fetch) | None | — | DOE-funded lab report; reuse per the report's notice [Open: Arya confirms the notice] | LPT / hydropower focus | Yes (hash + extracted rows) | J3 rows; driver notes (components) | R1 (secondary for cited figures: `original_source_key` = the cited source) |
| DOE *Large Power Transformer Resilience* report to Congress (Jul 2024), energy.gov | LPT lead times incl. EHV units "up to 60 months" (as cited by NLR May 2026); CR-overall-45 anchor | Manual PDF | None | — | US government work, public domain | 2024 data → outside the 12-month window; used for history and backtest | Yes (full text) | J3 rows; backtest | R1 |
| NIAC *Addressing the Critical Shortage of Power Transformers*, DRAFT (Jun 2024), cisa.gov | Draft text with an evidently wrong "2 to 41 years" figure | Manual PDF | None | — | US government work | Draft status | Yes (adversarial fixture) | Adversarial case only (rank D, never pooled) | D |
| CBRE, JLL, Sightline market reports | Market context | Manual | Some gated | — | Proprietary | — | No | Context only; **no evidence rows** (CR-overall-45) | C |
| Wood Mackenzie / ACP *Making the Connection* exec. summary (Sept 2025, hosted by POWER) | Q2 2025 averages: power transformer ~128 wk, GSU ~143–144 wk, switchgear ~44 wk | Manual PDF | None (full report paid) | — | Copyrighted; numbers + short quote only; paid data rejected | Q2 2025 → outside 12-month window from July 2026 | Numbers only | J3 rows | R2 |
| Reuters (wire; republished by Kitco, 11 May and 9 Jul 2026) | WoodMac analyst: GSU > 160 wk (Q1 2026), HV breakers 125 wk (H2 2025); PwC "up to four years" (no as-of) | Manual | None | — | Copyrighted news; no automated scraping; numbers + short quote | Event-driven | Numbers only | J3 rows (R3), J5 events (T4B) | R3 |
| Schneider Electric US *Lead Time Guide* (monthly; Nov 2026 edition published 3 Nov 2026) | Maker averages in weeks: switchboards 18–34, busway I-Line II 24, plug-in units 40, MV systems 15–>40, LV dry-type transformers 4–9; "based on release to manufacturing" | Manual PDF | None | — | se.com terms (updated 2014): reproduction only for personal, non-commercial use; linking restricted. **Manual, numbers-only, `TERMS_RESTRICTED`** | Schneider products only; monthly | Numbers only | J3 rows (M) | M |
| Terrapin Construction Group pages (switchgear/transformer/generator, updated Nov 2026; chillers, 8 Nov 2026) | Contractor planning ranges by class and size; chillers "from released PO with approved submittals to shipment" | Scrape (HTML) | None | — | © 2026 notice, no terms page found; publishes an LLMs.txt (not a licence). Treat as numbers + short quote | Broad, monthly-ish; marketing content, internal inconsistencies | Numbers + hash | J3 rows (R4) | R4 |
| Energy Solutions Intelligence, generator backlogs page (1 Nov 2026, updated 24 Nov 2026) | Generator ranges by size class, "PO to Site IST Acceptance"; OEM tables without per-row citations | Scrape (HTML) | None | — | Terms not checked [Open]; numbers + short quote | Q3 2026 data; internally inconsistent | Numbers + hash | J3 rows (R4) | R4 |
| VAWN Electrical Equipment Lead Time Index (updated 13 Aug 2026) | Aggregated rows (WoodMac Q2 2025, NEMA, Siemens CompAS busway 27 wk etc.); explicitly carries forward old figures | Scrape (HTML) | None | — | Terms not checked [Open] | Aggregator; no clock definitions | Numbers + hash | J3 rows (R4, dedupe) | R4 |
| POWER Magazine (2 Jan 2026), Foley & Lardner (3 Sept 2026), Bisnow (25 Oct 2026), Giga Energy (13 Aug 2026), NextMSC (5 Oct 2026), IndustrialSage (1 Sept 2026) | Reposts and panel remarks; clock-start variety examples | Scrape (HTML) | None | — | Copyrighted; numbers + short quote | 2026 | Numbers + hash | J3 rows (R3/R4, dedupe tests) | R3–R4 |
| Maker terms of sale: Eaton SP 25-000 (2021), ABB General T&Cs 01-2026 | Clock conventions (FOB/FCA point of shipment, 30-day drawing return, witness test +1 week) | Manual PDF | None | — | Public commercial terms; used for conventions only, never as rows | Stable | Yes (hash) | Clock map (§S.6), stage defaults | — |
| US Census Bureau M3 survey (api.census.gov) | Unfilled orders and shipments for electrical-equipment manufacturing (order-queue pressure, **not** lead time) | API | Key optional (form offered) | Not published; access may be limited or blocked for abuse | Public domain; API terms ask for the notice "uses the Census Bureau Data API but is not endorsed or certified by the Census Bureau" | Monthly, national | Yes (series CSV) | T4B market driver note only (A2-C6) [Could] | R1 (driver only) |
| Bid quotes and attached quotes (Amber documents) | Item-specific quotes | Findings store | Scope-locked | — | Synthetic or public in this project | Per package | Yes | J2 | Q |
| Client PO / delivery history (Kaya data adapter) | Resolved orders for B1, Model M and calibration | Adapter | Client auth | — | Client-owned; not available in the hackathon | — | Yes | Should path | T3 |
| Expert estimates | P10/P50/P90 via `suite.record_decision` | Console form | Named human | — | Internal | Per class | Yes | Pool (X) | X |

**Terms gate (`sources.yaml`, §2.15 B).** Every source carries `terms_url`, `terms_checked_at`, `automation_allowed`, `storage_allowed` (none | transient | snapshot), `benchmark_allowed` and `attribution`; the FetchProvider enforces them in code.

| Source | automation_allowed | storage_allowed | benchmark_allowed |
|---|---|---|---|
| CRS, GAO, DOE, NIAC draft (US government works) | true | snapshot | true |
| NLR report | false (manual) | snapshot | true [Open: reuse notice] |
| WoodMac exec. summary, Reuters, POWER, Foley, Bisnow, Giga Energy, NextMSC, IndustrialSage | false (manual) | snapshot (numbers + ≤ 15-word quote + hash only) | true (numbers only) |
| Schneider *Lead Time Guide* | false (manual) | snapshot (numbers + hash only; TERMS_RESTRICTED) | true (numbers only) |
| Terrapin, Energy Solutions, VAWN, DistroForge | true (robots.txt honoured) | snapshot (numbers + quote + hash) | true |
| Census M3 API | true | snapshot | true (attribution notice) |
| Brave Search (discovery only, if used) | true | transient | false |
| CBRE, JLL, Sightline | false | none | false |

Snapshots are WARC 1.1 files written with warcio (Apache-2.0), with digests; `Snapshot.manifest` references the WARC records and each EvidenceRow's evidence points at its `FetchReceipt` (`warc_record_id`) and a `WEB-<hash>` document_id (§2.15 A, CR-overall-05).

**Search APIs.** lead_time does not search at run time; it fetches registry sources only. If Arya uses a search API to *discover* candidate pages, the hits are transient (e.g. Brave's terms forbid storing results or using them to benchmark AI): the page is re-fetched from the original publisher, and only that publisher page is snapshotted and cited.

### Libraries and repositories

| Need | Chosen | Licence; latest release (PyPI) | Alternatives rejected (reason) |
|---|---|---|---|
| Pools, bisection, bootstrap, Wilson | numpy + scipy (in stack) | BSD-3; numpy 2.5.5 (Nov 2026), scipy 1.18.1 (Aug 2026) | Custom stats library (no need) |
| Interval score, pinball, CRPS cross-check in eval | `scoringrules` | Apache-2.0; 0.12.0 (Nov 2026) | `properscoring` (Apache, last release 2015: unmaintained) |
| Conformal intervals (Should; history N ≥ 30) | Own CQR (~50 LOC) with MAPIE as the reference implementation | MAPIE BSD-3-Clause; 1.6.0 (Oct 2026) | LeadTime-ICL-style models (preprint, no data) |
| Quantile model M (Should) | scikit-learn `GradientBoostingRegressor(loss="quantile")` | BSD-3; 1.9.1 (Sept 2026) | LightGBM (extra native dep in the private image) |
| Working-day calendars (`lt_dates`) | `holidays` | MIT; 0.109 (Nov 2026) | `workalendar` (MIT, last release Jan 2023: stale) |
| Web text | httpx + trafilatura ≥ 1.8 (locked, CR-overall-05) | BSD-3 (0.28.1, Aug 2026); Apache-2.0 (2.4.0, Nov 2026) | Headless browser (egress surface, weight) |
| Offline snapshot format | warcio (WARC 1.1) | Apache-2.0 | pywb (GPL, rejected by CR-overall-03) |
| Model client | plain `openai` SDK via `core/llm` (CR-overall-11) | Apache-2.0 | LiteLLM (banned, CR-overall-10) |
| Quantity spotting in row text (optional pre-filter; the model still proposes and code verifies) | `quantulum3` | MIT; 0.10.0 (Mar 2026) | Regex only (misses "60+ weeks" variants; kept as a fallback) |
| Fuzzy class / publisher matching | rapidfuzz (in stack) | MIT; 3.14.6 (Aug 2026) | — |
| PDF text for quotes | Suite parser (pdfplumber, MIT) | — | PyMuPDF (AGPL-3.0 or commercial: licence) |
| Expert elicitation | Own 3-quantile form + piecewise-uniform conversion | — | SHELF R package 1.13.0 (GPL-2 \| GPL-3; R runtime in the image; overkill for one expert). We follow its protocol only |

Telemetry is off in every library and tool used here (CR-overall-04). GitHub maintenance could not be checked from this session (repository API access was not enabled), so maintenance status comes from PyPI release dates.

---

## §S.13 — Reconciliation With Teammate Design

| Arya's design | Decision | Why |
|---|---|---|
| Range in days between two named events; milestone codes | **Kept**; days canonical (`p50_days`, `p80_days`, `milestone_pair`), weeks derived | Yash's schedule_risk and the reviewer compare on these keys |
| Evidence tiers T1–T5, never blended | **Kept, T4 split** into T4A reference rows (numeric, pooled as prior) and T4B market events (driver only); stored as `EvidenceRow.tier` (LeadTimeTier), mapped onto the locked `evidence.side`/`evidence.tier` registries (§S.6) | The research method pools analyst/trade ranges numerically; Arya's "never a number" rule still holds for event news (A2-C6) |
| A2-H2 "no evidence in T1, T2 or T3" | **Widened** to include T4A rows and X expert estimates; A2-H4 keeps Arya's "prior, uncalibrated; no date conversion" for T2/T4A-only cases | DOC1 F7 requires evidence-pooled reference ranges; A2-H4 keeps her safeguard |
| B0 carry quote forward; always shown | **Kept**, plus B0c (category median) for no-quote cases | Without a quote B0 is undefined; Arya's eval names a category median |
| B1 quote ratio, B2 pooled prior, Model M, CQR/ACI calibration | **Kept as Should**, gated by N ≥ 30 resolved orders | No public item-level history exists; client PO history is the only route |
| Evidence confidence vs calibrated interval, never merged | **Kept** | DOC2-overall §2.5 / §2.13 (CR lead_time-02) |
| Rules A2-H1..H8, A2-C1..C6 | **Kept verbatim IDs**; added LT-01..LT-20 for fetch-verify, freshness, clock, Incoterm end event, dedupe, attribution, pool method, follow-up runs | The research method needs code gates Arya did not specify |
| Status names OK / INSUFFICIENT_EVIDENCE / PARTIAL | Mapped to suite statuses (complete, abstained + INSUFFICIENT_EVIDENCE, partial) | DOC2-overall §2.5 |
| `lead_time.estimate` tool name; `destination` field | Renamed `lead_time.estimate_lead_time`; `ship_to_region` | Locked naming (§2.13); `Item.ship_to_region` (§2.6) |
| "Evidence gaps" list | Became registry `open_items[]` (EVIDENCE_INSUFFICIENT, EXPERT_ESTIMATE_NEEDED, …) | §2.13 registry |
| Research: confidence high only with quote + ≥2 agreeing sources; low if <2, >9 months, R4 only | **Kept** as rubric | G6 D5 step 6 |
| Research: chillers and busway have no public anchor | **Updated**: chillers have R4 planning ranges (Terrapin Nov 2026; Bisnow panel Oct 2026); busway has a maker guide (Schneider Nov 2026, rank M). Both stay low confidence + elicitation | New research (26 Nov) |
| Research method: "rank-weighted mixture" | **Extended**: linear pool and quantile average both computed; choice frozen on dev (LT-15) | C20 literature |

---

## §S.14 — Open Questions

### Change requests

CR-lead_time-01, -02 and -03 were **accepted** in DOC2-overall §2.13 and are applied in this text: EvidenceRow fields (§S.6), `confidence.interval` fields (§S.2), and the HumanDecision kinds `expert_lead_time_estimate`, `milestone_pair` and `quote_scenario_choice` (§S.4, §S.6, §S.7). They are kept here for the record.

```
CR-lead_time-01  [ACCEPTED, DOC2-overall v1.1 §2.13]
Change: Extend EvidenceRow (§2.6) with original_source_key, original_source_name, publisher,
        as_of_start/as_of_end (replacing as_of_period), retrieved_at, page_quote, size_band,
        construction, point_value, open_ended, clock_end_event, clock_phrase_quote, tier,
        verified, verifier_log, snapshot_id.
Reason: Freshness by observation date, repost dedupe (LT-11), clock normalisation (LT-03) and
        fetch-then-verify (LT-01) need these fields.
Affects: lead_time, schedule_risk (reads), generator, eval, Arya's registry format.
```
```
CR-lead_time-02  [ACCEPTED, merged with schedule_risk-03]
Change: confidence.interval = {p10?, p50, p80, unit, level, method, calibrated,
        calibration_reason?, n_comparable?, coverage_last_checked?}.
Reason: Arya's calibration reporting; schedule_risk needs P10 for best case.
Affects: lead_time, schedule_risk, UI.
```
```
CR-lead_time-03  [ACCEPTED]
Change: HumanDecision.kind registry gains expert_lead_time_estimate (p10/p50/p90_weeks,
        class_key, milestone_pair, rationale), milestone_pair, quote_scenario_choice.
Reason: Expert elicitation and A2-H1/A2-C1 answers must be human-authored, hashed inputs.
Affects: coordinator, UI, lead_time.
```
```
CR-lead_time-04  [Accepted in DOC2-overall v1.3 §2.15 (A: interval.level)]
Change: Define confidence.interval.level as "nominal probability between the lower and
        upper bounds reported" (lead_time reports [p10, p80] → level 0.70), and require
        `method` to name the quantiles used (e.g. "q0.1-q0.8").
Reason: "level 0.8" is ambiguous for a [P10, P80] interval; schedule_risk fits a lognormal
        through P50/P80 and must not read level as central coverage.
Affects: lead_time, schedule_delivery_risk, reviewer (consistency checks), UI.
```
```
CR-lead_time-05  [Accepted in DOC2-overall v1.3 §2.15 (C: tool.call.result_summary)]
Change: RunEvent kind tool.call gains optional payload field result_summary (small JSON, IDs
        and enums only, e.g. {row_id, accepted, reject_reason}).
Reason: The lead-time console panel animates evidence-row acceptance live without fetching
        each tool result blob (§S.5 console subsection); useful to every specialist.
Affects: DOC2-overall §2.14 event model, all specialists (optional field), console.
```

### Literature questions (resolved with C20 and targeted search, 26 Nov)

| Question | Resolution |
|---|---|
| LIT-1: linear pool vs quantile averaging vs triangular fits | **Resolved** (C20). Lichtendahl, Grushka-Cockayne & Winkler 2013 (*Management Science* 59(7):1594–1611; citation opened): same mean, the quantile average is always sharper, and it outperformed probability averaging on SPF data. Ranjan & Gneiting 2010: linear pools of distinct calibrated forecasts are uncalibrated. Busetti 2017: quantile aggregation is better with biased sources. Taylor & Meng 2025: an empirical question. → compute both, choose on dev by interval score with a P80-coverage guard (LT-15); linear pool is the default. Triangular fits are not used (no source gives a mode) |
| LIT-2: elicitation format and seed questions | **Open.** C20 does not cover it. v1 keeps the SHELF quantile method (P10/P50/P90) with one expert and no seed questions; the eval reports expert-case coverage separately. The lead may run a Consensus query on "quantile vs roulette elicitation calibration single expert" |
| LIT-3: small-sample interval evaluation beyond Wilson | **Resolved.** Use the interval score (Gneiting & Raftery 2007, proper scoring rule; formula opened via the scoringutils reference) and pinball loss, with case-clustered paired bootstrap for differences; Wilson only for coverage proportions (§S.10) |

### Remaining open items

- [VERIFY] Figueroa-Baltazar, Chau & Marchiori, "Investigating Switchgear Delays in Electrical Construction Using AI Text Mining", CRC 2026 Vol. 1 p. 157 (paper confirmed in the proceedings table of contents). The figures (18–20 → 53–71 → 52–64 wk) are abstract-level only; the full text is paywalled (ASCE). Fallback: cite as a method precedent; no row enters the snapshot until Arya reads the full text.
- [Open] NLR report reuse notice; Energy Solutions and VAWN terms pages (Arya, before snapshot freeze). Fallback: numbers-only storage.
- [Open] Census M3 category code for the electrical-equipment driver (Could; Arya picks it from the M3 category list).
- [Open] Expert weight X = 0.6 and rank weights: no public default; ablation A-LT3.
- [Open] Domestic freight stage default (7 d) and open-end factor (1.2): no public default; tune on Arya's quotes.

### Revision log v1.1 (26 Nov 2026)

**What changed and why**
- Header: naming locked per §2.13 (`lead_time_prediction`, `lead_time.`, `specialists/lead_time/`, `amber-lead-time`); conforms to DOC2-overall v1.2; BYOK role aliases stated; no provider-specific features (quote-first extraction replaces provider citations).
- §S.2: task fields aligned with counterparts (`ship_to_region`, `bid_delivery_claim` with bid_leveling's C-DEL enum, `maker_evidence_refs[]`, `accept_default_milestones`, `equipment_class` optional with `product_id`). Value fields made a typed table; canonical keys `p50_days`, `p80_days`, `milestone_pair` declared; weeks fields derived. `confidence.interval` per CR-02 (with `n_comparable`, `coverage_last_checked`, `method` enum). Evidence side/tier per the locked registries.
- §S.2 example rewritten: status `complete` (it was wrongly `needs_human` with a non-blocking open item), registry reason code `DOCUMENT_MISSING` (was a rule ID), handoff `target_specialist`/`tool` fixed (`schedule_risk.assess_delivery_risk`, reason `LT-HO-1`), stage sum and dates recomputed (456 d / 519 d), `evidence[]` added. JSON validated.
- §S.3: J10/J11 added; tool list adds `lt_check_quote`; quote-first + phrase-only clock reading; A9 design with C18 process and cost metrics and a decision rule.
- §S.4: rule pack rewritten with registry reason codes and a basis for every threshold ("no public default" where none exists). New LT-15 (pool method, C20), LT-16 (Incoterm end event), LT-17 (attribution conflict), LT-18 (internal inconsistency), LT-19 (days ARO), LT-20 (schedule_risk requests only as follow-up runs). Rank M (maker guide) added. Method: both pools with formulas and the dev selection rule. Stage defaults sourced (approval 22 d via Alves/SR-14; 30-day drawing return and witness test +1 week from Eaton SP 25-000; import shipping from SeaRates, R4). A2-H4 restored to Arya's "no date conversion".
- §S.5: Mermaid rewritten with quoted labels and unique IDs (the old one had unquoted colons, slashes and parentheses); new branches for LT-17, LT-20, budget and A2-H5. Added "Console panel & observability (v1.2)".
- §S.6: tier → registry mapping; clock-phrase map with sources (ARO, release to manufacturing, FCA/FOB, IST acceptance, order-to-receipt); size bands corrected from the opened Terrapin table (5/15 kV metal-enclosed 52–72 wk and 15/27 kV metal-clad 60–80 wk; v1.0 had merged them); EvidenceRow full field list per CR-01; expert conversion rewritten (the v1.0 text was garbled).
- §S.7: received and sent tables now carry the counterparts' exact field names; schedule_risk inbound is follow-up only; LT-HO-n IDs; days/weeks unit note.
- §S.8 and §S.11 expanded (routing per step, token/call/cost/latency estimates, degradation order; local-model degradation, `capability_downgrade`, `reviewer_same_family`, expected abstention rise, MODEL_UNAVAILABLE, OFFLINE behaviour).
- §S.9: edge cases refreshed with 2026 sources (Reuters Q1 2026 GSU, NLR May 2026, Schneider Nov 2026 guide, Energy Solutions page).
- §S.10: formulas, family × split counts (40/50/15/15), adversarial and OOD composition, generator with planted source bias, ablations A0/A1/A2/A9 + A-LT1..4.
- §S.12: data-source table (access, key, limits, terms, coverage, snapshot feasibility, step, rank) and library table with licences and PyPI release dates.
- §S.13, §S.15 updated.
- Peer notes applied: product_discovery `delivery_claim_flag` accepted in `quote_refs[]` but reclassified T2; omitted `milestones` → A2-H1, not SCHEMA_INVALID; ARO = PO_PLACED mapping agreed with bid_leveling (check_quote field names confirmed: `item.bid_delivery_claim`, `quote_ref`, `milestones`); fetch receipts via the shared `FetchReceipt` / `evidence.fetch_receipt_id` (CR-vendor_discovery-05); canonical keys `p50_days`/`p80_days` + `milestone_pair` confirmed for the reviewer; search hits transient, re-fetch from the publisher (Brave terms).

**[VERIFY]/[TODO] resolved**: ARO conventions (Law Insider, Eaton, ABB terms); NLR 30–36 months (primary opened: NLR/TP-5700-96742, May 2026; the figure is GAO 2023 "from purchase order to receipt"); manufacturer clock conventions (Schneider guide, Eaton SP 25-000, ABB 01-2026); SHELF licence (GPL-2 | GPL-3, CRAN 1.13.0); MAPIE licence (BSD-3-Clause, 1.6.0); Lichtendahl 2013 citation; busway TODO (Schneider guide); TODO stage defaults (FAT and import sourced; freight, slip, expert weight and open-end factor marked "no public default").
**Remaining**: one [VERIFY] (Figueroa-Baltazar full text, paywalled); [Open] items above.
**Counts**: [VERIFY] 9 → 1; [TODO] 4 → 0.

**Counterpart changes needed** (for the lead to propagate; other docs not edited)
1. DOC2-schedule_delivery_risk §S.7 "Received lead_time → us": read the canonical `p50_days`/`p80_days` + `milestone_pair` (weeks are derived), plus `p10_days`; its `get_lead_time` LeadTimeView (§S.3) says "P50/P80 weeks" → align. Also its §S.7 "Sent us → lead_time" must be marked follow-up only (`mode: follow_up`, LT-20), and should add `equipment_class`, `rating` and the milestone pair if known (otherwise A2-H3/A2-H1 pause).
2. DOC2-schedule_delivery_risk SR-15 / interval reading: CR-lead_time-04 (`level` = 0.70 for [P10, P80]).
3. DOC2-product_discovery §S.7 PD-HO-2: rename `destination_region` → `ship_to_region`; send `accept_default_milestones: true` instead of an implicit "lead_time Config" default; `maker_leadtime_evidence_id` → `maker_evidence_refs[]`.
4. DOC2-bid_leveling §S.7 lead_time row: no change in fields; confirm that the delivery quote locator is an `evidence_id` and that `valid_until_date` is readable on the same finding.
5. DOC2-vendor_subcontractor_discovery §S.7 "lead_time → vendor_discovery": field names match (company_ids[] + evidence IDs, item class, region); state the target tool `vendor_discovery.find_vendors`.
6. DOC2-reviewer_challenger §S.6 consistency registry: key on `p50_days`/`p80_days` + `milestone_pair` (the `lead_time_p*_weeks` keys stay as derived aliases).

### Revision log v1.1.1 (propagation, 27 Nov 2026)

- Header → Version 1.1.1 · conforms to DOC2-overall v1.3.
- `ship_to_region` is now the `Region` type {postal_code?, iso_3166_2?, country}; free text rejected; example updated.
- `EquipmentClass` renamed `EquipmentSubclass`; the coarse §2.15 A `equipment_class` is what seams carry; mapping table added (§S.6; busway and liquid-filled transformers → `other`; `crah` subclass added); J1 and A2-H3 reworded; class key built from the subclass.
- Schedule handoff confirmed: `schedule_risk.assess_delivery_risk`, task {items:[{item_id, lead_time_result_id}]} (already so in v1.1).
- `subject_key` on findings; `interval.level` required; `FetchReceipt` + `WEB-` document IDs in the example and §S.12.
- R4 anchors (CR-overall-45): WoodMac/ACP Q2 2025 named as anchor; DOE Jul 2024 report to Congress added (R1, history/backtest); rank D (draft, never pooled) and C (context only: CBRE, JLL, Sightline) added; NIAC Jun 2024 DRAFT "2 to 41 years" is a planted adversarial case (adversarial split still 15).
- §S.12: `sources.yaml` terms-gate table (automation/storage/benchmark), WARC 1.1 via warcio, trafilatura ≥ 1.8, plain `openai` SDK, LiteLLM banned, telemetry off.
- §S.8: `checker` alias row (MiniCheck-Flan-T5-Large; Bespoke-MiniCheck-7B rejected). §S.11: suite-wide rules §2.15 E.
- Console: §2.15 C event names; CR-04/05 marked accepted.
- Open: the DOE Jul 2024 figure is taken as cited by NLR; Arya extracts the row from the primary PDF (the fetch was not possible this session).

---

## §S.15 — Sources

v1.0 rows retrieved 22 Nov 2026; new rows opened 26 Nov 2026. Rank as used by this specialist.

| Source | Supports | Rank |
|---|---|---|
| Wood Mackenzie / ACP, *Making the Connection* exec. summary, Sept 2025 — https://www.powermag.com/wp-content/uploads/2026/01/making-the-connection-executive-summary-september-2025.pdf | Q2 2025: power transformers ~128 wk, GSU ~143–144 wk, switchgear ~44 wk (via G6) | R2 (as-of Q2 2025) |
| CRS R48933, 23 Apr 2026 — https://www.everycrsreport.com/files/2026-04-23_R48933_e69524fc8f52951a242ed35c91713fade25fe8ac.html | Distribution transformers ~2 yr (2024) → ~30 wk (Q2 2025) (via G6) | R1 |
| Ramasamy, Cooperman, Jayswal & Seward, *Large Power Transformer Supply Chain Gap Analysis …: Supplemental Report*, NLR/TP-5700-96742, May 2026 — https://docs.nlr.gov/docs/fy26osti/96742.pdf | LPT 12–18 → 30–36 months PO to receipt (citing GAO 2023); WoodMac average 30 months H1 2025; bushings up to 130 wk (2025 interviews) | R1 (cited figures keep their original source key) |
| DOE, *Large Power Transformer Resilience* report to Congress, Jul 2024 — https://www.energy.gov/sites/default/files/2024-10/EXEC-2022-001242%20-%20Large%20Power%20Transformer%20Resilience%20Report%207-10-24.pdf | CR-overall-45 anchor; EHV up to 60 months (as cited by NLR 2026) | R1 |
| NIAC, *Addressing the Critical Shortage of Power Transformers…*, DRAFT, Jun 2024 — https://cisa.gov/sites/default/files/2024-06/DRAFT_NIAC_Addressing%20the%20Critical%20Shortage%20of%20Power%20Transformers%20to%20Ensure%20Reliability%20of%20the%20U.S.%20Grid_Report_06052024_508c.pdf | Planted adversarial case ("2 to 41 years"), per CR-overall-45 | D |
| GAO-23-106180 — https://www.gao.gov/products/gao-23-106180 | Original of the 30–36 month LPT figure (2023) | R1 |
| Reuters (K. Balaraman), 9 Jul 2026, via Kitco — https://www.kitco.com/news/off-the-wire/2026-07-09/us-power-companies-scramble-secure-equipment-surging-data-center | WoodMac analyst: GSU > 160 wk (Q1 2026) vs 143 wk (2024); HV breakers 125 wk (H2 2025); "initial order and its delivery" | R3 |
| Reuters, 11 May 2026, via Kitco — https://www.kitco.com/news/off-the-wire/2026-05-11/us-power-transformer-buyers-scramble-imports-factory-slots | PwC: transformer queues "up to four years" for some high-capacity units; no as-of, no clock | R3 (driver only) |
| Schneider Electric US, *Lead Time Guide*, Nov 2026 (published 3 Nov 2026) — https://download.se.com/files?p_Doc_Ref=Monthly_Lead | Busway I-Line II 24 wk, plug-in units 40; switchboards 18–34; MV systems 15–>40; "based on release to manufacturing"; "for pre-planning only" | M |
| Schneider Electric terms of use (updated 2014) — https://www.se.com/us/en/about-us/legal/terms-of-use.jsp | Reproduction limited to personal non-commercial use → numbers-only storage | — |
| Eaton Selling Policy 25-000 (eff. 1 Sept 2021) — https://www.eaton.com/content/dam/eaton/company/partnering-with-eaton/selling-policies/sp03000001e.pdf | FOB point of shipment; approval drawings returned within 30 days; witness tests add one week to shipping date | — (conventions) |
| ABB Electrification US, General Terms and Conditions of Sale 01-2026 — https://electrification.us.abb.com/terms-sale | FCA point of shipment (Incoterms 2020); dates contingent on purchaser approvals; proposals expire after 30 days | — (conventions) |
| Law Insider, "Days ARO" definitions — https://www.lawinsider.com/dictionary/days-aro | ARO = after receipt of order; day type often unstated | — (conventions) |
| Terrapin CG, switchgear/transformer/generator lead times 2026 (updated Nov 2026) — https://terrapincg.com/news/switchgear-transformer-generator-lead-times-2026 | MV swgr 5/15 kV metal-enclosed 52–72 wk, 15/27 kV metal-clad 60–80, 38 kV 78–104 (custom 38/69 kV 96–120 in FAQ); pad-mount 40–65; substation 75–110; GSU 100–150+; diesel 1.5–3 MW 50–78, 3+ MW 90–110; UPS static 30–48, modular 40–60, rotary 60–80+; ATS 24–40; "from order" | R4 |
| Terrapin CG, data center chiller lead times 2026 (8 Nov 2026) — https://terrapincg.com/news/data-center-chiller-cost-lead-times-2026 | Chiller planning ranges 16–60+ wk by type/tonnage; "from released PO with approved submittals"; internal inconsistencies | R4 |
| Energy Solutions Intelligence, generator backlogs (1 Nov 2026, upd. 24 Nov 2026) — https://energy-solutions.co/supply-chain/ai-data-centers/data-center-backup-generator-backlogs-lead-times | Generator ranges by size, "PO to Site IST Acceptance"; internal inconsistencies | R4 |
| VAWN Electrical Equipment Lead Time Index (upd. 13 Aug 2026) — https://usevawn.com/resources/electrical-equipment-lead-times/ | Aggregated rows incl. busway 27 wk (Siemens CompAS); carries forward Q2 2025 figures | R4 |
| DistroForge, transformer procurement 2026 — https://distroforge.com/blog/transformer-procurement-2026/ | Attribution/date conflicts (143 wk labelled 2024 and Q2 2025) — dedupe and LT-17 test case | R4 |
| SeaRates, shipping from South Korea to the US (undated) — https://www.searates.com/blog/post/the-complete-guide-to-shipping-from-south-korea-to-the-us | FCL port-to-port 16–40 d; door-to-door 50–53 d (import stage default) | R4 |
| POWER Magazine, 2 Jan 2026 — https://powermag.com/transformers-in-2026-shortage-scramble-or-self-inflicted-crisis/ | Broker claim 12–14 months "after drawing approval" (via G6) | R3 |
| Foley & Lardner, 3 Sept 2026 — https://www.foley.com/insights/publications/2026/09/the-grids-bottleneck-isnt-just-money-its-materials/ | Reposts WoodMac Q2 2025 and Terrapin ranges | R3 (dedupe) |
| IndustrialSage, 1 Sept 2026 — https://www.industrialsage.com/switchgear-lead-times-2026/ | Reposts Terrapin table | R4 (dedupe) |
| NextMSC, 5 Oct 2026 — https://www.nextmsc.com/industry-deep-dive/us-transformer-switchgear-prices-lead-times-2026 | Attribution conflict on 120–210 wk | R4 |
| Bisnow, 25 Oct 2026 — https://www.bisnow.com/news/national/data-center-development/ai-boom-keeps-data-center-supply-chains-stretched-to-the-breaking-point | Panel: chillers, switchgear, UPS 12–18 months; generators > 1 year | R4 |
| Giga Energy blog, 13 Aug 2026 — https://www.gigaenergy.com/blog/lead-time-delays-for-data-centers | Reposts WoodMac; switchboards ~52 wk | R4 |
| Figueroa-Baltazar, Chau & Marchiori, CRC 2026 Vol. 1 p. 157 — TOC https://www.proceedings.com/content/086/086588webtoc.pdf ; abstract via Consensus C09 https://consensus.app/papers/details/w:75c5398d-2fbf-4cc9-bfee-ab41c437952f/ | Switchgear series (abstract only); method precedent | R2 [VERIFY] |
| US Census Bureau API terms — https://www.census.gov/data/developers/about/terms-of-service.html | Attribution notice; access limits | — |
| SHELF on CRAN (1.13.0, 4 Apr 2026, GPL-2 \| GPL-3) — https://cran.r-project.org/web/packages/SHELF/index.html | Quantile elicitation protocol; licence | — |
| Lichtendahl, Grushka-Cockayne & Winkler 2013, *Mgmt Sci* 59(7) — https://ideas.repec.org/a/inm/ormnsc/v59y2013i7p1594-1611.html | Quantile average sharper; beat probability averaging on SPF | — |
| C20 (Consensus): Taylor & Meng 2025 https://consensus.app/papers/details/w:d583c1eb-3214-41d5-8aa5-fc2e84406858/ ; Schulz & Lerch 2026 https://consensus.app/papers/details/w:6fe61325-a1f4-4a2c-993c-60ff61a7c6f0/ ; Ranjan & Gneiting 2010 https://consensus.app/papers/details/w:08917104-ab29-4a30-8409-4eb86eca1b46/ ; Busetti 2017 https://consensus.app/papers/details/w:46ba830b-74dc-4462-8c76-76d4522ee626/ | Pooling choice (LT-15) | — |
| C18 (Consensus): Kulkarni et al. 2026 https://consensus.app/papers/details/w:74a1085c-cd56-47dd-b9e3-3c4205edb2dc/ ; Zhang et al. 2026 https://consensus.app/papers/details/w:9bea87ad-e078-4493-ad7c-174483fd1b76/ | A9 design | — |
| C19 (Consensus): Qazi et al. 2026 https://consensus.app/papers/details/w:63fda7cb-88dc-4088-b5a0-2fde64b2a8a9/ ; MiniCheck https://consensus.app/papers/details/w:991ecd09-97df-46a1-986e-19f38a7a78c2/ | Private mode: no verbalised confidence; small checker option | — |
| C14 (Consensus): Mekala et al. 2025 https://consensus.app/papers/details/w:1ea9ef96-cb7f-4303-9d6e-bc90b8019ac8/ | 4-bit long-context risk | — |
| Gneiting & Raftery 2007, JASA 102(477); formula via scoringutils docs — https://search.r-project.org/CRAN/refmans/scoringutils/html/interval_score.html | Interval score | — |
| Flyvbjerg 2006 (via G6 5.8) | Reference-class forecasting | — |
| Angelopoulos & Bates https://arxiv.org/abs/2107.07511; Romano et al. https://arxiv.org/abs/1905.03222; Gibbs & Candès https://arxiv.org/abs/2106.00170 (via Arya) | Conformal/CQR/ACI (Should path) | — |
| PyPI project pages (mapie, scoringrules, holidays, trafilatura, scikit-learn, quantulum3, workalendar, properscoring, pymupdf), checked 26 Nov 2026 | Licences and release dates in §S.12 | — |
| Arya design (22 Nov 2026); Yash design (SR-6, SR-7, lead-time seam); DOC1 v1.1 §1.2 F7; DOC2-overall v1.2 §2.3–2.8, §2.13, §2.14; counterpart DOC2s (§S.2/§S.7); synthesis §4.4, §6 | Rules, contract, eval sizes, seams | — |
