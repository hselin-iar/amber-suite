# DOC 2 (overall) — System & Technical Architecture

Project: Amber Specialist Suite · Version 1.3 · 27 Nov 2026 (v1.2: BYOK models, §2.14 operator console; v1.3: §2.15 second CR round) · Builds on DOC1 v1.1 (signed off) · v1.1 folds in the 30 change requests from the nine per-specialist DOC 2s (§2.13). Where §2.13 and an earlier section differ, §2.13 wins.
Scope: everything shared by the nine specialists. Each specialist's own architecture lives in `DOC2-<specialist>.md` and must not contradict this file. If it needs to, it raises a change request (§2.9).

## Table of Contents
- §2.1 — Architecture Overview
- §2.2 — Technology Stack Decisions
- §2.3 — The Specialist Pattern (Agentic Core, Deterministic Shell)
- §2.4 — Coordination: How the Nine Specialists Work Together
- §2.5 — Shared Contract (amber.handoff v1)
- §2.6 — Data Architecture
- §2.7 — API Design (MCP + HTTP)
- §2.8 — Deployment Profiles, Private Mode & Security
- §2.9 — Evaluation Architecture
- §2.10 — Clean Architecture & Engineering Principles
- §2.11 — Per-Specialist DOC 2 Template & Change Requests
- §2.12 — Open Questions & Known Risks
- §2.13 — v1.1 Amendments: Change Requests, Naming & Registries
- §2.14 — Operator Console: See, Interact, Audit, Visualise, Control
- §2.15 — v1.3 Amendments: Second CR Round, Scouting Reports & Locked Choices

---

## §2.1 — Architecture Overview

```
ARCHITECTURE STYLE: Modular monolith (one Python package, one repo, bounded contexts per
                    specialist) + a separate Next.js viewer.
RATIONALE: A 2-coder team on one codebase, with domains that are clearly separated but
           share one contract, one evidence layer and one store. Fowler's monolith-first
           rule applies: specialists are separable modules that can run as separate MCP
           servers, without the cost of microservices. Each specialist is a bounded
           context (DDD) with its own ubiquitous language (BL-*, SC-*, SR-*, ...)
           behind the shared contract.

LAYER DIAGRAM (Clean Architecture — dependencies point inward only):

  [Presentation]   MCP servers (one per specialist + suite)  | official `mcp` Python SDK
                   HTTP API (FastAPI, same schemas)          | scripts, eval, UI, private mode
                   Next.js evidence viewer (reads HTTP API)  | award-readiness screen
        ↓
  [Application]    Coordinator (task sizing, call plans, ledger, staleness, human gates)
                   Specialist use cases (one agent runner per specialist)
                   Eval harness use cases
        ↓
  [Domain]         Contract models (Pydantic), evidence/locator, verifier rules,
                   rule packs (BL/SC/SR/LT/PQ/...), taxonomies, unit/date/CPM maths
                   — no framework, no I/O, no LLM imports
        ↓
  [Infrastructure] LLM gateway (bring-your-own-key, provider-agnostic: OpenAI-compatible APIs, native adapters where needed, local OpenAI-compatible server), PDF/OCR/VLM adapters,
                   SQLite repositories, web fetch/search adapters, registry snapshot
                   loaders, MPXJ bridge, egress guard, structured logs
        ↓
  [Deployment]     uv + Docker; `docker compose up` (cloud) / `-f private.yml up` (private)
```

**Bounded contexts** (top-level folders scream the domain, not the framework; details in DOC3-overall):
`core/` (contract, evidence, verifier, store, coordinator, llm, tools, policy) ·
`specialists/bid_leveling/` · `specialists/compliance/` · `specialists/schedule_risk/` ·
`specialists/lead_time/` · `specialists/prequal/` · `specialists/product_discovery/` ·
`specialists/vendor_discovery/` · `specialists/reviewer/` · `deployment/` (private-mode
gateway and profiles) · `generator/` · `eval/` · `servers/` · `ui/`.

---

## §2.2 — Technology Stack Decisions

Each decision follows "boring technology, matched to team skill, behind an interface" (Stack Decision Guide §12; Dependency Inversion).

```
Decision: Language & environment
  Chosen: Python 3.12, uv (lockfile), ruff (lint+format), pyright strict
  Reason: Best PDF, OCR, CPM and data libraries; both coders use it; uv gives
          reproducible one-command setup (brief: "easy to run").
  Alternatives: TypeScript MCP servers — weaker PDF/table/CPM ecosystem; Poetry — slower,
          less reproducible.
  Trade-offs: Two languages (Python + TS UI).  Migration risk: Low.

Decision: Contract & validation
  Chosen: Pydantic v2 models as the single source of truth → generated JSON Schema
          (2020-12) for MCP inputSchema/outputSchema, HTTP OpenAPI, UI types
          (json-schema-to-typescript) and CI golden fixtures.
  Reason: One definition, many surfaces — prevents drift between MCP, HTTP and UI.
  Alternatives: hand-written JSON Schema — drifts; protobuf — poor fit for MCP.
  Migration risk: Low.

Decision: Agent tool surface
  Chosen: Official `mcp` Python SDK v2 (`MCPServer` class; spec 2026-07-28; v1.3), one server per specialist
          plus a `suite` server; target the newest SDK revision available (research
          reported MCP 2026-07-28 — verify at build time) with fallback for 2025-11-25
          callers (strip outputSchema on older negotiated versions).
  Reason: Amber is Claude-based; MCP is the native tool protocol; the brief names MCP.
  Alternatives: A2A — designed for agents across organisational boundaries, not needed
          with one caller (optional static Agent Card later); custom JSON-RPC — no benefit.
  Trade-offs: Client support for outputSchema/elicitation is uneven → always duplicate
          JSON as text; human questions live in open_items.  Migration risk: Medium.

Decision: HTTP API
  Chosen: FastAPI exposing the same tools as POST /v1/{specialist}/{tool} plus read
          endpoints (§2.7).
  Reason: Scripts, eval harness, UI and non-MCP callers; free OpenAPI from Pydantic.
  Alternatives: Litestar — smaller ecosystem; Flask — no typing.  Migration risk: Low.

Decision: Agent loop
  Chosen: Our own thin, provider-agnostic tool-use loop in core/agent (≈300 LOC):
          plan → call tool → observe → repeat, with hard budgets, step logging, located
          repair and a pipeline mode (same tools, fixed order) for ablation A9.
  Reason: Bet B needs full control: identical tools in agentic and pipeline modes,
          deterministic budgets and termination, the same loop against Claude and a
          local OpenAI-compatible model, and every step logged into the ledger.
  Alternatives: LangGraph — heavy, and its interrupt model re-runs nodes; Claude Agent
          SDK — Claude-only (and we have no Claude API; breaks private mode); PydanticAI — viable multi-provider
          option, but adds an abstraction we'd fight for A9/pipeline parity.
  Trade-offs: We maintain the loop.  Migration risk: Low (thin, replaceable).

Decision: LLM gateway & models
  Chosen: core/llm gateway with role aliases {small, mid, strong, reviewer, vlm} →
          provider + model from the deployment profile.
          Cloud: BRING-YOUR-OWN-KEY (v1.1 — the team has no Claude API). Providers are
          whatever external keys the team brings (e.g. an OpenAI-compatible endpoint, an
          aggregator such as OpenRouter, Gemini, Groq/Together-style hosts), mapped to role
          aliases in config; exact model IDs pinned per run in `run.model_id`. The gateway
          speaks the OpenAI-compatible chat/tool-calling protocol by default, with native
          adapters only where a provider needs one. Provider choice per role is decided by
          a capability bake-off (tool calling, JSON schema, vision, context, cost) in DOC3.
          Private: OpenAI-compatible local server (llama.cpp server or Ollama) — model
          chosen ONLY after the GPU smoke test (DOC1 §1.5, bet D).
  Reason: Routing by role (synthesis §3.5) without code changes; the profile, not the
          code, decides cloud vs local; a local model can never be silently swapped
          for cloud.
  Alternatives: LiteLLM — **banned from the dependency tree** (v1.3, CR-overall-10: PyPI and
          Docker releases were compromised with credential stealers on 24 Mar and 21 Oct 2026;
          a CI gate fails the build if it appears transitively). any-llm-sdk is a TRIAL adapter for
          providers without an OpenAI-compatible endpoint.
  Migration risk: Low.

Decision: Reviewer / V5 model heterogeneity
  Chosen: Reviewer role = a different model family where available (the local
          open-weight model, which is also usable in cloud mode); otherwise a different
          model from another provider/family (BYOK makes heterogeneity easy) or a MiniCheck-class small checker (C19). Ablation A3 measures whether
          heterogeneity matters.
  Reason: Self-preference and shared errors in same-model review (synthesis §1 #8).
  [KNOWN RISK: model quality depends on which external keys are available; A2/A3
   decide whether the reviewer stays.]

Decision: Document parsing
  Chosen: pdfplumber (text, char bboxes, ruled tables; MIT) + pypdfium2 (page render;
          BSD/Apache) + Tesseract via pytesseract (scans) + optional VLM page route
          (a vision-capable BYOK model in cloud; local VLM optional in private) + our own split-table
          stitcher.
  Reason: Hands-on test: pdfplumber 60/60 exact rows; PyMuPDF corrupted decimals and
          is AGPL. Text layer is exact and cannot hallucinate.
  Alternatives: PyMuPDF (AGPL, decimal corruption); Docling (good, but needs pre-baked
          weights — candidate for the VLM/borderless route after a real-PDF bake-off);
          Marker (weights restrict commercial use).
  Migration risk: Medium (bake-off on real PDFs may add Docling).

Decision: Store
  Chosen: SQLite (WAL) via SQLAlchemy 2.0 Core, Postgres-compatible schema, Alembic
          migrations; blobs (PDFs, page images) on disk under data/<project>/<bidder>/.
  Reason: Single-file, offline-capable, zero-ops; it suits private mode and a demo.
  Alternatives: Postgres/Supabase — needs a network service, breaks offline
          simplicity; LangGraph checkpointer — not a findings store.
  Migration risk: Low (schema portable).

Decision: Domain maths
  Chosen: pint (units), python-dateutil + our own working-day calendars, networkx (DAG
          and cycle checks) + our own CPM pass, rapidfuzz (name matching), scipy/numpy
          (intervals, Wilson, bootstrap).
  Reason: Code owns every one-right-answer computation (D-05).  Migration risk: Low.

Decision: Schedule files
  Chosen: MPXJ (LGPL, JVM via JPype) for XER / MSPDI / PMXML + a CSV reader for demos.
  Alternatives: xerparser (GPL-3.0, XER only) as a fallback.
  [KNOWN RISK: the JVM must fit the private image — checked in the first schedule step.]

Decision: Web fetch & search (discovery, lead-time evidence)
  Chosen: SearchProvider and FetchProvider interfaces. Cloud: a search API adapter
          (a search API behind the SearchProvider interface — DOC2-product/vendor
          decide) + httpx + trafilatura for text. Private / eval: OFFLINE_SNAPSHOT
          adapter reading frozen, hashed page snapshots (Arya's mode).
  Reason: Fetch-then-verify needs stored page text and hashes; the eval needs
          reproducible inputs; private mode allows no egress.  Migration risk: Low.

Decision: Frontend (operator console — v1.2, see §2.14)
  Chosen: Next.js (App Router) + TypeScript strict + Tailwind + react-pdf (pdf.js) to
          draw locator bboxes; types generated from the Pydantic JSON Schema. Graph,
          Gantt and table libraries are chosen from the D7 UI scouting report
          (candidates: React Flow / xyflow for run and staleness graphs, TanStack
          Table for leveling grids, a Gantt component for delivery vs need-by).
          Live updates over Server-Sent Events from the API. All assets are
          self-hosted, with no CDN and no external fonts, so the console works in
          private mode.
  Reason: The UI is a headline deliverable: a human at a desk supervises,
          audits and steers the specialists (DOC1 F14).
  Alternatives: Streamlit — weak PDF overlay and interaction; Langfuse/Phoenix-style
          hosted trace UIs — generic, cannot show domain views, egress risk (they may
          still be borrowed as patterns or run self-hosted for dev only).
  Migration risk: Low.

Decision: Testing & CI
  Chosen: pytest + hypothesis (verifier, units, CPM properties) + golden contract
          fixtures + canary/injection/network-off/schema gates; Vitest + Playwright
          (one E2E: open a finding → highlighted page); GitHub Actions.
  Reason: Testable components separately, then the full workflow (brief principle 7).

Decision: Observability (v1.2)
  Chosen: Two tiers. (1) Operational logs (structlog JSON to stdout): hashes,
          locators, field names and numbers only, never document text. (2) A run-event
          store in SQLite (`RunEvent`, §2.14). It holds full step detail, including
          prompt and completion text, and powers the console's trace inspector and
          replay. It is scope-locked, never leaves the host, is excluded from exports
          by default and can be purged per project. Span names follow the OpenTelemetry
          GenAI semantic conventions so an OTel exporter can be attached in dev; the
          exporter is off in the `private` profile.

Decision: Config
  Chosen: pydantic-settings + YAML under config/: deployment profiles, jurisdiction
          profiles, rule-pack thresholds, sources.yaml, model aliases. 12-factor: secrets
          only from env.
```

---

## §2.3 — The Specialist Pattern (Agentic Core, Deterministic Shell)

Every specialist (except private deployment, which is code only) is built from the same parts. This is bet B, and it is the main architecture rule of the project.

```
          ┌──────────────────────── Deterministic shell (code) ───────────────────────┐
request → │ validate input → scope lock → budget by size → AGENTIC CORE → verifier      │ → envelope
          │                                                 ↑   │       V1–V4 (+V5)   │
          │                                located error ───┘   ↓                     │
          │                                       rule pack / hooks (BL/SC/SR/...)    │
          │                                       → gates → confidence → status       │
          └────────────────────────────────────────────────────────────────────────────┘
AGENTIC CORE = one model in a tool-use loop over scope-locked, read-only tools:
  read_page, get_table, search_doc, ocr_page, vlm_page, get_finding, convert_units,
  calc, (specialist tools: cpm_run, registry_lookup, fetch_page, ...)
```

**What the core decides** (judgment): what to read first and how; extraction route; mapping messy text to typed records; whether a later document supersedes an earlier one; when evidence is insufficient; which handoffs to request; the wording of human questions.

**What the shell guarantees** (never delegated to the model):

| Invariant | Mechanism |
|---|---|
| Arithmetic, units, dates, CPM, thresholds | Domain functions; the model may only *call* them |
| Every claim cites verified evidence | Two-pass extract-then-claim + verifier V1–V4; claims without evidence IDs are dropped |
| No invented entity | Fetch-then-verify in code (vendor names, model numbers, standards from the allowlist) |
| No approval semantics | Output enums can't express approve / equal / qualified / guaranteed |
| Document text is data | Spotlighted inputs; tools take IDs, never targets taken from text; status changes only via rules |
| Termination | Tool budget by size (Small ≤10, Medium ≤30, Large ≤80; tunable), max 2 content repairs, always a terminal status |
| Scope and confidentiality | `scope_id` per call; out-of-scope locators rejected; price fields need `price_view` |

**Pipeline mode.** The same tools in a fixed order, used for ablation A9 and as the fallback for any specialist that fails the OOD suite (DOC1 §1.5 B fallback).

---

## §2.4 — Coordination: How the Nine Specialists Work Together

**Topology** (D-01). Amber orchestrates and decides *what* to ask. Our **coordinator** (deterministic code) decides *how*. Specialists **never call each other**: they read upstream findings by ID from the shared findings store (a blackboard), and they **request** other specialists' work by emitting `handoff_requests` that the coordinator schedules. This keeps one owner of state (no multi-agent error amplification), makes every chain visible in the ledger, and lets Amber call any specialist alone.

```
Amber ──(MCP: <specialist>.<tool> or suite.assess_package)──► Coordinator
   ▲                                                             │ size task, plan calls,
   │ package envelope                                            │ check freshness/cache
   │                                                             ▼
   │          ┌──────── findings store (blackboard, SQLite) ─────────┐
   │          │ documents · findings · evidence · edges · steps · decisions │
   │          └───────▲──────────────▲──────────────▲──────────────▲──────┘
   │                  │              │              │              │
   │    bid_leveling  compliance  schedule_risk  lead_time   prequal  product_disc  vendor_disc
   │          │ handoff_requests ──► coordinator schedules ──► target specialist
   │          ▼
   └── reviewer (triggered) ◄── coordinator, before the package returns
       private deployment gateway sits under EVERY model / tool / fetch call (§2.8)
```

**Handoff matrix** (consolidated from Yash's, Arya's and Sohan's context-passing tables; each per-specialist DOC 2 specifies the exact fields):

| From → To | When | What moves (minimum) | Rule at the seam |
|---|---|---|---|
| bid_leveling → compliance | A bid offers an alternate / or-equal / declared deviation (Q-SUB, Q-DEV) | product_id or datasheet document_ids, requirement_set_id. **No prices** | No leveling of that line until checked |
| bid_leveling → lead_time | A bid states a delivery, or the item is long-lead | item_id, spec section, quantity, ship-to region, bidder-stated lead time + locator | Estimate without as-of + basis = missing |
| bid_leveling → schedule_risk | Leading options exist and delivery matters | package_id, per-bidder delivery claims, need-by, scenario label | Scenario per bidder; no award implied |
| bid_leveling → prequal | A bidder's status matters to the memo | vendor_id/company_id, package scope, bid date | Status shown beside the bid; never removes or boosts a bid |
| lead_time → schedule_risk | Estimate produced or changed | item_id, P50/P80, stage breakdown, as-of, confidence | Schedule never treats an estimate as a commitment |
| compliance → schedule_risk | Deviation or missing evidence on a long-lead item | submittal_id, item_id, open findings by severity, review due date | Used to model revise-and-resubmit risk |
| schedule_risk → product_discovery / vendor_discovery | A mitigation proposes another product or source | requirement_set_id or spec section, region, need-by. No prices | Candidates stay unapproved until compliance/prequal check them |
| product_discovery → compliance | Candidate products found | product_id, datasheet doc refs, requirement_set_id | Discovery proposes; compliance checks; neither approves |
| product_discovery → lead_time / vendor_discovery | A candidate needs delivery / suppliers | product_id (maker+model+variant), quantity, destination | — |
| vendor_discovery → prequal | Candidates resolved | company_id, legal name, registry refs, trade, region | Discovery never ranks inside leveling; prequal never discovers |
| any → reviewer | Triggers: judgment-kind findings, agreement <1.0, blocking severity, near-tie, cross-agent value mismatch | finding_ids + located spans (not whole package) | Reviewer flags only; disagreement → human |
| any → private_deployment | Every model / tool / fetch call (intercepted) | caller, data class, destination, payload hash | Fail closed; never reroute |
| prequal → bid_leveling, schedule_risk (read by ID) — *v1.1* | Screen produced or an expiry falls before a milestone | vendor_screen_summary, expiry_before_milestone findings | Informational: never removes or boosts a bid, never moves a date |
| prequal → vendor_discovery — *v1.1* | Criteria set needs more candidates | trade, region, size band, scope summary. No prices, no bidder identities | Discovery proposes only |
| bid_leveling / coordinator → vendor_discovery.resolve_entity — *v1.1* | Bidders must get stable company_ids | bidder legal names, addresses, registry IDs as stated in bids | Only vendor_discovery mints company_id |
| compliance → product_discovery — *v1.1, follow-up run only* | A deviation is found and alternatives are wanted | requirement_set_id, unmet requirement_ids[] | Never in the same run (it would cycle with product_discovery → compliance); coordinator schedules a follow-up run (§2.13) |
| schedule_risk → compliance — *v1.1, follow-up run only* | A mitigation proposes another product, or R&R input is missing | product_id / candidate documents, requirement_set_id, reason | Same follow-up-run rule |

**Cycles are forbidden within one run** (e.g. lead_time feeds schedule_risk; schedule_risk never feeds back into lead_time). The coordinator rejects plans whose call graph has a cycle.

**Task sizing & shared effort budgets** (selective orchestration, Sohan's sizing made code): Small (`Quick`: one specialist, no reviewer, cheapest routing), Medium (`Standard`: 2–3 specialists, code checks only), Large (`Thorough`: full chain, reviewer on triggers). Size is computed from the request type, the document count and the requested scenario count, not chosen by a model. Chat runs also bind each effort level (`small`, `medium`, `large`) to a shared `turn_budget` (`budget_for`) while preserving `MAX_SPECIALISTS`, depth, leaf, egress, and access limits.

**Composite tool.** `suite.assess_package` runs a fixed call-plan template for the award-readiness question (DOC1 §1.4). Individual tools stay standalone.

---

## §2.5 — Shared Contract (amber.handoff v1)

Merges Yash's envelope (evidence, staleness, human gate), Sohan's (per-value records, assumptions, checks run; now aligned to Yash's) and Arya's (model_runtime, mode/snapshot, input versions, validity window, approval-free enums, error codes). DOC3-overall publishes the exact Pydantic definitions and freezes them as **locked contracts**.

**Request**: `schema_version`, `request_id` (idempotency key), `correlation_id` (ties a chain), `caller`, `project_id`, `package_id`, `item_ids[]`, `document_ids[]` (all minted by Amber), `jurisdiction_profile_id`, `deployment_profile_id`, `mode` (ONLINE | OFFLINE_SNAPSHOT) + `snapshot_id`, `task` (specialist-specific), `options` {response_format concise|detailed, max_findings, cursor, size_hint}.

**Response (envelope)**:

| Field | Content | Origin |
|---|---|---|
| `schema_version`, `request_id`, `correlation_id`, `result_id` | result_id = hash of payload + inputs | Yash, Arya |
| `specialist` {id, version} | — | all |
| `model_runtime` {location LOCAL\|CLOUD, provider, model, version} | A LOCAL runtime that is down → `MODEL_UNAVAILABLE`, never cloud | Arya |
| `status` | `complete \| partial \| abstained \| needs_human \| blocked \| error` | merged (see below) |
| `summary` | ≤3 sentences, for Amber's context | G2 |
| `findings[]` | finding_id (deterministic), type, statement, severity info\|review\|blocking, values[], confidence, evidence_ids[], reviewer_role | Yash + Sohan |
| `values[]` (in findings) | field, value, unit, as_of, status ok\|missing\|stale\|conflicting, evidence_ids[] | Sohan |
| `evidence[]` | evidence_id, tier, side, document_id + document_version_hash + locator \| url + retrieved_at + content_hash, quote, claim_supported, verified | Yash + Arya |
| `confidence` (per finding) | band low\|medium\|high, value?, kind extraction\|match\|judgment, calibration measured\|uncalibrated, method; lead-time adds `interval` {p50, p80, unit, calibrated} — never merged with evidence confidence | G3 + Arya |
| `open_items[]` | reason_code, needed, from, question, answer_schema (flat primitives), blocking, deadline?, finding_ids[] | Yash + Sohan + G2 |
| `handoff_requests[]` | target_specialist, tool, minimal task payload, reason_code, finding_ids[] | new (§2.4) |
| `assumptions[]` | statement, impact, editable_by_human, finding_ids[] | Sohan + Arya |
| `checks_run[]` | check_id (rule ID), result pass\|fail\|skipped, location, message | Sohan + G3 |
| `depends_on[]` | {ref_id, kind document\|finding\|result\|snapshot\|decision, version, content_hash} | Yash depends_on + Arya input_versions |
| `as_of`, `valid_until`, `created_at` | evidence observation date; re-check date | Arya |
| `review` | status NOT_REQUIRED\|REQUIRED\|PENDING\|DECIDED, reviewer_role, reason_codes, decision_ref (only a person writes decisions) | Arya + Yash human_gate |
| `errors[]` | code, message, field, retryable | Arya |
| `run` | prompt_version, rule_pack_version, egress_log_ref, mode (agentic\|pipeline), budget_used, duration_ms, cost_estimate | Yash + new |
| `next_cursor` | pagination | G2 |

**Status semantics** (merging Yash's and Arya's enums): `complete` = all requested work done; `partial` = some findings released, the rest in open_items; `abstained` = evidence too thin to answer (Arya's INSUFFICIENT_EVIDENCE); `needs_human` = a human decision or document is required to proceed (Yash's blocked_pending_human); `blocked` = a policy stop (egress denied, injection suspected, substitution not permitted), not retryable until policy or input changes; `error` = system failure. Only `error` sets MCP `isError: true`.

**Approval-free vocabulary** (Arya's rule, adopted suite-wide): no enum anywhere can mean approved, equivalent, compliant-and-approved, qualified, licensed or guaranteed. Compliance's `compliant` verdict means "both sides cited and the value satisfies the operator". It is a finding, not an approval.

**Error code registry** (union; each specialist may add codes through a change request): INSUFFICIENT_EVIDENCE, AMBIGUOUS_ITEM, SUBSTITUTION_NOT_PERMITTED, STALE_INPUT, SOURCE_UNAVAILABLE, OFFLINE_NO_SNAPSHOT, MODEL_UNAVAILABLE, INJECTION_SUSPECTED, POLICY_BLOCKED, EGRESS_DENIED, SCHEMA_INVALID, BUDGET_EXHAUSTED, VERIFIER_FAILED, SCOPE_VIOLATION, CYCLE_REJECTED; added in v1.1: SCHEDULE_PARSE_FAILED, AUDIT_UNAVAILABLE, TERMS_RESTRICTED (per-source, non-blocking).

**IDs**: Amber mints project, package, item and document IDs. Specialists mint finding_id (deterministic hash of type + subject IDs + evidence IDs), result_id, evidence_id. Product discovery mints product_id (maker entity + model + variant; a new datasheet revision gives a new version). Vendor discovery mints company_id (one per legal entity; merges and splits redirect). request_id doubles as the idempotency key.

**Versioning**: semver; minor = additive; callers ignore unknown output fields (outputs not `additionalProperties:false`); inputs strict; a breaking change = a new tool name, with both run in parallel; each response echoes the schema_version it produced; golden fixtures per tool in CI.

---

## §2.6 — Data Architecture

```
CORE ENTITIES (SQLite; Postgres-compatible types):
  Project(project_id PK, name, jurisdiction_profile_id, deployment_profile_id)
  Package(package_id PK, project_id FK, name, equipment_class, need_by_date)
  Item(item_id PK, package_id FK, spec_section, quantity, ship_to_region)
  Scope(scope_id PK, project_id, bidder_or_vendor_id NULL)        — isolation unit
  Document(document_id PK, scope_id FK, doc_type (SD-xx | bid | schedule | coi | ...),
           version, document_version_hash UNIQUE, path, page_count, provenance JSON)
  Page(document_id FK, page_no, rotation, text_layer_chars, route text|ocr|vlm,
       image_path)                                                 PK(document_id,page_no)
  Token(document_id, page_no, idx, text, x0,y0,x1,y1, font, size, color)  — char/word boxes
  Table(table_id PK, document_id, page_span, header JSON, stitched_from JSON)
  Evidence(evidence_id PK, tier, side, document_id NULL, version_hash NULL, locator JSON,
           url NULL, retrieved_at NULL, content_hash, quote, verified BOOL, verifier_log JSON)
  Finding(finding_id PK, result_id FK, specialist, type, statement, severity,
          confidence JSON, freshness fresh|stale|superseded, trace_key, output_hash)
  FindingValue(finding_id FK, field, value JSON, unit, as_of, status)
  FindingEvidence(finding_id FK, evidence_id FK)
  Result(result_id PK, request_id, correlation_id, specialist, status, envelope JSON,
         model_runtime JSON, run JSON, created_at, valid_until)
  Edge(child_id, child_kind, parent_id, parent_kind, parent_hash)  — staleness graph
  Step(idempotency_key PK, request_id, specialist, step, status, attempts, error_class,
       input_fingerprint, output_ref)                              — ledger
  OpenItem(open_item_id PK, result_id FK, reason_code, question, answer_schema JSON,
           from_role, blocking, deadline, state open|answered|withdrawn)
  HumanDecision(decision_id PK, subject_ref, subject_hash, decided_by, decided_at,
                decision JSON, reasons)                            — append-only
  Company(company_id PK, legal_name, jurisdiction, registry_ids JSON, redirect_to NULL)
  Product(product_id PK, company_id FK, model, variant, datasheet_document_id, version)
  EvidenceRow(row_id PK, source_id, url, publish_date, as_of_period, equipment_class,
              low_weeks, high_weeks, clock_start_event, rank, content_hash) — lead time
  Snapshot(snapshot_id PK, created_at, manifest JSON)                   — offline mode
  EgressLog(ts, caller, data_class, destination, decision, payload_hash)

INDEXING: Finding(result_id), Finding(freshness), Edge(parent_id), Step(request_id),
          Evidence(document_id), Token(document_id, page_no), OpenItem(state, deadline).

DATA FLOW (primary use case — suite.assess_package):
  1. Amber registers documents → ingestion parses pages/tokens/tables into the bidder's scope.
  2. Coordinator sizes the task and builds a call plan (template + handoff_requests as they arrive).
  3. Each specialist run: agentic core reads via tools → pass-1 evidence → pass-2 claims →
     verifier → rule pack → findings + Edge rows recorded (what it actually read).
  4. Handoff requests are scheduled; downstream specialists read upstream findings by ID.
  5. Triggered reviewer flags; coordinator assembles the package envelope.
  6. New document version → BFS over Edge marks dependents stale → lazy recompute →
     equal output_hash stops propagation ("what changed" diff = freshness transitions).

SENSITIVE DATA:
  Bid prices: column-level — readable only by bid_leveling runs and price_view roles (CG-1).
  Vendor financials / COIs: scope-locked to the vendor's scope.
  Logs and traces: hashes, locators, field names, numbers only — never document text.
  Secrets: env only. All data in this project is public or synthetic (brief).
```

---

## §2.7 — API Design (MCP + HTTP)

```
API STYLE: MCP tools (agent callers) + REST (FastAPI) generated from the same Pydantic
           models. REST because the UI, eval and scripts are simple resource readers.

MCP SERVERS: one per specialist (`amber-bid-leveling`, ...) + `amber-suite`.
  Tool naming: <specialist>.<verb>_<object>; 2–4 workflow-level tools per specialist
  (finalised in each DOC2-<specialist>). Shared tools on every server:
    get_result(result_id) · check_freshness(result_id) · list_dependents(result_id) ·
    get_job(job_id)
  Suite tools: suite.assess_package · suite.register_documents · suite.record_decision
               (human-authenticated only)

REST (all JSON; errors as {code, message, field, retryable}):
  POST /v1/{specialist}/{tool}         run a tool (same body as MCP)        auth: API key
  GET  /v1/results/{result_id}         envelope                             auth: API key
  GET  /v1/packages/{id}/readiness     award-readiness view model (UI)      auth: viewer
  GET  /v1/findings?package_id=&freshness=   paginated (cursor)             auth: viewer
  GET  /v1/documents/{id}/pages/{n}    page image + token boxes             auth: scope
  GET  /v1/packages/{id}/changes?since=      "what changed" diff            auth: viewer
  POST /v1/decisions                   append a human decision              auth: named human
  GET  /v1/health · /v1/profile        runtime + active deployment profile
  Key considerations: cursor pagination; every response well under ~25k tokens
  (evidence fetchable by ID); idempotency by request_id; no endpoint ever returns
  another scope's raw text.
```

---

## §2.8 — Deployment Profiles, Private Mode & Security

| Profile | Models | Egress allowlist | Web | Use |
|---|---|---|---|---|
| `cloud` | BYOK external model APIs (role aliases) | Configured model-provider endpoints + search/fetch domains + registry APIs | ONLINE or OFFLINE_SNAPSHOT | Default dev and demo |
| `hybrid` | Cloud for public/internal (redacted) data; local for confidential | As cloud, with data-class rules (Sohan's table) | As cloud | Optional; Sohan's design lives here |
| `private` | Local only (OpenAI-compatible server) | **Empty** | OFFLINE_SNAPSHOT only | Bet D experiment; demo network-off run |

**private_deployment specialist** = a code gateway (`deployment/`), not an agent. It provides:
- egress guard on every model, tool and fetch call
- data classification
- role/scope checks
- the egress log
- `egress_manifest` per specialist, declared up front

A call outside the allowlist returns `blocked` with `EGRESS_DENIED`. It is never retried and never rerouted. DOC2-private_deployment details its tools (`deployment.check_profile`, `deployment.audit_run`).

**Private mode (bet D, experiment).**
- Docker Compose with services `parser`, `llm` (llama.cpp server or Ollama), `api` and `ui` on the internal network `core` (`internal: true`). `ui` is additionally attached to an `edge` bridge and published on 127.0.0.1 only, because a port published from a container attached only to an internal network is not reachable from the host (v1.1, CR-private_deployment-03). **v1.3 correction (CR-private_deployment-07, tested on Docker Engine 29):** disabling masquerade on `edge` does *not* stop egress. The container keeps a default route and the host forwards its packets. The egress control is a host firewall DROP rule for the `edge` subnet (the DOCKER-USER chain on iptables; a dedicated table on nftables). On Docker Desktop that rule is not a supported control, so there the zero-egress proof is the network-off run plus a packet capture (DOC2-private_deployment RT-10, E18).
- Weights baked in at build time; `HF_HUB_OFFLINE=1`.
- Start with `docker compose -f private.yml up`.

The local model is **not chosen in this document**. Step 1 of the private-mode track is a smoke test on the team's 8–12 GB NVIDIA laptop: 2–3 candidate 7–14B instruct models at 4–5 bit, run on 10 dev extraction cases, measuring accuracy, verifier pass rate, JSON validity, latency and VRAM. Local extraction uses two steps (extract freely, then format against the schema). The output is a parity report showing per-field accuracy, per-item agreement, abstention rate and p50/p95 latency against the cloud run.

**Security** (synthesis §3.10).
- Read-only, scope-locked tools; no tool takes a target from document text.
- Spotlighted document text.
- Hidden and off-page text detector; hits become findings.
- Deterministic gates on every status.
- Four CI gates: canary leak, injection set, network-off run, schema gate.
- Confidentiality gates CG-1 to CG-4 come from the jurisdiction profile (default `private_us_conservative`).

---

## §2.9 — Evaluation Architecture

- **generator/**: `(specialist, template_family, seed) → documents + Amber request + answer key`.
  - Covers the hero package SYN-DC1-GEN and the template families per specialist.
  - Every file carries provenance (synthetic, generator version, seed).
  - Sohan and Arya own answer-key review and the realism checks.
- **eval/**: runs specialists in agentic or pipeline mode against splits:
  - dev, sealed held-out (by template family; hash-locked), adversarial, OOD.
  - pass^3 (all three runs correct), plus per-field scoring (exact for IDs, tolerance for quantities, omission ≠ hallucination).
  - Wilson intervals and case-clustered bootstrap.
  - Dangerous-error headlines; ablations A0, A1, A2, A9 (Must) and A3–A8 (Should).
  - A pre-registration file whose hash is committed before the first sealed run.
  - `make eval` writes `reports/scorecard.md` and a JSON copy.
- **Citation validity** is checked by an independent re-extraction script, not the runtime verifier.
- **Cost and latency** are recorded per run from `run` fields and fed into the README.

---

## §2.10 — Clean Architecture & Engineering Principles

```
MODULARITY & COHESION:
  Each specialist is a bounded context with its own rule pack, task schema and prompts;
  specialists talk only through the contract (findings store + handoff_requests),
  never by importing each other's internals.

SINGLE RESPONSIBILITY:
  Specialist = one procurement question. Coordinator = orchestration only (no domain
  rules). Verifier = evidence checking only. Gateway = egress policy only. Tempting
  violation: putting leveling rules into the coordinator "for convenience" — forbidden.

SEPARATION OF CONCERNS:
  Domain maths and rules in core/domain and specialists/*/rules (pure functions);
  LLM prompting in specialists/*/agent; I/O in adapters; presentation in servers/ + ui/.

DEPENDENCY INVERSION:
  Application code depends on interfaces (LLMClient, DocumentStore, SearchProvider,
  FetchProvider, RegistrySource, Clock); adapters implement them and are injected per
  deployment profile. Domain imports nothing from infrastructure.

OPEN/CLOSED:
  New specialist = new folder implementing the Specialist protocol + registration;
  new rule = new entry in a rule pack; new jurisdiction = new YAML profile; new
  provider = new adapter. No core edits required.

INFORMATION HIDING (Ousterhout — deep modules):
  The evidence layer exposes `cite(document_id, locator) → Evidence` and
  `verify(evidence) → VerifierResult`, hiding parsing, OCR, stitching and
  normalisation. The coordinator exposes `run(request) → Envelope`, hiding the ledger,
  staleness and retries. "Define errors out of existence": abstain/needs_human are
  normal results, not exceptions.

TESTABILITY:
  Pure domain functions get unit + property tests; agents run against recorded LLM
  fixtures (deterministic replays) and live in eval; contracts get golden fixtures;
  adapters get contract tests with fakes.

NAMING & READABILITY:
  snake_case modules; rule IDs as constants (BL_04_SAFETY_EXCLUSION); units in field
  names (lead_time_weeks); tools <specialist>.<verb>_<object>; comments explain *why*
  (which rule, which source), never *what*.

12-FACTOR:
  Config in env + YAML profiles; backing services (LLM, search) as attachable resources
  via adapters; stateless API processes (state in SQLite/disk); logs as event streams
  to stdout; dev/prod parity via the same compose files.
```

---

## §2.11 — Per-Specialist DOC 2 Template & Change Requests

Every `DOC2-<specialist>.md` uses these sections, in this order, with a ToC:

1. §S.1 Scope & Non-Scope (owns / never does), with the human who signs
2. §S.2 Tool Surface (MCP tool names, task input schema, output finding types)
3. §S.3 Agentic Core (decisions the model makes, its tools, prompting approach, budgets by size)
4. §S.4 Deterministic Shell (invariants, rule pack with IDs and triggers, gates, thresholds as config)
5. §S.5 Flow (input → output, including every pause, abstain and handoff branch)
6. §S.6 Domain Model Additions (entities, enums, taxonomies beyond §2.6)
7. §S.7 Handoffs (requests sent and received, exact fields, staleness triggers)
8. §S.8 Model Routing, Cost & Latency Targets
9. §S.9 Failure Modes, Abstention & Edge Cases
10. §S.10 Evaluation Plan (metrics, planted-issue types, dataset needs, which non-coder track supplies what)
11. §S.11 Private-Mode Behaviour
12. §S.12 Stack Additions & Decisions (with alternatives rejected)
13. §S.13 Reconciliation With Teammate Design (what was kept, changed and why)
14. §S.14 Open Questions
15. §S.15 Sources

**Change request**: if a specialist needs a contract field, error code, status or stack change, it writes a "CR-<specialist>-NN" block in §S.14 stating the change, the reason and the affected specialists. The integration owner accepts or rejects it in DOC2-overall before DOC 3.

---

## §2.12 — Open Questions & Known Risks

- [KNOWN RISK] The local 7–14B model will cite much worse than Claude (best open model 22.5 vs 76.0 strict attributed accuracy in CiteVQA). Bet D is an experiment; success = honest measurement, more abstentions, not more dangerous errors.
- [KNOWN RISK] MCP client support for outputSchema varies; JSON-as-text duplication is mandatory.
- [KNOWN RISK] MPXJ needs a JVM in the private image.
- [KNOWN RISK] Model quality and cost depend on the external keys the team brings (no Claude API); every specialist must work with any OpenAI-compatible tool-calling model that passes the DOC3 capability bake-off.
- Open: does Amber fix an envelope or workflow engine? If yes, map our envelope under an extension key.
- Open: search provider for cloud discovery (decided in the DOC2 files for product and vendor discovery).
- Open: "Finish First" meaning (organisers).

---

## §2.13 — v1.1 Amendments: Change Requests, Naming & Registries

The nine per-specialist DOC 2s raised 30 change requests. The integration owner's decisions are below; all are **accepted** (one with a modification). The accepted changes are part of the locked contract that DOC3-overall will publish as Pydantic models.

### Naming (locked)

| Specialist id (envelope `specialist.id`, `target_specialist`) | Tool prefix | Folder | MCP server | Tools (from each DOC 2 §S.2) |
|---|---|---|---|---|
| `bid_leveling` | `bid_leveling.` | `specialists/bid_leveling/` | `amber-bid-leveling` | `build_scope_baseline`, `level_bids`, `draft_clarification_pack` |
| `spec_submittal_compliance` | `compliance.` | `specialists/compliance/` | `amber-compliance` | `build_requirement_set`, `check_submittal`, `check_candidate` |
| `schedule_delivery_risk` | `schedule_risk.` | `specialists/schedule_risk/` | `amber-schedule-risk` | `check_schedule_health`, `assess_delivery_risk`, `run_delivery_scenarios` |
| `lead_time_prediction` | `lead_time.` | `specialists/lead_time/` | `amber-lead-time` | `estimate_lead_time`, `check_quote`, `refresh_evidence` |
| `vendor_prequalification` | `prequal.` | `specialists/prequal/` | `amber-prequal` | `build_criteria_set`, `assess_vendors`, `check_expiry` |
| `product_discovery` | `product_discovery.` | `specialists/product_discovery/` | `amber-product-discovery` | `find_alternatives`, `compare_candidates`, `resolve_product` |
| `vendor_discovery` | `vendor_discovery.` | `specialists/vendor_discovery/` | `amber-vendor-discovery` | `find_vendors`, `resolve_entity`, `recheck_entities` |
| `reviewer_challenger` | `reviewer.` | `specialists/reviewer/` | `amber-reviewer` | `review_findings`, `check_consistency`, `challenge_pairwise` |
| `private_deployment` | `deployment.` | `deployment/` | `amber-deployment` | `check_profile`, `audit_run`, `compare_runs` |

Rule: `target_specialist` always uses the specialist id; the `tool` field always uses `prefix.tool`.

### Change-request decisions

| CR | Decision | Effect on the contract / architecture |
|---|---|---|
| bid_leveling-01 | Accept | Request gains `access` {roles[], price_view: bool}, set **only** by the coordinator from the authenticated caller; specialists never trust a caller-supplied value |
| bid_leveling-02, prequal-04, reviewer-02 | Accept (merged) | One shared `open_item.reason_code` registry (below) |
| bid_leveling-03 | Accept | The exclusion/condition/qualification taxonomy has **26** codes (13 X, 9 C, 4 Q). DOC1 F4 and the synthesis are corrected; no invented 27th code |
| bid_leveling-04, compliance-03, reviewer-02, private_deployment-02 | Accept (merged) | `evidence.side` and `evidence.tier` registries (below); evidence may carry `normalized` {comparator, value, unit} |
| lead_time-01 | Accept | EvidenceRow gains: original_source_key, original_source_name, publisher, as_of_start, as_of_end (replace as_of_period), retrieved_at, page_quote, size_band, construction, point_value, open_ended, clock_end_event, clock_phrase_quote, tier, verified, verifier_log, snapshot_id |
| lead_time-02, schedule_risk-03 | Accept (merged) | `confidence.interval` = {p10?, p50, p80, unit weeks\|days\|date, level, method, calibrated, calibration_reason?, n_comparable?, coverage_last_checked?}; allowed on lead_time **and** schedule_risk findings. Evidence confidence and interval calibration stay separate fields |
| lead_time-03 | Accept | `suite.record_decision` decision kinds registry (below) |
| private_deployment-01, schedule_risk-01, vendor_discovery-03 | Accept | Error codes AUDIT_UNAVAILABLE, SCHEDULE_PARSE_FAILED, TERMS_RESTRICTED (in §2.5) |
| private_deployment-02 | Accept | EgressLog gains: seq, prev_hash, row_hash (hash chain), run_id, request_id, correlation_id, call_kind, destination_class, rule_id, reason_code, payload_bytes, redaction_map_hash, model_id, profile_hash, latency_ms |
| private_deployment-03 | Accept | Compose networking fixed in §2.8 |
| private_deployment-04 | Accept | Envelope `run` gains profile_hash, weights_sha256 (LOCAL only), capability_downgrade (bool), reviewer_same_family (bool) |
| product_discovery-01, compliance-01 | Accept **with modification** | compliance → product_discovery is a **follow-up run**, never same-run (see below) |
| product_discovery-02 | Accept | Product findings carry `check_status` DISCOVERED_UNCHECKED \| COMPLIANCE_RESULT_LINKED; the coordinator updates the link when the compliance result arrives (no re-run) |
| reviewer-01 | Accept | Findings gain optional `target_finding_ids[]` |
| reviewer-03 | Accept | Findings gain `dispute_state` none \| disputed \| resolved, written only by the coordinator (from RC rules) and cleared only by a HumanDecision or a re-run of the target. Separate from `freshness` |
| schedule_risk-02 | Accept | Naming table above |
| schedule_risk-04 | Accept | schedule_risk → compliance as a follow-up run (§2.4) |
| compliance-02 | Accept | Jurisdiction profile gains `document_precedence` {order: [spec, drawings, schedules, …], addenda_later_over_earlier: bool, on_unset: cannot_assess}. `private_us_conservative`: unset; `us_federal_*`: specs over drawings (FAR 52.236-21(a)), later addenda over earlier |
| prequal-01 | Accept | Prequal per-vendor `screen_result` = criteria_met \| flagged \| criterion_failed \| insufficient_evidence. DOC1 F8 wording is corrected. Hard fails map to `criterion_failed` (it's a finding about evidence, not a qualification decision) |
| prequal-02, vendor_discovery-02 | Accept | Handoff rows added in §2.4 |
| prequal-03 | Accept | Prequal gates PQ-1..PQ-18 (Sohan's PQ-1..12 kept); checks PQC-01..PQC-15 (replaces "PQ-01..PQ-15" in DOC1 and the synthesis) |
| vendor_discovery-01 | Accept | `CompanyRedirect`(old_company_id, new_company_id, kind merge\|split, decision_id, at) replaces Company.redirect_to; Company gains legal_form, identity_status, entity_status, status_observed_at; new tables CompanyIdentifier, CompanyAlias, CompanySite, CompanyLink |

### Follow-up runs (resolves the cycle problem)

Cycles are forbidden **within one run**. A specialist that needs an upstream specialist again emits a `handoff_request` with `mode: follow_up`. The coordinator then:
1. Finishes the current run.
2. Opens a child run with a new `correlation_id` linked to the parent.
3. Executes the follow-up, and attaches its results to the parent package.

Automatic follow-up depth is 1. Anything deeper becomes an open item for a human or for Amber. This keeps every run a DAG while still allowing compliance → product_discovery → compliance loops across runs.

### Shared registries (locked; extend only by change request)

**`evidence.side`**: requirement · claim · baseline · bid · owner_estimate · index_snapshot · schedule · quote · registry · web · reviewer · computed · human

**`evidence.tier`**: document_text · document_table · document_ocr · document_vlm · certificate · test_report · registry · manufacturer_web · distributor_web · claim_only · computed · human · system_log · system_config · host_capture

**`open_item.reason_code`** (union; each specialist doc lists which it uses): PLUG_BASIS_NEEDED · ADDENDA_UNRECONCILED · ARITHMETIC_CONFLICT · COMPLIANCE_PENDING · VALIDITY_EXPIRED · EXPOSURE_UNQUANTIFIED · ALL_SILENT_LINE · TCS_NOT_SUPPLIED · DOCUMENT_MISSING · DOCUMENT_STALE · VALUE_CONFLICT · POSSIBLE_MATCH · EXPIRY_BEFORE_MILESTONE · COVERAGE_TERM · REVIEW_CHALLENGE · LINK_UNCONFIRMED · EXPERT_ESTIMATE_NEEDED · MILESTONE_PAIR_NEEDED · SUBSTITUTION_CLAUSE · HUMAN_LOOKUP_REQUIRED · EVIDENCE_INSUFFICIENT

**`handoff_request.reason_code`**: specialist-prefixed codes from each DOC 2 (e.g. PD-HO-1), plus REVIEW_REQUESTED.

**`HumanDecision.kind`**: award_note · open_item_answer · clarification_sent · expert_lead_time_estimate (p10/p50/p90_weeks, class_key, milestone_pair, rationale) · milestone_pair · quote_scenario_choice · link_confirmation · identity_confirmation · dispute_resolution · policy_change (private_deployment, human-approved only)

### Model providers (v1.1, 26 Nov — supersedes every Claude/Anthropic reference)

The team has **no Claude API access**. All cloud models are bring-your-own-key through the provider-agnostic gateway (§2.2). Specialists must not depend on a provider-specific feature: Claude Citations API, Anthropic server-side web search, provider-specific prompt caching, and similar. Where a DOC 2 relied on one, it falls back to our own implementation: quote-first extraction + verifier V1–V4; SearchProvider adapters. Role aliases {small, mid, strong, reviewer, vlm} map to whatever keys are configured. The `reviewer` role SHOULD map to a different provider/family than `strong`.

### Literature findings routed to the DOC 2s (round 2, 26 Nov)

| Finding | Applies to |
|---|---|
| C18: tool-using, self-correcting extraction beats single-pass pipelines on heterogeneous documents; adaptive retry + routing gets ~89% of the gain at ~1.15× cost | All §S.3; ablation A9 design (use process metrics + cost) |
| C19: MiniCheck-class ≤1B grounded-claim checkers reach GPT-4-level accuracy at a fraction of the cost; small models are more confident yet less accurate and ~25% less self-consistent | reviewer_challenger (V5 heterogeneity option), private_deployment (never trust local verbalized confidence) |
| C20: linear pools overdisperse; quantile averaging is sharper and better with biased sources | lead_time (compute both on dev; choose by interval score / P80 coverage) |
| C21: distribution shape matters little vs input accuracy; lognormal inflates P90+ | schedule_risk (report P50/P80 only; sensitivity check) |
| C22: clause classifiers 82–93% on familiar templates, collapse on unseen clause types (46.8%); atomize sentences first | bid_leveling, spec_submittal_compliance |
| C23: entities without Wikipedia pages are hallucinated most; retrieval alone doesn't fix it; code-side fetch receipts + URL liveness; frozen snapshots valid for eval | product_discovery, vendor_discovery |
| C24: ~1/5 of submittals approved as submitted, >1/3 fully revised (Alves 2016); planned review durations underestimated | schedule_risk, spec_submittal_compliance |

---

## §2.14 — Operator Console: See, Interact, Audit, Visualise, Control

*Added v1.2, 26 Nov. Source: user directive. "In the end, the UI should be great … a human at a desk who can monitor how the specialist subagents are working under Amber. The more the human can see, interact, audit, visualise, control, the better."*

### Principle

The console is the **human control plane** for the suite. Amber is the caller. The coordinator is the scheduler. The person at the desk is the supervisor. Three rules shape every view:

1. **Observability is a backend contract, not a UI feature.** Every view renders events the backend emits. No view may infer state the backend did not record. If a view needs something, the event schema gains it (by change request).
2. **Control goes through the same gates as everything else.** A console action is a typed command handled by the coordinator. It is authorised, idempotent and appended to the audit log. The console can never write a finding, change a status or express an approval. Humans write `HumanDecision`s, and agents never do.
3. **Evidence is never more than one click away.** Every number, verdict and claim on screen opens its locator (page + bbox) or its computed provenance (inputs + function + version).

### Run-event model (locked with the contract in DOC3-overall)

`RunEvent(event_id, seq, run_id, request_id, correlation_id, parent_run_id?, specialist?, step_id?, ts, kind, payload JSON, payload_hash, actor system|agent|human:<id>, scope_id)`. Events are append-only and ordered by `seq` per run, and they are pushed to the console over SSE: `GET /v1/runs/{run_id}/events?after_seq=`. Reconnecting resumes from `after_seq`.

| `kind` | Payload (minimum) | Emitted by |
|---|---|---|
| run.planned / run.started / run.finished | call plan (nodes, edges, size, budgets), terminal status | coordinator |
| step.started / step.finished | step name, idempotency_key, attempt, budget_used | coordinator / agent loop |
| llm.call | role alias, provider, model_id, LOCAL\|CLOUD, tokens in/out, latency_ms, cost_estimate, prompt_ref, completion_ref (text stored in `TraceBlob`, scope-locked) | agent loop via gateway |
| tool.call | tool name, args (IDs only), result_ref, duration_ms, error? | agent loop |
| verifier.result | claim_id, checks V1–V5 pass/fail with reasons, repair_attempt | shell |
| gate.fired | rule_id, effect (status change, block, needs_human), finding_ids | shell |
| finding.emitted / finding.stale / finding.recomputed | finding_id, freshness transition, output_hash before/after | shell / coordinator |
| handoff.requested / handoff.scheduled / handoff.denied | target_specialist, tool, reason_code, mode same_run\|follow_up | coordinator |
| egress.decision | destination_class, decision, rule_id (mirrors the hash-chained EgressLog row) | deployment gateway |
| open_item.created / open_item.answered | open_item_id, reason_code, deadline | shell / human |
| control.* | the console command and its outcome (below) | human:<id> |

Large payloads (page text, prompts, completions) are stored by reference in `TraceBlob(ref, scope_id, sha256, bytes, created_at)`. The SSE stream sends references, and the console fetches blobs through scope-checked endpoints. Operational logs keep their v1.1 rule: never document text.

### Control commands (coordinator-handled, all audited)

| Command | Effect | Guard |
|---|---|---|
| `pause_run` / `resume_run` | Stops scheduling new steps. The in-flight step finishes. Resume continues from the ledger with no repeated completed steps | — |
| `cancel_run` | Terminal `blocked` with reason `OPERATOR_CANCELLED` | confirm |
| `approve_handoff` / `deny_handoff` | Lets a pending handoff or follow-up run proceed, or stops it. Configurable per profile: `auto` (default for Small/Medium) or `operator_gate` (Large, or any follow-up run) | — |
| `set_budget` | Changes the remaining tool and token budget within the profile maximum | profile max |
| `rerun_specialist` | Starts a new run with the same inputs. Options: `mode: agentic\|pipeline`, `pin_alias`, `prompt_version` | new run_id; old run kept |
| `dispute_finding` | Sets `dispute_state=disputed` with a reason (§2.13). Optionally queues the reviewer | writes a HumanDecision |
| `answer_open_item` | Validates the answer against `answer_schema` and writes a HumanDecision. Dependants go stale and recompute | named human |
| `inject_revision` | Registers a new document version (demo of bet C). Runs the "what changed" diff | scope check |
| `switch_profile` | Changes the deployment profile for **new** runs only. Never re-routes an in-flight run | confirm; `private` → `cloud` requires a typed confirmation |

Chat runs with a shared effort `turn_budget` open a five-second server-authoritative coordinator review window for eligible handoffs inside the activity process. Explicit `approve_handoff` or `deny_handoff` commits atomically with `decision_source: "operator"` during the window; on expiry the coordinator automatically schedules the handoff with `decision_source: "automatic"`. Existing routing (`LEAF_SPECIALISTS`), `MAX_SPECIALISTS` sizing, depth (R10), egress, access, and `price_view` restrictions still apply. The plan's edges, `parent_run_id`, and `parent_node_id` identify parent-child activity branches.

New error/reason codes: `OPERATOR_CANCELLED` and `OPERATOR_DENIED` (CR-overall-01, accepted by the integration owner).

### Views (each a route in `ui/`; each specialist's DOC3 specifies its own domain panel)

| View | What the human sees | What the human can do |
|---|---|---|
| **Mission control** (home) | All active and recent runs, status chips, spend today, a live tally of "Needs you", egress status (profile, allowlist size, last denial) | Open a run; filter; pause all |
| **Run graph** | The call plan as a live DAG (React Flow class): specialist nodes coloured by status, edges for handoffs, follow-up runs as linked sub-graphs, a budget bar per node | Approve or deny handoffs; pause, cancel or rerun a node |
| **Trace inspector** | A timeline of steps for one specialist run: model calls (alias, tokens, latency, cost), tool calls (args → result), verifier verdicts, repairs, gates. The prompt and completion are expandable. A "why" panel links each finding to the steps that produced it | Rerun from scratch or in pipeline mode; compare two runs side by side |
| **Evidence viewer** | The PDF with the bbox highlight, the quote, the V1–V5 results, the independent re-extraction result, and the confidence heatmap overlay | Jump between citations; dispute |
| **Award readiness** | DOC1 F14 screen: blocking items, leveled ranges, commercial-risk strip, delivery vs need-by, compliance counts, bands | Open any cell's evidence |
| **Domain panels** | Leveling grid (clickable cells, stated/estimated/unpriced columns); compliance requirement × claim matrix; delivery Gantt with P50/P80 bands vs need-by and float; lead-time evidence-row scatter by as-of date; prequal PQC checklist with expiry timeline; discovery candidate tables with fetch receipts; reviewer challenge list | Open evidence; answer open items |
| **Needs you** | Open items grouped by owner role, sorted by deadline, with a countdown | Answer inline (form generated from `answer_schema`) |
| **What changed** | The staleness graph before and after a revision: stale, recomputed, early-cutoff (unchanged) | Inject a revision; open diffs |
| **Audit** | Searchable ledger, HumanDecision log, EgressLog with hash-chain verification, all control.* events | Export an audit bundle (hashes + decisions; text excluded by default) |
| **Compare** | `deployment.compare_runs`: cloud vs private, agentic vs pipeline, prompt v1 vs v2. Per-field agreement, latency, cost | Pick two runs |
| **Scorecard** | Eval results with Wilson CIs, dangerous-error headlines, ablations | Open a failing case's run |

### Non-functional targets

- Event-to-screen latency ≤1 s (p95) on localhost. A run graph of up to 40 nodes and a trace of up to 500 steps stay responsive (virtualised lists).
- Works offline: no CDN, no remote fonts, no analytics. The private-profile CI gate loads the console with the network off.
- Accessibility: keyboard navigation for queues and the trace, colour plus icon for status (never colour alone), WCAG AA contrast.
- Every screen is deep-linkable (`/runs/{id}/trace?step=…`) so a finding can be shared with a colleague.
- Playwright E2E: (1) watch a run live → pause → resume, with no repeated steps; (2) answer an open item → dependants recompute; (3) open a finding → highlighted bbox; (4) private-mode console with the network off.

### Ownership

The console is Track A (Nilesh). The event model, `TraceBlob` and the control commands are part of the locked contract (DOC3-overall), so Track B (Yash) emits events from day one. Each per-specialist DOC3 adds a "Console panel" section specifying its domain panel and which events and fields it reads. A team-wide UI/observability scouting report (D7) informs library choices before DOC3.

---

## §2.15 — v1.3 Amendments: Second CR Round, Scouting Reports & Locked Choices

*Added v1.3, 27 Nov.* Inputs:
- The nine repaired DOC2s (all v1.1, conforming to v1.2) and their §S.14 change requests.
- Scouting reports R1 (doc AI and web data), R2 (agents, models and eval) and R3 (operator console), in `research/`.

§G records the R4 shared-data decisions. Where this section and an earlier one differ, **§2.15 wins**. All decisions below are by the integration owner, and all are **accepted** unless marked otherwise.

### Renumbering of scout CRs

The scouts numbered their CRs independently. The canonical IDs are:

| Scout numbering | Canonical |
|---|---|
| CR-overall-01 (§2.14, operator codes) | CR-overall-01 |
| R1 CR-overall-01..08 | CR-overall-02..09 |
| R2 CR-overall-01..13 | CR-overall-10..22 |
| R3 CR-overall-31..45 | CR-overall-23..37 |

### A. Shared types (locked)

| Type | Definition | Source CRs |
|---|---|---|
| `Region` | {postal_code?, iso_3166_2?, country (ISO 3166-1 alpha-2)}; at least one of postal_code / iso_3166_2 is required; free text is never accepted. **Every** region field in every task uses this type, so `destination_region`, `ship_to_region` and `region.anchor` all become `Region` | VD, PD, LT, SR reports (three conflicting names resolved) |
| `equipment_class` | One coarse enum, lower_snake_case, owned by DOC3-overall, with the values product_discovery already uses: generator_diesel, ups_static, switchgear_lv, switchboard, switchgear_mv, ats, chiller, crah, transformer_dry, other. Compliance and vendor_discovery switch from UPPER_CASE to these lower-case values. lead_time keeps its finer `EquipmentClass` (gsu_transformer, padmount_transformer, busway, ups_modular, …) as a **subclass** field, each value mapping to exactly one coarse class (busway and liquid transformers map to `other` until a CR adds them). Every seam carries the coarse class, and lead_time derives the subclass (J1) | CR-compliance-05, PD addendum, SR note (case mismatch), LT §S.6 |
| `subject_key` | hash(finding type + subject IDs), **excluding** evidence IDs, on every finding. `deployment.compare_runs`, the twin-run diff and the reviewer's consistency checks align on it | CR-overall-33 (R3-41) |
| `interval.level` | The nominal probability between the bounds reported (P10–P80 → 0.70; P50–P80 → 0.30 is not a valid pair). It is required whenever `interval` is present | CR-lead_time-04 |
| `FetchReceipt` | A shared table written only by code: receipt_id, url, final_url, http_status, fetched_at, content_hash, warc_record_id, provider, terms_decision, liveness_checked_at. `evidence.fetch_receipt_id` references it. Used by product_discovery, vendor_discovery and lead_time | CR-vendor_discovery-05 |
| `WEB-` document IDs | The coordinator mints `WEB-<hash>` document_ids for pages fetched by a specialist. They are registered as Documents (doc_type `web_page`) so the evidence layer, staleness and compliance can treat them like any other document | CR-product_discovery-03 |
| `TraceBlob.data_class` | public · internal · price · vendor_confidential · system. A blob of class `price` is served only to callers with `access.price_view`; `vendor_confidential` only within its scope. The trace inspector redacts what the caller may not see | CR-bid_leveling-05 |

### B. Registry additions

- **`open_item.reason_code`:**
  - MATERIAL_DEVIATION_RULING (BL-07)
  - DEVIATION_UNDISCLOSED, REQUIREMENT_AMBIGUOUS, CONDITION_MISMATCH, VALUE_UNVERIFIED, REQUIREMENT_UNCHECKED (CO-04; REQUIREMENT_AMBIGUOUS also PD-04)
  - SCHEDULE_FIX_REQUIRED, MITIGATION_DECISION_NEEDED (SR-05)
  - POLICY_DECISION_NEEDED (private_deployment-05)
- **Error and status reason codes:** OPERATOR_CANCELLED, OPERATOR_DENIED (CR-overall-01).
- **Model role aliases:** `checker` is added to {small, mid, strong, reviewer, vlm}. It is a CPU service for a MiniCheck-class grounded-claim checker (CR-reviewer_challenger-05).
- **Jurisdiction profile:** `prequal.restricted_templates_by_state`, shipping `{us_va: [emr_band]}` (Va. Code § 11-9.8; CR-prequal-06).
- **`sources.yaml`:** every source and SearchProvider carries `terms_url`, `terms_checked_at`, `automation_allowed`, `storage_allowed` (none \| transient \| snapshot), `benchmark_allowed` and `attribution`. The SearchProvider adapter enforces these in code: with `storage_allowed=transient`, results never enter a snapshot; with `benchmark_allowed=false`, the source is excluded from eval. **Brave Search is `transient` + `benchmark_allowed=false`**, so gold lists come from direct channels only (CR-overall-06).

### C. Run-event model additions (§2.14)

**Envelope fields on every RunEvent:**
- `span_id` and `parent_span_id?`; `trace_id` is derived from correlation_id (CR-overall-23).
- `node_id` on step, llm, tool and handoff events; `edge_id` on handoff events (CR-overall-24).

**Plan and stream:**
- `run.planned` lists `nodes[]` {node_id, specialist, tool, budget_max, depends_on[]} and `edges[]` {edge_id, from, to, kind data \| handoff \| follow_up} (CR-overall-24).
- Run, budget and profile events:
  - `run.started` carries deployment_profile_id, profile_hash and mode (CR-overall-31).
  - `run.paused` and `run.resumed` are coordinator-emitted (CR-overall-29).
  - `step.finished` carries budget_used and budget_remaining {tools, tokens, cost}; a new `budget.changed` event fires on set_budget (CR-overall-30).
- SSE: each frame's `id` is its `seq`; the server honours `Last-Event-ID`, sends a 15 s heartbeat, and offers `GET /v1/runs/{id}/state?at_seq=N` as a server-side fold using the same reducer as the UI, golden-tested (CR-overall-25).

**Calls:**
- Calls have two phases: `llm.started` / `tool.started` paired with `llm.call` / `tool.call` by `call_id` (CR-overall-28).
- `llm.call` adds finish_reason, time_to_first_chunk_ms, prompt_version, response_model and error_type.
- `tool.call` optionally adds result_summary (LT-05), plus source_id, mode, rate_limit_remaining and terms_decision for registry calls (PQ-05).
- New `tool.progress` {call_id, done, total, unit} for Monte Carlo runs and large parses (SR-06).

**Findings and staleness:**
- `finding.emitted` adds finding_ref, producing_step_ids[] and evidence_ids[] (CR-overall-26).
- `verifier.result` adds finding_id, evidence_id and requirement_id? (CO-06).
- `gate.fired` optionally adds:
  - requirement_id (CO-06)
  - vendor_company_id, criterion_id (PQ-05)
  - checker_id, checker_label, reviewer_verdict (RC-04)
- `step.*` optionally adds subject_ref (BL-06).
- `finding.stale` adds cause {kind, ref, version_hash} and via[]; `finding.recomputed` adds early_cutoff; new `revision.diffed` (CR-overall-27).

**Controls, decisions and open items:**
- `control.requested` → `control.applied` \| `control.rejected` by command_id (CR-overall-29).
- `decision.recorded` is emitted for every HumanDecision (CR-overall-29).
- `open_item.created` carries answer_schema (or a ref), owner_role, blocking, finding_ids[] and deadline. `open_item.answered` carries decision_id. A new `open_item.expired` event fires, and `GET /v1/open_items/{id}/impact` is a dry run that lists which findings would go stale (CR-overall-32).

**Egress and deployment:**
- `egress.decision` carries the EgressLog seq and row_hash, plus the private_deployment-06 fields (CR-overall-31, PDp-06).
- New kinds: `deployment.posture_checked` and `deployment.audit_completed` (PDp-06).

**Specialist domain events.** Instead of adding one-off kinds to the core table, a specialist may emit `domain.<specialist_id>.<name>` events, with payload schemas declared in its DOC3 and registered at startup. This accepts `candidate.verification` (PD-05) as `domain.product_discovery.candidate_verification`, and `vd.channel_stats` / `vd.candidate_verdict` (VD-04) as `domain.vendor_discovery.*`. The console renders unknown domain events generically in the trace.

**Optional (Could).** A read-only RunEvent → AG-UI 1.0 adapter (`/v1/runs/{id}/agui`), depending on what Kaya's front end speaks; to be asked of the organisers (CR-overall-37).

### D. Stack and policy decisions

| CR | Decision |
|---|---|
| CR-overall-10 | **LiteLLM banned**: a CI gate (`uv tree` + lockfile scan) fails the build if it appears transitively, including via openai-agents or smolagents extras or Inspect's LiteLLM route |
| CR-overall-11 | `core/llm` sits on the plain `openai` SDK against OpenAI-compatible endpoints. Each provider gets a capability block in the profile: json_schema, tools, logprobs, vision, max_context, reasoning toggle. OpenRouter is one supported cloud endpoint. any-llm-sdk is a TRIAL adapter |
| CR-overall-12 | MCP wording updated to SDK v2 / `MCPServer` (done in §2.2). FastMCP 4.x is TRIAL for `mount(namespace=)` and in-memory test clients, with one MCP stack per process. MCP Inspector v2 `--cli` is used in CI smoke tests (CR-overall-18) |
| CR-overall-13 / -14 | Private `llm` service = llama.cpp `llama-server` built with llguidance. Ollama is dev-only, with `OLLAMA_NO_CLOUD=1` and an explicit context length (its default is 4096). **Local-safe schema profile:** the schemas sent to a local model have no nested `$ref`, no `prefixItems`, no `anyOf` beside `properties`, and min/max on integers only. The full schema is still validated in code after the format step |
| CR-overall-15 | Bet D smoke-test shortlist (all Apache-2.0, chosen only after the GPU test): Qwen3.5-9B, Gemma 4 12B-it, Ministral 3 8B/14B (14B for 12 GB machines only), and gpt-oss-20b as a stretch. Granite 4.0-H-Tiny is a `small` candidate. Use a q8 KV cache, and turn thinking off for the format step |
| CR-overall-16 | `checker` default is MiniCheck-Flan-T5-Large (MIT, 0.8B, CPU); Granite Guardian 3.3 8B is TRIAL. **Bespoke-MiniCheck-7B (CC BY-NC) is rejected** for both shipped and eval use, to avoid licence ambiguity in a public repo. This supersedes the reviewer doc's "eval-only" allowance |
| CR-overall-17 | Eval runner: Inspect AI (MIT) is TRIAL as a runner over our own scorers. promptfoo is TRIAL for the injection gate, with telemetry and remote red-team generation off. DeepEval is WATCH; Ragas and openai/evals are rejected |
| CR-overall-19 | Generator stack: Typst (typst-py), reportlab (adversarial layouts), docxtpl (LGPL, unmodified), Faker (names always prefixed `SYN-` and screened against the registry snapshots so no real company is impersonated), augraphy (pinned) |
| CR-overall-20 | `eval/stats.py`: Wilson intervals via `scipy.stats.binomtest(...).proportion_ci('wilson')` plus our own case-clustered bootstrap; the seed goes in the pre-registration file |
| CR-overall-21 | GEPA prompt optimisation (Should): dev split only, never sealed, and the optimised prompt version is frozen before the sealed run |
| CR-overall-22 | OpenRouter web plugin: allowed only as one cloud SearchProvider, subject to the §B terms gate; fetch-then-verify still applies to every citation it returns |
| CR-overall-02 | Parser second route: Docling (MIT) + granite-docling-258M (Apache-2.0), decided by a bake-off on real public PDFs against pdfplumber + Tesseract/RapidOCR. pdfplumber remains route 1 |
| CR-overall-03 | **Weights licence registry + CI gate.** Every model in a profile declares a licence. These are rejected for the shipped image: Marker, Surya and Chandra weights (revenue caps), Qwen2.5-VL-3B (non-commercial), MinerU (extra terms and telemetry) and Bespoke-MiniCheck-7B. Other rejections: AGPL server components (self-hosted Firecrawl, Skyvern, SearXNG) and GPL pywb / Nominatim |
| CR-overall-04 / -36 | **Telemetry off by default everywhere**, and the private network-off gate enforces it: NEXT_TELEMETRY_DISABLED=1, PHOENIX_TELEMETRY_ENABLED=false, PHOENIX_ALLOW_EXTERNAL_RESOURCES=false, Langfuse TELEMETRY_ENABLED=false, promptfoo and DeepEval opt-outs, HF_HUB_OFFLINE=1. The `next build` and console load are also checked network-off. Phoenix (ELv2) is allowed as a dev-only trace sink and never in `private` |
| CR-overall-05 | OFFLINE_SNAPSHOT on-disk format = WARC 1.1 via warcio (Apache-2.0) with digests; `Snapshot.manifest` references the WARC records; trafilatura ≥1.8 (Apache) for text |
| CR-overall-07 | Entity resolution: Splink (MIT) on DuckDB + cleanco + rapidfuzz for vendor_discovery and prequal; libpostal is optional; self-hosted Nominatim is rejected (GPL data stack) in favour of registry addresses + postal centroids |
| CR-overall-08 | FastMCP's auto-wrap of FastAPI is for dev only. Specialist tools stay hand-designed (FastMCP's own guidance) |
| CR-overall-09 | Change detection for freshness (optional, cloud/dev): periodic re-fetch with a content-hash compare that feeds `check_freshness` |
| CR-overall-34 | Frontend choices locked: @xyflow/react + elkjs (EPL-2.0 option); TanStack Table v9 + Virtual; react-pdf 11 with **local** worker, cMaps, fonts and wasm; shadcn/ui + Radix + cmdk; visx (delivery bands and Gantt, our own) + Recharts; @rjsf/core + shadcn theme; native EventSource + sse-starlette; zustand + react-query. Monaco only with a local loader. SVAR Gantt is rejected (critical path is PRO-only) |
| CR-overall-35 | OTel export mapped to `semantic-conventions-genai` v0.1.0 (pinned; Development status). Prompts and completions are exported only as `gen_ai.*_ref` attributes, never inline. The exporter is off in `private` |
| CR-private_deployment-07 | §2.8 corrected: the host DROP rule is the egress control on `edge` (done in §2.8) |
| CR-private_deployment-05/06, schedule_risk-05/06, compliance-04/05/06, product_discovery-03/04/05, vendor_discovery-04/05, prequal-05/06, lead_time-04/05, bid_leveling-05/06/07, reviewer_challenger-04/05 | Accepted, as folded into §A–§C above |

### G. R4 shared-data addendum (CR-overall-38..45 = R4-01..08)

| CR | Decision |
|---|---|
| CR-overall-38 | **SAM.gov access.** A personal key without a SAM role allows only 10 requests/day for Entity, Exclusions and Awards; with a role or non-federal system account it is 1,000/day. A teammate (Sohan) applies for a role. The **default path is offline**: the monthly Public Entity Extract plus the daily Exclusions file, snapshotted. Live calls are an optional cloud adapter. SAM terms ban scraping and require D&B attribution |
| CR-overall-39 | **Escalation indices.** There is no producer price index specific to diesel generator sets. bid_leveling uses a documented proxy basket (motors/generators + internal-combustion engines WPU1194), flagged `proxy=true` in every escalation finding. Exact series: transformers WPU117409, switchgear PCU335313335313. Use BLS API v2 (500 queries/day with a key) and snapshot. ENR is excluded (copyrighted subscription data) |
| CR-overall-40 | **Datasheets are user-supplied only.** Caterpillar's terms forbid robots, copying and AI/ML use; other makers are unchecked. No specialist crawls manufacturer sites for datasheets. product_discovery may fetch a single maker page for fetch-then-verify only where `sources.yaml` records the terms as checked and allowing it; otherwise it emits HUMAN_LOOKUP_REQUIRED |
| CR-overall-41 | **Licence tiers for corpora.** *Committable to the public repo:* CUAD, ContractNLI (CC BY 4.0), DocLayNet, PubTables-1M (CDLA-Permissive), GLEIF (CC0), SEC EDGAR. *Runtime download, eval-only:* LLM-AggreFact (CC BY-ND, gated). *Rejected:* SciFact and OmniDocBench (non-commercial); OpenCorporates in the default build (paid, internal-use licence) |
| CR-overall-42 | **Realism anchors for the generator.** UFGS 26 32 15 (05/24), 26 33 53 (08/25) and 01 33 00, the SD-01..SD-11 submittal-type definitions; the DC DGS generator bid tab (Jan 2024, including NO BID cells); and a public Kohler submittal package, for structure only (not committed to the repo) |
| CR-overall-43 | **Schedules.** There is no licence-clean, realistic data-center XER. Use the MPXJ test fixtures (LGPL-2.1) for parser CI only; the generator writes synthetic XER/MSPDI for every eval case |
| CR-overall-44 | **State licence bulk files** for prequal: Virginia DPOR (refreshed every 5 business days; the Northern Virginia market), California CSLB, Texas TDLR (daily) and Florida DBPR, snapshotted with their terms recorded |
| CR-overall-45 | **Lead-time anchors and a reviewer test case.** Wood Mackenzie / American Clean Power, Q2 2025 (power transformers 128 weeks, GSU about 143, switchgear about 44); DOE's Jul 2024 report to Congress. The NIAC Jun 2024 DRAFT contains an evidently wrong "2 to 41 years" figure. It becomes a planted reviewer_challenger / lead_time adversarial case, and a draft-status source is ranked lowest. CBRE, JLL and Sightline reports are context only, with no evidence rows |

### E. Suite-wide rules added to every specialist (§S.11 and §S.8)

1. A confidence band is **never** taken from a local model's verbalised confidence (C19). Bands come from code (verifier results, agreement across pass^k, evidence counts).
2. Only local-safe schemas go to a local model (CR-overall-14). Two-step extract-then-format is the default.
3. Long inputs to local models are chunked by page or section. The C14 finding is "up to 59% loss on >64K-token inputs", so no local call exceeds the profile's `max_context`.
4. The `checker` alias is available to every V5 check. The reviewer stays on a different provider or family from `strong` in cloud, and `run.reviewer_same_family` records any deviation.

### F. Cross-document fixes (applied in the second propagation pass, 27 Nov)

The tool-name, field-name and handoff-shape mismatches reported by the nine repair agents are tracked in `context/PROPAGATION_LOG.md`. The integration owner applies them to each per-specialist DOC2 and records each one in that doc's §S.14 revision log as "v1.1.1 propagation". This section stays authoritative on any conflict.

### H. Status at the DOC2 gate (27 Nov) and items deferred to DOC3

**Status.** All nine per-specialist DOC2s are at v1.1.1 and conform to v1.3. The second propagation pass is applied: every reported tool-name, field-name and handoff-shape mismatch is resolved, the integration owner made two last wording fixes, and the remaining live [VERIFY] items (0–4 per doc) each carry a fallback.

**DOC3-overall must lock:**
1. **Delivery-clock vocabulary.** Today lead_time's `bid_delivery_claim.delivery_clock_start` takes phrase values (ARO / after_approved_drawings / after_release / unspecified) and schedule_risk takes `MilestoneEvent` or UNKNOWN; bid_leveling emits both. DOC3 locks one shared `ClockStart` = `MilestoneEvent` + `UNKNOWN`, and lead_time's ClockPhrase becomes the raw-text input that code maps onto it.
2. **Exact Pydantic models** for the shared types in §2.15 A, the registries in §B, the RunEvent kinds in §C and the domain-event registration mechanism.
3. **vendor_discovery code map** for `ats` and `crah` (proposed, unconfirmed), plus the remaining NAICS/MasterFormat entries.
4. **Per-specialist "Console panel" sections** (DOC3 per agent), using the §2.14 views and the §2.15 C events.

**Open data and terms tasks (non-coder tracks):**
- **Sohan:** apply for a SAM.gov role (CR-overall-38); confirm the CSLB terms page and the DOL OSHA violation endpoint.
- **Arya:**
  - extract the DOE Jul 2024 lead-time row from the primary PDF;
  - record the TX TDLR, NLR, Energy Solutions and VAWN reuse terms and each maker-site, state-register and association terms page in `sources.yaml`;
  - confirm the ETIM class codes;
  - inspect the EPA engine-certification spreadsheet columns.
- **Nilesh:** confirm the Langfuse telemetry variable name, a dev-only concern.

**Questions for the organisers:**
- What does "Finish First" mean?
- Does Kaya's front end speak AG-UI (CR-overall-37)?
- Do judges need the real-public snapshot files, or is a manifest enough?
- Does Amber fix an envelope or workflow engine?
