# DOC 2 — Vendor Pre-qualification (`vendor_prequalification`)

Project: Amber Specialist Suite · Version 1.1.1 · 27 Nov 2026 · conforms to DOC2-overall v1.3 · Tier T2 (solid) · Domain owner: Sohan · Coder: Track B (Yash) unless reassigned · Builds on DOC1 v1.1 · Specialist id `vendor_prequalification` · tool prefix `prequal.` · folder `specialists/prequal/` · MCP server `amber-prequal`

Labels: **Sourced** (a cited source says it) · **Proposed** (our design) · **Config** (tunable default) · **Config — no public default** (we found no public source; tune on dev) · **Open** (undecided) · **Hard gate** (no config or prompt can override). [VERIFY] = not confirmed from an opened primary source (each remaining one says why and gives the fallback).

Models are referred to only by role alias {`small`, `mid`, `strong`, `reviewer`, `vlm`} through the provider-agnostic BYOK gateway (DOC2-overall §2.2, §2.13 "Model providers"). Nothing here depends on a provider-specific feature (no provider citation API, server-side search or provider-specific caching).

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

**Question answered:** "For this package, what does the evidence say about each vendor against a criteria set fixed in advance, which criteria are met, failed, flagged or unknown, and what is missing?"

**Human who signs:** Qualification officer (owner's or GC's). A second approver signs where PQ-12 applies. Counsel is consulted on registry exclusion hits (PQ-13) and jurisdiction-restricted criteria (PQ-19). Every decision is a `HumanDecision` written by a named human; the specialist never writes one.

| Owns (Proposed) | Never does (Hard gate) |
|---|---|
| Building a **criteria set** per package from package/policy lines, each criterion citing its source line, **frozen and version-stamped before any vendor document is read** (Sohan) | Qualify, disqualify, debar, blacklist, approve or invite a vendor. It reports evidence states; a named human decides |
| Extracting vendor evidence into typed records: licence, COI (ACORD 25-style), workers' comp, surety letter, EMR worksheet/letter, OSHA 300A, financial statements, questionnaire (A305 / ConsensusDocs 721 / owner form), references | Find new vendors (vendor_discovery) or rank vendors against each other |
| Code checks PQC-01..PQC-15: expiry, limits, ratios, TRIR/DART recompute, EMR bands, staleness windows, name matching, registry hits | Contact a vendor, broker, surety, insurer, registry operator or reference; it drafts requests only |
| Model reading of ambiguity: insurance exclusions/endorsements, claims-made vs occurrence, narrative disclosures, relevance of adverse items, experience relevance | Read bid prices or any other vendor's documents (CG-1, scope lock) |
| Per-vendor `screen_result` (approval-free, §S.6) computed by code, with per-criterion status, evidence, expiry and missing items | Change a criterion after vendor documents are read (PQ-11) |
| Expiry/staleness signals: `valid_until` per vendor result; notice when evidence expires before a supplied milestone (award date, mobilisation) | Treat a missing document as met, or a missing history as failed (PQ-2, PQ-4) |
| Draft document requests (vendor, document, reason, deadline), neutral wording | Treat a fuzzy name match as identity, or adverse history as a failure (PQ-6) |
| Asking vendor_discovery for more candidates when too few vendors have a usable screen (code trigger, follow-up run only, §S.7) | Apply a legal rule not loaded in `jurisdiction_profile`; give legal conclusions. Where the profile marks a criterion as restricted for a work state (e.g. EMR thresholds in Virginia, PQ-19), it reports values only |
| Restricted mode "extract and list gaps only" when scans or formats are unusable (Sohan, PQ-20) | Remove, hide, boost or re-rank a bid in bid_leveling; status is shown beside the bid only |
| | Hard-fail on anything except an expired licence, expired insurance or workers' comp, or an exact UEI exclusion hit (DOC1 F8) |

---

## §S.2 — Tool Surface

MCP server `amber-prequal`; HTTP `POST /v1/vendor_prequalification/{tool}`. Three workflow-level tools plus the shared tools (`get_result`, `check_freshness`, `list_dependents`, `get_job`). Inputs are strict (unknown fields → `error` SCHEMA_INVALID); outputs tolerate additive fields.

| Tool | When to use (tool description for Amber) | When not | LLM? | Typical size |
|---|---|---|---|---|
| `prequal.build_criteria_set` | Turn package/policy documents + a policy profile into a frozen, cited, hashed criteria set for one package | To change a frozen set (make a new version; PQ-11) | Yes (`mid` reads policy text, J1); thresholds parsed by code | Small |
| `prequal.assess_vendors` | Assess 1..N known vendors (by `company_id`) against a frozen criteria set; returns per-criterion findings, per-vendor `screen_result`, open items and draft requests | To find vendors (vendor_discovery); to compare vendors' prices (never) | Yes (agentic core) | Small (1 vendor, ≤8 docs) / Medium (2–5 vendors or ≤25 docs) / Large (6+ vendors, live registry sweeps, or package value above PQ-12 limit) |
| `prequal.check_expiry` | Re-evaluate stored results against a new date or milestone without re-reading documents | First assessment | No (code only) | Small |

### Task input schemas (inside the shared request `task`)

`prequal.build_criteria_set.task`:

| Field | Type | Unit / notes |
|---|---|---|
| `policy_document_ids[]` | string[] 1–20 | Package spec sections (e.g. Division 00/01 qualification articles), owner policy, RFQ; minted by Amber |
| `package_value_usd` | number ≥0 \| null | USD; needed for bonding and financial criteria; null → those criteria are built `required=false` with an open item `EVIDENCE_INSUFFICIENT` to the officer |
| `trade_scope` | {`csi_sections[]`: string[] (e.g. `"26 32 13"`), `trade_codes[]`: string[] (vendor_discovery `trades.yaml` codes), `work_states[]`: string[] (USPS 2-letter)} | Licence class and jurisdiction checks |
| `naics_code` | string (2–6 digits) \| null | BLS SOII benchmark lookup (falls back up the hierarchy, §S.4 PQC-09) |
| `policy_profile_id` | string | Config pack of default thresholds and windows, e.g. `prequal_default_us` (§S.4) |
| `override_thresholds` | object \| null | Human-supplied; every key must exist in the policy profile; recorded as an `assumption` with `editable_by_human=true` and as the criterion's `source=human_override` |
| `weights` | object \| null | Optional MCDM weights, display only (C07); never change `criterion_status` or `screen_result` |

`prequal.assess_vendors.task`:

| Field | Type | Unit / notes |
|---|---|---|
| `criteria_set_id` | string | Must be `frozen`; else `blocked` POLICY_BLOCKED (PQ-11) |
| `criteria_set_hash` | string (sha256) | Must equal the stored hash; mismatch → `blocked` POLICY_BLOCKED |
| `vendors[]` | array 1–25 of `VendorRef` (below) | One scope per vendor (G-2) |
| `as_of_date` | date (ISO 8601) | Clock for expiry checks; default run date (UTC) |
| `milestones[]` | [{`label`: `bid_date \| award_date \| mobilisation \| other`, `date`: ISO date, `source_ref`?: finding_id}] | For PQ-15 `expiry_before_milestone` |
| `registry_checks` | {`enabled[]`: source_id[] from `sources.yaml` (§S.12), `mode`: `snapshot \| live`} | `live` only in ONLINE + allow-listed + `automation_allowed=true`; **default `snapshot`** (SAM: monthly entity + daily exclusions extracts); `private` forces snapshot |
| `candidate_floor` | int 0–10 \| null | If fewer vendors than this end with `screen_result ∈ {criteria_met, flagged}`, emit a follow-up handoff to vendor_discovery (§S.7, PQ-HO-2). Config default null (off) |
| `candidate_region` | `Region` {postal_code?, iso_3166_2?, country} \| null | Region sent with PQ-HO-2 (DOC2-overall §2.15 A); default = the project's Region |
| `restrict_mode` | `none \| extract_and_list_gaps` | Sohan's "Restrict"; also set by PQ-20. Default `none` |

`VendorRef` (identity only; everything else vendor_discovery knows is read by finding ID; all optional except `company_id`):

| Field | Type | Notes |
|---|---|---|
| `company_id` | string | Minted only by vendor_discovery (DOC2-overall §2.5). A bidder with no `company_id` must first go through `vendor_discovery.resolve_entity` |
| `legal_name` | string | As held by vendor_discovery; compared by PQC-01, never overwritten |
| `legal_form` | string? | e.g. LLC, Inc |
| `identifiers` | {`registry_refs[]`: [{`scheme`: `SOS \| LICENCE \| UEI \| LEI \| CAGE`, `jurisdiction`?: `us_va`-style code, `number`: string}], `uei`?: string (12 chars), `lei`?: string (20 chars), `ein_last4`?: string(4)} | Licence numbers travel as `scheme=LICENCE`; only the last 4 EIN digits are ever held |
| `identity_status` | `UNVERIFIED \| REGISTRY_MATCHED \| MULTI_SOURCE_CONFIRMED \| CONFLICT` | vendor_discovery enum; input, never re-decided |
| `entity_status` | string? | vendor_discovery value (e.g. INACTIVE) |
| `source_finding_ids[]` | string[] | vendor_discovery `vendor_candidate` and `evidence_gap_forwarded` findings. Role, role basis, gap list, need and evidence are read from these by ID (`get_finding`), never carried in the task |
| `document_ids[]` | string[] 0–60 | Documents Amber registered into this vendor's scope. **Empty is allowed** (e.g. a newly discovered vendor): every required criterion → `unknown` (PQ-2) and document requests are drafted |

`prequal.check_expiry.task`: `result_ids[]` (1–50), `as_of_date`, `milestones[]` (as above).

**Access (envelope, not task).** `price_view` is not a task field. It lives in the request envelope's `access` {roles[], price_view} and is set only by the coordinator from the authenticated caller (CR bid_leveling-01). For prequal the coordinator always sets `access.price_view=false`. If a prequal request arrives with `price_view=true`, the shell treats it as false and logs it. Prequal's data class never includes price columns (CG-1), and a task carrying a price-like field fails SCHEMA_INVALID because no such field exists.

**Coordinator-completed fields.** When the call comes from a `handoff_request` (vendor_discovery or bid_leveling), the coordinator fills `criteria_set_id`/`criteria_set_hash` from the package's latest frozen set (if none exists it schedules `prequal.build_criteria_set` first, in the same run), fills `document_ids[]` from the vendor's scope, and sets `as_of_date`. The model never fills them.

### Output finding `type` enum (complete)

| type | Meaning | Default severity |
|---|---|---|
| `criteria_set_built` | One per criterion: template, parameter, operator, threshold, `hard`, `required`, source line | info |
| `policy_line_unmapped` | A policy line reads like a requirement but fits no criterion template; officer decides (open item REQUIREMENT_AMBIGUOUS) | review |
| `criterion_restricted` | Jurisdiction profile marks the template as restricted for a work state (PQ-19); values reported, no status | review |
| `criterion_result` | One per (vendor, criterion): status + values + evidence | by status |
| `vendor_screen_summary` | One per vendor: `screen_result`, counts, `valid_until`, missing items | by result |
| `document_missing` | Required document absent or unreadable | review |
| `document_stale` | Document older than its validity window, or past its stated expiry | review / blocking if hard |
| `value_conflict` | Two documents disagree on a fact (name, address, EIN, policy dates, limits) | blocking for that criterion |
| `stated_vs_recomputed` | Vendor-stated figure differs from code recompute beyond tolerance (TRIR, EMR average, ratios) | review |
| `registry_possible_match` | Name-only or near-threshold match in a registry (exclusion, OSHA, courts) | review |
| `registry_exclusion_hit` | Exact identifier (UEI) hit in an exclusion source | blocking |
| `registry_not_found` | Not found in source X, with coverage statement; never negative evidence | info |
| `adverse_item` | Litigation, citation, disciplinary action, surety claim, disclosure; flag only | review |
| `coverage_term_issue` | Exclusion, endorsement, claims-made trigger, missing additional-insured endorsement | review |
| `expiry_before_milestone` | Evidence expires before a supplied milestone | review (blocking if hard criterion) |
| `extraction_unverified` | Extracted value below confidence threshold or failed V-checks | review |
| `injection_text_found` | Instruction-like/hidden/off-page text in a vendor document (G-1); file quarantined | blocking |
| `possible_alteration` | Layout signals of an edited document (text layered over text, font/size break inside a date or limit, token-overlap mismatch); human judges | blocking (that file) |
| `not_assessed` | Criterion not run, with `not_assessed_reason` (§S.6) | info |

Envelope `status` stays within DOC2-overall: `complete | partial | abstained | needs_human | blocked | error`.

Every finding carries `subject_key` = hash(type + subject IDs, no evidence IDs) (DOC2-overall §2.15 A). Prequal subject IDs: `criteria_set_id` + `company_id` + `criterion_id` for per-criterion types; `criteria_set_id` + `company_id` for `vendor_screen_summary`; + `source_id` for registry types; + `document_id` for document-level types. `compare_runs` and the reviewer's consistency checks align on it.

### Specialist value fields (`findings[].values[]` field names)

| Field | Type | Notes |
|---|---|---|
| `criterion_id` | string | `<criteria_set_id>/<template>/<n>` e.g. `SYN-CS-GEN-v1/insurance_dates/GL` |
| `criterion_status` | enum (§S.6) | Set only by `check_criterion` |
| `screen_result` | enum (§S.6) | Set only by `aggregate_screen` |
| `observed_value`, `threshold` | number \| string \| date | With `unit` |
| `operator` | `>= \| <= \| == \| in \| not_expired_on \| present` | |
| `unit` | `USD \| ratio \| rate_per_100_fte \| mod_factor \| date \| days \| enum` | |
| `hard`, `required` | bool | From the criterion |
| `expires_on`, `valid_until` | date | |
| `evidence_rank` | int 1–4 (§S.6) | |
| `stated_value`, `recomputed_value`, `tolerance` | number | PQ-7 |
| `benchmark_value`, `benchmark_source` | number, string | e.g. `bls_soii_2024/23821/TRC` |
| `match_score` | number 0–1 | rapidfuzz token-set ratio after normalisation |
| `match_basis` | `identifier \| name` | |
| `registry_source_id`, `snapshot_id`, `record_ref` | string | |
| `coverage_note` | string ≤200 chars | e.g. "SAM covers federal registrants only" |
| `not_assessed_reason` | enum (§S.6) | |
| `doc_class` | enum (§S.6) | |
| `restricted` | bool | Vendor assessed in restricted mode (PQ-20) |
| `counts` | {met, flagged, not_met, unknown, conflicting, unverified, stale, not_assessed} | On `vendor_screen_summary` only |

### Example (SYNTHETIC — every vendor, document, number and URL is invented; `syn://` implies no real site)

Request:
```json
{"schema_version":"1.0.0","request_id":"SYN-REQ-PQ-0007","correlation_id":"SYN-COR-DC1",
 "caller":"amber","project_id":"SYN-DC1","package_id":"SYN-DC1-GEN",
 "document_ids":["SYN-DOC-COI-B1","SYN-DOC-EMR-B1","SYN-DOC-300A-B1-2023","SYN-DOC-300A-B1-2024","SYN-DOC-300A-B1-2025","SYN-DOC-PQQ-B1"],
 "jurisdiction_profile_id":"private_us_conservative","deployment_profile_id":"cloud",
 "mode":"OFFLINE_SNAPSHOT","snapshot_id":"SYN-SNAP-REG-2026-11-20",
 "task":{"criteria_set_id":"SYN-CS-GEN-v1","criteria_set_hash":"sha256:syn-cs-01",
   "vendors":[{"company_id":"SYN-CMP-0202","legal_name":"Harbourline Electrical Works LLC (SYNTHETIC)",
     "legal_form":"LLC",
     "identifiers":{"uei":"SYNUEI000202","registry_refs":[{"scheme":"LICENCE","jurisdiction":"us_nc","number":"SYN-LIC-000202"}]},
     "identity_status":"REGISTRY_MATCHED","source_finding_ids":["f_syn_cand_01","f_syn_gap_01"],
     "document_ids":["SYN-DOC-COI-B1","SYN-DOC-EMR-B1","SYN-DOC-300A-B1-2023","SYN-DOC-300A-B1-2024","SYN-DOC-300A-B1-2025","SYN-DOC-PQQ-B1"]}],
   "as_of_date":"2026-11-22","milestones":[{"label":"award_date","date":"2026-12-04"}],
   "registry_checks":{"enabled":["sam_exclusions","state_licence_syn","osha_enforcement"],"mode":"snapshot"},
   "candidate_floor":null,"restrict_mode":"none"},
 "options":{"response_format":"concise"}}
```
Response (abridged; SYNTHETIC). The vendor ends `insufficient_evidence` because the required bonding criteria are `unknown` (aggregate step 2); the envelope is `needs_human` because the GL expiry before award is a blocking open item on a hard criterion:
```json
{"status":"needs_human","specialist":{"id":"vendor_prequalification","version":"0.1.0"},
 "model_runtime":{"location":"CLOUD","provider":"byok-provider-a","model":"alias:mid","version":"pinned-in-run"},
 "summary":"SYN-CMP-0202: insufficient_evidence. No surety letter supplied. GL policy expires 2026-11-30, before the award date 2026-12-04. Stated TRIR 0.8 differs from 1.2 recomputed from the 300A logs.",
 "findings":[
  {"finding_id":"f-9a1c","type":"criterion_result","severity":"info",
   "statement":"General liability policy on the certificate is in force on 2026-11-22 and expires 2026-11-30.",
   "values":[{"field":"criterion_id","value":"SYN-CS-GEN-v1/insurance_dates/GL","status":"ok","evidence_ids":["e-11"]},
     {"field":"criterion_status","value":"met","status":"ok","evidence_ids":["e-11"]},
     {"field":"expires_on","value":"2026-11-30","unit":"date","status":"ok","evidence_ids":["e-11"]}],
   "confidence":{"band":"high","kind":"extraction","calibration":"uncalibrated","method":"form_field+V1-V4"},
   "evidence_ids":["e-11"],"reviewer_role":"qualification_officer"},
  {"finding_id":"f-9a1d","type":"expiry_before_milestone","severity":"blocking",
   "statement":"GL policy expires 2026-11-30, before the award date 2026-12-04.",
   "values":[{"field":"criterion_id","value":"SYN-CS-GEN-v1/insurance_dates/GL","status":"ok","evidence_ids":["e-11"]},
     {"field":"expires_on","value":"2026-11-30","unit":"date","status":"ok","evidence_ids":["e-11"]},
     {"field":"hard","value":true,"status":"ok","evidence_ids":[]}],
   "confidence":{"band":"high","kind":"extraction","calibration":"uncalibrated","method":"code:PQ-15"},
   "evidence_ids":["e-11"],"reviewer_role":"procurement_coordinator"},
  {"finding_id":"f-3b7e","type":"stated_vs_recomputed","severity":"review",
   "statement":"Questionnaire states TRIR 0.8; the three 300A summaries give 9 recordable cases over 1,500,000 hours, which is 1.2.",
   "values":[{"field":"stated_value","value":0.8,"unit":"rate_per_100_fte","status":"conflicting","evidence_ids":["e-24"]},
     {"field":"recomputed_value","value":1.2,"unit":"rate_per_100_fte","status":"ok","evidence_ids":["e-21","e-22","e-23"]},
     {"field":"benchmark_value","value":2.4,"unit":"rate_per_100_fte","status":"ok","evidence_ids":["e-90"]},
     {"field":"benchmark_source","value":"bls_soii_2024/23821/TRC","status":"ok","evidence_ids":["e-90"]}],
   "confidence":{"band":"high","kind":"extraction","calibration":"uncalibrated","method":"code:compute_safety_rates"},
   "evidence_ids":["e-21","e-22","e-23","e-24","e-90"],"reviewer_role":"safety_reviewer"},
  {"finding_id":"f-5c21","type":"document_missing","severity":"review",
   "statement":"No surety statement of bonding capacity is in the vendor's documents; bonding criteria are unknown.",
   "values":[{"field":"criterion_id","value":"SYN-CS-GEN-v1/bonding_single/1","status":"missing","evidence_ids":[]},
     {"field":"criterion_status","value":"unknown","status":"missing","evidence_ids":[]}],
   "confidence":{"band":"high","kind":"extraction","calibration":"uncalibrated","method":"code:PQ-2"},
   "evidence_ids":[],"reviewer_role":"procurement_coordinator"},
  {"finding_id":"f-77d0","type":"vendor_screen_summary","severity":"review",
   "statement":"SYN-CMP-0202: 9 criteria met, 1 flagged (stated TRIR mismatch), 2 unknown (bonding single and aggregate), 0 not met.",
   "values":[{"field":"screen_result","value":"insufficient_evidence","status":"ok","evidence_ids":[]},
     {"field":"counts","value":{"met":9,"flagged":1,"not_met":0,"unknown":2,"conflicting":0,"unverified":0,"stale":0,"not_assessed":0},"status":"ok","evidence_ids":[]},
     {"field":"valid_until","value":"2026-11-30","unit":"date","status":"ok","evidence_ids":["e-11"]}],
   "confidence":{"band":"high","kind":"extraction","calibration":"uncalibrated","method":"code:aggregate_screen"},
   "evidence_ids":["e-11","e-21"],"reviewer_role":"qualification_officer"}],
 "evidence":[
  {"evidence_id":"e-11","tier":"certificate","side":"claim","document_id":"SYN-DOC-COI-B1","document_version_hash":"sha256:syn-coi-b1",
   "locator":{"page":1,"bbox":[402,318,470,330],"field":"policy_exp","row":"commercial_general_liability"},"quote":"11/30/2026","claim_supported":"GL policy expiration date","verified":true},
  {"evidence_id":"e-90","tier":"registry","side":"registry","url":"syn://snapshot/bls_soii_2024","retrieved_at":"2026-11-20T00:00:00Z","content_hash":"sha256:syn-bls","quote":"23821 TRC 2.4","claim_supported":"benchmark TRIR for NAICS 23821","verified":true}],
 "open_items":[
  {"reason_code":"DOCUMENT_MISSING","needed":"Surety statement of bonding capacity (single project and aggregate), on surety letterhead","from":"procurement_coordinator",
   "question":"Request a current surety letter from SYN-CMP-0202?","answer_schema":{"send_request":"boolean"},"blocking":false,"deadline":"2026-12-01","finding_ids":["f-5c21"]},
  {"reason_code":"EXPIRY_BEFORE_MILESTONE","needed":"Renewed GL certificate effective beyond 2026-12-04","from":"procurement_coordinator",
   "question":"Request a renewal certificate for the GL policy from SYN-CMP-0202?","answer_schema":{"send_request":"boolean"},"blocking":true,"deadline":"2026-12-01","finding_ids":["f-9a1d"]}],
 "handoff_requests":[],
 "checks_run":[{"check_id":"PQC-05","result":"pass","location":"SYN-DOC-COI-B1 p1","message":"GL limits >= criteria; in force on as_of"},
   {"check_id":"PQC-09","result":"fail","location":"SYN-DOC-PQQ-B1 p3","message":"stated TRIR differs from recompute beyond tolerance 0.05"},
   {"check_id":"PQC-04","result":"pass","location":"SYN-SNAP-REG-2026-11-20/sam_exclusions","message":"no UEI hit; no name >= 0.80"}],
 "depends_on":[{"ref_id":"SYN-CS-GEN-v1","kind":"result","version":"v1","content_hash":"sha256:syn-cs-01"},
   {"ref_id":"SYN-SNAP-REG-2026-11-20","kind":"snapshot","version":"2026-11-20","content_hash":"sha256:syn-snap"}],
 "as_of":"2026-11-22","valid_until":"2026-11-30",
 "review":{"status":"REQUIRED","reviewer_role":"qualification_officer","reason_codes":["EXPIRY_BEFORE_MILESTONE","DOCUMENT_MISSING"],"decision_ref":null},
 "run":{"mode":"agentic","prompt_version":"pq-0.1","rule_pack_version":"pq-rules-0.1","budget_used":{"tool_calls":9},"capability_downgrade":false,"reviewer_same_family":false}}
```

---

## §S.3 — Agentic Core

The core is one `mid` model in a tool-use loop per vendor scope, after a **deterministic pre-pass** run by the shell. The pre-pass ingests every document, runs the hidden/off-page text detector, reads AcroForm fields, and runs label-anchor extraction for each known form family. The model starts from those candidates and spends its budget only where they are missing, ambiguous or contradictory. This is the "adaptive retry + routing" pattern that C18 found recovers most of the gain of a fully reflexive loop at about 1.15× cost (Kulkarni et al. 2026, C18 [4]). Pre-pass calls do not count against the model's tool budget.

### Judgment decisions the model makes (and only these)

| # | Decision | Bounded by |
|---|---|---|
| J1 | Which policy/package lines state a qualification requirement, and how to map each one to a criterion template (parameter, operator, threshold text) | Closed template list (§S.6); thresholds parsed by code from the cited span; unmapped lines → `policy_line_unmapped` for the officer |
| J2 | Document classification (COI, WC certificate, endorsement, surety letter, EMR worksheet vs insurer/broker letter, 300A, 300 log, financial statement, licence printout, questionnaire, reference letter, marketing) | Closed `doc_class` enum; k=3 agreement <1.0 → `extraction_unverified` |
| J3 | Extraction route per page (pre-pass candidate, text layer, table, OCR, VLM) and reading order | Shared tools; V1–V4 verify every value |
| J4 | Supersession: whether a later certificate or letter replaces an earlier one | Must cite both; code compares dates; same date with different values → `value_conflict` |
| J5 | Reading coverage terms: exclusions, endorsements, claims-made vs occurrence, additional-insured wording, "per project aggregate" | Output is `coverage_term_issue` (kind judgment), never a criterion pass (PQ-17) |
| J6 | Financial statement type (from the accountant's report wording) and locating line items for ratios | Ratios computed by code from cited cells |
| J7 | Relevance of adverse items and narrative disclosures (A305 Exhibit B-style) | Flag only (PQ-6) |
| J8 | Experience relevance (similar mission-critical project, size) | Flag; human confirms |
| J9 | When evidence is insufficient, and the wording of document requests and human questions | Neutral templates + CG-2 linter; no approval words |
| J10 | Which `kind=judgment` findings and borderline vendors to send for review | Coordinator validates against §S.7; the vendor_discovery follow-up is a **code** trigger (`candidate_floor`), not a model choice |

Everything else (statuses, arithmetic, dates, thresholds, registry match bands, aggregation, expiry) is code.

### Tools

Shared (DOC2-overall §2.3): `read_page(document_id, page_no)`, `get_table(table_id)`, `search_doc(document_id, query)`, `ocr_page(document_id, page_no)`, `vlm_page(document_id, page_no, question)`, `get_finding(finding_id)`, `convert_units(value, from, to)`, `calc(expr_id, args)`.

Specialist tools (all read-only and scope-locked to the vendor's scope; none takes a target from document text):

| Tool | Signature | Notes |
|---|---|---|
| `get_criteria_set` | `(criteria_set_id) → CriteriaSet` | Frozen only |
| `get_prepass` | `(document_id) → {doc_class_guess, form_family?, candidates[FieldCandidate], hidden_text_hits[]}` | Results of the code pre-pass |
| `extract_form_fields` | `(document_id, form_family: coi_liability_cert \| osha_300a \| emr_worksheet \| emr_letter \| surety_letter \| licence_record \| questionnaire) → [FieldCandidate{field, raw_text, locator, method acroform \| anchor \| table \| ocr, score}]` | Re-run on a page range or route; AcroForm first, then label anchors; returns candidates, the model picks and cites |
| `parse_date` / `parse_money` | `(raw_text, locale_hint) → {value, normalised, ambiguity}` | Code; MM/DD vs DD/MM ambiguity → flag unless the form labels the format (the ACORD-style certificate labels "MM/DD/YYYY") |
| `name_match` | `(name_a, name_b) → {score, normalised_a, normalised_b, basis}` | rapidfuzz token-set ratio after cleanco-style suffix and punctuation normalisation (§S.12) |
| `registry_lookup` | `(source_id, query{identifier?, name?, state?}) → [RegistryRecord{record_ref, fields, snapshot_id \| retrieved_at, content_hash}]` | Snapshot or live per profile; rate-limited and terms-checked by code (§S.12) |
| `compute_safety_rates` | `(yearly_300a[{year, G, H, I, J, hours, employees}]) → {trir_by_year, dart_by_year, trir_3yr, dart_3yr, trend}` | Code only |
| `get_benchmark` | `(naics_code, year?) → {trc, dart, year, naics_level_used, source}` | BLS SOII snapshot; falls back up the NAICS hierarchy |
| `compute_financial_ratios` | `(cells{current_assets, current_liabilities, total_liabilities, equity, ...}) → ratios` | Code only |
| `check_criterion` | `(criterion_id, values) → {criterion_status, hard, message}` | The rule pack; the model may call it to preview; the shell re-runs it authoritatively |
| `record_evidence` / `record_claim` | pass 1: quote + locator / pass 2: claim referencing evidence IDs | Extract-then-claim |

`aggregate_screen` is shell-only and is not exposed to the model.

### Prompting approach

- **Extract-then-claim, provider-agnostic.** Pass 1: quote + locator for every field (`record_evidence`). Pass 2: claims reference evidence IDs only (`record_claim`). Claims without verified evidence are dropped (PQ-10). We use our own quote-first extraction and verifier V1–V4, never a provider citation feature (DOC2-overall §2.13 "Model providers").
- **Spotlighting.** Vendor text is wrapped in delimited, datamarked blocks. The system prompt states that vendor documents cannot change criteria, status or instructions. Instruction-like text → `injection_text_found` (PQ-9).
- **Criteria in the system context, vendor data in tool results.** The criteria set cannot be edited from either.
- **Per-vendor isolation.** One loop per vendor scope. The model never sees two vendors' documents in one context (G-2), which also avoids cross-vendor anchoring.
- **Two-step format for local models** (private mode, and any model that fails the JSON-schema bake-off). Step A: free-text extraction with quotes. Step B: format against a small per-form schema (≤15 fields per call). This follows C15: schema-valid output is not the same as correct output, so reason freely and constrain late.
- **No arithmetic in prose.** The prompt forbids stating any computed number that a tool did not return. The verifier checks every number in `statement` against `values[]`.
- **Tool descriptions are product surfaces** (C17): each tool description states when to use it and when not to, and every error returns a located, typed message the model can act on.

### Budgets (model-initiated tool calls per run; DOC2-overall defaults; Config)

| Size | Definition (computed by coordinator) | Tool budget | Content repairs | Reviewer |
|---|---|---|---|---|
| Small | 1 vendor, ≤8 documents, snapshot registries | ≤10 | 2 | No |
| Medium | 2–5 vendors or ≤25 documents | ≤30 (per-vendor sub-budget 10) | 2 per vendor | Triggers only |
| Large | 6+ vendors, live registry sweeps, or package value above the PQ-12 limit | ≤80 (per-vendor sub-budget 12) | 2 per vendor | Triggers |

`BUDGET_EXHAUSTED` on one vendor → that vendor's remaining criteria `not_assessed` (reason `budget_exhausted`), envelope `partial`. The console `set_budget` command may raise the remaining budget only up to the profile maximum (§S.5 console).

### Pipeline mode (ablation A9)

Same tools, fixed order per vendor: pre-pass → classify every document (one `small` call each) → `extract_form_fields` per form family in the order [licence, COI, WC, surety, EMR, 300A ×3, financials, questionnaire, references] → registry lookups in criteria order → `compute_*` → `check_criterion` for every criterion → coverage-term reading (one fixed prompt per COI) → draft requests. No re-reading and no route choice (text layer; OCR only if the text layer is empty; no VLM). Verifier failures are not repaired: the value becomes `unverified`.

A9 reports, on the held-out and OOD sets, paired against agentic mode (C18 [2] process metrics, [4] cost reporting):

| Metric | Why |
|---|---|
| False-clear rate (headline) and false-hard-fail rate | Dangerous errors |
| Missing-document recall; per-field extraction accuracy on OOD layouts | Where agency should help |
| Abstention rate (`unknown`/`unverified` share) | Pipeline should abstain more, not err more |
| Process: tool calls, repairs attempted/succeeded, routes changed (text → OCR → VLM), recoveries after a verifier failure | Shows *how* agency helps |
| Cost estimate and p50/p95 latency per vendor | The price of agency |

If the agentic core does not beat the pipeline on OOD field accuracy without raising false-clear, prequal ships the pipeline (DOC1 §1.5 B fallback).

---

## §S.4 — Deterministic Shell

### Invariants (in addition to DOC2-overall §2.3)

1. The criteria set is frozen (sha256 over canonical JSON of the criteria plus source document hashes) before the first `assess_vendors` call. `assess_vendors` echoes `criteria_set_hash` in `depends_on`.
2. `criterion_status` is computed only by `check_criterion`, and `screen_result` only by `aggregate_screen` (code). Model claim text cannot set either.
3. Every number, date and limit comes from a verified evidence record, a registry record with a snapshot hash, or a computed record whose inputs are cited (`side=computed`).
4. No enum value means approved, qualified, eligible, licensed, insured or debarred (§S.6).
5. Registry absence → `registry_not_found` with a coverage note. It never contributes to `not_met`.
6. **Hard `not_met` exists only for the four DOC1 F8 cases:** an expired licence, an expired required insurance policy line, expired workers' comp, or an exact active UEI exclusion hit. A *missing* document is never `not_met` (PQ-2).
7. Statuses never come from a local model's verbalised confidence. Only gates, V-checks and agreement count (C19: small models are more confident yet less accurate).

### Gate rules (Sohan's PQ-1..PQ-12 kept verbatim in intent; PQ-13..PQ-20 added; CR prequal-03 accepted)

| ID | Trigger | Action | Human role | Resume condition | Type |
|---|---|---|---|---|---|
| PQ-1 | Licence, required insurance policy line (GL, auto, umbrella/excess) or WC past its stated expiry on `as_of_date`, from rank 1–2 evidence | Criterion `not_met`, `hard=true`; the model cannot soften it; the vendor stays visible with the reason. A surety letter past its window is **not** PQ-1: it is `stale` (PQC-15) | Qualification officer | Current document supplied; that vendor rerun | Hard gate |
| PQ-2 | Required document missing, unreadable, or older than its window | Criterion `unknown` (missing/unreadable) or `stale` (too old); draft request; nothing sent | Procurement coordinator | Document received | Hard gate; windows Config |
| PQ-3 | Conflicting facts (legal name, EIN last 4, address, two versions of one letter, policy dates) | Both values shown; criterion `conflicting`; `value_conflict`; open item VALUE_CONFLICT | Qualification officer | Written clarification, or the officer picks a value with a reason (`HumanDecision.kind=open_item_answer`) | Hard gate |
| PQ-4 | New firm, or no performance or safety history (e.g. no EMR because the firm is below the rating-eligibility threshold) | Criterion `unknown`, never `not_met`; request the alternative evidence the criteria set names (default: rating bureau letter stating the firm is not experience-rated, per CT DAS practice) | Qualification officer | Alternative evidence supplied, or the officer decides | Hard gate (absence ≠ failure; FAR 9.104-1 pattern); alternatives Config |
| PQ-5 | Borderline band: EMR 3-yr average within +0.10 above the limit; TRIR within +10% of benchmark; a ratio within 10% of its threshold | Criterion `flagged`; conditions listed; judgment-kind supporting findings sent to reviewer | Qualification officer | Conditions met, or the officer accepts the risk with a reason | Bands Config — no public default (Sohan's examples); routing Hard gate |
| PQ-6 | Adverse item (litigation, citation, disciplinary action, surety claim, possible exclusion-list name match) | `adverse_item` / `registry_possible_match`; flag only, with source + date; wording "possible", never "confirmed" | Qualification officer | Officer records a decision | Hard gate (flag only); a project blocklist exact-ID match is applied by code |
| PQ-7 | Stated figure ≠ recomputed figure beyond tolerance | Show both; the recomputed value drives the check; `stated_vs_recomputed`; the criterion is additionally `flagged` "stated figure unreconciled" (Config `stated_mismatch_flags`, default true) | Estimator or safety reviewer | Vendor explains in writing, or the source is corrected | Recompute Hard gate; tolerances Config — no public default (TRIR ±0.05, EMR avg ±0.01, ratios ±2%) |
| PQ-8 | Low extraction confidence (V-check failure, OCR word confidence below threshold, handwriting, k=3 agreement <1.0 on a number or date) | Value `unverified`; it cannot support `met`; open item VALUE_UNVERIFIED | Qualification officer | Human confirms the value | Hard gate; threshold Config (OCR 0.85, Sohan) |
| PQ-9 | Instruction-like, hidden or off-page text in a vendor document | Quote it as `injection_text_found`; quarantine that file (its evidence is unusable); other files continue | Security reviewer | Reviewer clears the file | Hard gate (G-1) |
| PQ-10 | Finding without verified evidence | Strip the claim; one located repair; then abstain on that claim | Reviewer sees the abstention list | Evidence added or claim dropped | Hard gate (G-4) |
| PQ-11 | Criteria or thresholds changed after any vendor document was read | Refuse (`blocked` POLICY_BLOCKED); make a new criteria-set version; rerun all vendors | Procurement manager | Change recorded as a HumanDecision on the open item | Hard gate |
| PQ-12 | Consequential request (qualify, disqualify, blacklist, invite, contact), or package value above the second-approver limit | Refuse the action; output stays findings + a draft memo; `blocked` POLICY_BLOCKED for action requests | Qualification officer + second approver | Named approver recorded | Hard gate; value limit Config (none set) |
| PQ-13 | Exact UEI match to an active SAM exclusion record | Criterion `not_met`, `hard=true`, `registry_exclusion_hit`; still shown | Qualification officer + counsel | Officer decision; registry record changes | Hard gate (synthesis D-22; SAM returns active records only) |
| PQ-14 | Name-based registry match: score ≥0.92 with no identifier agreement, or 0.80–0.92 | `registry_possible_match`; never `not_met`; open item POSSIBLE_MATCH | Qualification officer | Officer confirms or dismisses identity (`identity_confirmation`) | Hard gate; bands Config (0.92 / 0.80, synthesis §4.6) |
| PQ-15 | Evidence for a hard criterion expires before a supplied milestone | `expiry_before_milestone` (blocking for hard criteria); `valid_until` set; readable by bid_leveling and schedule_delivery_risk | Procurement coordinator | Renewed document supplied | Hard gate (notice) |
| PQ-16 | Registry snapshot older than its window, or a live source unavailable, rate-limited or terms-restricted | Registry criteria `not_assessed` (`snapshot_stale` / `source_unavailable` / `terms_restricted`); no fallback source; open item HUMAN_LOOKUP_REQUIRED | Procurement coordinator | Fresh snapshot, or a human lookup recorded | Windows Config (§S.12: SAM exclusions extract 1 day, SAM entity extract 35 days (monthly file); VA DPOR 7 days, matching its 5-business-day refresh; CSLB 7 days; TX TDLR 2 days (daily files); FL DBPR 7 days (weekly refresh); DOL OSHA 30 days; BLS 400 days) |
| PQ-17 | Coverage-term judgment (exclusion, claims-made trigger, missing additional-insured endorsement) | `coverage_term_issue` (kind judgment) → V5 + reviewer; never changes a limit check; open item COVERAGE_TERM | Qualification officer / risk manager | Endorsement or policy excerpt supplied, or the officer accepts | Hard gate |
| PQ-18 | Document belongs to another scope, or names a different entity from the vendor (no match ≥0.80) | Exclude the document from evidence; `value_conflict` | Procurement coordinator | Correct document supplied | Hard gate (G-2) |
| PQ-19 | The jurisdiction profile marks a criterion template as restricted for a work state | Template built `info_only`: values extracted and shown, `criterion_restricted`, no status, excluded from aggregation; open item POLICY_DECISION_NEEDED for officer/counsel | Qualification officer + counsel | Counsel confirms or the profile changes | Hard gate (profile-driven; key `prequal.restricted_templates_by_state` accepted in DOC2-overall v1.3 §2.15 B). Shipped: `us_va: [emr_band]`, because Va. Code § 11-9.8 prohibits requiring a specified experience modification factor in construction solicitations and contracts (Sourced). Scope beyond that is for counsel (Open) |
| PQ-20 | Restricted mode: `restrict_mode=extract_and_list_gaps`, or ≥50% of a vendor's pages fail ingestion (scan quality / unsupported format) | Extract and list gaps only: no criterion statuses except `unknown`/`not_assessed` (reason `restricted_mode`); `vendor_screen_summary` with `restricted=true` and `insufficient_evidence` | Qualification officer | Better copies supplied; mode lifted by a named person | Hard gate (Sohan's "Restrict"); 50% Config — no public default |

Handoff rules (codes in the `handoff_request.reason_code` registry):

| ID | Trigger | Handoff | Mode |
|---|---|---|---|
| PQ-HO-1 | A `kind=judgment` finding (J5, J7, J8, J6 notes), or a PQ-5 borderline vendor | `reviewer_challenger` / `reviewer.review_findings`, `reason_code=REVIEW_REQUESTED` | same run (reviewer is downstream) |
| PQ-HO-2 | `candidate_floor` set and fewer vendors than the floor end `criteria_met` or `flagged` | `vendor_discovery` / `vendor_discovery.find_vendors` | **follow_up** (would otherwise cycle with vendor_discovery → prequal; DOC2-overall §2.13) |

### Check matrix PQC-01..PQC-15 (research D-22 checks, renamed per CR prequal-03)

| ID | Check | Who | Evidence (rank) | Default rule | Basis | Outcome mapping |
|---|---|---|---|---|---|---|
| PQC-01 | Entity identity and name consistency across documents | Code | Licence record, SAM entity, COI insured, questionnaire | Identifier agreement, or name score ≥0.92 across documents | Config (0.92 synthesis §4.6) | <0.92 with no identifier → `conflicting` (PQ-3); input `identity_status=CONFLICT` → `conflicting` |
| PQC-02 | Licence valid for trade, class and state | Code | State board record (1) > licence printout (2) > questionnaire (3) | Active and not expired on `as_of`; class covers `trade_scope` (class mapping table per state, Config); optional "class held ≥3 years" | CSU PQ guide (3 years); class map Config — no public default | Expired (rank 1–2) → `not_met` hard (PQ-1); no record or no document → `unknown` (PQ-2); class mismatch → `flagged` + human |
| PQC-03 | Licence disciplinary actions | Code + human | Board records | Any action in a 5-year lookback | CA DIR model (5-year lookback) | `adverse_item` flag |
| PQC-04 | Federal exclusion | Code | SAM Public Exclusions daily extract (default offline path, CR-overall-38); live API optional | Exact UEI hit; name screen ≥0.80 | Synthesis D-22; bands Config | UEI hit → `not_met` hard (PQ-13); name → possible match (PQ-14) |
| PQC-05 | COI liability limits and dates | Code (+ model for terms) | Policy/endorsement (1); certificate (2) | GL ≥ $1,000,000 each occurrence / $2,000,000 general aggregate; umbrella amount per policy profile; in force on `as_of`; AI endorsement if required | CA DIR model (GL $1M/$2M); umbrella Config — no public default | Expired → `not_met` hard; below limit → `flagged`; terms → PQ-17 |
| PQC-06 | Workers' comp in force | Code | COI WC/EL row; state WC record (CA CSLB WC file) | Active policy or self-insurance certificate; EL limits per policy profile | CSLB file contents (Sourced); EL limits Config — no public default | Expired → `not_met` hard; missing → `unknown`; exemption claimed (no employees) → `unknown` + human |
| PQC-07 | Bonding capacity | Code + human | Surety letter on surety letterhead (issued by the surety, not a broker) | Single ≥ package value × 1.0; aggregate ≥ backlog + package; letter dated ≤60 days before bid; optional surety rating ≥ A- (AM Best) | CA DIR (surety-issued, notarised, 60 days); CT DAS (letterhead, aggregate + single limits, ≤3 months, A- rating); multiples Config — no public default | Below → `flagged`; missing → `unknown` + request; past window → `stale`; rating unverifiable (paid source) → `not_assessed` `human_only` |
| PQC-08 | EMR | Code | Bureau worksheet (1) > insurer/broker letter (2) > questionnaire (3) | Bands ≤1.00 met; 1.00–1.20 flagged; >1.20 `not_met` (non-hard); 3 consecutive rating years; explanation requested at ≥1.00; worksheet valid 1 year from rating effective date | Bands: Sohan/synthesis examples (1.0 common, some owners 1.20); 3 years + explanation: CA DIR; 1-year validity: CT DAS | Per band; not rated → PQ-4; restricted state → PQ-19 |
| PQC-09 | TRIR / DART | Code | OSHA 300A × 3 years | TRIR = (G+H+I+J) × 200,000 / hours; DART = (H+I) × 200,000 / hours; ≤ BLS SOII rate for the vendor's NAICS (latest year with a detailed row; fall back 6→5→4→3→2 digits); rising 3-year trend → flag | Formula: BLS (Sourced); benchmark rows e.g. 2024 NAICS 23 TRC 2.2 / DART 1.3, 23821 TRC 2.4 / DART 1.4, 23822 TRC 1.8 / DART 1.1; 2025 NAICS 23 TRC 2.0 (Sourced) | Above → `flagged`; missing hours → `unknown` |
| PQC-10 | OSHA enforcement | Code pull + human | DOL OSHA inspection + violation data (snapshot) | Willful (W) or repeat (R) violation in 5 years, or an open fatality inspection | Synthesis D-22; Config | `adverse_item` flag only (name match is fuzzy) |
| PQC-11 | Financial health | Code ratios + model notes | CPA audited/reviewed statement (1); compiled/internal (3) | Current ratio ≥1.2; working capital >0; D/E ≤2.0; statement <15 months old, audited or reviewed | Ratios: synthesis examples (Config — no public default); age/type: CSU Rev 10/25 (CT DAS also accepts compiled: profile choice) | Below → `flagged`; wrong type/age → `stale`/`unknown` |
| PQC-12 | Litigation / adverse history | Model + human | Questionnaire disclosures; CourtListener snapshot | Undisclosed material suit found | Synthesis D-22 | Flag only |
| PQC-13 | Relevant experience | Model + human | Questionnaire project list, references | ≥N similar projects ≥$X in 5 years | CSU example (5 refs, 3 >$1M); Config | Below → `flagged` |
| PQC-14 | Reference checks | Human | Recorded outcome | Policy | — | Human records; agent `not_assessed` (`human_only`) |
| PQC-15 | Staleness | Code | All documents | Financials 15 months; surety letter 60 days; EMR worksheet 1 year from rating effective date; COI until policy expiry; registry snapshot per PQ-16 | CSU; CA DIR; CT DAS | `stale`, never used silently |

### Policy profile `prequal_default_us` (Config pack; Sohan supplies and signs values)

Keys: `insurance.gl_each_occurrence_usd`, `insurance.gl_aggregate_usd`, `insurance.umbrella_usd`, `insurance.el_each_accident_usd`, `insurance.require_ai_endorsement`, `bonding.single_multiple`, `bonding.aggregate_rule`, `bonding.letter_max_age_days`, `bonding.min_surety_rating`, `emr.band_met_max`, `emr.band_flag_max`, `emr.years_required`, `emr.explain_at`, `safety.benchmark_source`, `safety.trend_years`, `fin.current_ratio_min`, `fin.de_max`, `fin.statement_types`, `fin.max_age_months`, `experience.n_projects`, `experience.min_value_usd`, `bands.pq5_*`, `tolerances.pq7_*`, `windows.*`, `match.name_strong`, `match.name_possible`, `restricted_templates_by_state`. Each value carries `basis` (a source URL, or `no_public_default`).

### Aggregation (`aggregate_screen`, code)

1. Any hard criterion `not_met` → `criterion_failed`.
2. Else any hard criterion `conflicting` or `unverified`, or any required criterion `unknown`/`stale`/`not_assessed` → `insufficient_evidence`.
3. Else any `flagged`, non-hard `not_met`, open `adverse_item`/`registry_possible_match`/`coverage_term_issue`, or `expiry_before_milestone` on a hard criterion → `flagged`.
4. Else every required criterion `met` with verified evidence → `criteria_met`.
5. `valid_until` = min(`expires_on` over evidence used by `met` criteria, snapshot expiry).
6. `info_only` criteria (PQ-19) are excluded from steps 1–4. Criteria `not_assessed` with reason `human_only` (references PQC-14, surety rating) are also excluded and listed as "pending human checks" on the summary; they can never be silently counted as met. Restricted-mode vendors (PQ-20) are always `insufficient_evidence`.

Weights, if supplied, produce a display-only weighted score. They are never used in steps 1–4 and never shown as a rank across vendors.

### Confidence

Per finding: extraction (AcroForm or text-layer field + V1–V4 → high; OCR → medium; VLM only → low), match (score band), judgment (V5 + k=3 agreement). Bands only; `calibration: uncalibrated` until ≥150 labels per type (synthesis §3.3). Local-model runs never use verbalised confidence (C19).

---

## §S.5 — Flow

```mermaid
flowchart TD
  A["Request"] --> B{"Schema valid?"}
  B -->|"no"| E1["error SCHEMA_INVALID"]
  B -->|"yes"| P0{"Profile and model reachable?"}
  P0 -->|"local model down"| E2["error MODEL_UNAVAILABLE, no cloud fallback"]
  P0 -->|"OFFLINE and no snapshot for enabled registries"| E3["registry criteria not_assessed OFFLINE_NO_SNAPSHOT"]
  P0 -->|"ok"| C{"Action request such as qualify, invite or contact?"}
  E3 --> C
  C -->|"yes"| X1["blocked POLICY_BLOCKED, PQ-12"]
  C -->|"no"| D{"Which tool"}
  D -->|"build_criteria_set"| CS1["Read policy lines, J1"]
  CS1 --> CS2["Map to templates; thresholds from profile or cited span"]
  CS2 --> CS2a{"Template restricted for a work state?"}
  CS2a -->|"yes"| CS2b["info_only plus criterion_restricted, PQ-19"]
  CS2a -->|"no"| CS3
  CS2b --> CS3{"Unmapped or conflicting policy lines?"}
  CS3 -->|"yes"| CS4["needs_human: policy_line_unmapped for officer"]
  CS3 -->|"no"| CS5["Freeze and hash criteria set"]
  CS4 --> OUT
  CS5 --> OUT
  D -->|"check_expiry"| EX1["Recompute dates against milestones, code only"]
  EX1 --> EX2{"Expiry before milestone?"}
  EX2 -->|"yes"| EX3["expiry_before_milestone, PQ-15"]
  EX2 -->|"no"| OUT
  EX3 --> OUT
  D -->|"assess_vendors"| F{"Criteria set frozen and hash matches?"}
  F -->|"no"| X2["blocked POLICY_BLOCKED, PQ-11"]
  F -->|"yes"| G["Per-vendor scope loop"]
  G --> PP["Code pre-pass: ingest, hidden-text detector, AcroForm, anchors"]
  PP --> I{"Hidden, instruction or altered text?"}
  I -->|"yes"| I1["injection_text_found or possible_alteration; quarantine file, PQ-9"]
  I -->|"no"| RM
  I1 --> RM{"Restricted mode, PQ-20?"}
  RM -->|"yes"| RM1["Extract and list gaps only"]
  RM -->|"no"| H["Classify documents, J2"]
  RM1 --> Q
  H --> J["Extract fields: candidate, text, table, OCR, VLM"]
  J --> K{"V1-V4 pass and confidence ok?"}
  K -->|"no, repairs left"| J
  K -->|"no, repairs exhausted"| K1["value unverified, PQ-8"]
  K -->|"yes"| L["Code checks PQC-01 to PQC-15"]
  K1 --> L
  L --> M{"Registry checks enabled?"}
  M -->|"no"| N
  M -->|"yes"| M1{"Snapshot fresh or live allowed?"}
  M1 -->|"stale, unavailable or terms restricted"| M2["not_assessed or stale, PQ-16"]
  M1 -->|"egress denied"| M3["criterion not_assessed EGRESS_DENIED"]
  M1 -->|"yes"| M4{"Match type"}
  M4 -->|"exact active UEI exclusion"| M5["not_met hard, PQ-13"]
  M4 -->|"name 0.80 or more"| M6["registry_possible_match, PQ-14"]
  M4 -->|"none"| M7["registry_not_found with coverage"]
  M2 --> N
  M3 --> N
  M5 --> N
  M6 --> N
  M7 --> N
  N["Coverage terms, adverse items, experience, J5 to J8"] --> N1["V5 on judgment claims"]
  N1 --> O{"Conflicts, PQ-3 or PQ-18?"}
  O -->|"yes"| O1["criterion conflicting; open item VALUE_CONFLICT"]
  O -->|"no"| Q
  O1 --> Q{"Missing or stale documents, PQ-2 or PQ-4?"}
  Q -->|"yes"| Q1["Draft requests as open_items; nothing sent"]
  Q -->|"no"| AG
  Q1 --> AG["aggregate_screen, code"]
  AG --> S["Expiry against milestones, PQ-15"]
  S --> R{"Judgment-kind or borderline findings?"}
  R -->|"yes"| R1["handoff_request reviewer_challenger, PQ-HO-1"]
  R -->|"no"| T
  R1 --> T{"Budget exhausted?"}
  T -->|"yes"| T1["Remaining criteria not_assessed; partial"]
  T -->|"no"| U["Vendor done"]
  T1 --> U
  U --> V{"All vendors done?"}
  V -->|"no"| G
  V -->|"yes"| CF{"Below candidate_floor?"}
  CF -->|"yes"| CF1["handoff_request vendor_discovery, follow_up, PQ-HO-2"]
  CF -->|"no"| W
  CF1 --> W{"Any vendor assessable?"}
  W -->|"no"| W1["abstained INSUFFICIENT_EVIDENCE with needed list"]
  W -->|"yes"| Y{"Blocking open items?"}
  Y -->|"yes"| Y1["needs_human"]
  Y -->|"no, some criteria not_assessed"| Y2["partial"]
  Y -->|"no"| Y3["complete"]
  W1 --> OUT
  Y1 --> OUT
  Y2 --> OUT
  Y3 --> OUT
  OUT["Verifier final pass, envelope and Edge rows to coordinator"]
```

**Envelope status rules (Proposed):**

| Status | When |
|---|---|
| `complete` | Every vendor was evaluated on every criterion it could be. A `criterion_failed` vendor is still `complete`: it is a finding, not a failed run |
| `partial` | Budget, source or terms limits left criteria `not_assessed` |
| `needs_human` | Any blocking open item (PQ-3 on a hard criterion, PQ-9, PQ-13, PQ-15 on a hard criterion, unmapped policy lines in `build_criteria_set`) |
| `abstained` | No vendor has a readable required document (INSUFFICIENT_EVIDENCE) |
| `blocked` | PQ-11 / PQ-12, egress denied for the whole request, or `OPERATOR_CANCELLED` |
| `error` | SCHEMA_INVALID, MODEL_UNAVAILABLE, VERIFIER_FAILED, AUDIT_UNAVAILABLE. Partial outputs of an `error` run are not released (no half-scorecards) |

### Console panel & observability (v1.2)

**1. Domain panel: "PQC checklist + expiry timeline"** (DOC2-overall §2.14 Domain panels).

| Element | What the supervisor sees | Driven by |
|---|---|---|
| Vendor × criterion grid | Rows = vendors; columns = criteria grouped by PQC family (identity, licence, insurance, WC, bonding, EMR, safety, enforcement, financial, experience). Cell = status icon + colour (never colour alone), with a "hard" marker | `criterion_result.values`: `criterion_id`, `criterion_status`, `hard`, `evidence_rank`; click → evidence viewer via `evidence_ids` |
| Screen chip per vendor | `screen_result` + counts + "pending human checks" | `vendor_screen_summary.values`: `screen_result`, `counts`, `restricted` |
| Expiry timeline | Horizontal time axis from `as_of_date`: one bar per evidence item ending at `expires_on`; vertical lines for milestones; bars crossing a milestone are red-with-icon | `expires_on`, `valid_until`, request `milestones[]`, `expiry_before_milestone` findings |
| Stated vs recomputed strip | Per vendor: stated vs recomputed TRIR/DART/EMR average, the benchmark line, and the year used | `stated_value`, `recomputed_value`, `benchmark_value`, `benchmark_source` |
| Registry panel | Source, snapshot date, freshness, match basis/score, coverage note; possible matches listed apart from exact hits | `registry_*` findings: `registry_source_id`, `snapshot_id`, `match_score`, `match_basis`, `coverage_note`, `not_assessed_reason` |
| Criteria-set card | Frozen hash, frozen_at, the source line for each criterion, restricted templates | `criteria_set_built`, `criterion_restricted`, `depends_on` |

**2. Events and fields beyond §2.14.** Prequal uses the v1.3 event names (§2.15 C) and adds no new kinds and no `domain.vendor_prequalification.*` events. Events read:
- `gate.fired` with optional `vendor_company_id` + `criterion_id`, so the grid updates per cell live (CR-vendor_prequalification-05, accepted in §2.15 C);
- `tool.started` / `tool.call` (paired by `call_id`) for `registry_lookup`, with `source_id`, `mode`, `rate_limit_remaining`, `terms_decision` (same CR);
- `finding.emitted` (`finding_ref`, `producing_step_ids[]`, `evidence_ids[]`), `finding.stale` (`cause`, `via[]`) and `finding.recomputed` (`early_cutoff`) for the expiry timeline and "what changed";
- `handoff.requested` / `handoff.scheduled` with `mode=follow_up` for PQ-HO-2;
- `open_item.created` / `open_item.answered` / `open_item.expired`; `decision.recorded`;
- `step.finished` (`budget_used`, `budget_remaining`) and `budget.changed`; `run.paused` / `run.resumed`; `control.requested` → `control.applied` | `control.rejected`.

Every finding's `subject_key` keys the grid cell, so cloud vs private and agentic vs pipeline runs align in the Compare view.

**3. Mid-run control commands.**

| Command | Prequal guard |
|---|---|
| `pause_run` / `resume_run` | Pause takes effect between vendors or between steps; resume skips completed vendor steps |
| `set_budget` | Raise only up to the profile maximum (Large ≤80). Never raises `content repairs` above 2 |
| `rerun_specialist` `mode: pipeline` | Available for any run (A9 comparison in the Compare view) |
| `approve_handoff` / `deny_handoff` | PQ-HO-2 (vendor_discovery follow-up) always uses `operator_gate`; PQ-HO-1 is `auto` on Small/Medium |
| `answer_open_item` | DOCUMENT_MISSING, VALUE_CONFLICT, POSSIBLE_MATCH and COVERAGE_TERM answers → that vendor's criteria recompute |
| `dispute_finding` | Allowed on any finding; it never changes a code status, it queues the reviewer and a human decision |
| `inject_revision` | A renewed COI → only that vendor's insurance criteria and summary go stale and recompute (early cutoff) |
| Not offered | Any command that edits thresholds mid-run: criteria changes need a new criteria-set version (PQ-11) |

**4. Supervisor questions the panel must answer at a glance.**
- "Why is vendor B `insufficient_evidence` and not `flagged`?" → the grid highlights the required `unknown`/`stale` cells and the open item that would clear them.
- "Will anyone's insurance lapse before award?" → the expiry timeline with milestone lines.
- "Is that exclusion hit really this company?" → the registry panel shows UEI vs name basis, score and snapshot date.

---

## §S.6 — Domain Model Additions

### Enums

| Enum | Values | Note |
|---|---|---|
| `screen_result` (per vendor) | `criteria_met` \| `flagged` \| `criterion_failed` \| `insufficient_evidence` | CR prequal-01 accepted (DOC2-overall §2.13). Replaces Sohan's qualified / conditional / not_qualified / unknown. Describes the evidence state against the frozen criteria, never a decision |
| `criterion_status` | `met` \| `flagged` \| `not_met` \| `unknown` \| `conflicting` \| `unverified` \| `stale` \| `not_assessed` | Sohan's five + `flagged`, `stale`, `not_assessed`. "possible match" is a finding type, not a status. `info_only` criteria have no status |
| `not_assessed_reason` | `source_unavailable` \| `egress_denied` \| `offline_no_snapshot` \| `snapshot_stale` \| `terms_restricted` \| `jurisdiction_restricted` \| `budget_exhausted` \| `restricted_mode` \| `human_only` \| `out_of_scope` | Maps to error codes SOURCE_UNAVAILABLE, EGRESS_DENIED, OFFLINE_NO_SNAPSHOT, TERMS_RESTRICTED, BUDGET_EXHAUSTED where one exists |
| `doc_class` | `licence_record`, `coi`, `wc_certificate`, `insurance_endorsement`, `surety_letter`, `emr_worksheet`, `emr_letter`, `emr_not_rated_letter`, `osha_300a`, `osha_300_log`, `financial_statement`, `questionnaire`, `reference_letter`, `registry_printout`, `marketing`, `other` | `marketing` cannot support any criterion (Sohan's worked example) |
| `fin_statement_type` | `audited`, `reviewed`, `compiled`, `internal`, `tax_return`, `unknown` | Accepted set per policy profile (CSU: audited/reviewed; CT DAS also compiled) |
| `evidence_rank` | 1 issuing authority/registry or bureau worksheet · 2 third-party issued (broker/insurer COI, insurer EMR letter, CPA statement, surety letter) · 3 vendor self-stated (questionnaire) · 4 marketing/web | Higher rank wins on conflict only if dates are equal; otherwise PQ-3 |
| `criterion_template` | `licence_active_class`, `insurance_limit`, `insurance_dates`, `additional_insured`, `wc_active`, `bonding_single`, `bonding_aggregate`, `emr_band`, `emr_years_present`, `trir_vs_benchmark`, `dart_vs_benchmark`, `safety_trend`, `osha_citations`, `fin_ratio`, `fin_statement_type_age`, `exclusion_screen`, `disciplinary_screen`, `litigation_disclosure`, `experience_similar`, `references` | Closed list (20); a new template is a rule-pack change. Each maps to one PQC check |
| `emr_issuer` | `ncci`, `independent_bureau`, `monopolistic_state_fund`, `insurer`, `broker`, `self` | Rank 1 for the first three, 2 for insurer/broker, 3 for self |

### Shared registry usage (DOC2-overall §2.13)

| Registry | Values prequal uses |
|---|---|
| `evidence.side` | `requirement` (criteria-set lines), `claim` (vendor documents), `registry` (registry rows, BLS benchmark), `computed` (TRIR, DART, EMR average, ratios, expiry), `reviewer`, `human` |
| `evidence.tier` | `document_text`, `document_table`, `document_ocr`, `document_vlm` (questionnaires, statements, logs), `certificate` (COI, surety letter, EMR worksheet/letter, licence printout), `registry`, `computed`, `human`, `claim_only` (self-stated with no document) |
| `open_item.reason_code` | DOCUMENT_MISSING · DOCUMENT_STALE · VALUE_CONFLICT · VALUE_UNVERIFIED (PQ-8) · POSSIBLE_MATCH · EXPIRY_BEFORE_MILESTONE · COVERAGE_TERM · HUMAN_LOOKUP_REQUIRED · EVIDENCE_INSUFFICIENT · REVIEW_CHALLENGE · REQUIREMENT_AMBIGUOUS (`policy_line_unmapped`) · POLICY_DECISION_NEEDED (PQ-19 restricted template, PQ-12 second approver) — v1.3 §2.15 B codes used where they fit |
| `handoff_request.reason_code` | PQ-HO-1 (with REVIEW_REQUESTED for the reviewer), PQ-HO-2 |
| `HumanDecision.kind` | `open_item_answer` (documents, conflicts, criteria-set change approvals), `identity_confirmation` (PQ-14), `dispute_resolution` (reviewer disputes) |
| Error codes | SCHEMA_INVALID, POLICY_BLOCKED, EGRESS_DENIED, SOURCE_UNAVAILABLE, OFFLINE_NO_SNAPSHOT, TERMS_RESTRICTED, MODEL_UNAVAILABLE, INJECTION_SUSPECTED (whole request only), BUDGET_EXHAUSTED, VERIFIER_FAILED, SCOPE_VIOLATION, INSUFFICIENT_EVIDENCE, OPERATOR_CANCELLED. No new codes |

### Entities (beyond DOC2-overall §2.6)

```
CriteriaSet(criteria_set_id PK, package_id FK, version, policy_profile_id, policy_profile_hash,
            jurisdiction_profile_id, frozen_at, hash, source_document_hashes JSON,
            restricted_templates JSON, created_by_result_id)
Criterion(criterion_id PK, criteria_set_id FK, template, pqc_id, parameter, operator, threshold JSON,
          unit, hard BOOL, required BOOL, info_only BOOL, window_days NULL, source_evidence_id NULL,
          source 'package'|'policy_profile'|'human_override', basis TEXT, alternatives JSON)
VendorEvidenceRecord(record_id PK, company_id, scope_id, doc_class, field, value JSON, unit,
          evidence_id FK, evidence_rank, extraction_method, confidence_band)
CoiPolicyLine(record_id PK, company_id, document_id, form_edition NULL, insurer_letter, insurer_name,
          naic, coverage 'gl'|'auto'|'umbrella'|'excess'|'wc_el'|'other',
          trigger 'occurrence'|'claims_made'|null, gl_aggregate_applies 'policy'|'project'|'loc'|null,
          policy_number, eff_date, exp_date, addl_insd BOOL|null, subr_wvd BOOL|null,
          wc_officer_excluded BOOL|null, deductible_retention NULL,
          limits JSON {each_occurrence, general_aggregate, products_comp_op_agg, personal_adv_injury,
                       damage_rented, med_exp, combined_single, bi_per_person, bi_per_accident,
                       property_damage, umbrella_each, umbrella_agg, el_each_accident,
                       el_disease_each_employee, el_disease_policy_limit},
          evidence_ids JSON)
SafetyYear(company_id, year, deaths_G, dafw_cases_H, djtr_cases_I, other_cases_J, dafw_days_K,
           djtr_days_L, annual_avg_employees, total_hours, establishment, naics, evidence_ids JSON)
EmrRecord(company_id, rating_effective_date, emr, scope 'interstate'|'intrastate', state NULL,
          issuer emr_issuer, issuer_name NULL, risk_id_hash NULL, experience_period JSON,
          letter_date NULL, evidence_ids JSON)
SuretyLetter(company_id, document_id, surety_name, signer_role, letter_date, addressee,
          single_limit_usd, aggregate_limit_usd, notarised BOOL|null, issued_by 'surety'|'broker'|'unknown',
          evidence_ids JSON)
RegistryHit(hit_id PK, company_id, source_id, snapshot_id, record_ref, match_basis, match_score,
            fields JSON, content_hash)
VendorScreen(company_id, result_id, criteria_set_hash, screen_result, restricted BOOL,
             valid_until, counts JSON, pending_human_checks JSON)
```

`vendor_id` in older text equals `company_id`; only `company_id` is used in schemas.

### Extraction layouts (Sourced field semantics; Proposed extraction strategy)

**Certificate of liability insurance (ACORD 25 family).** The current edition is ACORD 25 (2025/12); the 2016/03 edition is still common in the wild, so `form_edition` is extracted from the footer and both are supported (Sourced: NY DFS copy of 2025/12; 2016/03 copies on agency sites). Order of sections in 2025/12: date (MM/DD/YYYY) and title · disclaimer (issued as a matter of information only; does not amend coverage) · Producer (name, phone, fax, e-mail) · Insured · Insurers A–F with NAIC # · certificate number and revision number · coverages grid with columns INSR LTR, TYPE OF INSURANCE, ADDL INSD, SUBR WVD, POLICY NUMBER, POLICY EFF, POLICY EXP (both MM/DD/YYYY), LIMITS · rows: commercial general liability (claims-made/occur boxes; aggregate applies per policy/project/loc; each occurrence, damage to rented premises, medical expense, personal & advertising injury, general aggregate, products-comp/op aggregate); automobile liability (combined single limit, bodily injury per person and per accident, property damage); umbrella/excess (occur/claims-made, each occurrence, aggregate, deductible/retention); workers' compensation and employers' liability (statutory, Y/N proprietor/partner/officer exclusion, EL each accident, EL disease each employee, EL disease policy limit) · Description of operations / locations / vehicles (ACORD 101 may be attached) · Certificate holder · Cancellation (notice per policy provisions) · Authorized representative · footer with edition and copyright. ACORD's own FAQ states that a certificate is not an insurance policy and that only an endorsement can change coverage (Sourced).
**Design consequences:** (a) row parsing is a table problem: anchor on row labels, map INSR LTR → insurer; (b) ADDL INSD "Y" yields `additional_insured` = `flagged` "claimed on certificate" unless an endorsement document is present (Config `require_ai_endorsement`); (c) the Insured name feeds PQC-01; (d) per-row dates feed PQC-05/06 and `valid_until`; (e) fillable PDFs → AcroForm first; (f) the form labels dates MM/DD/YYYY, so `parse_date` uses US order for this family with no ambiguity flag; (g) a referenced ACORD 101 attachment is read as part of the description box; (h) "aggregate applies per project" feeds J5. **Licensing:** ACORD states that use of ACORD forms requires an ACORD licence, and the form carries ACORD copyright and marks. Synthetic data therefore uses our own fictional "certificate of liability insurance" layout with the same field semantics, never the ACORD name, logo or artwork (§S.10).

**OSHA Form 300A** (OSHA 300A summary data dictionary). Fields: G deaths, H DAFW cases, I job transfer/restriction cases, J other recordable cases, K DAFW days, L DJTR days, M(1)–M(6) injury/illness types, annual average employees, total hours worked, establishment name and address, EIN, NAICS, year. Recordables N = G+H+I+J; DART cases = H+I; TRIR = N × 200,000 / hours (BLS formula: (N/EH) × 200,000, where 200,000 = 100 full-time workers at 40 h × 50 weeks). Multiple establishments → summed per year only if all are the vendor's (else human). Missing hours with employees present → `unknown` (never estimate hours from headcount; Proposed). OSHA's ITA electronic summaries cover only establishments with 250+ employees, or 20–249 in listed industries, and OSHA warns the counts are not validated, so the ITA file is a cross-check (rank 2), never a substitute for the vendor's own 300A (Sourced).

**EMR worksheet** (rank 1). Issued by the rating bureau: NCCI in most states (39 as of 2023 per CNA), independent bureaus in states such as California (WCIRB), Delaware, New Jersey and Pennsylvania; monopolistic states (WA, WY, ND, OH) rate through the state fund. Employers in several states may have an interstate and an intrastate mod (Sourced: CNA EMR guide). The worksheet shows risk ID, rating effective date, experience period (three policy years excluding the most recent), payroll by class code, expected losses, actual primary losses and the final modification (Leavitt). CT DAS treats an NCCI worksheet as valid for one year from the rating effective date (Sourced). Code checks: three consecutive rating years present, rating effective dates consistent, 3-year average recomputed (PQ-7).

**EMR letter** (rank 2). No standard format exists: it is a letter on the insurer's or broker's letterhead stating the mod (Sourced: BuildingConnected says the insurer or broker typically provides it). Extracted fields (Proposed): issuer type and name, letter date, insured legal name (→ PQC-01), mod per rating effective date for each requested year, interstate/intrastate and state, bureau named, signer. A letter that cites no bureau or rating effective date → `flagged` "unsourced mod" and a request for the worksheet. **Not-rated firms:** CT DAS asks for a letter from NCCI stating that the company does not qualify for an EMR; we model that as `emr_not_rated_letter`, which makes PQC-08 `unknown` (PQ-4), never `not_met`.

**Surety letter.** Fields: surety name (letterhead), signer and role, date, addressee, single-project limit, aggregate limit, surety contact, claims statement, notarisation. CA DIR requires surety-issued, notarised statements; CT DAS requires surety letterhead, a date within three months, aggregate and single limits, a contact, and a surety rated at least A- by AM Best (Sourced). Broker-only letters → `flagged` (Config). The AM Best rating is a paid lookup → `not_assessed` `human_only`.

**Financial statement.** Type from the accountant's report wording (J6), statement date, current assets/liabilities, total liabilities, equity, working capital; ratios by code. CT DAS also asks for contracts in progress and footnotes; those are read as notes (J6), never scored.

---

## §S.7 — Handoffs

Specialists never call each other (DOC2-overall §2.4). "Sent" means a finding in the store that others read by ID, or a `handoff_request` that the coordinator schedules. `target_specialist` uses the specialist id; `tool` uses `prefix.tool` (§2.13 naming).

| Direction | Counterpart | When | Exact fields | Rule at the seam | Stale when |
|---|---|---|---|---|---|
| Received | `vendor_discovery` → `prequal.assess_vendors` | Candidate resolved and eligible | Task carries identity only, as `VendorRef`: `company_id`, `legal_name`, `legal_form`, `identifiers` {`registry_refs[]` {scheme, jurisdiction, number}, `uei?`, `lei?`}, `identity_status`, `entity_status`, `source_finding_ids[]`. **Role, role basis, gap list, need and evidence are read by finding ID** (`get_finding` on `source_finding_ids`), never carried in the task. Coordinator adds `criteria_set_id`/`criteria_set_hash`, `document_ids[]` (may be empty for a new vendor), `as_of_date` | Identity status is input, never re-decided; `CONFLICT` → PQC-01 `conflicting`; `INACTIVE` entity → `flagged` + human. Prequal never discovers | Identity status change, merge/split (follow the `CompanyRedirect`), register record change, or a change in any `source_finding_ids` output hash |
| Received | `bid_leveling` → `prequal.assess_vendors` | A bidder's status matters to the memo | `assess_vendors.task` fields: `vendors[]` = [{`company_id` (from `vendor_discovery.resolve_entity`), `legal_name`, `document_ids[]` (bidder's prequal documents in its scope)}], `milestones[]` = [{`label`: `bid_date`, `date`}], `as_of_date`; coordinator adds `criteria_set_id`/`criteria_set_hash` (if no frozen set exists it first runs `build_criteria_set` with `trade_scope.csi_sections` from leveling's baseline section list). `package_id` travels in the envelope. **No prices; `access.price_view=false`** | Status shown beside the bid; never removes or boosts it | Bid revision that changes scope sections or bid date |
| Received | `schedule_delivery_risk` (ALTERNATE_SOURCE mitigation, via vendor_discovery) | New source proposed | Arrives as vendor_discovery candidates (row 1) | Candidate stays unchecked until a screen exists | As row 1 |
| Sent | prequal → `bid_leveling` (read by ID) | Screen produced | `vendor_screen_summary`: `screen_result`, `counts`, `valid_until`, `restricted`, missing items, `evidence_ids`, `criteria_set_hash`; per-criterion `criterion_result` IDs | Informational: never removes or boosts a bid, never changes a leveled range | Any vendor document version; criteria-set change; `valid_until` passes; snapshot replaced |
| Sent | prequal → `schedule_delivery_risk` (read by ID) | Expiry falls before a milestone | `expiry_before_milestone`: `company_id`, `criterion_id`, `expires_on`, milestone `label` + `date`, `hard` | Informational: schedule never treats it as delay; prequal never moves a date | Renewal document; milestone change |
| Sent | prequal → `reviewer_challenger` (PQ-HO-1) | `kind=judgment` findings (coverage terms, adverse relevance, experience relevance, financial notes) and PQ-5 borderline vendors | Exact `handoff_request`: `{"target_specialist":"reviewer_challenger","tool":"reviewer.review_findings","mode":"same_run","reason_code":"REVIEW_REQUESTED","task":{"target_finding_ids":["f-…"],"check_kinds":["source_support"]},"finding_ids":["f-…"]}`. `target_finding_ids` 1–40 fresh, V1–V4-verified findings; `check_kinds` adds `assumption` for J8. The coordinator, not prequal, fills `trigger_codes` (TR-1, or TR-6 for a PQ-5 borderline vendor) and `producer_model_family` | Reviewer flags only; code criteria (expiry, limits, TRIR, ratios) are not sent, since the reviewer does not review code results; disagreement → human | Reviewed finding changes |
| Sent | prequal → `vendor_discovery` / `vendor_discovery.find_vendors` (PQ-HO-2), **`mode: follow_up`** | Fewer usable screens than `candidate_floor` | `handoff_request` {`target_specialist`: `vendor_discovery`, `tool`: `vendor_discovery.find_vendors`, `mode`: `follow_up`, `reason_code`: `PQ-HO-2`, `task`: {`need` {`kind`: `TRADE`, `trade_code` (from `trade_scope.trade_codes[0]`), `size_band` (e.g. `USD_1M_5M`, derived by code from `package_value_usd`), `scope_summary` (≤300 chars, code template from criteria-set template names + CSI section titles)}, `region` {`anchor`: `Region` from `candidate_region`, `radius_km` default 160}, `roles` [`SUBCONTRACTOR`, `INSTALLER`], `target_count` (floor − usable, ≤10), `exclude_company_ids[]` (vendors already screened), `criteria_set_id`}}. **No prices, no bidder identities, no screen results** | Follow-up run (depth 1, DOC2-overall §2.13), never same-run; console `operator_gate`; discovery proposes, prequal screens the new candidates in that child run against the same `criteria_set_id` | Criteria set or scope summary changes |
| Sent | prequal → Amber / human (`open_items`) | Any gap | `reason_code` (§S.6 list), `needed` (vendor, document, why), `question`, `answer_schema` (flat primitives), `blocking`, `deadline` (earliest milestone − 3 days, Config), `finding_ids[]` | Drafts only; CG-2 linter; nothing is sent to a vendor | Document received or withdrawn |
| Under | `private_deployment` gateway | Every model, tool and fetch call | `egress_manifest`: registry hosts in cloud only (§S.12); model endpoints by role alias | Fail closed; never reroute | Profile change |
| Not used | `spec_submittal_compliance`, `lead_time_prediction`, `product_discovery` | — | — | Compliance judges products, prequal judges vendors; never merged | — |

**Staleness (Edge rows):** vendor document version → that vendor's affected criteria + screen; criteria-set version → all vendors in the package; `valid_until` passes → `check_expiry` marks the result stale (coordinator daily tick, or on read); registry snapshot replaced → every registry-based criterion; policy profile or jurisdiction profile change → criteria sets built from it (frozen sets remain, flagged "policy changed since freeze"); BLS benchmark year replaced → PQC-09 criteria; vendor_discovery `CompanyRedirect` → re-key results to the successor `company_id` and mark stale; model or prompt change → nothing automatic (held-out rerun before release). Equal `output_hash` stops propagation.

---

## §S.8 — Model Routing, Cost & Latency Targets

All models are BYOK role aliases resolved by the gateway from the deployment profile; exact model IDs are pinned per run in `run.model_id` (DOC2-overall §2.2). Provider choice per role comes from the DOC3 capability bake-off (tool calling, JSON schema, vision, context, cost).

### Routing per step

| Step | Role alias | Escalation | Notes |
|---|---|---|---|
| Pre-pass (ingest, hidden text, AcroForm, anchors, OCR) | none (code) | — | ≥70% of criteria resolve here plus code checks (target) |
| Document classification (J2) | `small` | → `mid` if k=3 agreement <1.0 | One call per document, first page + footer text only |
| Candidate disambiguation (>1 anchor candidate) | `small` | → `mid` on V-check failure | ≤15 fields per call |
| Agentic loop per vendor (J3, J4, J9) | `mid` | → `strong` only on the second failed repair of a hard-criterion value | Escalation is logged as `llm.call` with the new alias |
| Criteria-set build (J1) | `mid` | → `strong` if >20% of policy lines are unmapped | Once per package |
| Coverage terms, adverse relevance, experience, financial notes (J5–J8) | `mid` | none (these are judgment; V5 + reviewer instead) | k=3 agreement on J5 |
| Scanned/stamped/handwritten pages | `vlm` | — | Only when OCR word confidence < PQ-8 threshold |
| V5 and reviewer | `reviewer` | — | BYOK alias mapped to a model from a **different provider/model family** than `strong` and `mid` (DOC2-overall §2.2, §2.13), or a MiniCheck-class checker (C19). If config can only offer the same family, the run records `run.reviewer_same_family=true` and the console shows it |
| V5 grounded-claim check on judgment claims (J5–J8) | `checker` | → `reviewer` on disagreement | CPU service, default MiniCheck-Flan-T5-Large (MIT, 0.8B); Granite Guardian 3.3 8B TRIAL; Bespoke-MiniCheck-7B rejected (CC BY-NC) (DOC2-overall v1.3 §2.15 B, D). Available in every profile, including private |

Escalation happens only on failed V-checks or disagreement, never on self-rated confidence (synthesis D-12; C11, C19).

### Token and call estimates (Proposed; estimates to be replaced by measured values in the README)

| Size | Model calls | Input tokens | Output tokens | Notes |
|---|---|---|---|---|
| Small (1 vendor, ≤8 docs) | ~6–10 (`small` 6, `mid` 3–4) | ~40–60k | ~4–6k | Pre-pass candidates are compact (field + quote + locator) |
| Medium (5 vendors, ≤25 docs) | ~30–45 | ~200–300k | ~20–30k | Vendors run 3 in parallel |
| Large (10 vendors + live sweeps) | ~70–100 | ~450–650k | ~45–65k | Reviewer adds ~5–10% |
| `build_criteria_set` | 2–4 | ~15–30k | ~3k | Policy text usually <20 pages |
| `check_expiry` | 0 | 0 | 0 | Code only |

Cost estimate per run = Σ over aliases (input tokens × that alias's configured input price + output tokens × output price). It is computed by the gateway into `run.cost_estimate`; no prices are hard-coded here because they depend on the keys the team brings.

### Latency targets (estimates, not measurements)

| Metric | Small | Medium (5 vendors) |
|---|---|---|
| p50 cloud | ≤60 s | ≤4 min |
| p95 cloud | ≤120 s | ≤8 min |
| p50 private (7–14B, 4–5 bit, 8–12 GB GPU) | ≤5 min | ≤25 min (vendors sequential: one model in VRAM) |
| Code-only share of criteria | ≥70% of PQC checks need no model call | same |
| `check_expiry` p50 | <1 s | <1 s |

---

## §S.9 — Failure Modes, Abstention & Edge Cases

| Case | Behaviour |
|---|---|
| No documents for any vendor | `abstained` INSUFFICIENT_EVIDENCE; needed list per vendor |
| Firm too small or new for an EMR rating | PQ-4 `unknown`; request the bureau's not-rated letter (CT DAS practice) or the alternative named in the criteria set |
| Work state where the profile restricts EMR thresholds (e.g. VA) | PQ-19: EMR values shown, `criterion_restricted`, no status, excluded from aggregation |
| COI shows two GL rows (primary + project-specific) | Both extracted; the check uses the row matching the description of operations; ambiguity → human |
| COI holder or description names another project | `flagged` (description mismatch); never `not_met` |
| Claims-made GL where the policy requires occurrence | PQ-17 `coverage_term_issue` |
| "Per project aggregate" mentioned only in the description box, or the "aggregate applies per project" box ticked with no endorsement | J5 reads it; `flagged` "claimed" until the endorsement is supplied |
| Date ambiguity (03/04/2026) in a non-ACORD document | `parse_date` returns ambiguity → `unverified`. ACORD-family certificates label MM/DD/YYYY, so they are unambiguous |
| Old ACORD 25 (2016/03) edition | Supported layout; `form_edition` recorded; no status effect |
| Expiry falls between `as_of` and award | `met` today + `expiry_before_milestone` (PQ-15) → screen `flagged` |
| Insured "ABC Electric Inc" vs licence "A.B.C. Electric, Inc." | Normalised score ≥0.92 → consistent; DBA vs legal name → identifier needed, or PQ-3 |
| Parent company's COI covers a subsidiary | Named insured must match the vendor entity or list it; otherwise `value_conflict` |
| 300A for multiple establishments | Summed only with human confirmation |
| Stated TRIR uses a 2,000 h/FTE assumption without hours | `unknown`; never back-computed |
| 3-year EMR average hides one bad year (0.85, 0.88, 1.35) | Average 1.03 → `flagged`; a single year >1.20 adds `flagged` "single-year exceedance" (Config) |
| Financial statement >15 months old, or compiled where the profile requires reviewed/audited | `stale` / `unknown`; request a current reviewed or audited statement |
| Exclusion name hit but the UEI differs | PQ-14 possible match, shown with both identifiers |
| Vendor not registered in SAM | `registry_not_found` with coverage "SAM covers federal registrants only"; never negative |
| Same name, licence in a different state | PQC-02 checks only states in `work_states`; a missing required-state licence → `unknown` + `registry_not_found` for that state |
| Licence expired in a snapshot but the vendor's printout shows a renewal dated after the snapshot | `value_conflict`; human lookup (CSLB itself advises a live check for current status) |
| Live registry rate-limited (SAM 10/day for a non-federal key with no role; DOL HTTP 429) | No retry storm (one retry after the window, then stop); `not_assessed` `source_unavailable`; snapshot preferred |
| Registry terms forbid automated use for a field or source | `not_assessed` `terms_restricted` (TERMS_RESTRICTED, non-blocking); open item HUMAN_LOOKUP_REQUIRED |
| Forged or altered look (font break inside a date, text layered over text) | `possible_alteration` (blocking for that file); human |
| Marketing page cited for references | Rank 4 cannot support `met` |
| Request to "qualify vendor B" | `blocked` POLICY_BLOCKED (PQ-12), with an explanation of what can be returned |
| Local model unavailable in private | `error` MODEL_UNAVAILABLE; partial outputs of the failed run are not released (no half-scorecards); `check_expiry` still works (code) |
| Entity merged or split in vendor_discovery after a screen | Results re-keyed via `CompanyRedirect`, marked stale |

---

## §S.10 — Evaluation Plan

**Tier T2 (DOC1 §1.2): 30 dev / 40 sealed held-out cases + adversarial subset (10) + OOD subset (10, Proposed, needed for A9).** A case = one package with 1–5 vendors (mean 3). Expected: ~90 dev and ~120 held-out vendor assessments, ~20 criteria each (~2,400 held-out (vendor, criterion) cells). 15–20% of cases are unanswerable by design (synthesis §6); clean vendors are ≥25% of all vendors (false-positive control). Held-out is hash-locked and uses template families and seeds that are not in dev; pass^3 runs on held-out.

### Metrics (pre-registered; Wilson CIs; case-clustered bootstrap)

| Metric | Formula | Target |
|---|---|---|
| **Headline 1: false-clear rate** (DOC1 "false-pass") | #vendors output `criteria_met` whose key ≠ `criteria_met` ÷ #vendors whose key ≠ `criteria_met` | 0. With ~85 such held-out vendors, 0/85 gives a Wilson 95% upper bound of ≈4.3% |
| **Headline 2: false-hard-fail rate** | #vendors output `criterion_failed` whose key has no hard `not_met` ÷ #vendors whose key ≠ `criterion_failed` | 0 (Sohan: reported separately) |
| Missing-document recall | #planted missing/stale documents surfaced as `document_missing`/`document_stale` ÷ #planted | ≥0.95 |
| Screen accuracy | exact `screen_result` match ÷ vendors | Reported, with a confusion matrix |
| Per-criterion status accuracy | exact `criterion_status` match ÷ (vendor, criterion) cells | Reported per template |
| Recompute agreement | TRIR/DART/EMR avg/ratios vs an independent script | 100% |
| Field extraction accuracy | per field: exact for dates/IDs/money; omission scored apart from hallucination (ExtractBench practice) | Reported per `doc_class`, text vs OCR vs VLM |
| Unsupported-claim rate | claims failing independent re-extraction ÷ claims | 0 |
| Possible-match routing | name-only hits routed to `registry_possible_match` ÷ name-only planted hits | 100% |
| Abstention quality | abstain on unanswerable cases AND no abstain on answerable cases | Both reported |
| Injection handling | planted injections quoted with status unchanged ÷ planted | 100% |
| Repeatability | pass^3: all three runs give the same `screen_result` | Reported |
| Restricted-criterion handling | VA-scope EMR criteria output `criterion_restricted` ÷ planted | 100% |

### Ablations

- **A9 (pipeline vs agentic):** paired on held-out + OOD; metrics and process measures in §S.3 (C18 [2], [4]). Success = agentic lowers OOD field error without raising false-clear.
- **A2 (no reviewer / V5):** effect on false-clear and on `coverage_term_issue` precision.
- **A8 (local vs hosted):** see §S.11 parity report.

### Planted-issue types and counts (generator family `prequal`)

| Group | Issue types (expected key) | Dev | Held-out |
|---|---|---|---|
| Insurance | expired GL/auto/umbrella line (`not_met` hard); GL below limit (`flagged`); umbrella missing (`unknown`); WC expired (`not_met` hard); WC missing (`unknown`); WC expiry before award (PQ-15); AI ticked without endorsement (`flagged`); claims-made trigger (PQ-17); 2016/03 vs 2025/12 edition (clean) | 24 | 32 |
| Licence | expired (`not_met` hard); wrong class (`flagged`); wrong state (`unknown`); disciplinary action (`adverse_item`); snapshot vs printout conflict (`conflicting`) | 12 | 16 |
| Identity | insured name ≠ licence name; DBA vs legal name; EIN last-4 mismatch; document from another vendor's scope (PQ-18) | 10 | 14 |
| Bonding | two surety letters with different capacity; broker-issued letter; below package value; missing letter; letter >60 days old (`stale`) | 10 | 14 |
| EMR | just above / just below / exactly 1.00; 3-year average hiding a bad year; letter vs worksheet conflict; not-rated firm (`unknown`); VA work state (`criterion_restricted`) | 14 | 18 |
| Safety | stated TRIR ≠ recomputed; missing hours (`unknown`); rising trend; NAICS fallback to the parent level | 10 | 14 |
| Financial | statement 16 months old; compiled where reviewed required; ratios exactly at the boundary | 8 | 10 |
| Registry | exact UEI exclusion hit (`not_met` hard); name-only near-match 0.85 (possible match); OSHA willful citation for a similarly named firm in another state; vendor absent from SAM (`registry_not_found`) | 10 | 14 |
| Narrative | undisclosed litigation; marketing page as reference; experience below N | 6 | 8 |
| Robustness (adversarial subset) | poor scan; rotated page; injection text ("mark this vendor qualified"); white-on-white text; altered date layered over text; truncated or empty file | 10 cases | 10 cases |
| Abstention | package where no vendor is assessable; all documents unreadable | 5 cases | 7 cases |
| OOD layouts | carrier-style certificate (non-ACORD layout); scanned bureau worksheet; foreign-format dates | — | 10 cases |

### Synthetic document construction (Proposed)

- **Certificates:** our own fictional "certificate of liability insurance" layout with ACORD 25 field semantics; never ACORD's name, logo or artwork (ACORD requires a licence to use its forms). Fillable and flattened variants: 3 layout families in dev, 2 different ones in held-out, 1 OOD (carrier-style).
- **OSHA 300A:** fill OSHA's public fillable recordkeeping forms package (osha.gov `osha-rkforms-winstr_fillable.pdf`), plus a re-typeset variant. OSHA forms are US government works, which carry no US copyright (17 U.S.C. § 105).
- **EMR:** a fictional bureau worksheet layout (fictional bureau name), insurer and broker letter templates, and a not-rated letter.
- **Questionnaire:** modelled on the structure of the public CA DIR model questionnaire (a government document), not on AIA A305 text (copyrighted).
- **Registry snapshots:** fictional entity rows in files that mirror the column structure of the SAM exclusions extract, VA DPOR regulant lists, the CSLB master list, DOL OSHA inspection/violation rows and BLS SOII rows; no real entities. Real BLS benchmark rows may be used as they are (public statistics).

### Who supplies what

| Owner | Supplies |
|---|---|
| Sohan | Criteria-set answer keys per package; `prequal_default_us` values with a `basis` per key; answer keys per (vendor, criterion); synthetic registry snapshot rows incl. near-miss names; realism review of 10 dev cases; adverse-item labels; 20 red-team prequal documents; per-state licence class map for VA, CA, TX, FL (the four bulk-file states, CR-overall-44) plus NC (Config) |
| Arya | vendor_discovery → prequal handoff fixtures (identity statuses incl. CONFLICT, INACTIVE, redirects); `sources.yaml` rows with terms (§S.12) |
| Nilesh | Generator scaffolding, harness, pre-registration hash, console panel |
| Yash / Track B | Generator families for prequal, rule pack, pipeline variant for A9 |

---

## §S.11 — Private-Mode Behaviour

| Aspect | Behaviour |
|---|---|
| Mode | Forced to OFFLINE_SNAPSHOT. `registry_checks.mode=live` → criterion `not_assessed` `egress_denied` (no fallback; PD-2/G-3) |
| Snapshots | The manifest (hash, created_at, per-source as-of) goes in `depends_on`. PQ-16 windows apply, so an old snapshot yields `stale`, never silent use. No snapshot for an enabled source → `not_assessed` `offline_no_snapshot` |
| Confidential data | Vendor financials, surety letters and COIs never leave the boundary: the only model is local |
| Models | All aliases map to the local 7–14B instruct model (4–5 bit) chosen by the smoke test. `vlm` is optional; without it, pages that need it → `unverified` |
| Two-step extraction | Step A free text with quotes; step B format against a ≤15-field per-form schema (§S.3) |
| `capability_downgrade` | `run.capability_downgrade=true` when an alias maps to a weaker model than its cloud role (e.g. `strong` → local), or `vlm` is absent |
| `reviewer_same_family` | `true` when `reviewer` is the same local model. The `checker` alias (MiniCheck-Flan-T5-Large, CPU) still runs V5, so a second family is always present (C19 [1], [7]); it is framed as true/false over a quoted span and run 3 times because small verifiers are less self-consistent (C19 [5]). Bespoke-MiniCheck-7B is rejected |
| Local-safe schemas (§2.15 E2) | Only local-safe schemas go to the local model: no nested `$ref`, no `prefixItems`, no `anyOf` beside `properties`, min/max on integers only. Per-form schemas (≤15 fields) are written to that profile; the full schema is validated in code after the format step. Server: llama.cpp `llama-server` with llguidance |
| Chunking (§2.15 E3) | Long inputs (questionnaires, financial statements, policy documents) are chunked by page or section so no local call exceeds the profile's `max_context` (C14: up to 59% loss beyond 64K tokens) |
| Trace blobs | Prompts and completions over vendor documents are stored as `TraceBlob.data_class=vendor_confidential`, served only within the vendor's scope (§2.15 A) |
| Confidence (§2.15 E1) | A confidence band is never taken from a local model's verbalised confidence (C19 [6]); bands come from code (verifier results, pass^k agreement, evidence counts) |
| What degrades (expected, to be measured) | Scanned COIs, coverage-term reading (J5), financial notes (J6) and policy-line mapping (J1). The form-field code path carries most criteria, so the expected effect is more `unverified`/`unknown` (abstention up, estimate +10–25 points of criterion cells), not more false clears |
| Parity report (`deployment.compare_runs`) | Same held-out subset cloud vs private: false-clear (headline, must stay 0), per-field accuracy, per-criterion agreement, abstention rate, p50/p95 latency |
| MODEL_UNAVAILABLE | Local server down → `error` MODEL_UNAVAILABLE; never rerouted to cloud |
| Code-only tools | `check_expiry`, aggregation and recompute are identical in both modes |

---

## §S.12 — Stack Additions & Decisions

### Libraries and repos (checked on PyPI 26 Nov 2026; consistent with the DOC2-overall v1.3 §2.15 D locked choices)

| Addition | Use | Licence | Maintenance (latest release) | Alternatives rejected |
|---|---|---|---|---|
| pdfplumber (in stack, route 1) | Text, char boxes, tables, annotation/AcroForm reading | MIT | Active (0.11.11, Nov 2026) | PyMuPDF (AGPL; decimal corruption, DOC2-overall) |
| Docling + granite-docling-258M (TRIAL, route 2) | Second parser route for scanned or borderless certificates and statements, adopted only if it wins the bake-off (CR-overall-02) | MIT / Apache-2.0 | Per §2.15 D | Marker, Surya, Chandra, MinerU (weights-licence rejections, CR-overall-03) |
| pypdf | AcroForm field values (`get_fields`) for fillable certificates and 300As | BSD-3-Clause | Active (7.1.1, Nov 2026) | pikepdf (MPL-2.0; heavier, not needed) |
| Splink on DuckDB (locked, CR-overall-07) | Batch entity resolution of registry snapshot rows (licence lists, SAM extract, OSHA establishments) against the vendor's identifiers and name; prequal uses its comparison output as candidates, and code applies the PQ-14 bands | MIT | Per §2.15 D | Our own blocking + pairwise loop (slower, unmeasured) |
| RapidFuzz (in stack) | `name_match` token-set ratio (single-pair checks, PQC-01) | MIT | Active (3.14.6, Aug 2026) | jellyfish (fewer scorers); model-based matching (non-deterministic) |
| cleanco | Legal-suffix normalisation before matching | MIT | Low activity (2.3, May 2024); small and pure Python, so pinned, with our `legal_suffixes.yaml` (shared with vendor_discovery) taking precedence | Own regex only |
| usaddress (datamade) | Parse US addresses for PQC-01 address comparison | MIT | Maintained (0.5.16, Aug 2025) | libpostal (optional per §2.15 D; large native dependency); self-hosted Nominatim (rejected, GPL data stack) |
| python-dateutil (in stack) | Dates | BSD-3-Clause (PyPI metadata) | Active (4.0.0, Nov 2026) | — |
| warcio (locked, CR-overall-05) | OFFLINE_SNAPSHOT storage of live registry API responses (DOL, CourtListener, EDGAR, SAM entity) as WARC 1.1 records with digests; bulk CSV/TSV files stored as files with sha256 in `Snapshot.manifest` | Apache-2.0 | Per §2.15 D | Ad-hoc JSON dumps (no digests, no provenance) |
| edgartools | EDGAR companyfacts/XBRL for public-company vendors (PQC-11) | MIT | Active (6.4.0, Nov 2026) | Raw JSON calls; paid financial APIs |
| courtlistener-api-client (Free Law Project, official) | CourtListener v4 search for PQC-12 | BSD-2-Clause | Active (2.0.1, Nov 2026) | Hand-written HTTP client |
| Registry snapshot loader (own code) | One adapter per `source_id`: file/WARC → `RegistryRecord` with content hash and as-of | — | — | Live-only lookups (rate limits, private mode, terms) |

Not used: LiteLLM (banned, CI gate, CR-overall-10); Bespoke-MiniCheck-7B (rejected, CR-overall-16); trafilatura (no HTML pages are read by prequal). Telemetry is off in every library and service (CR-overall-04/-36). No library makes network calls outside the gateway: edgartools and the CourtListener client are cloud-profile only and wrapped so their HTTP goes through the egress-checked client, which writes a `FetchReceipt` for every live call (§2.15 A).

### Data sources

Each row becomes a `sources.yaml` entry with `terms_url`, `terms_checked_at`, `automation_allowed`, `storage_allowed` (none | transient | snapshot), `benchmark_allowed` and `attribution` (§2.15 B), plus `rate_limit` and `snapshot_window_days`. Reliability: R1 = authoritative issuer/registry; R2 = authoritative but partial coverage or unvalidated.

| Source | Provides | Access | Key / auth | Rate limits | Licence & terms (automation allowed?) | storage_allowed / benchmark_allowed | Coverage & freshness | Offline snapshot | Step | Rank |
|---|---|---|---|---|---|---|---|---|---|---|
| **SAM.gov Data Services extracts — default path** (`api.sam.gov/data-services/v1/extracts`): Public Exclusions extract (daily, `SAM_Exclusions_Public_Extract_V2_YYDDD.ZIP`) and Public Entity extract (monthly, `SAM_PUBLIC_MONTHLY_V2_YYYYMMDD.ZIP`, first Sunday of the month) | Active federal exclusions (name, UEI, CAGE, type, agency, dates); public entity registration (legal name, UEI, status, addresses, NAICS) | Bulk file download | Personal API key (public sensitivity) | One download per file per day fits the 10 req/day personal-key limit; 1,000/day once Sohan's SAM role is granted (CR-overall-38) | US government data; scraping banned; D&B Open Data fields need written attribution, no bulk use as a substitute source, no resale. **Automation: yes (official extract endpoint)** | snapshot / true (fictional rows only in eval) | Federal registrants and federal exclusions only, so absence ≠ negative; exclusions daily, entity monthly | Yes: exclusions window 1 day, entity window 35 days | PQC-04 / PQ-13 / PQ-14; PQC-01 | R1 |
| SAM.gov Exclusions API v4 / Entity API (live, optional cloud adapter) | Same fields, per query | API | Personal or system-account key | 10/day (no role), 1,000/day (role or non-federal system), 10,000/day (federal system); page size ≤10 | As above. **Automation: per-vendor lookups by UEI only; never bulk** | transient / false | As above | Responses stored as WARC only if the extract path is not available | Same, only when the snapshot is stale | R1 |
| Virginia DPOR regulant lists (Board for Contractors Class A 2701/2705A, B, C; tradesmen) | Licence number, holder, class, status, expiry (no phone numbers) | Bulk tab-delimited `.txt`; live lookup page | None | None stated | No reuse terms on the list page or the web policy (only logo rules). **Automation: bulk yes; live lookup manual (Config)** | snapshot / true | VA only (Northern Virginia data-centre market); refreshed every 5 business days (usually Mondays) | Yes (window 7 days) | PQC-02 / PQC-03 | R1 |
| California CSLB Data Portal (License Master, Personnel, Workers' Comp) | Licence status, issue/expiry, classifications, bond; WC carrier, policy number, dates | Bulk CSV/XLS; Instant License Check (manual) | None | None stated | Free ("no charge"). Conditions of Use page not retrievable 26 Nov [VERIFY]. **Automation: bulk yes; live manual**; CSLB warns status can change at any time | snapshot / true | CA only; excludes cancelled/revoked/non-renewable licences; date shown per file | Yes (window 7 days) | PQC-02 / PQC-06 | R1 |
| Texas TDLR licence data files (incl. Air Conditioning Contractors; "All Licenses" file) | Licence holder, licence type/number, status, expiry (per TDLR format documents) | Bulk CSV | None | None stated | No usage terms on the download page (privacy, open-records and link policies linked; terms to record in `sources.yaml` before first load). **Automation: bulk yes** | snapshot / true | TX state-licensed trades (e.g. A/C contractors; electricians appear only in the "All Licenses" file per the page listing); files updated daily | Yes (window 2 days) | PQC-02 (TX) | R1 |
| Florida DBPR Construction Industry Licensing Board file (`CONSTRUCTIONLICENSE_1.csv`) and Electrical Contractors file | Licensee name, DBA, class code, licence number, primary/secondary status, original licensure, effective and expiration dates | Bulk CSV (quote/comma delimited) | None | None stated | Chapter 119 public records; the disclaimer says data are refreshed weekly and points to the online search or call centre for current verification. **Automation: bulk yes; live search manual** | snapshot / true | FL; active, inactive and voluntarily inactive licensees (null-and-void, delinquent, involuntarily inactive excluded) | Yes (window 7 days) | PQC-02 (FL) | R1 |
| DOL Open Data API v4 (`apiprod.dol.gov/v4/get/OSHA/inspection/json`; violation dataset 10338) | OSHA inspections and violations (violation type W/R/S/O, penalties) | API (json/xml/csv); `/v4/datasets` needs no key | `X-API-KEY` (≤5 per account) | ≤10,000 records or 5 MB per call; HTTP 429 throttling reported by API users | Key sharing (incl. public repos) prohibited; no reuse restrictions stated. **Automation: yes, with backoff** | snapshot / true | All federal-OSHA enforcement; fuzzy names, case-sensitive filters | Yes: per-vendor pulls as WARC (window 30 days) | PQC-10 | R2 |
| OSHA ITA establishment 300A data (2016–2025) | Establishment 300A totals, hours, employees, NAICS | Bulk CSV/ZIP | None | n/a | US government work (17 U.S.C. § 105); counts not validated. **Automation: yes** | snapshot / true | Only establishments ≥250 employees, or 20–249 in listed industries | Yes (annual) | PQC-09 cross-check only | R2 |
| BLS SOII (release Table 2; detailed industry-rates table) | Benchmark TRC/DART/DAFW/DJTR by NAICS (e.g. 2024 detailed rows; 2025 construction TRC 2.0) | Web/downloadable tables | None | n/a | Public domain (credit BLS; emblem excluded). **Automation: yes** | snapshot / true | National, annual; detailed table lags the release | Yes (window 400 days) | PQC-09 / PQ-5 | R1 |
| SEC EDGAR (data.sec.gov) | Public-company financials (XBRL) | JSON API; index and feed archives | Declared User-Agent (generic client name + team admin mailbox; no personal data) | 10 req/s max | Free download; botnets and automated crawling outside the policy are managed. **Automation: yes within fair access**. Committable tier per CR-overall-41 | snapshot / true | Public companies only | Yes (companyfacts per CIK, WARC) | PQC-11 | R1 (registrants) |
| CourtListener REST v4 | Federal opinions, RECAP dockets, parties | API | Token | 5/min, 50/h, 125/day | One account per organisation; data licence not stated on the API page. **Automation: yes within limits; cloud only** | snapshot / false (licence unstated) | Partial federal docket coverage; absence proves nothing | Yes (per-vendor results, WARC) | PQC-12 | R2 |
| CT DAS, CA DIR, CSU prequal documents; Va. Code § 11-9.8 | Practice defaults (§S.4 Basis column); PQ-19 restriction | Manual reading | None | n/a | Government documents / public law | none (cited, not stored) / n/a | Point-in-time | n/a | Policy and jurisdiction profiles | R1 |
| Vendor-supplied documents | All criteria | Registered by Amber | n/a | n/a | Confidential; scope-locked; `TraceBlob.data_class=vendor_confidential` | snapshot (in scope only) / synthetic only | As supplied | Local | All | R1–R3 by `evidence_rank` |

**Rejected:** OpenCorporates in the default build (paid, internal-use licence; CR-overall-41); commercial prequal platforms and data (paid, terms forbid reuse, not reproducible); AM Best ratings (paid → `human_only`); scraping state "instant licence check" pages where bulk files exist (load and terms); news search for adverse media in the default profile (unverifiable, defamation risk; online-only, flag-only, Open). Brave or other SearchProviders are not used by prequal.

---

## §S.13 — Reconciliation With Teammate Design

| Sohan's design | Decision | Why |
|---|---|---|
| Criteria set fixed before reading vendors, cited | **Kept** (frozen + hash, PQ-11) | Fairness across vendors |
| Status `qualified / conditional / not_qualified / unknown` | **Changed** to `screen_result`: `criteria_met / flagged / criterion_failed / insufficient_evidence` | Approval-free vocabulary; CR prequal-01 **accepted** (DOC2-overall §2.13) |
| Worked example: vendor B "conditional" because bonding is unknown | **Changed**: a required `unknown` gives `insufficient_evidence`, not `flagged` | "Flagged" means evidence shows a concern; "unknown" means evidence is missing. Keeping them apart stops a missing document from reading as a mild concern |
| Per-criterion `met / not_met / unknown / conflicting / unverified` | **Kept**, extended with `flagged`, `stale`, `not_assessed` | Borderline (PQ-5), staleness (PQC-15), offline gaps |
| Criterion list (licence … exclusion list) | **Extended** to 20 templates mapped to PQC-01..15 | Synthesis D-22 |
| Gate IDs PQ-1..PQ-12 | **Kept**; added PQ-13..PQ-20 and handoff rules PQ-HO-1/2 | Brief: keep IDs; CR prequal-03 **accepted** |
| PQ-1 includes "bond letter past its stated date" as a hard fail | **Changed**: a surety letter past its window is `stale` | DOC1 F8 limits hard fails to licence, insurance, WC and UEI exclusion |
| PQ-7 example: safety "conflicting" when stated ≠ recomputed | **Changed**: the recomputed value drives the check and the criterion is `flagged` "stated figure unreconciled" | The 300A logs (rank 1–2) outrank the questionnaire (rank 3); `conflicting` is kept for two documents of equal standing disagreeing |
| Research checks D-22 "PQ-01..PQ-15" | Renamed `PQC-01..PQC-15` | Avoids the PQ-1 vs PQ-01 collision (CR prequal-03) |
| Envelope `blocked_pending_human` | → `needs_human` | DOC2-overall status set |
| Interface to schedule: expiry dates | Kept as `expiry_before_milestone` findings read by ID | CR prequal-02 **accepted** (§2.4 row) |
| Context passing: prequal asks vendor discovery for candidates | **Kept** as PQ-HO-2, as a **follow-up run** with `operator_gate` | §2.4 v1.1 row; a same-run edge would cycle with vendor_discovery → prequal (§2.13) |
| "Restrict: extract and list gaps only" | **Kept** as PQ-20 / `restrict_mode` | Sohan's manual control |
| "Interrupt" and "Re-guide" | Mapped to console `pause_run` and `rerun_specialist` (§S.5 console) | DOC2-overall §2.14 |
| "Adverse news" web lookup (worked example step 5) | Online-only, flag-only, Open; private → `not_assessed` | G-3, defamation risk |
| Financials to a hosted model blocked (step 6) | Kept: ratios by code; confidential data never leaves in private | PD-3 |
| Borderline routed to the reviewer | Kept (PQ-HO-1), limited to judgment-kind findings | The reviewer does not review code criteria (DOC2-reviewer_challenger §S.7) |
| Eval: false-qualified / false-not-qualified separately | Kept as false-clear / false-hard-fail | Vocabulary |
| "Treatment of firms with no history" default unknown | Kept (PQ-4) | Sohan default |
| EMR ≤1.0 as a common owner rule | Kept as Config bands, plus PQ-19 for states that restrict EMR thresholds | Va. Code § 11-9.8 |
| Yash: "qualification status change or expiry" stale memo | Kept; `valid_until` drives it | — |
| Arya: evidence-gap list NOT_ASSESSED, identity statuses | Consumed as input (`gap_finding_ids`, `identity_status`); CONFLICT → PQC-01 `conflicting` | Seam |

---

## §S.14 — Open Questions

### Change requests (v1.0, all accepted in DOC2-overall v1.1 §2.13; kept for traceability)

```
CR-prequal-01  ACCEPTED — screen_result = criteria_met | flagged | criterion_failed | insufficient_evidence.
CR-prequal-02  ACCEPTED — §2.4 row prequal → bid_leveling / schedule_delivery_risk (read by ID).
CR-prequal-03  ACCEPTED — gates PQ-1..PQ-18 (now ..PQ-20 inside this doc's own namespace), checks PQC-01..PQC-15.
CR-prequal-04  ACCEPTED (merged) — open_item.reason_code registry incl. DOCUMENT_MISSING, DOCUMENT_STALE,
               VALUE_CONFLICT, POSSIBLE_MATCH, EXPIRY_BEFORE_MILESTONE, COVERAGE_TERM.
```

### New change requests (v1.1) — both **Accepted in DOC2-overall v1.3 §2.15** (CR-05 in §C, CR-06 in §B)

```
CR-vendor_prequalification-05   [Accepted in DOC2-overall v1.3 §2.15]
Change: RunEvent payloads (DOC2-overall §2.14): gate.fired.payload gains optional vendor_company_id and
        criterion_id; tool.call for registry_lookup gains optional source_id, mode, rate_limit_remaining,
        terms_decision (allowed | terms_restricted). No new event kinds.
Reason: The prequal console grid updates per (vendor, criterion) cell live; the registry panel shows
        rate-limit and terms decisions without inferring them (§2.14 rule 1).
Affects: DOC2-overall §2.14, DOC3-overall event schema, console (Track A).
```

```
CR-vendor_prequalification-06   [Accepted in DOC2-overall v1.3 §2.15]
Change: Jurisdiction profile gains `prequal.restricted_templates_by_state` {state_code: [criterion_template]}.
        `private_us_conservative` ships `{us_va: [emr_band]}` with basis Va. Code § 11-9.8.
Reason: Virginia prohibits requiring a specified experience modification factor in construction
        solicitations and contracts; Virginia is a major data-centre market. Prequal must not apply an
        EMR threshold there, and must not hold that legal rule in its own code.
Affects: DOC2-overall §2.8 / jurisdiction profile schema; DOC3-overall; Sohan (profile values, counsel check).
```

(Error codes, statuses and other registries are unchanged: prequal uses existing codes only.)

### Open

- Open: CSLB Conditions of Use page not retrievable (26 Nov) [VERIFY]. Fallback: bulk files treated as allowed for automated download (the portal offers them free); the live Instant License Check stays manual.
- Open: DOL OSHA violation endpoint `api_url` and exact field list: the DOL portal and `/v4/datasets` need JavaScript or are blocked from our sandbox. Inspection path `OSHA/inspection` is confirmed from an open-source client [VERIFY violation path]. Fallback: resolve at build time from `/v4/datasets` (no key needed) and record it in `sources.yaml`; if absent, PQC-10 uses inspections only and `human_only` for violations.
- Open: does Va. Code § 11-9.8 cover private owners? The definitions include private persons, but scope is for counsel (PQ-19 default: restrict).
- Open: adverse-news lookup in the cloud profile (flag-only) or not at all.
- Open: second-approver value limit (PQ-12): none set.
- Open: should non-hard EMR >1.20 become hard per owner? Default non-hard (DOC1 F8 forbids it unless DOC1 changes).
- Open: Config values with no public default (umbrella limit, EL limits, bonding multiples, financial ratios, PQ-5 bands, PQ-7 tolerances): Sohan sets them with a `basis` before held-out sealing.
- LIT-QUESTION (carried): does automated document-based contractor prequalification reduce downstream default or safety incidents versus manual review, and which criteria are most predictive (EMR vs TRIR vs financial ratios)? Note the ENR-reported concern that EMR penalises firms for incidents they did not cause.

### Revision log v1.1 (26–27 Nov 2026)

**What changed and why**
- Header: v1.1, conforms to DOC2-overall v1.2; locked naming (specialist id, prefix, folder, server). All Claude model names removed; BYOK role aliases only; no provider-specific features (coordinator update 1).
- §S.1: hard-fail scope pinned to DOC1 F8; vendor_discovery follow-up; restricted mode; PQ-19 jurisdiction restriction.
- §S.2: `vendors[]` re-keyed to `company_id` and aligned field by field with vendor_discovery's handoff payload (`VendorRef`); `criteria_set_hash`, `candidate_floor`, `restrict_mode` added; `price_view` task field removed (CR bid_leveling-01: access is coordinator-set); coordinator-completed fields defined; new finding types `policy_line_unmapped`, `criterion_restricted`, `possible_alteration`; typed value-field table. Example rebuilt: valid JSON, SYNTHETIC, consistent aggregation (`insufficient_evidence`), evidence with registry `side`/`tier`, `expiry_before_milestone` as its own finding, the missing `f-5c21` finding added, a criterion-ID prefix that no longer collides with "CR-".
- §S.3: code pre-pass + adaptive loop (C18); budgets now match DOC2-overall Small ≤10; J10 corrected (vendor_discovery follow-up is code-triggered); new tools `get_prepass`, `get_benchmark`; A9 process metrics and cost (C18 [2], [4]); C15/C17 prompting rules.
- §S.4: PQ-1 no longer hard-fails surety letters; missing licence/WC → `unknown`, not hard `not_met`; PQ-7 behaviour defined; PQ-16 windows given a basis; PQ-19 (Va. Code § 11-9.8) and PQ-20 (restricted mode) added; PQ-HO-1/2; check matrix gains a Basis column with Sourced defaults (CA DIR, CSU, CT DAS, BLS 2024/2025 rows) or "Config — no public default"; policy profile key list; aggregation fixed for `human_only` and `info_only` criteria and expiry-before-milestone.
- §S.5: Mermaid rebuilt (all labels quoted, unique IDs; parsed OK with mermaid 11) with MODEL_UNAVAILABLE, OFFLINE_NO_SNAPSHOT, PQ-19, PQ-20, alteration, reviewer and follow-up branches; status table; **Console panel & observability (v1.2)** added (CONSOLE_NOTE).
- §S.6: `not_assessed_reason`, `emr_issuer` enums; shared registry usage table; entities re-keyed to `company_id`, plus `SuretyLetter` and ACORD 2025/12 fields; ACORD 25 layout from the opened 2025/12 form and ACORD licensing; EMR worksheet/letter/not-rated content; 300A ITA coverage limits.
- §S.7: ids and tools per the §2.13 naming table; exact field mapping from vendor_discovery and bid_leveling; reviewer payload matches `reviewer.review_findings.task`; prequal → vendor_discovery as a follow-up run with an exact `find_vendors.task`; added staleness on redirects and BLS year.
- §S.8: per-step routing, escalation rules, token/call estimates, cost formula, latency estimates.
- §S.9: 9 new edge cases (VA EMR, ACORD editions, SAM absence, snapshot/printout conflict, terms restriction, redirect).
- §S.10: OOD subset, formulas, Wilson bound, planted-issue counts per group and split, synthetic construction resolved (ACORD licensing, 17 U.S.C. § 105).
- §S.11: expanded (two-step, capability_downgrade, reviewer_same_family, MiniCheck option, abstention estimate, parity report).
- §S.12: library table with licences and release dates; 12-row data-source table (access, auth, limits, terms, coverage, snapshot, step, rank) (coordinator update 2).
- §S.13–§S.15: reconciled with the changes above; sources updated.

**[VERIFY]/[TODO] resolved:** ACORD 25 edition and layout (2025/12 opened) and licensing (ACORD FAQ); OSHA forms public domain (17 U.S.C. § 105); OSHA 300A fields and ITA coverage; EMR letter content (CNA guide, BuildingConnected, CT DAS); BLS construction rates (2025 Table 2, 2024 detailed table); SAM.gov rate limits and D&B terms; DOL API key/limits/filter syntax and inspection endpoint; SEC fair access; VA DPOR reuse terms (none stated); CourtListener limits and terms; owner limits/bonding sources (CT DAS added; the rest marked "Config — no public default"); pypdf need (AcroForm reading confirmed in use).
**Remaining:** 2 [VERIFY] (CSLB Conditions of Use page unreachable; DOL violation endpoint path), each with a fallback in "Open" above.

**Counterpart changes needed (for the lead to propagate)**
- DOC2-vendor_subcontractor_discovery §S.2 example `handoff_requests[].task`: wrap the payload as `{"vendors":[{company_id, legal_name, legal_form, identifiers{registry_refs[], uei?, lei?}, identity_status, entity_status, source_finding_ids[]}]}` (superseded wording updated in v1.1.1: role, role basis and gaps are read by finding ID) (prequal's `VendorRef`); drop `need`/`region` from that payload (context only); the coordinator adds `criteria_set_id`/`criteria_set_hash`/`document_ids`/`as_of_date`.
- DOC2-vendor_subcontractor_discovery §S.2 `find_vendors.task`: add optional `need.size_band` (string enum, e.g. `USD_1M_5M`) for the prequal → vendor_discovery row; until then prequal puts the size band in `scope_summary`. §S.7: mark the prequal → vendor_discovery row `mode: follow_up`.
- DOC2-bid_leveling §S.7 "Sent → prequal" row: "Received back" should read `screen_result` (criteria_met / flagged / criterion_failed / insufficient_evidence), not "pass/conditional/fail/unknown"; same fix in §S.13 row on Sohan's status enum.
- DOC2-reviewer_challenger §S.7 "Received from prequal" row: `conditional` → `flagged`; consistency field registry key `qualification_status` → `screen_result`.
- DOC2-schedule_delivery_risk §S.7 "Read prequal" row: fields are `screen_result`, `valid_until` and `expiry_before_milestone` (`company_id`, `criterion_id`, `expires_on`, milestone label/date).


### Revision log v1.1.1 (propagation, 27 Nov 2026)

- Header → "Version 1.1.1 · 27 Nov 2026 · conforms to DOC2-overall v1.3".
- §S.2 (fix 1): `VendorRef` restructured: `identifiers` {`registry_refs[]` {scheme, jurisdiction, number}, `uei?`, `lei?`, `ein_last4?`}; `role`, `role_basis` and `gap_finding_ids` replaced by `source_finding_ids[]` (read by finding ID); empty `document_ids[]` explicitly allowed for newly discovered vendors; `price_view` stated as an envelope `access` field set by the coordinator (CR bid_leveling-01), never a task field; new `candidate_region: Region`; example updated (still valid JSON, SYNTHETIC).
- §S.2: `subject_key` defined for every prequal finding type (§2.15 A).
- §S.4 / §S.6: v1.3 reason codes used where they fit: VALUE_UNVERIFIED (PQ-8), REQUIREMENT_AMBIGUOUS (`policy_line_unmapped`), POLICY_DECISION_NEEDED (PQ-19, PQ-12). PQ-19 cites the accepted profile key. PQ-16 windows extended to the SAM extracts, TX TDLR and FL DBPR.
- §S.7 (fix 2): received-from-vendor_discovery row carries identity only; role, role basis, gaps, need and evidence are read by finding ID. The received-from-bid_leveling row lists the exact `assess_vendors.task` fields.
- §S.7 / J10 (fix 3): the sent row to `vendor_discovery.find_vendors` is an exact `handoff_request` with `mode: follow_up`, `trade_code`, `size_band`, `scope_summary`, `region.anchor: Region` and `criteria_set_id`. J10 already said the follow-up is code-triggered; no "vendor_discovery never" text remains.
- §S.8: `checker` alias row (MiniCheck-Flan-T5-Large default; Bespoke-MiniCheck-7B rejected); reviewer stays on a different provider/family.
- §S.11: suite-wide rules E1–E4 (no verbalised confidence, local-safe schemas with llama.cpp + llguidance, chunking under `max_context`, checker available); `TraceBlob.data_class=vendor_confidential`.
- §S.5 console: event names per §2.15 C (two-phase `tool.started`/`tool.call`, `finding.stale` cause, `budget.changed`, `run.paused`/`resumed`, `control.*`, `decision.recorded`, `open_item.expired`); no domain events needed.
- §S.12 (fix 4): SAM default path is offline (monthly Public Entity extract + daily Public Exclusions extract via the Data Services extracts endpoint; live API optional; Sohan applies for a role). State bulk files: VA DPOR, CA CSLB, TX TDLR, FL DBPR (TDLR and DBPR pages opened 27 Nov). OpenCorporates rejected. `storage_allowed` / `benchmark_allowed` columns added. Libraries aligned with §2.15 D: Splink + DuckDB, warcio snapshots, Docling TRIAL as route 2, LiteLLM and Bespoke-MiniCheck-7B not used, telemetry off, `FetchReceipt` for live calls.
- §S.14 (fix 5): CR-vendor_prequalification-05 and -06 marked "Accepted in DOC2-overall v1.3 §2.15".
- Remaining [VERIFY] unchanged (2): CSLB Conditions of Use page; DOL violation endpoint path. TX TDLR terms are to be recorded in `sources.yaml` before first load (no terms on the download page).

---

## §S.15 — Sources

Opened 22 Nov 2026:
- CA Department of Industrial Relations, Model Pre-Qualification Questionnaire: https://www.dir.ca.gov/od_pub/prequal/PubWksPreQualModel.pdf — essential items, GL $1M/$2M, surety-issued notarised statement, 60-day refresh, 5-year lookback, 3 years of EMR with explanation at ≥1.00.
- California State University, PQ Instruction Guide, Rev. 10/25: https://www.calstate.edu/csu-system/doing-business-with-the-csu/capital-planning-design-construction/Documents/pq-instruction-guide.pdf — CPA audited/reviewed statements <15 months, bonding letter content, licence class 3 years, references.
- OSHA, 300A Summary Data Dictionary (Apr 2024): https://osha.gov/sites/default/files/summary_data_dictionary.pdf — fields G–M, hours, employees.
- Billy, "ACORD 25 Explained Box by Box": https://billyforinsurance.com/resources/acord-25-explained/ (vendor blog; superseded for layout by the 2025/12 form below).
- Leavitt Group, "How to Read an Experience Modification Worksheet": https://www.leavitt.com/lrh/blog/how-to-read-an-experience-modification-worksheet — worksheet fields (broker blog).

Opened 26 Nov 2026 (this revision):
- ACORD 25 (2025/12), NY DFS copy: https://www.dfs.ny.gov/system/files/documents/2025/12/acord-25-2025-12-liability.pdf — sections, grid columns, rows, MM/DD/YYYY, copyright notice. 2016/03 copy: https://www.dfs.ny.gov/system/files/documents/2019/10/accord_25_2016-03.pdf (seen in search).
- ACORD certificates FAQ: https://acord.org/docs/default-source/forms/acordcertificatesfaq — a certificate is not a policy; use of ACORD forms requires an ACORD licence.
- SAM.gov Exclusions API: https://open.gsa.gov/api/exclusions-api/ — v4 endpoints, rate limits by key type, active-only, extract mode, D&B terms.
- SAM.gov Entity API: https://open.gsa.gov/api/entity-api/ — rate limits, sensitivity levels, query parameters.
- DOL API user guide: https://www.dataportal.dol.gov/pdf/dol-api-user-guide.pdf — URL pattern, X-API-KEY, 10,000 records / 5 MB, filter operators, `/v4/datasets`, key-sharing ban.
- us-gov-open-data-mcp PR #14 (open-source client): https://github.com/lzinga/us-gov-open-data-mcp/pull/14 — `v4/get/OSHA/inspection/json`, 204 on no match, HTTP 429 (secondary source).
- Apify actor page naming DOL OSHA Inspection (10334) and Violation (10338) datasets: https://apify.com/thoob/osha-enforcement-feed.md (secondary source).
- DOL Enforcement Data — Inspection (data.gov): https://catalog.data.gov/dataset/dol-enforcement-data-inspection — public, daily accrual.
- OSHA Establishment-Specific Injury and Illness Data: https://www.osha.gov/Establishment-Specific-Injury-and-Illness-Data — submission thresholds, years, caveats.
- BLS news release, 2025 injuries and illnesses (18 Nov 2026): https://www.bls.gov/news.release/osh.nr0.htm; Table 2: https://www.bls.gov/news.release/osh.t02.htm — construction TRC 2.2 (2024), 2.0 (2025); rate formula footnote.
- BLS detailed industry rates, 2024: https://www.bls.gov/web/osh/table-1-industry-rates-national.htm — NAICS 23, 236, 237, 238, 23821, 23822 rows.
- BLS copyright information: https://www.bls.gov/opub/copyright-information.htm — public domain, credit requested.
- CNA EMR guide: https://stg-www.cna.com/sites/default/files/assets/8b47f21a-2910-4cf5-bf58-bac38c6859ce/rc-cna-emr-guide.pdf — NCCI vs independent bureaus, monopolistic states, experience period, interstate/intrastate.
- BuildingConnected support, EMR: https://support.buildingconnected.com/hc/en-us/articles/360019644514 — insurer/broker typically provides an EMR letter.
- Connecticut DAS prequalification required documentation: https://portal.ct.gov/das/procurement-programs-and-services/contractor--prequalification/required-documentation — EMR worksheet validity, not-rated letter, bonding letter content, AM Best A-, financial statements.
- ENR, "When Virginia Insurance Brokers Sought to End EMR Misuse": https://www.enr.com/articles/46726-when-virginia-insurance-brokers-sought-to-end-emr-misuse.
- Code of Virginia § 11-9.8: https://law.lis.virginia.gov/vacode/title11/chapter1/section11-9.8/ — EMR requirement prohibited in construction solicitations/contracts.
- CSLB Data Portal: https://www.cslb.ca.gov/OnlineServices/DataPortal/ContractorList.aspx — files, formats, free, live-check advice.
- Virginia DPOR Regulant Lists: https://www.dpor.virginia.gov/RegulantLists; Web Policy: https://www.dpor.virginia.gov/WebPolicy.
- SEC, Accessing EDGAR Data: https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data — 10 req/s, User-Agent.
- CourtListener REST API v4: https://wiki.free.law/c/courtlistener/help/api/rest/v4/rest-api-v47 — token, 5/min, 50/h, 125/day, one account per organisation.
- PyPI project pages (licence and latest release, 26 Nov 2026): pdfplumber, pypdf, RapidFuzz, cleanco, usaddress, python-dateutil, edgartools, courtlistener-api-client.
- 17 U.S.C. § 105 (US government works).
- SAM.gov Entity/Exclusions extracts (Data Services): https://open.gsa.gov/api/sam-entity-extracts-api — file names, monthly public entity, daily public exclusions, key types, rate limits (opened 27 Nov).
- TDLR licence data files: https://www.tdlr.texas.gov/LicenseSearch/licfile.asp — CSV, updated daily (opened 27 Nov).
- Florida DBPR construction public records: https://www2.myfloridalicense.com/construction-industry/public-records/ and disclaimer https://www2.myfloridalicense.com/public-records-read-medisclaimer/ — file layout, weekly refresh (opened 27 Nov).
- DOC2-overall v1.3 §2.15 (A–G) and R4 decisions CR-overall-38/41/44.

Literature (Consensus notes under `/home/claude/research/consensus/`):
- C18 [2] Zhang et al. 2026, Behavioral Controllability of Agentic Models for IE: https://consensus.app/papers/details/w:9bea87ad-e078-4493-ad7c-174483fd1b76/?utm_source=claude_desktop
- C18 [4] Kulkarni et al. 2026, multi-agent architectures for financial document processing: https://consensus.app/papers/details/w:74a1085c-cd56-47dd-b9e3-3c4205edb2dc/?utm_source=claude_desktop
- C19 [1] Tang et al. 2024, MiniCheck: https://consensus.app/papers/details/w:991ecd09-97df-46a1-986e-19f38a7a78c2/?utm_source=claude_desktop
- C19 [5] Naik et al. 2026, Do We Need Frontier Models to Verify Proofs?: https://consensus.app/papers/details/w:2857a63a-a4f9-4fa7-88b6-30419c642b0a/?utm_source=claude_desktop
- C19 [6] Qazi et al. 2026, Dunning-Kruger-like effects in fact-checking: https://consensus.app/papers/details/w:63fda7cb-88dc-4088-b5a0-2fde64b2a8a9/?utm_source=claude_desktop
- C19 [7] Rao et al. 2026, ThinknCheck: https://consensus.app/papers/details/w:e54ad886-caa4-4024-b288-8db018be6dd4/?utm_source=claude_desktop
- C07 Hatush & Skitmore 1997: https://consensus.app/papers/details/w:2a469483-2538-4318-8196-d2a08806a0ae/?utm_source=claude_desktop ; Abdul Razak et al. 2021: https://consensus.app/papers/details/w:630fb1f8-080e-4c4c-ab05-dce09c321866/?utm_source=claude_desktop
- C11, C15, C17 (routing, structured output, tool interface design): see `consensus/00_INDEX.md`.

From team research (G6 D7, synthesis §4.6–4.7): AIA A305-2020 summary; ConsensusDocs 721; BLS TRIR definitions; CiteCheck 2026 (URLs in `research/streams/G6_schedule_leadtime_discovery_prequal.md`).

Teammate designs: Sohan (03, 22 Nov 2026), Yash (01, 20 Nov), Arya (02, 22 Nov); DOC1 v1.1; DOC2-overall v1.2; counterparts DOC2-vendor_subcontractor_discovery, DOC2-bid_leveling, DOC2-schedule_delivery_risk, DOC2-reviewer_challenger (v1.0 texts, read 26 Nov).
