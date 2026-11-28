# DOC 4 — Vibecoding Build Guide (shared part)

Project: Amber Specialist Suite (Kaya Hackathon Track 03) · Version 1.0 · 28 Nov 2026 · Builds on DOC1 v1.3, DOC2-overall v1.3, DOC3-overall v1.1 and the nine DOC3 specialist docs (confirmed by Sumit, 28 Nov).
This file is the part every track loads. Each track's steps live in its own file, so an agent loads about 150 lines of its track file plus this file, not the 170 KB DOC3 documents:

- `DOC4-trackA.md` — Track A, Nilesh, Claude Code: core, console, eval, private deployment, reviewer.
- `DOC4-trackB.md` — Track B, Yash, Claude Code: bid leveling, compliance, schedule risk.
- `DOC4-trackC.md` — Track C, Arya, Codex: lead time, product discovery, vendor discovery, pre-qualification, `core/fetch`.
- `AGENTS.md` (repo root) is the single rule file. `CLAUDE.md` contains `@AGENTS.md` and nothing else that matters.

## Table of Contents
- §4.0 — Project Context Snapshot
- §4.1 — Tracks & Build Sequence
  - Track A — Core, console, eval, private deployment, reviewer
    - A1 — Repo scaffold and CI gates
    - A2 — Contract package
    - A3 — Store, ledger and staleness
    - A4 — Evidence, ingest and verifier
    - A5 — LLM gateway and local-safe schemas
    - A6 — Specialist shell and pipeline runner
    - A7 — Agent loop and unit runner
    - A8 — Coordinator, events and servers
    - A9 — Generator framework and eval harness
    - A10 — Reviewer-challenger
    - A11 — Operator console
    - A12 — Deployment guard and profiles
    - A13 — Private serving, smoke test, parity and proof
    - A14 — Hero package, sealed eval and release
  - Track B — Bid leveling, compliance, schedule risk
    - B1 — Compliance contract and pure layers
    - B2 — Schedule risk contract and pure layers
    - B3 — Bid leveling contract and pure layers
    - B4 — Compliance runtime
    - B5 — Schedule risk runtime
    - B6 — Bid leveling runtime
    - B7 — Seams, handoffs and staleness
    - B8 — Generator families, scorers and dev runs
    - B9 — Console panels
    - B10 — Private-mode parity
    - B11 — Sealed eval and sign-offs
  - Track C — Lead time, product discovery, vendor discovery, pre-qualification, fetch layer
    - C1 — `core/fetch` and source policy
    - C2 — Lead time pure layers
    - C3 — Pre-qualification pure layers
    - C4 — Vendor discovery pure layers
    - C5 — Product discovery pure layers
    - C6 — Store tables for the four specialists
    - C7 — Pipeline mode and tools
    - C8 — Agentic mode and prompts
    - C9 — Seams, handoffs and staleness
    - C10 — Generator families, scorers and dev runs
    - C11 — Console panels
    - C12 — Live adapters (ONLINE only)
    - C13 — Private-mode parity
    - C14 — Sealed eval, data and sign-offs
- §4.1a — Sync Points
- §4.1b — Ownership & Merge Strategy
- §4.1c — Descope Order
- §4.2 — Agentic Coding Rules
- §4.3 — Integration Checkpoints
- §4.4 — Deployment Checklist
- §4.5 — Open Items and Owners
- §4.6 — How a Track Loads DOC3 Without Reading It All
- §4.7 — Local Copy Trimming (Who Deletes What)
- §4.8 — Kickoff Prompts
- §4.9 — Reference-Box Session (Yash)

---

## §4.0 — Project Context Snapshot

```
PROJECT: Amber Specialist Suite
TAGLINE: Nine callable procurement specialists that Kaya's Amber can invoke one at a time or in chains,
         each returning structured, sourced, confidence-scored findings and handing the decision to a person.

WHAT WE'RE BUILDING:
  A Python core (contract, evidence, verifier, store, agent loop, coordinator, MCP + HTTP servers), eight
  specialists (bid leveling, compliance, schedule risk, lead time, pre-qualification, product discovery,
  vendor discovery, reviewer-challenger), a private-deployment specialist with an egress guard, a seeded
  synthetic generator with a pre-registered eval harness, and a Next.js operator console. Hero package: SYN-DC1-GEN
  (four 2,000 kW standby generator sets). No approvals, awards or qualification decisions are expressible anywhere.

STACK:
  Core:        Python 3.12, uv, pydantic v2, SQLAlchemy Core + Alembic (SQLite WAL), FastAPI, MCP server (mcp SDK)
  LLM:         own gateway on the openai SDK, BYOK cloud models + local llama-server (no LiteLLM, no Claude API)
  Documents:   pdfplumber, pypdf, pint, rapidfuzz, Splink + DuckDB (entity linkage), warcio + trafilatura (fetch)
  UI:          Next.js, TypeScript strict, generated types from JSON Schema, native EventSource (SSE)
  Quality:     ruff, pyright strict, import-linter, pytest + hypothesis, Playwright, schema-snapshot CI gate
  Deployment:  compose (cloud, hybrid, private profiles), host DOCKER-USER egress rule for private mode

ARCHITECTURE IN ONE LINE:
  One agentic core with a deterministic shell per specialist: `ToolSet` shared by `AgentLoop` and `PipelineRunner`;
  code owns arithmetic, citations, budgets and permissions; the coordinator owns handoffs, the ledger and gates.

CORE PRINCIPLES TO FOLLOW:
  - `core/contract` is locked (DOC3-overall §3.13). Change it only through the contract-change process.
  - Specialists import `amber.core.*` public names only; never another specialist; never `amber.deployment` internals.
  - No `datetime.now()`, no direct HTTP client, no direct LLM SDK call in a specialist: use `ctx.clock`, `ctx.fetch`, `ctx.llm`.
  - Every finding has evidence verified by code (V1-V4); a judgment claim without a verified quote is an open item.
  - Receiver models own the seam. A sender restates and validates against the receiver's model.

MVP FEATURES (in build order, DOC1 F1-F16):
  1. F1 contract and tool surface   2. F2 ingestion and evidence   3. F3 coordinator and store
  4. F13 generator and eval harness   5. F4-F7 the four T1 specialists   6. F8-F10 the three T2 specialists
  7. F11 reviewer and F12 private deployment   8. F14 operator console   9. F15 hero package   10. F16 README

HARDWARE ROLES (set 28 Nov 2026):
  - Nilesh develops on a MacBook (Apple silicon, Metal, no NVIDIA GPU). He owns the private-deployment code and the one-command setup and makes both run on macOS as a DEV MODE.
  - Yash has the most powerful GPU in the team. His machine is the REFERENCE PRIVATE-DEPLOYMENT BOX: the GPU smoke test (3 x 60 runs), the local model pick, the parity and latency numbers, the network-off proof and the demo of private mode all run there.
  - A macOS run proves the code path only. It is never the evidence for the smoke decision or the parity numbers, and it is not the zero-egress demo: the host egress rule (`DOCKER-USER`) exists only on Linux, and on Docker Desktop RT-10 is `skipped` and the zero-egress claim rests on the network-off run plus capture alone (DOC3-private_deployment §P.3.12, E18). The reference box, if Linux or WSL2, gets the stronger control.
  - Nobody has stated Yash's GPU model, VRAM, RAM or OS yet. Until Yash reports them (§4.5), the working assumption is an NVIDIA GPU with at least 8 GB VRAM on Linux or WSL2, and no model size is locked before the smoke run. DOC1's "8-12 GB laptop" wording is a target, not a fact; the README hardware disclosure states the real machine.
```

---

## §4.1 — Tracks & Build Sequence

Three tracks work in parallel in one repo (`amber-suite`). Each track file lists its own steps in dependency order, with the template DOC3 sections to load, folder targets, done-when, evidence and drift warnings. Sync points (§4.1a) are the only places one track waits for another. Everything else proceeds against fakes in `tests/fakes/`.

```
TRACK A: Core spine, console, eval, private deployment, reviewer
  OWNER:       Nilesh (Claude Code). Integration owner for the whole repo.
  DEPENDS ON:  none; publishes SP1-SP5, SP7, SP8, SP10.
  STEPS:       A1 Repo scaffold and CI gates · A2 Contract package · A3 Store, ledger and staleness
               · A4 Evidence, ingest and verifier · A5 LLM gateway and local-safe schemas
               · A6 Specialist shell and pipeline runner · A7 Agent loop and unit runner
               · A8 Coordinator, events and servers · A9 Generator framework and eval harness
               · A10 Reviewer-challenger · A11 Operator console · A12 Deployment guard and profiles
               · A13 Private serving, smoke test, parity and proof · A14 Hero package, sealed eval and release

TRACK B: Bid leveling, compliance, schedule risk
  OWNER:       Yash (Claude Code).
  DEPENDS ON:  A2 (SP1) for contract modules; A3, A6, A7, A8 for runtime steps; Track C for receiver models.
  STEPS:       B1 Compliance contract and pure layers · B2 Schedule risk contract and pure layers
               · B3 Bid leveling contract and pure layers · B4 Compliance runtime · B5 Schedule risk runtime
               · B6 Bid leveling runtime · B7 Seams, handoffs and staleness · B8 Generator families, scorers and dev runs
               · B9 Console panels · B10 Private-mode parity · B11 Sealed eval and sign-offs

TRACK C: Lead time, product discovery, vendor discovery, pre-qualification, fetch layer
  OWNER:       Arya (Codex), with Sohan's pre-qualification domain input and Sohan/Arya data tasks (§4.5).
  DEPENDS ON:  A2 (SP1) for contract modules; A3, A6, A7, A8 for runtime steps; Track B for compliance models.
  STEPS:       C1 `core/fetch` and source policy · C2 Lead time pure layers · C3 Pre-qualification pure layers
               · C4 Vendor discovery pure layers · C5 Product discovery pure layers · C6 Store tables for the four specialists
               · C7 Pipeline mode and tools · C8 Agentic mode and prompts · C9 Seams, handoffs and staleness
               · C10 Generator families, scorers and dev runs · C11 Console panels · C12 Live adapters (ONLINE only)
               · C13 Private-mode parity · C14 Sealed eval, data and sign-offs
```

Every step in DOC3's per-specialist section P.13 is assigned to exactly one step above (the track files carry the mapping). Executors: "coding agent" means Claude Code (A, B) or Codex (C); "human" means a named person doing something an agent cannot (a domain sign-off, a run on the reference GPU box, a data capture). No research-agent executor is used; web research for datasets is a human task (§4.5).

**Starting order that avoids idling.** Day one, all three tracks start without waiting: A1 and A2 (contract first, because it gates the others), B1-B3 and C2-C5 pure layers (they need only the contract and fakes), C1 `core/fetch`. The first hard dependency for B and C is SP1.

---

## §4.1a — Sync Points

A sync point is a moment where one track's output gates another track's next step. Use a stub when a reasonable fake keeps the track moving; use the sync point only when the step needs the real thing.

```
SP1  Contract spine. After A2 -> before B1/B2/B3 step "contract module" and C2-C5 step "contract module".
     Confirm:   `core/contract` (ids, base models, shared types, registries, envelope, events, decisions, `tests/fakes`)
                is merged; `make schemas test-contract` is green; the approval-vocabulary test passes.
     Confirms:  each consuming track owner.
     Stub until then: local copies of the locked types behind `# TODO(SP1)`, deleted on SP1.

SP2  Store and migrations. After A3 -> before B4/B6 and C6.
     Confirm:   session factory, `ScopeGuard`, Alembic flow, `SnapshotRepo`, `EvidenceRowRepo`, `CompanyRepo` merged;
                a specialist's `schema_<x>.py` plus its revision applies cleanly on SQLite WAL.
     Stub:      in-memory repos from `tests/fakes`.

SP3  Specialist shell. After A4, A5 and A6 -> before any "pipeline mode end to end" step (B4-B6, C7).
     Confirm:   `BaseSpecialist` with `pre_core`, `plan_core`, `post_core`, `assemble`, optional `pre_validate`;
                locked `RunContext`; `PipelineRunner` including the `plan_core` per-unit runner (built in A6, so per-unit steps do not wait for A7); gateway recorded replays; `ctx.docs.cite`; `ctx.verifier` V1-V4.
     Stub:      fake `RunContext` and fake verifier; pure-layer steps do not wait.

SP4  Agent loop. After A7 -> before "agentic mode" steps (B4-B6, C8, A10).
     Confirm:   `AgentLoop`, two-pass, repair, budgets, the agentic path of the `plan_core` unit runner (`Phase` and `CoreUnit` per R8),
                `checker` hook, local-safe schemas and two-step format; the parity test (agentic vs pipeline) runs on a toy specialist.

SP5  Coordinator. After A8 -> before every "seams and handoffs" step (B7, C9, A10 reviewer trigger).
     Confirm:   handoff completion (coordinator-completed fields), follow-up runs with `follow_up_parent` and `depth`,
                `upstream_results[]` completion, plan-fill, `LEAF_SPECIALISTS`, MCP and HTTP servers from the registry.
     Stub:      fake receivers that validate against the receiver's real task model.

SP6  Fetch layer. After C1 -> before A12 wiring (`get_http_client` in `core/fetch`), C12, and any live adapter.
     Confirm:   `FetchGateway`, `FetchReceipt` table, WARC snapshot read/write, terms gate, robots matrix; OFFLINE and
                ONLINE return the same envelope shape. Track A reviews the `FetchGateway` surface before merge.

SP7  Eval harness. After A9 -> before "generator families and scorers" (B8, C10, A10) and A13 `compare_runs`.
     Confirm:   generator framework, `EvalCaseResult` and `EvalRunManifest` writers, stats, prereg, `make eval SPLIT=dev`.

SP8  Console shell. After A11 shell -> before panel steps (B9, C11, A10, A13).
     Confirm:   generated types from `make schemas`, SSE reducer parity with `core/events`, `ControlBar`, `EvidenceViewer`,
                `NeedsYouInbox`, panel registry.

SP9  Seam fixtures. After each sender's step "seams" publishes `fixtures/seams/<handoff-id>.json` and the receiver's
     `tasks/<folder>.py` is merged -> before the cross-track integration tests (all seam rows in DOC3 P.14 registries).
     Confirm:   fixture validates against the receiver's model on the receiver's side too (both sides run the same fixture).
     Names:     `fixtures/seams/<handoff-id>.json` using the DOC3 handoff id (BL-HO-1, PQ-HO-2, PD-HO-5, VD-HO-3 ...). REVIEW_REQUESTED senders without a
                numbered id use `<SENDER>-REVIEW_REQUESTED.json` (SENDER = BL, SC, SR, LT); bid_leveling's pairwise call is `BL-REVIEW_REQUESTED-pairwise.json`.
     Confirms:  receiver's owner.

SP10 Local model decision. After A13 smoke test -> before every "private-mode parity" step (B10, C13, A10, A13).
     Confirm:   `config/models.yaml` private block and `checker` entry hold the chosen model; smoke protocol hash committed.
     Human:     Yash runs the 3 x 60 smoke runs on his GPU machine (the reference box), as a SCHEDULED EARLY SESSION: book it as soon as A12 row 11 (images) and A13 row 15 (smoke code) are merged, not at the end. Nilesh commits the report and the `config/models.yaml` change (Track A owns both). A dry run on the MacBook is allowed but is not the decision.
     Needs first: Yash's hardware report (§4.5) before A12 row 11 starts, so the candidate list and image variant (CUDA) match the real GPU.

SP11 Sign-offs before sealing. After the signers below -> before B11, C14, A14 sealed eval.
     Confirm:   every `basis: no_public_default` config value carrying a name in §4.5 has been signed by that person;
                the pre-registration file is hashed; then `make eval-sealed`.
```

---

## §4.1b — Ownership & Merge Strategy

```
OWNERSHIP MAP (from DOC3-overall §3.12 and each specialist's P.12):
  Track A owns: src/amber/core/{contract,domain,evidence,ingest,verifier,store,agent,tools,llm,coordinator,events}/,
                core/{specialist.py,ports.py,errors.py,wiring.py}, src/amber/deployment/, src/amber/servers/,
                src/amber/specialists/reviewer/, src/amber/generator/ (framework), src/amber/eval/ (harness, stats, prereg),
                ui/ (shell and shared components, panels/reviewer, panels/deployment), deploy/, AGENTS.md, CLAUDE.md,
                Makefile, pyproject.toml, .importlinter, CI, config/{profiles,models.yaml,licences.yaml,jurisdictions}/
  Track B owns: src/amber/specialists/{bid_leveling,compliance,schedule_risk}/, core/contract/tasks/{bid_leveling,compliance,schedule_risk}.py,
                ui/src/panels/{bid_leveling,compliance,schedule_risk}/, generator/families/{same three}/, eval/scorers/{same three}.py,
                config/{bid_leveling,compliance,schedule_risk}/, config/rulepacks/{same three}.yaml, fixtures/{same three}/
  Track C owns: src/amber/specialists/{lead_time,product_discovery,vendor_discovery,prequal}/, core/fetch/,
                core/contract/tasks/{lead_time,product_discovery,vendor_discovery,prequal}.py, ui/src/panels/{same four}/,
                generator/families/{same four}/, eval/scorers/{same four}.py, config/{lead_time,product_discovery,vendor_discovery,prequal}/,
                config/rulepacks/{same four}.yaml, config/sources.yaml (append-only blocks), data/snapshots/ manifests, fixtures/{same four}/
  SHARED (coordinate before touching; DOC3-overall §3.12 hot spots):
    core/contract/* (locked) · core/store/schema.py and Alembic revisions (one per PR; A merges)
    config/models.yaml, config/sources.yaml, config/licences.yaml (append-only per specialist block)
    ui/src/contract (generated, never hand-edited) · servers/http_app.py route table (specialists register, never edit)
    ui/src/panels/index.ts, eval/scorers/__init__.py, pyproject.toml, Makefile (one line each; A merges)

RULE: a session working a track does not edit a path outside its track's entry without a sync point or a contract-change PR.
      One-line registrations in shared files go in the PR, flagged "shared line", and A merges them.

INTEGRATION OWNER: Nilesh. Merges at the named merge points, keeps main green, resolves shared-surface conflicts.

BRANCHING: one branch per track and step: `feat/<track>-<step>` (example `feat/b-compliance-runtime`). PR title format
           `feat(track-b): step B4 compliance runtime`. Contract changes use the label `contract-change` (DOC3-overall §3.13).

ISOLATION: sessions that run at the same time each use their own `git worktree`:
           `git worktree add ../amber-b-b4 feat/b-b4` (one per active step), never two sessions in one checkout.

MERGE POINTS:
  M1  After SP1: all nine `core/contract/tasks/<folder>.py` modules merged (A2, B1-B3, C2-C5 contract steps). Schemas regenerate.
  M2  After SP2: all specialists' tables and revisions merged, one revision per PR, ordered by A.
  M3  After SP3/SP4: every specialist runs end to end in pipeline mode against fakes; then agentic mode.
  M4  After SP5 and SP9: all handoff fixtures validate on both sides; reviewer trigger live; cross-specialist hero chain runs.
  M5  After SP8: panels merged; Playwright flows green.
  M6  After SP11: sealed eval, scorecard, README. Tag `v1.0`.

DEFINITION OF DONE (per merge point): `make test` and `make gates` green (ruff, pyright strict, import-linter, schema snapshot,
  approval-vocabulary test, no-raw-http-client test); no edit outside the pushing track's ownership entry except flagged shared
  lines; evidence package attached (below); the owner of every affected contract approved.
```

---

## §4.1c — Descope Order

Triggers are milestone states, not dates.

```
IF   M3 is not reached for the four T1 specialists (bid leveling, compliance, schedule risk, lead time) by the time the
     T2 specialists' pipeline mode is done:
THEN cut, in this order, until M3 holds:
     1. Bet D parity (DOC1 §1.5): keep the offline run and the network-off proof (A13), report the parity gap honestly instead of closing it.
     2. VLM fallback and OOD routes in ingest (DOC1 Should-have).
     3. Live registry and web adapters (C12): OFFLINE_SNAPSHOT only.
     4. Agentic mode for T2 specialists (C8, product discovery, vendor discovery, pre-qualification): ship pipeline mode, report A9 honestly.
     5. Staleness early-cutoff (Bet C): fall back to invalidating the whole package on any input change.
     6. Reviewer rounds: ship code-only `check_consistency` (A10 step 7) and the source-support check; drop pairwise challenge.
     7. Panels for T2 specialists: generic `CompareView` plus `NeedsYouInbox` only.
Never cut: F1 contract, F2 evidence and verifier, F3 coordinator and store, F13 harness (A0, A1, A2, A9), the four T1 specialists,
           the hero package, the fabricated-entity = 0 and unsupported-claim = 0 gates, the no-approval vocabulary test.
```

---

## §4.2 — Agentic Coding Rules

Compiled from DOC3-overall and the nine DOC3 specialist docs. These are also in `AGENTS.md`.

```
ALWAYS:
  [ ] Read the step's DOC3 sections named in your track file via the ToC (grep the heading, read to the next heading). Do not load a whole DOC3 file.
  [ ] Define task and payload models in `core/contract/tasks/<folder>.py` exactly as DOC3 §P.2 states; inputs `StrictModel`, outputs tolerant `OpenModel`.
  [ ] Compute `subject_key` only through `ids.subject_key(subject_family, subject_ids)` with the specialist's `SUBJECT_FAMILY` map (R4); never from a verdict.
  [ ] Use `company_id` for companies, `ClockStart` for delivery clocks, `Region` only with a postal code or ISO subdivision, `origin_country: str` otherwise.
  [ ] Get time from `ctx.clock`, web from `ctx.fetch`, models from `ctx.llm` role aliases, documents from `ctx.docs`, findings from `ctx.findings`.
  [ ] Write the failing test named in DOC3 P.11/P.13 first, then the code; run only the failing tests while fixing.
  [ ] Register a specialist with `@register_specialist`, a panel with one line in `ui/src/panels/index.ts`, a domain event with a short key in `DOMAIN_EVENTS`.
  [ ] Mark every config value with its `basis`; a value without one is rejected by the loader.
NEVER:
  [ ] Never edit `core/contract/*`, `schemas/`, or `ui/src/contract` without the `contract-change` process; never hand-edit generated types.
  [ ] Never import another specialist, `amber.deployment` internals, an HTTP client, or an LLM SDK from a specialist (import-linter gates this).
  [ ] Never put the words approved, equivalent, qualified, guaranteed, awarded or accepted in an enum, status, statement or prompt output; use "firm" where DOC3 says so.
  [ ] Never invent a vendor, product, model number, source, locator or evidence id; an unverifiable claim becomes an open item, `abstained` or `needs_human`.
  [ ] Never override `BaseSpecialist.run()`; use `pre_validate`, `pre_core`, `plan_core`, `post_core`, `assemble`.
  [ ] Never reach a price from a role without `access.price_view`; never send price text to a model outside the price-gated path.
  [ ] Never add a field to a seam model on the sender side to make a fixture pass; the receiver's model wins; use the contract-change process.
  [ ] Never skip a step's Evidence block or merge several steps into one PR.

IF THE AGENT GOES OFF-TRACK:
  "Stop. We are only doing step <id>. Finish its done-when check before anything else." (prompt-patterns.md PP-04)
  "List what you changed outside this step's folder targets and revert it." (PP-16/PP-18 when needed)
```

---

## §4.3 — Integration Checkpoints

```
CHECKPOINT 1: After A2 and each track's contract step (M1)
  What to verify:   `make schemas test-contract` regenerates JSON Schemas and TypeScript types; every tool has a golden fixture; the approval-vocabulary test passes.
  How to test it:   run both commands on main after the merge; open `schemas/` diff and confirm only expected files changed.
  If it breaks:     a track edited a locked type; check the schema snapshot diff and the `contract-change` label.

CHECKPOINT 2: After SP3 (one specialist end to end, pipeline mode, fakes)
  What to verify:   compliance `check_submittal` on the SYN-DC1-GEN fixture returns a valid `Envelope` with verified evidence and `subject_key`s from the family map.
  How to test it:   `make test-integration SPECIALIST=compliance`; replay the recorded LLM fixtures; zero unverified evidence.
  If it breaks:     verifier V1-V4 (A4) or `RunContext` shape (A6) first.

CHECKPOINT 3: After SP5 (M4 seams)
  What to verify:   the hero chain runs: bid_leveling -> compliance (BL-HO-1) -> lead_time (BL-HO-2) -> schedule_risk (BL-HO-3) -> prequal (BL-HO-4) -> reviewer; follow-up runs stop at depth 1.
  How to test it:   `make test-seams` runs every `fixtures/seams/*.json` through the coordinator against the receiver's real model.
  If it breaks:     the DOC3 P.14 seam registry row for that handoff; fix the sender (receiver owns the model).

CHECKPOINT 4: After M5 (console)
  What to verify:   the hero scenario in the browser: a run streams, open items appear in "Needs you", an evidence quote highlights its bbox, a finding shows its subject key and band.
  How to test it:   `make ui-e2e` (Playwright flows in each panel's P.9) plus one manual run.
  If it breaks:     reducer parity with `core/events`, then generated types.

CHECKPOINT 5: After SP10 and the private runs
  What to verify:   `make private-up` starts with the egress rule; `make private-proof` shows zero outbound packets and `audit_run` shows no denied-then-allowed call; the parity report lists the gaps.
  How to test it:   Yash runs both on the reference box (his GPU machine) and attaches the reports and the hardware disclosure; Nilesh checks that `make private-up` also starts in macOS dev mode (code-path check only, no egress claim).
  If it breaks:     host `DOCKER-USER` rule (A12), then `get_http_client` usage (grep for raw clients).

CHECKPOINT 6: Before the seal (SP11)
  What to verify:   dev scorecards for every specialist; fabricated entities = 0; unsupported claims = 0; pre-registration hash committed.
  How to test it:   `make eval SPLIT=dev` for all nine; compare to DOC2 targets per tier.
  If it breaks:     do not seal; fix on dev only; held-out data is read once.
```

---

## §4.4 — Deployment Checklist

```
[ ] `cp .env.example .env`; set BYOK provider keys (cloud and hybrid profiles only; the private profile has none) and `SAM_API_KEY` if live registry is used
[ ] `uv sync` and `make setup` (installs hooks, builds schemas, generates the hero package with its seed)
[ ] `make db-upgrade` applies every Alembic revision on a clean database
[ ] `make test gates` green on a fresh clone
[ ] `make demo` starts API (HTTP + MCP), the UI and the SSE stream on the cloud profile; open the console and run the hero scenario
[ ] `make private-up` on Yash's reference box (Linux or WSL2; native Windows only if W2 is kept), then `make private-check` and `make private-proof`; on the MacBook it starts in macOS dev mode (arm64 images, Metal llama.cpp, no host egress rule, no proof claim)
[ ] README sections complete: setup, models used with measured cost and latency per run, data provenance, failure cases, the empty private-mode endpoint list, hardware disclosure
[ ] Smoke test: the hero scenario produces a bid-leveling matrix with sources, three open items, and the reviewer's code-only check, with no network egress in private mode
```

---

## §4.5 — Open Items and Owners

These came out of the DOC3 set and the cross-check. None changes the track split. Each has a named owner and a step that needs it. [KNOWN RISK] marks an item where the plan proceeds on a stated default.

**Accepted rulings (28 Nov), already in DOC3-overall v1.1:** R8 `Phase`/`CoreUnit` fields locked; R9 optional `pre_validate`; R10 `RunContext.follow_up_parent` and `depth`, short `DOMAIN_EVENTS` keys; R11 reviewer CC-09 aligns through `caller_finding_ids`.

| Item | Owner | Needed by | Default if nobody answers |
|---|---|---|---|
| Accept CR-DOC3-compliance-01 (coordinator plan-fill of `constraints` for product_discovery) | Nilesh (A) with Arya (C) | A8, C9 | [KNOWN RISK] compliance sends `constraints` itself; Arya adapts `FindAlternativesTask` |
| CR-DOC3-prequal-02 (AcroForm token route in `core/ingest`) | Nilesh | A4 | not built; prequal reads AcroForm values through the pdf text route |
| CR-DOC3-lead_time-02 `MakerEvidenceRef`; CR-03 `equipment_subclass` column | Nilesh with Arya, Yash | A2, A3 | `maker_evidence_refs[]` stays a list of finding refs; subclass stays in payload |
| CR-DOC3-bid_leveling-01 `PriceFieldSpec` and `cite(data_class)`; CR-02 `upstream_results[]` completion | Nilesh with Yash | A2, A8 | price gate enforced in the specialist only (weaker); upstream refs sent by Amber |
| CR-DOC3-schedule_risk-01..04 (tabular ingest route, `EVENT_ORDER`, `open_original`, `link_confirmation`) | Nilesh with Yash | A4, A8 | reader works from raw bytes via MPXJ only; local `EVENT_ORDER` copy |
| CR-DOC3-vendor_discovery-01..03 (`split_name`, `Tool.transient_result`, `identity_confirmation`) | Nilesh with Arya; prequal owner for 03 | A6, A8 | 02 must be accepted before any ONLINE `brave_search` run; otherwise OFFLINE only |
| CR-DOC3-product_discovery-01 (`ProfileView.flags["eval_mode"]`); CR-DOC3-private_deployment-01..03 (`SYS-` ids, `ProfileView` list, `policy_change` payload) | Nilesh | A2, A12 | accept all; they are additive |
| CR-DOC3-reviewer_challenger-01 (`LLMGateway.check`, `.runtime`, `ModelEntry.family`) | Nilesh | A5 | accept; additive |
| Reviewer rubric, severity map, answer keys | Sohan | A10 step 18, SP11 | placeholder values marked `tune on dev`; unsealed |
| Pre-qualification config values with no public default (umbrella, EL, bonding multiples, ratios, PQ-5 bands, PQ-7 tolerances), second-approver limit PQ-12 | Sohan | C3, SP11 | placeholders with `basis: no_public_default`; held-out not sealed |
| Bid-leveling class-default series, proxy basket, `second_approver_limit`, severity table | Yash and Sohan | B3, SP11 | placeholders; `basis: no_public_default` |
| ats/crah NAICS and CSI map rows in vendor discovery; every `proposed`/`verify` row | Arya | C4 | rows stay `proposed`; discovery returns `needs_human` for them |
| Source terms pages, SAM role, DOE row, ETIM codes; snapshot capture and hashes | Sohan and Arya | C1, C12, SP11 | OFFLINE fixtures only; live adapters off |
| MPXJ (LGPL-2.0-or-later) plus a JRE in the cloud and private images | Nilesh decides; Yash builds `adapters/jvm.py` | B2 step 5, A12 images | [KNOWN RISK] proceed with MPXJ (record in `config/licences.yaml`); fallback is the independent raw-table readers only |
| Native Windows for private mode (W2) vs WSL2 only; Yash's OS decides it | Yash (reports OS), Nilesh decides | A12 | WSL2/Linux supported; native Windows listed as a known gap |
| Yash's reference-box hardware: GPU model, VRAM, system RAM, OS (and whether Docker runs natively or under WSL2) | Yash | before A12 row 11 | assume NVIDIA >= 8 GB VRAM, Linux/WSL2; no model size locked; README states the real machine |
| macOS (Apple silicon) dev mode for `make private-up`: arm64 images, llama.cpp with Metal, no host egress rule, loud banner that it is not a proof | Nilesh | A12 rows 11-12, A13 | dev mode only; every proof and parity claim comes from the reference box |
| How callers reach `api` in the `private` profile (Q-DP-3) | Nilesh | A12 | loopback only, documented |
| Whether a cloud profile may send price to the reviewer for bid-leveling pairwise (Q-10) | Nilesh | A10 | no (default) |
| MiniCheck-RoBERTa/DeBERTa licence unconfirmed; Bespoke-MiniCheck-7B (CC BY-NC) stays rejected | Nilesh | A10 step 14 | ship MiniCheck-Flan-T5-Large (MIT) only |
| Whether the reviewer's `checker` offsets `reviewer_same_family` in private (M-4) | Nilesh | A10, A12 | no offset; flag stays true in private |
| Approval-vocabulary test must exempt `MilestoneEvent` members `SUBMITTAL_APPROVED` and `ACCEPTED` (they name schedule events, not approvals) | Nilesh | A2 | exempt the `MilestoneEvent` literal only; every other enum stays checked |
| Location of the freeze-hash script (`src/amber/eval/freeze_hashes.py`, Track A's package) used by C14 and B11 | Nilesh | A9, C14 | create it in A9; C14 and B11 call it |
| Organiser questions (Finish First, AG-UI, snapshot files, Amber envelope) | Nilesh | before M6 | per DOC1 §1.6 assumptions |
| Smoke test on the reference box GPU (3 x 60 runs) and the local model choice | Yash (human runs it); Nilesh commits the result | SP10 | no model size locked until run |
| `h26` export (Q-10 in bid_leveling) out of scope | Yash | none | out of scope |

---

## §4.6 — How a Track Loads DOC3 Without Reading It All

DOC3 specialist files are 130 to 200 KB each. Each has a ToC and 14 sections `§P.1` to `§P.14`. A step names the sections it needs.

```
Contract step                -> §P.2 (models), §P.2.5 (subject families), seam models in §P.2.6/§P.2.7
Pure layers                  -> §P.3 (functions, rule pack), §P.7 (edge cases) only for the rules you are writing
Store step                   -> §P.5 (tables, edges)
Pipeline / agentic step      -> §P.3 ToolSet and pipeline spec, §P.4 prompts, §P.6 errors, §P.8 performance
Seams step                   -> §P.14 "Seam registry" (one row per handoff) plus the receiver's §P.2 model
Eval step                    -> §P.10 (families and answer keys), §P.11 (testing plan)
Panel step                   -> §P.9
Any step                     -> §P.13 for the step's own row, §P.12 for the shared files it may touch
```

How: `grep -n '^## §P.5' DOC3-<specialist>.md`, then read from that line to the next `## ` heading. For core pieces: DOC3-overall §3.2 to §3.11 by section number. For a locked type: DOC3-overall §3.13 (L-1 to L-12). For rulings R1 to R11: DOC3-overall §3.16.

---

## §4.7 — Local Copy Trimming (Who Deletes What)

Everyone receives the whole kit. To keep local context lean, each teammate deletes, **in their own working copy only**, the docs and directory rule files that belong to other tracks. Nothing is removed from the repository: `scripts/trim-docs.sh <nilesh|yash|arya>` deletes the files and marks them `skip-worktree`, so git never sees a deletion. Never commit a deletion of these files. Run the script again inside every new `git worktree`.

Everyone keeps: `docs/DOC1.md`, `docs/DOC2-overall.md`, `docs/DOC3-overall.md`, `docs/DOC4/DOC4.md`, `vibe-antipatterns.md`, `prompt-patterns.md`, `AGENTS.md`, `CLAUDE.md`, `scripts/`, and the shared rule files (`core/`, `core/contract/`, `eval/`, `ui/`, `config/`, `fixtures/`, `specialists/`). A doc stays if any rule file or the person's own track file names it, so no kept rule file points at a deleted file.

| Who | Deletes locally |
|-----|-----------------|
| Nilesh (Track A) | DOC2 specialist docs: bid_leveling, lead_time_prediction, product_discovery, schedule_delivery_risk, spec_submittal_compliance, vendor_prequalification, vendor_subcontractor_discovery; no DOC3 doc; no track file; no rule file |
| Yash (Track B) | DOC2 specialist docs: lead_time_prediction, private_deployment, product_discovery, reviewer_challenger, vendor_prequalification, vendor_subcontractor_discovery; no DOC3 doc; track files: DOC4-trackC.md; rule files (with their CLAUDE.md) in: `src/amber/core/fetch/`, `src/amber/specialists/lead_time/`, `src/amber/specialists/prequal/`, `src/amber/specialists/product_discovery/`, `src/amber/specialists/vendor_discovery/` |
| Arya (Track C) | DOC2 specialist docs: bid_leveling, private_deployment, reviewer_challenger, schedule_delivery_risk, spec_submittal_compliance; DOC3 specialist docs: schedule_delivery_risk, reviewer_challenger; track files: DOC4-trackA.md, DOC4-trackB.md; rule files (with their CLAUDE.md) in: `src/amber/deployment/`, `src/amber/specialists/bid_leveling/`, `src/amber/specialists/compliance/`, `src/amber/specialists/reviewer/`, `src/amber/specialists/schedule_risk/` |

Why the lists are not longer:
- Nilesh keeps all three track files: as integration owner he checks each step's Done-when and Evidence at the merge points (§4.1b), and Track A's steps cite every specialist's DOC3.
- Yash keeps `DOC4-trackA.md` and `DOC3-private_deployment.md`: his GPU machine runs the smoke test, parity and proof (§4.9), so A13's items and the deployment doc are his reading. His steps also cite the receivers of his seams (lead time, vendor discovery, pre-qualification, product discovery, reviewer).
- Arya keeps `DOC3-bid_leveling.md` (the root price-gate rule cites it), `DOC3-private_deployment.md` and `DOC3-spec_submittal_compliance.md`: C1 uses the `get_http_client` surface and the product and vendor steps read compliance's `RequirementRecordPayload`.
- Sohan: no trimming. He reads the shared docs and signs the values listed in §4.5.
- DOC3 documents name their DOC2 source in their header. If that DOC2 file is absent from your copy, the DOC3 `§P` sections are the reference.

---

## §4.8 — Kickoff Prompts

One paragraph per track to paste into the coding agent at the very start. They load only `AGENTS.md` first, then one step, as the Load Order requires.

**Track A (Nilesh, Claude Code)**

You are Track A (Nilesh) on the Amber Specialist Suite, working with Claude Code. Read `AGENTS.md` at the repo root first, and only that. Follow its Load Order: your Session State row says A1, Repo scaffold and CI gates. Open `docs/DOC4/DOC4-trackA.md`, find the A1 block with `grep -n "^## A1 "` and read to the next `^## `, then read only the DOC3-overall sections that block's Reference line names, by heading. The kit has already put every doc and rule file in place and committed; build the scaffold around them. Work in your own worktree on branch `feat/a-a1` (`git worktree add ../amber-a-a1 feat/a-a1`), plan first, write the failing gate check first, then implement. Do not load other steps, whole DOC3 files, `vibe-antipatterns.md` or `prompt-patterns.md` unless a trigger in AGENTS.md says so. Finish with the Evidence block (diff limited to the step's targets, `make gates` output, the three planted-violation failures, one line on why it meets done-when), update your Session State row, and stop.

**Track B (Yash, Claude Code)**

You are Track B (Yash) on the Amber Specialist Suite, working with Claude Code. Read `AGENTS.md` at the repo root first, and only that. Follow its Load Order: your Session State row says B1, Compliance contract and pure layers. Open `docs/DOC4/DOC4-trackB.md`, find the B1 block with `grep -n "^## B1 "` and read to the next `^## `, then read only the DOC3 sections its Reference line names (`docs/DOC3-specialists/DOC3-spec_submittal_compliance.md` by `## §P.n` heading, never the whole file) and open `src/amber/specialists/compliance/AGENTS.md` before your first edit there. Do not wait for Track A's contract (SP1): use the local stand-ins the step's STUB/MOCK line describes, each marked `# TODO(SP1)`. Work in your own worktree on branch `feat/b-b1` (`git worktree add ../amber-b-b1 feat/b-b1`), write the named failing test first, then the code. Touch only the step's folder targets; anything outside your track's ownership is a stop-and-ask. Finish with the Evidence block (diff limited to targets, test output, one line on why it meets done-when), update your Session State row, and stop.

**Track C (Arya, Codex)**

You are Track C (Arya) on the Amber Specialist Suite, working with Codex. Read `AGENTS.md` at the repo root first, and only that. Follow its Load Order: your Session State row says C1, `core/fetch` and source policy. Open `docs/DOC4/DOC4-trackC.md`, find the C1 block with `grep -n "^## C1 "` and read to the next `^## `, then read only the DOC3 sections its Reference line names, by `## §P.n` heading, never a whole file. Codex does not load nested rule files from the repo root, so open `src/amber/core/fetch/AGENTS.md` yourself before your first edit. Work in your own worktree on branch `feat/c-c1` (`git worktree add ../amber-c-c1 feat/c-c1`). There is no plan mode, so state your plan in five lines, then write the named failing test first and implement. Do not wait for Track A: use the stand-ins the step's STUB/MOCK line describes, each marked `# TODO(SP1)`. Touch only the step's targets. Finish with the Evidence block (diff limited to targets, test output, one line on why it meets done-when), update your Session State row, and stop.

---

## §4.9 — Reference-Box Session (Yash)

Yash's GPU machine is the reference private-deployment box (§4.0, Hardware Roles). He does not write the deployment code; he runs it. The session needs: A12 row 11 (images) and A13 row 15 (smoke code) merged, and Yash's hardware report (§4.5) delivered.

1. Pull `main`; `scripts/trim-docs.sh yash` if the files came back. On a connected host run `make private-build` (images, build manifest).
2. `make private-smoke`: the three candidates valid for the VRAM, 3 repeats of 60 runs each, protocol hash already committed. Collect `reports/smoke_<date>.md`, its JSON, the `nvidia-smi` log and the build manifest, and send them to Nilesh. Nilesh records the model selection (`amber-deploy approve`), commits the report and fills `config/models.yaml` (SP10).
3. After SP10 and B10/C13/A10 row 17 outputs exist: `make private-parity` with BYOK keys and the selected model, then `make private-up`, `make private-check`, `make private-proof`. Attach the parity report, `audit_run` and the capture summary (checkpoint 5). Give the parity report to Arya for C13.
4. The detail of each item is in `docs/DOC4/DOC4-trackA.md` step A13 (items 2 and 6) and `docs/DOC3-specialists/DOC3-private_deployment.md` `§P.3.12`-`§P.3.13`. If a command fails, set BLOCKED and tell Nilesh with the output; do not edit deployment code.
5. State the machine honestly: GPU model, VRAM, RAM, OS and whether Docker runs natively or under WSL2 go in the README hardware disclosure. A macOS run by Nilesh is a dev-mode check, never a substitute for these runs.
