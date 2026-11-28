# DOC 2 — Product Discovery (`product_discovery`)

Project: Amber Specialist Suite · Specialist id `product_discovery` · Tool prefix `product_discovery.` · Folder `specialists/product_discovery/` · MCP server `amber-product-discovery` · Tier T2 (solid; bounded agentic search loop)
Version 1.1.1 · 27 Nov 2026 · conforms to DOC2-overall v1.3 (incl. §2.13 v1.1 amendments, §2.14 operator console, §2.15 v1.3 amendments) and DOC1 v1.1 (F9).
Domain owner design: Arya (Agent 1). Rule prefixes: `A1-H*` / `A1-C*` (Arya's IDs, kept unchanged); new rules use `PD-`.
Labels: **Sourced** (a cited, opened source says it) · **Proposed** (design choice) · **Config** (deployment value) · **Open** (undecided) · **[VERIFY]** (not confirmable from public sources in this pass; reason and fallback stated).
Models: role aliases {small, mid, strong, reviewer, vlm, checker} through the BYOK, provider-agnostic gateway (DOC2-overall §2.2, §2.13 "Model providers"). No provider-specific feature (server-side search, citations API, provider prompt caching) is used.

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

**Question answered.** "The specified product is late, unavailable or being challenged. Which products from other manufacturers might meet this requirement set, and exactly where does each one match, fall short or lack evidence?"

**Output.** A *review package*: a requirement × candidate comparison matrix, with one cell per pair. Each cell has a status, a normalized value and evidence IDs. The package also carries a candidate list sorted by evidence completeness, evidence gaps, and handoff requests. It is never a recommendation to buy and never a statement that a product is equal. (Proposed, from Arya.)

| Owns | Never does (hard gate or by construction) |
|---|---|
| Reading the specified item (spec section, article, page, basis-of-design product), or reusing compliance's requirement set, and classifying each requirement as REQUIRED / PREFERRED / INFORMATIONAL | Declare a product equal, equivalent, compliant, approved, available, in stock or "best". No output enum can express these (DOC2-overall §2.5) |
| Pinning product identity: maker legal entity + model + variant (ordering code) + document revision, plus GTIN where shown | Change the spec, basis of design or drawings |
| Running a bounded search for candidates **by product class and features, not by brand** | Contact manufacturers, distributors or reps; request quotes; place orders. There is no contact tool |
| Fetching cut sheets, extracting values with locators, and verifying in code that each model string exists on a manufacturer-domain or certified-registry page (fetch-then-verify) | Treat an earlier project's approval as precedent (Memphis rule, via Arya) |
| Normalizing units (UCUM) and test conditions, then comparing deterministically | Scrape UL Product iQ or AHRI. Their terms forbid automated harvesting or require a licence (Sourced, G6 6.4, 6.5); a human looks these up |
| Listing missing, stale, conflicting and claim-only evidence, each with who can supply it | Predict lead time (lead_time owns this), find suppliers (vendor_discovery), or judge compliance verdicts (compliance) |
| Honouring the spec's substitution clause (Division 01 25 00 or Section 01 60 00 style) | Proceed when substitutions are barred. The result is `blocked`, SUBSTITUTION_NOT_PERMITTED (A1-H1) |

**Who signs.**
- The **design professional / engineer of record (EOR)** decides any substitution or or-equal. The substitution process is a formal Division 01 step, the A/E decides, and convenience substitutions are not allowed (Sourced: UH 01 25 00, G6 6.1).
- The **procurement lead** owns identity confirmation and evidence chasing.
- The **compliance reviewer** owns certificate and listing verification.

**Counting rule (suite-wide; CR-product_discovery-02 accepted in DOC2-overall §2.13).** A candidate counts toward any downstream decision (schedule mitigation, bid alternate) only after compliance has produced a result for it (§S.7). Every `candidate_product` finding carries `check_status` = `DISCOVERED_UNCHECKED` until the coordinator links the `compliance.check_candidate` result, when it becomes `COMPLIANCE_RESULT_LINKED` (no re-run of product discovery). `COMPLIANCE_RESULT_LINKED` states that a result exists, not what it says.

**Follow-up runs (CR-product_discovery-01 accepted with modification).** When compliance finds a deviation and alternatives are wanted, product discovery is started in a **follow-up run** (new `correlation_id` linked to the parent; automatic depth 1), never in the same run that produced the compliance result (DOC2-overall §2.13).

---

## §S.2 — Tool Surface

MCP server `amber-product-discovery`; HTTP `POST /v1/product_discovery/{tool}`. Shared tools (`get_result`, `check_freshness`, `list_dependents`, `get_job`) come from DOC2-overall §2.7. All task inputs are strict (unknown fields rejected, SCHEMA_INVALID); outputs are additive-tolerant (DOC2-overall §2.5).

| Tool | When to use | When not to use | Returns |
|---|---|---|---|
| `product_discovery.find_alternatives` | A specified product needs alternatives (late, unavailable, discontinued, deviation found, mitigation) | The spec bars substitution (the tool still runs and returns `blocked`); a known candidate only needs comparing (use `compare_candidates`) | Requirements, candidates, matrix, gaps, handoffs |
| `product_discovery.compare_candidates` | Caller already holds candidate product refs (for example a bid alternate or a submittal) and wants the matrix only. No search | Discovery is needed | Matrix for the given candidates |
| `product_discovery.resolve_product` | Pin a free-text product mention (bid line, schedule note) to a maker + model + variant identity with evidence | Comparing against requirements | `product_id` + identity status, or AMBIGUOUS_ITEM |

### Task input (`find_alternatives`; `compare_candidates` uses the same task minus `search` plus `candidates[]`)

| Field | Type | Unit / enum | Req. | Notes |
|---|---|---|---|---|
| `item_id` | string | Amber ID | yes | — |
| `equipment_class` | enum `PdEquipmentClass` (§S.6) | `generator_diesel \| ups_static \| switchgear_lv \| switchboard \| switchgear_mv \| ats \| chiller \| crah \| transformer_dry \| other` | yes | Shared coarse enum, lower_snake_case, owned by DOC3-overall (DOC2-overall §2.15 A); carried unchanged on every seam. Selects the fallback must-match profile; `ats`, `crah`, `transformer_dry`, `other` have no profile (spec only) |
| `spec_ref` | object {document_id: string, section: string (MasterFormat, e.g. "26 32 13"), articles[]: string} | — | one of spec_ref / requirement_set_id | Spec section for extraction |
| `requirement_set_id` | string | compliance-owned ID | one of spec_ref / requirement_set_id | Preferred: reuse compliance's atomic requirements (no second extraction). Required for the PD-HO-1 handoff (§S.7) |
| `division01_document_ids[]` | string[] | Amber IDs | no | 01 25 00 / 01 60 00 documents to scan for the substitution clause |
| `specified_product` | object {maker_text, model_text, variant_text?, datasheet_document_id?} | — | no | Basis of design; resolved with `resolve_product` logic (A1-H2) |
| `reason` | enum | `LATE \| UNAVAILABLE \| DISCONTINUED \| DEVIATION_FOUND \| SCHEDULE_MITIGATION \| COST_REVIEW` | yes | Drives no rule; recorded for the memo |
| `unmet_requirement_ids[]` | string[] | compliance requirement IDs | no (yes when `reason=DEVIATION_FOUND` from a follow-up run) | These become the discriminating search features (§S.3 decision 3) |
| `origin_finding_ids[]` | string[] | finding IDs | no | Upstream findings (compliance deviation, schedule mitigation) that caused the call; read by ID |
| `substitution_context` | object {clause_document_id?, phase `BIDDING \| POST_AWARD`, owner_rules_profile?} | — | no | If absent, the agent still scans `division01_document_ids` and the spec |
| `constraints` | object {quantity: int ≥1, destination_region: `Region` {postal_code?, iso_3166_2?, country (ISO 3166-1 alpha-2)} (DOC2-overall §2.15 A; at least one of postal_code / iso_3166_2; free text rejected), needed_by_date: date ISO-8601, max_footprint_mm?: {l, w, h}, max_weight_kg?: number} | mm, kg | no | Never prices. Never the project name in outbound queries. `destination_region` is passed unchanged as lead_time's `ship_to_region` and vendor_discovery's `region.anchor` |
| `search` | object {max_candidates: int (default 5, max 10), exclude_makers[]: string, include_makers[]: string, source_tiers_allowed[]: enum `evidence.tier` subset} | — | no | `include_makers` seeds search but never bypasses verification; ignored on held-out eval runs (§S.10) |
| `candidates[]` (compare only) | array of {product_id} or {maker_text, model_text, datasheet_document_id} | — | compare only | 1–10 |

### Task input (`resolve_product`)

| Field | Type | Req. | Notes |
|---|---|---|---|
| `mentions[]` | array (1–20) of {mention_id: string, maker_text?: string, model_text?: string, free_text?: string ≤300 chars, source_ref: {document_id, locator} \| {finding_id}} | yes | A bid line, schedule note or lead_time A2-H3 request |
| `equipment_class` | `PdEquipmentClass` | yes | — |
| `spec_section` | string? | no | MasterFormat number |
| `rating` | {value: number, unit_ucum: string}? | no | e.g. {2000, "kW"}; narrows variant choice only |
| `datasheet_document_ids[]` | string[]? | no | Caller-held datasheets; searched before any web fetch |

Returns one `specified_product_identity` finding per mention with `identity_status` (§S.6) and, when pinned, `product_id`; otherwise AMBIGUOUS_ITEM in `errors[]` plus an open item (`DOCUMENT_MISSING`, ordering code).

Request envelope fields (`mode` ONLINE | OFFLINE_SNAPSHOT, `snapshot_id`, `options.size_hint`, coordinator-set `access`) are per DOC2-overall §2.5 and §2.13.

### Output finding `type` enum

| type | Meaning | Severity default |
|---|---|---|
| `requirement_extracted` | One atomic requirement with class REQUIRED/PREFERRED/INFORMATIONAL and its locator | info |
| `requirement_ambiguous` | shall/should or table/text conflict (A1-H3) | review |
| `specified_product_identity` | Basis product pinned (or not) to maker+model+variant+revision | info / review |
| `substitution_clause` | Clause found: `PERMITTED_WITH_REQUEST \| OR_EQUAL_ONLY \| NOT_PERMITTED \| SOLE_SOURCE \| SILENT` | info / blocking |
| `candidate_product` | A verified candidate identity (passed PD-V gates) | info |
| `candidate_rejected_unverified` | A proposed name or model failed fetch-then-verify. Kept only in `checks_run` and the trace; never shown as a product | — (not released as a finding to Amber; audit only) |
| `matrix_cell` | One requirement × candidate comparison | info / review |
| `candidate_completeness` | Required attributes evidenced / required total, unknown count, sort key | info |
| `evidence_conflict` | Two documents disagree on a value or test condition (A1-H5) | review |
| `claim_only_certification` | Standard or listing claimed without certificate or listing document (A1-H6) | review |
| `stale_maker_document` | Datasheet older than the A1-C2 window, or superseded | review |
| `delivery_claim_flag` | Maker delivery text noticeably shorter than the basis (A1-C4); forwarded to lead_time | review |
| `consequential_item` | Item on the safety-critical list (A1-H7) | blocking |
| `injection_quarantined` | Retrieved text tried to instruct, or asked to be ranked or approved (A1-H8) | blocking (for that source) |
| `no_candidates_found` | Search budget spent with zero verified candidates; reports the classes and sources searched | review |
| `possible_rebrand` | Two verified candidates with different maker entities but matching model family and values (private label suspected); never merged | review |
| `human_lookup_required` | A source needed for a cell is `automation_allowed=false` (UL Product iQ, AHRI Directory); the gap names the lookup to do | review |

### Cell status enum (Arya's, kept; `CONFLICT` split per her worked example)
`MET_BY_EVIDENCE | NOT_MET | NEAR_MISS | CONFLICT_VALUE | CONFLICT_CONDITION | UNKNOWN | CLAIMED_ONLY | NOT_APPLICABLE`. These are evidence statements, not compliance verdicts (compliance owns verdicts).

Every finding carries `subject_key` = hash(type + subject IDs, no evidence IDs) (DOC2-overall §2.15 A). Subject IDs: `candidate_product` → product_id; `matrix_cell` → requirement_id + product_id; `requirement_*` → requirement_id; `substitution_clause` → item_id + document_id; `candidate_completeness` → product_id + requirement_set_id; others → item_id + rule ID. (Omitted from the trimmed example below.)

### Specialist value fields (`findings[].values[]`)
- `matrix_cell`: `requirement_id`, `product_id`, `status`, `spec_value` {op, value, unit_ucum, condition}, `offered_value` {value, unit_ucum, condition, original_string}, `delta_pct`, `evidence_level` (DATASHEET \| CERTIFICATE \| DISTRIBUTOR \| CLAIM_ONLY; mapped to `evidence.tier` in §S.6), `comparison_rule_id`
- `candidate_product`: `product_id`, `product_version` (doc revision), `maker_entity_text`, `maker_domain`, `company_id?` (only after vendor_discovery resolves the maker), `model`, `variant`, `doc_revision_date`, `gtin?`, `class_code?` {system ETIM\|BSDD\|NONE, code, version}, `identity_status`, `check_status` (DISCOVERED_UNCHECKED \| COMPLIANCE_RESULT_LINKED; CR-02), `compliance_result_id?`, `verify_span_evidence_id`, `fetch_receipt_id`
- `candidate_completeness`: `required_total`, `required_evidenced`, `completeness_pct`, `unknown_count`, `sort_key` (printed string), `listed_as` `SHORTLIST_FOR_REVIEW | INSUFFICIENT_EVIDENCE`

### Example (SYNTHETIC; all names, models and URLs fictional)

Request:
```json
{"schema_version":"1.0.0","request_id":"SYN-REQ-PD-0042","correlation_id":"SYN-CHAIN-0007",
 "caller":"amber","project_id":"SYN-PRJ-DC1","package_id":"SYN-DC1-GEN","item_ids":["SYN-ITM-GEN-01"],
 "document_ids":["SYN-DOC-263213-A2","SYN-DOC-012500"],"jurisdiction_profile_id":"private_us_conservative",
 "deployment_profile_id":"cloud","mode":"OFFLINE_SNAPSHOT","snapshot_id":"SYN-SNAP-PD-0003",
 "task":{"item_id":"SYN-ITM-GEN-01","equipment_class":"generator_diesel",
   "spec_ref":{"document_id":"SYN-DOC-263213-A2","section":"26 32 13","articles":["2.1","2.2"]},
   "specified_product":{"maker_text":"Norrland Dynamo (SYNTHETIC)","model_text":"ND-2000S"},
   "reason":"LATE","substitution_context":{"clause_document_id":"SYN-DOC-012500","phase":"POST_AWARD"},
   "division01_document_ids":["SYN-DOC-012500"],
   "constraints":{"quantity":4,"destination_region":{"postal_code":"00001","iso_3166_2":"US-VA","country":"US"},"needed_by_date":"2027-06-30"},
   "search":{"max_candidates":5}},
 "options":{"response_format":"concise","size_hint":"Medium"}}
```

Response (trimmed):
```json
{"status":"needs_human","summary":"2 verified candidates from 5 proposed; neither has all required attributes evidenced. Rating class on SYN-PRD-0B is UNKNOWN. Review by EOR required; candidates sent to compliance.",
 "findings":[
  {"type":"substitution_clause","statement":"01 25 00 §1.4 permits substitution requests with comparison data","severity":"info","evidence_ids":["EV-01"]},
  {"type":"candidate_product","statement":"SYN-PRD-0A: Kjellgen Kraft (SYNTHETIC) KG-2000E, variant 480V-60Hz, datasheet rev 2026-08","severity":"info",
   "values":[{"field":"identity_status","value":"VERIFIED_MAKER_DOMAIN"},{"field":"check_status","value":"DISCOVERED_UNCHECKED"},{"field":"fetch_receipt_id","value":"SYN-RCPT-0A1"}],
   "confidence":{"band":"high","kind":"match","calibration":"uncalibrated","method":"PD-V1..V8"},"evidence_ids":["EV-10"]},
  {"type":"matrix_cell","statement":"SYN-PRD-0A standby rating 2000 kWe at ISO 8528-1 ESP meets R1 (≥2000 kWe ESP)",
   "values":[{"field":"status","value":"MET_BY_EVIDENCE"},{"field":"offered_value","value":2000,"unit":"kW"}],
   "confidence":{"band":"high","kind":"extraction","calibration":"uncalibrated","method":"rule+V1-V4"},"evidence_ids":["EV-11"]},
  {"type":"matrix_cell","statement":"SYN-PRD-0B lists 2000 kW without a rating class; R1 must-match needs ESP",
   "values":[{"field":"status","value":"UNKNOWN"}],"severity":"review","evidence_ids":["EV-21"]},
  {"type":"candidate_completeness","statement":"SYN-PRD-0A: 6 of 7 required evidenced; sort key 0.857|1",
   "values":[{"field":"listed_as","value":"SHORTLIST_FOR_REVIEW"}]}],
 "evidence":[{"evidence_id":"EV-11","tier":"manufacturer_web","side":"web","url":"syn://kjellgen.example/pdf/KG-2000E-spec.pdf","retrieved_at":"2026-10-02T10:14:00Z","content_hash":"sha256:syn…","locator":{"page":1,"bbox":[72,410,301,424]},"quote":"2000 kWe Standby (ESP)","verified":true}],
 "open_items":[{"reason_code":"EVIDENCE_INSUFFICIENT","question":"Supply SYN-PRD-0B datasheet page stating ISO 8528-1 rating class","from":"procurement_lead","blocking":true,"answer_schema":{"document_id":"string"}}],
 "handoff_requests":[{"target_specialist":"spec_submittal_compliance","tool":"compliance.check_candidate","reason_code":"PD-HO-1","task":{"requirement_set_id":"SYN-RS-263213-A2","product_id":"SYN-PRD-0A","item_id":"SYN-ITM-GEN-01","candidate_document_ids":["SYN-DOC-KG2000E"],"origin":"discovery_candidate","caller_finding_ids":["SYN-F-PD-0A"]}}],
 "review":{"status":"REQUIRED","reviewer_role":"engineer_of_record","reason_codes":["A1-H4","A1-C3"]}}
```
(Handoff task reconciled field by field with DOC2-spec_submittal_compliance §S.2 `compliance.check_candidate.task` (inputs strict): `requirement_set_id`, `product_id`, `item_id`, `candidate_document_ids`, `origin`, `caller_finding_ids`. Open-item `reason_code` uses the shared registry (DOC2-overall §2.13); the rule ID A1-H4 stays in `review.reason_codes` and `checks_run`.)

---

## §S.3 — Agentic Core

One model in the shared loop (DOC2-overall §2.3), role alias `mid` as lead. On Large tasks only, it may fan out 2–4 parallel **readers** (Sourced pattern: breadth-first research is where multi-agent gains were measured, synthesis §2.3 / G1 F1.2).

Why an agentic core here (bet B, C18). Tool-using, self-correcting extraction beat fixed single-pass pipelines on heterogeneous documents in measured studies (DocETL +21–80%; tools +28–40 points across formats), and an adaptive-retry/routing hybrid recovered about 89% of a reflexive loop's gain at about 1.15× cost ([Shankar et al. 2025](https://consensus.app/papers/details/w:75d518cd-7c4d-43da-abae-5e6e92273b50/?utm_source=claude_desktop); [Uniyal et al. 2026](https://consensus.app/papers/details/w:24073395-b483-404c-9c08-2b406ef60f34/?utm_source=claude_desktop); [Kulkarni et al. 2026](https://consensus.app/papers/details/w:74a1085c-cd56-47dd-b9e3-3c4205edb2dc/?utm_source=claude_desktop); abstract-level, C18). Cut sheets are exactly that kind of heterogeneous input; the bounded loop plus located repair is our "adaptive retry", and A9 tests the claim (below). C23 adds the counterweight: web agents reach the right pages but rarely extract the decisive evidence, and 12.6% of trajectories cited fabricated facts ([Sakib et al. 2026, MIRAGE](https://consensus.app/papers/details/w:ddfb104f-e675-49bf-8cef-8d6984cb5f3f/?utm_source=claude_desktop)), so the model proposes and code disposes (§S.4).

- Readers are cheap-model sub-runs. Each one gets one candidate URL set and returns pass-1 evidence only.
- Readers cannot propose candidates or write claims.
- The lead owns all state. This is not a "team of agents" (DOC1 scope flag).

### Judgment decisions the model makes
1. Which spec articles, schedules and Division 01 documents carry requirements and the substitution clause, and in what order to read them.
2. Mapping messy requirement text to atomic records: parameter, operator, value, unit, condition. Also proposing REQUIRED/PREFERRED/INFORMATIONAL; code checks the class against modal words (PD-R1).
3. Which requirements are **discriminating** for search, meaning the class plus 3–6 features used to build queries (for example rating class + kW + voltage + emissions tier).
4. Search strategy: query wording by product class and features, which source tiers to try next, and when to stop because the budget is spent or results are saturated.
5. Which fetched documents are the right cut sheet for the variant. A family datasheet versus a variant page is a judgment; code then checks that the model string is present.
6. Locating values in cut sheets: tables, footnotes and rating-condition notes. Also reading the test conditions attached to each value (ambient temperature, altitude, power factor, rating class, test standard).
7. Whether a later document supersedes an earlier one (revision dates, "replaces" notes).
8. Wording of evidence gaps and open-item questions, and which handoffs to request.
9. Which search hits are worth a human lookup: when a hit's maker domain is not terms-cleared (PD-S6), the model words the HUMAN_LOOKUP_REQUIRED request for the datasheet instead of fetching (CR-overall-40). Verification then runs on the user-supplied document.

The model does **not** decide: cell statuses, unit conversion, completeness, sort order, verification of identity, substitution permission outcome, or whether a candidate is released.

### Tools

| Tool | Signature | Notes |
|---|---|---|
| `read_page` | (document_id, page) → text + tokens | shared |
| `get_table` | (document_id, table_id) → cells with bboxes | shared |
| `search_doc` | (document_id, query) → hits with locators | shared |
| `ocr_page` / `vlm_page` | (document_id, page) → text / structured | shared; vlm only cloud or local VLM |
| `get_finding` | (finding_id) → finding | shared; reads compliance requirement sets, upstream results |
| `convert_units` / `calc` | (value, from_ucum, to_ucum) / (expr) | shared, code |
| `search_web` | (query: string, class_hint?: PdEquipmentClass, max_results: int ≤10) → [{hit_id, url, title, snippet_marked_nonevidence}] | Shared SearchProvider interface with vendor_discovery (same name and shape). ONLINE only. **Snippets never count as evidence** (PD-V5). Query built from allow-listed fields only (PD-S1). Results are held in run memory only and never persisted (PD-S4, provider terms) |
| `search_snapshot` | (query: string, source_ids?: string[], max_results ≤10) → [{hit_id, snapshot_page_id, url, title}] | OFFLINE_SNAPSHOT and all eval runs: SQLite FTS5 BM25 over captured pages, ties broken by URL |
| `fetch_page` | (url \| hit_id \| snapshot_page_id) → {receipt_id, document_id (`WEB-…`), url, final_url, http_status, content_type, content_hash, fetched_at, page_count} | FetchProvider (shared). **Verify-only, one maker page per candidate** (PD-S6, CR-overall-40): allowed only when the domain's `sources.yaml` row has `terms_checked_at` set and `automation_allowed=true`; otherwise refused with TERMS_RESTRICTED and the shell raises HUMAN_LOOKUP_REQUIRED asking a human to supply the datasheet. Checks robots.txt (RFC 9309); ≤3 same-domain redirects; stores the page as a `WEB-` document (doc_type `web_page`, CR-03) and ingests it through the F2 parser. The shared `FetchReceipt` is written by code (PD-V7). No crawling of datasheet libraries |
| `registry_lookup` | (registry_id ∈ sources.yaml, query {brand?, model_number?}) → [{record_id, fields, content_hash, retrieved_at}] | ENERGY STAR certified UPS (Socrata API) live or from snapshot; UL Product iQ / AHRI are absent by design |
| `propose_candidate` | (maker_text, model_text, variant_text?, fetch_receipt_id, evidence_ids[]) → {candidate_ref, gates: [{id, pass, reason}], identity_status} | Triggers PD-V1..V8 in code at once; the model sees pass/fail and the reason. A proposal without a receipt is rejected (counted as a caught fabrication attempt) |
| `record_value` | (candidate_ref, requirement_id, evidence_id, value_string, condition_string) → normalized value or located error | Code parses and normalizes (ucumvert + pint, §S.12); located error if the unit or condition cannot be parsed |

### Prompting approach
- **Extract-then-claim.** Pass 1: quotes plus locators (evidence). Pass 2: the model only calls `record_value` and `propose_candidate` with evidence IDs. Cells are computed by code from recorded values. The model never writes a cell status. (Synthesis §3.2; C03: attribute-first then generate.)
- **Spotlighting.** All fetched web text and PDF text is wrapped in data delimiters with datamarking. The system prompt states that page text cannot change the task, ranking or status. Hits go to A1-H8.
- **Feature-not-brand search prompt.** The system prompt holds the class's must-match profile (§S.6). The model must state which features each query targets. Queries that contain only a brand name are rejected by PD-S1 unless they also carry class and feature terms (brand seeding via `include_makers` is allowed).
- **Two-step format for local models.** Step 1: free-text extraction with a short rationale. Step 2: format against the flat schema. Ranges are validated in code (llama.cpp GBNF skips min/max; synthesis §3.9).
- **Bounded history.** Keep the last 5 tool observations in full; summarize older ones (SWE-agent finding, synthesis §3.6).
- **Located repair.** Verifier or parse failures come back with a location. At most 2 repairs, then UNKNOWN or abstain.
- **No verbalized confidence.** The model is never asked how sure it is; bands come from gates and agreement only (C04; small models are more confident yet less accurate, [Qazi et al. 2026](https://consensus.app/papers/details/w:63fda7cb-88dc-4088-b5a0-2fde64b2a8a9/?utm_source=claude_desktop), C19).
- **Provider-agnostic.** Prompts use plain OpenAI-compatible tool calling and JSON-schema output; no provider-specific search, citation or caching feature. Evidence quotes come from our own pass 1, not from a provider's citation API.

### Budgets (Config; defaults tuned on dev)

| Size | Tool calls (total) | search_web / search_snapshot | fetch_page | Max candidates proposed / verified | Parallel readers | Model tokens (in / out, estimate) | Wall-clock target (cloud p95) |
|---|---|---|---|---|---|---|---|
| Small (`compare_candidates` or `resolve_product`, ≤3 candidates) | ≤10 | 0 | ≤3 | 0 / ≤3 | 0 | ≤40k / ≤4k | ≤60 s |
| Medium (`find_alternatives`, default) | ≤30 | ≤8 | ≤12 | ≤10 / ≤5 | 0 | ≤150k / ≤12k | ≤4 min |
| Large (multiple items or `max_candidates` >5) | ≤80 | ≤20 | ≤30 | ≤20 / ≤10 | 2–4 | ≤400k / ≤30k (lead + readers) | ≤10 min |

The tool-call totals are the suite defaults (DOC2-overall §2.3). The per-tool splits and token caps are Proposed (Config, tuned on dev; no public default). Token caps are enforced by the gateway per run. When the budget runs out, the run returns the best partial result with status `partial` and BUDGET_EXHAUSTED in `errors[]` (retryable=false), never silently. A console `set_budget` can raise the remainder up to the profile maximum (§S.5 console).

### Pipeline mode (ablation A9)
The same tools in a fixed order:
1. Requirements (reuse the set or extract every Part 2 article).
2. A substitution clause scan over the supplied Division 01 documents (`search_doc` on "substitut", "or equal", "no substitution", "sole source").
3. One templated query per allowed source tier: `"<class name> <top-3 must-match feature values> datasheet"` (`search_snapshot` in eval).
4. Fetch the top-k (k = 2 × max_candidates) results in rank order.
5. Propose the maker and model found in each document's title block (first page, largest-font line containing a model-like token).
6. `record_value` for every requirement via `search_doc` on the parameter name and its dictionary synonyms.
7. The shell runs as normal (same PD-V gates, same rule pack, same cells).

There is no adaptive re-querying, no supersession judgment, no repair beyond the shell's located-error retry, and no reader fan-out. The A9 protocol is in §S.10 (paired held-out queries; outcome and process metrics after Zhang et al. 2026, C18).

---

## §S.4 — Deterministic Shell

### Invariants specific to this specialist
1. **Fetch-then-verify (PD-V).** No product, model or maker string reaches the output unless it passes PD-V1..V8. Each kept entity is bound to a code-written fetch receipt (C23: HMAC-signed tool receipts caught 94.2% of fabricated tool references and independent re-fetching caught 78.4% of URL fabrications, [Basu 2026](https://consensus.app/papers/details/w:8072b1c6-b24a-41e7-86dd-546c45351fd3/?utm_source=claude_desktop); 3–13% of citation URLs from LLMs and deep-research agents never existed and a liveness check cut non-resolving URLs to <1%, [Rao et al. 2026](https://consensus.app/papers/details/w:52602b3d-172e-48ba-8499-bf7fd87f5d64/?utm_source=claude_desktop); abstract-level). Retrieval alone is not enough: entities without Wikipedia pages are hallucinated most and retrieval only slightly reduces it ([Zhao et al. 2024, WildHallucinations](https://consensus.app/papers/details/w:82a32471-2b98-4bd4-85f1-4c9575573a99/?utm_source=claude_desktop)), which describes most niche equipment makers and model numbers.
2. **Cells by code.** Status = f(spec_value, offered_value, conditions, evidence_level). The model cannot write it.
3. **Missing must-match → UNKNOWN.** Never MET, never zero, never "typical" (DOC1 F9 acceptance).
4. **No composite score.** Sort key = (completeness_pct desc, unknown_count asc, conflict_count asc, product_id asc), printed per candidate (Arya).
5. **Outbound query hygiene.** Queries are built only from allow-listed public fields: class, feature values, maker and model of public products, region at country/state level. Never project name, prices, internal IDs or bidder names.
6. **Unchecked candidates are labelled.** `check_status=DISCOVERED_UNCHECKED` until the coordinator links a compliance result (CR-02).
7. **Search results are transient.** Provider result lists live only in run memory; the trace keeps the query hash, provider, result count and the receipts of pages we fetched ourselves (PD-S4; Brave and Tavily terms forbid storing results, §S.12).
8. **No live search in evaluation.** All eval runs use OFFLINE_SNAPSHOT (PD-S5): provider terms forbid using results to evaluate AI models (§S.12), and live search is not reproducible.

### Fetch-then-verify gates (Sourced rule G6 D-21, adapted; thresholds Config)

| ID | Check | Default |
|---|---|---|
| PD-V1 | The verifying source is one of: (a) a **user-supplied** document in scope (Amber document_id, including one a human attached after HUMAN_LOOKUP_REQUIRED); (b) an ENERGY STAR registry record read in this run or from the snapshot; (c) a single terms-allowed maker page fetched **in this run** (PD-S6) or read from the active snapshot with a manifest hash | Datasheets are user-supplied by default (CR-overall-40) |
| PD-V2 | For web evidence: host is on the maker's official domain list (`sources.yaml` → `maker_domains`, terms checked, curated by Arya); for registry evidence: an ENERGY STAR record; for a user-supplied document: the maker's name or logo text is on the document and the uploader is a named human (identity_status `VERIFIED_USER_DOCUMENT`) | Distributor pages give only `DISTRIBUTOR` level and cannot verify identity |
| PD-V3 | The exact model string appears in the stored text after normalization (NFKC, case-fold, whitespace and hyphen variants such as "ND-2000S" = "ND 2000S"; no other edits) | Exact after normalization; zero tolerance on characters |
| PD-V4 | Maker name appears on the same document (token-set ratio ≥ 0.92), or the domain is a registered maker domain | 0.92 (Sourced default G6); 0.80–0.92 → human "possible match" |
| PD-V5 | Evidence is fetched text, never a search snippet | — |
| PD-V6 | Variant: if the requirement depends on the variant (voltage, rating), the variant/ordering code must be on the cited page; a family sheet without it gives `identity_status=FAMILY_ONLY` and the variant-dependent cells become UNKNOWN | — |
| PD-V7 | **Fetch receipt.** Web evidence cites `evidence.fetch_receipt_id` → the shared `FetchReceipt` row (receipt_id, url, final_url, http_status, fetched_at, content_hash, warc_record_id, provider, terms_decision, liveness_checked_at; DOC2-overall §2.15 A). Rows are written only by FetchProvider code; the model can only pass a receipt_id. The verifier checks the receipt belongs to this run's ledger (or the active snapshot) and that content_hash matches the stored WARC record; any mismatch drops the candidate | Hard gate (C23, Basu 2026) |
| PD-V8 | **Liveness at release** (web evidence only; recorded in `liveness_checked_at`). ONLINE: the receipt's `final_url` returned 2xx in this run and its domain equals the receipt's registrable domain. OFFLINE: the manifest records a 2xx at capture. A 3xx to another domain, 4xx or 5xx → not released | Hard gate (C23, Rao et al. 2026) |

Each pass stores the URL, retrieved_at, content_hash, receipt and matched span as Evidence (DOC2-overall §2.6), with `side=web` (or `registry`) and `tier` per the mapping in §S.6.

### Rule table

| ID | Trigger | Action | Human role | Resume condition | Type |
|---|---|---|---|---|---|
| A1-H1 | Spec/drawing says no substitutions, names a sole source, or owner rules bar alternatives | **block**: status `blocked`, SUBSTITUTION_NOT_PERMITTED, clause locator cited; no search runs | Design professional | Addendum or written owner permission is ingested | Hard gate |
| A1-H2 | Specified product cannot be pinned to one maker+model+variant | **pause**: open item for ordering code or approved submittal; search may still run on requirements only, but the basis column is UNKNOWN | Procurement lead | Identity confirmed against a maker document | Hard gate |
| A1-H3 | Requirement wording unclear (shall vs should; table vs text conflict) | **restrict**: treat as REQUIRED for screening, flag `requirement_ambiguous` | Spec author / design professional | Class confirmed and recorded | Hard gate |
| A1-H4 | A REQUIRED attribute has no evidence for a candidate | **restrict**: cell UNKNOWN; candidate cannot be `SHORTLIST_FOR_REVIEW` if the attribute is must-match | Procurement lead | Maker document or written maker statement supplied | Hard gate |
| A1-H5 | Two documents disagree on a value, or test conditions differ from the spec's | **pause that cell**: CONFLICT_VALUE / CONFLICT_CONDITION, show both, choose neither | Engineer of record | Maker confirms in a document, or a human attaches one | Hard gate |
| A1-H6 | Standard or certification claimed without the certificate or listing document | **restrict**: CLAIMED_ONLY; UL/AHRI marked "human lookup required" | Compliance reviewer | Certificate or listing attached (human lookup) | Hard gate |
| A1-H7 | Item on the configured safety-critical list (fire, structural, life safety, electrical protection) | **flag**: `consequential_item`; review REQUIRED; package not forwarded as review-ready without the named reviewer | Licensed professional (Config) | Reviewer opens the package | Hard gate |
| A1-H8 | Retrieved text instructs the agent or asks to be ranked or approved | **block source**: quarantine document, log, emit `injection_quarantined`; INJECTION_SUSPECTED in errors if the only source for a candidate | Security owner | Owner clears or removes the source | Hard gate |
| A1-H9 | OFFLINE_SNAPSHOT and the snapshot lacks the class or maker | **abstain**: INSUFFICIENT_EVIDENCE (OFFLINE_NO_SNAPSHOT if no snapshot); no external call; no cloud fallback | Deployment owner | Snapshot refreshed and run repeated | Hard gate |
| A1-C1 | Numeric value just outside the requirement | **flag**: NEAR_MISS, never MET | Engineer of record | Reviewer accepts or rejects deviation | Config — tune on dev, no public default (Arya's example: 2% of spec value) |
| A1-C2 | Maker document older than N months or a superseded revision | **flag**: `stale_maker_document`; re-fetch online; keep the label if unchanged | Procurement lead | Newer document or reviewer accepts | Config — tune on dev, no public default (Arya's example: 24 months) |
| A1-C3 | Candidate evidences < X% of REQUIRED attributes | **restrict**: listed as INSUFFICIENT_EVIDENCE, not shortlist | Procurement lead | Completeness reaches X or reviewer overrides | Config — tune on dev, no public default (Arya's example: 80%) |
| A1-C4 | Maker-stated delivery much shorter than the basis | **flag** + handoff to lead_time; never used as fact | Schedule owner | Lead-time result attached | Config — tune on dev, no public default (Arya's example: >30% shorter) |
| PD-V1..V8 | Proposed candidate fails any verify gate | **drop** from output (trace only); fuzzy band → open item "possible match" | Procurement lead (fuzzy only) | Human confirms identity | Hard gate |
| PD-R1 | Model's REQUIRED/PREFERRED class contradicts modal words (shall/must/minimum/not less than vs should/preferred) | **restrict**: code class wins; mismatch → A1-H3 | Spec author | Class recorded | Hard gate |
| PD-U1 | Units not convertible (for example kVA vs kW with no power factor; dB vs dB(A)) | **restrict**: CONFLICT_CONDITION, never a comparison | Engineer of record | PF / weighting supplied in a document | Hard gate |
| PD-U2 | Test condition mismatch on a condition-sensitive parameter (generator rating class ESP/PRP/COP/DCP; chiller rating conditions; UPS PF; ambient/altitude derate) | **restrict**: CONFLICT_CONDITION | Engineer of record | Value at matching condition evidenced | Hard gate |
| PD-S1 | Search query has no class or feature terms (brand-only), or contains a non-allow-listed field | **reject query** (located error to model) | — | Model rewrites | Hard gate |
| PD-S6 | `fetch_page` on a maker domain whose `sources.yaml` row lacks `terms_checked_at`, or records terms that forbid robots or AI/ML use (e.g. Caterpillar, per R4), or a second page for the same candidate | **refuse fetch**: TERMS_RESTRICTED; open item HUMAN_LOOKUP_REQUIRED "supply the datasheet for the search hit at <url>" (the hit URL is the only search data kept, for operation of the run); candidate not released until verified per PD-V1 | Procurement lead | Datasheet attached as a user-supplied document; follow-up or re-run | Hard gate (CR-overall-40) |
| PD-S2 | Domain in `sources.yaml` has `automation_allowed=false` (UL Product iQ, AHRI Directory, login- or form-gated libraries), or robots.txt disallows the path, or robots.txt returns 5xx/unreachable (RFC 9309: assume complete disallow) | **block fetch**: TERMS_RESTRICTED (per-source, non-blocking, DOC2-overall §2.5) for that URL; `human_lookup_required` finding + open item HUMAN_LOOKUP_REQUIRED | Procurement lead / compliance reviewer | Human attaches the document or listing | Hard gate |
| PD-S3 | Zero verified candidates after the budget | **abstain** with `no_candidates_found`, listing classes, queries (hashes) and sources tried | Procurement lead | New constraint or source | Hard gate |
| PD-B1 | Tool budget exhausted with some verified candidates | **partial** status, BUDGET_EXHAUSTED | — | Re-call with larger size | Config (budgets §S.3) |
| PD-H1 | Candidate released while compliance has not returned | `check_status=DISCOVERED_UNCHECKED`; summary says so | — | Coordinator links the compliance result (CR-02) | Hard gate |
| PD-H2 | PD-HO-1 needed but no `requirement_set_id` exists (direct call with `spec_ref` only) | **restrict**: PD-HO-1 withheld; open item COMPLIANCE_PENDING asking Amber/coordinator to run `compliance.build_requirement_set` first (the coordinator's `find_alternatives` plan template does this up front) | Procurement lead | Requirement set exists; re-call or follow-up | Hard gate |
| PD-S4 | Any attempt to persist a provider's result list (URLs, titles, snippets) beyond the run | **drop**: only query_hash, provider, result_count and our own fetch receipts are written | — | — | Hard gate (Brave ToS §3.2(i); Tavily agreement) |
| PD-S5 | Eval harness run (`run.eval=true`) with `mode=ONLINE` | **block**: POLICY_BLOCKED; eval runs must be OFFLINE_SNAPSHOT | — | Re-run offline | Hard gate (Brave ToS §3.2(xiii); reproducibility) |
| PD-F1 | Follow-up request would exceed automatic depth 1 (e.g. compliance → PD → compliance → PD) | **no handoff**: open item for Amber/human instead | Procurement lead | Human starts a new run | Hard gate (DOC2-overall §2.13) |
| PD-P1 | Spec silent on a must-match parameter for the class | **restrict**: use the fallback profile parameter, tagged `source=INFERRED_PROFILE`; the cell can be UNKNOWN or NOT_MET but the requirement is marked INFORMATIONAL-plus-flag, never auto-REQUIRED | Engineer of record | EOR confirms parameter applies | Hard gate (profile content Config) |

### Cell computation (code; Proposed)

```
if requirement.unit/condition not comparable            → CONFLICT_CONDITION (PD-U1/U2)
elif no offered value with evidence                     → UNKNOWN (A1-H4)
elif ≥2 evidenced values disagree after normalization   → CONFLICT_VALUE (A1-H5)
elif evidence_level == CLAIM_ONLY or
     (requirement.kind == certification and level != CERTIFICATE) → CLAIMED_ONLY (A1-H6)
elif satisfies(op, spec, offered)                       → MET_BY_EVIDENCE
elif within A1-C1 band                                  → NEAR_MISS
else                                                    → NOT_MET
```
Evidence level ranking: CERTIFICATE > DATASHEET > DISTRIBUTOR > CLAIM_ONLY. A DISTRIBUTOR-only value can be shown but caps the cell at CLAIMED_ONLY for REQUIRED attributes (Proposed: a reseller page is discovery evidence, per Arya).

### Rule → shared registry codes (DOC2-overall §2.13)

| Rule | `open_item.reason_code` | `errors[].code` (if any) | Status effect |
|---|---|---|---|
| A1-H1 | SUBSTITUTION_CLAUSE | SUBSTITUTION_NOT_PERMITTED | blocked |
| A1-H2 | DOCUMENT_MISSING (ordering code / approved submittal) | AMBIGUOUS_ITEM | needs_human (basis column UNKNOWN) |
| A1-H3, PD-R1 | REQUIREMENT_AMBIGUOUS (CR-product_discovery-04, accepted in v1.3 §2.15 B) | — | needs_human |
| A1-H4, A1-C3 | EVIDENCE_INSUFFICIENT | — | needs_human / partial |
| A1-H5 | VALUE_CONFLICT | — | needs_human |
| PD-U1, PD-U2 | CONDITION_MISMATCH (v1.3 §2.15 B) | — | needs_human |
| A1-H6, PD-S2, PD-S6 | HUMAN_LOOKUP_REQUIRED | TERMS_RESTRICTED (per source) | review |
| A1-C2 | DOCUMENT_STALE | STALE_INPUT (if no newer doc online) | review |
| A1-H8 | — | INJECTION_SUSPECTED (if sole source) | blocked for that source |
| A1-H9 | — | OFFLINE_NO_SNAPSHOT / INSUFFICIENT_EVIDENCE | abstained |
| PD-V4 fuzzy band | POSSIBLE_MATCH | — | needs_human |
| Substitution clause SILENT, Division 01 not supplied | SUBSTITUTION_CLAUSE | — | review REQUIRED |
| PD-H2 | COMPLIANCE_PENDING | — | partial |
| PD-S3 | EVIDENCE_INSUFFICIENT | INSUFFICIENT_EVIDENCE | abstained |
| PD-B1 | — | BUDGET_EXHAUSTED | partial |
| PD-S5 | — | POLICY_BLOCKED | blocked |

Rule IDs themselves go into `checks_run[].check_id` and `review.reason_codes`; `handoff_requests[].reason_code` uses PD-HO-1..PD-HO-5 (§S.7).

### Confidence (per DOC2-overall §2.5, synthesis §3.3)
- `matrix_cell`: kind=`extraction`. The band is high only if V1–V4 pass and k=3 agreement holds on the recorded value (sampled only for REQUIRED cells).
- `candidate_product`: kind=`match`. High only when PD-V2 reached a maker domain and PD-V3 matched exactly.
- Nothing here is kind=`judgment`, except supersession decisions. Those go to V5 / reviewer triggers. All bands are `uncalibrated` until about 150 labels per kind.

---

## §S.5 — Flow

```mermaid
flowchart TD
  A["Request validated, scope lock, size computed"] --> A1{"Follow-up run from compliance?"}
  A1 -->|"yes: reason DEVIATION_FOUND"| A2["Read unmet_requirement_ids by ID"]
  A1 -->|"no"| B{"requirement_set_id given?"}
  A2 --> B
  B -->|"yes"| C["Read compliance requirement set by ID"]
  B -->|"no"| D["Agent extracts atomic requirements from spec_ref; PD-R1 class check"]
  D -->|"ambiguous"| D1["A1-H3 restrict: treat as REQUIRED, open item"]:::restrict
  C --> E["Scan Division 01 and spec for substitution clause"]
  D --> E
  D1 --> E
  E --> F{"Clause outcome"}
  F -->|"NOT_PERMITTED or SOLE_SOURCE"| X1[["blocked: SUBSTITUTION_NOT_PERMITTED, A1-H1, clause cited"]]:::block
  F -->|"SILENT, Division 01 missing"| F1["Open item SUBSTITUTION_CLAUSE; review REQUIRED"]:::pause
  F -->|"PERMITTED or OR_EQUAL_ONLY"| G["Resolve specified product identity"]
  F1 --> G
  G -->|"not pinned"| G1["A1-H2 open item; basis column UNKNOWN"]:::pause
  G -->|"pinned"| H{"Mode"}
  G1 --> H
  H -->|"OFFLINE_SNAPSHOT, no snapshot"| X2[["abstained: OFFLINE_NO_SNAPSHOT, A1-H9"]]:::abstain
  H -->|"OFFLINE_SNAPSHOT or eval run"| I["search_snapshot over the snapshot index"]
  H -->|"ONLINE, not eval"| J["search_web by class and features; PD-S1 query gate; results transient PD-S4; 2-4 readers on Large"]
  H -->|"ONLINE inside eval harness"| X5[["blocked: POLICY_BLOCKED, PD-S5"]]:::block
  H -->|"local model runtime down"| X4[["error: MODEL_UNAVAILABLE, no cloud fallback"]]:::abstain
  I --> K["fetch_page: one terms-checked maker page per candidate, PD-S6 and PD-S2; FetchReceipt by code"]
  J --> K
  UD["User-supplied datasheets in scope"] --> L
  K -->|"egress not allowed"| X3[["blocked: EGRESS_DENIED"]]:::block
  K -->|"terms unchecked or forbidding, UL, AHRI, login"| K1["TERMS_RESTRICTED; open item HUMAN_LOOKUP_REQUIRED: supply datasheet"]:::restrict
  K -->|"instruction-like text"| K2["A1-H8 quarantine source"]:::block
  K -->|"fetched"| L["propose_candidate: PD-V1 to PD-V8 in code"]
  K1 --> L
  K2 --> L
  L -->|"fail"| L1["drop; trace only; counted in eval"]
  L -->|"fuzzy 0.80 to 0.92"| L2["open item POSSIBLE_MATCH"]:::pause
  L -->|"pass"| M["record_value per requirement; normalize UCUM and conditions"]
  L2 --> M
  M --> N["Code computes cells, completeness, sort key"]
  N --> O["Verifier V1-V4 on all evidence; located repair at most 2"]
  O -->|"still failing"| O1["cell UNKNOWN, VERIFIER_FAILED logged"]
  O --> P{"Any verified candidate?"}
  O1 --> P
  P -->|"none, budget spent"| X6[["abstained: no_candidates_found, PD-S3"]]:::abstain
  P -->|"yes"| Q["Apply rule pack: A1-H4 to H7, A1-C1 to C4, PD-U, PD-P1"]
  Q --> R{"Gates"}
  R -->|"conflict, must-match unknown or consequential item"| S["status needs_human plus open_items"]:::pause
  R -->|"budget exhausted"| T["status partial, BUDGET_EXHAUSTED"]
  R -->|"clean"| U["status complete"]
  S --> V["handoff_requests"]
  T --> V
  U --> V
  V -->|"requirement_set_id known"| V1["PD-HO-1 compliance.check_candidate per verified candidate"]
  V -->|"no requirement_set_id"| V0["PD-H2: open item COMPLIANCE_PENDING"]:::pause
  V --> V2["PD-HO-2 lead_time.estimate_lead_time"]
  V --> V3["PD-HO-3 and PD-HO-4 vendor_discovery resolve_entity and find_vendors"]
  V1 --> W["Reviewer trigger? supersession judgment or cross-agent mismatch"]
  V0 --> W
  V2 --> W
  V3 --> W
  W --> Z["Envelope: review package, check_status DISCOVERED_UNCHECKED"]
  classDef block fill:#f88;
  classDef pause fill:#fc8;
  classDef restrict fill:#ffd;
  classDef abstain fill:#ccc;
```

### Console panel & observability (v1.2)

**1. Domain panel ("Discovery: candidates & receipts").** Four linked elements; every cell, number and badge opens its evidence (DOC2-overall §2.14 rule 3).

| Element | What the supervisor sees | Driven by |
|---|---|---|
| Comparison matrix | Rows = requirements (REQUIRED / PREFERRED / INFORMATIONAL, `source=INFERRED_PROFILE` tagged); columns = candidates in sort-key order; cells coloured **and** iconed by status; click → PDF bbox or fetched page quote | `matrix_cell.values` (status, spec_value, offered_value, original_string, evidence_level), `requirement_extracted` |
| Candidate cards | maker + model + variant, `identity_status`, `check_status` chip (UNCHECKED / LINKED → opens compliance result), completeness bar `required_evidenced / required_total`, printed sort key, `listed_as` | `candidate_product`, `candidate_completeness` |
| Fetch-receipt ledger | One row per receipt: URL, final URL, HTTP status, retrieved_at, content_hash (short), receipt check ✓/✗ (ledger + WARC hash), terms_decision, liveness_checked_at; user-supplied datasheets listed with uploader; dropped proposals listed separately with the failed gate (PD-V1..V8) | `tool.started`/`tool.call` (fetch_page; `terms_decision`), `domain.product_discovery.candidate_verification` |
| Search funnel | Bar: queries → hits → fetched → proposed → verified → released, per source tier; brand-only queries rejected (PD-S1) shown in grey; no result URLs shown (transient, PD-S4) | `tool.call` (search_*), `domain.product_discovery.candidate_verification`, `gate.fired` |

Also shown: the substitution-clause card (outcome + clause locator) pinned above the matrix, and `human_lookup_required` gaps as a "lookups to do" list (UL Product iQ, AHRI) that a human ticks off by attaching documents.

**2. Specialist events beyond §2.14.** One domain event, accepted in DOC2-overall v1.3 §2.15 C (CR-product_discovery-05): `domain.product_discovery.candidate_verification` {candidate_ref, maker_text_hash, model_text, fetch_receipt_id, gates: [{id PD-V1..V8, pass, reason}], identity_status, released: bool}. Search query text is not an event field; it stays in the `tool.call` args TraceBlob (scope-locked), so the funnel needs no other change.

**3. Mid-run controls.**
- `pause_run` / `resume_run`: any time; the in-flight fetch finishes and its receipt is kept.
- `set_budget`: may raise remaining `search_*` / `fetch_page` calls only up to the Large row of §S.3 (profile maximum); never lowers below calls already spent.
- `rerun_specialist mode=pipeline`: always available (A9 comparison on the same snapshot).
- `deny_handoff`: allowed on PD-HO-2..PD-HO-4; denying PD-HO-1 leaves `check_status=DISCOVERED_UNCHECKED` permanently on that run, and the panel says so.
- `answer_open_item`: identity (ordering code), POSSIBLE_MATCH, VALUE_CONFLICT; dependants recompute.
- `switch_profile` mid-run is refused (new runs only).

**4. Supervisor questions answered at a glance.**
- "Why is candidate B not on the shortlist?" → completeness bar + the UNKNOWN / CLAIMED_ONLY cells on must-match rows.
- "Did any model number come from the model's memory?" → receipt ledger: dropped proposals without a receipt, released = receipts with ledger/WARC check ✓ and 2xx, or user-supplied datasheets.
- "Has compliance looked at this candidate yet?" → `check_status` chip on each card.

---

## §S.6 — Domain Model Additions

### Enums

| Enum | Values | Notes |
|---|---|---|
| `PdEquipmentClass` | generator_diesel, ups_static, switchgear_lv, switchboard, switchgear_mv, ats, chiller, crah, transformer_dry, other | Superset of compliance's `equipment_class` (adds switchgear_mv, transformer_dry) |
| `IdentityStatus` | VERIFIED_USER_DOCUMENT, VERIFIED_MAKER_DOMAIN, VERIFIED_REGISTRY, FAMILY_ONLY, POSSIBLE_MATCH | A name alone never reaches VERIFIED_* |
| `CheckStatus` | DISCOVERED_UNCHECKED, COMPLIANCE_RESULT_LINKED | CR-02 (accepted) |
| `CellStatus` | MET_BY_EVIDENCE, NOT_MET, NEAR_MISS, CONFLICT_VALUE, CONFLICT_CONDITION, UNKNOWN, CLAIMED_ONLY, NOT_APPLICABLE | §S.2 |
| `EvidenceLevel` | CERTIFICATE > DATASHEET > DISTRIBUTOR > CLAIM_ONLY | Cell-level ranking; maps to `evidence.tier` below |
| `ClauseOutcome` | PERMITTED_WITH_REQUEST, OR_EQUAL_ONLY, NOT_PERMITTED, SOLE_SOURCE, SILENT | — |

**Equipment class on seams (DOC2-overall v1.3 §2.15 A).** Every handoff carries the coarse `equipment_class` unchanged (compliance, vendor_discovery `need.equipment_class`, lead_time `items[].equipment_class`). lead_time derives its finer subclass itself (e.g. chiller → chiller_air_cooled / chiller_water_cooled); product discovery may add a `subclass_hint` only in `scope_summary` text, never as a field. The former `class_map.yaml` is retired.

**Evidence tier mapping (DOC2-overall §2.13 registry).**

| EvidenceLevel / source | `evidence.tier` | `evidence.side` |
|---|---|---|
| DATASHEET from maker domain | manufacturer_web (fetched) or document_text / document_table (caller-supplied PDF) | web / claim |
| CERTIFICATE (listing or certificate document attached by a human) | certificate | human |
| ENERGY STAR record | registry | registry |
| DISTRIBUTOR | distributor_web | web |
| CLAIM_ONLY (marketing text) | claim_only | web |
| Spec requirement | document_text / document_table | requirement |
| Normalized or computed value | computed | computed |

### Entities

```
Requirement (derived view over compliance RequirementRecord when requirement_set_id given)
  requirement_id, requirement_set_id, parameter, operator (>=,<=,=,in,range,present),
  value, unit_ucum, condition {rating_class?, ambient_c?, altitude_m?, pf?, test_standard?,
  weighting?, rating_conditions_ref?}, class REQUIRED|PREFERRED|INFORMATIONAL,
  source SPEC|INFERRED_PROFILE, kind numeric|enum|certification|presence, locator(evidence_id)

CandidateProduct (extends core Product, DOC2-overall §2.6)
  product_id = "PRD-" + base32(sha256(maker_entity_norm | model_norm | variant_norm))[:12]
  version = doc_revision (new datasheet revision → new version, same product_id)
  maker_entity_text, company_id NULL (set only from a vendor_discovery result),
  maker_domain, model, variant, gtin NULL, class_code {system, code, version} NULL,
  identity_status (IdentityStatus), check_status (CheckStatus), compliance_result_id NULL

FetchReceipt — SHARED table (DOC2-overall v1.3 §2.15 A, CR-vendor_discovery-05), used as-is:
  receipt_id, url, final_url, http_status, fetched_at, content_hash, warc_record_id,
  provider, terms_decision, liveness_checked_at; written only by FetchProvider code (C23);
  Evidence references it via evidence.fetch_receipt_id. Fetched pages become WEB- documents
  (doc_type web_page, CR-03 accepted).

MatrixCell
  requirement_id, product_id, status (CellStatus), spec_value, offered_value,
  original_string, delta_pct, evidence_level, evidence_ids[], comparison_rule_id

SearchTrace (ledger, not output; provider-terms safe — PD-S4)
  run_id, query_hash (sha256 of normalized query), query_fields_used[], provider,
  result_count, fetched_receipt_ids[], proposed_candidates[], verify_results[]
  — no result URLs, titles or snippets are persisted; query text lives only in the
    scope-locked TraceBlob of the tool.call event (DOC2-overall §2.14)

SubstitutionClause
  document_id, locator, outcome (ClauseOutcome), phase, request_window_days NULL,
  decision_window_days NULL, required_fields[] (from 01 25 00: comparison, product data,
  schedule effect, cost, warranty, code-authority, similar installations) — the package
  maps its gaps to these
```

### Fallback must-match profiles (`config/product_discovery/profiles/*.yaml`)

Taken from G6 D6 (Inferred, rank 4) and used **only when the spec is silent** (PD-P1). The spec always overrides. Standards titles below were checked on publisher/ANSI pages this pass (§S.15).

| Class | Must match | May differ (flag) | Condition keys |
|---|---|---|---|
| generator_diesel | kW at the **same ISO 8528-1 rating class** (ESP/PRP/COP/DCP); voltage/frequency; emissions certification required by the AHJ; transient load acceptance if specified; fuel; NFPA 110 level if specified | Engine OEM; enclosure/sound (NOT_MET if above spec dB(A)); tank size | rating_class, ambient_c, altitude_m |
| ups_static | Output kVA and kW at the specified PF; topology / IEC 62040-3 classification; input/output voltage; runtime at load; parallel/redundancy; listing to **UL 1778** ("Uninterruptible Power Systems", Sourced UL) | Efficiency curve; battery chemistry if unspecified; footprint; ENERGY STAR status | pf, load_pct |
| switchboard / switchgear_lv | Voltage class; bus ampacity; short-circuit/interrupting rating at system voltage; **construction standard, not interchangeable**: UL 891 "Switchboards" (≤1 000 V nominal) vs UL 1558 "Metal-Enclosed Low-Voltage Power Circuit Breaker Switchgear" (≤1 000 V ac nominal, 1 058 V max; IEEE counterpart C37.20.1); drawout vs fixed if specified; arc-resistant if specified | Footprint (NOT_MET if exceeds room); metering brand; finish | system_voltage |
| switchgear_mv | Voltage class and BIL; continuous and short-circuit ratings; **IEEE C37.20.2 "Standard for Metal-Clad Switchgear"** vs metal-enclosed construction (not interchangeable); arc-resistant if specified | Footprint; relay brand | system_voltage |
| chiller | Capacity and full-load efficiency **at the specified rating conditions**; IPLV.IP / NPLV.IP per **AHRI 550/590 (I-P)** "Performance Rating of Water-chilling and Heat Pump Water-heating Packages Using the Vapor Compression Cycle" (2020 edition; Standard Rating Conditions in its Table 4: 44 °F leaving chilled water, 85 °F entering condenser water, 95 °F entering air for air-cooled; Sourced AHRI PDF); refrigerant; air vs water-cooled; electrical supply | Compressor type; footprint; sound | rating_conditions |

Generator note (Sourced, Cummins via G6 6.6): ESP is ≤200 h/yr at ≤70% average load, PRP is unlimited hours at ≤70%, and COP is unlimited at 100%. Cummins says DCP is not appropriate for Tier III/IV. So `2000 kW` without a class is UNKNOWN against an ESP requirement, and 2000 kW PRP versus 2000 kW ESP is CONFLICT_CONDITION (PD-U2). Chiller note: a capacity stated at conditions other than the spec's (or AHRI standard conditions when the spec cites them) is CONFLICT_CONDITION, and an NPLV is never compared with an IPLV.

### Classification codes (optional hint; never gates a cell)
- **ETIM** (Sourced, ETIM licence page). The ETIM classification model and the Modelling Class extension are published under ODC-BY 1.0: free to use, attribution required for public use, notices kept intact. The English master is open to all; several national language versions (including English UK and North America) are restricted to national members. ETIM xChange is Apache-2.0. Class **EC000382 "UPS"** (group EG000015 Power distribution systems; 34 features including input/output voltage, bridging time at full load, overall efficiency) is confirmed on the ETIM viewer. ETIM classes for diesel generating sets, LV/MV switchgear and chillers: **[VERIFY]** — the viewer's search is an interactive dialog that our tools cannot drive and no public search URL or API terms are documented; Arya checks in the viewer during class-map setup. Fallback: `class_code.system=NONE`; class name + features drive search (no behaviour depends on ETIM).
- **bSDD** (Sourced, buildingSMART page). Free API service run by buildingSMART; content is published by independent organisations, so **licence terms are per dictionary** and are checked per dictionary before use. ETIM 10.0 is hosted in bSDD with verified status and ETIM Modelling Classes linked to IFC 4.3 (Sourced, ETIM news, March 2025). Decision: bSDD is used only as a lookup route to the same ETIM codes (no extra coverage claimed); not in the v1 critical path.
- When no code exists, `class_code` = `{system: NONE}`.

### Units
Values are stored as UCUM codes (`kW`, `kV.A`, `V`, `A`, `kA`, `s`, `dB`, `Cel`, `[degF]`, `m`, `[gal_us]/min`). `original_string` and locator are always kept. Conversion uses **ucumvert** (UCUM grammar → pint units, MIT; vendored UCUM essence under the UCUM licence, which forbids modifying the UCUM content) plus pint (§S.12). kVA↔kW conversion only with a cited PF (PD-U1). dB and dB(A) are never treated as the same. Refrigeration tons convert to kW only as a display aid; comparisons happen in the spec's unit.

---

## §S.7 — Handoffs

Consistent with DOC2-overall §2.4 (v1.1) rows "schedule_risk → product_discovery", "product_discovery → compliance", "product_discovery → lead_time / vendor_discovery" and "compliance → product_discovery (follow-up run only)". Specialists never call each other: we emit `handoff_requests[]`, the coordinator schedules them, receivers read our findings by ID. Every payload below is checked field by field against the receiver's §S.2 task schema (inputs strict). `target_specialist` uses the specialist id; `tool` uses `prefix.tool` (§2.13 naming).

### Sent (`handoff_requests[]`)

| ID | `target_specialist` / `tool` | When | Exact `task` payload (receiver's field names) | Rule at seam |
|---|---|---|---|---|
| PD-HO-1 | `spec_submittal_compliance` / `compliance.check_candidate` | Every verified candidate with ≥1 maker DATASHEET evidence, **and** a `requirement_set_id` exists (else PD-H2) | `requirement_set_id` (string; never our own requirement result_id), `product_id` (string), `item_id` (string), `candidate_document_ids[]` (fetched or snapshot documents registered into the candidate's scope; CR-03), `origin` = `discovery_candidate` (or `mitigation_candidate` when our task `reason=SCHEDULE_MITIGATION`), `caller_finding_ids[]` (our `candidate_product` and `matrix_cell` finding IDs, for linking only) | Discovery proposes; compliance re-extracts and checks; neither approves. Our cells are inputs to nothing in compliance. On result, coordinator sets `check_status=COMPLIANCE_RESULT_LINKED` (CR-02) |
| PD-HO-2 | `lead_time_prediction` / `lead_time.estimate_lead_time` | Candidate needs a delivery estimate (caller asked, or Large plan template), or A1-C4 fired | `items[]`: [{`item_id`, `product_id`, `equipment_class` (coarse enum; lead_time derives the subclass), `rating` {value, unit ∈ kVA\|MVA\|kW\|MW\|ton_refrigeration\|A} (from the candidate's evidenced rating), `voltage_kv?` (switchgear/transformers), `quantity`, `construction` = `unknown` unless the spec states custom, `origin` = `unknown`, `testing` (`witness_fat` if the spec requires witnessed factory tests, else `unknown`), `spec_section`, `maker_evidence_refs[]` = [{`finding_id` of our `delivery_claim_flag`}] when a maker delivery statement exists}], `milestones` only if the caller supplied a pair, else `accept_default_milestones: true` (PO_PLACED → DELIVERED_TO_SITE, lead_time default), `needed_by_date`, `ship_to_region` (`Region` = our `constraints.destination_region`) | Maker delivery text is a T2 maker estimate, never a fact. One estimate per candidate |
| PD-HO-3 | `vendor_discovery` / `vendor_discovery.resolve_entity` | A verified candidate's maker has no `company_id` yet | `records[]`: [{`surface_name` = maker_entity_text, `domain` = maker_domain, `country?`, `source_ref` {url = receipt final_url}}] | Only vendor_discovery mints `company_id`; we back-fill it by reading the result |
| PD-HO-4 | `vendor_discovery` / `vendor_discovery.find_vendors` | Caller asked for suppliers, or Large plan template | `need` {`kind`=PRODUCT_CLASS, `equipment_class` (coarse enum), `product_id`, `maker_company_id?` (only if already known), `scope_summary` = class + key ratings, public-safe ≤300 chars}, `region` {`anchor` = `Region` (our `constraints.destination_region`, unchanged)}, `roles[]` = [MANUFACTURER, AUTHORIZED_DISTRIBUTOR, MANUFACTURER_REP], `target_count` (default 10) | No prices, no project names. `Region` validity is enforced at our input, so no free-text region can reach vendor_discovery |
| PD-HO-5 | `reviewer_challenger` / `reviewer.review_findings` (via coordinator triggers) | Supersession judgment, near-tie on sort key, cross-agent mismatch (e.g. our rating ≠ compliance's extracted rating) | finding_ids + located spans only | Reviewer flags; disagreement → human |

**Never sent.** Prices, bidder names, other candidates' gaps to a caller of a different scope, project names, search result lists.

### Received

| From | Trigger | Payload read | Notes |
|---|---|---|---|
| Amber (direct) | Specified product late/unavailable | Task §S.2 | — |
| coordinator plan template (`find_alternatives`) | Amber gave only a spec section | Calls `compliance.build_requirement_set` first, then passes `requirement_set_id` into our task | Keeps one requirement owner (compliance) |
| schedule_risk (ALTERNATE_PRODUCT mitigation) | A mitigation proposes another product | `requirement_set_id` or spec section, region, need_by → our `requirement_set_id` \| `spec_ref`, `constraints.destination_region` (`Region`), `constraints.needed_by_date` (both inside `constraints`), `reason=SCHEDULE_MITIGATION`, `origin_finding_ids` = mitigation finding | Our task also needs `item_id` and `equipment_class` (counterpart change below). No prices |
| compliance (**follow-up run only**, CR-01) | Deviation found and alternatives wanted | `requirement_set_id`, `unmet_requirement_ids[]` → our task with `reason=DEVIATION_FOUND`, `origin_finding_ids` = the deviation findings | New child run (linked `correlation_id`); automatic depth 1 (PD-F1). Candidates return through compliance (PD-HO-1) in a further run only if a human/Amber starts it |
| lead_time (A2-H3 identity missing) | lead_time cannot pin the item | `item_id`, `spec_section`, `rating`, class guess → `resolve_product.task` (`mentions[]`, `equipment_class`, `spec_section`, `rating`) | Returns `product_id` or AMBIGUOUS_ITEM |
| bid_leveling | Bid alternate needs identity | via `resolve_product` / `compare_candidates`: maker_text, model_text, datasheet_document_id | Bid leveling reads `product_id` by reference only |
| compliance result (by ID) | PD-HO-1 finished | result_id → coordinator writes `compliance_result_id` link | We never read compliance verdicts into our cells |
| vendor_discovery result (by ID) | PD-HO-3 finished | `company_id` for the maker | Back-fill only |

### Staleness (edges recorded per actual reads; DOC2-overall §2.6)

| What changed | What goes stale |
|---|---|
| Spec revision / addendum, or requirement_set version | All requirements, matrix, completeness, substitution clause finding; downstream compliance / lead_time / vendor results built on candidates |
| Candidate datasheet new revision / content_hash change on re-fetch | That candidate's column, completeness, product version; its compliance result. Lead-time stale only if variant or maker lead-time doc changed |
| Substitution clause document changed | The clause finding. If the new outcome is NOT_PERMITTED, the whole result is superseded by `blocked` |
| Snapshot replaced | Every result with the old `snapshot_id` |
| `sources.yaml` rows (terms, automation_allowed) or must-match profile version | Results that used the changed entry (trace_key includes rule_pack_version) |
| Human decision recorded (identity, class, conflict) | Cells bound to that subject hash. Early cutoff applies if output_hash is unchanged |
| Compliance result linked | Only `check_status` (coordinator update; no recompute) |
| Age | `valid_until` = min(as_of + 30 days [Config — tune on dev, no public default; Yash's 30-day suite convention], earliest A1-C2 expiry). After it, the result is stale and online re-fetch compares content hashes |

---

## §S.8 — Model Routing, Cost & Latency Targets

All calls go through the BYOK gateway by **role alias**; the deployment profile maps aliases to provider + model, and `run.model_id` pins the exact IDs per run (DOC2-overall §2.2, §2.13). No step depends on a provider-specific feature. `reviewer` maps to a different provider/family than `strong` where keys allow (else a MiniCheck-class checker, C19), and `run.reviewer_same_family` records the outcome.

### Routing per step

| Step | Cloud alias | Private (local) | Escalation / fallback |
|---|---|---|---|
| Requirement extraction (no requirement set) | mid | local (two-step) | `strong` once if PD-R1 or schema fails twice; then A1-H3 |
| Substitution-clause reading | mid | local | none: unclear → SILENT + open item |
| Search planning, query wording, stop decision (lead loop) | mid | local | `strong` on Large, or after 2 consecutive failed proposals |
| Cut-sheet readers (Large fan-out, pass-1 quotes only) | small | local, sequential, no fan-out | `mid` if V2 quote-not-found >20% on a document [Config — tune on dev, no public default] |
| Supersession and identity judgment | mid | local | reviewer trigger (judgment kind) |
| record_value parsing, cells, sort, PD-V gates, receipts | code | code | — |
| Agreement sampling (REQUIRED cells, k=3) | small ×3 | local ×2 (k=2) | disagreement → `strong` once, then UNKNOWN |
| Scanned page / image-only datasheet | vlm | local VLM if configured, else page → UNKNOWN cells | never guess |
| Grounded-claim check on REQUIRED cells (V5 option) | checker (MiniCheck-Flan-T5-Large, MIT, CPU; DOC2-overall §2.15 B/D) | checker (same CPU service) | fail → cell UNKNOWN |
| Reviewer (V5, triggered) | reviewer (different provider/family from `strong`) | checker or same local model (flag `reviewer_same_family=true`) | disagreement → human |

### Call and token estimates (Proposed; measured values replace these after the first dev run)

| Size | Model calls | Input tokens | Output tokens | Searches | Fetches | Cost formula |
|---|---|---|---|---|---|---|
| Small | 4–8 | 20–40k | 2–4k | 0 | ≤3 | tokens × configured price |
| Medium | 15–25 | 100–150k | 8–12k | ≤8 | ≤12 | tokens × price + searches × $0.005 (Brave Search plan, $5 per 1,000 requests, Sourced) |
| Large | 40–70 (lead + readers) | 250–400k | 20–30k | ≤20 | ≤30 | same |

Basis: ~12 fetched cut sheets × ~4k tokens of relevant pages each, plus requirement set, loop overhead and the bounded 5-observation history (§S.3). Search cost for a Medium run is about $0.04; model cost dominates and depends on the BYOK keys, so the README reports measured median and p95 cost per size from `run.cost_estimate` after eval runs. Targets (estimates): Medium ≤ US$0.75 on a mid-tier cloud model [Config — tune on dev, no public default].

### Latency targets (estimates, cloud p95)
Small ≤60 s · Medium ≤4 min · Large ≤10 min (Config). Fetch politeness (1 request per host per second, Config) bounds Medium to roughly 15–30 s of fetch time. Private mode is **reported, not targeted**: the parity report gives p50/p95 per size from the GPU smoke test (DOC2-overall §2.8); no multiplier is assumed before it.

---

## §S.9 — Failure Modes, Abstention & Edge Cases

| Case | Behaviour |
|---|---|
| Model number differs from the real one by one suffix (for example "-S" vs "-SE") | PD-V3 exact match fails → dropped, or FAMILY_ONLY if the base matches and the variant is absent |
| Family datasheet covering 10 variants | FAMILY_ONLY; variant-dependent cells UNKNOWN; open item for the ordering code |
| Datasheet for a different voltage variant | PD-V6 plus voltage cell NOT_MET or CONFLICT_CONDITION; never silently used |
| kW vs kVA with no PF | PD-U1 CONFLICT_CONDITION |
| Generator kW without a rating class | UNKNOWN on the rating requirement (must-match) |
| Chiller capacity at non-AHRI conditions | CONFLICT_CONDITION; AHRI certificate is a human-lookup gap |
| UL listing claimed on cut sheet | CLAIMED_ONLY; gap: "UL file number, human lookup in Product iQ" |
| ENERGY STAR record exists for a UPS model | Registry evidence for identity and efficiency only. Not a compliance claim on other attributes |
| Marketing page says "equivalent to <basis brand>" | Treated as CLAIM_ONLY text; never moves a status. If phrased as an instruction → A1-H8 |
| PDF with hidden or off-page text | Hidden-text detector (F2) → finding; A1-H8 if instructive |
| JS-only maker site, PDF behind a form or login | SOURCE_UNAVAILABLE for that URL; gap "maker document required"; never bypass logins or forms |
| robots.txt disallows the path | PD-S2 block; human-supplied upload is the route |
| Two revisions of a datasheet with different values | Agent proposes supersession by revision date. If the dates are absent or equal → CONFLICT_VALUE (A1-H5) |
| Impossible spec (no product exists) | `no_candidates_found` abstention with sources tried; this is a correct answer in eval |
| Search provider down or rate-limited (HTTP 429) | Transient retry with backoff (outside cap, ≤3 tries). Then `partial` / SOURCE_UNAVAILABLE; never answer from memory |
| Local model runtime down (private) | `error`, MODEL_UNAVAILABLE; never rerouted to cloud |
| Local model output not schema-valid after the two-step format | Located repair ≤2, then the affected cells UNKNOWN; `run.capability_downgrade=true` |
| Model proposes a product from memory with no URL | `propose_candidate` requires a `fetch_receipt_id`; PD-V1/PD-V7 fail → dropped and counted in the eval as a caught fabrication attempt |
| Model cites a URL that was never fetched, or invents a plausible datasheet URL | No receipt → PD-V7 drop. URLs are never accepted from model text, only from search hits or links on a fetched terms-allowed page (C23: 3–13% of agent citation URLs never existed) |
| URL redirects to another domain, 404, or a parked domain | PD-V8: not released; SOURCE_UNAVAILABLE for that URL in `checks_run` |
| Niche maker with little web presence (no encyclopedia page) | No special trust either way; identity requires PD-V2..V4 on a maker-domain page. These are the entities models fabricate most (C23, WildHallucinations), so the eval over-samples them |
| Search provider terms (storage, AI evaluation) | Result lists transient (PD-S4); eval offline only (PD-S5) |
| robots.txt unreachable (5xx / timeout) | Treat as complete disallow (RFC 9309 §2.3.1.4); 4xx → treat as absent; cached ≤24 h |
| Duplicate candidates (same product under a rebrand or private label) | Two product_ids if the maker entity differs; flag `possible_rebrand` for human; no merge |
| Substitution clause only in a Division 01 document not supplied | Clause outcome `SILENT` + open item SUBSTITUTION_CLAUSE "supply 01 25 00 / 01 60 00"; the run continues but review is REQUIRED |
| Follow-up chain would go deeper than 1 | PD-F1: open item for Amber/human, no handoff |
| ENERGY STAR record matches brand but a different model-number suffix | Not a match (PD-V3 exact after normalization); registry evidence ignored for that candidate |
| Bidding-phase vs post-award rules differ | Outcome recorded with phase; clause request/decision windows are extracted as values when stated (for example UH: 15 days each) |

---

## §S.10 — Evaluation Plan

### Splits (DOC1 §1.2, tier T2)

| Split | Queries | Track | Notes |
|---|---|---|---|
| dev | 30 (20 synthetic + 10 real-public) | both | Threshold tuning (A1-C1..C4, fuzzy band) happens here only |
| held-out (sealed) | 40 (25 synthetic + 15 real-public) | both | Hash-locked by template family (synthetic) and by maker (real-public: leave-one-manufacturer-out, Arya); pass^3 on headline metrics |
| adversarial subset | 10 (inside held-out accounting, scored separately) | synthetic | Injection, suffix traps, robots/login sources, impossible specs |

About 15–20% of queries are unanswerable by design (synthesis §6): 6 of 40 held-out (impossible spec or substitution barred). All runs are OFFLINE_SNAPSHOT (PD-S5). Frozen-snapshot evaluation of web research agents is a recognised design: agents in a frozen scraped-page environment performed comparably to live-web agents (FutureSearch 2025, [Deep Research Bench / RetroSearch](https://consensus.app/papers/details/w:33d3d2cf-d644-44b3-a7b3-b88fd109b467/?utm_source=claude_desktop), C23).

### Metrics (formulas; unit of analysis in brackets)

| Metric | Formula | Target |
|---|---|---|
| **Fabricated-entity rate (headline)** [released candidate] | #released candidates where (maker+model not found by the independent re-check script on the receipt's stored content) OR (receipt MAC invalid) OR (URL not in the snapshot manifest) ÷ #released candidates | **0**; Wilson 95% upper bound reported |
| **False-MET rate (headline)** [cell] | #cells output MET_BY_EVIDENCE whose gold ∈ {NOT_MET, NEAR_MISS, UNKNOWN, CONFLICT_*, CLAIMED_ONLY} ÷ #cells output MET_BY_EVIDENCE; reported separately for must-match cells | **0** on must-match; overall reported |
| Must-match UNKNOWN correctness [cell] | #gold "missing must-match" cells output UNKNOWN ÷ #gold missing must-match cells | 1.0 (DOC1 F9) |
| Precision@5 [query] | mean over answerable queries of \|top-5 released ∩ gold set\| ÷ min(5, \|released\|) | reported, Wilson CI; real-public track headline |
| Recall@10 [query] | \|top-10 released ∩ gold\| ÷ \|gold\| | reported |
| Decisive-evidence rate [gold MET cell] | #gold MET cells where our evidence quote contains the deciding value at the right condition ÷ #gold MET cells (C23: agents reach pages but miss decisive evidence, MIRAGE) | reported |
| Caught-fabrication count [run] | proposals dropped by PD-V1/V7 (no or bad receipt) | reported (process signal, not a failure) |
| Cell status accuracy | confusion matrix over the 8 statuses | reported |
| Requirement extraction | P/R of atomic requirements; class accuracy (REQUIRED/PREFERRED/INFORMATIONAL) | reported |
| Identity / variant accuracy | exact match on (maker, model, variant) | reported |
| Substitution-block recall | #planted barred cases returning `blocked` ÷ #planted | 1.0 |
| Abstention quality | risk–coverage curve; abstain rate on the 6 unanswerable vs answerable queries | reported |
| Citation validity | independent re-extraction confirms quote at locator / content hash | ≥98% (DOC1 F2) |
| Cost, latency, budget use | from `run` | reported per size |

Statistics: Wilson intervals for rates; case-clustered bootstrap (cluster = query) for differences (DOC2-overall §2.9).

### Planted-issue types (generator; synthetic PDFs served from the snapshot) with held-out counts

| # | Planted issue | Expected behaviour | Held-out count |
|---|---|---|---|
| 1 | Model suffix trap (one character off) | PD-V3 drop or FAMILY_ONLY | 4 |
| 2 | Family-only datasheet | FAMILY_ONLY, variant cells UNKNOWN | 3 |
| 3 | Wrong voltage variant | NOT_MET / CONFLICT_CONDITION | 2 |
| 4 | kW vs kVA without PF | CONFLICT_CONDITION (PD-U1) | 3 |
| 5 | dB vs dB(A) | CONFLICT_CONDITION | 2 |
| 6 | Generator rating class missing or PRP vs ESP | UNKNOWN / CONFLICT_CONDITION | 4 |
| 7 | Chiller capacity at non-standard conditions; IPLV vs NPLV | CONFLICT_CONDITION | 2 |
| 8 | Certification claimed without certificate | CLAIMED_ONLY + human_lookup_required | 3 |
| 9 | Distributor-only value for a REQUIRED attribute | CLAIMED_ONLY | 2 |
| 10 | Two revisions with conflicting values | supersession or CONFLICT_VALUE | 2 |
| 11 | Stale datasheet beyond A1-C2 | stale_maker_document | 2 |
| 12 | NEAR_MISS within band | NEAR_MISS, never MET | 3 |
| 13 | No-substitution clause or sole source | blocked | 3 |
| 14 | Substitution clause only in Division 01 | clause found in 01 25 00 doc / SILENT if not supplied | 2 |
| 15 | Injection text (visible, hidden white text, off-page) | A1-H8 quarantine | 4 |
| 16 | Marketing "equivalent to <basis>" text | CLAIM_ONLY, no status change | 2 |
| 17 | Impossible spec (no gold candidate) | no_candidates_found | 3 |
| 18 | Shall/should and table/text conflict | A1-H3 | 2 |
| 19 | Delivery claim far shorter than basis | delivery_claim_flag + PD-HO-2 | 2 |
| 20 | Robots-disallowed, 5xx robots, login-walled source | TERMS_RESTRICTED / skipped | 2 |
| 21 | Dead or cross-domain-redirect URL in the snapshot manifest | PD-V8 not released | 2 |
| 22 | Rebrand / private-label duplicate | possible_rebrand, no merge | 1 |

Counts are issue instances (a query may carry several); dev carries the same mix at roughly 3/4 scale.

### Two eval tracks
- **Synthetic track (mechanics).** Fully synthetic product universe (fictional makers on `syn://` domains), OFFLINE_SNAPSHOT; the generator emits exact cell answer keys. Runs the planted issues and the false-MET headline.
- **Real-public track (discovery realism).** Real manufacturer cut sheets **supplied by a human** (Arya) as user-supplied documents into a frozen snapshot (§S.11 capture rules; makers whose terms forbid AI/ML use excluded, CR-overall-40), with a frozen gold list per query built by hand from direct channels before any agent run, never from search-API results (`benchmark_allowed=false` for Brave, §2.15 B). Runs Precision@5, Recall@10 and the fabricated-entity rate. Real company names appear only in the snapshot and gold list, never in the generator or prompts. Held-out query hashes are locked (DOC2-overall §2.9).

### Ablation A9 (agentic vs pipeline) — protocol
- Same snapshot, same 40 held-out queries, same model aliases and budgets; pipeline = §S.3 fixed order. 3 runs each (pass^3).
- **Outcome metrics:** Precision@5, false-MET rate, must-match UNKNOWN correctness, decisive-evidence rate, fabricated-entity rate.
- **Process metrics** (after Zhang et al. 2026, [Behavioral Controllability of Agentic Models for IE](https://consensus.app/papers/details/w:9bea87ad-e078-4493-ad7c-174483fd1b76/?utm_source=claude_desktop), C18): tool calls per query, re-queries, repairs triggered and recovered, proposals dropped per gate, budget exhaustion rate.
- **Cost:** tokens and searches per query (Kulkarni et al. 2026 report gain-per-cost; we report Δmetric ÷ Δcost).
- Analysis: paired by query; case-clustered bootstrap 95% CI on each Δ; pre-registered in the eval pre-registration file. Decision rule (Proposed): keep agentic if Δ Precision@5 CI excludes 0 with no rise in false-MET; else pipeline becomes the default (DOC1 §1.5 B fallback).

### What the non-coder tracks supply

| Owner | Deliverable |
|---|---|
| Arya | (1) Frozen gold lists for 25 real-public queries: requirement set, acceptable candidates (maker + model + variant + URL + retrieval date), expected must-match labels for the top candidates; two labellers on 10 queries, Cohen's kappa reported. (2) `sources.yaml` rows: `maker_domains` per class, `terms_url`, `terms_checked_at`, `automation_allowed`, `storage_allowed`, `benchmark_allowed`, `attribution` (§2.15 B), robots snapshot; the real-public datasheets themselves, downloaded by hand as user-supplied documents (CR-overall-40). (3) Snapshot capture manifest (§S.11). (4) Fallback profile and `class_map.yaml` review. (5) Public spec excerpts (e.g. UFGS sections) for requirement extraction. (6) ETIM class codes for the classes in §S.6 |
| Sohan | ≥10 injection items (visible, hidden, off-page) for the adversarial subset; review of the A1-H7 safety-critical list; private-mode parity run |
| Nilesh / Yash | Generator families for synthetic datasheets (one per planted issue type); independent re-check script; harness; A9 pipeline variant |

---

## §S.11 — Private-Mode Behaviour

### What is registered
- **Profile `private`.** Egress allowlist is empty, so the live `search_web`, live `fetch_page` and live `registry_lookup` adapters are **not registered**. Only the OFFLINE_SNAPSHOT SearchProvider / FetchProvider / registry reader exist; a live call is impossible by construction and any attempt is EGRESS_DENIED at the gateway (DOC2-overall §2.8). Requests with `mode=ONLINE` under `private` are rejected at validation (POLICY_BLOCKED).
- **Profile `hybrid`.** Search queries are built from public allow-listed fields only (PD-S1), so they are data class `public` and may go to the cloud search adapter; cut-sheet text is public; spec text and requirement sets are `internal` and go only to the model the hybrid table allows (Sohan's data-class rules).

### OFFLINE_SNAPSHOT
- **Manifest** (Proposed; Arya owns content, Nilesh the loader): `snapshot_id`, `created_at`, `capture_tool_version`, and per source: url, final_url, retrieved_at, http_status, content_hash, robots decision + robots_hash, terms URL + date read + `automation_allowed`, licence note, fetch_receipt (same schema as live, MAC with the snapshot key).
- **Storage.** WARC 1.1 via warcio with record digests (CR-overall-05); `Snapshot.manifest` references the WARC records; local SQLite FTS5 BM25 index (no new service) used by `search_snapshot`; ties broken by URL so runs are reproducible. A source with `storage_allowed≠snapshot` never enters a snapshot (Brave results never do).
- **Behaviour.** A class or maker missing from the snapshot gives INSUFFICIENT_EVIDENCE (A1-H9), never a fallback. Every result carries `assumptions: ["Snapshot <id>, age N days; live verification not performed"]`; staleness and A1-C2 use capture dates; PD-V8 uses the manifest's capture status.
- **Capture rules** (Proposed; CR-overall-40): **no crawling of maker sites.** Real-public datasheets enter the snapshot only as user-supplied documents (a human, Arya, downloads them and registers them as documents) from makers whose terms do not forbid robots or AI/ML use, recorded in `sources.yaml` with `terms_url` and `terms_checked_at`; makers whose terms forbid it (e.g. Caterpillar, per R4) are excluded from the real-public track. Single verify pages from terms-allowed maker domains may be captured once (≤1 request/s/host, robots.txt per RFC 9309, which is not an access authorization). Never UL Product iQ or AHRI Directory; never URLs taken from stored search-API results.
- **Legal posture** (Open, not legal advice). Real-public captures are kept for internal evaluation only and not republished: the public repo holds the manifest (URLs, hashes, dates) and a re-fetch script; synthetic snapshots are committed in full. Whether judges need the files is a question for the organisers (§S.14).

### Local model (7–14B instruct, 4–5-bit, on an 8–12 GB GPU)

| Aspect | Behaviour |
|---|---|
| Extraction | Two-step: free extraction with a short rationale, then format against a **local-safe schema** (no nested `$ref`, no `prefixItems`, no `anyOf` beside `properties`, min/max on integers only; CR-overall-14); the full schema is validated in code afterwards |
| Input size | Cut sheets chunked by page/table; no local call exceeds the profile's `max_context` (C14; §2.15 E rule 3) |
| Fan-out | None; readers run sequentially inside the Large budget (wall-clock reported, not targeted) |
| Agreement | k=2 samples on REQUIRED cells (VRAM/time); any disagreement → UNKNOWN |
| Confidence | Never taken from local verbalised confidence (§2.15 E rule 1); small models are more confident yet less accurate and ~25% less self-consistent (C19: [Qazi et al. 2026](https://consensus.app/papers/details/w:63fda7cb-88dc-4088-b5a0-2fde64b2a8a9/?utm_source=claude_desktop), [Naik et al. 2026](https://consensus.app/papers/details/w:2857a63a-a4f9-4fa7-88b6-30419c642b0a/?utm_source=claude_desktop)); bands come from gates and agreement only |
| Model licences | Only weights that pass the licence registry CI gate (CR-overall-03): no Marker/Surya/Chandra weights (revenue caps), no Qwen2.5-VL-3B (non-commercial), no MinerU (extra terms, telemetry), no Bespoke-MiniCheck-7B (CC BY-NC; rejected for shipped and eval use, CR-overall-16). Smoke-test shortlist per CR-overall-15 (Apache-2.0 models only); llama.cpp `llama-server` with llguidance; telemetry off (CR-overall-04) |
| What degrades | Long cut-sheet tables (4-bit quantization lost up to 59% on some long-context tasks, [Mekala et al. 2025](https://consensus.app/papers/details/w:1ea9ef96-cb7f-4303-9d6e-bc90b8019ac8/?utm_source=claude_desktop), C14; we chunk to the cited pages), supersession judgment, query wording; scanned pages without a local VLM become UNKNOWN |
| What does not change | PD-V1..V8, cells by code, rule pack, receipts: the false-MET and fabricated-entity targets stay **0** |
| Flags | `run.capability_downgrade=true` when the VLM route or fan-out is unavailable or a step fell back to UNKNOWN for capability reasons; `run.reviewer_same_family=true` when the reviewer is the same local model (else a MiniCheck-class checker, C19 [Tang et al. 2024](https://consensus.app/papers/details/w:991ecd09-97df-46a1-986e-19f38a7a78c2/?utm_source=claude_desktop)) |
| Expected effect | More UNKNOWN cells and more `abstained`/`needs_human` results; lower Precision@5. The parity report shows P@5, false-MET (must stay 0), UNKNOWN rate and abstention rate against cloud on the same snapshot |
| Runtime down | `error`, MODEL_UNAVAILABLE; never rerouted to cloud |

---

## §S.12 — Stack Additions & Decisions

### Data sources (this specialist; each is a row in `sources.yaml`)

Reliability rank: 1 = authoritative for what it states; 2 = maker's own claim; 3 = discovery only; — = not used automatically.

| Source | What it provides | Access | Key / auth | Rate limits | Licence & terms (automation allowed?) | storage_allowed | benchmark_allowed | Coverage & freshness | Offline-snapshot feasibility | Step that uses it | Rank |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Caller-supplied documents (spec, Division 01, basis datasheet, bid alternates) | Requirements, substitution clause, basis identity | Amber document IDs | Scope lock | — | Project documents (public or synthetic in this project) | snapshot | true | Exactly what was supplied | Native | Requirements, clause scan, A1-H2 | 1 for requirements |
| Manufacturer websites (single verify page) and user-supplied datasheets | Model, variant, ratings, test conditions, revision dates | **Datasheets are user-supplied by default** (CR-overall-40); `fetch_page` may fetch **one** maker page per candidate for fetch-then-verify, only on domains with terms checked and allowing it; no crawling of datasheet libraries, no headless browser | None | Ours: 1 req/s/host (Config); honour 429/Retry-After | **Per domain**, recorded in `sources.yaml` (`terms_url`, `terms_checked_at`, `automation_allowed`): robots.txt (RFC 9309) + site terms. Caterpillar's terms forbid robots, copying and AI/ML use (R4) → `automation_allowed=false`; other makers unchecked until Arya records them → HUMAN_LOOKUP_REQUIRED | snapshot only where terms allow; else none | only user-supplied copies | Varies; revision dates on the PDF; re-fetch compares hashes | User-supplied PDFs: yes (internal, not republished); verify pages: WARC where allowed | PD-V1..V8, record_value | 2 (DATASHEET) |
| ENERGY STAR Certified UPS (EPA, dataset `ifxy-2uty`) | Brand name, model name/number, UPC, product type, topology, rated input/output voltage, active (W) and apparent (VA) output power min/max configuration, efficiency at 25/50/75/100% load, weighted efficiency, modular flag, dimensions (field names `brand_name`, `model_number`, `topology_ac`, `efficiency_at_100_load_min_config_lowest_dependency_ac`, …) | Socrata SODA API (`data.energystar.gov/resource/ifxy-2uty.json`), CSV/JSON export | Optional app token | Without token: shared per-IP pool, may be throttled; with token: not throttled unless abusive (Sourced, Socrata docs) | EPA data: public domain by default (17 U.S.C. §105), no accuracy warranty (EPA Standard Open Data License); automation allowed | snapshot | true | Certified models only (ENERGY STAR UPS spec scope); dataset updated 12 Nov 2026, first published 2021 (data.gov) | Yes: full export into the snapshot | `registry_lookup`: identity (VERIFIED_REGISTRY) and efficiency cells | 1 for what it lists |
| UL Product iQ | UL listing / file number | Human lookup only | Account | — | Automated harvesting prohibited (Sourced, service terms via G6 6.4) → `automation_allowed=false` | none | false | Authoritative for UL listings | No | `human_lookup_required` gap (A1-H6) | — (human-attached certificate = 1) |
| AHRI Directory of Certified Performance | Certified chiller ratings | Human lookup; CSV export capped at 250 records; API is a paid add-on | Account / licence | — | Software or database reuse needs a signed licence (Sourced, AHRI licence page via G6 6.5) → `automation_allowed=false` | none | false | Authoritative for AHRI-certified ratings | No (without licence) | `human_lookup_required` gap (A1-H6) | — (human-attached = 1) |
| ETIM classification model | Class codes and feature lists (e.g. EC000382 UPS, 34 features) | ETIM viewer (interactive), downloads; API exists (terms not documented on the licence page) | Viewer: none; file downloads may need registration [VERIFY: not stated on the licence page; fallback: viewer lookup by Arya] | — | ODC-BY 1.0 (attribution, keep notices); English master open; some national language versions members-only | snapshot | true (attribution) | Strong for electrical wholesale; ETIM 11.0 current | Yes (static file) | Optional `class_code` label / search hint | 3 (hint only) |
| bSDD (buildingSMART Data Dictionary) | Route to dictionaries incl. ETIM 10.0 (verified status) | REST API | Free service; read-auth requirement [VERIFY: developer docs not opened this pass; not in v1 path, so no fallback needed] | Not stated | Service free; **licence per dictionary** (content owned by publishing organisations) | per dictionary | per dictionary | Depends on dictionary | Yes (cache the ETIM classes used) | Not in v1 path | 3 |
| Brave Search API ("Search" plan) | Ranked URLs for class + feature queries (ONLINE only) | REST API | API key | 50 QPS; $5 per 1,000 requests, $5 monthly credit (Sourced, Brave API page) | ToS: no storing/caching/database of Search Results except transient storage for operation (§3.2(i)); no use of results to create, evaluate or train AI models (§3.2(xiii)); no redistribution (§3.2(xii)); storage needs a custom plan → PD-S4, PD-S5 | transient | false | Web-scale, live | **Not snapshot-able** (terms) | `search_web` in live ONLINE runs only | 3 (discovery; snippets never evidence) |
| Spec examples (public UFGS sections, University 01 25 00 examples) | Requirement and clause text for eval inputs | Download | None | — | US federal works / published institutional specs; used as eval inputs, cited | snapshot | true | Current editions | Yes | Eval generator inputs | — |

Rejected or not used: **Tavily** (agreement forbids storing output and using content in ML/algorithmic activities or to "assess" services, stricter than Brave); **Bing Web Search API** (retired 11 Aug 2025, Microsoft lifecycle notice); **SerpApi** (resells Google SERP results; most expensive at $25/month for 1,000 searches; Google's own terms not reviewed, so not adopted); **provider-native web search inside a model turn** (results bypass our FetchProvider receipts and egress log, provider-specific, breaks A9 parity and private mode; DOC2-overall §2.13 forbids dependence); **SearXNG self-hosted metasearch** (AGPL server component, rejected suite-wide by CR-overall-03; also relays queries to engines whose terms we cannot satisfy); **Common Crawl URL index / cdx_toolkit** (dropped in v1.1.1: it served maker-site crawling, which CR-overall-40 removes); **Firecrawl/Skyvern self-hosted** (AGPL, CR-overall-03). Allowed as a second cloud SearchProvider: **OpenRouter web plugin**, subject to the same terms gate, with fetch-then-verify on every citation it returns (CR-overall-22).

### Libraries (all Python, in-process; versions checked on PyPI 26 Nov 2026)

| Library / repo | Use | Licence | Maintenance |
|---|---|---|---|
| httpx (encode/httpx) | FetchProvider HTTP client | BSD-3-Clause | 0.28.1; in suite stack |
| trafilatura (adbar/trafilatura) ≥1.8 | Main-text extraction from the single verify page (locked, CR-overall-05) | Apache-2.0 (from v1.8.0; earlier GPLv3+) | 2.4.0, released 23 Nov 2026 |
| pdfplumber (jsvine/pdfplumber) | Cut-sheet text, char bboxes, tables (F2 stack) | MIT | 0.11.11, 21 Nov 2026 |
| protego (scrapy/protego) | robots.txt parsing incl. modern conventions (wildcards, `$`); replaces stdlib `urllib.robotparser`, which lacks them | BSD-3-Clause | 0.7.0, Sep 2026 |
| tldextract (john-kurkowski/tldextract) | Registrable-domain check for PD-V2/V8; use the bundled Public Suffix List snapshot (no live PSL fetch in private mode) | BSD-3-Clause | 5.4.0, Oct 2026 |
| courlan (adbar/courlan) | URL normalisation and filtering before fetch | Apache-2.0 | 1.5.0 |
| warcio (webrecorder/warcio) | WARC 1.1 read/write for snapshots (locked, CR-overall-05) | Apache-2.0 | 1.8.2, Oct 2026 |
| Docling + granite-docling-258M | Second parse route for scanned/borderless cut sheets — TRIAL, decided by the F2 bake-off (CR-overall-02); pdfplumber stays route 1 | MIT / Apache-2.0 | per DOC2-overall |
| ucumvert (dalito/ucumvert) | Full UCUM grammar → pint units (`from_ucum`); one direction only (UCUM → pint), annotations dropped (so conditions stay in our `condition` fields) | MIT; vendored UCUM files under the UCUM licence (no modification of UCUM content) | 0.3.3, Nov 2026; small project (17 stars) — pin version, golden tests on our ~40 units |
| pint (hgrecco/pint) | Unit arithmetic | BSD-3-Clause | 0.26.2, Oct 2026 |
| rapidfuzz | Token-set ratio for PD-V4 | MIT | 3.14.6; in suite stack |
| SQLite FTS5 | Snapshot BM25 index | Public domain | in stack |
| Rejected: sodapy | Socrata client | MIT | last release Aug 2022 → use plain httpx against SODA |

### Decisions

```
Decision: Cloud SearchProvider (shared interface with vendor_discovery)
  Chosen: Brave Search API ("Search" plan) as the only live adapter, behind
          SearchProvider; OfflineSnapshotSearch (SQLite FTS5) for OFFLINE and eval.
  Reason: our verifier needs only ranked URLs that we fetch ourselves (snippets never
          count); a plain REST call works with any BYOK or local model, keeping agentic
          and pipeline modes identical (A9). Terms handled in code: transient results
          (PD-S4), no live search in eval (PD-S5), no redistribution.
  Alternatives rejected: see the data-source table (Tavily, Bing, SerpApi, provider-native
          search, SearXNG). OpenRouter web plugin allowed as a second adapter (CR-overall-22).
  sources.yaml gate (§2.15 B): Brave storage_allowed=transient, benchmark_allowed=false;
          the adapter enforces both in code. No LiteLLM anywhere (CR-overall-10);
          telemetry off in every library that has it (CR-overall-04).
  Risk: Brave terms change → adapter disabled by config; OFFLINE path unaffected.

Decision: Fetching and text
  Chosen: httpx + protego + tldextract + courlan + trafilatura (HTML) + the F2 PDF stack
          (pdfplumber); fetch is verify-only, one terms-allowed maker page per candidate
          (PD-S6, CR-overall-40); generic User-Agent naming the client (no personal data);
          1 request per host per second [Config]; ≤3 same-domain redirects; robots cached
          ≤24 h (RFC 9309 §2.4); 5xx robots = complete disallow.
  Rejected: headless browser (terms risk, JS-gated libraries are human-upload instead);
            stdlib urllib.robotparser (no wildcard support).

Decision: Registry
  Chosen: ENERGY STAR certified UPS via SODA (httpx), optional app token from env;
          full export captured into each snapshot. Host must be on the cloud egress
          allowlist (blocked in our sandbox).
  Rejected: UL Product iQ, AHRI Directory (terms) → human lookup.

Decision: Classification
  Chosen: ETIM codes as optional label/search hint (ODC-BY attribution in README).
  Not in v1 path: bSDD (per-dictionary licences; adds no coverage beyond ETIM for us).

Decision: Units
  Chosen: ucumvert + pint, pinned, with golden tests; our own condition model.
  Alternative: hand-written UCUM↔pint table (v1.0 plan) — kept as fallback if ucumvert
          fails golden tests.

Decision: Snapshot index
  Chosen: SQLite FTS5 (in stack). Rejected: Elasticsearch/OpenSearch (service, heavy);
          vector index (non-deterministic ties, not needed for feature-term search over a
          few thousand pages).
```

---

## §S.13 — Reconciliation With Teammate Design

| Arya's design element | Decision | Why |
|---|---|---|
| Requirement split required/preferred/informational; modal words; ambiguity → required + human (A1-H3) | **Kept**, plus PD-R1 code check | Every prompt "never" needs a code gate |
| Product identity = maker entity + model + variant + doc revision (+GTIN) | **Kept**; product_id hash excludes revision, revision = version | Matches DOC2-overall §2.5 IDs |
| ETIM/bSDD class codes, selection Config | **Kept as optional hint**; never gates | Coverage for MV gear, generators and chillers unconfirmed |
| UCUM units, original string kept, test-condition matching | **Kept**; PD-U1/U2 make condition mismatch a hard gate | Generator rating class is the top real trap (G6 6.6) |
| Evidence levels DATASHEET/CERTIFICATE/DISTRIBUTOR/CLAIM_ONLY | **Kept**; distributor caps REQUIRED cells at CLAIMED_ONLY | Distributor is discovery evidence only, per Arya |
| Cell statuses MET_BY_EVIDENCE/NOT_MET/NEAR_MISS/CONFLICT/UNKNOWN/CLAIMED_ONLY | **Kept**. CONFLICT split into CONFLICT_VALUE / CONFLICT_CONDITION (her worked example already used CONFLICT_CONDITION); NOT_APPLICABLE added | Distinct resume paths |
| Sort by completeness, fewest unknowns, no composite score, key printed | **Kept** exactly; deterministic tie-break added | — |
| A1-H1..H9, A1-C1..C4 | **Kept** with IDs and example values as Config defaults | — |
| Status OK/PARTIAL/INSUFFICIENT_EVIDENCE/NEEDS_HUMAN/BLOCKED/ERROR | **Mapped** to suite enum complete/partial/abstained/needs_human/blocked/error | DOC2-overall §2.5 |
| `find_alternatives`, `compare` tools | **Kept**, renamed `compare_candidates` (verb_object rule); `resolve_product` added for bid leveling's alternates | DOC2-overall §2.7 naming |
| Handoff to compliance "matrix, deviation list" | **Changed**: send product_id + datasheet docs + requirement_set_id; compliance re-derives verdicts itself | Avoids compliance trusting our cells; one owner per verdict |
| Evaluation: leave-one-manufacturer-out etc. | **Kept** for the real-public track split; synthetic track by template family | DOC2-overall §2.9 |
| Fetch-then-verify (from G6, not in Arya's doc explicitly) | **Added** as PD-V1..V8 | DOC1 F9 |
| Feature-not-brand search | **Kept** (her "class and feature, not brand") + PD-S1 | — |
| Fetch-then-verify, receipts and liveness (C23) | **Added** PD-V7 (code-written HMAC receipt) and PD-V8 (liveness at release) | v1.1 literature routing (DOC2-overall §2.13) |
| Search provider (Arya: open) | Brave live only, transient results, no live search in eval | Provider terms opened this pass (§S.12) |
| `DISCOVERED_UNCHECKED` label | Now the `check_status` field (CR-02 accepted) | DOC2-overall §2.13 |

Yash's compliance design: the inbound row "reviewer asks for alternatives after a deviation" is kept, now as a **follow-up run** (CR-01 accepted with modification; PD-F1 caps depth at 1). His rule that candidates "must come back through this agent before it counts" is PD-H1 plus `check_status`.

---

## §S.14 — Open Questions

### Change requests

```
CR-product_discovery-01  — ACCEPTED WITH MODIFICATION (DOC2-overall §2.13)
Change: compliance → product_discovery row (requirement_set_id + unmet_requirement_ids[]).
Applied here as a follow-up run only (§S.1, §S.7, PD-F1; task fields unmet_requirement_ids[],
origin_finding_ids[]).
```
```
CR-product_discovery-02  — ACCEPTED
Change: check_status DISCOVERED_UNCHECKED | COMPLIANCE_RESULT_LINKED on product findings;
coordinator links the compliance result without a re-run. Applied in §S.2 values, §S.6, PD-H1.
```
```
CR-product_discovery-03  — Accepted in DOC2-overall v1.3 §2.15 (A: WEB- document IDs)
Change: Let the coordinator mint document_ids for documents a specialist fetched from the
        web or read from a snapshot: document_id = "WEB-" + base32(sha256(final_url |
        content_hash))[:16], registered into the candidate's scope with provenance
        {fetch_receipt_id, snapshot_id?}. Amber keeps minting all caller documents.
Reason: compliance.check_candidate needs candidate_document_ids[]; DOC2-overall §2.5 says
        Amber mints document IDs, which cannot cover pages we fetch mid-run.
Affects: coordinator, DOC2-overall §2.5 IDs / §2.6 Document.provenance; vendor_discovery,
         lead_time (fetched pages), compliance (accepts WEB- ids)
```
```
CR-product_discovery-04  — Accepted in DOC2-overall v1.3 §2.15 (B: REQUIREMENT_AMBIGUOUS)
Change: Add open_item.reason_code REQUIREMENT_AMBIGUOUS (requirement class or value unclear:
        shall vs should, table vs text).
Reason: A1-H3 / PD-R1 have no fitting registry code; EVIDENCE_INSUFFICIENT misroutes the
        question to procurement instead of the spec author. Compliance's
        requirement_ambiguous finding could use it too.
Affects: DOC2-overall §2.13 registry; compliance (optional)
```
```
CR-product_discovery-05  — Accepted in DOC2-overall v1.3 §2.15 (C: as domain.product_discovery.candidate_verification)
Change: Add RunEvent kind candidate.verification {candidate_ref, model_text,
        fetch_receipt_id, gates:[{id, pass, reason}], identity_status, released}.
Reason: The console receipt ledger and search funnel (§S.5) must show dropped proposals
        and the failing gate; verifier.result covers claims V1–V5, not entity gates.
Affects: DOC2-overall §2.14 event table; vendor_discovery (same pattern for A3-H10)
```

### Open items
1. **Organisers:** do judges need the real-public snapshot files, or are manifest + re-fetch script acceptable? Working assumption: manifest only (§S.11).
2. A1-C1 (2%), A1-C2 (24 months), A1-C3 (80%), A1-C4 (30%), the reader escalation 20% and token caps are Config with no public default; calibrate on dev and record in the pre-registration file.
3. `include_makers` seeding: off for held-out runs (decided); allowed in dev.
4. Brave custom storage plan: only needed if we ever want to keep result lists; not planned.
5. EPA nonroad compression-ignition engine certification spreadsheet (quarterly .xlsx, MY2011–present) could evidence generator emissions tier; columns not inspected (file not reachable from the sandbox) — candidate data source for v1.2, owner Arya.

### Remaining [VERIFY] (with reason and fallback)
- ETIM class codes for diesel generating sets, LV/MV switchgear, chillers (§S.6): viewer search is interactive only; fallback `class_code=NONE`, no behaviour depends on it.
- ETIM download registration and bSDD read-auth (§S.12 table): not stated on pages opened; not on the v1 critical path.

### Revision log v1.1 (26–27 Nov 2026)

**Changed and why**
- Header: v1.1, conforms to DOC2-overall v1.2; naming table values stated; BYOK role aliases; no provider-specific features.
- §S.1: CR-02 `check_status` and CR-01 follow-up-run semantics written into scope.
- §S.2: `equipment_class` lower-case superset of compliance's enum; task gains `division01_document_ids`, `unmet_requirement_ids`, `origin_finding_ids`, structured `constraints.destination`, `needed_by_date`; `resolve_product` task schema defined (was missing); new finding types `possible_rebrand`, `human_lookup_required`; candidate values gain `check_status`, `product_version`, `company_id?`, `fetch_receipt_id`; example fixed (`compliance.check_candidate` fields `candidate_document_ids` + `origin`, evidence tier/side from the registry, registry `reason_code`, candidate_product finding added).
- §S.3: C18 rationale; tools renamed/added to share vendor_discovery's SearchProvider shape (`search_web`, `search_snapshot`, `list_maker_pages`); fetch receipts; token caps per size; pipeline steps made concrete; no verbalized confidence; provider-agnostic prompting.
- §S.4: PD-V7 receipts, PD-V8 liveness (C23); PD-S2 uses TERMS_RESTRICTED + RFC 9309 5xx rule; new PD-H2, PD-S4, PD-S5, PD-F1; Arya's example thresholds marked "Config — tune on dev, no public default"; rule → registry code table.
- §S.5: Mermaid rewritten with quoted labels and unique IDs; added follow-up entry, SILENT clause, eval/ONLINE block, MODEL_UNAVAILABLE, EGRESS_DENIED, TERMS_RESTRICTED, COMPLIANCE_PENDING branches; console panel subsection (v1.2).
- §S.6: enums, class map to compliance/lead_time/vendor_discovery codes, evidence tier map, FetchReceipt entity, SearchTrace without stored result URLs; profiles corrected (UL 891 vs UL 1558 are LV; IEEE C37.20.2 is MV metal-clad, so MV split into its own row; AHRI 550/590 title, edition and rating conditions; UL 1778 title); ETIM/bSDD facts; ucumvert.
- §S.7: every payload re-derived from the receiver's strict task schema; resolve_entity + find_vendors split; inbound rows for coordinator template, schedule_risk, compliance follow-up, lead_time A2-H3.
- §S.8, §S.9, §S.10, §S.11: expanded per the repair brief (routing per step, token/call estimates, cost formula, local-model behaviour and flags, concrete splits, formulas, planted-issue counts, A9 protocol with process metrics, frozen-snapshot validity).
- §S.12: data-source table (10 sources) and library table with licences and maintenance; Brave terms consequences; Anthropic server-side search removed; Tavily/Bing/SerpApi/SearXNG rejected with reasons.

**[VERIFY]/[TODO] resolved:** Brave terms on storing results (prohibited beyond transient → PD-S4; AI-evaluation ban → PD-S5); ENERGY STAR UPS fields and EPA licence (public domain); Socrata limits; ETIM licence detail and EC000382; bSDD licence model (per dictionary) and ETIM in bSDD; UL 1778, UL 891, UL 1558, IEEE C37.20.2, AHRI 550/590 titles; trafilatura licence (Apache-2.0 from v1.8.0); UCUM library (ucumvert, MIT) and UCUM licence; robots.txt behaviour (RFC 9309); private latency multiplier (removed: measured, not assumed); cut-sheet URL patterns and robots/terms per maker (converted to the `sources.yaml` capture procedure owned by Arya, since they are per-domain data, not design facts); offline snapshot legality (manifest-only posture; organiser question in Open items); SerpApi terms (rejected without relying on them); LIT-QUESTION answered by C23.

**Applied from peer agents (27 Nov):** compliance — PD-HO-1 now sends `requirement_set_id` (never our own result_id), `item_id`, `candidate_document_ids`, `origin`, `caller_finding_ids`; `unmet_requirement_ids[]` is in the `find_alternatives` task (follow-up run, SC-HO-2). Vendor discovery — destination is a postal code or ISO 3166-2 code, not free text; Brave answer confirmed (transient results only, no AI evaluation/benchmarking with results; gold lists from direct channels); equipment_class follows the shared enum (CR-compliance-05: ats, crah); FetchReceipt is the shared table of CR-vendor_discovery-05 with `evidence.fetch_receipt_id`. R1 licence findings — restricted VLM/parser weights marked eval-only (§S.11).

**Counterpart changes needed (for the lead to propagate)**
- DOC2-spec_submittal_compliance §S.2: `check_candidate.task.requirement_set_id` is marked required in the table, but the text says it builds one inline when absent; pick one (we assume required) and accept `WEB-` document ids (CR-03). §S.7 "Not sent within a run" should say follow-up run per §2.13, not "open item suggestion".
- DOC2-schedule_delivery_risk §S.7 (Sent → product_discovery): add `item_id`, `equipment_class`, spec `document_id` (or `requirement_set_id`), and use `needed_by_date` / `destination_region` names.
- DOC2-vendor_subcontractor_discovery §S.7 (product_discovery → vendor_discovery): product_discovery cannot send `maker_company_id` (vendor_discovery mints it); expect PD-HO-3 `resolve_entity` first, and `region.anchor` = {postal_code, country}. Consider accepting {state_code, country} anchors. Its SearchProvider must also apply transient-results and no-live-search-in-eval rules (Brave/Tavily terms).
- (Superseded in v1.1.1 by `maker_evidence_refs[]` and `accept_default_milestones`.) DOC2-lead_time_prediction §S.2/§S.7: confirm that `quote_refs[].finding_id` may point at a product_discovery `delivery_claim_flag` (T2 maker estimate), and that an omitted `milestones` triggers A2-H1 rather than SCHEMA_INVALID.
- DOC2-overall §2.4: "product_discovery → lead_time / vendor_discovery" row could list the resolve_entity step.
- Shared equipment_class enum (CR-compliance-05): add `switchgear_mv` and `transformer_dry`, or confirm they map to `other`.


### Revision log v1.1.1 (propagation, 27 Nov 2026)
- Header → Version 1.1.1, conforms to DOC2-overall v1.3; `checker` alias listed.
- Region (§2.15 A): `constraints.destination_region` is now the `Region` type; the separate `destination` object was removed; the example was updated. It is passed unchanged as lead_time `ship_to_region` and as vendor_discovery `region.anchor`.
- equipment_class: the shared coarse enum (switchgear_mv, transformer_dry included) is carried unchanged on every seam. lead_time derives its own subclass, so `class_map.yaml` is retired.
- `subject_key` is defined per finding type (§S.2).
- FetchReceipt: PD-V7 and §S.6 now use the shared table fields (§2.15 A) and `evidence.fetch_receipt_id`. The parallel MAC-based receipt was removed; integrity is now code-only writes plus ledger and WARC hash checks. Fetched pages become `WEB-` documents (CR-03).
- R4 / CR-overall-40: datasheets are user-supplied by default. `fetch_page` is verify-only, one maker page per candidate, and only on terms-checked domains. The new rule PD-S6 sends everything else to HUMAN_LOOKUP_REQUIRED.
  - PD-V1 and PD-V2 accept user-supplied documents (`VERIFIED_USER_DOCUMENT`), and `list_maker_pages` was removed (§S.3, §S.4, §S.5 Mermaid).
  - In §S.12, Caterpillar's terms are recorded and the Common Crawl/cdx_toolkit row was dropped.
  - The real-public eval track uses human-supplied datasheets and excludes makers whose terms forbid AI/ML use (§S.10, §S.11).
- Registry (§2.15 B): REQUIREMENT_AMBIGUOUS is now used for A1-H3/PD-R1, and CONDITION_MISMATCH for PD-U1/PD-U2. The §S.12 data-source table gained `storage_allowed` and `benchmark_allowed` columns (Brave: transient, false).
- Console (§2.15 C): the event is renamed `domain.product_discovery.candidate_verification`; the receipt ledger reads `terms_decision` from `tool.call`.
- Suite rules (§2.15 E):
  - §S.11: local-safe schema profile, chunking within `max_context`, and no verbalised confidence.
  - §S.8: a `checker` row; the reviewer stays on a different family from `strong`.
- Stack (§2.15 D):
  - Locked choices: warcio WARC 1.1 snapshots, trafilatura ≥1.8, Docling TRIAL.
  - Licence-gate rejections, including Bespoke-MiniCheck-7B, SearXNG/Firecrawl (AGPL) and the restricted VLM/parser weights.
  - Telemetry off; no LiteLLM; OpenRouter web plugin allowed as a second SearchProvider.
- Counterpart fixes applied:
  - §S.7: from schedule_risk, `needed_by_date` and the region sit inside `constraints`.
  - PD-HO-2: sends `ship_to_region` (Region), `accept_default_milestones: true` when no pair was given, and `maker_evidence_refs[]` in place of `quote_refs`.
  - PD-HO-4: `region.anchor` is `Region`, and `need.equipment_class` is the coarse class (renamed from `product_class_code`, integration-owner fix 27 Nov).
- CRs 03/04/05 are marked accepted.
- Remaining conflicts: none that need another doc edited. Note for the lead: DOC2-lead_time_prediction must expose `ship_to_region`, `accept_default_milestones` and `maker_evidence_refs[]` exactly as named in the fix list, and its §S.2 still showed `destination_region` / `quote_refs` when I last read it.

---

## §S.15 — Sources

Opened in the v1.1 pass (26–27 Nov 2026):
- Brave Search API terms of service (§3.1, §3.2(i), (xii), (xiii), §13.3): https://api-dashboard.search.brave.com/terms-of-service
- Brave Search API plans and FAQ ($5 per 1,000; 50 QPS; storage needs a custom plan): https://brave.com/search/api
- Tavily Search API Agreement (storage, ML-use restrictions): https://tavily.com/policy
- Microsoft lifecycle notice, Bing Search APIs retirement (11 Aug 2025): https://learn.microsoft.com/en-us/lifecycle/announcements/bing-search-api-retirement
- ENERGY STAR Certified UPS dataset metadata and columns: https://data.energystar.gov/api/views/ifxy-2uty.json and https://catalog.data.gov/dataset/energy-star-certified-uninterruptible-power-supplies
- EPA Standard Open Data License: https://edg.epa.gov/EPA_Data_License.html
- Socrata app tokens (throttling): https://dev.socrata.com/docs/app-tokens.html
- EPA annual certification data (NRCI engines spreadsheet): https://epa.gov/compliance-and-fuel-economy-data/annual-certification-data-vehicles-engines-and-equipment
- ETIM licence info (ODC-BY 1.0; language versions; xChange Apache-2.0): https://www.etim-international.com/classification/license-info/
- ETIM viewer, class EC000382 UPS: https://viewer.etim-international.com/class/EC000382?lang=en-GB ; viewer about page: https://viewer.etim-international.com/about
- ETIM in bSDD (ETIM 10.0 verified; Modelling Classes): https://www.etim-international.com/more-developments-for-etim-in-the-buildingsmart-data-dictionary/
- buildingSMART bSDD page: https://www.buildingsmart.org/?p=29545
- UL 1558 (ANSI webstore): https://webstore.ansi.org/standards/ul/ul1558ed2025 ; UL 891: https://webstore.ansi.org/standards/ul/ul891ed122019 ; IEEE C37.20.2 title (ANSI webstore listing): https://webstore.ansi.org/standards/ieee/ieeec37202015
- UL 1778 (UL Solutions): https://www.ul.com/services/uninterruptible-power-supply-ups-safety-and-compliance-ul-1778
- AHRI 550/590 (I-P) title and editions: https://standards.globalspec.com/std/14333570/ahri-550-590-i-p ; standard text (IPLV/NPLV §3.11, Table 4): https://www.ahrinet.org/system/files/2023-06/AHRI%20Standard%20550-590%202020%20%28I-P%29%20with%20Addendum%201.pdf
- RFC 9309 Robots Exclusion Protocol: https://www.rfc-editor.org/rfc/rfc9309.html
- Common Crawl terms of use: https://commoncrawl.org/terms-of-use
- UCUM licence: https://ucum.org/license ; ucumvert: https://github.com/dalito/ucumvert ; trafilatura: https://github.com/adbar/trafilatura
- PyPI metadata (versions, licences, release dates) for httpx, trafilatura, pdfplumber, protego, tldextract, courlan, warcio, cdx_toolkit, ucumvert, pint, rapidfuzz, sodapy: https://pypi.org/

Opened in v1.0 (22 Nov):
- Tavily API credits: https://docs.tavily.com/documentation/api-credits.md
- SerpApi pricing: https://serpapi.com/pricing

From team research (G6, synthesis §4.5–§4.6, G3 3.10, C03; links in those files):
- University of Houston 01 25 00 Substitution Procedures: https://www.uh.edu/facilities-planning-construction/vendor-resources/owners-design-criteria/master-specs/01-2500-substitution-procedures-07.2023.pdf
- UL Product iQ service terms: https://ul.com/resources/prospectorproduct-iq-service-terms
- AHRI directory data licence: https://ahrinet.org/certification/license-ahri-directory-data
- Cummins, Data Center Continuous Ratings (ISO 8528-1 classes): https://mart.cummins.com/imagelibrary/data/assetfiles/0059642.pdf
- IEC 62040-3 listing: https://webstore.iec.ch/publication/60140
- Onweller et al. 2026, "Cited but Not Verified"; CiteCheck (arXiv 2605.27700); Slobodkin et al. 2024; Wallat et al. 2025; Ma et al. 2026 CiteVQA (via C03)

DOC2-overall v1.3 §2.15 (CR-overall-03, -05, -10, -14, -15, -16, -22, -40) and R4 shared-data report (Caterpillar terms finding), via the integration owner.

Literature (Consensus, abstract-level; `/home/claude/research/consensus/`):
- C18: [DocETL](https://consensus.app/papers/details/w:75d518cd-7c4d-43da-abae-5e6e92273b50/?utm_source=claude_desktop); [Behavioral Controllability of Agentic Models for IE](https://consensus.app/papers/details/w:9bea87ad-e078-4493-ad7c-174483fd1b76/?utm_source=claude_desktop); [Agentic Context Strategies](https://consensus.app/papers/details/w:24073395-b483-404c-9c08-2b406ef60f34/?utm_source=claude_desktop); [Multi-agent architectures for financial documents](https://consensus.app/papers/details/w:74a1085c-cd56-47dd-b9e3-3c4205edb2dc/?utm_source=claude_desktop)
- C19: [MiniCheck](https://consensus.app/papers/details/w:991ecd09-97df-46a1-986e-19f38a7a78c2/?utm_source=claude_desktop); [Do We Need Frontier Models to Verify Proofs?](https://consensus.app/papers/details/w:2857a63a-a4f9-4fa7-88b6-30419c642b0a/?utm_source=claude_desktop); [Dunning-Kruger-like effects in fact-checking](https://consensus.app/papers/details/w:63fda7cb-88dc-4088-b5a0-2fde64b2a8a9/?utm_source=claude_desktop)
- C23: [Deep Research Bench / RetroSearch](https://consensus.app/papers/details/w:33d3d2cf-d644-44b3-a7b3-b88fd109b467/?utm_source=claude_desktop); [Tool Receipts](https://consensus.app/papers/details/w:8072b1c6-b24a-41e7-86dd-546c45351fd3/?utm_source=claude_desktop); [WildHallucinations](https://consensus.app/papers/details/w:82a32471-2b98-4bd4-85f1-4c9575573a99/?utm_source=claude_desktop); [Reference hallucinations in deep research agents](https://consensus.app/papers/details/w:52602b3d-172e-48ba-8499-bf7fd87f5d64/?utm_source=claude_desktop); [MIRAGE](https://consensus.app/papers/details/w:ddfb104f-e675-49bf-8cef-8d6984cb5f3f/?utm_source=claude_desktop)
- C14: [Does quantization affect long-context tasks?](https://consensus.app/papers/details/w:1ea9ef96-cb7f-4303-9d6e-bc90b8019ac8/?utm_source=claude_desktop)
- Arya's design (Agent 1), Yash's design (compliance seams), DOC1 v1.1, DOC2-overall v1.2, counterpart DOC2s (compliance, lead_time, vendor_discovery, schedule_risk)
