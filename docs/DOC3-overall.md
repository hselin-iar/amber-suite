# DOC 3 (overall) — Module & Coding Architecture

Project: Amber Specialist Suite · Version 1.1 (28 Nov 2026: rulings R8-R11, §3.16) · first issued 27 Nov 2026 · Builds on DOC1 v1.3 and DOC2-overall v1.3 (+ nine DOC2s v1.1.1)
Scope: the repo layout, every **shared** module (core, coordinator, evidence, verifier, store, LLM gateway, deployment gateway, run events, servers, generator, eval, console) and the **locked contracts** that all three coding tracks build against. Each specialist's internals live in `DOC3-<specialist>.md`, which must use only the contracts defined here; to change one, follow §3.13.

Team (DOC1 §1.0, 27 Nov): three coding tracks.
- **A** — Nilesh, Claude Code.
- **B** — Yash, Claude Code.
- **C** — Arya, Codex.

Sohan supplies data, red-team cases and rubrics. Proposed module ownership is in §3.12; DOC4 finalises it.

## Table of Contents
- §3.0 — Principles Applied in This Document
- §3.1 — Repository Layout
- §3.2 — Contract Package (core/contract)
- §3.3 — Evidence Layer & Document Ingestion (core/evidence, core/ingest)
- §3.4 — Verifier (core/verifier)
- §3.5 — Store, Ledger & Staleness (core/store)
- §3.6 — Agent Loop, Tools & Specialist Protocol (core/agent, core/tools, core/specialist)
- §3.7 — LLM Gateway (core/llm)
- §3.8 — Coordinator (core/coordinator)
- §3.9 — Deployment Gateway, Policy & Run Events (deployment/, core/events)
- §3.10 — Servers: MCP + HTTP + SSE (servers/)
- §3.11 — Generator, Eval Harness & Operator Console (generator/, eval/, ui/)
- §3.12 — Shared Surfaces & Proposed Ownership (Tracks A/B/C)
- §3.13 — Locked Shared Contracts & Change Process
- §3.14 — Per-Specialist DOC 3 Template
- §3.15 — Open Items Carried From DOC 2
- §3.16 — Rulings Log (R1–R11)

---

## §3.0 — Principles Applied in This Document

| Principle (reference) | Where it shows up |
|---|---|
| Dependency Rule (Clean Architecture §2) | `core/contract` and `core/domain` import nothing from infrastructure. Specialists import `core.*` interfaces, never adapters. Adapters are injected by `core/wiring.py` per deployment profile. An import-linter contract in CI enforces this |
| Deep modules (Ousterhout §6) | `evidence.cite()` / `verifier.verify()` hide parsing, OCR, stitching and normalisation. `coordinator.run()` hides the ledger, staleness, retries and gates. The gateway's `chat()` hides providers |
| Single source of truth | Pydantic models in `core/contract` generate the JSON Schema (MCP and HTTP), the TypeScript types (UI) and the golden fixtures. No schema is written by hand twice |
| Define errors out of existence | `abstained` and `needs_human` are results, not exceptions. Exceptions are reserved for `error` status and are mapped to the §2.5 error registry at one boundary (`core/errors.py`) |
| Open/closed | A new specialist means a new folder plus a `SPECIALIST` registration. A new rule is a rule-pack entry. A new provider is an adapter. A new domain event is a declared schema. No core edits |
| Ports & adapters | Every outside dependency has a Protocol in `core/ports.py` (LLMClient, SearchProvider, FetchProvider, RegistrySource, Clock, BlobStore, EventSink) with fakes in `tests/fakes/` |
| Pipeline/agentic parity (bet B) | One `ToolSet` per specialist. `AgentLoop` and `PipelineRunner` both consume it, so A9 compares orchestration only |

---

## §3.1 — Repository Layout

```
amber-suite/
├── AGENTS.md                      # single source of agent rules (Codex reads natively)
├── CLAUDE.md                      # one line: "@AGENTS.md" (Claude Code import) + Claude-only tips
├── pyproject.toml / uv.lock       # Python 3.12; ruff; pyright strict; import-linter contracts
├── Makefile                       # setup · test · eval · gen · schemas · ui · private-up · gates
├── config/
│   ├── profiles/{cloud,hybrid,private}.yaml       # deployment profiles (§3.9)
│   ├── jurisdictions/{private_us_conservative,us_federal_default}.yaml
│   ├── models.yaml                # role alias → provider/model per profile + capability blocks
│   ├── sources.yaml               # every external source + terms gate fields (§2.15 B)
│   ├── licences.yaml              # weights + dataset licence registry (CR-overall-03)
│   └── rulepacks/<specialist>.yaml  # thresholds; every value cites its basis or "tune on dev"
├── src/amber/
│   ├── core/
│   │   ├── contract/              # §3.2 LOCKED: envelope, request, finding, evidence, registries, events
│   │   ├── domain/                # pure maths: units (pint), dates/calendars, cpm, stats, money
│   │   ├── evidence/              # §3.3 locators, cite(), quote normalisation
│   │   ├── ingest/                # §3.3 pdf→pages/tokens/tables; OCR/VLM routes; stitcher; hidden-text
│   │   ├── verifier/              # §3.4 V1–V4 (+V5 hook)
│   │   ├── store/                 # §3.5 SQLAlchemy Core tables, repositories, ledger, staleness
│   │   ├── agent/                 # §3.6 AgentLoop, PipelineRunner, budgets, repair
│   │   ├── tools/                 # §3.6 shared read-only tools (read_page, get_table, search_doc, …)
│   │   ├── specialist.py          # §3.6 Specialist protocol + registry
│   │   ├── llm/                   # §3.7 gateway, adapters, local-safe schema, two-step format
│   │   ├── coordinator/           # §3.8 sizing, plans, scheduler, gates, follow-ups, controls
│   │   ├── events/                # §3.9 RunEvent emitter, TraceBlob store, SSE fan-out, reducer
│   │   ├── fetch/                 # SearchProvider/FetchProvider adapters, FetchReceipt, WARC snapshots
│   │   ├── ports.py               # Protocols (DIP)
│   │   ├── errors.py              # exception → error-code mapping (one boundary)
│   │   └── wiring.py              # composition root: profile → adapters
│   ├── specialists/
│   │   ├── bid_leveling/          # each: specialist.py · tools.py · rules/ · prompts/ · models.py · domain/
│   │   ├── compliance/
│   │   ├── schedule_risk/
│   │   ├── lead_time/
│   │   ├── prequal/
│   │   ├── product_discovery/
│   │   ├── vendor_discovery/
│   │   └── reviewer/
│   ├── deployment/                # §3.9 egress guard, classification, EgressLog chain, posture, audit, compare
│   ├── servers/                   # §3.10 mcp_app.py (one MCPServer per specialist + suite), http_app.py (FastAPI)
│   ├── generator/                 # §3.11 seeded document/case generator (Typst/reportlab/docxtpl/Faker/augraphy)
│   └── eval/                      # §3.11 harness, scorers, stats, ablations, prereg, scorecard
├── ui/                            # §3.11 Next.js operator console (TypeScript strict)
│   ├── src/contract/              # GENERATED from JSON Schema — never hand-edited
│   └── …
├── data/                          # gitignored: projects/, blobs/, snapshots/ (WARC), weights/
├── fixtures/                      # committed: golden envelopes per tool, recorded LLM replays, small PDFs
├── datasets/                      # committed only if licence tier = committable (CR-overall-41)
├── deploy/                        # compose.yml, private.yml, Dockerfiles, host egress rule scripts
├── tests/                         # unit/ · contract/ · integration/ · e2e/ · gates/ · fakes/
└── docs/                          # DOC1…DOC5 copies + ADRs
```

**Rules:**
- Top-level folders under `src/amber` name the domain ("screaming architecture").
- `specialists/*` may import `amber.core.*` (public names in each package's `__init__`), never another specialist and never `amber.deployment` internals. Enforced by import-linter.
- `ui/src/contract` is regenerated by `make schemas`; CI fails if it is stale.

---

## §3.2 — Contract Package (core/contract)

```
MODULE STRUCTURE:
  core/contract/
    ├── base.py          : StrictModel / OpenModel bases, ID types, semver constant
    ├── shared_types.py  : Region, EquipmentClass, Money, Quantity, DateRange, ClockStart  (LOCKED)
    ├── registries.py    : every shared enum/registry (§2.13 + §2.15 B)                    (LOCKED)
    ├── evidence.py      : Locator, Evidence, FetchReceipt                                  (LOCKED)
    ├── finding.py       : Finding, Value, Confidence, Interval                             (LOCKED)
    ├── envelope.py      : Request, Envelope, OpenItem, HandoffRequest, Assumption, CheckRun,
    │                      DependsOn, Review, ErrorItem, RunInfo, ModelRuntime, Access       (LOCKED)
    ├── decisions.py     : HumanDecision (+ kind payloads)                                  (LOCKED)
    ├── events.py        : RunEvent, event kinds, payload models, TraceBlobRef              (LOCKED)
    ├── tasks/           : one module per specialist, named by FOLDER (compliance.py, schedule_risk.py, …;
    │                      deployment.py): task + payload models + SUBJECT_FAMILY map (owned per track)
    └── export.py        : JSON Schema / TS / fixtures generation (make schemas)
  tests/contract/        : golden fixtures validate; approval-free vocabulary test; schema snapshot diff
```

**Shared surfaces:** this whole package except `tasks/<specialist>.py` is locked (§3.13). `tasks/<specialist>.py` belongs to the specialist's owner track, but a field read by another specialist is a locked seam field (§3.13 L-12).

**Function and class design:**
- `StrictModel` (`extra="forbid"`, frozen) for inputs; `OpenModel` (`extra="ignore"` on read) for outputs. This implements "inputs strict, outputs tolerant" from §2.5.
- `export.build_all() -> None` writes `schemas/*.json` (2020-12), `ui/src/contract/*.ts` (json-schema-to-typescript) and `fixtures/schema_snapshot.json`.
- `ids.py`: `finding_id(type, subject_ids, evidence_ids)`, `subject_key(subject_family, subject_ids)` and `result_id(payload, inputs)`. Each is a sha256 over canonical JSON (sorted keys, no whitespace), truncated to 26 base32 characters and prefixed (`F-`, `SK-`, `R-`, `E-`, `WEB-`).

**Error handling.** Validation errors become `SCHEMA_INVALID` with `field` set to the JSON pointer, raised only at server boundaries.

**Edge cases:**
- Unknown output fields from a newer minor version are ignored.
- An unknown enum value in an *output* is mapped to `other`, with a `checks_run` warning.
- An unknown enum value in an *input* is rejected.

**Testing:**
- Golden fixtures per tool.
- A hypothesis round-trip property: `model → json → model` is equal.
- An approval-vocabulary test that scans every enum for forbidden words (approved, equivalent, qualified, licensed, guaranteed, certified_compliant).
- A schema snapshot diff in CI, so a change to a locked model needs a CR label on the PR.

(The concrete model definitions are in §3.13.)

---

## §3.3 — Evidence Layer & Document Ingestion (core/evidence, core/ingest)

```
MODULE STRUCTURE:
  core/ingest/
    ├── register.py      : register_document(scope_id, path|bytes, doc_type, provenance) → Document
    ├── pdf_text.py      : pdfplumber words/chars with bboxes, ruled tables (route "text")
    ├── render.py        : pypdfium2 page images (PNG, 150/300 dpi) for UI + OCR + VLM
    ├── ocr.py           : Tesseract (default) | RapidOCR (trial) → tokens with bboxes (route "ocr")
    ├── vlm.py           : optional page → structured JSON via gateway role `vlm` (route "vlm")
    ├── docling_route.py : TRIAL second route (CR-overall-02), behind a feature flag
    ├── router.py        : per-page route choice (text-layer density, garbled-char ratio, table borders)
    ├── stitch.py        : split-table stitching across pages (header repeat + column x-alignment)
    ├── hidden.py        : hidden/off-page/white/tiny text detector → findings `hidden_text_present`
    └── web.py           : WEB- documents from FetchReceipt + WARC record → text tokens (trafilatura ≥1.8)
  core/evidence/
    ├── locator.py       : Locator model helpers; bbox union; char-span ↔ token mapping
    ├── cite.py          : cite(document_id, locator, quote?) → Evidence (unverified)
    ├── normalize.py     : quote normalisation (NFKC, whitespace, ligatures, hyphenation, unicode minus)
    └── numbers.py       : numeric parsing with locale + unit capture; cross-check vs raw words
```

**Shared surfaces:** `Document`, `Page`, `Token`, `Table` and `Evidence` tables (§3.5). `Locator` and `Evidence` are locked (§3.13).

**Function design:**
- `register_document` hashes the bytes (sha256 = `document_version_hash`) and is idempotent per hash. It writes provenance JSON: `synthetic`/`public`/`user`, generator version, seed, source URL and licence tier.
- `router.choose(page) -> Route`. The rules are deterministic, and the thresholds live in `config/ingest.yaml`. Every route decision is logged as a `tool.call` (`ocr_page` / `vlm_page`) when an agent asks for it, or as `step.*` during ingestion.
- `cite()` never invents text. It reads the tokens under the locator, builds the canonical quote and returns an `Evidence` with `verified=False`. Verification is §3.4's job (SRP).
- A VLM-route result is always tier `document_vlm` and must pass V2 against the OCR or text tokens of the same region where they exist. Otherwise it is `claim_only`.

**Error handling:**
- An encrypted PDF gives `DOCUMENT_MISSING` with an open item asking for an unlocked copy.
- A zero-text, unreadable page triggers the OCR route. If OCR confidence is below the threshold, the page yields a finding `page_unreadable`, never silence.

**Edge cases:**
- Rotated pages: rotation is normalised before bboxes are taken.
- Multi-column text: x-clustering is applied.
- Ligatures and hyphenation are handled in `normalize`.
- Decimal commas are handled by the locale in `numbers`.
- Scanned signatures are skipped.
- Tables without borders go to the Docling route when it is enabled, else to the VLM route.
- Duplicated header rows are removed by the stitcher.
- Hidden text is reported, never followed (injection).

**Performance:**
- Pages are parsed lazily on first access and cached by (hash, page, route).
- OCR runs in a worker process pool.
- Page images are rendered on demand at 150 dpi for the UI and at 300 dpi for OCR.

**Testing:**
- Unit: the 60/60-rows regression from the bake-off; the decimal-corruption canary; stitch cases; hidden-text cases.
- Integration: generator PDFs with planted layouts; `ingest → cite → verify` round trip.
- An OOD set of real public PDFs, used for the router only.

---

## §3.4 — Verifier (core/verifier)

```
MODULE STRUCTURE:
  core/verifier/
    ├── checks.py   : V1 locator resolves in scope & doc version current
    │                 V2 quote matches tokens under locator (normalised; ≥ threshold, exact for numbers)
    │                 V3 claimed value parses from quote and equals claim (units via pint; tolerance per field)
    │                 V4 claim-type fit (e.g. a "max" claim cites a ≤/maximum phrase; side/tier allowed for claim)
    ├── v5.py       : hook → reviewer/checker (judgment claims only); never called inline by specialists
    ├── repair.py   : located repair messages ("V3 failed: quote says 15 s, claim says 10 s at p.14 bbox…")
    └── api.py      : verify(evidence, claim) → VerifierResult; verify_finding(finding) → list[VerifierResult]
```

**Contract.** `VerifierResult {evidence_id, finding_id?, checks: {V1..V4: pass|fail|skipped, reason}, verified: bool, repairable: bool, message}`. This is emitted as a `verifier.result` event (§3.9).

**Rules:**
- A finding is released only if **every** evidence it cites has `verified=True`.
- A claim without evidence is dropped in pass 2 (§2.3).
- At most 2 located repairs per claim (budget in `AgentLoop`), then abstain for that claim.
- Number matching is exact after normalisation: never fuzzy for numerics.
- Fuzzy matching applies to prose only (rapidfuzz `token_set_ratio` ≥ the configured threshold).

**Testing:**
- Property tests: a perturbed quote fails V2; a wrong unit fails V3; an out-of-scope locator fails V1.
- An independent re-extraction script (`eval/reextract.py`) shares **no code** with the verifier (a separate parser path) and confirms ≥98% of locators (F2).

---

## §3.5 — Store, Ledger & Staleness (core/store)

```
MODULE STRUCTURE:
  core/store/
    ├── schema.py        : SQLAlchemy Core Table objects for every §2.6 entity + v1.1–v1.3 additions
    ├── migrations/      : Alembic; one revision per locked-contract change
    ├── repos/           : DocumentRepo, FindingRepo, EvidenceRepo, ResultRepo, OpenItemRepo,
    │                      DecisionRepo (append-only), CompanyRepo, ProductRepo, EvidenceRowRepo,
    │                      SnapshotRepo, FetchReceiptRepo, EgressLogRepo, RunEventRepo, TraceBlobRepo
    ├── ledger.py        : Step ledger (idempotency_key = hash(request_id, specialist, step, input_fingerprint))
    ├── staleness.py     : Edge writes; BFS invalidation; early cutoff by output_hash; changes(since)
    └── scope.py         : ScopeGuard — every read takes scope_id; price/vendor_confidential column gates
```

**Tables added beyond DOC2-overall §2.6** (from the CRs accepted in §2.13 and §2.15):
- `CompanyRedirect`, `CompanyIdentifier`, `CompanyAlias`, `CompanySite`, `CompanyLink`
- `FetchReceipt`, `RunEvent`, `TraceBlob`, `BudgetLedger`
- EgressLog hash-chain columns
- `Finding.subject_key`, `Finding.dispute_state`, `Finding.check_status`, `Finding.target_finding_ids`
- the `EvidenceRow` v1.1 fields

**Key functions:**
- `ledger.claim(step_key) -> Claimed | AlreadyDone(output_ref)` lets resume skip completed steps (F3).
- `staleness.record_edges(child, parents[])` is called by the shell with **what the agent actually read** (tool-call log), not what it was given.
- `staleness.invalidate(parent_ref) -> list[stale_ref]` runs a BFS over `Edge`. A recompute whose `output_hash` is unchanged stops propagation (early cutoff) and emits `finding.recomputed{early_cutoff:true}`.
- `scope.read(...)` raises `SCOPE_VIOLATION` (blocked) on a cross-scope read. Prices are readable only when `access.price_view` is true.

**Concurrency.** SQLite runs in WAL mode with a single writer queue (an asyncio task) and parallel readers. The RunEvent `seq` is assigned in the writer queue per run, so it is gap-free and ordered.

**Edge cases:**
- A partial run is interrupted: steps stay `running`, and a startup sweep marks them `interrupted`. Resume re-claims them.
- Two requests share a `request_id` with different inputs: `SCHEMA_INVALID` ("idempotency key reuse with different input").

**Testing:**
- The staleness suite: a datasheet revision invalidates exactly its dependants; a recompute with identical output stops propagation.
- The ledger resume test.
- A scope canary: a planted price string never appears in another scope's outputs or traces.

---

## §3.6 — Agent Loop, Tools & Specialist Protocol (core/agent, core/tools, core/specialist)

```
MODULE STRUCTURE:
  core/specialist.py   : Specialist Protocol + registry decorator
  core/agent/
    ├── loop.py        : AgentLoop — plan→tool→observe; budgets; terminal guarantee; event emission
    ├── pipeline.py    : PipelineRunner — same ToolSet, fixed order from the specialist's PIPELINE spec
    ├── budget.py      : Budget(tools, tokens, cost, wall_ms) by task size; set_budget control hook
    ├── two_pass.py    : pass 1 evidence collection → pass 2 claims referencing evidence_ids only
    ├── repair.py      : feeds verifier messages back (max 2 per claim)
    └── prompts.py     : prompt registry (versioned files; prompt_version recorded per llm.call)
  core/tools/
    ├── base.py        : Tool[ArgsModel, ResultModel] — name, description, read_only=True, scope-locked
    └── shared.py      : read_page, get_table, search_doc, ocr_page, vlm_page, get_finding,
                         convert_units, calc, cite (pass-1), list_documents
```

**Specialist protocol (locked; §3.13 L-10):**

```python
class Specialist(Protocol):
    id: SpecialistId                       # e.g. "bid_leveling"
    version: str                           # semver of the specialist
    tools: Mapping[str, ToolEntry]         # MCP tool name (prefix.verb_object) -> ToolEntry
    def toolset(self, ctx: RunContext) -> ToolSet: ...      # agent-visible tools (read-only)
    def pipeline(self, tool: str) -> PipelineSpec: ...      # fixed order for A9 / OOD fallback
    def rules(self) -> RulePack: ...                        # deterministic shell rules (ID'd)
    async def run(self, tool: str, req: Request, ctx: RunContext) -> Envelope: ...

@dataclass(frozen=True)
class ToolEntry:
    task_model: type[StrictModel]          # core/contract/tasks/<specialist>.py
    result_types: tuple[str, ...]          # finding types it may emit
    size_default: TaskSize
    description: str                       # agent-facing; a product surface (DOC1 §1.1)
```

**RunContext (locked, L-10; DOC3 ruling R5, 27 Nov).** Every specialist hook and tool receives exactly this object; no specialist reaches around it.

```python
@dataclass(frozen=True)
class RunContext:
    run_id: str; request: Request; specialist_id: SpecialistId; tool: str
    size: TaskSize; mode: Literal["agentic","pipeline"]; access: Access          # access set by coordinator
    scope_ids: frozenset[str]                     # every scope this run may read
    profile: ProfileView                          # read-only (tasks/deployment.py): id, hash, kind, version, location_policy, web_mode, max_budgets, handoff_gate, max_parallel_units, max_context, flags, specialists
    jurisdiction: JurisdictionView                # read-only jurisdiction profile (document_precedence, prequal.*, CG gates)
    rulepack: RulePackView                        # read-only thresholds for this specialist (+ version)
    clock: Clock                                  # injectable time (tests); never datetime.now() in specialists
    budget: BudgetHandle                          # .remaining(), .charge(tools=, tokens=, cost=), .exhausted
    llm: LLMGateway                               # .chat(role, ...) — role aliases only
    docs: DocumentReader                          # pages/tokens/tables/cite, scope-checked
    findings: FindingReader                       # upstream findings by id, field-allowlisted, price-gated;
                                                  #   may also be a FindingEvidenceReader: + .evidence(evidence_id), scope-checked, price-redacted (CR-DOC3-reviewer_challenger-02, additive)
    store: SpecialistStore                        # repos for this specialist's own tables + Edge recording
    fetch: FetchGateway | None                    # SearchProvider/FetchProvider (None when the tool needs no web)
    registries: RegistryReader                    # snapshot loaders (SAM extract, licence files, …) by source_id
    events: EventHandle                           # .emit(kind, payload) — core kinds + registered domain kinds
    blobs: BlobHandle                             # TraceBlob put/get with data_class
    verifier: VerifierHandle                      # .verify(evidence, claim), .verify_finding(f)
    follow_up_parent: SpecialistId | None         # R10: set by the coordinator on a follow-up child run (the parent specialist), else None
    depth: int                                    # R10: handoff depth of this run (0 = direct call; follow-up children are 1; the coordinator refuses depth 2)
```

`follow_up_parent` and `depth` are written by the coordinator only. On a follow-up child run the coordinator also sets `request.caller` to the parent specialist id, so a specialist may read either; `ctx.follow_up_parent` is the one to use in new code. No specialist reads any other source for run provenance.

The default `run()` comes from `core.specialist.BaseSpecialist`: validate → scope lock → budget → `AgentLoop|PipelineRunner` → verifier → `rules().apply()` → gates → confidence → status → envelope. Specialists override hooks (`pre_core`, `plan_core`, `post_core`, `assemble`) rather than `run()`. **`plan_core(ctx) -> CorePlan`** (optional; DOC3 ruling R7, merging CR-DOC3-compliance-04 and CR-DOC3-prequal-06): `CorePlan{phases: list[Phase], units: list[CoreUnit] | None}`. Phases run in order; within a phase, each `CoreUnit` (e.g. one vendor, one document) runs its own AgentLoop/PipelineRunner with a narrowed context (`dataclasses.replace(ctx, scope_ids=…, budget=child_budget)`), in parallel up to `profile.max_parallel_units`. Unit results are merged before the verifier and rules. The default is one phase with one unit, which is exactly the old behaviour, which keeps the shell identical across specialists (bet B).

**`Phase` and `CoreUnit` (locked, DOC3 ruling R8, 28 Nov).** The field sets proposed in DOC3-spec_submittal_compliance §P.3.4 and reused by bid_leveling, schedule_risk, vendor_discovery and prequal are adopted, with `Phase.name` widened to `str`:

```python
class Phase(StrictModel):
    name: str                        # specialist-defined, unique within the plan (e.g. "build", "claims", "reread")
    toolset_phase: str               # selects the specialist's tools.build_toolset(ctx, state, phase)
    prompt_ids: list[str]            # prompt files used by this phase
    budget_share: Decimal            # fraction of ctx.budget; shares of one plan sum to 1.0 (a reserve is allowed)
    per_unit: bool = False           # True: run once per CoreUnit; at most one phase per plan may set it
    guard: str | None = None         # name of a RunState predicate; when false the phase is skipped with no model call

class CoreUnit(StrictModel):
    unit_id: str                     # e.g. company_id or document_id; unique within the plan
    scope_ids: frozenset[str]        # narrowing only: must be a subset of ctx.scope_ids
    sub_budget: BudgetHandle         # child of ctx.budget; charges roll up; floor of one tool call
```

`CorePlan.units` applies to the one phase with `per_unit=True`; all other phases are single-unit. Units run in parallel up to `profile.max_parallel_units` (a specialist may lower it, never raise it). A unit that exhausts its budget ends `partial` without stopping its siblings; the merged result is `partial` if any unit was. The runner emits `step.*` events with `unit_id` so the console can show per-unit progress.

**`pre_validate` (optional hook, DOC3 ruling R9, 28 Nov).** `BaseSpecialist.pre_validate(self, raw_task: dict, ctx: RunContext) -> Envelope | None` runs before Pydantic validation of `Request.task`. The default is a no-op returning `None`. A specialist uses it only for a raw-key scan that must produce `blocked POLICY_BLOCKED` rather than `SCHEMA_INVALID` (forbidden action keys, price keys, commitment words). A returned envelope ends the run; `None` continues to validation. It never mutates the task and never calls a model. Specialists written as `pre_validate(raw_task)` take `ctx` as a second argument.

**AgentLoop guarantees:**
- Always returns a terminal status.
- Never calls a write tool.
- Never passes text from a document as a tool target (tools take IDs).
- Logs every call as `llm.started/llm.call` and `tool.started/tool.call` events with `span_id` and `node_id`.
- On a `pause_run` control, it finishes the current step and checkpoints.
- Budget exhaustion gives `partial` (with the unfinished work in open items) or `abstained` (if nothing verified). The status is never `error`.

**Testing:**
- Recorded-LLM replays (fixtures) for deterministic loop tests.
- A budget-exhaustion test.
- A pause/resume test.
- A parity test: agentic and pipeline modes over the same ToolSet produce schema-identical envelopes.

---

## §3.7 — LLM Gateway (core/llm)

```
MODULE STRUCTURE:
  core/llm/
    ├── gateway.py      : chat(role, messages, tools?, response_schema?, ctx) → ChatResult
    ├── openai_compat.py: the one adapter on the `openai` SDK (base_url per provider) — cloud + llama-server
    ├── anyllm.py       : TRIAL adapter for providers without OpenAI-compatible endpoints (any-llm-sdk)
    ├── capabilities.py : per-provider capability block (json_schema, tools, logprobs, vision, max_context, reasoning)
    ├── local_safe.py   : schema down-converter (no nested $ref, no prefixItems, no anyOf beside properties,
    │                     min/max only on integers) + post-validation against the full schema
    ├── two_step.py     : extract-free-text → format-to-schema (default for LOCAL; optional for CLOUD)
    ├── checker.py      : client for the `checker` CPU service (MiniCheck-Flan-T5-L) — V5 support
    └── cost.py         : token → cost estimate table per model (config), recorded in llm.call
```

**Role aliases** (locked): small, mid, strong, reviewer, vlm, checker. `config/models.yaml` maps each alias per profile to `{provider, base_url, model_id, capabilities}`.

**Invariants:**
1. The profile, never the code, picks LOCAL vs CLOUD.
2. A LOCAL alias that is down gives `MODEL_UNAVAILABLE` and is **never** rerouted to cloud.
3. Every request goes through `deployment.egress.check()` before the socket opens (§3.9).
4. `reviewer` must resolve to a different provider or family than `strong` in cloud. Otherwise `run.reviewer_same_family=true` and a `checks_run` warning.
5. Confidence is never read from model text (§2.15 E1).

**Dependency rule.** Only `openai`, `httpx` and, optionally, `any-llm-sdk`. **LiteLLM is banned** (CI gate). No provider SDK is imported outside `core/llm`.

**Testing:**
- An adapter contract test against a fake OpenAI-compatible server.
- `local_safe` conversion: property tests that converted schemas accept only what the full schema accepts, after post-validation.
- A cloud-fallback-forbidden test.

---

## §3.8 — Coordinator (core/coordinator)

```
MODULE STRUCTURE:
  core/coordinator/
    ├── sizing.py      : size(request) → Small|Medium|Large  (request type, doc count, scenario count)
    ├── plans.py       : plan templates (suite.assess_package etc.) → Plan{nodes, edges}; cycle check
    ├── scheduler.py   : runs nodes (asyncio), respects depends_on, budgets, operator gates
    ├── handoffs.py    : handoff_request → node (same_run) | child run (follow_up, depth ≤1) | open item
    ├── reviewer_trigger.py : trigger rules (judgment findings, agreement<1, blocking, near-tie, x-agent mismatch)
    ├── controls.py    : control commands (§2.14) → control.requested/applied/rejected
    ├── assemble.py    : package envelope from node envelopes (status precedence, open items merge)
    ├── freshness.py   : check_freshness / list_dependents / changes(since) for tools + UI
    └── api.py         : Coordinator.run(request) → Envelope; .control(cmd) → ControlResult; .state(run_id, at_seq)
```

**Status precedence when assembling:** error > blocked > needs_human > partial > abstained > complete. A package is `complete` only if every node is.

**Follow-up runs & shared effort budgets:**
- A child run gets a new correlation_id plus `parent_run_id` and `parent_node_id`, at depth 1.
- A follow-up requested from inside a follow-up becomes an open item (`EVIDENCE_INSUFFICIENT` / the specialist's code: depth 2 is refused per R10), and `LEAF_SPECIALISTS` drops reviewer handoffs. Shared effort `turn_budget` runs preserve `MAX_SPECIALISTS`, depth-1, leaf, egress, and access limits while counting nested/spawned calls against the shared budget; budget exhaustion preserves completed findings and skips remaining unstarted branches cleanly (`BUDGET_EXHAUSTED`, package `partial`).
- Operator gating comes from the profile: `handoff_gate: auto|operator`, default operator for Large runs and for every follow-up; shared-budget chat runs use a five-second timed review window (`HANDOFF_REVIEW_SECONDS = 5`) resolved atomically as `operator` or `automatic` on timeout.

**Controls:** each control is idempotent by `command_id` and authorised by the caller's role. `switch_profile` affects new runs only. `pause` sets a flag checked between steps. `set_budget` is capped at the profile maximum.

**Testing:**
- A cycle-rejection test.
- Follow-up depth-limit tests.
- A status-precedence table test.
- Controls: pause/resume with no repeated steps, deny_handoff, set_budget cap.
- The Small-vs-Large cost comparison (F3).

---

## §3.9 — Deployment Gateway, Policy & Run Events (deployment/, core/events)

```
MODULE STRUCTURE:
  deployment/
    ├── profile.py     : load + hash profile; posture snapshot (deployment.check_profile)
    ├── egress.py      : check(call_kind, destination, data_class, caller) → Allow|Deny(rule_id)
    ├── classify.py    : data_class of a payload (public|internal|price|vendor_confidential|system)
    ├── redact.py      : hybrid-profile redaction (Sohan's table); redaction_map_hash
    ├── egress_log.py  : hash-chained EgressLog (seq, prev_hash, row_hash); verify_chain()
    ├── audit.py       : deployment.audit_run(run_id) → audit report (+ deployment.audit_completed event)
    ├── compare.py     : deployment.compare_runs(a, b) — aligned by subject_key
    └── posture/       : RT-01..RT-12 startup + CI checks (telemetry-off env, licence gate, LiteLLM gate, …)
  core/events/
    ├── emit.py        : Emitter.emit(kind, payload, *, run_id, span, node) → RunEvent (seq from store writer)
    ├── blobs.py       : TraceBlob put/get with data_class gate (price → price_view only)
    ├── sse.py         : fan-out per run; id=seq; Last-Event-ID resume; 15 s heartbeat
    ├── reducer.py     : fold(events) → RunState (same algorithm as ui reducer; golden-tested both sides)
    ├── domain.py      : registry for domain.<specialist_id>.<name> payload schemas
    └── otel.py        : optional exporter (semconv-genai v0.1.0 mapping); disabled in `private`
```

**Egress invariant.** No module opens a network socket except through `core/fetch` or `core/llm`, and both call `egress.check()`. A CI test monkeypatches `socket.connect` to fail if anything bypasses this.

**Testing:**
- Network-off gate: the gold set completes with zero packets (RT-10 procedure).
- EgressLog chain tamper test.
- Reducer golden tests, shared JSON fixtures between Python and TypeScript.
- Domain-event registration rejects undeclared kinds.

---

## §3.10 — Servers: MCP + HTTP + SSE (servers/)

```
MODULE STRUCTURE:
  servers/
    ├── mcp_app.py    : builds one `MCPServer` (mcp SDK v2) per registered specialist + `amber-suite`;
    │                   inputSchema/outputSchema from contract; structuredContent + JSON text duplicate;
    │                   strips outputSchema for callers negotiating 2025-11-25
    ├── http_app.py   : FastAPI routes (§2.7 + §2.14 + §2.15 C): POST /v1/{specialist}/{tool}, results,
    │                   findings, documents/pages, packages/readiness, changes, decisions, runs/{id}/events (SSE),
    │                   runs/{id}/state?at_seq, controls, open_items/{id}/impact, profile, health
    ├── auth.py       : API keys (callers), viewer/operator/named-human roles; sets Request.access server-side
    └── errors.py     : error envelope mapping; only `error` sets MCP isError
```

**Rule.** Servers contain no domain logic. Each handler is: validate → `coordinator.run` or `.control` → serialise. Tool descriptions come from `ToolEntry.description`.

**Testing:**
- MCP Inspector v2 `--cli` smoke in CI (list tools, call each with its golden input).
- An HTTP contract test against the OpenAPI snapshot.
- An SSE resume test.

---

## §3.11 — Generator, Eval Harness & Operator Console (generator/, eval/, ui/)

**generator/**:
- `families/<specialist>/<family>.py` turns `(seed, params)` into a case: documents + Amber request + answer key.
- `render/` holds Typst templates for specs, bids and datasheets, reportlab for adversarial layouts, docxtpl for Word-origin documents, and augraphy for scan noise.
- `names.py` generates Faker names with a `SYN-` prefix and screens them against the registry snapshots.
- `xer.py` writes synthetic XER/MSPDI files (via MPXJ write).
- `hero/syn_dc1_gen.py` builds the hero package.
- Every artefact carries provenance.
- Answer keys use the contract's finding types plus `planted_issue_id`.

**eval/**:
- `harness.py` runs (cases × specialist × mode × runs=3).
- `scorers/` holds per-field scorers, finding matchers by subject_key, and dangerous-error metrics.
- `stats.py` computes Wilson intervals and a clustered bootstrap.
- `ablations.py` covers A0–A9.
- `prereg.py` writes the hash-committed pre-registration.
- `reextract.py` is the independent citation check.
- `scorecard.py` writes `reports/scorecard.md` and a JSON copy.
- Inspect AI is a TRIAL runner, reached through an adapter.
- Splits are locked by hash, and the sealed split is readable only by `make eval-sealed` with an explicit flag.

**ui/** (Next.js App Router, TypeScript strict, stack locked by CR-overall-34):

```
ui/src/
  ├── contract/            GENERATED types
  ├── lib/sse.ts           EventSource wrapper (id=seq resume) → zustand event store
  ├── lib/reducer.ts       fold(events) → RunState (golden-tested against core/events/reducer.py)
  ├── lib/api.ts           react-query hooks over HTTP endpoints
  ├── components/          RunGraph (xyflow+elk) · TraceTimeline (TanStack Virtual) · EvidenceViewer
  │                        (react-pdf + bbox overlay) · LevelingGrid (TanStack Table) · DeliveryBands (visx)
  │                        · ComplianceMatrix · NeedsYouInbox (rjsf forms) · ReplayScrubber · CommandPalette (cmdk)
  │                        · ControlBar · EgressPanel · CompareView · Scorecard
  ├── panels/<specialist>/ domain panels (spec'd in each DOC3-<specialist> "Console panel")
  └── app/                 routes: / (mission control) · /runs/[id] · /runs/[id]/trace · /evidence/[doc]/[page]
                           · /packages/[id]/readiness · /needs-you · /changes · /audit · /compare · /scorecard
```

**UI rules:**
- No view computes domain values; views render events and envelopes.
- Every value is clickable to its evidence or its computed provenance.
- No CDN, no remote fonts, telemetry off.
- Deep links on every route.

**Testing:** Playwright E2E for four flows (§2.14), plus reducer parity.

---

## §3.12 — Shared Surfaces & Proposed Ownership (Tracks A/B/C)

DOC4 finalises this. The proposal follows each person's domain authorship (DOC1 roster) and keeps every shared surface with one owner.

| Module / surface | Proposed owner | Why |
|---|---|---|
| `core/contract` (locked parts), `core/store`, `core/coordinator`, `core/events`, `servers/`, `core/specialist.py`, `core/agent`, `core/llm` | **A (Nilesh)** | Integration owner. Every track depends on these, so one owner prevents drift |
| `core/ingest`, `core/evidence`, `core/verifier` | **A** builds; **B** reviews | Bet A; Yash's specialists stress it most |
| `deployment/` (private_deployment specialist) | **A** | Cuts across everything (egress under every call) |
| `ui/` (operator console shell + shared components) | **A** | Headline deliverable; reducer parity with core/events |
| `eval/` harness, stats, prereg | **A** | Bet E |
| `specialists/bid_leveling`, `compliance`, `schedule_risk` + `tasks/` for each + their `ui/panels/*` | **B (Yash)** | His designs (DOC2 inputs) |
| `specialists/lead_time`, `product_discovery`, `vendor_discovery` + `tasks/` + `ui/panels/*` | **C (Arya)** | Her designs |
| `core/fetch` (SearchProvider/FetchProvider, FetchReceipt, WARC snapshots), `config/sources.yaml` | **C** | Discovery and lead time are its main users |
| `specialists/prequal` + panel | **C** (domain input from Sohan) | Shares entity resolution and registries with vendor_discovery |
| `specialists/reviewer` + panel | **A** | Reads every specialist's findings; needs the coordinator trigger |
| `generator/` framework + hero package | **A** framework; each family by the specialist's owner | Families encode domain knowledge |
| `config/rulepacks/<specialist>.yaml` | specialist owner | — |
| `AGENTS.md`, `CLAUDE.md`, CI gates | **A** | One source of agent rules for Claude Code and Codex |

**Collision hot spots** (DOC4's merge strategy must gate these):
1. `core/contract/*` (locked): change only via §3.13.
2. `core/store/schema.py` + Alembic: one migration per PR; the owner (A) merges.
3. `config/models.yaml` and `config/sources.yaml`: append-only per specialist block.
4. `ui/src/contract` (generated): never hand-edited.
5. `servers/http_app.py` route table: specialists register through the registry and never edit routes.
6. The domain-event registry: declared in each specialist's own module and auto-registered.

---

## §3.13 — Locked Shared Contracts & Change Process

These are **frozen** when DOC3 is confirmed. The code below is the definition; DOC2 prose is background. Types are Pydantic v2. `Strict` = StrictModel, `Open` = OpenModel.

**L-1 IDs and scalar types**

```python
SpecialistId = Literal["bid_leveling","spec_submittal_compliance","schedule_delivery_risk",
    "lead_time_prediction","vendor_prequalification","product_discovery","vendor_discovery",
    "reviewer_challenger","private_deployment"]
DocumentId = str   # Amber-minted, or "WEB-<26>" (coordinator-minted for fetched pages)
FindingId = str    # "F-<26>" = h(type, subject_ids, evidence_ids)
SubjectKey = str   # "SK-<26>" = h(subject_family, subject_ids) — stable across runs/providers.
                   # subject_family = outcome-free family declared per finding type (SUBJECT_FAMILY map in
                   # tasks/<folder>.py); a verdict/outcome NEVER enters subject_key (DOC3 ruling R4, 27 Nov)
EvidenceId = str   # "E-<26>";  ResultId = "R-<26>";  CompanyId / ProductId minted by discovery specialists
TaskSize = Literal["small","medium","large"]
Status = Literal["complete","partial","abstained","needs_human","blocked","error"]
Severity = Literal["info","review","blocking"]
Mode = Literal["ONLINE","OFFLINE_SNAPSHOT"]
```

**L-2 Shared types**

```python
class Region(Strict):                     # §2.15 A — every region field everywhere
    postal_code: str | None = None
    iso_3166_2: str | None = None         # e.g. "US-VA"
    country: str                          # ISO 3166-1 alpha-2
    # validator: at least one of postal_code / iso_3166_2

EquipmentClass = Literal["generator_diesel","ups_static","switchgear_lv","switchboard",
    "switchgear_mv","ats","chiller","crah","transformer_dry","other"]

class Quantity(Strict):  value: Decimal; unit: str          # pint-parsable unit string
class Money(Strict):     amount: Decimal; currency: str = "USD"; basis: Literal["stated","estimated","unpriced"]

MilestoneEvent = Literal["RFQ_ISSUED","QUOTE_RECEIVED","SUBMITTAL_APPROVED","PO_PLACED",
    "RELEASED_TO_PRODUCTION","READY_TO_SHIP","SHIPPED","DELIVERED_TO_SITE","ACCEPTED"]   # = DOC2-lead_time §S.6
ClockStart = MilestoneEvent | Literal["UNKNOWN"]       # §2.15 H item 1 — resolves the vocabulary split
BidClockPhrase = Literal["ARO","after_approved_drawings","after_release","unspecified"]
BID_CLOCK_PHRASE_TO_CLOCK_START: Mapping[BidClockPhrase, ClockStart] = {
    "ARO": "PO_PLACED", "after_approved_drawings": "SUBMITTAL_APPROVED",
    "after_release": "RELEASED_TO_PRODUCTION", "unspecified": "UNKNOWN"}   # CR-DOC3-lead_time-01
# Senders put ClockStart in *_clock_start and may add the raw phrase in *_clock_phrase.
# Note: Literal declaration order is NOT chronological; use domain.events.EVENT_ORDER for ordering.
# ClockPhrase → ClockStart (code, one table): ARO→PO_PLACED · after_approved_drawings→SUBMITTAL_APPROVED
#   · after_release→RELEASED_TO_PRODUCTION · unspecified→UNKNOWN. UNKNOWN is evidence-only, never a request value.
# Schedule-only activities (submittal submitted, set in place, energized) are CPM activities, not milestone events.
```

The `MilestoneEvent` list is copied verbatim from DOC2-lead_time_prediction §S.6 (checked 27 Nov). bid_leveling and schedule_risk send `ClockStart`; lead_time keeps `ClockPhrase` only as the raw-text field on evidence rows.

**L-3 Registries.** Exactly the §2.13 lists plus the §2.15 B additions: `evidence.side`, `evidence.tier`, `open_item.reason_code`, `handoff_request.reason_code` (pattern `^[A-Z]{2,3}-HO-\d+$|^REVIEW_REQUESTED$`), `HumanDecision.kind`, `error.code` (§2.5 + v1.1/v1.3) and `role alias`. They are defined as `StrEnum` in `registries.py`, with one docstring per member citing its CR.

**L-4 Evidence**

```python
class Locator(Strict):
    page: int                              # 1-based
    bbox: tuple[float,float,float,float] | None   # PDF points, origin top-left after rotation normalisation
    table_id: str | None = None; row: int | None = None; col: int | None = None
    char_span: tuple[int,int] | None = None

class Evidence(Open):
    evidence_id: EvidenceId
    tier: EvidenceTier; side: EvidenceSide
    document_id: DocumentId | None; document_version_hash: str | None; locator: Locator | None
    url: str | None = None; retrieved_at: datetime | None = None; fetch_receipt_id: str | None = None
    content_hash: str; quote: str                  # verbatim; ≤ 15 words for third-party web text
    normalized: Normalized | None = None           # {comparator, value, unit}
    claim_supported: str | None = None
    verified: bool; verifier_log: dict | None = None

class FetchReceipt(Open):
    receipt_id: str; url: str; final_url: str; http_status: int; fetched_at: datetime
    content_hash: str; warc_record_id: str | None; provider: str
    terms_decision: Literal["allowed","transient_only","denied","unknown"]; liveness_checked_at: datetime | None
```

**L-5 Finding**

```python
class Interval(Open):
    p10: Decimal | None = None; p50: Decimal; p80: Decimal
    unit: Literal["weeks","days","date"]; level: Decimal          # nominal prob. between reported bounds
    method: str; calibrated: bool; calibration_reason: str | None = None
    n_comparable: int | None = None; coverage_last_checked: date | None = None

class Confidence(Open):
    band: Literal["low","medium","high"]; value: Decimal | None = None
    kind: Literal["extraction","match","judgment"]
    calibration: Literal["measured","uncalibrated"]; method: str
    interval: Interval | None = None      # lead_time + schedule_risk only

class Value(Open):
    field: str; value: Any; unit: str | None = None; as_of: date | None = None
    status: Literal["ok","missing","stale","conflicting"]; evidence_ids: list[EvidenceId] = []

class Finding(Open):
    finding_id: FindingId; subject_key: SubjectKey
    type: str                              # namespaced per specialist registry (tasks/<specialist>.py)
    statement: str; severity: Severity
    values: list[Value] = []; confidence: Confidence; evidence_ids: list[EvidenceId]
    reviewer_role: str | None = None
    target_finding_ids: list[FindingId] = []            # reviewer-01
    dispute_state: Literal["none","disputed","resolved"] = "none"   # coordinator-written only
    check_status: Literal["DISCOVERED_UNCHECKED","COMPLIANCE_RESULT_LINKED"] | None = None
    freshness: Literal["fresh","stale","superseded"] = "fresh"
    payload: dict = {}                     # specialist-specific, schema = tasks/<specialist>.<Type>Payload
```

**L-6 Envelope pieces**

```python
class Access(Strict):  roles: list[str]; price_view: bool          # set by coordinator ONLY
class OpenItem(Open):  open_item_id: str; reason_code: OpenItemReason; needed: str; from_role: str
                       question: str; answer_schema: dict; blocking: bool; deadline: date | None
                       finding_ids: list[FindingId]; owner_role: str
class HandoffRequest(Open): target_specialist: SpecialistId; tool: str   # "prefix.verb_object"
                       task: dict; reason_code: str; finding_ids: list[FindingId]
                       mode: Literal["same_run","follow_up"] = "same_run"
                       context: HandoffContext | None = None
# Optional HandoffContext carries question, requirements, document/page/evidence citations,
# upstream finding/result IDs, evidence gaps, and evidence-linked facts. An opted-in receiver
# declares handoff_context; the coordinator forwards it through ordinary receiver validation.
# Lead Time verifies the cited document/page against its scoped upstream evidence reader.
class Assumption(Open): statement: str; impact: str; editable_by_human: bool; finding_ids: list[FindingId]
class CheckRun(Open):  check_id: str; result: Literal["pass","fail","skipped"]; location: str | None; message: str
class DependsOn(Open): ref_id: str; kind: Literal["document","finding","result","snapshot","decision","config"]
                       version: str | None; content_hash: str
class Review(Open):    status: Literal["NOT_REQUIRED","REQUIRED","PENDING","DECIDED"]; reviewer_role: str | None
                       reason_codes: list[str] = []; decision_ref: str | None = None
class ErrorItem(Open): code: ErrorCode; message: str; field: str | None = None; retryable: bool
class ModelRuntime(Open): location: Literal["LOCAL","CLOUD"]; provider: str; model: str; version: str | None
class RunInfo(Open):   run_id: str; prompt_version: str; rule_pack_version: str; egress_log_ref: str | None
                       mode: Literal["agentic","pipeline"]; budget_used: dict; duration_ms: int
                       cost_estimate: Decimal | None; profile_hash: str; weights_sha256: str | None
                       capability_downgrade: bool; reviewer_same_family: bool
```

**L-7 Request and Envelope**

```python
class Request(Strict):
    schema_version: str; request_id: str; correlation_id: str; caller: str
    project_id: str; package_id: str | None; item_ids: list[str] = []; document_ids: list[DocumentId] = []
    jurisdiction_profile_id: str; deployment_profile_id: str
    mode: Mode = "OFFLINE_SNAPSHOT"; snapshot_id: str | None = None
    task: dict                            # validated against ToolEntry.task_model
    options: Options = Options()          # response_format concise|detailed, max_findings, cursor, size_hint
    access: Access | None = None          # IGNORED from callers; overwritten by coordinator

class Envelope(Open):
    schema_version: str; request_id: str; correlation_id: str; result_id: ResultId
    specialist: SpecialistRef; model_runtime: ModelRuntime | None; status: Status; summary: str
    findings: list[Finding]; evidence: list[Evidence]; open_items: list[OpenItem]
    handoff_requests: list[HandoffRequest]; assumptions: list[Assumption]; checks_run: list[CheckRun]
    depends_on: list[DependsOn]; as_of: date | None; valid_until: date | None; created_at: datetime
    review: Review; errors: list[ErrorItem]; run: RunInfo; next_cursor: str | None = None
```

**L-8 HumanDecision.** `{decision_id, kind: DecisionKind, subject_ref, subject_hash, decided_by, decided_at, decision: <kind payload model>, reasons}`, append-only. The payload models are those listed per kind in §2.13 (`expert_lead_time_estimate {p10_weeks, p50_weeks, p90_weeks, class_key, milestone_pair, rationale}`, etc.).

**L-9 RunEvent**

```python
class RunEvent(Open):
    event_id: str; seq: int; run_id: str; request_id: str; correlation_id: str; parent_run_id: str | None
    span_id: str; parent_span_id: str | None; node_id: str | None; edge_id: str | None
    specialist: SpecialistId | None; step_id: str | None; ts: datetime
    kind: str        # core kinds (§2.14 + §2.15 C) or "domain.<specialist_id>.<name>" (registered)
    payload: dict    # validated against the payload model for `kind`
    payload_hash: str; actor: str   # "system" | "agent" | "human:<id>"
    scope_id: str
class TraceBlobRef(Open): ref: str; sha256: str; bytes: int; data_class: DataClass
```

Core kind payload models live in `core/contract/events.py`, one class per kind, with the fields listed in §2.14 and §2.15 C.

**Domain event keys (DOC3 ruling R10b, 28 Nov).** A specialist's `DOMAIN_EVENTS` map uses SHORT names (`{"channel_stats": ChannelStatsPayload}`). The registry adds the prefix `domain.<specialist_id>.` itself, so a specialist cannot register another specialist's namespace, and the wire `kind` is always `domain.<specialist_id>.<name>`.

**L-10 Specialist protocol + ToolEntry** (§3.6) and the **tool naming table** (§2.13: specialist id, prefix, tools).

**L-11 HTTP routes and the SSE frame format** (§3.10). A breaking change means `/v2`.

**L-12 Seam payloads.** Every handoff payload listed in each DOC2's §S.7, as the receiving specialist's `task_model` in `tasks/<receiver>.py`. The receiver's owner owns the model; a change needs the sender's owner to agree (§3.13 process). Each per-specialist DOC3 re-states its inbound and outbound seam models in full.

**USED BY:** L-1 to L-11 are used by all tracks and all specialists. L-12 is used pairwise, as listed in each DOC3.

**Contract change process.** This applies DOC4 §4.1a and §4.1b:
1. The proposing track opens a PR labelled `contract-change` that edits `core/contract` + this section + the Alembic migration (if any) + the golden fixtures. Its description lists the affected tracks (USED BY) and whether the change is additive (minor) or breaking (new tool name, both run in parallel).
2. Every affected track owner approves before merge. The integration owner (A) always approves.
3. The merge is a **sync point**: affected tracks rebase and run `make schemas test-contract` before continuing.
4. CI blocks any diff to `core/contract`, `schemas/` or `ui/src/contract` without the label (schema snapshot test).

---

## §3.14 — Per-Specialist DOC 3 Template

Each `DOC3-<specialist>.md` has a ToC and these sections, in this order:

1. **§P.1 Module structure.** The folder tree under `specialists/<x>/`: `specialist.py`, `tools.py`, `models.py` (internal types), `rules/` (one module per rule family, with rule IDs as constants), `prompts/` (versioned), `domain/` (pure functions), `adapters/` (only if specialist-specific, e.g. MPXJ bridge, registry loaders), plus `tasks/<x>.py` in contract and `ui/panels/<x>/`. Each item states its single responsibility.
2. **§P.2 Contract models (task + payloads).** Complete Pydantic definitions for every tool's task model and every finding type's payload model, plus seam models in (L-12) and out. Field names and enums must match DOC2 v1.1.1 §S.2 and §S.7 and the locked types in §3.13.
3. **§P.3 Function and class design.**
   - Key pure functions (signature, inputs, outputs, the one thing each does).
   - The ToolSet: each agent-visible tool with args and result models.
   - The pipeline spec (fixed order) for A9.
   - The rule pack: rule ID → trigger → effect → config key.
   - The SRP check for each.
4. **§P.4 Agent prompts.** One prompt file per role: purpose, inputs, the forbidden list (approval words, inventing entities, reading targets from text) and the output schema reference. The **local-safe** variant is noted.
5. **§P.5 Data access.** Which repos and tables it reads and writes, which `Edge` rows it records, and its scope or price gates.
6. **§P.6 Error handling.** Map from every failure mode in DOC2 §S.9 to a status, error code, reason code and open item. No silent failures.
7. **§P.7 Edge cases.** An enumerated list, each with its handling and the test that covers it.
8. **§P.8 Performance.** Token and latency budget per size; caching; lazy loads; what not to optimise.
9. **§P.9 Console panel.** Components (by name from §3.11), the fields each reads, domain events (with payload models), the controls exposed and the supervisor questions it answers.
10. **§P.10 Generator families and eval hooks.** Families, parameters, planted-issue IDs, the answer-key mapping to finding types/subject_keys, and the scorers needed.
11. **§P.11 Testing plan.** Unit (named functions), contract (golden fixtures per tool), integration (seams with named counterparts), eval (splits), E2E (if a panel flow is involved).
12. **§P.12 Shared surfaces touched.** Every file outside `specialists/<x>/` and `tasks/<x>.py` that it needs to edit or register in. Normally only the registries, so list them; DOC4 uses this.
13. **§P.13 Build order inside the specialist.** The ordered steps that make each layer testable before the next, which feeds DOC4.
14. **§P.14 Open questions and CRs.** Any proposed change to §3.13 as `CR-DOC3-<specialist>-NN`.

---

## §3.15 — Open Items Carried From DOC 2

| Item | Where it is resolved |
|---|---|
| Delivery-clock vocabulary | Resolved in L-2 as `ClockStart`; lead_time's ClockPhrase maps raw text onto it in code |
| `MilestoneEvent` exact member list | Resolved in L-2 (copied from DOC2-lead_time §S.6) |
| vendor_discovery code map for ats/crah, NAICS/MasterFormat | DOC3-vendor_discovery §P.2 |
| Docling vs pdfplumber bake-off | First ingestion build step (DOC4) |
| Local model choice | GPU smoke test (DOC2-private_deployment), DOC4 step 1 of the private track |
| Organiser questions (Finish First, AG-UI, snapshot files, Amber envelope) | Nilesh asks; answers update DOC1 §1.6 |
| Data and terms tasks (SAM role, DOE row, terms pages, ETIM codes) | Sohan and Arya; tracked in DOC4 non-coding tasks |

---

## §3.16 — Rulings Log (R1–R11)

Integration rulings made while DOC3 was written. Each specialist DOC3 states which it applies. R8–R11 were accepted by Sumit on 28 Nov 2026 after the cross-check.

| Ruling | Date | Decision | Where it lives |
|---|---|---|---|
| R1 | 27 Nov | The contract module is named by folder: `core/contract/tasks/<folder>.py` | §3.1, per-specialist P.2 |
| R2 | 27 Nov | "guaranteed" is forbidden in enums and approval-vocabulary checks; "firm" replaces it | §3.2 test, per-specialist P.4 |
| R3 | 27 Nov | `DependsOn.kind` includes `"config"` | L-6 |
| R4 | 27 Nov | `subject_key = h(subject_family, subject_ids)`, outcome-free family per finding type (`SUBJECT_FAMILY`) | L-1 |
| R5 | 27 Nov | `RunContext` attribute names are locked | §3.6 |
| R6 | 27 Nov | `origin_country: str` is not a `Region` | L-2 |
| R7 | 27 Nov | One optional `plan_core(ctx) -> CorePlan{phases, units}` hook replaces `core_phases` and `core_units` | §3.6 |
| R8 | 28 Nov | `Phase` and `CoreUnit` field sets are locked as in §3.6; `Phase.name` is a `str` | §3.6 |
| R9 | 28 Nov | Optional `pre_validate(raw_task, ctx)` hook returning an `Envelope` or `None` on `BaseSpecialist`; not on the Protocol | §3.6 |
| R10 | 28 Nov | `RunContext` gains `follow_up_parent` and `depth` (coordinator-written); `request.caller` equals the parent specialist id on follow-up runs. `DOMAIN_EVENTS` keys are short names; the registry adds the `domain.<specialist_id>.` prefix | §3.6, L-9 |
| R11 | 28 Nov | The reviewer's consistency check CC-09 aligns compliance verdicts with bid_leveling line mappings through the compliance result's `caller_finding_ids`, not through a `requirement_set_id` on bid_leveling's `line_mapping` | DOC3-reviewer_challenger §P.3.3 |
| R12 | 8 Dec | `RatingUnit` is any written unit (letters, digits, `/ . - _ · ° ² ³ %`, at most 20 characters), no longer six electrical and cooling units. Additive: every earlier value stays valid. Code converts only the units it knows (kW↔MW, kVA↔MVA); a size band with another unit needs a rating, and the product discovery hint is omitted for a unit it cannot map | L-2, `shared_types.py` |
| R13 | 8 Dec | Shared effort `turn_budget` runs preserve `MAX_SPECIALISTS`, depth-1 follow-up refusal (R10), leaf restrictions (`LEAF_SPECIALISTS`), egress, access, and `price_view` gates while counting nested/spawned calls against the shared budget (`BUDGET_EXHAUSTED` preserves completed findings as `partial`). Eligible handoffs open an atomic 5-second coordinator review window recording `decision_source: "operator" | "automatic"` and emitting `parent_run_id` / `parent_node_id` for the activity tree | §3.8, DOC2-overall §2.4 & §2.14 |

R5 is amended by R10 (two attributes added). Anything else added to `RunContext` still needs the §3.13 change process.
