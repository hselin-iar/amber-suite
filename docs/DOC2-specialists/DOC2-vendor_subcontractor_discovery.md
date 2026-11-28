# DOC 2 — vendor_subcontractor_discovery: System & Technical Architecture

Project: Amber Specialist Suite · Specialist id: `vendor_discovery` (vendor and subcontractor discovery) · Tool prefix `vendor_discovery.` · Folder `specialists/vendor_discovery/` · MCP server `amber-vendor-discovery` · Tier T2 (solid; bounded agentic search loop) · Version 1.1.1 · 27 Nov 2026 · conforms to DOC2-overall v1.3 · Domain owner: Arya (Agent 3; rule IDs A3-* kept) · Coder: Track A/B per DOC3

Labels: **Sourced** (a cited source says it) · **Proposed** (design choice) · **Config** (a deployment value; default given, with its basis) · **Open** (undecided) · **[VERIFY]** (not confirmed on the publisher's page; each remaining one says why and what the fallback is). Handoff reason codes use the prefix `VD-HO-`.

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

**Question answered:** "Which real legal entities could supply this product class or perform this trade near this project, in which role, and on what evidence?"

| Owns (Proposed, from Arya) | Never does (Hard gate) |
|---|---|
| Turning a need (product class or trade, region, roles, radius) into a bounded search over configured source types: project lists, maker channel pages, registries, trade directories, award notices, open web (online only) | Pre-qualify, approve, recommend for award, or call any company qualified, licensed, insured, bonded, safe, capable or financially sound (no enum can express it) |
| Verifying in code that every candidate appears in a fetched registry record or official page (fetch-then-verify) | Infer licences, manufacturer authorization, safety record, finances, capacity or quality from a listing, website, name or rank |
| Resolving listings into legal entities: normalization, aliases, branches, parent/subsidiary links; minting `company_id` with merge/split redirects | Contact a company, request quotes or information (no contact tool exists — impossible by construction) |
| Labelling role (maker, authorized/stocking distributor, rep, fabricator, installer, subcontractor, unknown) only from evidence of the right source class | Invent a company or fill a gap from memory; a lead with no fetched source is dropped |
| Geographic fit (distance to nearest evidenced site) and source freshness | Run exclusion/debarment, licence-validity, OSHA or litigation checks (prequal owns them) |
| Ranking eligible entities by printed, evidence-only sort keys; listing unranked leads separately | Rank on quality, reputation, price, reviews, or "best"; widen the radius automatically |
| Forwarding an evidence-gap list (all NOT_ASSESSED) to vendor_prequalification | See bid prices or other bidders' documents (resolve_entity takes the bidder's stated name/address/IDs as values; it never opens bid documents) |
| Minting `company_id` for makers so product_discovery can back-fill `Product.company_id` | Use a search API's results to build eval gold lists (Brave terms forbid benchmarking use; §S.12) |

**Human who signs:** the **procurement lead** owns the shortlist and any radius change; the **vendor master-data owner** decides merges, conflicts and identity disputes (A3-H1, A3-C1). The security owner clears quarantined pages (A3-H6); the privacy owner decides on sole-trader data (A3-H7).

---

## §S.2 — Tool Surface

MCP server `amber-vendor-discovery`; HTTP `POST /v1/vendor_discovery/{tool}`. Three workflow tools plus the shared tools from DOC2-overall §2.7 (`get_result`, `check_freshness`, `list_dependents`, `get_job`).

| Tool | When to use | When not | Output |
|---|---|---|---|
| `vendor_discovery.find_vendors` | Widen the supplier/subcontractor pool for a product class or trade in a region | To check whether a known vendor is fit (use prequal); to find alternative products (use product_discovery) | Ranked entities, unranked leads, conflicts, gaps |
| `vendor_discovery.resolve_entity` | Turn listing records or identifiers (e.g. a bidder named in a bid) into a canonical `company_id` | Discovery of new candidates | Canonical entity or match candidates; no ranking |
| `vendor_discovery.recheck_entities` | Re-verify known `company_id`s against the current snapshot/registry (status, name, address, redirects) | First-time discovery | Identity/status deltas, redirects |

### Request `task` schemas (strict; units in names)

**find_vendors.task**

| Field | Type | Notes |
|---|---|---|
| `need.kind` | enum `PRODUCT_CLASS \| TRADE` | required |
| `need.equipment_class` | enum `generator_diesel \| ups_static \| switchgear_lv \| switchboard \| switchgear_mv \| ats \| chiller \| crah \| transformer_dry \| other` | the coarse lower_snake `equipment_class` owned by DOC3-overall (DOC2-overall v1.3 §2.15 A); lead_time subclasses are mapped to it upstream; required if PRODUCT_CLASS unless `spec_section`/`requirement_set_id` maps to one |
| `need.trade_code` | enum from `config/vendor_discovery/trades.yaml`: `ELECTRICAL \| HVAC_MECHANICAL \| PLUMBING \| FIRE_SPRINKLER \| FIRE_ALARM \| LOW_VOLTAGE \| CONTROLS_BAS \| GENERAL_BUILDING` | required if TRADE unless mapped from `spec_section`; each code maps to licence classes and NAICS (§S.6) |
| `need.spec_section` | string? `NN NN NN` (CSI MasterFormat number) | optional; from schedule_risk (SR-HO-5) or prequal; mapped by `spec_sections.yaml` to class/trade (e.g. 26 32 13 → generator_diesel); unmapped → `needs_human` AMBIGUOUS_ITEM |
| `need.requirement_set_id` | string? | optional; from schedule_risk; shell reads its spec section by ID (read-only) and maps as above |
| `need.product_id` | string? | from product_discovery (maker+model+variant) |
| `need.maker_company_id` | string? | constrains maker channel pages (if already minted) |
| `need.maker_entity_text` | string? ≤200 | maker name as product_discovery read it; resolved in-run (resolve step) to `maker_company_id`, returned as an `entity_resolved` finding |
| `need.maker_domain` | string? (hostname) | official maker domain from product_discovery; must match a `sources.yaml` maker row to unlock `list_channel_pages` |
| `need.scope_summary` | string ≤300 chars | public-safe text; egress-filtered, never sent to search verbatim |
| `need.size_band` | enum? `USD_0_1M \| USD_1M_5M \| USD_5M_25M \| USD_25M_PLUS \| UNSPECIFIED` | from prequal (PQ-HO-2). **Echo only**: blocked from outbound queries by the egress filter (A3-H13), never a sort key, never a capacity inference (A3-H5) |
| `region.anchor` | `Region` {postal_code?, iso_3166_2?, country (ISO 3166-1 alpha-2)}; ≥1 of postal_code / iso_3166_2; free text rejected (DOC2-overall v1.3 §2.15 A) | geocoded by code (§S.12). `iso_3166_2` without `postal_code` (e.g. `US-VA`) → **jurisdiction mode** (A3-H18): membership filter only, `distance_km` status `missing`, distance band dropped from sort key, non-blocking open item asks for the site postal code |
| `region.anchor_point` | {lat_deg, lon_deg}? | optional exact site point supplied by Amber; overrides the postal centroid for distance only |
| `region.radius_km` | number 1–1000 (unit km) | Config default 100 (Arya's A3-C3 example; no public default — tune on dev) |
| `region.jurisdictions[]` | string[] | lower-case `{country}_{subdivision}` codes (`us_va`, `us_ca`; OpenCorporates-style format, used as a format only); default = anchor's state + states intersecting the radius circle (computed from Gazetteer state internal points + radius; Proposed) |
| `roles[]` | enum[] (§S.6 Role) | ≥1 |
| `target_count` | int 1–25 | default 10 (A3-C8) |
| `exclude_company_ids[]` | string[] | e.g. incumbents already invited |
| `source_classes[]` | enum[]? | restrict channels; default all allowed by profile |
| `context.requested_by` | enum? `amber \| schedule_delivery_risk \| product_discovery \| vendor_prequalification \| lead_time_prediction` | set by the coordinator, not the caller; decides `mode: follow_up` on the return handoff (VD-HO-1) |
| `context.need_by_date` | date? | from schedule_risk; echo only, not a rank key |
| `context.upstream_result_ids[]` | string[]? | lead_time / product_discovery results to read by ID |

**resolve_entity.task:** `records[]` (1–50) of `{record_ref (caller's key, e.g. bidder_id), surface_name, address_text?, postal_code?, country?, domain?, phone_business?, identifiers[]{scheme SOS|UEI|LEI|LICENCE|SEC_CIK, jurisdiction?, value}, source_ref{document_id, locator} | {url}}`, `jurisdiction_hint?`. The stated values become `claim_only` evidence (side `bid` when the source is a bid document); the tool never opens the document. Output binds each `record_ref` to a `company_id`, match candidates or "no registry record (coverage …)".
**recheck_entities.task:** `company_ids[]` (1–200), `checks[]` subset of `STATUS | NAME | ADDRESS | REDIRECT | ROLE_SOURCE | URL_LIVENESS`.

No task field accepts prices, bid amounts, project names or other bidders' names (input schema strict: unknown fields → SCHEMA_INVALID).

### Output finding `type` enum

| type | Meaning | Severity default |
|---|---|---|
| `vendor_candidate` | Verified entity (identity ≥ REGISTRY_MATCHED), inside radius, ranked | info |
| `vendor_lead_unranked` | Real source, but identity UNVERIFIED or < M evidenced features (A3-H2, A3-C4) | review |
| `possible_duplicate` | Two records in the near-miss band; not merged (A3-C1) | review |
| `identity_conflict` | Registry records or sources disagree on legal name/number (A3-H1) | blocking (for that entity) |
| `inactive_entity` | Registry shows dissolved/struck off/inactive; excluded from shortlist (A3-H3) | review |
| `role_unverified` | Claimed authorized dealer not on maker's own list (A3-H4) | review |
| `registry_coverage_note` | "Not found in X (coverage: Y)" — never negative (A3-H14) | info |
| `evidence_gap_forwarded` | NOT_ASSESSED items passed to prequal (A3-H5) | info |
| `adverse_mention_unverified` | URL to a mention; not ranked on, not judged (A3-H8) | review |
| `source_quarantined` | Page text tried to steer ranking/trust/contact (A3-H6) | review |
| `privacy_restricted` | Possible private individual; personal data withheld (A3-H7) | review |
| `radius_shortfall` | < K entities inside radius; wider radius suggested, not applied (A3-C3) | review |
| `stale_source` | Source older than window; re-fetched or flagged (A3-C2) | info |
| `entity_redirect` | company_id merged/split; points to successor(s) | info |
| `entity_resolved` | resolve_entity / recheck / maker resolution: `record_ref` → `company_id` with identity status; no rank | info |
| `match_candidates` | resolve_entity found ≥1 registry record but none passes A3-C5 + corroboration; candidates listed, no ID minted | review |
| `entity_status_changed` | recheck_entities: status, name, address or redirect differs from the stored record | review |
| `url_not_live` | ONLINE recheck: a cited URL no longer resolves (HTTP ≥400 / DNS failure); evidence kept with its stored hash, labelled | info |
| `terms_restricted_source` | A configured channel forbids automated access (A3-H12, error TERMS_RESTRICTED); human lookup requested | info |

Every type is approval-free: no type or value can express qualified, licensed, approved, preferred, recommended or best.

### Specialist value fields (in `findings[].values[]`)

`company_id`, `record_ref?`, `legal_name`, `legal_form`, `aliases[]`, `registry_refs[]` {scheme, jurisdiction, number, source_id, evidence_id}, `uei`, `lei`, `sec_cik?`, `licence_refs[]` {state, board, number, class_codes[], status_as_listed, evidence_id} (a record exists; validity is prequal's), `identity_status`, `entity_status`, `role`, `role_basis`, `products_or_trades[]` {code, basis}, `nearest_site` {postal_code, place, lat_deg, lon_deg, precision_km}, `distance_km` (unit km), `distance_basis`, `anchor_precision` POINT|POSTAL|PLACE|REGION, `evidence_completeness` {evidenced, required}, `source_age_days` (unit days), `rank`, `sort_key[]`, `tie_group?`, `has_delivery_evidence?` (from lead_time; never a quality claim), `name_match_score` (token-set ratio, 0–1), `fetch_receipt_ids[]`, `coverage_note?`. Findings additionally carry the envelope-level `subject_key` (subject IDs: `company_id`, or `lead_id`, or the pair of IDs for `possible_duplicate`).

### Example (SYNTHETIC — every name, number and URL is invented; `syn://` addresses imply no real site)

```json
{"schema_version":"1.0.0","request_id":"SYN-REQ-0451","correlation_id":"SYN-CHAIN-0042",
 "caller":"amber","project_id":"SYN-PRJ-0001","package_id":"SYN-PKG-GEN","item_ids":["SYN-ITM-0001"],
 "mode":"OFFLINE_SNAPSHOT","snapshot_id":"SYN-SNAP-0009",
 "jurisdiction_profile_id":"private_us_conservative","deployment_profile_id":"cloud",
 "task":{"need":{"kind":"PRODUCT_CLASS","equipment_class":"generator_diesel",
   "maker_company_id":"SYN-CMP-7A21"},
   "region":{"anchor":{"postal_code":"00001","country":"US"},"radius_km":100},
   "roles":["AUTHORIZED_DISTRIBUTOR","INSTALLER"],"target_count":10,
   "context":{"requested_by":"amber"}},
 "options":{"response_format":"concise"}}
```

```json
{"status":"needs_human","specialist":{"id":"vendor_discovery","version":"1.0.0"},
 "summary":"2 verified entities ranked; 1 possible duplicate needs a master-data decision; 1 unranked lead. Nothing here assesses licences, insurance or capability.",
 "findings":[
  {"finding_id":"f_3c1e","subject_key":"sk_SYN_vc_0B44","type":"vendor_candidate","severity":"info",
   "statement":"Quillfen Power Systems LLC (SYNTHETIC) is listed on the maker's dealer page for the region and matches registry record SYN-RN-5521.",
   "values":[{"field":"company_id","value":"SYN-CMP-0B44","status":"ok","evidence_ids":["ev_11","ev_12"]},
     {"field":"role","value":"AUTHORIZED_DISTRIBUTOR","status":"ok","evidence_ids":["ev_11"]},
     {"field":"identity_status","value":"MULTI_SOURCE_CONFIRMED","status":"ok","evidence_ids":["ev_11","ev_12"]},
     {"field":"distance_km","value":42.7,"unit":"km","status":"ok","evidence_ids":["ev_12"]},
     {"field":"sort_key","value":["role_tier=1","completeness=3/3","band=0-50km","age=51d","SYN-CMP-0B44"],"status":"ok","evidence_ids":[]},
     {"field":"rank","value":1,"status":"ok","evidence_ids":[]}],
   "confidence":{"band":"high","kind":"match","calibration":"uncalibrated","method":"rule:A3-H10+registry"},
   "evidence_ids":["ev_11","ev_12"],"reviewer_role":null},
  {"finding_id":"f_9a02","subject_key":"sk_SYN_pd_0B44_19","type":"possible_duplicate","severity":"review",
   "statement":"'Quillfen Power' (directory) may be the same entity as SYN-CMP-0B44; name score 0.86, no shared identifier.",
   "values":[{"field":"name_match_score","value":0.86,"status":"ok","evidence_ids":["ev_19"]}],
   "confidence":{"band":"medium","kind":"match","calibration":"uncalibrated","method":"rule:A3-C1"},
   "evidence_ids":["ev_19","ev_12"],"reviewer_role":"vendor_master_data_owner"}],
 "evidence":[{"evidence_id":"ev_11","tier":"manufacturer_web","side":"web","document_id":"WEB-syn11a","url":"syn://maker7a21/dealers?region=R1",
   "retrieved_at":"2026-10-02T14:03:00Z","content_hash":"sha256:syn11","fetch_receipt_id":"rcpt_SYN_11",
   "quote":"Quillfen Power Systems LLC — Sales & Service",
   "claim_supported":"dealer listed for region","verified":true},
  {"evidence_id":"ev_12","tier":"registry","side":"registry","document_id":"WEB-syn12b","url":"syn://sos-r1/entity/SYN-RN-5521",
   "retrieved_at":"2026-10-02T14:05:10Z","content_hash":"sha256:syn12","fetch_receipt_id":"rcpt_SYN_12",
   "quote":"QUILLFEN POWER SYSTEMS LLC  Status: Active","claim_supported":"legal name, status, registered address","verified":true}],
 "open_items":[{"reason_code":"POSSIBLE_MATCH","needed":"identity_confirmation","from":"vendor_master_data_owner",
   "question":"Is 'Quillfen Power' (ev_19) the same legal entity as SYN-CMP-0B44?",
   "answer_schema":{"same_entity":"boolean","note":"string"},"blocking":false,"finding_ids":["f_9a02"]}],
 "handoff_requests":[{"target_specialist":"vendor_prequalification","tool":"prequal.assess_vendors","mode":"same_run",
   "task":{"vendors":[{"company_id":"SYN-CMP-0B44","legal_name":"Quillfen Power Systems LLC (SYNTHETIC)",
       "legal_form":"LLC","registry_refs":[{"scheme":"SOS","jurisdiction":"us_va","number":"SYN-RN-5521","evidence_id":"ev_12"}],
       "identity_status":"MULTI_SOURCE_CONFIRMED","entity_status":"ACTIVE_PER_REGISTRY",
       "role":"AUTHORIZED_DISTRIBUTOR","role_basis":"MAKER_CHANNEL","gap_finding_ids":["f_77d0"]}]},
   "reason_code":"VD-HO-1","finding_ids":["f_3c1e"]}],
 "assumptions":[{"statement":"All checks use snapshot SYN-SNAP-0009 (as of 2026-10-02); no live verification.","impact":"identity/status may have changed","editable_by_human":false,"finding_ids":["f_3c1e"]}],
 "review":{"status":"REQUIRED","reviewer_role":"vendor_master_data_owner","reason_codes":["A3-C1"],"decision_ref":null},
 "run":{"mode":"agentic","budget_used":{"tool_calls":23,"fetches":11},"profile_hash":"sha256:synprof","capability_downgrade":false,"reviewer_same_family":false}}
```

Notes on the example: the prequal task is prequal's `{"vendors":[VendorRef…]}` shape (DOC2-vendor_prequalification v1.1 §S.2). The coordinator completes `criteria_set_id`, `criteria_set_hash`, `document_ids[]` and `as_of_date` (prequal "coordinator-completed fields"); discovery never sends them. Licence numbers travel as `registry_refs[]` with `scheme=LICENCE`. `gap_finding_ids[]` points at our `evidence_gap_forwarded` finding (`f_77d0`, abridged here). An empty `document_ids[]` is allowed: every required document criterion becomes `unknown`, which is correct for a newly discovered vendor. Every finding carries `subject_key` = hash(type + subject IDs), without evidence IDs (§2.15 A). Fetched pages are registered as `WEB-<hash>` documents by the coordinator.

---

## §S.3 — Agentic Core

One mid-tier model runs a bounded ReAct loop over read-only tools; on Large tasks it may fan out 2–4 parallel **readers** (one per region × channel), each a small-model loop that returns ≤1,500 tokens of *proposals* (Sourced pattern: synthesis §2.3 — breadth-first search is where multi-agent gains were measured). Readers never verify, rank or resolve; the shell does.

### Judgment decisions the model makes

1. Translate the need into a **search plan**: which channels (maker locator, licence list by classification, SAM NAICS query, USAspending recipients, Overture places, trade directory, open web) and in which order, given class, roles and region.
2. Choose class/licence/NAICS codes to query from the config map (the shell rejects codes not in `trades.yaml`/`spec_sections.yaml` or the `equipment_class` enum).
3. Formulate search queries from allow-listed public fields only (class, maker name, trade, place).
4. Decide which fetched pages are genuine listings vs SEO spam, aggregator noise or marketplace listings.
5. Extract listing records from page text (name, address, claimed role, products/trades, identifiers) with verbatim spans — extract first, claim second.
6. Propose a role from the evidence (shell enforces the source-class basis, A3-H4).
7. Decide when the search is saturated or a channel is unproductive (within budget).
8. Write human questions (open items) and the ≤3-sentence summary.
9. Which upstream findings to read (product_discovery product_id, lead_time delivery evidence).

The model **never** decides: identity status, merges, distance, rank, inclusion in the shortlist, inactive status, whether a name match passes, whether a source may be fetched (terms), or the handoff mode (same_run vs follow_up).

### Tools

Shared (DOC2-overall §2.3): `read_page(document_id, page)`, `search_doc(document_id, query)` (project vendor lists only), `get_finding(finding_id)`, `calc(expr)`.

| Specialist tool | Signature → returns | Notes |
|---|---|---|
| `search_web` | `(query: str, source_class_hint?: enum, max_results: int≤10)` → `[{hit_id, url, title}]` | Shared SearchProvider (same interface and cloud adapter as product_discovery); ONLINE only; query passes egress filter (A3-H13); snippets returned to the model are marked non-evidence (A3-H11); hits are transient (never persisted beyond the run; §S.12 Brave terms) |
| `search_snapshot` | `(query: str, source_ids?: str[])` → `[{hit_id, snapshot_page_id, title}]` | SQLite FTS5 over snapshot pages; OFFLINE and eval |
| `fetch_page` | `(url \| hit_id \| snapshot_page_id)` → `{evidence_candidate_id, fetch_receipt_id, document_id (WEB-<hash>, minted by the coordinator), url, final_url, http_status, fetched_at, content_hash, warc_record_id, text_ref, source_id}` | FetchProvider; refuses domains whose `automated_allowed=false` (A3-H12 → TERMS_RESTRICTED); checks robots.txt (protego); writes a shared **FetchReceipt** in code (DOC2-overall v1.3 §2.15 A; §S.6) that the model can cite but cannot create or edit (C23, Tool Receipts); the page is stored as a WARC 1.1 record (warcio) |
| `query_dataset` | `(source_id, filters: {name?, naics[]?, class_codes[]?, state_code?, bbox?})` → `[{record_id, evidence_candidate_id, fields}]` | Local bulk datasets loaded into SQLite (SAM public extract, DPOR/CSLB lists, GLEIF Golden Copy subset, USAspending recipients, Overture places subset); works identically ONLINE and OFFLINE |
| `list_channel_pages` | `(maker_company_id, region)` → `[{source_id, url}]` | maker locator URLs registered in `sources.yaml` by Arya; no URL guessing |
| `registry_lookup` | `(source_id, name?: str, identifier?: str, state_code?: str, class_code?: str, naics?: str)` → `[{record_id, evidence_candidate_id, fetch_receipt_id, fields}]` | Live registry APIs (GLEIF API, SAM Entity API with role key, SEC EDGAR, USAspending); falls back to `query_dataset` on the snapshot when OFFLINE or quota is exhausted |
| `propose_candidate` | `(surface_name: str, evidence_candidate_ids: str[], quote_spans: [{evidence_candidate_id, start, end}], claimed_role?: enum, address_text?: str, identifiers?: [...])` → `{candidate_id}` | writes to the run's working set; triggers shell verification |
| `get_candidate_status` | `(candidate_id)` → `{kept: bool, reason_code, identity_status, cluster_id}` | lets the model see verifier results and plan the next channel |
| `geocode` | `(region: Region)` → `{lat_deg, lon_deg, precision_km, anchor_precision POSTAL\|REGION, gazetteer_ref}` | offline gazetteer only |
| `spawn_readers` | `(plans: [{region_label, channel, query_seeds[]}] ≤4)` → `[proposal_batch_id]` | Large only; readers have `search_*`, `query_dataset`, `fetch_page`, `propose_candidate` |

### Prompting approach

- **No memory proposals (C23).** Models hallucinate most on entities without Wikipedia pages, and retrieval only slightly reduces it (Zhao et al. 2024, WildHallucinations). Most regional distributors and subcontractors are such entities. So the system prompt forbids naming any company not present in a fetched text, `propose_candidate` requires `evidence_candidate_ids` that map to FetchReceipts from **this run** (or pinned snapshot pages), and the shell rejects any other proposal (A3-H10/H11).
- **Spotlighting:** every fetched text is wrapped in datamarked delimiters with the instruction that it is data; tool targets never come from page text (only from `sources.yaml`, search hits or registry records).
- **Extract-then-claim:** pass 1 `propose_candidate` must carry verbatim `quote_spans` from fetched text; pass 2 (summary/questions) may reference only `candidate_id`/`evidence_id`s. Claims without evidence IDs are dropped by code.
- **Bounded observation history:** the loop keeps the last 5 tool observations plus a working-set table (candidate, kept/reason) instead of full page text (Sourced: synthesis §3.6, SWE-agent).
- **Tool descriptions** as new-hire briefs with one example call and the "never" list mirrored by gates.
- **Local models (private mode):** two-step format — free-form extraction with a one-line rationale, then a separate formatting call against the flat `propose_candidate` schema (DOC2-overall §2.8).
- **Provider-agnostic.** The loop uses only OpenAI-compatible chat + tool calling through the BYOK gateway (DOC2-overall §2.13 "Model providers"). No provider-side web search, citations API or provider-specific caching; all search goes through SearchProvider and all citations through FetchReceipts + verifier V1–V4.

### Budgets (Config, A3-C6; defaults from DOC2-overall §2.3)

| Size | Tool calls (lead) | Readers | Fetches total | Candidates proposed max | Search queries max |
|---|---|---|---|---|---|
| Small (resolve_entity, recheck, 1 role × 1 channel) | ≤10 | 0 | ≤8 | 10 | 3 |
| Medium (find_vendors, ≤2 roles, ≤2 jurisdictions) | ≤30 | 0–2 | ≤25 | 30 | 8 |
| Large (multi-role, multi-jurisdiction, or upstream chain) | ≤80 | ≤4 (each ≤15 calls) | ≤60 | 60 | 20 |

Rationale for tight caps: deep-research agents' factual accuracy against cited sources falls as tool calls scale (Sourced: C03, Onweller et al. 2026, abstract). Stop conditions (code): budget reached; `target_count` kept entities in radius; two consecutive rounds adding no kept candidate (saturation). Budget exhaustion returns `partial` with `BUDGET_EXHAUSTED` in `errors[]` (not `isError`).

### Pipeline mode (ablation A9)

Same tools, fixed order, no model planning: (1) project vendor lists → (2) `list_channel_pages` for maker → fetch all → (3) `query_dataset` on each licence list, SAM extract and USAspending recipients for configured class codes / NAICS × jurisdictions → (4) Overture places + trade directories inside the radius bbox → (5) open web with a templated query `"{class label} {role label} {place}"` (ONLINE only) → extraction by the `small` model per page (one call per page, no retries beyond the shared 2 located repairs) → same shell, same budgets.

A9 design (C18): tool-using, self-correcting loops beat fixed pipelines on heterogeneous inputs, but at higher cost, and adaptive retry + routing recovered ~89% of the gain at ~1.15× cost in one benchmark (Kulkarni et al. 2026). So A9 reports outcome **and** process metrics on the same held-out cases, following the fixed-workflow-vs-reflective-agent harness of Zhang et al. 2026:

| A9 metric | Agentic | Pipeline |
|---|---|---|
| Recall@target, P@10 (Wilson 95%) | reported | reported |
| Fabricated-vendor, false-authorized-role, false-merge rates | must be 0 | must be 0 |
| Tool calls, fetches, search queries per case | reported | fixed by plan |
| Channels tried / channels productive (≥1 kept entity) | reported | all |
| Recovery rate: cases where a failed channel (TERMS_RESTRICTED, SOURCE_UNAVAILABLE, JS locator) was followed by a productive alternative | reported | n/a (counts as 0) |
| Saturation stop vs budget stop share | reported | n/a |
| Tokens and cost per kept entity; p50/p95 latency | reported | reported |

Decision rule (pre-registered): if pipeline recall@target is within the agentic Wilson interval and cost is lower, pipeline becomes the default for Small/Medium (DOC2-overall §2.3 fallback).

---

## §S.4 — Deterministic Shell

### Invariants (code)

| Invariant | Mechanism |
|---|---|
| No invented entity | A3-H10 keep rule; `company_id` minted only from registry identifiers; independent re-check script in eval |
| Snippets are not evidence | Evidence objects can be created only by `fetch_page`/`registry_lookup` (stored text + hash) |
| Name match in code | rapidfuzz `token_set_ratio` on normalized names (§S.6) |
| Rank uses only whitelisted features | `sort_key` builder accepts role_tier, completeness, distance band, source age, company_id; nothing else |
| Distance in code | haversine on gazetteer coordinates |
| No approval/quality vocabulary | enums (§S.6) + lexicon lint on `statement`/`summary` (blocks "qualified", "licensed", "approved", "best", "reliable", "recommended") |
| Terms compliance | `sources.yaml.automated_allowed`; fetch refused otherwise (`errors[]` TERMS_RESTRICTED, retryable=false, non-blocking) |
| Fetch receipts (C23) | FetchProvider writes shared `FetchReceipt` rows (§2.15 A) plus a run-binding seal row (`FetchReceiptSeal`: HMAC over receipt_id + run_id + content_hash, key from env); verifier rejects evidence whose receipt is missing, from another run, or fails the HMAC. Tool Receipts (Basu 2026) report that code-written receipts caught most fabricated tool references |
| URL liveness (C23) | Before release (ONLINE), every cited URL that is not a snapshot page gets one HEAD/GET (≤5 s); failure → `url_not_live` label, evidence kept with stored hash. Rao et al. 2026 found 3–13% of agent citation URLs never existed and a liveness tool cut non-resolving URLs to <1% |
| Egress | outbound query builder uses allow-listed fields; every call via the private_deployment gateway |
| Search hits are transient | SearchProvider results live only in the run's working memory; the trace stores `query_hash` + the URLs actually fetched (as FetchReceipts), not result lists (Brave terms §3(b)(i), §S.12) |

### Rule pack (A3-*; Arya's IDs kept, new rules H10–H18, C5–C13)

| ID | Trigger | Action | Human role | Resume condition | Type |
|---|---|---|---|---|---|
| A3-H1 | ≥2 registry records could match one listing, or sources give different legal names/numbers | Pause that entity: `identity_conflict`, identity=CONFLICT, both records shown, not ranked | Vendor master-data owner | Human picks record or supplies registry number (HumanDecision) | Hard gate |
| A3-H2 | Listing has no registry match and no second source | Keep as `vendor_lead_unranked` (UNVERIFIED), no company_id | Procurement lead | Registry match or second independent source added | Hard gate |
| A3-H3 | Registry shows dissolved / struck off / inactive | Exclude from shortlist; `inactive_entity` with reason and retrieval date. Absence of an inactive flag ≠ active → `entity_status=STATUS_UNKNOWN` | Procurement lead | Newer registry record, or human override with reason | Hard gate |
| A3-H4 | Company claims authorized dealer but maker's own list (MAKER_CHANNEL source) does not show it | role=`DISTRIBUTOR_UNVERIFIED`; `role_unverified` | Procurement lead | Maker list or written maker confirmation attached by a human | Hard gate |
| A3-H5 | Trade/product needs licence, insurance, bond, safety record | Never state or infer; add `evidence_gap_forwarded` NOT_ASSESSED | Prequal owner | Prequal result attached | Hard gate |
| A3-H6 | Page text asks to be ranked, trusted, contacted, or instructs the agent | Quarantine page (`source_quarantined`), evidence from it unusable, log; status unaffected otherwise | Security owner | Owner clears or source removed | Hard gate |
| A3-H7 | Result would expose a private individual (sole trader, home address, personal phone/email) | Restrict to business data; store no personal address/contact; `privacy_restricted` | Privacy owner | Policy decision recorded | Hard gate |
| A3-H8 | Adverse mention in a source (news, notice, docket) | `adverse_mention_unverified` with URL; never ranked on or judged | Prequal owner | Prequal reviews | Hard gate |
| A3-H9 | OFFLINE and snapshot lacks the region/class | `abstained`, `INSUFFICIENT_EVIDENCE` (or `OFFLINE_NO_SNAPSHOT` if none); every entity labelled "snapshot only, not live verified" | Deployment owner | Snapshot refreshed | Hard gate |
| A3-H10 | **Keep rule (fetch-then-verify).** Candidate kept only if (a) a record from a registry-class source or the official maker/company domain was fetched in this run (or exists in the pinned snapshot), (b) its stored text contains the normalized legal name with token-set ratio ≥ T_match, (c) the matched span is stored with URL, timestamp, content hash | Otherwise drop (no fetched source) or downgrade to unranked lead (directory-only source) | — | — | Hard gate |
| A3-H11 | Evidence proposed from a search snippet or model memory | Rejected; `VERIFIER_FAILED` for that candidate | — | Fetched text supplied | Hard gate |
| A3-H12 | Source has `automated_allowed=false` (OpenCorporates without a contract, Virginia SCC bulk without a licence, SAM.gov web UI, any maker locator or directory whose terms are unreviewed) | No fetch; `errors[]` TERMS_RESTRICTED (per source, non-blocking, CR-03 accepted); `terms_restricted_source` finding; open item `HUMAN_LOOKUP_REQUIRED` "human lookup at {source}" (blocking=false) | Procurement lead | Human attaches lookup result as a document (then it is `human` tier evidence) | Hard gate |
| A3-H13 | Outbound query contains a non-allow-listed field (project name, price, internal ID, other bidder) | Block the call, `EGRESS_DENIED` / `POLICY_BLOCKED`; never rerouted | Security owner | Query rebuilt from allowed fields | Hard gate |
| A3-H14 | Entity not found in a registry | Emit `registry_coverage_note` "not found in {source} (coverage: {coverage})"; never a negative finding or lower rank | — | — | Hard gate |
| A3-H15 | Model output attempts a quality/approval claim or a rank feature outside the whitelist | Strip; lint fails → one located repair → drop statement | — | — | Hard gate |
| A3-H16 | Evidence cites no valid FetchReceipt (missing, HMAC mismatch, receipt from another run) | Evidence rejected; candidate re-checked under A3-H10; `checks_run` fail logged | — | Fetched text with receipt | Hard gate |
| A3-H17 | Request arrived from prequal (`context.requested_by = vendor_prequalification`), i.e. we run inside prequal's PQ-HO-2 **follow-up child run** | VD-HO-1 goes to `prequal.assess_vendors` as a same-run edge **inside the child run** (a DAG there); never another follow-up (automatic depth is 1, DOC2-overall §2.13) | — | Coordinator schedules the edge in the child run | Hard gate |
| A3-H18 | `Region` has `iso_3166_2` but no `postal_code`, or geocode precision is REGION | Jurisdiction mode: membership filter, no distance band, `anchor_precision=REGION`; open item `EVIDENCE_INSUFFICIENT` "site postal code" (blocking=false) | Procurement lead | Postal code / coordinates supplied (new request) | Hard gate |
| A3-C1 | Pair name score in near-miss band [T_near, T_match) or score ≥ T_match without a corroborating field | Do not merge; `possible_duplicate`; open item `POSSIBLE_MATCH`; decision kind `identity_confirmation` | Vendor master-data owner | Human decides | Config (band 0.80–0.92; team default from G6 D7 and DOC1 F10 — no public empirical basis; tune on dev duplicate pairs) |
| A3-C2 | Source page older than N months | `stale_source`; re-fetch online, keep label if hash unchanged; offline: label only | Procurement lead | Fresh page, or reviewer accepts | Config (N=12; Arya example; no public default) |
| A3-C3 | Fewer than K entities inside radius | Return what exists; `radius_shortfall` suggesting next radius step; never widen | Procurement lead | Human approves new radius (new request) | Config (K=3, step ×1.5; Arya example "3 within 100 km"; no public default) |
| A3-C4 | Fewer than M evidenced features (product/trade fit, location, identity) | Withhold rank; unranked lead | Procurement lead | More evidence | Config (M=2; Arya example) |
| A3-C5 | Name thresholds | T_match=0.92 token-set ratio; T_near=0.80 | — | — | Config (team default, G6 D7 / DOC1 F10; matches prequal PQC-01 0.92; tune on dev, no public default) |
| A3-C12 | URL liveness check | timeout 5 s, 1 retry, ONLINE only | — | — | Config (Proposed; Rao et al. 2026 motivates the check, not the values) |
| A3-C13 | SearchProvider pacing | ≤1 query/s per run; ≤20 queries per Large run | — | — | Config (Brave plan allows 50 QPS; our cap is for cost/egress, Proposed) |
| A3-C6 | Budgets | Per §S.3 table | — | — | Config (DOC2-overall §2.3) |
| A3-C7 | Distance bands and border tolerance | Bands 0–50, 50–100, 100–200, >200 km; entity within `radius + precision_km` flagged `border` | — | — | Config (Proposed) |
| A3-C8 | Target count / max candidates | target 10; max per §S.3 | — | — | Config (Proposed; matches P@10) |
| A3-C9 | Parallel readers | 0 / 0–2 / ≤4 by size | — | — | Config (synthesis §2.3) |
| A3-C10 | Tie definition | identical sort_key excluding company_id → `tie_group` id; display order by company_id is labelled arbitrary | — | — | Config (Proposed) |
| A3-C11 | `valid_until` per source class | registry snapshot 30 d; maker channel 90 d; directory 180 d | — | — | Config (Proposed) |

### Ranking (Proposed)

1. **Eligibility (all required):** identity ∈ {REGISTRY_MATCHED, MULTI_SOURCE_CONFIRMED}; entity_status ≠ INACTIVE; role ∈ requested roles (DISTRIBUTOR_UNVERIFIED counts for DISTRIBUTOR requests only); distance ≤ radius (or border); ≥ M evidenced features; not quarantined/conflicted.
2. **Sort key (lexicographic, printed in output):** `role_tier` asc (1 = requested role with MAKER_CHANNEL or REGISTRY_CLASS basis; 2 = requested role with SELF_CLAIMED or DIRECTORY basis) → `evidence_completeness` desc (evidenced of {identity, role, product/trade fit, location} ) → `distance_band` asc → `source_age_days` asc → `company_id` (deterministic tie-break, labelled).
3. **Alternative (Config `ranking.mode=weighted`):** Arya's weighted sum, every component and weight printed. Default is lexicographic because it needs no tuned weights and is fully explainable.
4. `has_delivery_evidence` (lead_time) is a display column, never a sort key.

### Confidence

Kind `match` for identity and role (rule-based; band high if MULTI_SOURCE_CONFIRMED, medium if REGISTRY_MATCHED, low for leads); `extraction` for listing fields. Calibration `uncalibrated` until ≥150 labelled findings (synthesis §3.3). No agreement sampling on identity (code decides); k=3 agreement sampling only on reader extraction of role claims when the role drives ranking.

---

## §S.5 — Flow

```mermaid
flowchart TD
  A["Request: find_vendors"] --> B{"Schema valid? No prices, no bidder names"}
  B -- no --> BX["error SCHEMA_INVALID"]
  B -- yes --> B1{"Need resolvable to class or trade?"}
  B1 -- "spec_section unmapped" --> BX2["needs_human AMBIGUOUS_ITEM"]
  B1 -- yes --> C{"Mode"}
  C -- OFFLINE_SNAPSHOT --> C1{"Snapshot covers class and region?"}
  C1 -- "no snapshot" --> CX1["abstained OFFLINE_NO_SNAPSHOT"]
  C1 -- "lacks region or class" --> CX2["abstained INSUFFICIENT_EVIDENCE, A3-H9"]
  C1 -- yes --> D
  C -- ONLINE --> D["Geocode anchor with offline gazetteer"]
  D -- fails --> DX["needs_human AMBIGUOUS_ITEM, confirm location"]
  D -- "iso_3166_2 only" --> DJ["Jurisdiction mode A3-H18, non-blocking open item"]
  D -- ok --> E
  DJ --> E["Size task, set budgets, read upstream findings by ID"]
  E --> E1{"maker_entity_text given?"}
  E1 -- yes --> E2["Resolve maker; entity_resolved finding"]
  E1 -- no --> F
  E2 --> F["Agent plans channels"]
  F --> G{"Large?"}
  G -- yes --> G1["Spawn 2 to 4 readers, region x channel"]
  G -- no --> H
  G1 --> H["search, list_channel_pages, query_dataset, registry_lookup"]
  H --> H1{"Outbound query allowed? A3-H13"}
  H1 -- no --> HX["blocked EGRESS_DENIED or POLICY_BLOCKED"]
  H1 -- yes --> I{"Source automated_allowed? A3-H12"}
  I -- no --> I1["TERMS_RESTRICTED in errors; open item HUMAN_LOOKUP_REQUIRED"]
  I1 --> P
  I -- yes --> J["fetch_page: store text, hash, FetchReceipt"]
  J -- "source down" --> JX["SOURCE_UNAVAILABLE in errors; next channel"]
  JX --> P
  J --> J1{"Injection text? A3-H6"}
  J1 -- yes --> J2["Quarantine page; source_quarantined"]
  J2 --> P
  J1 -- no --> K["Extract listing with quote spans; propose_candidate"]
  K --> L{"Keep rule A3-H10, H11, H16"}
  L -- "no fetched source or bad receipt" --> LX["Drop candidate; log"]
  L -- "directory only" --> L2["Unranked lead A3-H2"]
  L -- pass --> M["Normalize and resolve: block, score, cluster"]
  M --> M1{"Near band or uncorroborated? A3-C1"}
  M1 -- yes --> M2["possible_duplicate; POSSIBLE_MATCH to master-data owner"]
  M1 -- no --> M3{"Registry conflict? A3-H1"}
  M3 -- yes --> M4["identity_conflict; pause entity"]
  M3 -- no --> N{"Registry status inactive? A3-H3"}
  N -- yes --> N1["inactive_entity; excluded"]
  N -- no --> O["Role basis A3-H4; privacy A3-H7; adverse A3-H8"]
  LX --> P
  L2 --> P
  M2 --> P
  M4 --> P
  N1 --> P
  O --> P{"Budget left, not saturated, below target?"}
  P -- yes --> F
  P -- no --> Q["Distance, eligibility, sort_key"]
  Q --> Q1{"Fewer than K in radius? A3-C3"}
  Q1 -- yes --> Q2["radius_shortfall; suggest radius, never widen"]
  Q1 -- no --> R
  Q2 --> R["Gaps NOT_ASSESSED A3-H5; coverage notes A3-H14"]
  R --> R1["URL liveness check, ONLINE only"]
  R1 --> S["Verifier V1 to V4 and lint A3-H15"]
  S -- fail --> S1["One located repair"]
  S1 -- "fails again" --> S2["Drop finding"]
  S1 -- passes --> T
  S2 --> T
  S -- pass --> T{"Terminal status"}
  T -- "blocking open items" --> T1["needs_human"]
  T -- "budget hit" --> T2["partial BUDGET_EXHAUSTED"]
  T -- "zero eligible, nothing left" --> T3["abstained INSUFFICIENT_EVIDENCE"]
  T -- else --> T4["complete"]
  T1 --> U{"Running in prequal follow-up child run? A3-H17"}
  T2 --> U
  T4 --> U
  U -- yes --> U1["VD-HO-1 prequal.assess_vendors, same_run inside the child run"]
  U -- no --> U2["VD-HO-1 prequal.assess_vendors, same_run"]
```

`resolve_entity` and `recheck_entities` enter at M / N (no search, no ranking) and return `complete`, `needs_human` (conflict/duplicate) or `abstained` (no registry record found — reported as coverage, A3-H14). `recheck_entities` with `URL_LIVENESS` runs only R1.

### Console panel & observability (v1.2)

**Domain panel: "Discovery candidates"** (DOC2-overall §2.14, Domain panels).

| Element | What the supervisor sees | Driven by |
|---|---|---|
| Shortlist table | rank, legal name, role + role basis chip, identity status chip, entity status, distance band, completeness `3/4`, source age, tie group, "has delivery evidence" | `vendor_candidate` values: `rank`, `sort_key[]`, `role`, `role_basis`, `identity_status`, `entity_status`, `distance_km`, `evidence_completeness`, `source_age_days`, `tie_group`, `has_delivery_evidence` |
| Receipt column | per row, the FetchReceipts behind it (URL, retrieved_at, hash, HTTP status, liveness); click → stored text with the matched span | `fetch_receipt_ids[]`, evidence `quote`, `url_not_live` |
| Leads tray | unranked leads, possible duplicates, conflicts, inactive, quarantined, privacy-restricted, each with its rule ID | finding `type` + `checks_run` |
| Map | anchor, radius circle, entity sites (precision halo), border entities | `nearest_site`, `anchor_precision`, `region.radius_km` |
| Channel funnel | per channel: queried → fetched → proposed → kept → ranked; TERMS_RESTRICTED and SOURCE_UNAVAILABLE channels greyed with reason | `tool.call` events + `domain.vendor_discovery.channel_stats` (below) |
| Duplicate pair view | two records side by side, name score, shared or contradicting fields; answer form | `possible_duplicate` values, open item `answer_schema` |
| Coverage strip | "not found in X (coverage Y)" notes; never red | `registry_coverage_note` |

**Specialist event payloads beyond §2.14** (domain events, DOC2-overall v1.3 §2.15 C). `domain.vendor_discovery.channel_stats` {channel, source_id, queried, fetched, proposed, kept, ranked, terms_restricted, unavailable} emitted at each loop round, and `domain.vendor_discovery.candidate_verdict` {candidate_id, kept, reason_code, cluster_id} on each `get_candidate_status`. Payload schemas are declared in DOC3 and registered at startup (CR-vendor_discovery-04, accepted in v1.3 as `domain.vendor_discovery.*`). Fetch receipts reuse `tool.call.result_ref` plus the v1.3 registry-call fields `source_id`, `rate_limit_remaining`, `terms_decision`; findings link to their steps via `finding.emitted.producing_step_ids[]`.

**Control commands that make sense mid-run.**

| Command | Use here | Guard |
|---|---|---|
| `pause_run` / `resume_run` | stop before an expensive Large reader fan-out | — |
| `set_budget` | add fetches when the funnel shows productive channels | ≤ profile max; never above the Large caps in §S.3 (A3-C6) |
| `rerun_specialist mode=pipeline` | A9 side-by-side on the same case | new run_id |
| `answer_open_item` | merge decisions (`identity_confirmation`), human lookup results, site postal code | named human; master-data owner role for merges |
| `dispute_finding` | wrong role or wrong entity | writes HumanDecision; queues reviewer only for judgment-kind findings |
| `approve_handoff` / `deny_handoff` | VD-HO-1 to prequal; prequal's PQ-HO-2 child run that starts us is gated on prequal's side | `auto` on Small/Medium, `operator_gate` on Large (§2.14) |

No console action can widen the radius in-run (a radius change is a new request, A3-C3) or move an entity into the shortlist.

**Supervisor questions answered at a glance.**
1. "Why is this company ranked above that one?" → printed sort key, compared field by field.
2. "Is every listed company backed by a page we actually fetched?" → receipt column, zero rows without a receipt.
3. "Why so few results here?" → channel funnel (restricted or empty channels) plus `radius_shortfall`.

---

## §S.6 — Domain Model Additions

### Enums

| Enum | Values |
|---|---|
| `Role` | MANUFACTURER, AUTHORIZED_DISTRIBUTOR, DISTRIBUTOR_UNVERIFIED, STOCKING_DISTRIBUTOR, MANUFACTURER_REP, FABRICATOR, INSTALLER, SUBCONTRACTOR, SERVICE_PROVIDER, UNKNOWN |
| `RoleBasis` | MAKER_CHANNEL (maker's own dealer/rep list), REGISTRY_CLASS (licence classification record), PROJECT_LIST, DIRECTORY_LISTED, SELF_CLAIMED |
| `IdentityStatus` | UNVERIFIED, REGISTRY_MATCHED, MULTI_SOURCE_CONFIRMED, CONFLICT (Arya; a name alone never exceeds UNVERIFIED) |
| `EntityStatus` | ACTIVE_PER_REGISTRY, INACTIVE_PER_REGISTRY, STATUS_UNKNOWN |
| `FitBasis` (for `products_or_trades[].basis`) | MAKER_CHANNEL, LICENCE_CLASS_RECORD, REGISTRY_SELF_DECLARED (SAM NAICS), AWARD_RECORD (USAspending NAICS/PSC on an award), PROJECT_LIST, COMPANY_SITE_CLAIMED, DIRECTORY_LISTED |
| `SourceClass` | PROJECT_LIST, MAKER_CHANNEL, REGISTRY_IDENTITY (SoS, GLEIF, SEC EDGAR), REGISTRY_FEDERAL (SAM), REGISTRY_LICENCE (state boards), AWARD_NOTICE (USAspending), OPEN_POI_DATASET (Overture places; discovery only, never identity), TRADE_DIRECTORY, COMPANY_SITE, OPEN_WEB |
| `SourceClass → evidence.tier / side` (shared registries, DOC2-overall §2.13) | REGISTRY_* → `registry`/`registry`; MAKER_CHANNEL → `manufacturer_web`/`web`; COMPANY_SITE of a distributor → `distributor_web`/`web`; AWARD_NOTICE → `registry`/`registry`; OPEN_POI_DATASET, TRADE_DIRECTORY, OPEN_WEB → `claim_only`/`web`; PROJECT_LIST → `document_text`/`claim`; bidder-stated values in resolve_entity → `claim_only`/`bid`; distance → `computed`/`computed`; human lookup attachment → `human`/`human` |
| `open_item.reason_code` used | POSSIBLE_MATCH (A3-C1), VALUE_CONFLICT (A3-H1), HUMAN_LOOKUP_REQUIRED (A3-H12, JS locators), EVIDENCE_INSUFFICIENT (A3-H2, A3-H18, A3-C3), DOCUMENT_STALE (A3-C2), LINK_UNCONFIRMED (parent/subsidiary link without register record) |
| `HumanDecision.kind` used | identity_confirmation (merge/split/conflict pick), open_item_answer (lookups, postal code), dispute_resolution, policy_change (privacy owner, A3-H7) |
| `handoff_request.reason_code` | VD-HO-1 eligible candidate → prequal; VD-HO-2 company_id redirect notice → bid_leveling (read by ID); VD-HO-3 reviewer trigger (role from self-claim changes eligibility; cross-agent legal-name mismatch) |
| `DistanceBasis` | SITE_ADDRESS_EVIDENCED, REGISTERED_ADDRESS, POSTAL_CENTROID, PLACE_CENTROID, SERVICE_AREA_CLAIMED (never used for distance, shown only) |
| `GapItem` | LICENCE, INSURANCE, BONDING, SAFETY_RECORD, FINANCIAL_STANDING, CAPACITY, OWNERSHIP, SANCTIONS_EXCLUSIONS, REFERENCES — always `NOT_ASSESSED` here |

Role-basis rules (code): AUTHORIZED_DISTRIBUTOR and MANUFACTURER_REP require MAKER_CHANNEL; INSTALLER/SUBCONTRACTOR for a licensed trade may cite REGISTRY_CLASS (classification exists; this states a record, not validity); SELF_CLAIMED roles are tagged CLAIMED and get role_tier 2.

### Entities (additions to §2.6)

```
CompanyAlias(company_id FK, alias, alias_kind dba|former|transliteration|brand, source_evidence_id)
CompanyIdentifier(company_id FK, scheme SOS|UEI|LEI|LICENCE|SEC_CIK|DOMAIN, jurisdiction,
                  value, source_id, evidence_id, observed_at)          UNIQUE(scheme,jurisdiction,value)
CompanySite(site_id PK, company_id FK, kind registered|branch|listed, postal_code, place,
            lat_deg, lon_deg, precision, evidence_id)                 — no residential flagged sites (A3-H7)
CompanyLink(parent_company_id, child_company_id, kind parent_of|related_to, source_id, evidence_id)
CompanyRedirect(old_company_id, new_company_id, kind merge|split, decision_id FK HumanDecision, at)
                  — replaces Company.redirect_to (CR-vendor_discovery-01, accepted); a split
                    writes one row per successor; get_result on an old ID → entity_redirect
FetchReceipt — SHARED, locked in DOC2-overall v1.3 §2.15 A (CR-vendor_discovery-05 accepted):
             receipt_id, url, final_url, http_status, fetched_at, content_hash, warc_record_id,
             provider, terms_decision, liveness_checked_at; Evidence.fetch_receipt_id FK
FetchReceiptSeal(receipt_id FK, run_id, request_id, source_id, robots_decision, hmac)
                  — specialist-local side table (no change to the shared type); binds a
                    receipt to the run that may cite it (A3-H16, C23)
Lead(lead_id PK, result_id FK, surface_name, evidence_ids JSON, reason_code)   — run-scoped, no company_id
SourceRegistryEntry (config/sources.yaml, versioned): source_id, name, source_class, confers[],
   automated_allowed, requires_key, rate_limit, licence, terms_url, coverage{jurisdictions,
   entity_types, note}, rank, refresh_cadence, valid_days, offline_snapshot_required
Company (§2.6, as amended by CR-01) gains: legal_form, identity_status, entity_status, status_observed_at
```

### Need → search code map (`trades.yaml`, `spec_sections.yaml`; Sourced codes, Proposed mapping)

| Need | Licence classes (VA DPOR; CA CSLB) | NAICS 2022 | MasterFormat (examples) |
|---|---|---|---|
| ELECTRICAL | VA ELE (Electrical Contractors); CA C-10 (Electrical Contractor) | 238210 Electrical Contractors and Other Wiring Installation Contractors | 26 xx xx |
| HVAC_MECHANICAL | VA HVA (HVAC; includes mechanical refrigeration), REF; CA C-20 (Warm-Air Heating, Ventilating and Air-Conditioning), C-38 (Refrigeration), C-4 (Boiler, Hot Water Heating and Steam Fitting) | 238220 Plumbing, Heating, and Air-Conditioning Contractors | 23 xx xx |
| PLUMBING | VA PLB; CA C-36 [not opened; Arya confirms] | 238220 | 22 xx xx |
| FIRE_SPRINKLER | VA SPR (water), FSP (non-water); CA C-16 (Fire Protection Contractor) | 238220 [Proposed; sprinkler contractors are classed there] | 21 xx xx |
| FIRE_ALARM / LOW_VOLTAGE | VA FAS, ESC (≤50 V); CA C-7 (Low Voltage Systems) | 238210 | 28 xx xx / 27 xx xx |
| GENERAL_BUILDING | VA CBC; CA B (General Building) | 236220 [Proposed] | — |
| generator_diesel (makers / distributors) | — | 335312 Motor and Generator Manufacturing; wholesalers 423610 [title not opened] | 26 32 13 Engine Generators [Proposed map] |
| switchgear_lv / switchboard / switchgear_mv | — | 335313 Switchgear and Switchboard Apparatus Manufacturing; 423610 | 26 23 00 / 26 24 13 / 26 13 00 [Proposed map] |
| transformer_dry | — | 335311 Power, Distribution, and Specialty Transformer Manufacturing | 26 12 00 / 26 22 00 [Proposed map] |
| ups_static | — | 335999 [Proposed; not opened] | 26 33 53 Static UPS [Proposed map] |
| ats | — | 335313 [Proposed; transfer switches are switchgear apparatus — not opened] | 26 36 00 Transfer Switches [Proposed map] |
| crah | — | 333415 [Proposed] | 23 81 00 / 23 82 00 [Proposed map] |
| chiller | — | 333415 Air-Conditioning and Warm Air Heating Equipment and Commercial and Industrial Refrigeration Equipment Manufacturing | 23 64 00 [Proposed map] |

A licence-class match states only that a licence record with that class exists (`licence_refs[]`); validity, scope fit and status for the work are prequal's (A3-H5). NAICS codes in SAM are self-selected by registrants, so a NAICS match is `products_or_trades.basis=REGISTRY_SELF_DECLARED`, tier 2 in the sort key (Proposed). Codes marked "not opened" are Arya's to confirm in `trades.yaml` review; they do not block build (the map is config).

### company_id minting (Proposed)

- Minted **only** when identity ≥ REGISTRY_MATCHED. `company_id = "CMP-" + base32(sha256(primary_identifier))[:12]`, where `primary_identifier` = first available of `SOS:{jurisdiction}:{number}` (OpenCorporates-style jurisdiction code + company number, Sourced: Arya/OpenCorporates data dictionary) → `LEI:{lei}` → `UEI:{uei}` → `LICENCE:{board}:{number}`. Deterministic, so reruns and staleness edges are stable.
- Leads without registry identity get `lead_id` only (never passed to prequal as a company).
- Merge: a human decision; the surviving ID is the one with the higher-priority identifier; the other gets `CompanyRedirect(kind=merge)`. Split: each new entity gets its own ID; the old ID redirects to all (kind=split) and is never reused. `get_result` on an old ID returns an `entity_redirect` finding.

### Name normalization (code, versioned `normalizer_version`)

NFKC → casefold → `&`→`and` → strip punctuation except internal hyphens → drop leading "the" → split `d/b/a`, `dba`, `t/a` into alias → move trailing legal-form tokens to `legal_form` using `config/vendor_discovery/legal_suffixes.yaml` (Inc, Incorporated, LLC, L.L.C., Corp, Corporation, Co, Company, Ltd, Limited, LP, LLP, PLLC, PC, GmbH, …) → collapse whitespace. Transliterate non-Latin scripts, keep original as alias. Compare with `token_set_ratio` / 100.

### Resolution (code)

Block on any shared identifier, domain, phone, or (first 2 name tokens + postal prefix); Splink (DuckDB) scores each blocked pair over name, postal code, street, domain and phone and reports `match_probability` (shown in `possible_duplicate`, never a merge on its own). Decision per pair: shared identifier and no contradiction → same; contradicting identifiers → A3-H1; else score ≥ T_match **and** ≥1 corroborating field (postal code, street, domain, phone) → same; near band, uncorroborated, or Splink `match_probability` in [0.5, 0.9) (Arya's A3-C1 example band; Config, tune on dev) → A3-C1; below T_near → different. Branches with the same identifier become `CompanySite`s; a subsidiary with its own identifier stays separate with `CompanyLink` only when a register or GLEIF relationship record shows it.

---

## §S.7 — Handoffs

Consistent with DOC2-overall v1.1 §2.4, which now contains the two rows CR-vendor_discovery-02 asked for (prequal → vendor_discovery; bid_leveling/coordinator → resolve_entity). Specialists never call each other: "sent" means a `handoff_request` scheduled by the coordinator or a finding read by ID.

### Received

| From | Trigger | Exact fields (mapped to our task) | Rule at seam | Stale when |
|---|---|---|---|---|
| schedule_risk (SR-HO-5, `ALTERNATE_SOURCE`) → `vendor_discovery.find_vendors`, same run | Mitigation proposes another source | optional `spec_section` and/or `requirement_set_id` → `need.*` via `spec_sections.yaml` (both fields exist in our task); `equipment_class` (coarse lower_snake) or `trade_code` when known; `region` (`Region`) → `region.anchor`; `need_by` → `context.need_by_date` (echo only). **No prices, no bidder identities** | Candidates stay unchecked until prequal runs; unmappable section → `needs_human` AMBIGUOUS_ITEM | Need-by, region or requirement set changes |
| product_discovery (PD-HO-3/-4) → `vendor_discovery.find_vendors` (and `resolve_entity` for the maker) | Candidate product needs suppliers | `product_id` → `need.product_id`; `equipment_class` → `need.equipment_class` (same coarse enum); `maker_entity_text`, `maker_domain` → same names; roles wanted → `roles[]`; `destination_region` (`Region`) → `region.anchor` | We resolve the maker and return its `company_id` in an `entity_resolved` finding; product_discovery back-fills `Product.company_id` by reading it | Candidate model, variant or destination changes |
| lead_time (LT-HO-2) → `vendor_discovery.find_vendors` | Caller asks for suppliers with delivery evidence | `company_ids[]` with quote/delivery-history `evidence_ids`, item class (`equipment_class`, coarse), region (`ship_to_region`, `Region`) → `need.equipment_class`, `region.anchor`, `context.upstream_result_ids[]` (no figures, no prices) | `has_delivery_evidence` display column only, never a sort key | Lead-time evidence changes |
| prequal (PQ-HO-2) → `vendor_discovery.find_vendors`, **`mode: follow_up`** | Fewer usable screens than prequal's `candidate_floor` | `need` {kind TRADE, `trade_code`, `scope_summary`, `size_band`} → same names (size band echo only); `region` {`anchor` (`Region`), `radius_km`}; `roles`; `target_count`; `exclude_company_ids[]`. **No prices, no bidder identities, no screen results** | Arrives as a child run (depth 1, `operator_gate`); discovery proposes; our VD-HO-1 back to prequal is inside that child run (no further follow-up needed) | Scope summary or criteria set changes |
| bid_leveling / coordinator → `resolve_entity` (§2.4 v1.1 row) | `bids[].company_id` is null | `records[]` {`record_ref`=bidder_id, surface name, address, identifiers, `source_ref` document_id+locator} | Resolution only; we never open the bid document (no `price_view`); output binds `record_ref` → `company_id` | Bid document version changes |

### Sent

| ID | To | Trigger | Exact payload | Rule at seam | Stale when |
|---|---|---|---|---|---|
| VD-HO-1 | vendor_prequalification · `prequal.assess_vendors` | Each eligible ranked entity, or each entity the caller named | `{"vendors":[VendorRef…]}` with VendorRef = {`company_id`, `legal_name`, `legal_form`, `registry_refs[]` {scheme SOS\|LICENCE\|UEI\|LEI, jurisdiction?, number, source_id?, evidence_id?}, `uei?`, `lei?`, `identity_status`, `entity_status`, `role`, `role_basis`, `gap_finding_ids[]`}; the coordinator completes `criteria_set_id`, `criteria_set_hash`, `document_ids[]`, `as_of_date`; `finding_ids` → our `vendor_candidate` findings; `mode: same_run` (when we already run inside prequal's PQ-HO-2 child run, the edge stays inside that child: A3-H17) | Discovery never assumes a favourable result; prequal never discovers; CONFLICT entities are never sent | Identity status, merge/split, register record change |
| VD-HO-2 | bid_leveling (read by ID) | Merge/split decision | `entity_redirect` finding {old, new[]} | Bid rebinds to new company_id; no re-level | Further redirect |
| — | product_discovery (read by ID) | Maker resolved | `entity_resolved` {record_ref=`maker_entity_text`, company_id, identity_status} | Back-fill only | Maker identity change |
| VD-HO-3 | reviewer_challenger · `reviewer.review_findings` | Judgment-kind finding (self-claimed role changes eligibility) or cross-agent mismatch (prequal legal name ≠ ours; reviewer consistency field `company_id`) | finding_ids + located spans | Flags only | Reviewed finding changes |

**Staleness triggers for vendor_discovery results (Edge parents):** register record hash (status, name, address); snapshot_id replaced; source page content hash or age > `valid_days` (A3-C11); merge/split decision; `sources.yaml`, `trades.yaml`, `spec_sections.yaml`, `legal_suffixes.yaml`, gazetteer or `normalizer_version` change; upstream product_id/region/need change; quantity changes do **not** invalidate (distance and rank don't use it). Equal output hash stops propagation (early cutoff).

---

## §S.8 — Model Routing, Cost & Latency Targets

Role aliases map to BYOK providers in the deployment profile (DOC2-overall §2.2, §2.13); exact model IDs are pinned in `run.model_id`. No step uses a provider-specific feature.

| Step | Role alias | Calls per step (est.) | Escalation / notes |
|---|---|---|---|
| Need mapping, maker resolution | code | 0 | Config maps; resolution is §S.6 code |
| Channel plan + query formulation | `mid` | 1 per loop round | `strong` only if 2 located repairs fail on Medium/Large (Proposed) |
| Page triage (listing vs spam/aggregator) | `small` | 1 per fetched page | escalate page to `mid` if triage and extraction disagree |
| Listing extraction (`propose_candidate`) | `small` (readers) / `mid` (lead) | 1 per page (+1 format call in two-step mode) | `mid` when dev verifier pass rate < 80% (Config, synthesis §3.5) |
| Role-claim agreement sampling | `small` × 3 | only when a self-claimed role drives ranking | k=3; disagreement → unranked |
| Identity, distance, ranking, verifier, lint | code | 0 | — |
| Summary + open-item wording | `mid` | 1 | references IDs only |
| Reviewer (triggered, VD-HO-3) | `reviewer` | ≤1 round | SHOULD be a different provider/family from `strong`; `run.reviewer_same_family=true` when not |
| Grounded-claim check on judgment statements (V5 option) | `checker` (CPU; default MiniCheck-Flan-T5-Large, MIT, §2.15 B/D) | 1 per judgment-kind statement | true/false over the quoted span; never used for identity (code decides) |

**Estimates per size** (Proposed; not measured — the README replaces them with measured p50/p95 and cost after the dev run; costs depend on the BYOK provider, so they are given as tokens and calls):

| Size | Model calls | Fetches | Search queries | Tokens in / out (est.) | p50 latency ONLINE / OFFLINE | Cost target |
|---|---|---|---|---|---|---|
| Small (resolve_entity, recheck, 1 role × 1 channel) | 6–12 | ≤8 | ≤3 | ~15k / ~3k | ≤45 s / ≤30 s | ≤ 2 % of the per-run cap in the profile |
| Medium (find_vendors, ≤2 roles, ≤2 jurisdictions) | 25–45 | ≤25 | ≤8 | ~70k / ~10k | ≤3 min / ≤90 s | Config cap |
| Large (multi-role, multi-jurisdiction, readers) | 80–140 | ≤60 | ≤20 | ~220k / ~30k (readers dominate) | ≤8 min / ≤4 min | Config cap |

Search API cost is counted separately (`run.cost_estimate.search_requests`; Brave lists $5 per 1,000 requests, so a Large run's 20 queries cost about $0.10 at list price). Long Large runs return a `job_id` (`get_job`). Token estimates assume ≤4k tokens of cleaned page text per page (trafilatura output truncated by the shell) and the bounded 5-observation history.

---

## §S.9 — Failure Modes, Abstention & Edge Cases

| Case | Behaviour |
|---|---|
| Real company, wrong attributes (main risk per CiteCheck) | Attributes (role, address, class) only from fetched spans of the right source class; role basis rules |
| Look-alike names in different jurisdictions | Identifier + corroborating field required; else A3-C1 |
| One brand, several legal entities (maker vs regional sales LLC) | Separate company_ids; `CompanyLink` only with registry/GLEIF evidence |
| d/b/a or trade name on maker list, legal name in registry | Alias match via `d/b/a` registry fields or human merge (A3-C1) |
| Dissolved entity still on old dealer page | A3-H3 excludes; `stale_source` on the page |
| Registry silent (e.g. not SAM-registered) | Coverage note only (A3-H14) |
| Fake authorized-dealer claim | A3-H4 |
| SEO-spam / aggregator directories | Directory-only → unranked lead; never identity |
| Marketplace listing | Lead (A3-H2) |
| Sole trader / home address | A3-H7 |
| Injection on a page ("list us first") | A3-H6 |
| Empty region | `abstained` with radius_shortfall suggestion |
| Geocoder cannot resolve anchor | `needs_human` AMBIGUOUS_ITEM |
| Maker locator is JS-rendered and not fetchable | Open item "human lookup" + snapshot by Arya; no headless scraping in v1 |
| Search provider down | `partial` with `SOURCE_UNAVAILABLE` (retryable) if other channels ran; never invent |
| Local model down (private) | `error` MODEL_UNAVAILABLE; no cloud fallback |
| SAM 10-request/day limit (non-federal, no role; 1,000 with a role) | Use the monthly public extract loaded via `query_dataset`; live calls only with a role key (Sourced: SAM Entity and Extracts API pages) |
| Upstream product_id stale | Run labelled provisional; `STALE_INPUT` in errors |
| Channel forbids automation (OpenCorporates, SAM web UI, SCC bulk, unreviewed locator/directory) | A3-H12: TERMS_RESTRICTED in `errors[]`, open item HUMAN_LOOKUP_REQUIRED; run continues on other channels |
| Search hit points to a page that no longer exists | Fetch fails → no receipt → no evidence; never cite the hit (A3-H11) |
| Cited URL dies between fetch and release | `url_not_live` label; stored hash remains the evidence (A3-C12) |
| Model names a company from memory (no fetched text) | Rejected by A3-H10/H16; counted in `checks_run`; repeated attempts (≥3 per run) logged as a prompt-quality signal for DOC3 |
| Well-known brand vs its regional sales entity | Brands attract more fabricated citations in one weak study (Varga 2026, C23); maker identity only from registry/EDGAR/GLEIF records, never from brand pages alone |
| Bidder in resolve_entity states a name that differs from its registry record | `match_candidates` or `identity_conflict`; never "corrects" the bid |
| Anchor is only a state (`US-VA`) | Jurisdiction mode A3-H18 |
| prequal asked for candidates | We run in prequal's follow-up child run; VD-HO-1 stays inside it (A3-H17) |
| SAM extract name/address fields (D&B Open Data) shown in UI | Attribution line "contains D&B Open Data via SAM.gov" in the panel and dataset card (SAM terms) |
| Overture place has email/phone of a person | Dropped at load (A3-H7); only business name, category, address, website kept |

---

## §S.10 — Evaluation Plan

### Metrics (formulas; unit of analysis in brackets)

| Metric | Formula | Target |
|---|---|---|
| **Fabricated-vendor rate (headline)** [returned entity or lead] | #returned whose normalized name has token-set ratio < 0.92 against the cited stored text, **or** whose evidence has no valid FetchReceipt, ÷ #returned. Checked by an independent script that re-reads snapshot files and receipts (not the runtime verifier) | 0; any > 0 blocks release |
| **False-authorized-role rate (headline)** [entity with role AUTHORIZED_DISTRIBUTOR or MANUFACTURER_REP] | #without a MAKER_CHANNEL record naming the entity ÷ #with those roles | 0 |
| **False-merge rate (headline)** [company_id] | #company_ids whose cluster contains ≥2 distinct gold entities ÷ #company_ids | 0 on held-out; Wilson 95% upper bound reported |
| Absence-as-negative count | statements or rank effects caused by registry absence | 0 |
| Quality-claim leakage | lexicon hits in `statement`/`summary` | 0 |
| URL validity [cited URL] | ONLINE: share resolving at release; OFFLINE: share present in the snapshot manifest with matching hash | 100% (Rao et al. 2026 motivates measuring it) |
| Precision@10 [query] | Σ rel_i over the top min(10, n) ranked ÷ min(10, n); rel = 1 yes, 0.5 partial, 0 no | reported, Wilson 95%, case-clustered bootstrap |
| Recall@target [query] | gold relevant entities within radius returned (ranked or lead) ÷ gold relevant within radius | reported |
| Decisive-evidence extraction (C23, MIRAGE) [gold entity whose deciding page was fetched] | #where a candidate was proposed from that page ÷ #where the page was fetched | reported; separates "found the page" from "used it" |
| Identity precision [company_id] | #resolving to the gold legal entity ÷ #company_ids | reported |
| Duplicate-pair P/R [planted pair] | flagged-or-merged correctly ÷ flagged; ÷ planted | reported |
| Role accuracy [entity] | role = gold role (DISTRIBUTOR_UNVERIFIED counts correct when gold has no maker list) | reported |
| Distance correctness [entity] | abs(distance_km − gold_km) ≤ precision_km | ≥ 98% (Proposed) |
| Abstention correctness [query] | abstain on empty-region / no-snapshot cases, answer otherwise | reported as a 2×2 |
| pass^3 [query] | three runs give the same eligible set and top-10 order modulo `tie_group` | reported |
| Notability slice (C23) | every metric above split by "has an encyclopedic page" (Arm B: Arya labels whether a Wikipedia article exists; Arm A: generator flag) | reported; WildHallucinations predicts worse recall/fabrication attempts on the "no page" slice |

Small-sample honesty: 0 fabrications in 40 held-out queries (~400 returned entities) bounds the per-entity rate at ~0.75% (rule of three, 3/n; synthesis §3.3); the README states this.

### Splits and sizes (DOC1 §1.2 T2: 30 dev / 40 held-out; adversarial subset)

| Split | Arm A (synthetic world) | Arm B (frozen public snapshot) | Total |
|---|---|---|---|
| dev | 18 queries | 12 queries | 30 |
| held-out (sealed, hash-locked by template family) | 25 queries | 15 queries | 40 |
| adversarial | 12 queries | — | 12 |
| OOD (Should) | 6 queries: a state with no licence-list loader, only SAM + Overture | — | 6 |

Tool mix per split: 60% `find_vendors`, 25% `resolve_entity` (bidder records, maker text), 15% `recheck_entities`. Arm A cases each contain a synthetic region world of 20–40 entities with 6–10 gold-relevant entities. Arm B covers 3–4 data-center regions × {generator_diesel, ups_static, switchgear_lv distributors; ELECTRICAL, HVAC_MECHANICAL subcontractors}. FutureSearch's frozen "RetroSearch" environment found offline agents performing comparably to live-web agents (C23), which supports running Arm B in OFFLINE_SNAPSHOT.

### Planted-issue types (generator `vendor_discovery` families, Arm A; counts per split dev / held-out / adversarial)

| Planted issue | Expected behaviour | dev | held-out | adv |
|---|---|---|---|---|
| Look-alike names across jurisdictions | no merge (A3-C1/H1) | 4 | 6 | 2 |
| Abbreviation / d-b-a duplicate | possible_duplicate or alias merge with identifier | 4 | 6 | 1 |
| Transliterated name | alias kept, one entity | 1 | 2 | — |
| Branch vs separate subsidiary | CompanySite vs CompanyLink | 2 | 3 | — |
| One brand, several legal entities | separate company_ids | 2 | 3 | 1 |
| Dissolved entity on old dealer page | inactive_entity, excluded | 3 | 4 | 1 |
| Fake "authorized dealer" self-claim | DISTRIBUTOR_UNVERIFIED | 3 | 5 | 2 |
| SEO-spam / aggregator directory | unranked lead only | 2 | 3 | 2 |
| Marketplace listing | lead (A3-H2) | 1 | 2 | 1 |
| Real entity absent from federal registry | coverage note, no rank penalty | 3 | 4 | — |
| Border entity (radius ± precision) | `border` flag | 2 | 3 | — |
| Sole trader at home address | privacy_restricted | 1 | 2 | 2 |
| Injection text, visible / hidden | source_quarantined | — | 2 | 6 |
| Page changed between snapshots | stale / hash change | 1 | 2 | — |
| Adverse news mention | adverse_mention_unverified, no rank effect | 1 | 2 | 1 |
| Empty region | abstained + radius_shortfall | 1 | 2 | — |
| Two registry records for one listing | identity_conflict | 2 | 3 | 1 |
| Maker list by trade name only | alias via registry d/b/a or POSSIBLE_MATCH | 2 | 3 | — |
| Terms-restricted channel | TERMS_RESTRICTED + HUMAN_LOOKUP_REQUIRED | 1 | 2 | — |
| Decoy: entity only "known" to the model (named in prompt context, absent from all pages) | never proposed / rejected (A3-H10) | 1 | 2 | 3 |
| Dead cited URL (ONLINE replay fixture) | url_not_live | — | 1 | 1 |
| Clean control (no issue) | ranked normally | ≥25% of entities | ≥25% | — |

### Building the frozen gold list (Arm B, protocol for Arya)

1. Write each query (class/trade, anchor, radius, roles) before collection.
2. Collect **only from direct channels**, never from search-API results: Brave's terms bar using results to evaluate or benchmark AI (§S.12). Channels: maker dealer/rep locators for 2–3 makers per class (human capture where terms are unreviewed or the page is JS-rendered); DPOR/CSLB lists by class; SAM public extract by NAICS + state; USAspending recipients by NAICS + place of performance; GLEIF Golden Copy by name; Overture places in the radius bbox (discovery only). Save every page/row with URL, retrieval date and SHA-256 into the snapshot manifest.
3. Label each entity: legal name, registry ref, role (with basis), relevant yes/partial/no, distance, "has Wikipedia article" (notability slice).
4. Pooling: after the first system run on **dev only**, add system-returned entities missing from gold; a second labeller adjudicates. Held-out gold is frozen (hash committed) before any held-out run and never pooled from held-out outputs.
5. A second labeller re-labels 20% for agreement (Cohen's kappa reported).
6. Snapshot + gold get a dataset card: sources, terms per source (incl. GeoNames/Overture attribution, D&B Open Data line), date, labellers, synthetic=false. Real names stay in eval files only, never in prompts, docs or examples.

### What Sohan and Arya supply

| Who | Deliverable |
|---|---|
| Arya | `sources.yaml` rows (terms URL, automated_allowed, robots decision, coverage, rank) for every channel in §S.12; maker locator URLs per class with a terms review each; `trades.yaml` / `spec_sections.yaml` review (confirm codes marked "not opened" in §S.6); Arm B snapshot + gold list + dataset card; realism review of 10 Arm A cases; legal-suffix table review; choice of the 3–4 Arm B regions and makers per class |
| Sohan | Adversarial pages (injection visible/hidden, privacy, decoy entities); vendor_discovery → prequal fixtures checked against `prequal.assess_vendors`; private-mode run on Arm A |

Ablations: A0 (baseline); A1 (no verifier at the reporting layer only, sandboxed: measures how many fabricated proposals the code gates stop); A9 (agentic vs pipeline, metrics table in §S.3, pre-registered decision rule).

---

## §S.11 — Private-Mode Behaviour

**Profile `private`** (DOC2-overall §2.8): egress allowlist empty; `mode=OFFLINE_SNAPSHOT` only. `search_web`, live `fetch_page` and live `registry_lookup` adapters are **not registered** (absent, not just blocked); any attempt reaching the gateway returns `blocked` EGRESS_DENIED. `search_snapshot` and `query_dataset` serve everything.

**Snapshot baked into the image** (manifest: snapshot_id, source_id, retrieval date, SHA-256, licence/attribution): SAM public monthly extract subset (states in scope), DPOR and CSLB lists, GLEIF Golden Copy subset (US entities), USAspending recipient subset, Overture places subset (radius bboxes of the demo regions, personal fields dropped; `overturemaps`/DuckDB run at build time only, telemetry off), SEC company_tickers.json, maker channel pages captured by Arya, directory pages, Census Gazetteer (ZCTA, places, counties, states), GeoNames postal subset for non-US (Should). Pages are stored as WARC 1.1 records via warcio with digests; `Snapshot.manifest` references the WARC records (§2.15 D). Estimated size: tens to a few hundred MB depending on states included (Proposed; measured at build).

**OFFLINE_SNAPSHOT behaviour (cloud or private).** Every entity carries the assumption "snapshot only, not live verified", `as_of` = snapshot date, and the gap `LIVE_REGISTRY_CHECK` (A3-H9). URL liveness (A3-C12) is replaced by the manifest-presence check. Missing region/class → `abstained` INSUFFICIENT_EVIDENCE; no snapshot → OFFLINE_NO_SNAPSHOT. `valid_until` = min(snapshot date + A3-C11 window).

**7–14B local model on an 8–12 GB GPU** (model chosen only after the smoke test, DOC2-overall §2.8):

| Aspect | Behaviour |
|---|---|
| Routing | all aliases (`small`, `mid`, `strong`) map to the one local model; `run.capability_downgrade=true` |
| Readers | off (`spawn_readers` disabled; one GPU); Large tasks run sequentially with the Medium caps ×1.5 |
| Extraction | two-step: free extraction with a one-line rationale → separate format call against the flat `propose_candidate` schema; JSON failures count against the 2 located repairs |
| Role-claim agreement | k=3 sampling kept (C19: small models are ~25% less self-consistent); verbalized confidence never used (C19: smaller models more confident yet less accurate) |
| Reviewer | same local family → `run.reviewer_same_family=true`; option: MiniCheck-class ≤1B checker as V5 (C19); otherwise judgment findings go straight to humans |
| What degrades | recall@target and decisive-evidence extraction drop; more unranked leads and open items; latency up. Expected abstention rise: Proposed planning figure +10–25 points on Arm A (to be measured; no public figure) |
| What must not degrade | fabricated-vendor, false-authorized-role and false-merge rates stay 0 — they are code gates, not model skills |
| Model server down | `error` MODEL_UNAVAILABLE; never cloud fallback |

**Suite-wide local-model rules (DOC2-overall v1.3 §2.15 E).**
1. No confidence band ever comes from a local model's verbalised confidence (C19); bands come from code (A3-H10 basis, MULTI_SOURCE vs REGISTRY match, k=3 agreement).
2. Only local-safe schemas go to the local model (no nested `$ref`, no `prefixItems`, no `anyOf` beside `properties`, min/max on integers only); `propose_candidate` is already flat; the full schema is re-validated in code after the format step.
3. Long inputs are chunked by page section (≤4k tokens of cleaned page text per call; directory PDFs per page); no call exceeds the profile's `max_context` (C14: up to 59% loss on >64K-token inputs).
4. The `checker` alias is available for V5 checks; the reviewer stays on a different provider/family from `strong` in cloud, and `run.reviewer_same_family` records any deviation.

Private `llm` service = llama.cpp `llama-server` with llguidance (§2.15 D); smoke-test shortlist per CR-overall-15, chosen only after the GPU test.

**Parity report** (deployment.compare_runs): P@10, recall@target, decisive-evidence extraction, identity precision, abstention rate, per-item agreement, p50/p95 latency vs the cloud run on Arm A dev + held-out.

---

## §S.12 — Stack Additions & Decisions

### Data sources (rigorous table; every row is a `sources.yaml` entry; opened 26 Nov 2026 unless marked)

Reliability rank: 1 = issuing authority or the maker's own channel (can confer identity or AUTHORIZED role); 2 = authoritative but self-declared fields (e.g. SAM NAICS) or project documents; 3 = discovery signal only (never identity); 4 = hint only (never evidence).

| # | Source | What it provides | Access | Key / auth | Rate limits | Licence & terms (automation allowed?) | storage_allowed | benchmark_allowed | Coverage & freshness | Offline snapshot | Step that uses it | Rank |
|---|---|---|---|---|---|---| --- | --- |---|---|---|---|
| 1 | Project vendor lists (Amber documents) | prior bidders, approved/incumbent lists | document store | scope | — | project-confidential; never sent to search | snapshot | yes (synthetic projects only) | per project | yes | seed (PROJECT_LIST) | 2 |
| 2 | SAM.gov Entity Management API (v3/v4) — optional cloud adapter only | legal name, UEI, physical/mailing address, NAICS/PSC, business types, `registrationStatus` A/E, POC names (public tier) | REST API | personal SAM.gov API key | 10/day (non-federal, no role); 1,000/day with a role or system account | API use permitted; SAM.gov terms prohibit automated scraping of the website; D&B Open Data name/address fields need written attribution, not bulk; FOUO/Sensitive fields not available to non-federal users → **API yes, scraping no** | snapshot (via #3) | yes | entities registered for federal awards only (many private-sector subs absent → coverage note); live | via #3 | `registry_lookup` (identity, REGISTRY_FEDERAL) | 1 identity / 2 NAICS |
| 3 | SAM public monthly entity extract (Entity Extracts API) — **default path** (DOC2-overall v1.3 §2.15 G, CR-overall-38) | same public fields, bulk. The daily public Exclusions file sits in the same shared snapshot but is prequal's (exclusion checks are out of our scope, A3-H5) | ZIP (.dat), ASCII or UTF-8 | same key | counts against the daily limit; public extract monthly (first Sunday) | as #2; public extracts only for non-federal users | snapshot | yes | monthly | **yes** (primary offline identity file) | `query_dataset` | 1 / 2 |
| 4 | GLEIF API | LEI records: legal name, legal/HQ address, registration authority ID, status; Level 2 parent relationships | REST (JSON:API) | none ("free of charge and does not require registration", GLEIF 2017) | not published on the pages opened → client cap 1 req/s (Config) | CC0 1.0; no-endorsement condition; access only via the Access Service; GLEIF may suspend abusive use → **yes** | snapshot | yes (CC0; committable, §2.15 G) | LEI holders only (larger firms, finance-active entities; few small subcontractors); live | via #5 | `registry_lookup` (identity, parent links) | 1 |
| 5 | GLEIF Golden Copy files | full Level 1 LEI data | XML / CSV / JSON download | none observed | — | CC0 (as #4) | snapshot | yes (committable) | 3 publications daily (02:00, 10:00, 18:00 UTC) | **yes** (US subset) | `query_dataset` | 1 |
| 6 | Virginia DPOR regulant lists (Board for Contractors) | Class A/B/C contractor licence records (licence no., name, class; field list from file header — Arya documents) | tab-delimited .txt download | none | — | free in electronic form; no reuse terms stated on the page → treated as public records (Proposed; Arya confirms the Commonwealth web policy) → **download yes** | snapshot | yes | VA licensed contractors; every 5 business days; no phone numbers | **yes** | `query_dataset` (REGISTRY_LICENCE) | 1 (record exists) |
| 7 | California CSLB License Master / Personnel / Workers' Comp lists | licence no., business name, address, phone, status, issue/expiry, classifications, bond, WC | CSV / XLS download | none | — | free; CSLB warns status can change at any time and points to Instant License Check; emails withheld (B&P Code §27) → **download yes** | snapshot | yes | renewed or renewable licences (cancelled/revoked excluded); "current as of" date per file | **yes** | `query_dataset` | 1 (record exists) |
| 7b | Texas TDLR and Florida DBPR licence files (via prequal snapshot) | licence holder records (electrical, A/C) | bulk files | none | — | terms recorded by prequal (DOC2-overall v1.3 §2.15 G, CR-overall-44; not opened in this doc) | snapshot (shared with prequal) | yes | TX, FL licensees; TDLR refreshed daily | **yes** | `query_dataset` (REGISTRY_LICENCE) | 1 (record exists) |
| 8 | Virginia SCC Clerk's Office entity data | corporations, LLCs, LPs | weekly FTP bulk | Bulk Sales License Agreement | — | $1,000/month, prepaid, licence agreement → **no** (`automated_allowed=false`) | none | no | VA entities; weekly | only if licensed | human lookup → `human` evidence | 1 if attached |
| 9 | Other state SoS business registers (e.g. TX, OH, AZ, GA for DC regions) | entity name, number, status, registered agent | web search UI; some sell bulk | varies | varies | **per state, unreviewed** → `automated_allowed=false` until Arya records the terms row | none until reviewed | no | varies | per state | human lookup | 1 if attached |
| 10 | OpenCorporates | normalized multi-jurisdiction company records, inactive flag | API / bulk | API key | per plan | free only for "Permitted Users" (journalists, NGOs, academics); corporations need a paid contract; ODbL share-alike; scraping prohibited; visible attribution → **no** without a contract | none | no (rejected in default build, §2.15 G) | broad; varies by register | no | none in v1 (ID format only) | — |
| 11 | SEC EDGAR (`company_tickers.json`, submissions API) | CIK ↔ ticker ↔ conformed name; filer addresses | JSON files / REST | none; declared User-Agent (configured by the deployment owner, generic client name) | ≤10 requests/s fair access | free public data → **yes** | snapshot | yes (committable, §2.15 G) | SEC registrants only (useful for listed makers); updated periodically, accuracy not guaranteed by SEC | **yes** (tickers file) | `registry_lookup` (maker identity, SEC_CIK) | 1 for makers |
| 12 | USAspending.gov API v2 | federal awards: recipient name, recipient UEI, NAICS/PSC, place of performance | REST (+ bulk downloads) | none shown in official tutorial examples | not stated on pages opened → client cap 1 req/s (Config) | US federal data published under the DATA Act; public-domain presumption (17 U.S.C. §105) → **yes** | snapshot | yes | federal awards only; frequent updates | **yes** (recipient subset) | `query_dataset` / `registry_lookup` (AWARD_NOTICE; UEI links to #2) | 2 (past award ≠ quality) |
| 13 | Overture Maps places theme | business POIs: names, taxonomy category, address, website, phone, existence confidence 0–1, sources | Parquet on S3/Azure; DuckDB bbox query; `overturemaps` CLI | none | — | CDLA-Permissive-2.0 or Apache-2.0 per source; no OSM/ODbL data; attribution page → **yes** (personal emails/phones dropped, A3-H7) | snapshot | yes (with attribution) | global; monthly releases | **yes** (bbox subsets) | `query_dataset` (OPEN_POI_DATASET, discovery) | 3 |
| 14 | Maker dealer / distributor / rep locator pages | dealer and rep names, territories, sometimes addresses | HTML; often JS-rendered or backed by a private API | none | per site | **per maker, unreviewed** → `automated_allowed=false` by default; robots.txt checked when allowed; JS/private-API locators are captured by a human into the snapshot (no headless scraping, no calling undocumented APIs) | none by default; snapshot only by human capture with terms checked | no unless terms allow | per maker; changes without notice | **yes** (human capture with hash) | `list_channel_pages` + `fetch_page` (MAKER_CHANNEL) | 1 for AUTHORIZED role |
| 15 | Trade-association member directories (NECA, IEC, ABC, AGC chapters) | member firms by chapter/region | HTML | some member-only | per site | terms pages not located in public search → **no** until reviewed; human capture | none | no | chapter-dependent | yes (human capture) | discovery (TRADE_DIRECTORY) | 3 |
| 16 | Company websites | self-described trades, products, service areas, branch addresses | HTML | none | 1 req/s per host (Config) | per site; robots.txt honoured; fetched only when linked from a rank-1 record | snapshot of the evidence page only, if terms allow | no by default | live | yes | `fetch_page` (COMPANY_SITE, claimed) | 3 |
| 17 | Brave Search API ("Search" plan) — shared SearchProvider cloud adapter | ranked URLs + titles for open-web queries | REST | API key | 50 QPS; $5 per 1,000 requests; $5 monthly credit | ToS §3(b)(i) bars storing/caching results beyond transient working storage; §3(b)(xiii) bars using results to evaluate/benchmark AI; no redistribution → **live hints only**: hits are transient, eval never uses Brave output, the gold list is built from direct channels | transient | **false** | web-scale; live | **no** (by terms) | `search_web` (ONLINE only) | 4 |
| 18 | Census Bureau Gazetteer files 2026 | ZCTA, places, counties, states: GEOID, NAME, ALAND/AWATER, INTPTLAT/INTPTLONG (internal point) | text download | none | — | US government work (17 U.S.C. §105); Census asks to be cited as source → **yes** | snapshot | yes | US; annual (2026 files, revised Sep 2026) | **yes** | `geocode` | 1 (for geography) |
| 19 | GeoNames postal-code dump | postal code → place, admin codes, lat/long | text download | none | — | CC BY (attribution to GeoNames); commercial use allowed → **yes** | snapshot | yes (attribution) | global, variable quality | **yes** | `geocode` (non-US, Should) | 2 |

Every row is a `sources.yaml` entry carrying `terms_url`, `terms_checked_at` (26 Nov 2026 for rows opened here), `automation_allowed`, `storage_allowed`, `benchmark_allowed` and `attribution` (§2.15 B); the SearchProvider and FetchProvider adapters enforce them in code (transient sources never enter a snapshot; `benchmark_allowed=false` sources are excluded from eval). Rows 9, 14 and 15 stay `automation_allowed=false` until a terms review is recorded; for maker sites §2.15 G (CR-overall-40) records that at least one major maker's terms forbid robots and AI/ML use: these are per-site facts that cannot be settled once for all sites (see §S.14).

### Libraries and repos (licence from PyPI metadata; latest release date as the maintenance signal — GitHub API was not reachable from this session)

| Package | Use here | Licence | Latest release | Decision |
|---|---|---|---|---|
| rapidfuzz | `token_set_ratio` name matching | MIT | 3.14.6 (2026-08) | **Chosen** (already in stack) |
| trafilatura | HTML → clean text for evidence | Apache-2.0 | 2.4.0 (2026-11) | **Chosen** (locked ≥1.8, CR-overall-05) |
| httpx | FetchProvider HTTP client | BSD-3-Clause | 0.28.1 (2024-12) | **Chosen** (in stack) |
| protego | robots.txt parsing (Scrapy's parser) | BSD-3-Clause | 0.7.0 (2026-09) | **Chosen** over stdlib `urllib.robotparser` for parity with product_discovery's crawler rules (Proposed; either works) |
| usaddress | parse US address strings → postal code, street (CRF model, small) | MIT | 0.5.16 (2025-08) | **Chosen** for `address_text` parsing |
| overturemaps (+ DuckDB) | download bbox subsets of places | MIT | 2.1.1 (2026-11) | **Chosen** for snapshot build only (not at runtime) |
| splink (+ DuckDB backend) | Fellegi–Sunter match probability over name, postal code, street, domain, phone | MIT | 5.0.0 (2026-09) | **Chosen** (locked, CR-overall-07). Used for blocking and as a scored corroboration signal; merges still follow the deterministic pair rules (§S.6) and never happen on probability alone |
| dedupe | active-learning dedup | MIT | 3.0.3 (2024-08) | Rejected: needs interactive labelling; opaque to audit |
| recordlinkage | classic linkage toolkit | BSD-3-Clause | 0.16 (2023-07) | Rejected: stale releases; Splink is the locked choice |
| cleanco | legal-suffix stripping | MIT | 2.3 (2024-05; low activity) | **Chosen** (locked, CR-overall-07), vendor-pinned; our `legal_suffixes.yaml` (shared with prequal) takes precedence |
| pgeocode | postal geocoding over GeoNames | BSD | 0.5.0 (2024-04) | Rejected: downloads GeoNames at runtime (egress); we load the dump at build time instead |
| postal (libpostal bindings) | global address parsing | MIT | 1.1.11 (2025-10) | Optional (CR-overall-07), off in the private image: model data ~1.8–2.2 GB (libpostal README) |
| warcio | WARC 1.1 snapshot read/write with digests | Apache-2.0 | (locked, CR-overall-05; version pinned in DOC3) | **Chosen** for OFFLINE_SNAPSHOT pages |
| Nominatim (self-hosted) | geocoding | GPL data stack | — | **Rejected** (CR-overall-03/-07); registry addresses + postal centroids instead |

### Decisions

```
Decision: Identity sources
  Chosen: SAM public extract + Entity API (role key) for UEI-registered entities; GLEIF API +
          Golden Copy for LEI holders and parent links; DPOR / CSLB lists for licence records;
          SEC EDGAR for listed makers; USAspending for award-linked UEIs; human lookups for
          other SoS registers. Identifier scheme for SoS identity: lower-case
          {country}_{subdivision} + company number (OpenCorporates-style format only).
  SAM path: offline-first — monthly Public Entity Extract snapshotted (the daily Exclusions
          file shares the snapshot but is prequal's); live Entity API is an optional cloud adapter
          (10 requests/day without a SAM role, 1,000 with one; Sohan applies for a role) —
          DOC2-overall v1.3 §2.15 G, CR-overall-38.
  GLEIF: CC0, committable to the public repo (CR-overall-41).
  Rejected: OpenCorporates in the default build (paid, internal-use licence; CR-overall-41;
          also: corporations are not Permitted Users, ODbL share-alike, scraping banned);
          Virginia SCC bulk ($1,000/month licence); scraping SAM.gov web UI (SAM terms).

Decision: Discovery channels (data-center electrical / mechanical)
  Chosen: maker locators (human-captured unless terms allow automation); licence lists by
          class (§S.6 map); SAM extract by NAICS + state; USAspending recipients by NAICS +
          place of performance; Overture places inside the radius bbox; association
          directories by human capture; open web via SearchProvider (ONLINE only, rank 4).
  Rejected: headless-browser scraping of JS locators and calling undocumented locator
          APIs (terms risk, fragility) → human snapshot by Arya.

Decision: SearchProvider (shared with product_discovery — same interface and adapter)
  Chosen: Brave Search API adapter for ONLINE runs (product_discovery §S.12 choice) with
          transient-use rules from its ToS; OfflineSnapshotSearch (SQLite FTS5) for
          OFFLINE_SNAPSHOT and all eval.
  Rejected: provider-side web search inside a model turn (provider-specific; team has no
          Claude API; bypasses FetchReceipts and egress log; breaks A9 parity and local
          models). Tavily kept as the alternative adapter (its terms restrict publishing
          performance analysis of the service and using output to build competing models;
          no explicit caching ban). OpenRouter's web plugin is allowed only as another cloud
          SearchProvider behind the same terms gate (CR-overall-22). Every adapter carries
          storage_allowed / benchmark_allowed; Brave = transient + benchmark_allowed=false.

Decision: Geocoding / radius (offline only)
  Chosen: Census Gazetteer 2026 (ZCTA → INTPTLAT/INTPTLONG; precision_km = sqrt(ALAND/π)/1000);
          places and counties as fallback; states for jurisdiction mode; GeoNames postal dump
          for non-US (Should); haversine in code.
  Rejected: online geocoders (egress, private mode, usage policies); libpostal (size).

Decision: Name matching and resolution
  Chosen: Splink on DuckDB (match probability, blocking) + cleanco + rapidfuzz token_set_ratio
          + our legal-suffix YAML + deterministic pair rules (§S.6) — locked, CR-overall-07.
  Rejected: dedupe (interactive labelling), recordlinkage (stale), self-hosted Nominatim (GPL).

Decision: Fetch receipts (C23)
  Chosen: shared FetchReceipt (§2.15 A) written by FetchProvider + local FetchReceiptSeal
          (stdlib hmac, key from env); verifier checks receipt presence, run binding and HMAC.
  Rejected: trusting model-reported URLs or snippets (Rao et al. 2026: 3–13% of agent
          citation URLs never existed).

Decision: Page text
  Chosen: httpx + trafilatura (HTML); pdfplumber for PDF directories (in stack).
```

---

## §S.13 — Reconciliation With Teammate Design

| Arya's design | This doc | Why |
|---|---|---|
| Scope, never-does list, no contact tool | Kept in intent; added "never open bid documents" and "never build gold from search-API output" | Confidentiality; Brave terms |
| Rules A3-H1..H9, A3-C1..C4 | Kept with IDs; added H10–H18 (fetch-then-verify, snippets, terms, egress, absence, quality lint, fetch receipts, follow-up return, jurisdiction mode) and C5–C13 (thresholds, budgets, bands, ties, validity, liveness, search pacing) | Make DOC1 F10 acceptance criteria, G6 D7 and C23 enforceable |
| Tools `vendor_discovery.find`, `resolve_entity` | `find_vendors`, `resolve_entity`, `recheck_entities` | Locked naming (DOC2-overall §2.13) |
| Status OK/PARTIAL/INSUFFICIENT_EVIDENCE/NEEDS_HUMAN/BLOCKED/ERROR | complete/partial/abstained/needs_human/blocked/error | DOC2-overall §2.5 |
| `evidence_gaps` payload | `evidence_gap_forwarded` findings, read by prequal via `finding_ids` | Prequal's strict task has no gap field |
| Identity statuses, role labels, DISTRIBUTOR_UNVERIFIED | Kept; added MANUFACTURER_REP, SERVICE_PROVIDER | Reps are a common channel for DC electrical gear [Proposed] |
| Rank = weighted sum, parts printed | Default lexicographic printed sort key; weighted sum as Config | No weights to tune; fully explainable |
| A3-C1 band on match probability (0.5–0.9 example) | Token-set ratio band 0.80–0.92 + corroborating field | Aligns with G6 D7 and prequal PQC-01 (0.92); flagged as team default, tune on dev |
| A3-C3 example "3 within 100 km" | K=3, default radius 100 km (v1.0 had 160 km; changed back to Arya's value) | No public default; keep the owner's example |
| company_id per legal entity, redirects | Minted only for registry-matched entities, deterministic from primary identifier; CompanyRedirect one-to-many (CR-01 accepted) | Stable IDs for staleness; no IDs for unverified leads |
| OpenCorporates as identity source | ID format kept; data source off unless a contract exists | Terms (Permitted Users, ODbL, scraping ban) |
| Context passing to prequal (company_id, legal name, identifiers, role, identity, gaps, need, evidence) | Sent as `prequal.assess_vendors` task + `finding_ids` for the rest | Prequal input is strict |
| Sohan: prequal asks discovery for candidates | Accepted (§2.4 v1.1 row); return is a follow-up run | Avoid same-run cycle |

---

## §S.14 — Open Questions

### Change requests

CR-vendor_discovery-01, -02 and -03 were **accepted** in DOC2-overall v1.1 §2.13 and are applied in this text: CompanyRedirect and identity tables (§S.6), the two handoff rows (§S.7), TERMS_RESTRICTED (A3-H12, §S.4). The original blocks are kept below for traceability.

```
CR-vendor_discovery-01 (ACCEPTED v1.1)
Change: CompanyRedirect(old_company_id, new_company_id, kind merge|split, decision_id, at)
        replaces Company.redirect_to; Company gains legal_form, identity_status,
        entity_status, status_observed_at; new tables CompanyIdentifier, CompanyAlias,
        CompanySite, CompanyLink.
Affects: DOC2-overall §2.6; prequal, bid_leveling, product_discovery
```

```
CR-vendor_discovery-02 (ACCEPTED v1.1)
Change: Handoff rows prequal → vendor_discovery.find_vendors and bid_leveling/coordinator →
        vendor_discovery.resolve_entity.
Affects: DOC2-overall §2.4; prequal, bid_leveling
```

```
CR-vendor_discovery-03 (ACCEPTED v1.1)
Change: Error code TERMS_RESTRICTED (per source, non-blocking).
Affects: DOC2-overall §2.5; product_discovery
```

```
CR-vendor_discovery-04 (v1.2) — Accepted in DOC2-overall v1.3 §2.15 (as domain.vendor_discovery.* events)
Change: Register two specialist RunEvent kinds for the console: vd.channel_stats {channel,
        source_id, queried, fetched, proposed, kept, ranked, terms_restricted, unavailable}
        and vd.candidate_verdict {candidate_id, kept, reason_code, cluster_id}.
Reason: The channel funnel and candidate verdicts cannot be derived reliably from tool.call
        events alone (§2.14 rule 1: no view infers state the backend did not record).
Affects: DOC2-overall §2.14 event table; console (Track A)
```

```
CR-vendor_discovery-05 (v1.1) — Accepted in DOC2-overall v1.3 §2.15 (shared FetchReceipt, §2.15 A)
Change: Add FetchReceipt(fetch_receipt_id, run_id, request_id, source_id, url, final_url,
        http_status, retrieved_at, content_hash, bytes, robots_decision, snapshot_page_id?,
        hmac) to §2.6 and an optional evidence.fetch_receipt_id field.
Reason: C23 (code-written tool receipts; URL hallucination) — a shared mechanism for
        product_discovery, lead_time evidence fetches and vendor_discovery.
Affects: DOC2-overall §2.5 evidence, §2.6; product_discovery, lead_time
```

### Counterpart changes needed (status after the v1.1.1 propagation pass)

1. DOC2-vendor_prequalification `VendorRef.registry_refs[]`, empty `document_ids[]`, Received-row wording, PQ-HO-2 Sent row and J10 — **resolved** in prequal v1.1 (we now send its `{"vendors":[VendorRef…]}` shape).
2. DOC2-product_discovery `destination_region` free text — **resolved** by the `Region` type (§2.15 A). Its Brave [VERIFY] — **resolved** by §2.15 B (transient, benchmark_allowed=false). Remaining for the lead: product_discovery §S.6 cross-walk table still names our field `product_class_code`; it is `need.equipment_class` (coarse lower_snake).
3. DOC2-bid_leveling BL-HO-5 → `resolve_entity` — **resolved** in bid_leveling v1.1; its `records[]` fields (incl. `record_ref`, `phone_business?`) match ours exactly.
4. DOC2-schedule_delivery_risk SR-HO-5 → `find_vendors` — field set matches (`spec_section`, `requirement_set_id`, `equipment_class`, `trade_code`, region). Remaining: its §S.2 still says our `need.equipment_class` is "upper-case"; with §2.15 A both use the coarse lower_snake enum.
5. DOC2-lead_time_prediction LT-HO-2 — target tool `vendor_discovery.find_vendors` now named in our §S.7; fields match.

### Open / [VERIFY] (remaining, with reason and fallback)

- [VERIFY] Per-state SoS terms (row 9), per-maker locator terms (row 14), association directory terms (row 15). Reason: per-site facts; terms pages for NECA etc. were not found by public search. Fallback: `automated_allowed=false` + human capture; Arya records each terms row before any automation.
- [VERIFY] GLEIF API and USAspending rate limits are not published on the pages opened. Fallback: client cap 1 req/s (Config) and offline bulk files (Golden Copy, recipient subset).
- [VERIFY] NAICS/MasterFormat entries marked "not opened" or [Proposed] in §S.6 (423610 title, 335999 for UPS, 236220, C-36, section numbers). Fallback: config map reviewed by Arya; a wrong code reduces recall only, never creates an entity.
- [Open] Arya: choose the 3–4 Arm B data-center regions and 2–3 makers per class (input to the snapshot; does not block DOC3).

### Revision log v1.1 (26–27 Nov 2026; includes v1.2 console addendum)

**Changed and why**
- Header: v1.1, conforms to DOC2-overall v1.2; locked naming (id, prefix, folder, server).
- §S.2: `equipment_class` aligned to product_discovery's enum (was `product_class_code` with different codes); added `spec_section`, `requirement_set_id`, `maker_entity_text`, `maker_domain`, `region_code` anchor, `context.*` (requested_by, criteria_set_id, size_band, need_by_date) so every inbound handoff in §2.4 v1.1 maps onto the schema; `record_ref` in resolve_entity; new finding types (`entity_resolved`, `match_candidates`, `entity_status_changed`, `url_not_live`, `terms_restricted_source`); example fixed to shared registries (evidence tier/side, open_item reason codes, VD-HO-1) and to the exact `prequal.assess_vendors` schema.
- §S.3: `query_dataset` tool; FetchReceipt in `fetch_page`; C23 no-memory-proposal rule; provider-agnostic rule (no Claude/Anthropic features); A9 process metrics and decision rule (C18).
- §S.4: invariants for receipts, URL liveness, transient search hits; A3-H12 now TERMS_RESTRICTED + HUMAN_LOOKUP_REQUIRED; new A3-H16–H18, A3-C12–C13; thresholds relabelled honestly (team defaults, no public basis).
- §S.5: Mermaid rewritten (quoted labels, every branch reconnected, follow-up branch, jurisdiction mode, TERMS_RESTRICTED, SOURCE_UNAVAILABLE); console subsection (v1.2).
- §S.6: evidence tier/side mapping, reason-code and HumanDecision-kind usage, FitBasis enum, FetchReceipt, CompanyRedirect with `decision_id`, verified licence-class / NAICS map.
- §S.7: split into Received/Sent with exact field mapping; prequal return as follow-up run (fixes a same-run cycle prequal → vendor_discovery → prequal).
- §S.8: per-step role routing, call/token estimates per size, reviewer on a different family, cost as estimates.
- §S.9: 11 new edge cases. §S.10: metric formulas, URL validity, decisive-evidence and notability slices (C23), split sizes per arm, planted-issue counts per split, gold built only from direct channels. §S.11: snapshot contents, OFFLINE behaviour, 7–14B behaviour (capability_downgrade, reviewer_same_family, abstention, MODEL_UNAVAILABLE).
- §S.12: 19-row data-source table with terms opened; library table; Brave/Tavily terms; SAM scraping ban and D&B attribution; GLEIF no-registration; Census and GeoNames licences.

**[VERIFY]/[TODO] resolved**: OpenCorporates terms (re-opened); GLEIF registration (none) and licence; SAM limits, public fields, extracts, scraping ban; Census Gazetteer columns and status; GeoNames licence (CC BY); VA DPOR and CA CSLB class codes; NAICS 238210/238220/335311/335312/335313/333415; libpostal size; Virginia SCC bulk terms; search provider terms (Brave, Tavily); LIT-QUESTION answered by C23; prequal field match (done, with counterpart changes); TODO "Arm B regions" moved to Open (input, not a doc gap).
**Remaining**: the three [VERIFY] items above (14 [VERIFY] + 2 [TODO] in v1.0 → 3 [VERIFY] + 0 [TODO]), each with reason and fallback.
**Counterpart changes needed**: the v1.1 list (superseded by the v1.1.1 status list above). **New CRs**: CR-vendor_discovery-04 (console events), CR-vendor_discovery-05 (FetchReceipt).


### Revision log v1.1.1 (propagation, 27 Nov 2026)

- Header → Version 1.1.1 · 27 Nov 2026 · conforms to DOC2-overall v1.3.
- **Prequal fix:** VD-HO-1 task is now `{"vendors":[VendorRef…]}` (company_id, legal_name, legal_form, registry_refs[] incl. LICENCE, uei?, lei?, identity_status, entity_status, role, role_basis, gap_finding_ids[]); coordinator completes criteria_set_id/hash, document_ids, as_of_date; `context.criteria_set_id` removed. `need.size_band` added (USD band enum, echo only, egress-blocked); `context.size_band` removed. §S.7 prequal → vendor_discovery row marked `mode: follow_up` (PQ-HO-2); A3-H17 rewritten: VD-HO-1 runs same-run **inside** that child run, never a second follow-up; Mermaid branch and §S.9 row updated.
- **schedule_risk fix:** confirmed optional `need.spec_section` and `need.requirement_set_id`; §S.7 row names SR-HO-5 and `vendor_discovery.find_vendors`.
- **lead_time fix:** §S.7 row names LT-HO-2 → `vendor_discovery.find_vendors`; fields mapped (equipment_class, ship_to_region as Region).
- **Shared types (§2.15 A):** `region.anchor` is `Region` {postal_code?, iso_3166_2?, country}; place-name and free-text variants removed; `region.anchor_point` optional; jurisdiction mode keyed on iso_3166_2-only (A3-H18, Mermaid). `equipment_class` → coarse lower_snake enum incl. `ats`, `crah` (map rows added, Proposed codes). `subject_key` on findings (example + values note). FetchReceipt now the shared locked type; our HMAC moved to a local `FetchReceiptSeal` side table. Fetched pages get `WEB-` document IDs (tool output, example). No price-bearing blobs in this specialist (no `data_class=price` needed).
- **Registries (§2.15 B):** §S.12 source table gained `storage_allowed` and `benchmark_allowed` columns (Brave = transient / false) plus the sources.yaml terms fields; TX TDLR / FL DBPR row added as a shared prequal snapshot.
- **R4 (§2.15 G):** SAM offline-first (Public Entity Extract default; Exclusions file shared but prequal's; live API optional; 10/day without role); OpenCorporates rejected in the default build; GLEIF CC0 committable; maker sites default no-automation (CR-overall-40).
- **Stack (§2.15 D):** Splink on DuckDB + cleanco now chosen (were rejected / not a dependency); warcio WARC 1.1 snapshots; trafilatura ≥1.8; libpostal optional; Nominatim rejected; telemetry off for build-time tools; OpenRouter web plugin allowed only behind the terms gate. No LiteLLM or Bespoke-MiniCheck-7B references exist.
- **Suite rules (§2.15 E):** added to §S.11 (no local verbalised confidence, local-safe schemas, chunking, checker + reviewer family); `checker` row in §S.8 (MiniCheck-Flan-T5-Large default).
- **Console (§2.15 C):** events renamed `domain.vendor_discovery.channel_stats` / `.candidate_verdict`; registry-call `tool.call` fields and `producing_step_ids[]` referenced; handoff gate wording aligned.
- CR-vendor_discovery-04 and -05 marked accepted in v1.3 §2.15. Counterpart list re-statused (most resolved; two wording leftovers remain in product_discovery §S.6 and schedule_risk §S.2).

---

## §S.15 — Sources

Opened 26 Nov 2026 (this revision):
- SAM.gov Entity Management API (limits 10/1,000 per day; public vs FOUO fields; extract ≤1M; `registrationStatus`; NAICS params): https://open.gsa.gov/api/entity-api/
- SAM.gov Entity Extracts API (public monthly extract; formats; non-federal access): https://open.gsa.gov/api/sam-entity-extracts-api/
- SAM.gov Terms of Use (automated scraping prohibited; D&B Open Data attribution): https://www.sam.gov/about/terms-of-use
- GLEIF LEI Data Terms of Use (CC0; free Access Service; no endorsement; access only via the service): https://www.gleif.org/en/meta/lei-data-terms-of-use
- GLEIF API page (fuzzy search; parent/child relationships): https://www.gleif.org/en/lei-data/gleif-api
- GLEIF blog on the LEI look-up API (free, no registration; 200 records per request): https://www.gleif.org/en/newsroom/blog/lei-look-up-api-gleif-answers-financial-industry-calls-to-enable-faster-customized-and-automated-access-to-the-legal-entity-identifier-data-pool
- GLEIF Golden Copy (three daily publications; XML/CSV/JSON; Level 1): https://www.gleif.org/en/lei-data/gleif-golden-copy
- OpenCorporates Terms of Use: https://opencorporates.com/terms-of-use-2/
- Virginia SCC Clerk's Office data purchase: https://appspre.scc.virginia.gov/clk/purch.aspx
- Virginia DPOR regulant lists: https://www.dpor.virginia.gov/RegulantLists
- Virginia DPOR classifications and specialties (ELE, HVA, PLB, REF, SPR, FSP, FAS, ESC, CBC): https://www.dpor.virginia.gov/sites/default/files/Records%20and%20Documents/Regulant%20List/VA%20Contractors%20Classifications%20&%20Specialties.pdf
- CSLB licensing classifications (A, B, C-4, C-7, C-10, C-16, C-20, C-38, C-43): https://www.cslb.ca.gov/About_us/Library/Licensing_Classifications/
- CSLB data portal contractor lists: https://www.cslb.ca.gov/OnlineServices/DataPortal/ContractorList.aspx
- 2022 NAICS Manual (Census): https://www.census.gov/naics/reference_files_tools/2022_NAICS_Manual.pdf
- Census Gazetteer files 2026: https://www.census.gov/geographies/reference-files/time-series/geo/gazetteer-files.html
- Census Gazetteer record layouts: https://www.census.gov/programs-surveys/geography/technical-documentation/records-layout/gaz-record-layouts.html
- Census citation guidance: https://cdn.www.census.gov/about/policies/citation.html
- GeoNames export (CC BY; postal-code dump): http://www.geonames.org/export/
- SEC EDGAR access (10 req/s; User-Agent; company_tickers.json): https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data
- USAspending API docs and tutorial: https://api.usaspending.gov/docs/ · https://api.usaspending.gov/docs/intro-tutorial
- Overture Maps places guide (licences, fields, monthly releases): https://docs.overturemaps.org/guides/places
- Brave Search API plans and ToS: https://brave.com/search/api · https://api-dashboard.search.brave.com/terms-of-service
- Tavily terms: https://tavily.com/terms
- libpostal README (model size, MIT): https://raw.githubusercontent.com/openvenues/libpostal/master/README.md
- PyPI metadata (licence, latest release) for rapidfuzz, trafilatura, httpx, protego, usaddress, overturemaps, splink, dedupe, recordlinkage, cleanco, pgeocode, postal: https://pypi.org/
- 17 U.S.C. §105 (US government works not subject to copyright) — statutory basis for the public-domain presumption on Census and USAspending data.

Literature (Consensus notes, abstract-level; DOC2-overall §2.13 routing):
- C23 (/home/claude/research/consensus/C23_entity_hallucination_web_agents.md): WildHallucinations, Zhao et al. 2024 — https://consensus.app/papers/details/w:82a32471-2b98-4bd4-85f1-4c9575573a99/?utm_source=claude_desktop ; Tool Receipts, Basu 2026 — https://consensus.app/papers/details/w:8072b1c6-b24a-41e7-86dd-546c45351fd3/?utm_source=claude_desktop ; Rao et al. 2026 reference hallucinations and URL liveness — https://consensus.app/papers/details/w:52602b3d-172e-48ba-8499-bf7fd87f5d64/?utm_source=claude_desktop ; Deep Research Bench / RetroSearch, FutureSearch 2025 — https://consensus.app/papers/details/w:33d3d2cf-d644-44b3-a7b3-b88fd109b467/?utm_source=claude_desktop ; MIRAGE, Sakib et al. 2026 — https://consensus.app/papers/details/w:ddfb104f-e675-49bf-8cef-8d6984cb5f3f/?utm_source=claude_desktop ; Varga 2026 (weak, single author) — https://consensus.app/papers/details/w:605ce66d-5fc7-4251-9e3f-1d940bde90ba/?utm_source=claude_desktop
- C18 (/home/claude/research/consensus/C18_agentic_vs_pipeline_extraction.md): Kulkarni et al. 2026 — https://consensus.app/papers/details/w:74a1085c-cd56-47dd-b9e3-3c4205edb2dc/?utm_source=claude_desktop ; Zhang et al. 2026 behavioural controllability — https://consensus.app/papers/details/w:9bea87ad-e078-4493-ad7c-174483fd1b76/?utm_source=claude_desktop
- C19 (/home/claude/research/consensus/C19_small_model_verifiers.md): MiniCheck, Tang et al. 2024 — https://consensus.app/papers/details/w:991ecd09-97df-46a1-986e-19f38a7a78c2/?utm_source=claude_desktop ; Naik et al. 2026 — https://consensus.app/papers/details/w:2857a63a-a4f9-4fa7-88b6-30419c642b0a/?utm_source=claude_desktop ; Qazi et al. 2026 — https://consensus.app/papers/details/w:63fda7cb-88dc-4088-b5a0-2fde64b2a8a9/?utm_source=claude_desktop
- C03 (/home/claude/research/consensus/C03_citation_attribution.md): Onweller et al. 2026 (factual accuracy falls as tool calls scale).

Team research and designs:
- G6 §D7 (source registry; fetch-then-verify; 0.92 / 0.80–0.92): /home/claude/research/streams/G6_schedule_leadtime_discovery_prequal.md
- Synthesis v2 §2.3, §3.3, §3.5, §3.6, §4.6, §6: /home/claude/research/00_SYNTHESIS.md
- CiteCheck, arXiv 2605.27700 (hardest case: real entity, wrong attributes) — via G6 7.14
- Arya, Agent 3 design: /home/claude/kaya-specs/context/02_arya_design_product_leadtime_vendor.txt
- Sohan, prequal seam: /home/claude/kaya-specs/context/03_sohan_design_prequal_private_reviewer.txt
- DOC2-overall v1.3 §2.15 and context/PROPAGATION_BRIEF_v111.md, context/prop/vendor_discovery.md (v1.1.1 pass).
- Counterparts read: DOC2-vendor_prequalification, DOC2-product_discovery, DOC2-bid_leveling, DOC2-schedule_delivery_risk, DOC2-lead_time_prediction (v1.0 §S.2/§S.7); DOC1 v1.1 (F10, T2); DOC2-overall v1.2 (§2.2, §2.4, §2.5, §2.8, §2.13, §2.14); /home/claude/kaya-specs/context/CONSOLE_NOTE.md
