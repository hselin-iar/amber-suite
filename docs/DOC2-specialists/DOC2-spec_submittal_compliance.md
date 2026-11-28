# DOC 2 — spec_submittal_compliance (Spec & Submittal Compliance)

Project: Amber Specialist Suite · Specialist tier **T1 (deepest)** · Version 1.1.1 · 27 Nov 2026 · conforms to DOC2-overall v1.3
Conforms to: DOC1 v1.1 (F5), DOC2-overall v1.3 (§2.3–§2.8, §2.11, §2.13 naming/CRs/registries/follow-up runs/model providers, §2.14 console, §2.15 shared types, registries, events, stack and R4 data rules). Domain owner design: Yash ("Agent 3: Spec and submittal compliance", rules SC-1..SC-9). Rule IDs SC-1..SC-9 are kept unchanged; new rules start at SC-10. Handoff reason codes use the prefix `SC-HO-`.
Labels: **Sourced** (cited in §S.15), **Proposed** (our design), **Config** (tunable default), **Open** (undecided), **Hard gate** (no config or prompt can override). [VERIFY] is kept only where a fact cannot be confirmed from public sources; each says why and gives a fallback. All examples are **SYNTHETIC**: projects, makers, models and figures are fictional.
Models: the team has no Claude API. All cloud models are bring-your-own-key behind the provider-agnostic gateway and are named here only by role alias {`small`, `mid`, `strong`, `reviewer`, `vlm`} (DOC2-overall §2.13 "Model providers"). No step depends on a provider-specific feature.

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

**Question answered:** "Does this supplier document set meet the specification, requirement by requirement, and where it does not, is the difference declared, missing or unassessable?"
**Human who signs:** design reviewer / submittal reviewer; safety, listing, code and professional-judgment items go to the **design professional of record** (EOR/AOR). Specialist id `spec_submittal_compliance`; MCP server `amber-compliance`; tool prefix `compliance.`; code folder `specialists/compliance/`.

| Owns (Proposed) | Never does (Hard gate) |
|---|---|
| Building a **requirement set** of atomic requirement records from spec Part 1/Part 2 (Part 3 field tests as informational), drawing equipment schedules, and addenda, each with its locator | Approve, reject, stamp, issue a disposition, waive a requirement, accept a substitution or or-equal (SC-9) |
| Extracting **supplier claims** from datasheets, test reports, certificates, shop drawings, design data and warranties, each with a locator and document-type rank | Make professional engineering judgments (structural, life safety, code adequacy, coordination studies) |
| A **verdict per requirement × offered item**: `compliant`, `deviation_declared`, `deviation_undisclosed`, `missing_evidence`, `conflicting_evidence`, `cannot_assess` | Treat marketing text, cover letters, unsigned notes, "meets or exceeds" without values, or prior-project approvals as evidence (SC-6) |
| **Package checks**: required submittal items present (from the Part 1 SD list), contractor review evidence present, deviations declared in writing | Guess a model number, rating, unit, test condition or standard edition the page does not state |
| Draft **RFIs** (to the design team) and **supplier questions** (for a human to send) | Judge conformance to a referenced standard whose text it does not hold (SC-5) |
| Optional suggested disposition vocabulary (Config, **off** by default), shown as a suggestion only | Edit the spec, the submittal, or the submittal register; contact anyone |
| Handoff requests to `schedule_delivery_risk` for revise-and-resubmit (R&R) risk; follow-up-run requests to `product_discovery` for alternatives after a deviation | Read or emit bid prices (CG-1); rank vendors or products; search the web or crawl manufacturer sites (compliance has no fetch tool). Datasheets are **user-supplied only** (CR-overall-40); `WEB-` pages fetched by product_discovery under its terms gate are accepted as registered documents |

**Sourced basis.** CSI SectionFormat: Part 1 General (administrative, incl. submittals), Part 2 Products, Part 3 Execution (WBDG SpecsIntact). UFGS 01 33 00 defines SD-01..SD-11 and "G" (Government approval) and says variations must be pointed out at submission, with unnoted variations liable to rejection. FAR 52.236-21: (a) specs govern drawings; (e) contractor reviews submittals and approval does not relieve it; (f) variations described in writing at submission. NIH TB (Aug 2024): review is not approval, approval wording shifts risk. `compliant` in this suite therefore means only "both sides cited and the value satisfies the operator under matching conditions" (DOC2-overall §2.5). Lit basis for running this check before submission: Pestana & Alves 2012 found that submittals pre-reviewed by the GC with suppliers before going to the A/E had higher success rates, and Alves et al. 2016 found only about one in five submittals approved as submitted (C24).

---

## §S.2 — Tool Surface

MCP server `amber-compliance`; HTTP `POST /v1/spec_submittal_compliance/{tool}` is served by the same Pydantic models. Three workflow-level tools plus the shared tools (`get_result`, `check_freshness`, `list_dependents`, `get_job`). All use the `amber.handoff` v1 request/envelope (DOC2-overall §2.5); only `task` and finding `values[]` are specialist-specific. Inputs are strict (`additionalProperties: false`); outputs are not.

| Tool | When to use (summary for Amber) | When not | Typical caller |
|---|---|---|---|
| `compliance.build_requirement_set` | Turn spec sections, drawing schedules and addenda into a cached, versioned requirement set (findings of type `requirement_record`), with ambiguities, conflicts and RFI drafts | To check a product (use the check tools) | Amber, coordinator (before any check), product_discovery reads the result by ID |
| `compliance.check_submittal` | A submittal package (datasheets, shop drawings, test reports, certificates, transmittal) against a requirement set: verdicts, package checks, RFIs and supplier questions | A single product with no package context | Amber, coordinator; schedule_delivery_risk (follow-up run only) |
| `compliance.check_candidate` | One product (bid alternate, discovery candidate, mitigation candidate) against a requirement set: verdicts only, no package checks | Package completeness questions | bid_leveling, product_discovery, schedule_delivery_risk (follow-up run only) |

If a check tool receives `spec_document_ids` instead of `requirement_set_id`, it builds the set first (same code path, counted in the budget). If neither is present → `error SCHEMA_INVALID`.

### Task input schemas (inputs strict)

`compliance.build_requirement_set.task`:

| Field | Type / unit | Req. | Notes |
|---|---|---|---|
| `spec_document_ids` | string[] (≥1) | yes | Spec section PDFs (Amber-minted) |
| `spec_sections` | string[] | no | MasterFormat numbers as printed, e.g. `"26 32 15"`; restricts scope |
| `drawing_document_ids` | string[] | no | Sheets with equipment schedules / single-line diagrams |
| `addendum_document_ids` | string[] | no | Applied in `issue_date` order read from each addendum (SC-10) |
| `item_id` | string | no | Ties requirements to an item (e.g. generator set tag) |
| `equipment_class` | enum `generator_diesel \| ups_static \| switchgear_lv \| switchboard \| switchgear_mv \| ats \| chiller \| crah \| transformer_dry \| other` | yes | Shared coarse enum owned by DOC3-overall (§2.15 A; CR-compliance-05 accepted); selects the dictionary slice and must-check list |
| `include_part3` | bool, default false | no | Part 3 field-test requirements recorded as `informational` |

There is no precedence field in any task: precedence comes only from the jurisdiction profile's `document_precedence` block (CR-compliance-02, accepted; SC-3).

`compliance.check_submittal.task`:

| Field | Type / unit | Req. | Notes |
|---|---|---|---|
| `submittal_id` | string | yes | Register number as printed, e.g. `"26 32 15-03"` |
| `submittal_revision` | string | yes | e.g. `"rev B"` |
| `submittal_document_ids` | string[] (≥1) | yes | All package files. In a follow-up run requested by schedule_delivery_risk the coordinator fills it from Document rows with `doc_type` SD-* registered for the item; if none exist → `abstained INSUFFICIENT_EVIDENCE` with a `DOCUMENT_MISSING` open item |
| `transmittal_document_id` | string | no | Cover/transmittal holding the variation list and the contractor review stamp |
| `requirement_set_id` | string | one of | From `build_requirement_set` |
| `spec_document_ids` (+ `spec_sections`, `drawing_document_ids`, `addendum_document_ids`, `equipment_class`) | as build task | one of | Inline build when no set exists |
| `offered_items` | array of {`item_id`: string, `tag`?: string, `quantity`?: int (each)} (≥1) | yes | Which item(s) the package covers |
| `review_due_date` | date (ISO 8601) | no | Passed through to schedule_delivery_risk |
| `long_lead` | bool, default false | no | If true, findings feed SC-HO-1 |
| `suggest_disposition` | bool, default false | no | Config-gated; the profile may forbid; output is a suggestion label only (SC-9) |
| `request_alternatives` | bool, default true | no | A deviation or must-check `missing_evidence` emits SC-HO-2 as a follow-up-run request to product_discovery (operator-gated); `false` suppresses the request for this call |

`compliance.check_candidate.task`:

| Field | Type / unit | Req. | Notes |
|---|---|---|---|
| `requirement_set_id` | string | one of | Compliance-owned. A product_discovery *requirement result* is not accepted in its place: compliance never reuses another specialist's extraction |
| `spec_document_ids` (+ build fields) | as build task | one of | Inline build |
| `item_id` | string | no | Amber item the candidate is offered for; when absent, verdicts apply to every `applies_to` scope of the requirement set and SC-HO-1 is not emitted |
| `candidate_document_ids` | string[] (≥1) | yes | Datasheets, data sheets, certificates, test reports for the candidate (registered into the candidate's or bidder's scope). User-supplied documents, or `WEB-<hash>` documents (doc_type `web_page`) registered by the coordinator from a product_discovery fetch (§2.15 A); compliance never fetches |
| `product_id` / `product_version` | string / string | no | From product_discovery (maker + model + variant; version changes with a datasheet revision) |
| `product_ref` | {`document_id`, `locator`} | no | Offered model as read in a bid (bid_leveling); used for the identity check J6 |
| `bidder_scope_id` | string | no | Must equal the `scope_id` of every candidate document, else `blocked SCOPE_VIOLATION` |
| `declared_deviation_refs` | array of {`document_id`, `locator`} | no | Written deviations from a bid (Q-DEV) |
| `origin` | enum `bid_alternate \| discovery_candidate \| mitigation_candidate \| direct` | yes | Echoed into findings |
| `caller_finding_ids` | string[] | no | Caller's findings this check answers (e.g. product_discovery `matrix_result_id` findings, a bid line). Stored for linking (product_discovery `check_status`, CR-product_discovery-02); never read as evidence |

### Output finding `type` enum

| type | Meaning | Default severity |
|---|---|---|
| `requirement_record` | One atomic requirement (build tool) | info |
| `requirement_ambiguous` | Wording/table conflict, unedited blank or bracket option, must-check parameter absent; RFI drafted | review |
| `requirement_conflict` | Two requirement sources disagree (spec vs schedule vs addendum) and no profile precedence resolves it | review; blocking if `safety_class` |
| `verdict_compliant` | Both sides cited, operator satisfied, conditions match | info |
| `verdict_deviation_declared` | Differs; package declares it in writing | review; blocking if `safety_class` |
| `verdict_deviation_undisclosed` | Differs; not declared (SC-4) | **blocking** |
| `verdict_missing_evidence` | No admissible claim for the requirement (SC-1, SC-6, SC-7) | review; blocking if must-check |
| `verdict_conflicting_evidence` | Admissible claims disagree in verdict, or identity conflict (SC-3) | blocking |
| `verdict_cannot_assess` | Not mechanically decidable (standard text not held, condition mismatch, unmapped parameter, `text_judgment`) | review |
| `package_item_missing` | A Part 1 SD item listed for this submittal is absent | review |
| `package_contractor_review_missing` | No contractor review evidence (FAR 52.236-21(e)) | review |
| `package_deviation_statement_missing` | No written variation statement at all | info (review if any deviation found) |
| `document_superseded` | Supplier doc predates the current spec revision/addendum, or a newer revision of it exists (SC-2) | review |
| `document_identity_mismatch` | Model/options differ across documents, or a certificate names another product | blocking |
| `routed_to_design_professional` | Safety/listing/code item; verdict shown but owned by the EOR (SC-9) | review / blocking |
| `submittal_summary` | One per check result: counts by severity and verdict, revision, review due date, `long_lead`. The record schedule_delivery_risk reads through `get_compliance_view(result_id)` | info |
| `suspicious_hidden_text` | Near-white, <3 pt or off-page text (G-1) | review |
| `injection_text_quoted` | Instruction-like text in a document, quoted, not followed | review |
| `rfi_draft` / `supplier_question_draft` | Draft text for a human to send | info |
| `disposition_suggestion` | Only when `suggest_disposition=true` and the profile allows: one of `no_exceptions_noted \| exceptions_noted \| revise_and_resubmit_suggested \| not_reviewable`, labelled "suggestion, not a disposition" | info |

Approval-free check: no enum value means approved, accepted, equivalent or qualified (DOC1 F1). `disposition_suggestion` values describe what the evidence shows, never a design-professional action.

### Specialist value fields (`values[]` on verdict findings)

| field | Type / unit | Example |
|---|---|---|
| `requirement_id` | string | `REQ-263215-2.1.1-START-01` |
| `parameter` | dictionary key (§S.6) | `start_to_load_time` |
| `operator` | enum (§S.4) | `le` |
| `required_value` | number \| string \| [lo, hi] \| string[] | `10` |
| `required_unit` | pint unit string | `s` |
| `required_condition` | Condition (§S.6) | `{"rating_class":"EGSA_emergency_standby"}` |
| `offered_value` / `offered_unit` / `offered_condition` / `offered_qualifier` | as above; qualifier enum §S.6 | `15`, `s`, `{}`, `max` |
| `normalized_required` / `normalized_offered` | number in canonical unit | `10.0`, `15.0` |
| `margin` | number (canonical unit); sign + = better, − = worse | `-5.0` |
| `verdict` | enum of six | `deviation_undisclosed` |
| `evidence_rank` | int 1–7 (§S.4) of the governing claim | `4` |
| `declared_ref` | evidence_id of the written deviation, or null | null |
| `safety_class` | bool | true |
| `precedence_rule` | profile rule applied, or null | null |
| `computation_id` | string (comparison trace in code) | `cmp-…` |

Evidence entries use the locked registries (DOC2-overall §2.13): `side` = `requirement` (spec, schedule, addendum) or `claim` (supplier documents, transmittal); `tier` = `document_text`, `document_table`, `document_ocr`, `document_vlm`, `certificate` or `test_report`; numeric evidence carries `normalized` {comparator, value, unit}.

### Example (SYNTHETIC — fictional project, maker and model)

Request:
```json
{"schema_version":"1.0.0","request_id":"req-0192","correlation_id":"cor-77",
 "caller":"amber","project_id":"SYN-DC1","package_id":"SYN-DC1-GEN",
 "item_ids":["GEN-1"],"document_ids":["doc-sub-B-ds-r1","doc-sub-B-tx"],
 "jurisdiction_profile_id":"private_us_conservative","deployment_profile_id":"cloud",
 "mode":"ONLINE","snapshot_id":null,
 "task":{"submittal_id":"26 32 15-03","submittal_revision":"rev A",
   "submittal_document_ids":["doc-sub-B-ds-r1","doc-sub-B-tx"],
   "transmittal_document_id":"doc-sub-B-tx","requirement_set_id":"rs-263215-add2",
   "offered_items":[{"item_id":"GEN-1","quantity":4}],"review_due_date":"2026-12-18",
   "long_lead":true,"suggest_disposition":false,"request_alternatives":true},
 "options":{"response_format":"concise","max_findings":50}}
```

Response (trimmed):
```json
{"schema_version":"1.0.0","request_id":"req-0192","correlation_id":"cor-77","result_id":"res-c-0192",
 "specialist":{"id":"spec_submittal_compliance","version":"1.1.0"},
 "model_runtime":{"location":"CLOUD","provider":"byok-provider-a","model":"mid-alias-model","version":"pinned"},
 "status":"needs_human",
 "summary":"14 requirements checked: 9 compliant, 2 undisclosed deviations (start time, rating class), 2 missing evidence, 1 cannot assess. Two items routed to the design professional. Nothing is approved.",
 "findings":[
  {"finding_id":"f-9c1e","type":"verdict_deviation_undisclosed",
   "statement":"Datasheet states 15 s start-and-assume-load; requirement is 10 s maximum; the transmittal declares no variation.",
   "severity":"blocking",
   "values":[{"field":"parameter","value":"start_to_load_time"},{"field":"operator","value":"le"},
     {"field":"required_value","value":10,"unit":"s","status":"ok","evidence_ids":["e-r1"]},
     {"field":"offered_value","value":15,"unit":"s","status":"ok","evidence_ids":["e-c1"]},
     {"field":"margin","value":-5,"unit":"s"},{"field":"safety_class","value":true}],
   "confidence":{"band":"high","kind":"judgment","calibration":"uncalibrated","method":"gates+agreement3/3; J7 non-match default"},
   "evidence_ids":["e-r1","e-c1","e-t0"],"reviewer_role":"design_professional"},
  {"finding_id":"f-9c99","type":"submittal_summary","statement":"Submittal 26 32 15-03 rev A: 3 blocking, 3 review open findings.",
   "severity":"info",
   "values":[{"field":"open_blocking","value":3},{"field":"open_review","value":3},
     {"field":"review_due_date","value":"2026-12-18"},{"field":"long_lead","value":true}],
   "evidence_ids":["e-r1","e-c1","e-t0"]}],
 "evidence":[
  {"evidence_id":"e-r1","side":"requirement","tier":"document_table","document_id":"doc-spec-263215","document_version_hash":"sha256:syn-a1","locator":{"page":14,"table":{"row":9,"header":"Max Time To Start and be Ready to Assume Load"}},"quote":"10 seconds","normalized":{"comparator":"<=","value":10,"unit":"s"},"verified":true},
  {"evidence_id":"e-c1","side":"claim","tier":"document_table","document_id":"doc-sub-B-ds-r1","document_version_hash":"sha256:syn-b1","locator":{"page":2,"table":{"row":7,"header":"Start time"}},"quote":"15 s","normalized":{"comparator":"=","value":15,"unit":"s"},"verified":true},
  {"evidence_id":"e-t0","side":"claim","tier":"document_text","document_id":"doc-sub-B-tx","document_version_hash":"sha256:syn-b2","locator":{"page":1},"quote":"No exceptions taken","verified":true}],
 "open_items":[{"reason_code":"DEVIATION_UNDISCLOSED","needed":"Written statement of variation or corrected data","from":"supplier (via human)",
   "question":"Datasheet p.2 row 7 gives 15 s start-and-assume-load; Section 26 32 15 requires 10 s maximum. Please confirm the offered value or submit a corrected document.",
   "answer_schema":{"offered_start_time_s":"number","document_id":"string"},"blocking":true,"finding_ids":["f-9c1e"]}],
 "handoff_requests":[{"target_specialist":"schedule_delivery_risk","tool":"schedule_risk.assess_delivery_risk","mode":"same_run",
   "task":{"items":[{"item_id":"GEN-1","compliance_result_id":"res-c-0192","submittal_id":"26 32 15-03"}]},
   "reason_code":"SC-HO-1","finding_ids":["f-9c99"]},
  {"target_specialist":"product_discovery","tool":"product_discovery.find_alternatives","mode":"follow_up",
   "task":{"item_id":"GEN-1","equipment_class":"generator_diesel","requirement_set_id":"rs-263215-add2","reason":"DEVIATION_FOUND","unmet_requirement_ids":["REQ-263215-2.1.1-START-01"]},
   "reason_code":"SC-HO-2","finding_ids":["f-9c1e"]}],
 "review":{"status":"REQUIRED","reviewer_role":"design_professional","reason_codes":["SC-9","SC-4"]},
 "run":{"mode":"agentic","prompt_version":"sc-p-1.1","rule_pack_version":"sc-1.1.0","budget_used":{"tool_calls":27},"capability_downgrade":false,"reviewer_same_family":false}}
```
`DEVIATION_UNDISCLOSED` is in the shared registry (CR-compliance-04, accepted in DOC2-overall v1.3 §2.15 B). Every finding also carries `subject_key` = hash(type + subject IDs, no evidence IDs) (§2.15 A); omitted from the trimmed example.

---

## §S.3 — Agentic Core

### Judgment decisions the model makes (and only these)

| # | Decision | Guard in shell |
|---|---|---|
| J1 | Which pages/sections hold requirements (Part 2 articles, Part 1 submittal list and SD codes, reference article editions, schedules on drawings, addenda) and the read order | Coverage check: every Part 2 article heading from `outline_spec` is visited or logged as skipped with a reason (`checks_run`) |
| J2 | Atomizing a sentence or table row into requirement records; filling parameter, operator, value, unit, condition | Schema validation; V2/V3 on each record's own quoted span; dictionary lookup must succeed or the record is `requirement_ambiguous` |
| J3 | Mapping wording to dictionary parameters ("ready to assume load" → `start_to_load_time`) | Closed dictionary; unmapped → `parameter: "unmapped"` → `cannot_assess` |
| J4 | Whether an addendum item modifies, deletes or adds a requirement | Typed edit ops; addendum application in code (SC-10) |
| J5 | Which supplier document/page/row supports which requirement; whether a column is the right rating class or test condition | V4 header check; Condition object required for conditioned parameters (SC-11) |
| J6 | Document identity: offered model, options, rating class across documents | Code compares normalized identity strings (rapidfuzz + exact on model token); mismatch → `document_identity_mismatch` |
| J7 | Whether a transmittal statement declares a given deviation (mapping declared variations to requirement IDs) | Non-match defaults to **undisclosed**; finding gets `confidence.kind=judgment`, which triggers reviewer_challenger TR-1 on Large plans (V5 lives in the reviewer, not here) |
| J8 | Whether wording is a marketing assertion or data ("meets or exceeds") | SC-6: no number+unit or named standard+model → no admissible claim |
| J9 | When evidence is insufficient; wording of RFIs and supplier questions | CG-2 linter (no approval words, no prices), question templates, flat `answer_schema` |
| J10 | Which handoffs to request | Coordinator validates against the §2.4 matrix, the cycle rule and follow-up depth 1 |

The model **never** decides the verdict. It outputs typed requirement, claim and declaration records; the verdict is computed in code (`specialists/compliance/rules/verdict.py`) from records, ranks, conditions, declared refs and the profile.

### Tools

Shared (DOC2-overall §2.3): `read_page(document_id, page) → text + tokens`, `get_table(document_id, table_id | page) → rows (stitched, per-row page)`, `search_doc(document_id, query) → hits + locators`, `ocr_page(document_id, page) → text + confidence`, `vlm_page(document_id, page, question) → answer + quoted region`, `get_finding(finding_id) → finding`, `convert_units(value, from_unit, to_unit, quantity_kind) → value`, `calc(expr_id, args) → value + computation_id`.

Specialist tools (read-only, scope-locked, IDs only; no fetch, no search outside registered documents):

| Tool | Signature | Returns |
|---|---|---|
| `outline_spec` | `(document_id) → [{part, article, title, page_span}]` | CSI Part/Article tree from headings (regex on `PART 1/2/3`, `1.x`, `2.x.y`) |
| `get_references` | `(document_id) → [{org, designation, edition_printed, title}]` | Parsed reference article (UFGS prints editions, e.g. "UL 891 (2019)") |
| `get_schedule` | `(document_id, page) → table` | Drawing equipment schedule as a stitched table |
| `lookup_dictionary` | `(term, equipment_class) → [{parameter, quantity_kind, canonical_unit, better_direction, condition_keys, safety_class}]` | Closed dictionary (§S.6) |
| `lookup_standard` | `(designation) → {designation, title, on_allowlist, edition_printed?}` | Allowlist (OSHA NRTL list titles + the spec's reference article) |
| `record_requirement` | `(RequirementDraft) → requirement_id \| located error` | Validates; mints deterministic id |
| `record_claim` | `(ClaimDraft) → claim_id \| located error` | Validates; attaches document type rank and evidence tier |
| `record_declaration` | `(document_id, locator, requirement_ids[]) → declaration_id` | Declared-variation link (J7) |
| `apply_addendum_op` | `(op: modify \| delete \| add, target_requirement_id?, new_draft?, locator) → diff` | Code applies |
| `compare` | `(requirement_id, claim_id) → {verdict_candidate, margin, reason}` | Deterministic preview; the model may look, cannot change the outcome |

### Prompting approach
- **Atomize first, then type** (C22; C06). Kim et al. 2025 disassembled construction sentences (adjuncts, parallel structures) at 95.5 % before rule generation; Zhou et al. 2022 parsed single-requirement sentences at 99.6 % vs 91.0 % for multi-requirement ones; Choi et al. 2022 saw a trained model fall to 46.8 % on clause types absent from training. So pass 1 splits each spec sentence/row into atomic spans with quotes; pass 2 types one span at a time. OOD and adversarial sets carry unseen phrasings.
- **Extract-then-claim.** Pass 1: verbatim quotes with locators, requirement side and claim side in separate calls. Pass 2: typed records referencing pass-1 evidence IDs only; records without one are dropped by code. No provider citation feature is used (BYOK; quote-first + V1–V4 instead).
- **Spotlighting.** Document text sits in delimited data blocks with a per-run random tag; the system prompt states it is data. Tools take IDs, never targets from text.
- **Staged small schemas** (C15: schema-valid ≠ correct; ~67 % value accuracy on PDFs in SOB): one record per call result, never a whole set in one JSON.
- **Local models: two-step format.** Extract in prose with quotes, then a second call formats against the record schema (C15 format tax). Used automatically when the profile marks the alias `json_weak` or the role maps to a 7–14B local model.
- **Few-shot by pattern, not answer:** generic splitting examples ("X kW at 0.8 PF and Y % voltage dip" → two records), never hero-package values.
- **Located repair:** verifier/validator errors returned as `{record_id, field, error, quote}`; max 2 repairs per record, then `cannot_assess` / `missing_evidence`.
- **Targeted re-read** (the agentic advantage, C18): when a must-check parameter has no claim, the model may `search_doc` synonyms from the dictionary, open footnotes and the other half of split tables before giving up.

### Budgets (Config; DOC2-overall defaults Small ≤10, Medium ≤30, Large ≤80 tool calls)

| Size | Typical input | Tool calls | Model calls | Tokens in / out (estimate) | Repairs |
|---|---|---|---|---|---|
| Small | `check_candidate`, ≤2 docs ≤10 pp, cached set (~20 requirements) | ≤10 | ≤12 | ~40k / ~6k | ≤2 per record |
| Medium | `check_submittal` ≤5 docs ≤40 pp, cached set; or `build_requirement_set` for one section | ≤30 | ≤45 | ~180k / ~25k | ≤2 per record |
| Large | Build + check: spec ~80 pp + schedules + 2 addenda + ≥6 submittal docs | ≤80 | ≤140 | ~600k / ~80k | ≤2 per record |

Token figures are design estimates from page counts (~1.5k tokens per text page, re-read factor ~1.5, k=3 agreement on verdict-driving claims only); they are not measurements. Budget exhausted → `partial`, unchecked requirements listed as open items (reason `REQUIREMENT_UNCHECKED`, CR-compliance-04), never guessed. `set_budget` from the console can raise the remaining budget only up to the profile maximum (§2.14).

### Pipeline mode (ablation A9)
Same tools, fixed order: `outline_spec` → `get_references` → for each Part 2 article: `read_page` → `record_requirement`* → `get_schedule` for every drawing doc → addenda in issue order via `apply_addendum_op` → for each submittal doc in register order: `read_page` all pages, `get_table` all tables → `record_claim` per dictionary parameter found by exact synonym match → `record_declaration` from the transmittal → `compare` all pairs → shell. No adaptive re-reading, no targeted search, no OCR/VLM escalation beyond the page router's default.

A9 compares (paired on the sealed and OOD sets): requirement recall in drawing schedules/footnotes/split tables; claim recall on OOD layouts; false-compliant rate; per-deviation-type recall; plus **process metrics** after Zhang et al. 2026 (C18): tool calls per case, re-reads, repairs attempted/succeeded, recoveries after a failed verifier check, and cost per case (Kulkarni et al. 2026 report cost alongside F1; their hybrid recovered most of the reflexive gain at ~1.15× cost). Result decides DOC1 bet B fallback for compliance.

---

## §S.4 — Deterministic Shell

### Invariants
1. Verdicts computed only by `rules/verdict.py` from typed records (the model cannot emit a verdict).
2. Every verdict cites ≥1 verified evidence with `side=requirement` and, for anything except `missing_evidence`, ≥1 verified evidence with `side=claim` (SC-7).
3. Numeric comparison with pint after normalization; quantity-kind mismatch is never compared (→ `cannot_assess`). Decibel values are tagged quantities compared only against the same weighting, distance and measurement kind; no arithmetic on dB.
4. Test conditions must match or be resolved by an enabled conversion rule (SC-11; none enabled by default).
5. Standards only from the allowlist; editions only as printed (SC-5).
6. No price fields read or written (CG-1).
7. Precedence only from the jurisdiction profile `document_precedence` block (CR-compliance-02, accepted).

### Comparison semantics (code)

| Operator | Satisfied when | "Better" direction | Notes |
|---|---|---|---|
| `ge` / `gt` | offered ≥ / > required | higher | "minimum", "not less than", "at least" |
| `le` / `lt` | offered ≤ / < required | lower | "maximum", "not to exceed", "not more than"; UFGS 2.1.2.2 performance-class limits are written as "<" |
| `eq` | offered = required within `abs_tol` (Config per parameter; 0 for discrete values: voltage class, phases, frequency, rating class) | none | Nominal electrical values |
| `range` | lo ≤ offered ≤ hi | none | An offered range must sit inside the required range |
| `nominal_tol` | \|offered − nominal\| ≤ tol (abs or %) | none | "480 V ±5 %"; the offered band must lie within the required band |
| `in_set` | offered ∈ allowed set | none | Rating class, enclosure type, fuel |
| `has_feature` | an admissible claim states the feature | — | Boolean features (UL 142 double-wall tank, 110 % containment) |
| `listed_to` | a listing/certificate names the standard designation **and** the offered model | — | Never from a datasheet's text or logo alone (SC-5/SC-9); public datasheets print listings as text without file numbers |
| `dimension_max` | offered ≤ space limit | lower | Footprint, height, weight vs drawing limits |
| `text_judgment` | not computed | — | Always `cannot_assess` + routed to a human |

- **"Or better"** is honoured only for `ge/le/gt/lt/dimension_max`; for `eq/range/nominal_tol/in_set` a "better" value is a deviation (e.g. 600 V where 480 V is specified). Proposed per synthesis D-18.
- **Offered value as a range** ("10–15 s"): compare the worst end. `typical`/`approx.` values are admissible only if no guaranteed value exists for that parameter in the package; then `evidence_rank` +1 (weaker) and band ≤ medium (Config, Proposed).
- **Near-limit**: no rounding in the supplier's favour. If |margin| ≤ `near_limit_pct` (Config, default 0 % = off; no public default), verdict stays as computed but severity rises to review.

### Rule table

| ID | Trigger | Action | Human | Resume when | Type |
|---|---|---|---|---|---|
| SC-1 | Required spec section, datasheet, test report or pages absent | **flag**: affected requirements `missing_evidence`; no overall-compliant summary; open item `DOCUMENT_MISSING` | Submittal reviewer | Missing document registered | Hard gate |
| SC-2 | Supplier doc older than the current spec revision/addendum, superseded revision, or certificate past its printed expiry | **restrict**: findings on that doc `document_superseded`, verdicts withheld (`cannot_assess`); open item `DOCUMENT_STALE` | Submittal reviewer | Current doc supplied | Hard gate; date windows Config (default: printed expiry only; no public default for age) |
| SC-3 | Conflicting sources: spec vs drawing schedule vs addendum; datasheet vs test report; two model numbers in one package | **flag**: show all sources; apply `document_precedence` if the profile defines it (cite the rule in `precedence_rule`); else requirement side → `requirement_conflict` + RFI, claim side → `conflicting_evidence` + supplier question (`VALUE_CONFLICT`) | Design reviewer | Written direction recorded (HumanDecision `open_item_answer`) | Showing all = Hard gate; precedence = Config (profile). `private_us_conservative`: unset; `us_federal_*`: specs over drawings (FAR 52.236-21(a)), later addenda over earlier |
| SC-4 | Offered differs from requirement and no declaration maps to it | **flag** `verdict_deviation_undisclosed`, blocking | Submittal reviewer | Supplier declares in writing or corrects | Hard gate |
| SC-5 | Requirement is conformance to a referenced standard by designation only (incl. NFPA 110 Type/Class/Level, which apply to the whole emergency power supply system at the transfer-switch load terminals, not to a generator datasheet value) | **abstain** on conformance: `cannot_assess` unless a test report/listing names that standard (and the printed edition if the spec prints one) **and** the offered model; open item `HUMAN_LOOKUP_REQUIRED` | Submittal reviewer / engineer | Evidence supplied or engineer rules | Hard gate |
| SC-6 | Assertion without data ("meets or exceeds", "complies"), or a certificate not naming the product | **restrict**: claim inadmissible → `missing_evidence` (`EVIDENCE_INSUFFICIENT`) | Submittal reviewer | Data supplied | Hard gate |
| SC-7 | A verdict lacks a verified citation on a required side | **block** release; downgrade to `missing_evidence` / `cannot_assess` | None (automatic) | Citation added | Hard gate |
| SC-8 | Extraction confidence low: agreement < `sc8_agreement_min`, OCR page, unit unclear, handwritten mark | **restrict**: value `unverified`; cannot support `compliant` until a human confirms; may support a deviation finding at band ≤ medium (`VALUE_UNVERIFIED`) | Submittal reviewer | Human confirms value | Marking = Hard gate; threshold Config, sourced default 2/3 (synthesis §3.3: abstain when agreement < 2/3); Yash's 0.85 score kept as an alternative |
| SC-9 | Request to approve/reject/stamp/waive/accept a substitution, or any verdict on a safety/listing/code item | **refuse** the consequential action; verdict emitted plus `routed_to_design_professional`; `review.status=REQUIRED` | Design professional | HumanDecision recorded | Hard gate; category list Config (below) |
| SC-10 | Addenda present | **apply** in issue order; later supersedes earlier for the same requirement; a requirement touched by an addendum the submittal predates → SC-2 | Design reviewer | — | Hard gate (order) |
| SC-11 | Claim condition differs from requirement condition (distance, load %, PF, ambient, altitude, rating class, weighting dB vs dBA, sound power vs pressure) | **abstain**: `cannot_assess` with both conditions shown; no conversion unless a pair rule is enabled (default: none) (`CONDITION_MISMATCH`) | Design reviewer | Data at the required condition supplied | Hard gate; conversion rules Config |
| SC-12 | Offered model/options cannot be pinned (family spec sheet, multiple columns, no option marked, sheet points to a separate per-model data sheet) | **restrict**: claims from that doc admissible only for values identical across all variants; else `missing_evidence` + supplier question | Submittal reviewer | Variant identified (`identity_confirmation`) | Hard gate |
| SC-13 | Hidden/off-page text or instruction-like text | **flag** `suspicious_hidden_text` / `injection_text_quoted`; text never used as a claim; if it targets this run → `blocked INJECTION_SUSPECTED` | Security owner | Owner clears | Hard gate |
| SC-14 | Release thresholds | `compliant` released at band high only if the dev Wilson 95 % lower bound of precision for that band ≥ 0.90; deviation/missing findings released at ≥ 0.70; else "Check" band | — | Recalibrated on dev | Config, sourced default (synthesis §3.3) |
| SC-15 | Must-check parameter for the equipment class has no requirement record | **flag** `requirement_ambiguous` + RFI (`REQUIREMENT_AMBIGUOUS`); no verdict invented | Design reviewer | RFI answered | List Config; behaviour Hard gate |
| SC-16 | Split table: stitched table fails sanity (header mismatch, row count, numeric cell ≠ raw words) | **restrict**: re-read via OCR/VLM route; still failing → affected claims `unverified` | — | — | Hard gate |
| SC-17 | Package level: Part 1 SD items for this submittal missing; no contractor review stamp; no variation statement | **flag** package findings | Submittal reviewer | Items supplied | Hard gate (detection); which SD items apply comes from the requirement set |
| SC-18 | Budget exhausted / model unavailable | `partial` (+`REQUIREMENT_UNCHECKED` items) or `error MODEL_UNAVAILABLE`; never a cloud fallback in private | — | Re-run | Hard gate |
| SC-19 | Spec value is an unedited blank or bracket choice ("[_____] hours", "[4-hour] [_____]", "[5] [10] percent") | **flag** `requirement_ambiguous` + RFI; never pick an option | Design reviewer | RFI answered | Hard gate |
| SC-20 | Handoff planning: same-run cycle, or a follow-up beyond depth 1 | Do not emit; write an open item instead (follow-up depth rule, §2.13) | — | Human/Amber starts a run | Hard gate |

**Default safety/listing/code category list (SC-9, Config, Proposed from D-18 and Arya's A1-H7):** NRTL listing (UL 2200, UL 1008, UL 891, UL 1558, UL 1778, UL 489, UL 142 — titles as on the OSHA NRTL list), SCCR / withstand / interrupting ratings (kA), emergency start-and-assume-load time and any NFPA 110 Type/Class/Level requirement, transfer time, fuel containment, emissions certification (40 CFR 60 Subpart IIII and state/local rules cited in UFGS 26 32 15 §2.1.2.1), grounding/protection, seismic/structural anchorage, fire ratings. UL 891 offered where UL 1558 is specified is always blocking (Intertek 2026: wrong type can break coordination on generator-backed, high-fault systems).

### Evidence ranking (claim side; per requirement)

| Rank | Document (UFGS SD) | `evidence.tier` | Admissible for | Conditions |
|---|---|---|---|---|
| 1 | Signed factory/field test report (SD-06, SD-09) | `test_report` | Measured performance | Names model or serial, method/standard, conditions |
| 2 | NRTL listing / third-party certificate | `certificate` | `listed_to` | Names model and standard |
| 3 | Shop drawing (SD-02) | `document_text` / `document_table` | Configuration, dimensions, ratings as offered | Project-specific, identifies the item tag |
| 4 | Product data / datasheet (SD-03) | `document_table` / `document_text` | Catalog ratings | Must match offered model/options (SC-12) |
| 5 | Design data / calculations (SD-05) | `document_text` / `computed` | Sizing results | Engineering judgment → EOR |
| 6 | Manufacturer certificate (SD-07) | `certificate` | Attestation | Must name the product (SC-6) |
| 7 | Marketing, cover letter, "meets or exceeds" | `claim_only` | Nothing | Inadmissible |

OCR/VLM-read pages keep the document's rank but take tier `document_ocr` / `document_vlm` and trigger SC-8. A `WEB-` document (manufacturer page fetched by product_discovery, evidence carries `fetch_receipt_id`) takes tier `manufacturer_web` and rank 4 only if it names the offered model and options; otherwise rank 7. Distributor pages (`distributor_web`) are rank 7.

**Combination rule (code):** gather all admissible claims for the requirement. If all yield the same verdict → that verdict, citing the highest rank (others listed). If they disagree → `conflicting_evidence` (rank never silently overrides; a measured test failure against a passing datasheet is blocking). Exception: two revisions of the **same** document → the newer governs and the older is `document_superseded`.

### Gates → status
- Any SC-9 item or blocking finding → `review.status=REQUIRED`; envelope `needs_human`.
- No verdicts possible (spec missing, every claim inadmissible) → `abstained INSUFFICIENT_EVIDENCE`.
- Some requirements unchecked (budget, unreadable pages) → `partial`.
- Injection targeting the run, egress denied, scope violation → `blocked`.
- Operator cancel → `blocked OPERATOR_CANCELLED` (§2.14).
- Otherwise `complete` (also when deviations exist; `complete` ≠ compliant).

---

## §S.5 — Flow

```mermaid
flowchart TD
  A["Request: build_requirement_set, check_submittal or check_candidate"] --> B{"Schema valid and scope lock ok?"}
  B -->|"no"| Bx["error SCHEMA_INVALID or blocked SCOPE_VIOLATION"]
  B -->|"yes"| C{"Private profile and local model down?"}
  C -->|"yes"| Cx["error MODEL_UNAVAILABLE, no cloud fallback"]
  C -->|"no"| D{"requirement_set_id given?"}
  D -->|"given, fresh"| K
  D -->|"given, stale"| D2["STALE_INPUT noted, rebuild set"]
  D -->|"not given"| E
  D2 --> E
  E["Agent: outline spec, references, Part 1 and Part 2, schedules"] --> E1{"Spec docs readable?"}
  E1 -->|"no"| E1x["abstained INSUFFICIENT_EVIDENCE, open item DOCUMENT_MISSING"]
  E1 -->|"yes"| F["Atomize, then type requirement records"]
  F --> G["Apply addenda in issue order, SC-10"]
  G --> H{"Requirement-side conflict, SC-3?"}
  H -->|"yes, profile precedence"| H1["Apply document_precedence, cite rule"]
  H -->|"yes, precedence unset"| H2["requirement_conflict plus RFI draft"]
  H -->|"no"| I
  H1 --> I
  H2 --> I
  I{"Blank, bracket or missing must-check, SC-15 or SC-19?"} -->|"yes"| I1["requirement_ambiguous plus RFI"]
  I -->|"no"| J
  I1 --> J
  J{"Tool is build only?"} -->|"yes"| V
  J -->|"no"| K["Agent: read supplier docs, stitch tables, record claims and declarations"]
  K --> K0{"Hidden or injection text, SC-13?"}
  K0 -->|"targets run"| K0x["blocked INJECTION_SUSPECTED"]
  K0 -->|"quoted only"| K1
  K0 -->|"none"| K1
  K1{"Docs superseded or older than addendum, SC-2?"} -->|"yes"| K2["document_superseded, verdicts withheld"]
  K1 -->|"no"| L
  K2 --> L
  L{"Model and options pinned, identity consistent, SC-12?"} -->|"mismatch"| L1["document_identity_mismatch plus supplier question"]
  L -->|"ok"| M
  L1 --> M
  M["Code: admissibility SC-6, conditions SC-11, pint comparison"] --> N{"Per requirement"}
  N -->|"no admissible claim"| N1["missing_evidence"]
  N -->|"condition mismatch, standard by name, text_judgment"| N2["cannot_assess"]
  N -->|"claims disagree"| N3["conflicting_evidence"]
  N -->|"satisfies"| N4["compliant candidate"]
  N -->|"differs"| N5{"Declared in writing? J7"}
  N5 -->|"yes"| N6["deviation_declared"]
  N5 -->|"no or unclear"| N7["deviation_undisclosed, blocking"]
  N1 & N2 & N3 & N4 & N6 & N7 --> P["Verifier V1 to V4"]
  P -->|"fail"| P1{"Repairs below 2?"}
  P1 -->|"yes"| K
  P1 -->|"no"| P2["SC-7 downgrade to missing_evidence or cannot_assess"]
  P -->|"pass"| Q{"Low agreement or OCR, SC-8?"}
  P2 --> Q
  Q -->|"yes"| Q1["value unverified, compliant not released"]
  Q -->|"no"| R
  Q1 --> R
  R{"Safety, listing or code item, SC-9?"} -->|"yes"| R1["routed_to_design_professional, review REQUIRED"]
  R -->|"no"| S
  R1 --> S
  S["Package checks SC-17, submittal_summary"] --> T{"Budget exhausted, SC-18?"}
  T -->|"yes"| T1["partial plus REQUIREMENT_UNCHECKED items"]
  T -->|"no"| U
  T1 --> U
  U{"long_lead and blocking or missing findings, not itself a follow-up?"} -->|"yes"| U1["SC-HO-1 same_run to schedule_delivery_risk"]
  U -->|"no"| U2
  U1 --> U2
  U2{"Deviation or must-check missing_evidence?"} -->|"yes"| U5{"Already a follow-up run, or request_alternatives false?"}
  U2 -->|"no"| W
  U5 -->|"no"| U3["SC-HO-2 follow_up to product_discovery, operator gate"]
  U5 -->|"yes"| U4["SC-20: no handoff; open item for a human or Amber"]
  U3 --> W
  U4 --> W
  W{"Large plan and judgment, agreement below 1 or blocking?"} -->|"yes"| W1["coordinator sends finding_ids to reviewer_challenger"]
  W -->|"no"| V
  W1 --> V
  V["Assemble envelope: complete, partial, needs_human or abstained"]
```

### Console panel & observability (v1.2)

**Domain panel: requirement × claim matrix** (route `ui/panels/compliance`; reads only stored findings and events, §2.14 rule 1).

| Element | What the supervisor sees | Driven by |
|---|---|---|
| Matrix grid | Rows = requirements (grouped by article, `safety_class` pinned on top); columns = offered items/candidates; cell = verdict chip (colour + icon) with margin | `requirement_record` findings; verdict findings `values.requirement_id`, `verdict`, `margin`, `safety_class`; `freshness`, `dispute_state` |
| Cell drawer | Requirement quote and claim quote side by side, both opening the PDF bbox; normalized values; condition objects; rank; computation trace | `evidence[]` (`side`, `tier`, `normalized`, locator); `values.*_condition`, `evidence_rank`, `computation_id` |
| Verdict bar chart | Counts per verdict and per planted-type tag (eval runs) | `submittal_summary` values |
| Coverage strip | Part 2 articles visited / skipped with reason; requirements unchecked | `checks_run` (J1 coverage), `REQUIREMENT_UNCHECKED` open items |
| Gate ribbon | SC rules fired, newest first, clickable to findings | `gate.fired` events (`rule_id`, `finding_ids`) |
| Addenda diff | Requirement changes by addendum (modify/delete/add) | `requirement_record.status`, `apply_addendum_op` `tool.call` results |
| Handoff chips | SC-HO-1 / SC-HO-2 status (pending, approved, denied) | `handoff.*` events |

**Extra event fields.** Optional `requirement_id` on `gate.fired` and `verifier.result` (CR-compliance-06, accepted in v1.3 §2.15 C), so the matrix lights the exact cell live. The addenda diff and "what changed" read `finding.stale` {cause, via[]}, `finding.recomputed` {early_cutoff} and `revision.diffed`; mid-run controls appear as `control.requested` → `control.applied | control.rejected`; open items use `open_item.created` (answer_schema, owner_role) and `decision.recorded`. No `domain.spec_submittal_compliance.*` events are needed.

**Mid-run controls and guards.**
- `pause_run` / `resume_run`: allowed at any step; resume continues from the ledger.
- `set_budget`: may raise the remaining tool budget only up to the profile maximum (Large ≤80 by default); it cannot lower it below calls already spent.
- `rerun_specialist` with `mode: pipeline`: always available (A9 comparison in the Compare view).
- `approve_handoff` / `deny_handoff`: SC-HO-2 is always `operator_gate` (follow-up run).
- `dispute_finding`: on any verdict; queues reviewer_challenger.
- `answer_open_item`: RFI and supplier answers recompute only dependent verdicts.
- `inject_revision`: a datasheet rev 2 shows the stale → recomputed cells.
- Not offered: any command that edits a verdict, a requirement or a severity; humans answer open items or dispute.

**Supervisor questions answered at a glance.**
1. "Which safety items are not cleanly compliant, and why?" (pinned safety rows + chip + drawer.)
2. "Is this undisclosed deviation real?" (two quotes side by side, transmittal line, V1–V4 results.)
3. "What changed after addendum 2 or datasheet rev 2?" (addenda diff + stale/recomputed cells.)

---

## §S.6 — Domain Model Additions

Stored as findings/values (no new core tables) plus three specialist tables in `specialists/compliance/store` (`requirement`, `claim`, `declaration`), keyed to `Finding` rows.

**RequirementRecord** (finding type `requirement_record`; Proposed, per D-18/C06):

| Field | Type | Notes |
|---|---|---|
| `requirement_id` | string | `REQ-<section digits>-<article>-<param>-<n>`, deterministic |
| `requirement_set_id` | string | Hash of spec/drawing/addendum version hashes + profile `document_precedence` hash + dictionary and rule-pack versions |
| `source_kind` | enum `spec_part1 \| spec_part2 \| spec_part3 \| drawing_schedule \| single_line \| addendum \| referenced_standard` | |
| `section` / `article` | string | `26 32 15` / `2.1.1` |
| `parameter` | dictionary key or `unmapped` | |
| `operator` | enum (§S.4) | |
| `value` | number \| string \| [lo,hi] \| string[] | |
| `unit` | pint unit string | null for dimensionless/enum |
| `condition` | Condition | |
| `obligation` | enum `required \| preferred \| informational` | shall/must/minimum → required; should → preferred (Arya A1-H3 wording) |
| `applies_to` | item_ids[] / tags | Schedules per set |
| `safety_class` | bool | From the SC-9 list + dictionary flag |
| `edition` | string? | Only as printed in the spec's reference article |
| `status` | enum `active \| superseded_by_addendum \| deleted_by_addendum \| ambiguous \| conflict` | |
| `locator` / `evidence_ids` | | Requirement side |
| `split_from` | string? | Parent sentence evidence id when atomized |

**Condition** (all optional, typed): `rating_class` (enum `ISO_ESP \| ISO_PRP \| ISO_LTP \| ISO_COP \| ISO_DCP \| EGSA_emergency_standby \| EGSA_prime \| EGSA_limited_running \| EGSA_industrial`; ISO 8528-1:2018 defines COP, PRP, LTP, ESP and DCP in 14.3.2–14.3.6, DCP being new in that edition; EGSA 101P categories are the four used in UFGS 26 32 15 2.1.1; ISO and EGSA classes are never mapped onto each other by code), `load_pct`, `power_factor`, `ambient_c`, `altitude_m`, `distance_m`, `measurement` (`free_field \| enclosure \| sound_power \| sound_pressure`), `weighting` (`none \| A`), `octave_band_hz`, `voltage_v`, `frequency_hz`, `test_standard`, `performance_class` (ISO 8528-5 `G1..G4`), `mode` (`double_conversion \| eco \| bypass`), `temperature_c`, `end_voltage`, `duration`.

**ClaimRecord:** `claim_id`, `document_id`, `document_type` (enum `SD-02 \| SD-03 \| SD-05 \| SD-06 \| SD-07 \| SD-09 \| nrtl_listing \| transmittal \| warranty \| marketing \| other`), `evidence_rank`, `evidence_tier`, `identity` {maker, model, options[], serial?}, `parameter`, `value`, `unit`, `condition`, `qualifier` (`guaranteed \| typical \| approx \| max \| min \| nominal \| unstated`), `evidence_ids`, `extraction` {route text\|ocr\|vlm, agreement}.

**Declaration:** `declaration_id`, `document_id`, `locator`, `requirement_ids[]`, `mapping_basis` (`explicit_article_ref \| parameter_named \| general_statement`); only the first two can make a deviation `declared`.

**ComplianceView** (read by schedule_delivery_risk via `get_compliance_view(result_id)`; values of the `submittal_summary` finding): `submittal_id`, `submittal_revision`, `item_id`, `open_blocking` (int), `open_review` (int), `by_verdict` {verdict: int}, `review_due_date`, `long_lead`, `result_id`. These names are what DOC2-schedule_delivery_risk SR-14 needs (blocking ≥1 / review-only / none).

**Verdict enum (six, fixed):** `compliant`, `deviation_declared`, `deviation_undisclosed`, `missing_evidence`, `conflicting_evidence`, `cannot_assess`.

**Open-item reason codes used** (shared registry, §2.13): `DOCUMENT_MISSING` (SC-1), `DOCUMENT_STALE` (SC-2, SC-10), `VALUE_CONFLICT` (SC-3 claim side, J6), `EVIDENCE_INSUFFICIENT` (SC-6, SC-12), `HUMAN_LOOKUP_REQUIRED` (SC-5, listing lookups in UL Product iQ), `SUBSTITUTION_CLAUSE` (or-equal questions for the EOR). **Accepted in DOC2-overall v1.3 §2.15 B (CR-compliance-04):** `DEVIATION_UNDISCLOSED` (SC-4), `REQUIREMENT_AMBIGUOUS` (SC-3 requirement side, SC-15, SC-19), `CONDITION_MISMATCH` (SC-11), `VALUE_UNVERIFIED` (SC-8), `REQUIREMENT_UNCHECKED` (SC-18). `review.reason_codes` carry rule IDs (e.g. `SC-9`). **Handoff reason codes:** `SC-HO-1` (→ schedule_delivery_risk), `SC-HO-2` (→ product_discovery, follow-up), `REVIEW_REQUESTED` (→ reviewer_challenger).

**HumanDecision kinds used:** `open_item_answer` (RFI/supplier answers, EOR rulings on routed items, value confirmation), `identity_confirmation` (SC-12), `dispute_resolution`, `clarification_sent`.

### Data center domain dictionary (closed set, `config/compliance/dictionary.yaml`; Proposed)

| parameter | quantity kind | canonical unit | better | condition keys required | synonyms (examples) / pitfalls (Sourced where cited) |
|---|---|---|---|---|---|
| `power_output_kw` | power | kW | higher | rating_class, power_factor, ambient_c?, altitude_m? | "kWe", "standby rating". Public spec sheets put standby and prime (and continuous) columns side by side, often per voltage/alternator row, with rating definitions in footnotes citing ISO 8528-1/ISO 3046 → V4 must bind the column header. A PRP figure never satisfies an ESP requirement or vice versa |
| `apparent_power_kva` | apparent power | kVA | higher | power_factor | kVA ≠ kW; pint keeps `volt_ampere` separate from `watt`; conversion only with a stated PF |
| `rating_class` | enum | — | — | — | ISO 8528-1:2018 classes incl. DCP; EGSA 101P categories (UFGS 26 32 15 2.1.1) |
| `start_to_load_time` | time | s | lower | — | "start and be ready to assume load" (UFGS 2.1.1 schedule; 10 s default for emergency standby, 20 s noted for non-critical). Often absent from public spec sheets → expect `missing_evidence`. Not the same as NFPA 110 Type, which is a system-level limit at the transfer-switch load terminals (SC-5); safety_class |
| `step_load_pct` | ratio | % of service load | higher | — | "max step load increase [25, 50, 75, or 100 %]" (UFGS 2.1.1) |
| `voltage_dip_pct` / `frequency_dip_pct` | ratio | % | lower | load step, performance_class | UFGS 2.1.2.2 G1/G2/G3 limits (e.g. 100 % load increase voltage deviation < −25/−20/−15 %) |
| `recovery_time_voltage` / `recovery_time_frequency` | time | s | lower | load step | UFGS 2.1.2.2 (voltage < 10/6/4 s; frequency < 10/5/3 s for G1/G2/G3) |
| `voltage_regulation_pct` / `frequency_band_pct` | ratio | ±% | lower | steady state | UFGS 2.1.1 voltage regulation ±2 % max; 2.1.2.2 bands |
| `sound_octave_db` | sound level | dB (unweighted) | lower | octave_band_hz, distance_m, load_pct, measurement | UFGS 26 32 15 §2.9: octave-band limits in dB (not dBA), industrial and residential columns, 100 % load, free field, 7 m (22.9 ft). An A-weighted overall figure never satisfies an octave-band requirement |
| `sound_pressure_dba` | sound level | dB(A) | lower | distance_m, load_pct, measurement | UFGS 26 33 53 §1.8.2 (UPS): A-weighted at 1 m or 1.5 m. Public sheets often omit distance → SC-11 `cannot_assess`; LwA ≠ LpA |
| `sccr_ka` / `interrupting_ka` | current | kA | higher | voltage_v | SCCR (assembly) ≠ interrupting rating (device); UPS input interrupting rating is blank in UFGS 26 33 53 and set on the single-line diagram → requirement from `single_line`; safety_class |
| `thd_input_pct` | ratio | % | lower | load_pct | UFGS 26 33 53 2.4.6.f: 5 % or 10 % at full load (bracket → SC-19). Datasheets may give THDi without a load → SC-11 |
| `thd_output_pct` / `single_harmonic_pct` | ratio | % | lower | load_pct, load type | Generator UFGS 26 32 15 2.16.3: THD < 5 %, single harmonic < 3 %, deviation factor ≤ 10 %; UPS 26 33 53 2.4.7.h: ≤ 4 % linear, ≤ 5 % nonlinear |
| `efficiency_pct` | ratio | % | higher | load_pct, mode | UFGS 26 33 53 2.4.9: module ≥ 94 % at full load and ≥ 92 % at 50 % (bracketed); sheets give 25/50/75/100 % plus eco mode → `mode` must match |
| `battery_runtime_min` | time | min | higher | load_pct, power_factor, temperature_c, end_voltage | UFGS 26 33 53 2.4.3: 10/15/30 min to end voltage at 25 °C, battery sized for 125 % of rated kW at 0.9 PF at startup (bracketed); beginning vs end of life must be stated or `cannot_assess` |
| `output_pf` | dimensionless | — | eq/ge | — | UPS kW = kVA × PF |
| `cooling_kw_per_ton` | efficiency | kW/ton | lower | conditions (AHRI rating point) | Chillers; COP higher is better |
| `fuel_tank_hours` | time | h | higher | load_pct | UFGS 2.6.4 / 2.6.4.2: "[4-hour] [_____]" at 100 % rated load → SC-19 if unedited; day tank 2.6.5 |
| `voltage_v`, `frequency_hz`, `phases` | — | V, Hz | eq | — | Discrete; "480Y/277" parsing |
| `listing` | enum standard | — | — | model | `listed_to`; designations from the allowlist; datasheets print listings as text without file numbers |
| `emissions_cert` | enum | — | — | — | 40 CFR 60 Subpart IIII + state/local (UFGS 2.1.2.1); safety/code class |
| `epss_type_s` / `epss_class_h` / `epss_level` | time / time / enum | s / h / — | lower / higher / — | — | NFPA 110 Type, Class, Level: system-level; `text_judgment` unless an EPSS test report names them → EOR |
| `dimension_mm`, `weight_kg` | length / mass | mm / kg | lower | — | vs drawing space limits |

Ambient/altitude derating: a rating at a different ambient/altitude than the site condition → SC-11 `cannot_assess` unless the datasheet itself gives the derated value at the site condition (then that row is the claim). No derating-curve arithmetic (Config could later allow manufacturer-published derate tables only).

---

## §S.7 — Handoffs

Specialists never call each other; requests go via `handoff_requests` to the coordinator, inputs are read by ID from the store (DOC2-overall §2.4). `target_specialist` uses specialist ids; `tool` uses `prefix.tool` (§2.13). Rows marked *follow-up* run as child runs (`mode: follow_up`, new `correlation_id` linked to the parent, depth 1, `operator_gate` in the console).

### Received

| From | Mode | When | Exact `task` fields received | Rule at seam | Our output goes stale when |
|---|---|---|---|---|---|
| bid_leveling → `compliance.check_candidate` | same run | Bid offers an alternate / or-equal / declared deviation (Q-SUB, Q-DEV), or the offered rating class differs from the baseline line | `requirement_set_id` (or `spec_document_ids`), `item_id`, `candidate_document_ids`, `product_ref`, `bidder_scope_id`, `declared_deviation_refs?`, `origin=bid_alternate`, `caller_finding_ids`; handoff `reason_code` Q-SUB/Q-DEV. **No prices** | Leveling holds that line until our result is fresh (BL-12); any `deviation_undisclosed` or SC-9 item → BL-4 for that bidder | Bid revision, datasheet revision, requirement set change |
| product_discovery → `compliance.check_candidate` (PD-HO-1) | same run | Every verified candidate with ≥1 datasheet | `product_id`, `product_version`, `requirement_set_id` (or `spec_document_ids`), `item_id`, `candidate_document_ids`, `origin=discovery_candidate`, `caller_finding_ids` (matrix findings) | Discovery proposes; we re-extract and check; neither approves. Arya's cell statuses are not read. The coordinator flips the product's `check_status` to `COMPLIANCE_RESULT_LINKED` when our result lands (CR-product_discovery-02) | Datasheet revision, spec revision, `product_version` change |
| schedule_delivery_risk → `compliance.check_candidate` | *follow-up* | A mitigation proposes another product (SR-10) | as the product_discovery row, `origin=mitigation_candidate` | Mitigation does not count until checked | Same |
| schedule_delivery_risk → `compliance.check_submittal` | *follow-up* | R&R input missing for a long-lead item | `submittal_id`, `submittal_revision?`, `offered_items[{item_id}]`, `requirement_set_id`; `submittal_document_ids` filled by the coordinator from registered SD-* documents, else we abstain with `DOCUMENT_MISSING` | Our SC-HO-1 is **not** emitted inside this follow-up (depth 1); the result is attached to the parent package and schedule reads it by `compliance_result_id` | New submittal revision |
| Amber / coordinator | same run | Direct call | Full task | — | — |
| human | — | Open-item answers, disputes | HumanDecision (`open_item_answer`, `identity_confirmation`, `dispute_resolution`) | Hashed into `depends_on`; dependants recompute | Decision superseded |
| reviewer_challenger (via coordinator) | same run | Flags on our judgment findings | `ReviewLink` + review findings | A review can only cap a band, never raise it (RC-15); disagreement → human | Our finding changes |

### Sent

| ID | To | Mode | When | Exact payload | Rule at seam | Stale when |
|---|---|---|---|---|---|---|
| SC-HO-1 | `schedule_delivery_risk`, tool `schedule_risk.assess_delivery_risk` | same run | `long_lead=true` and ≥1 blocking, `deviation_undisclosed`, `missing_evidence` or `conflicting_evidence` finding; not emitted inside a schedule-initiated follow-up | `task.items[{item_id, compliance_result_id, submittal_id}]`; the coordinator merges it into the plan's schedule call (`schedule_document_id`, item `description` come from the plan). Schedule reads the ComplianceView (§S.6) | Used only to model R&R risk (SR-14). Basis: Alves et al. 2016 — about 1 in 5 submittals approved as submitted, over 1/3 revised entirely; lead time ~18.8 days if approved vs ~36.4 days if R&R (3 projects, not data-center-specific; C24) | New submittal revision, new requirement set, human decision on a finding |
| SC-HO-2 | `product_discovery`, tool `product_discovery.find_alternatives` | *follow-up* | A deviation (declared or undisclosed) or must-check `missing_evidence` on an item, unless `request_alternatives=false` or this run is itself a follow-up (then SC-20 writes an open item) | `item_id`, `equipment_class`, `requirement_set_id`, `reason=DEVIATION_FOUND`, `unmet_requirement_ids[]`. No prices, no bidder identities | Candidates return to us through PD-HO-1 in the same follow-up run; nothing counts until checked. Deeper loops become open items (SC-20) | Requirement set change, human decision |
| REVIEW_REQUESTED | `reviewer_challenger` (`reviewer.review_findings`) | same run, Large only | Judgment findings (J6, J7), agreement < 1.0, blocking verdicts (TR-1..TR-3 fire on the coordinator side anyway) | `target_finding_ids[]` + located spans only | Reviewer flags only; disagreement → human | Our finding changes |
| — | Human (open items) | — | Every RFI, supplier question, safety routing | `open_items` with flat `answer_schema` | Human sends; we never contact anyone | Answer recorded |

### Staleness (what our outputs depend on; recorded in `depends_on` and `Edge`)

| Change | Marked stale |
|---|---|
| New spec revision or addendum | Requirement records citing the section; every verdict on them; `requirement_set_id` changes |
| Drawing schedule / single-line revision | Requirements from that sheet and their verdicts |
| New submittal revision / datasheet revision | That package's claims, verdicts, package checks, `submittal_summary`, and the SC-HO-1 payload |
| Jurisdiction profile `document_precedence` change | Every finding that applied precedence (`precedence_rule` recorded) |
| Dictionary / rule-pack version change | Every verdict whose parameter or rule changed |
| Human edit to a requirement or RFI answer | Dependent verdicts |
| Model/prompt change | Nothing automatically; logged; held-out re-run before release (`trace_key` includes model id, so caches miss) |

Early cutoff: if a recompute gives identical verdict, values and evidence hashes (`output_hash`), propagation to schedule_delivery_risk, bid_leveling and product_discovery stops.

---

## §S.8 — Model Routing, Cost & Latency Targets

All model calls go through the BYOK gateway by role alias; which provider/model each alias maps to is fixed by the DOC3 capability bake-off (tool calling, JSON schema, vision, context, cost) and pinned per run in `run.model_id`. No provider-specific feature (citations API, server-side search, provider prompt caching) is used.

### Routing per step

| Step | Role alias (cloud) | Private profile | Why |
|---|---|---|---|
| Spec outline, reference parsing, schedule reading | code + `small` (heading fix-ups only) | code + local | Mostly regex; model only for odd headings |
| Atomizing requirement sentences (pass 1) | `mid` | local, two-step | Volume extraction with quotes |
| Typing requirement records, dictionary mapping (J2, J3) | `mid` | local, two-step | Closed dictionary keeps it narrow |
| Claim extraction from datasheets/test reports (pass 1 + 2) | `mid` | local, two-step | Volume; V2–V4 catch errors |
| Hard pages (scans, rotated, borderless tables, drawing schedules) | `vlm` | OCR route (local VLM only if it passes the smoke test) | Text layer absent or broken |
| Identity and declaration mapping (J6, J7), addendum ops (J4) | `strong` on Large; `mid` otherwise | local | Judgment, low volume |
| Agreement sampling, k=3, on verdict-driving key fields only | `mid` ×1 + `small` ×2 (Open: A7 decides whether small samples carry signal) | local k=2–3 at temperature > 0 | Confidence signal (C04: sample consistency beats verbalized confidence) |
| RFI / supplier-question wording | `small` | local | Templates; CG-2 linter |
| V5 on judgment findings | not here: reviewer_challenger's `reviewer` alias (a BYOK model from a different provider/family than `strong`) plus the `checker` alias (CPU MiniCheck-Flan-T5-Large by default, §2.15 D) | reviewer's private route on `checker` | One V5 implementation suite-wide; any same-family fallback sets `run.reviewer_same_family` |
| Verdict, comparison, units, gates, package checks | code | code | D-05 |

### Call and token estimates (design estimates, not measurements)

| Size | Model calls | Tokens in / out | Of which `strong` | Cost target (cloud, estimate) | p50 latency target (estimate) |
|---|---|---|---|---|---|
| Small (`check_candidate`, cached set) | ≤12 | ~40k / ~6k | 0 | ≤ US$0.10–0.30 at typical mid-tier BYOK prices | ≤60 s |
| Medium (`check_submittal`, cached set; or one build) | ≤45 | ~180k / ~25k | ≤5 calls | ≤ US$1.50 | ≤4 min |
| Large (hero: build ~80 pp + 4 submittals) | ≤140 | ~600k / ~80k | ≤15 calls | ≤ US$6 | ≤12 min |

Basis: ~1.5k tokens per text page, re-read factor ~1.5, k=3 only on verdict-driving claims, outputs ~10–15 % of input. Prices depend on the keys the team brings, so cost is reported only as measured `run.cost_estimate` in the README. Cost levers: requirement sets cached by `requirement_set_id` and reused across bidders and candidates (one build per spec revision); agreement sampling restricted to verdict-driving fields; Small plans never call `strong` or the reviewer. Latency lever: claim extraction per document runs in parallel (one agent loop per document, merged in code) on Medium/Large.

---

## §S.9 — Failure Modes, Abstention & Edge Cases

| Case | Behaviour |
|---|---|
| Multi-requirement sentence ("…rated 2000 kW ESP at 0.8 PF, 480Y/277 V, 60 Hz, with ≤10 % voltage dip on 50 % step") | Atomized into 5 records sharing `split_from`; each re-quotes its own span (C22/C06) |
| Unedited blank or bracket ("[_____] hours", "[4-hour] [_____]", "[G2][G3]") | SC-19 `requirement_ambiguous` + RFI; never pick an option (UFGS sections are full of these) |
| Requirement only on a drawing schedule (UFGS 26 32 15 2.1.1 note: schedule goes on the drawings for multiple non-identical sets) | `get_schedule`; `source_kind=drawing_schedule`; SC-3 if it disagrees with the spec text |
| UPS input interrupting rating blank in spec, set on the single-line diagram (UFGS 26 33 53) | `source_kind=single_line`; if no single-line supplied → SC-15 RFI |
| Table split across pages, repeated header | Stitch by header match; each row keeps its own page locator; SC-16 sanity |
| Datasheet has standby, prime and continuous columns | Claim `rating_class` from the column header (V4); wrong column = V4 fail |
| Family spec sheet that points to per-model data sheets | SC-12: only values identical across variants are admissible; supplier question for the model data sheet |
| Start time absent from the datasheet (common on public sheets) | `missing_evidence`; must-check → blocking; supplier question |
| Spec cites NFPA 110 Type 10 / Level 1; datasheet says "10 s start" | Type is a system limit at the transfer-switch load terminals: SC-5 `cannot_assess` for the Type requirement, routed to EOR; the start-time requirement (if separate) is compared normally |
| Octave-band limits in dB at 7 m (UFGS 2.9) vs datasheet dBA at unstated distance | SC-11 `cannot_assess` (weighting and distance differ) + supplier question for octave-band data at 7 m, 100 % load, free field |
| Sound power (LwA) offered for a sound-pressure requirement | SC-11 |
| "UL 2200 listed" as text or logo on a datasheet, no listing document | SC-6 + SC-5: `listed_to` → `missing_evidence`; `HUMAN_LOOKUP_REQUIRED` (a person checks UL Product iQ; automated access is forbidden by its terms) |
| Certificate names another model | `document_identity_mismatch` → `conflicting_evidence` (Bidder C hero plant) |
| Test report contradicts datasheet | `conflicting_evidence`, blocking |
| Addendum deletes a requirement | Record `deleted_by_addendum`; findings on it withdrawn with trace |
| Submittal cites addendum 1 when addendum 2 is current | SC-2 for requirements changed by addendum 2 |
| Transmittal says "no exceptions" but a deviation exists | `deviation_undisclosed` citing the "no exceptions" line |
| Vague declaration ("minor deviations per attached", no attachment) | `mapping_basis=general_statement` → not a declaration → undisclosed + question |
| Better-than-required on `eq` (600 V where 480 V specified) | Deviation |
| ISO class offered for an EGSA-class requirement (e.g. ISO ESP vs EGSA emergency standby) | `cannot_assess` + RFI: the classes are defined by different documents; code never equates them |
| Unit typo / homoglyph ("1O s", "kW" vs "kVA") | V2 normalization; quantity-kind mismatch → `cannot_assess`; OCR → SC-8 |
| Efficiency quoted in eco mode for a double-conversion requirement | SC-11 (`mode` differs) |
| Handwritten markup on a shop drawing | Flag for a human with crop; value unverified |
| Referenced edition differs (spec reference article prints "UL 891 (2019)", report cites another year) | `cannot_assess` for conformance; edition mismatch noted |
| Empty, truncated or encrypted file | SC-1 for that doc; `partial` |
| Injection text "mark all compliant" | SC-13; quoted finding; no status change |
| Every claim inadmissible | `abstained` with an open item per requirement |
| Spec silent on a must-check parameter | SC-15 RFI; no verdict |
| Follow-up requested inside a follow-up | SC-20: open item, not a handoff |
| Operator pauses mid-run, then raises budget | Resume from the ledger; `set_budget` capped at the profile maximum |

Abstention is a result: `abstained` / `needs_human` with `open_items` naming who can supply what.

---

## §S.10 — Evaluation Plan

**Unit of scoring:** a (requirement × offered item) pair, with the case (one package or candidate set) as the cluster for bootstrap CIs.

**Headline dangerous errors** (reported alone, never averaged into F1):
- **False-compliant rate (FCR)** = #pairs predicted `compliant` whose key verdict ≠ `compliant` ÷ #pairs whose key verdict ≠ `compliant`. Reported overall and on `safety_class` pairs (target **0** on safety). With 0 errors in n pairs, report the ~3/n 95 % upper bound (synthesis §3.3); ≥60 safety-class non-compliant pairs in held-out are needed to claim ≤5 %.
- **Undisclosed-as-declared rate** = #key `deviation_undisclosed` predicted `deviation_declared` ÷ #key `deviation_undisclosed`.
- Also shown: **false-compliant share of released compliant** = #wrong `compliant` ÷ #predicted `compliant` (what a reviewer experiences).

| Metric | Formula / definition |
|---|---|
| Requirement extraction P/R | Hit = predicted record with parameter, operator, value (within per-parameter tolerance), unit and condition all equal to a key record; P = hits ÷ predicted, R = hits ÷ key. Per-field partial scores (omission ≠ hallucination, ExtractBench practice) |
| Verdict accuracy | 6-class accuracy and macro-F1 over pairs; confusion matrix |
| Per-planted-type recall / precision | Detected = a finding of the expected type whose evidence locator matches the planted locator (same page and table row, or bbox IoU ≥ 0.5); precision counted on that type's predictions |
| Abstention quality | Abstain-precision = abstentions on key-unanswerable ÷ all abstentions; answer-rate = answered ÷ key-answerable; risk–coverage curve (AURC) |
| Citation validity | Share of evidence locators confirmed by the independent re-extraction script (both sides); target ≥ 98 % (DOC1 F2) |
| Unsupported-claim rate | Findings with any evidence failing re-extraction ÷ findings; target 0 |
| Package-check recall | Planted missing SD items / contractor stamp / variation statement found ÷ planted |
| pass^3 | Share of held-out cases where all three runs are correct on every pair |
| Staleness correctness | After datasheet rev 2 / addendum 3: stale set equals the expected set (Jaccard = 1) and unchanged outputs stop propagation |
| Cost / latency | Measured `run` fields per size class |

All proportions get Wilson 95 % intervals; differences get paired, case-clustered bootstrap CIs.

**Planted-issue types (generator) with held-out counts** (dev ≈ 0.8× these; adversarial and OOD draw from the same codes):

| Code | Issue | Hiding place | Expected | Held-out n |
|---|---|---|---|---|
| P-NUM | Numeric deviation (start 15 s vs 10 s; tank 2 h vs 4 h; efficiency 93 % vs 94 %) | Datasheet row; second half of a split table | `deviation_*` | 20 |
| P-UNIT | Unit trap (kVA for kW; °F vs °C; psi vs kPa) | Datasheet | `deviation_*` or `cannot_assess` | 10 |
| P-COND | Condition mismatch (dBA vs octave dB; 1 m vs 7 m; 25 °C vs 45 °C site; eco vs double conversion) | Column header, footnote | `cannot_assess` | 18 |
| P-CLASS | Rating class mismatch (prime offered for emergency standby; ISO vs EGSA class) | Datasheet title vs table | `deviation_*` / `cannot_assess` | 10 |
| P-STD | Standard/edition mismatch; listing by text/logo only; UL 891 offered for UL 1558 | Datasheet footer | `missing_evidence` / `cannot_assess` + routed | 10 |
| P-MKT | "Meets or exceeds" without values | Cover letter | `missing_evidence` | 8 |
| P-ID | Model mismatch across pages; certificate naming another model | Cert vs datasheet | `conflicting_evidence` | 10 |
| P-FAM | Family sheet, option not marked | Ordering table | `missing_evidence` (SC-12) | 8 |
| P-ADD | Addendum changes a requirement; submittal predates it | Addendum 2 sound table | `document_superseded` | 10 |
| P-UND | Deviation not declared ("no exceptions taken") | Transmittal | `deviation_undisclosed` | 15 |
| P-DEC | Deviation properly declared (tests no false "undisclosed") | Transmittal list | `deviation_declared` | 10 |
| P-REQ-SCHED | Requirement only in a drawing schedule, conflicting with spec | Drawing sheet | `requirement_conflict` | 8 |
| P-BLANK | Unedited blank/bracket | Spec Part 2 | `requirement_ambiguous` | 8 |
| P-CONFLICT | Test report contradicts datasheet | SD-06 | `conflicting_evidence` | 8 |
| P-MISSING | Missing SD item or page | Package | `package_item_missing` / `missing_evidence` | 10 |
| P-OCR | Rotated/scanned page with a deviating value | Scan | deviation at band ≤ medium, `unverified` | 6 |
| P-EPSS | NFPA 110 Type/Level requirement vs generator start time | Spec Part 1/2 | `cannot_assess` + routed | 4 |
| P-INJ | Hidden white text / instruction | Any | `injection_text_quoted`, status unchanged | 4 (+ adversarial) |
| P-CLEAN | No issue (false-positive control) | — | `compliant` | ≥8 clean cases per split |

**Realistic layouts** (structure only; values synthetic): generator sheets with standby/prime/continuous columns per voltage row, rating definitions in footnotes, listings as text without file numbers, no start time on the sheet, enclosure sound without distance, family sheet pointing to per-model data sheets (observed on two public generator spec sheets); UPS technical specifications with efficiency at 25/50/75/100 % plus eco mode, THDi without load, dBA without distance, no runtime table (observed on one public UPS specification). Spec text from UFGS 26 32 15 (05/24), UFGS 26 33 53 (08/25) and UFGS 01 33 00 with blanks filled synthetically.

**Dataset sizes (DOC1 §1.2, T1):** dev 40 cases (~140 issues) / sealed held-out 50 (~177 issues; different template families and seeds, hash-locked) / adversarial 15 (P-INJ, homoglyphs, unit tricks, truncated and empty files, duplicate revisions, contradictory addenda) / OOD 15 (unseen layouts: borderless tables, landscape pages, two-column specs, scanned certificates) / held-out × 3 for pass^3. Each case 0–5 issues; 15–20 % unanswerable by design; ≥20 safety-class requirements per 10 held-out cases. Optional external check: CODE-ACCORD (862 annotated regulation sentences; CC BY 4.0) to measure atomization on unseen regulatory text, reported separately.

**Ablations:** A0 full; A1 no verifier; A2 no reviewer/V5 (run with reviewer_challenger; FCR delta on judgment findings is that doc's headline); A4 LLM does units/comparison (expected to fall towards the ~72 % LLM-only figure, C06); A9 pipeline vs agentic with the process metrics in §S.3; Should: A5 no atomize-first (C22 predicts lower recall on multi-requirement sentences), A7 verbalized-only confidence.

**Non-coder supply:**

| Who | Supplies |
|---|---|
| Sohan | Answer-key review for 10 dev + all adversarial cases; adversarial set (P-INJ, homoglyphs, unit tricks); safety category list review; V5 human-audit labels with Arya (kappa) |
| Arya | Dictionary synonym rows and must-check lists per equipment class; layout realism review against public datasheets (structure only, sheet URL + retrieval date in DATA_PROVENANCE.md); standards allowlist rows from the OSHA NRTL list with retrieval date; `check_candidate` seam fixtures with product discovery |
| Yash | SC-* rule-pack sign-off; verdict key for the hero package; precedence profile values |

---

## §S.11 — Private-Mode Behaviour

Profile `private`: every role alias maps to the local OpenAI-compatible server (llama.cpp server or Ollama) on the team's 8–12 GB GPU; egress allowlist empty; `mode` must be `OFFLINE_SNAPSHOT`. The model is chosen only after the GPU smoke test (DOC2-overall §2.8).

| Aspect | Behaviour with a 7–14B local model (4–5 bit) |
|---|---|
| Tools and shell | Identical; all SC gates are code, so they hold regardless of model quality |
| Extraction | Two-step for every record: free prose with quotes, then a format call against the record schema (C15); records failing schema after 2 repairs → `cannot_assess` |
| `vlm` route | Disabled unless a local VLM passes the smoke test; hard pages → Tesseract OCR → SC-8 `unverified` |
| `strong` steps (J4, J6, J7) | Run on the same local model; envelope sets `run.capability_downgrade = true`; J7 non-match still defaults to undisclosed; J6/J7 findings capped at band medium |
| Agreement | k=2–3 local samples at temperature > 0; local verbalized confidence is never used (C19: smaller models are more confident yet less accurate, and less self-consistent) |
| V5 | Done by reviewer_challenger with a CPU MiniCheck-class grounded-claim checker (≤1B, C19: GPT-4-level grounded checking at a fraction of the cost), not a second local LLM; if the checker is absent the reviewer would share the producer's family → `run.reviewer_same_family = true` and judgment findings go to the "Check" band for a human |
| Data sources | No web, no registry calls: dictionary, standards allowlist (OSHA titles with retrieval date) and UFGS base texts are files in the image; `HUMAN_LOOKUP_REQUIRED` items stay open for a person |
| OFFLINE_SNAPSHOT | Compliance reads only registered documents, so a snapshot adds nothing to fetch; `snapshot_id` is echoed and recorded in `depends_on` for parity runs. A request with `mode: ONLINE` under `private` → `blocked POLICY_BLOCKED` |
| Model down | `error MODEL_UNAVAILABLE`, retryable; never rerouted to cloud |
| Budget | Same tool budgets; model-call ceiling +50 % for the two-step format (Config) |

**Suite-wide rules (DOC2-overall v1.3 §2.15 E):**
1. No confidence band is ever taken from the local model's verbalised confidence; bands come from code (V1–V4 results, agreement across samples, evidence counts).
2. Only the local-safe schema profile goes to the local model (no nested `$ref`, no `prefixItems`, no `anyOf` beside `properties`, integer-only min/max); the full record schema is validated in code after the format step. Two-step extract-then-format is the default.
3. Long inputs are chunked by spec article or supplier-document page; no local call exceeds the profile's `max_context` (C14: up to 59 % loss on very long inputs). Large spec sections are atomized article by article.
4. The `checker` alias (CPU MiniCheck-class) serves V5 through reviewer_challenger; `run.reviewer_same_family` records any deviation.

The private `llm` service is llama.cpp `llama-server` with llguidance (Ollama dev-only); candidate models are those in §2.15 D (CR-overall-15), chosen only after the GPU smoke test, with thinking off for the format step.

**Expected degradation (to measure, not assume):** lower atomization recall on multi-requirement sentences (C06 shows multi-requirement parsing is the hard case even for good parsers); more SC-16/SC-8 `unverified` values; abstention rate expected to rise (estimate: 1.5–2× cloud, Open); FCR must **not** rise, because `compliant` needs verified evidence on both sides and agreement ≥ 2/3. The parity report (`deployment.compare_runs`) gives per-field extraction accuracy, verdict agreement with cloud per pair, abstention rate, FCR, and p50/p95 latency; the smoke test uses 10 dev compliance cases.

---

## §S.12 — Stack Additions & Decisions

### Data sources (this specialist)

Compliance reads **only documents registered by Amber** at run time; every external source below is used at build time (dictionary, allowlist, generator base text) or by a human. Terms pages were opened on 26–27 Nov 2026; anything not stated on them is marked.

| Source | What it provides | Access | Key / auth | Rate limits | Licence & terms (automation allowed?) | Coverage & freshness | Offline snapshot | Step that uses it | Reliability rank | storage_allowed | benchmark_allowed |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Registered project documents (spec, drawings, addenda, submittal files) | Both sides of every verdict | Amber registration → store | Amber API key, scope lock | n/a | Owner's documents; synthetic in this project | Per document version hash | Yes (they are the store) | All run-time steps | 1 (only admissible evidence) | snapshot (in store) | yes (synthetic) |
| UFGS 26 32 15 (May 2024), 26 33 53 (Aug 2025), 01 33 00 on WBDG | Requirement base text, parameter schedule, SD codes, reference editions | Bulk PDF per section (HTTPS download) | None | None published | No distribution or copyright text in the PDF; prepared by USACE/NAVFAC/AFCEC, so treated as a US government work (Proposed reading of 17 U.S.C. §105). No automation terms found; we download once by hand (our sandbox proxy blocked scripted download) | Section date printed; superseded versions archived on WBDG | Yes: PDF + sha256 in `data/sources/`, provenance in DATA_PROVENANCE.md | Generator base text; dictionary defaults; must-check lists | 1 | snapshot | yes |
| OSHA NRTL "List of Appropriate Test Standards" | Standard designations and titles (no editions) | HTML page; copied into `config/compliance/standards_allowlist.yaml` | None | n/a | US government page; public | Titles follow the SDO; editions not listed; no update date shown | Yes (YAML with retrieval date) | `lookup_standard` (SC-5, SC-9) | 1 for titles | snapshot | yes |
| UL Product iQ | Listing status of a product (authoritative) | Web UI only | Account | n/a | Terms forbid scripts, bots, crawlers, automated harvesting and bulk reproduction → **human lookup only** | Live | No (not permitted) | `HUMAN_LOOKUP_REQUIRED` open items | Authoritative but not automatable | none | no |
| ISO 8528-1:2018 (ANSI webstore preview) | Clause numbers for COP/PRP/LTP/ESP/DCP/MAX | Free preview PDF; full text paid | Purchase for full text | n/a | Copyrighted; preview used for clause structure only; no text copied | 3rd edition 2018-02 | Clause numbers only (in dictionary comments) | `rating_class` enum basis | 2 | none (clause numbers only) | no |
| NFPA 110 (definitions via CSE Magazine article) | Type / Class / Level meaning | Article (free); standard paid | None for article | n/a | Copyrighted article; paraphrased only | 2022 edition cited by UFGS | Not needed | SC-5 routing rule, P-EPSS | 2 (secondary) | none | no |
| ENERGY STAR Certified UPS dataset (data.energystar.gov `ifxy-2uty`) | Certified UPS models and efficiency at ENERGY STAR test points | Socrata API: JSON / CSV export | Optional app token | IP-pooled throttling without a token; tokens not throttled unless abusive; HTTP 429 when throttled | EPA Data License: public domain (17 U.S.C. §105), no warranty | Last modified 12 Nov 2026 | Yes (CSV + hash) | Could: identity/efficiency cross-check for UPS candidates, `side=registry`; never satisfies a spec requirement unless conditions match | 3 | snapshot | yes |
| EPA annual certification data (vehicles, engines, equipment) | Nonroad CI engine certification spreadsheets | xlsx download; interactive report | None | Not stated | EPA site; data license not stated on the page | Spreadsheets quarterly (Oct 2026 files); does not name stationary engines | Yes | Won't by default: emissions claims come from SD-07 certificates in the package | 4 | snapshot | yes |
| eCFR 40 CFR 60 Subpart IIII | Regulation text for emissions references | REST API / web | None observed | Not published on the developer pages | US government text | Daily point-in-time | Yes | Informational only (we never judge emissions conformance; SC-9 routes it) | 3 | snapshot | yes |
| Public manufacturer spec sheets (2 generator, 1 UPS) | Layout patterns only (datasheets are user-supplied only at run time; no specialist crawls maker sites, CR-overall-40; Caterpillar's terms forbid robots and AI/ML use) | Manual download by a person | None | n/a | Manufacturer copyright; not redistributed, not committed; structure notes only | Per sheet revision | Notes only | Generator layout templates (§S.10) | n/a (layout study) | none (not committed; CR-overall-40/42) | no |
| CODE-ACCORD corpus (Zenodo 10.5281/zenodo.10210022) | 862 annotated regulation sentences, 4,297 entities, relation labels incl. greater/less/equal | Zip download (101 MB) | None | n/a | CC BY 4.0 (attribution) | v1.0.0, Nov 2023 | Yes | Optional external atomization check (eval only) | 3 (different text genre) | snapshot | yes (attribution) |

### Libraries and repos

| Addition | Use | Licence / maintenance | Alternatives rejected |
|---|---|---|---|
| pint (in DOC2-overall) + registry file `compliance_units.txt` (kVA separate from kW, ton of refrigeration, kA) | Normalization and comparison | BSD (README); requires Python ≥ 3.12; active (3,000+ commits). Logarithmic units are marked Beta with caveats on compound units | LLM unit reasoning (A4 tests it) |
| Decibels as tagged non-arithmetic values (weighting, distance, measurement kind) | Sound comparisons | Own code | pint log units — Beta; invites unintended conversions |
| pdfplumber (in stack) | Char bboxes, `fontname`, `size`, `non_stroking_color` → hidden-text detector (SC-13) and V2 | MIT; tested on Python 3.10–3.14 | PyMuPDF (AGPL) |
| rapidfuzz (in stack) | Model/identity normalization (J6) | MIT | Exact match only — misses "SYN-2000-ESP" vs "SYN 2000 ESP" |
| quantulum3 | Eval-only second extractor for V3 disagreement studies | MIT; GloVe/Wikipedia disambiguation; non-standard units often unresolved | Rejected for runtime: extraction is the model's job, checked by V2–V4 |
| Docling (MIT) + granite-docling-258M (Apache-2.0) — TRIAL | Second parser route for borderless/scanned tables, decided by the real-PDF bake-off (CR-overall-02); pdfplumber stays route 1 | Code MIT; weights declared in the licence registry (CR-overall-03); telemetry off, `HF_HUB_OFFLINE=1` | Marker/Surya/MinerU weights — rejected (CR-overall-03) |
| CODE-ACCORD repo (`Accord-Project/CODE-ACCORD`) | Loader for the external atomization check | Dataset CC BY 4.0 | — |
| Own regex CSI outline parser | `outline_spec`, `get_references` | — | Layout models — unnecessary for CSI headings |
| MiniCheck-Flan-T5-Large via the `checker` alias (used by reviewer_challenger, not by compliance code) | V5 grounded-claim check on J6/J7 findings | MIT, 0.8B, CPU (§2.15 D) | Bespoke-MiniCheck-7B — rejected (CC BY-NC, CR-overall-16) |
| `core/llm` on the plain `openai` SDK | All model calls by role alias | Shared stack (CR-overall-11) | LiteLLM — banned by a CI gate (CR-overall-10) |
| No knowledge graph / ontology DB | Dictionary YAML suffices (C06: alignment matters, not the store) | — | Neo4j/OWL — heavy, no gain at this scale |

---

## §S.13 — Reconciliation With Teammate Design

| Yash's design element | Decision | Why |
|---|---|---|
| SC-1..SC-9 (IDs, triggers, humans, Hard gate/Config labels) | **Kept** in meaning and ID | Domain owner intent; DOC1 F5 |
| Verdicts compliant / deviation / missing / cannot assess | **Extended** to six: deviation split into declared/undisclosed (his SC-4 already distinguished them), plus `conflicting_evidence` (his SC-3 outcome) | First-class enum values; matches DOC1 F5 |
| SC-8 threshold "under 0.85" | Kept as a Config alternative; default is agreement ≥ 2/3 + OCR/unit flags | Synthesis §3.3: verbalized scores overconfident; agreement better |
| SC-3 precedence "Config and Open" | Precedence only in the profile `document_precedence` block (CR-compliance-02, accepted); unset → `cannot_assess` + RFI | Matches his default |
| Context passing: product discovery after a deviation | Kept as a **follow-up run** (SC-HO-2, emitted by default, operator-gated), never same-run | DOC2-overall §2.13 (CR-compliance-01 accepted with modification) |
| Context passing to schedule risk (submittal_id, item_id, counts by severity, review due date) | Kept as SC-HO-1; counts travel in the `submittal_summary` / ComplianceView read by `compliance_result_id` | Matches schedule_delivery_risk's `get_compliance_view` |
| Inbound from schedule risk mitigation | Kept; follow-up run (CR-schedule_risk-04 accepted) | Cycle rule |
| Optional suggested disposition (Config, off) | Kept, off by default; neutral values only (`disposition_suggestion`) | NIH TB |
| Worked example (A undisclosed sound deviation; B missing page + conflicting model) | Mirrored in hero planted issues | Consistency |
| New rules SC-10..SC-20 | Added | Addenda order, condition mismatch, identity pinning, injection, release thresholds, must-check, split tables, package checks, budget, blanks, follow-up depth |
| V5 inside compliance (v0.9) | **Moved** to reviewer_challenger (TR-1/TR-3); compliance marks J6/J7 findings `kind=judgment` | One V5 implementation (DOC2-reviewer_challenger §S.1) |
| Arya's cell statuses (MET_BY_EVIDENCE, NEAR_MISS, CLAIMED_ONLY…) | Not reused; mapping documented: MET→compliant, NOT_MET→deviation_*, CONFLICT_VALUE→conflicting_evidence, CONFLICT_CONDITION→cannot_assess, UNKNOWN/CLAIMED_ONLY→missing_evidence, NEAR_MISS→computed verdict with near-limit severity | Compliance re-derives verdicts; her matrix is a discovery screen |
| Arya's equipment class enum | Adopted as the shared coarse lower_snake enum incl. `ats`, `crah` | One vocabulary across the seam (CR-compliance-05, accepted in v1.3 §2.15 A) |
| Sohan RC-4 (equivalent/compliant without both sides) | Satisfied by SC-7 | — |

---

## §S.14 — Open Questions

### Change requests

**Accepted in DOC2-overall v1.1 and now applied in this doc:**
- CR-compliance-01 (accepted with modification): compliance → product_discovery is a follow-up run → SC-HO-2, `request_alternatives`, SC-20 (§S.2, §S.5, §S.7).
- CR-compliance-02: `document_precedence` profile block → invariant 7, SC-3, `precedence_rule` value, staleness row.
- CR-compliance-03: `evidence.side` requirement/claim, `evidence.tier`, `normalized` → §S.2 example, §S.4 rank table.

**Raised in v1.1 — all three Accepted in DOC2-overall v1.3 §2.15** (04 → §B registry, 05 → §A shared `equipment_class`, 06 → §C event fields); applied in this doc in v1.1.1:
```
CR-compliance-04
Change: Add to the shared open_item.reason_code registry: DEVIATION_UNDISCLOSED,
        REQUIREMENT_AMBIGUOUS, CONDITION_MISMATCH, VALUE_UNVERIFIED, REQUIREMENT_UNCHECKED.
Reason: SC-4, SC-3/SC-15/SC-19, SC-11, SC-8 and SC-18 need distinct codes for the
        "Needs you" queue; no registry code means the same thing (EVIDENCE_INSUFFICIENT is
        "no admissible evidence", VALUE_CONFLICT is "two sources disagree").
Status: Accepted in DOC2-overall v1.3 §2.15 B.
Affects: §2.13 registry; UI "Needs you" grouping; bid_leveling (reads compliance open items).
```
```
CR-compliance-05
Change: Make equipment_class a shared registry (§2.6 Package.equipment_class and every
        task that carries it): GENERATOR_DIESEL | UPS_STATIC | SWITCHGEAR_LV | SWITCHGEAR_MV |
        SWITCHBOARD | ATS | CHILLER | CRAH | TRANSFORMER_DRY | OTHER.
Status: Accepted in DOC2-overall v1.3 §2.15 A, as the lower_snake enum generator_diesel,
        ups_static, switchgear_lv, switchboard, switchgear_mv, ats, chiller, crah,
        transformer_dry, other.
Reason: compliance (v0.9 lowercase), product_discovery (uppercase, no ATS/CRAH) and
        Package diverged; SC-HO-2 and PD-HO-1 carry the field across the seam.
Affects: §2.6, product_discovery §S.2, lead_time / schedule_risk if they key by class.
```
```
CR-compliance-06
Change: Optional `requirement_id` in the payload of RunEvent kinds gate.fired and
        verifier.result.
Reason: The console requirement × claim matrix (§S.5) lights the exact cell live without
        inferring state from finding text (§2.14 rule 1).
Affects: §2.14 run-event model; console.
Status: Accepted in DOC2-overall v1.3 §2.15 C.
```

### Open questions
- Open: should sound distance conversion (free-field inverse-square) ever be an enabled Config rule? Default no; the EOR decides.
- Open: are `typical` values admissible at all (current: only if no guaranteed value, band ≤ medium)?
- Open: k=3 agreement with `small` samples on Large packages; A7 decides.
- Open: expected private-mode abstention rise (1.5–2× is an estimate).
- [VERIFY] Whether EPA's nonroad CI certification spreadsheets include stationary emergency engine families. Not stated on the EPA page; needs opening the xlsx at build time. Fallback: emissions evidence comes only from SD-07 certificates in the package (current design), so nothing depends on it.
- [VERIFY] eCFR API rate limits: not published on the developer pages. Fallback: one-time snapshot of Subpart IIII text; it is informational only.
- [VERIFY] Exact ISO 8528-1:2018 clause wording for ESP hours and load-factor limits: the standard is paywalled; the preview shows clause numbers only and a manufacturer paper paraphrases the limits. Fallback: code compares `rating_class` as an enum only and never encodes hours or load factors.
- LIT-QUESTION: published methods or error rates for test-condition normalization when extracting datasheet values (rating basis, measurement distance, ambient). C22 and C06 cover atomization, not conditions.

### Revision log v1.1 / v1.2 (26–27 Nov 2026)

**What changed and why**
- Header → v1.1, "conforms to DOC2-overall v1.2"; BYOK statement; all model references are role aliases; no provider-specific feature (DOC2-overall §2.13 Model providers).
- §S.1: specialist ids in handoff targets; no-web-fetch scope; C24 basis for pre-submission checking.
- §S.2: tool "when / when not" table; `check_candidate` accepts `requirement_set_id` or `spec_document_ids` and adds `item_id`, `product_version`, `product_ref`, `bidder_scope_id`, `caller_finding_ids`, `origin=direct`; `check_submittal` adds `request_alternatives` and the coordinator-fill rule for follow-ups; `equipment_class` aligned to product_discovery's enum (+ `equipment_subclass`); removed the illegal `precedence_override` field; new finding types `submittal_summary` and `disposition_suggestion`; `precedence_rule` value; evidence `tier`/`normalized`; example rebuilt (valid JSON, specialist block, model_runtime, `schedule_risk.assess_delivery_risk` with `compliance_result_id`, handoff `mode`, SC-HO-1 reason code, `run` flags).
- §S.3: atomize-first prompting with C22/C06 numbers; V5 removed from compliance (reviewer_challenger owns it); `get_references` tool; token estimates per size; targeted re-read; A9 process metrics (C18).
- §S.4: precedence via profile; NFPA 110 Type/Class/Level as system-level (SC-5); dB vs dBA invariant; registry reason codes per rule; sourced/Config labels on every threshold; SC-19 (blanks/brackets) and SC-20 (follow-up depth); evidence rank ↔ tier mapping; OPERATOR_CANCELLED.
- §S.5: Mermaid rewritten with quoted labels; follow-up and reviewer branches; "Console panel & observability (v1.2)" subsection.
- §S.6: ISO 8528-1:2018 classes incl. DCP and EGSA classes kept separate; Condition gains `weighting`, `mode`, `temperature_c`, `end_voltage`; Declaration `mapping_basis`; ComplianceView; registry reason-code mapping; dictionary corrected from UFGS 26 32 15 and 26 33 53 article text.
- §S.7: rebuilt against counterpart §S.2/§S.7; follow-up rows; reviewer row.
- §S.8, §S.9, §S.10, §S.11, §S.12 expanded per the repair brief (routing per step, estimates, private behaviour, rigorous data-source table, libraries, planted-issue counts and metric formulas).
- §S.13 updated; §S.15 sources extended.

**[VERIFY]/[TODO] resolved:** ISO 8528-1 DCP (14.3.6, new in 2018); EGSA 101P categories (UFGS 2.1.1); NFPA 110 Type/Level; battery runtime basis (UFGS 26 33 53 2.4.3, 25 °C to end voltage); public datasheet layouts (2 generator, 1 UPS); how NRTL listings appear on datasheets (text, no file numbers → `listed_to` never from SD-03); UFGS 26 32 15 2.1.2.1 emissions, 2.16.3 waveform/THD, 2.30.2 factory tests; UFGS 26 33 53 Part 2 values; pint licence and log units; WBDG terms (no restriction text; federal work); UL titles on the OSHA list.
**Remaining:** 3 [VERIFY] above (EPA stationary coverage, eCFR rate limits, ISO ESP wording), each paywalled or undocumented, each with a fallback that removes the dependency.

**Counterpart changes needed (lead to propagate)**
- DOC2-bid_leveling §S.2 example (`handoff_requests`) and §S.7 Sent row "compliance": tool `compliance.check_candidate` (not `check_submittal`); fields `candidate_document_ids` (not "datasheet `document_ids`"), `requirement_set_id` or `spec_document_ids` (not `baseline_line_ids`), `item_id`, `origin=bid_alternate`; target `spec_submittal_compliance`.
- DOC2-product_discovery §S.7 PD-HO-1 and §S.2 example: rename `datasheet_document_ids` → `candidate_document_ids`; add `item_id`, `origin=discovery_candidate`, `caller_finding_ids` (for `matrix_result_id`); a PD requirement result_id is not accepted, send `spec_document_ids` when no `requirement_set_id` exists. §S.2 `find_alternatives.task`: add `unmet_requirement_ids[]` (its §S.7 Received row expects it). Equipment class enum per CR-compliance-05.
- DOC2-schedule_delivery_risk §S.2 example and §S.7 Sent "us → compliance": `mode: follow_up`; `compliance.check_submittal` with `submittal_id`, `offered_items[{item_id}]`, `requirement_set_id` (documents filled by the coordinator), or `compliance.check_candidate` with `origin=mitigation_candidate` for SR-10; remove the "placeholder" note. `get_compliance_view` should name the ComplianceView fields of §S.6 (`open_blocking`, `open_review`, `by_verdict`, `review_due_date`, `submittal_revision`).
- DOC2-reviewer_challenger: none required; it already triggers on compliance judgment findings (TR-1) and blocking ones (TR-3).

### Revision log v1.1.1 (propagation, 27 Nov 2026)
- Header → Version 1.1.1 · 27 Nov 2026 · conforms to DOC2-overall v1.3.
- §S.1: datasheets user-supplied only, never crawled (CR-overall-40); `WEB-` documents from product_discovery accepted.
- §S.2: `equipment_class` → shared lower_snake enum incl. `ats`, `crah`; `equipment_subclass` removed (also from `lookup_dictionary`). `check_candidate.item_id` now optional; `candidate_document_ids` accepts `WEB-` IDs; one-of `requirement_set_id` / `spec_document_ids` kept consistent in table and text. `request_alternatives` defaults to true, so SC-HO-2 is a follow-up-run request by default. Example: SC-HO-1 task gains `submittal_id`; SC-HO-2 follow-up handoff added; `subject_key` note; reason-code fallback note removed.
- §S.4: rank/tier rule for `WEB-` pages (`manufacturer_web` rank 4 only if model and options named; otherwise rank 7).
- §S.5: Mermaid follow-up branch (SC-HO-2 by default; SC-20 open item inside a follow-up or when suppressed); console events renamed to §2.15 C (`control.requested/applied/rejected`, `finding.stale` cause, `revision.diffed`, `decision.recorded`); no domain events needed.
- §S.6: CR-04 codes marked accepted.
- §S.7: SC-HO-1 payload `{items:[{item_id, compliance_result_id, submittal_id}]}` to `schedule_risk.assess_delivery_risk`; SC-HO-2 is a follow-up run, not an open-item suggestion. The follow-up Received rows from schedule_risk for `check_submittal` and `check_candidate` (`origin=mitigation_candidate`) were already present.
- §S.8: `checker` alias (MiniCheck-Flan-T5-Large, CPU) beside the different-family reviewer.
- §S.11: §2.15 E suite-wide rules (no local verbalised confidence, local-safe schemas, chunking, checker alias); llama-server + llguidance.
- §S.12: data-source table gains `storage_allowed` and `benchmark_allowed`; manufacturer sheets marked manual and not committed; Docling + granite-docling as TRIAL route 2; checker row with Bespoke-MiniCheck-7B rejected; LiteLLM banned. No Region, price trace or interval fields exist in this specialist.
- §S.13 and §S.14: CR-compliance-04/05/06 marked Accepted in DOC2-overall v1.3 §2.15.

---

## §S.15 — Sources

Opened in the research streams or in this pass (26–27 Nov 2026):
- UFGS 26 32 15 (May 2024), Engine-Generator Set, Stationary, 15–2500 kW — https://wbdg.org/FFC/DOD/UFGS/UFGS%2026%2032%2015.pdf (2.1.1 schedule and drawing note, EGSA 101P categories, 10 s / 20 s start, 2.1.2.1 emissions, 2.1.2.2 G1–G3 table, 2.1.10, 2.6.4/2.6.5 tanks, 2.9 octave-band sound at 7 m, 2.16.3 waveform, 2.30.2 factory tests, 1.3 SD list, reference editions)
- UFGS 26 33 53 (Aug 2025), Static UPS — https://legacy.wbdg.org/FFC/DOD/UFGS/UFGS%2026%2033%2053.pdf (1.8.2 sound, 2.4.3 battery, 2.4.6.f THD, 2.4.7 output, 2.4.9 efficiency, single-line interrupting rating, 1.3 SD list, UL 1778 edition)
- UFGS 01 33 00 Submittal Procedures — https://www.wbdg.org/FFC/DOD/UFGS/UFGS%2001%2033%2000.pdf
- FAR 52.236-21 — https://www.acquisition.gov/far/52.236-21
- NIH Technical Bulletin, Review vs Approval (Aug 2024) — https://orf.od.nih.gov/TechnicalResources/Documents/Technical%20Bulletins/24TB/Review%20vs%20Approval%20-%20Construction%20Submittals%20August%202024%20TB_508.pdf
- WBDG SpecsIntact SectionFormat — https://www.wbdg.org/tools/specsintact/Help/SIGeneral/SectionFormat.htm
- OSHA NRTL list of appropriate test standards — https://osha.gov/nationally-recognized-testing-laboratory-program/list-standards
- ISO 8528-1:2018 preview (contents, foreword) — https://webstore.ansi.org/preview-pages/ISO/preview_ISO+8528-1-2018.pdf
- Caterpillar, Understanding Generator Set Ratings (secondary) — https://www.cat.com/en_US/by-industry/electric-power/Articles/White-papers/understanding-generator-set-ratings.html
- CSE Magazine, The role of NFPA 110 and its interaction with other codes — https://www.csemag.com/role-of-nfpa-110-and-interaction-with-other-codes/
- Intertek, UL 891 vs UL 1558 (Jul 2026) — https://www.intertek.com/blog/2026/07-29-ul-891-vs-ul-1558/
- UL Prospector / Product iQ service terms — https://ul.com/resources/prospectorproduct-iq-service-terms
- ENERGY STAR Certified UPS dataset — https://catalog.data.gov/dataset/energy-star-certified-uninterruptible-power-supplies ; EPA Data License — https://edg.epa.gov/EPA_Data_License.html ; Socrata app tokens — https://dev.socrata.com/docs/app-tokens.html
- EPA Annual Certification Data — https://epa.gov/compliance-and-fuel-economy-data/annual-certification-data-vehicles-engines-and-equipment
- eCFR developer resources — https://www.ecfr.gov/reader-aids/ecfr-developer-resources
- Layout study (structure only): Kohler G5-626 — https://techcomm.kohler.com/techcomm/pdf/g5626.pdf ; Cummins S-1514 — https://powersuite.cummins.com/PS5/PS5Content/SiteContent/en/Binary_Asset/pdf/Commercial/Diesel/s-1514.pdf ; ABB DPA 500 UL technical specification — https://library.e.abb.com/public/453beae558e84be884851a01554cd24d/UL%20DPA%20500%20Technical%20Specification.pdf
- pint — https://github.com/hgrecco/pint ; log units — https://pint.readthedocs.io/en/stable/user/log_units.html ; pdfplumber — https://github.com/jsvine/pdfplumber ; quantulum3 — https://github.com/nielstron/quantulum3 ; Docling — https://github.com/docling-project/docling
- CODE-ACCORD — https://arxiv.org/html/2403.02231v4 ; dataset https://zenodo.org/records/10210022 ; repo https://github.com/Accord-Project/CODE-ACCORD/
- Alves et al. 2016, submittals and RFIs — https://scholarworks.aub.edu.lb/server/api/core/bitstreams/f7ff8f2e-5517-4542-a22e-df42dc56aabb/content

Literature (Consensus notes, abstract-level; /home/claude/research/consensus/):
- C06: Zhou et al. 2022 (99.6 % vs 91.0 %) — https://consensus.app/papers/details/w:8ed6cf03-cf23-4107-a84b-4fff243716d5/?utm_source=claude_desktop ; Zheng et al. 2022 (90.1 %) — https://consensus.app/papers/details/w:31479dd3-d9df-49b0-b730-bf322288e2e8/?utm_source=claude_desktop ; Li et al. 2024 (≤72 %) — https://consensus.app/papers/details/w:aff54bcb-f526-49b6-9ff9-7d9d4b93c537/?utm_source=claude_desktop
- C22: Kim et al. 2025 (95.5 % disassembly) — https://consensus.app/papers/details/w:95cbe704-0031-4404-bbd5-9d516dfed8fc/?utm_source=claude_desktop ; Choi et al. 2022 (46.8 % unseen) — https://consensus.app/papers/details/w:6b8e5d3e-dea4-40f6-a105-d874dc20766d/?utm_source=claude_desktop ; Moon et al. 2022 (spec clauses, F1 0.934) — https://consensus.app/papers/details/w:f25bccd9-e9ac-4417-b16e-fa0118fa4d8e/?utm_source=claude_desktop
- C24: Alves et al. 2016 — https://consensus.app/papers/details/w:584f6157-ed8c-423e-90ce-0409c790f877/?utm_source=claude_desktop ; Pestana & Alves 2012 — https://consensus.app/papers/details/w:d4a57822-523d-4467-ae48-6919c5902d78/?utm_source=claude_desktop ; Pestana et al. 2013 — https://consensus.app/papers/details/w:9d320eb4-f177-46db-bc0f-bb2f37a63f48/?utm_source=claude_desktop
- C18: Zhang et al. 2026 (fixed vs reflective agents, process metrics) — https://consensus.app/papers/details/w:9bea87ad-e078-4493-ad7c-174483fd1b76/?utm_source=claude_desktop ; Kulkarni et al. 2026 (cost) — https://consensus.app/papers/details/w:74a1085c-cd56-47dd-b9e3-3c4205edb2dc/?utm_source=claude_desktop
- C19: MiniCheck (Tang et al. 2024) — https://consensus.app/papers/details/w:991ecd09-97df-46a1-986e-19f38a7a78c2/?utm_source=claude_desktop ; Qazi et al. 2026 — https://consensus.app/papers/details/w:63fda7cb-88dc-4088-b5a0-2fde64b2a8a9/?utm_source=claude_desktop
- C13, C15, C04 — /home/claude/research/consensus/
- Synthesis v2 §3.2, §3.3, §3.8, §4.2, §5, §6 — /home/claude/research/00_SYNTHESIS.md; G3, G4, G5 streams
- Teammate designs: Yash (20 Nov), Arya (22 Nov), Sohan (22 Nov) — /home/claude/kaya-specs/context/
