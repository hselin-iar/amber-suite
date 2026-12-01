# AGENTS — Amber Specialist Suite

One rule file for every coding session (Codex reads this natively; Claude Code reads it through CLAUDE.md, which imports it).
Repo layout: `src/amber/{core,specialists,deployment,servers,generator,eval}`, `ui/`, `config/`, `fixtures/`, `docs/`. Docs live in `docs/`:
`docs/DOC1.md` (features), `docs/DOC2-overall.md` (architecture), `docs/DOC2-specialists/DOC2-<specialist>.md` (domain rules, rarely needed), `docs/DOC3-overall.md` (shared modules + locked contracts, §3.13; rulings §3.16),
`docs/DOC3-specialists/DOC3-<specialist>.md`, `docs/DOC4/DOC4.md` (shared build guide), `docs/DOC4/DOC4-track{A,B,C}.md` (your steps).
Your copy may be trimmed (`scripts/trim-docs.sh`, DOC4.md §4.7): a doc or a directory rule file that is absent belongs to another track. Do not recreate it and do not edit that track's folders; read its code, tests and `fixtures/seams/` or ask its owner.

## Session State
Each track owner updates only their own row, after every completed step and before ending a session.

| TRACK | OWNER | CURRENT_STEP | LAST_COMPLETED | STATUS |
|-------|-------|--------------|----------------|--------|
| A | Nilesh (Claude Code) | A11 Operator console on `feat/a-a11`, PR not yet open (built whole: shell + remaining components on one branch; the lead decides one PR or the shell/rest split for SP8). Open for Nilesh: visual call on density/colour (YOUR JOB), server gaps listed in the [A/A11] log line, shadcn/ui not adopted (Radix + plain CSS). Cloud model names in `config/models.yaml` are placeholders pending Nilesh | A11 Operator console (`feat/a-a11`, PR not yet open). A9 (#30) merged: SP7 published. A8 (#28), A7 (#26), A6 (#16), A4 (#10) merged | ACTIVE |
| B | Yash (Claude Code) | B7 Seams, handoffs and staleness (PR 1 B3+B6 rebased on `origin/main` 09633ad) | B6 Bid leveling runtime (`feat/b-b6` rebased onto `origin/main`) | ACTIVE |
| C | Arya (Codex) | C6 Store tables for the four specialists | C5 Product discovery pure layers (PRs #20–#22 merged) | BLOCKED |

PAUSED_AT (per mid-flight row): A: — · B: — · C: C6 product discovery is ready locally. M2 needs Track A migration test and ordering decisions.

- Done (C6): Product-discovery schema and revision c6_pd_store apply on SQLite WAL, with no metadata drift.
- In flight (C6): Draft PR #23. The lead-time, pre-qualification, and vendor-discovery preparations are pushed as separate branches.
- Next (C6): Run the store migration suite after Track A updates its baseline-only assertions.
- Open (C6): Track A migration assertions, M2 order, and a transaction boundary for vendor company writes and the decision cursor.
- Files (C6): core/store/schema_product_discovery.py, c6_pd_store.py, shared schema registration, product_discovery/repo.py, and test_repo.py.
NEXT SYNC POINT DUE: SP7 Generator framework and eval harness (A9). SP3, SP4 and SP5 published 1 Dec (main 2b96acb); SP2 published 29 Nov; SP1 published 28 Nov (main 11b91f3).

## Load Order (follow exactly; do not load speculatively)

HOW TO LOAD ONLY A SECTION: every doc opens with a Table of Contents. Find the exact heading text, `grep -n` for that string, read from there to the next heading. Never open a whole DOC3 file: they are 130-200 KB.

SESSION START:
1. Read this file only.
2. Skim the Learnings Log (end of this file) for your track/step.
3. Read your track's row above: RESUMING -> Resuming protocol; BLOCKED -> re-read the entry and wait; CHECKPOINT -> Checkpoint protocol; ACTIVE -> continue.
4. Open `docs/DOC4/DOC4-track<X>.md`, find CURRENT_STEP in its ToC, read that step only.
5. Follow its Reference line: each DOC3 section by heading (`## §P.2` and so on). Locked types: DOC3-overall §3.13.
6. Begin work in your own worktree: `git worktree add ../amber-<track>-<step> feat/<track>-<step>`.

NEW STEP: update your row; append what you learned to the Learnings Log; read only the next step; follow its Reference; begin.

WHEN SOMETHING IS UNCLEAR:
- Feature intent -> DOC1 ToC, one feature (F1-F16) · Architecture -> DOC2-overall ToC section · Shared module or locked type -> DOC3-overall section
- Specialist internals -> that DOC3's `§P.n` · Build order, done-when -> your track file step · Seams -> the `Seam registry` table in the specialist's `§P.14`
- Rulings R1-R11 -> DOC3-overall §3.16

CONTEXT PROTOCOL (keeps a session small):
- One session = one step = one worktree. Start clean (`/clear` in Claude Code; a new thread in Codex). Never carry a finished step's files into the next.
- Load budget: this file + your track row + ONE step block (15-25 lines) + only the DOC3 sections its Reference line names. A step block: `grep -n "^## <ID> " docs/DOC4/DOC4-track<X>.md`, read to the next `^## `. A DOC3 section: `grep -n "^## §P.<n>"`, read to the next `## `; for a long section read just the `### P.n.m` you need.
- Contracts: definitions in DOC3-overall §3.13 (locked L-1..L-12) and §3.16 (R1-R11); code in `src/amber/core/contract/` (never edit). A seam model is the receiver's `tasks/<folder>.py`; the seam list is the receiver's `§P.14` Seam registry.
- Nested rules: `AGENTS.md` files in `src/amber/specialists/<folder>/`, `core/`, `core/contract/`, `core/fetch/`, `deployment/`, `eval/`, `ui/`, `config/`, `fixtures/`. Read the one for a directory before your first edit there (Claude Code loads it when it opens a file there; Codex loads nested files only from its working directory, so open it yourself).
- Long output (tests, logs, diffs): redirect to a file, read only the failures and the tail.
- Context filling or stopping: PP-14. Update your row, PAUSED_AT and a 5-line note (done, in flight, next command, open question, files touched), then stop.
- Codex (Track C): no plan mode, so state the plan in 5 lines before editing, then proceed; same Evidence block.

NEVER load a whole document when its ToC names the section you need. NEVER pre-load the next step. NEVER load `docs/DOC4/vibe-antipatterns.md` or `prompt-patterns.md` unless a trigger below says so.

## States (per track)

ACTIVE: work only on CURRENT_STEP; follow its folder targets and DOC4.md §4.2 rules; do not touch code outside the step's targets; do not ask Nilesh what the docs answer.
  -> CHECKPOINT when done-when holds and DOC4.md §4.3 lists a checkpoint after this step. -> BLOCKED if you lack information or a sync point is not met. -> next step otherwise.
CHECKPOINT: read the checkpoint in DOC4.md §4.3, run exactly its verification, report what you ran and what happened, wait for the integration owner's confirmation. -> ACTIVE on pass, BLOCKED on fail.
BLOCKED: set STATUS BLOCKED; state in 5 lines: what you were doing, what blocks you (paste the error or quote the ambiguity), which doc section you checked and what it said, what you need and from whom. Check Triggers. Wait; no workarounds.
RESUMING: read LAST_COMPLETED, verify its done-when still holds in the code (run its named tests), then set CURRENT_STEP to the next step. Say in one sentence what is done and what is next. Do not trust prior work unverified.

Test discipline: when a test fails, re-run only the failing tests until they pass, then the step's named tests once. Do not re-run a passing suite when no file changed. Say which tests you ran in your Evidence.

## Triggers (read the pointer only when the situation occurs)

| When you notice | Read this immediately |
|---|---|
| A specialist imports another specialist, `amber.deployment` internals, `httpx`/`requests`/`urllib` directly, or an LLM SDK; or you put logic in a route handler or a UI component | `docs/DOC4/vibe-antipatterns.md` AP-06, then `prompt-patterns.md` PP-07 |
| You edit `core/contract/*`, `schemas/`, `ui/src/contract`, or add a field to a `tasks/<folder>.py` seam model to make a test pass | AP-08, then PP-08. Stop: use the `contract-change` process (DOC3-overall §3.13) |
| You invent a field, enum member, finding type, tool name or evidence id that DOC3 §P.2 does not define | AP-09, then PP-08 |
| You reach for LiteLLM, a Claude API call, a GPL/AGPL package, Ollama in a profile, or store Brave results | AP-07, then PP-09. Check `config/licences.yaml` and DOC3-overall §3.7 |
| You say a step is done without the named test output and Evidence block | AP-14, then PP-20 |
| One PR spans two steps, or you skip a checkpoint | AP-02 and AP-22, then PP-15 |
| You add approvals, awards, emailing vendors, a "recommended winner", or a feature outside DOC1 F1-F16 | AP-01 and AP-05, then PP-04 and PP-05 |
| A threshold or weight appears in code, or you choose a value marked `basis: no_public_default` | AP-10 and AP-16, then PP-11. Values belong in `config/rulepacks/<specialist>.yaml`; unsigned ones stay placeholders |
| You paste price text into a prompt, or read a price field without `access.price_view` | DOC3-bid_leveling `§P.5` price gate; stop and open a BLOCKED report |
| Session about to end or context filling | PP-14 |
| Resuming after any break | PP-02 |
| Stuck after 3+ attempts on the same problem | AP-13, then PP-13 |
| Two docs conflict (DOC3 specialist vs DOC3-overall vs DOC4) | PP-17. Order of authority: DOC3-overall §3.13 and §3.16, then the receiver's DOC3 for a seam, then the specialist's own DOC3 |
| Several steps done since DOC3 was last compared with the code | PP-16: compare the DOC3 §P.1 tree with the actual folders; a drift is a deliberate DOC3 update, through the contract-change process if a locked type is involved |
| Session completely off track | PP-18 |
| A track reaches a Sync Point (DOC4.md §4.1a) | Stop. Do not let the gated track start. Confirm the "Confirm" line, update the Session State, then proceed |
| About to touch a Shared Surface (DOC4.md §4.1b) | Check MERGE POINTS in §4.1b; flag it "shared line" in the PR; Nilesh merges |
| About to edit a path outside your track's Ownership entry (DOC4.md §4.1b) | Stop. Ask the owning track, or open a sync/contract PR |
| A locked contract needs to change | Do not edit it. Follow the Contract Change Process in DOC3-overall §3.13 |
| Descope condition (DOC4.md §4.1c) appears true | Re-read §4.1c, apply the cut order exactly, tell Nilesh what was cut and why |
| A human data or sign-off task lands (snapshots, gold list, config values) | Verify it against the step's "CONSUMED BY" and the open-items row in DOC4.md §4.5 before the dependent step starts |

## Agentic Coding Rules

ALWAYS:
- Define task and payload models exactly as the specialist's DOC3 `§P.2` states, in `src/amber/core/contract/tasks/<folder>.py` (folders: bid_leveling, compliance, schedule_risk, lead_time, prequal, product_discovery, vendor_discovery, reviewer, deployment). Inputs `StrictModel`, outputs `OpenModel`.
- Build `subject_key` only through `ids.subject_key(subject_family, subject_ids)` using the specialist's `SUBJECT_FAMILY` map. A verdict, status, band or evidence id never enters it.
- Use `company_id` for companies (never `vendor_id`), `ClockStart` for delivery clocks, `Region` only with a postal code or ISO subdivision, `origin_country: str` otherwise.
- Read time from `ctx.clock`, web from `ctx.fetch`, models from `ctx.llm` role aliases (small, mid, strong, reviewer, vlm, checker), documents from `ctx.docs`, upstream findings from `ctx.findings`.
- Extend a specialist through `pre_validate`, `pre_core`, `plan_core`, `post_core`, `assemble`; register with `@register_specialist`; one line in `ui/src/panels/index.ts`; domain events by short key in `DOMAIN_EVENTS`.
- Put every threshold in the rule pack with its `basis`. A value with no `basis` fails the loader.
- Write the named failing test first (DOC3 `§P.11` and `§P.13` row), then the code. Report Evidence: diff limited to targets, test output, one line on why it meets done-when.

NEVER:
- Never import across specialists or into `amber.deployment` internals; never create an HTTP client or call an LLM SDK outside `core/fetch` and `core/llm` (import-linter and `no_raw_http_clients` enforce it).
- Never put approved, equivalent, qualified, guaranteed, awarded or accepted in an enum, status, statement or prompt output (use "firm" where DOC3 says so).
- Never invent a vendor, product, model number, source, locator or evidence id. An unverified claim becomes an open item, `abstained` or `needs_human`.
- Never override `BaseSpecialist.run()`.
- Never edit generated files (`ui/src/contract`, `schemas/`) by hand; run `make schemas`.
- Never let a sender change a receiver's model; the receiver owns the seam (DOC3 `§P.14` Seam registry).
- Never commit real client data, API keys, or weights; datasets only if `config/licences.yaml` says committable.
- Never merge steps into one PR or skip an Evidence block.

## Quick Reference

- DOC1: MVP F1 contract, F2 ingest and evidence, F3 coordinator and store, F4-F7 T1 specialists, F8-F10 T2, F11 reviewer, F12 private deployment, F13 eval, F14 console, F15 hero package SYN-DC1-GEN, F16 README.
- DOC2-overall: stack and architecture · DOC3-overall: modules §3.2-§3.11, locked contracts §3.13, rulings R1-R11 §3.16.
- DOC4: Track A 14 steps (core spine, reviewer, private), Track B 11 steps (bid leveling, compliance, schedule risk), Track C 14 steps (lead time, product, vendor discovery, prequal, `core/fetch`). Sync points SP1-SP11, merge points M1-M6.
- `docs/DOC4/vibe-antipatterns.md` and `prompt-patterns.md`: load only via Triggers.
- Commands: `make setup`, `make test`, `make gates`, `make schemas`, `make eval SPLIT=dev`, `make demo`, `make private-up` (see Makefile).
- Progress: your track file's CURRENT_STEP. Unclear: the relevant ToC. Stuck: set BLOCKED, follow the state protocol. Ending: update your row, note PAUSED_AT, tell your owner, stop cleanly.

## Learnings Log
Append-only, one line each, written when learned: `[Track/Step] — what was discovered, rejected or decided — date`.
- [setup] — DOC3 confirmed 28 Nov 2026 with rulings R8-R11; DOC4 generated 28 Nov 2026. — 2026-11-28
- [setup] — Hardware: Nilesh develops on a MacBook (macOS dev mode for private deployment, never proof); Yash's GPU machine is the reference private-deployment box (smoke, model pick, parity, proof, demo); his specs are an open item (DOC4.md §4.5). — 2026-11-28
- [A/A1] — The contract guard counts A1's own `src/amber/core/contract/__init__.py`, so the A1 PR must carry `contract-change`; after merge `make gates` is green with no label. `make schemas` exits 0 as a no-op until A2 adds the exporter. Makefile stub steps were inferred from Track A ToC titles. The first `uv sync`, run before `src/amber` existed, left no editable `.pth`; fixed with `uv sync --reinstall-package amber-suite` (a fresh clone is unaffected). — 2026-11-28
- [A/A2] — Accepted all 7 A2 CRs (docs/adr/0001). DOC3 never states the chronological milestone order, so EVENT_ORDER (PO_PLACED before SUBMITTAL_APPROVED) needs B and C to confirm. L-2 `BidClockPhrase.after_approved_drawings` conflicts with "exempt exactly two" and is exempted by name pending a ruling. json-schema-to-typescript turns property titles into aliases that shadow model names, so export strips them. Port methods are not in DOC3; minimal shapes for A5/C1 to refine. — 2026-11-28
- [A/A5] — `openai` 3.x ships its own transport package (`httpx2`) and types `http_client` as `httpx2.AsyncClient`, but a plain `httpx.AsyncClient` works at runtime (probed with a MockTransport), so `get_http_client` stays httpx per DOC3-private §P.3.2 and the adapter casts. The SDK wraps transport exceptions in `APIConnectionError`; the adapter walks `__cause__` to recover `EgressBlocked` (EGRESS_DENIED) and `ReplayMismatch`. Replays sit at the HTTP layer under the egress stub, so a replay exercises the real SDK and gateway. local_safe must drop `not`/`if`/`then`/`else`/`unevaluated*` and turn `oneOf` into `anyOf`: relaxing inside them tightens the outer schema. `ModelEntry` (+`family`, `basis`) lives in `core/llm/models.py` until A12 creates `tasks/deployment.py`; `ports.LLMClient` left as is (B and C fakes use it). Cloud model names are `no_public_default` placeholders the gateway refuses to call; no `checker` or `private` entries (SP10). — 2026-11-29
- [A/SP1] — CI is local-ci (`.local-ci/config`; GitHub Actions is blocked on billing): slim python image, steps call `.venv/bin/*`, `libatomic1` for pyright's Node, `.gitleaks.toml` allowlists deterministic IDs; the contract guard runs by hand with the PR's labels. #3 (C1) was merged by Track C before review, so main stays red on gates until #5. Stacked PRs merged with merge commits (#2, #4, #6) to keep the stacking intact. — 2026-11-28
- [A/A3] — SQLite keeps no tzinfo, so timestamps use `schema.UtcDateTime` (UTC in, aware UTC out, naive refused). Alembic's `migrations/` stays a plain directory (no `__init__`): the import-every-module gate cannot import `env.py`; the runner is `core/store/migrate.py`. The public-names contract forbids `amber.core.store.**` for specialists, so the company-write exception for `vendor_discovery.mint`/`.redirects` is listed in both contracts. Store-only `scope_id` columns on result/finding/evidence/open_item/human_decision; early cutoff needs `edge.invalidated_at` so a child that read the old document directly is never revived. CR-03 `equipment_subclass` not built (default per §4.5). — 2026-11-29
- [C/C3] — VendorRef uses the vendor-discovery IdentityStatus prerequisite (PR #13). C3 contract PR #14 is stacked on it. The synthetic registry validates provenance and provides candidates without enabling live sources. — 2026-11-29
- [C/C4] — VD-HO-1 validates against the merged C3 AssessVendorsTask, excluding inactive entities and preserving the three source finding links. Proposed code maps stay reviewable, and registry adapter tests use synthetic data. — 2026-11-29
- [C/C5] — UCUM parsing covers 48 codes including separate dB and A-weighted rows. Product discovery's evidence-conflict schema uses a prefixed name to coexist with the lead-time schema. — 2026-11-29
- [C/C6] — SP2 is published. The first specialist migration applies without drift. The A3 migration tests hard-code the baseline and example heads and need a Track A update before a C6 revision can pass the shared suite. — 2026-11-29
- [C/C6] — Independent slices are on feat/c-c6-lead-time (c5e0adb), feat/c-c6-prequal (308fc95), and feat/c-c6-vendor-discovery (0baf5e6). Six focused tests passed. The remaining migrations await Track A ordering. — 2026-11-29
- [A/A4] — pdfplumber stays route 1: bake-off on synthetic fixtures 60/60 rows and 4/4 decimals; Docling 59/60 and it rewrites U+2212 and ligatures, so it stays a default-off trial (ADR 0002). Decisions: sched CR-01 accepted hook-based (`register_tabular_reader`), CR-03 `open_original` built, prequal CR-02 AcroForm not built. V2 is exact on text/tabular/web pages, and fuzzy prose applies only on OCR/VLM/Docling, with numbers always exact. cite() takes a caller quote only if it occurs in the stored text and forces `price` when a price token sits under the locator. `register_document` is idempotent per sha256 across scopes (the A3 `document_version_hash` is UNIQUE), so the same bytes uploaded in a second scope keep the first scope: open for Nilesh. Specialists register calcs via `register_calcs` at import; core never imports a specialist. — 2026-11-29
- [A/A6] — A6 is built on `feat/a-a4` (merged in) because `ctx.docs`, `ctx.verifier`, `convert_units` and `calc` need A4; its PR shows A4's commits until #10 merges. `dataclasses.replace(ctx, scope_ids=...)` narrows scopes but `ctx.docs` stays the run-wide reader, so the shared document tools re-check `ctx.scope_ids` (unit isolation). A unit's evidence and the running `Phase` are context variables set inside each unit's own task (`record_evidence`/`run_evidence`, `current_phase()`): the locked `toolset(ctx)` has no phase argument, so a multi-phase specialist reads `current_phase().toolset_phase`. Only tool steps spend budget; code steps always run. Budget exhaustion is `partial`/`abstained` + `BUDGET_EXHAUSTED` (retryable=false) in `errors[]`; core adds no open item because the open-item registry has no budget reason (specialists add theirs, e.g. EVIDENCE_INSUFFICIENT). `BudgetExhausted` lives in `core/tools/base.py` (beside `ToolSet.call`, which raises it) to keep `core.agent` <-> `core.tools` acyclic. Unmapped exceptions become `error` with code `other`; policy codes map to `blocked`. `ProfileView`/`BudgetCaps` are local behind `TODO(A12-row1)`. The jurisdiction `bid_leveling:` block is not in the profiles (Track B authors it; BL Q-3 fallback). `make test-integration` built; `make test-seams` left for A8 (it runs fixtures through the coordinator). — 2026-11-29
- [A/A7] — `AgentLoop` plugs into A6's `UnitScheduler` via `register_agentic_runner` (no second scheduler); per-specialist settings (role, claim model, phase prompts) come from `register_agent_spec`, because the locked `Specialist`/`PipelineSpec` have no agent fields. Agentic units run the spec's code steps after pass 2; each spec tool step's observation is the latest result of its tool, and verified claims sit in `observations[CLAIMS]`, which is how the toy reaches parity. A tool target is any `*_id`/`*_ids` argument (except `expr_id`) and must be an id from the request, task, an earlier tool result's id fields or the evidence ledger; refused calls cost one tool call (prevents free loops). Budget exhaustion adds a non-blocking `EVIDENCE_INSUFFICIENT` open item (owner_role `operator`, from_role = specialist id) naming the unfinished stages; exhaustion during repairs abstains on that claim and still runs code steps. An abstained claim is a `checks_run` entry, not a status change. Checkpoints are in-process (`MemoryCheckpoints`) and keyed by run/phase/unit; a cancelled unit keeps its checkpoint, a failed one drops it (a stale checkpoint was resumed by a later run with the same ids during recording); A8 should back it with the step ledger and wire `pause_run`/`resume_run` to controls. V5 with no hook uses `ctx.llm.check`; no checker reachable gives `skipped`. The A6 test `agentic ... without a registered agent loop` became `... on placeholder cloud models is model_unavailable`. Toy replays: `python -m tests.integration.toy.replays`. — 2026-12-01
- [A/A8] — Coordinator = `Scheduler` over a per-request node ledger: each node is the coordinator's own step `node:<tool>` keyed by (request_id, specialist, tool, completed-task fingerprint), so a re-call with the same request_id or a resume never re-runs a completed node (F3). Node runs use run id `RUN-<h(root run, node)>`; their events go on the ROOT run stream with `node_id`; a follow-up is its own run (`parent_run_id`, new request/correlation ids, depth 1, caller = parent). Gates: `handoff_gate: operator` gates all; `auto` still gates Large runs and every follow-up (§2.14). A run whose only remaining work is pending gates ends `needs_human` with one `POLICY_DECISION_NEEDED` open item per gate; approve/deny then re-call. Size limits the plan (Small 1 specialist, Medium 3; DOC2 §2.4); a same-run handoff past it is an open item. The approval-vocabulary gate refuses `Literal["approved"]`, so a gate verdict is `released`/`denied`. The store refuses writes through `ScopeGuard.system_scan()`, so `StoreEventLog` writes each event under a guard for its own scope. FastAPI reads per-tool body models from `__signature__` (`_with_body`); the MCP Inspector CLI owns `--server`, so server args go after `--`. CR-02 `upstream_results` built generically; PLAN_FILLED not built; `criteria_set_hash` through a `CompletionSources` port (prequal's store adapter is a Track C seam). Not built: store-backed read routes (findings, pages, readiness, changes, decisions), shared MCP tools other than `get_result`, a production `RunWiring`, a store-backed node ledger/checkpoints. Servers overwrite `Request.caller` with the authenticated caller (as with `access`); only the coordinator sets it to the parent on a follow-up. Budgets are per node (DOC2 "≤ 80 steps each"). Cost (toy chain, pipeline mode): Small 1 specialist run / 3 tool calls; Large 3 runs / 9 tool calls. — 2026-12-01
- [B/B3] — Bid leveling contracts & pure layers built (`feat/b-b3` from `origin/main` `2b96acb`). Named `BlInjectionTextPayload` for `PAYLOAD_MODELS["injection_text"]` to avoid model-name collision with `compliance.InjectionTextPayload`; `RegistryScheme` in `prequal.py` is `Literal["SOS", "LICENCE", "UEI", "LEI", "CAGE"]`; `parse_amount` cross-checks `babel.numbers.parse_decimal(strict=True)` against `price_parser` to reject homoglyphs (`4,62O,000`); synthetic PPI snapshot `data/snapshots/ppi/syn_ppi_2026_11.json` + shared `bls_ppi` source/licence/jurisdiction entries flagged as shared lines; placeholders with `basis: no_public_default` tracked by `BlConfig.placeholder_keys`. — 2026-12-01
- [B/B6] — Bid leveling runtime & store (`feat/b-b6` from `feat/b-b3`). Store `bl_*` (`b6_bl_store`, `down_revision="c6_pq_store"`) keeps a local `MetaData()` in `repo.py` so 9 `lint-imports` contracts stay intact; `pre_core` price gate passes `safe_depends=True` to avoid doc reads before `access.price_view` check; `CorePlan` isolates each bidder unit in `bidder` phase before `plug` phase; `FindingFactory.build(..., value_evidence_ids=...)` maps scalar claim checks to exact computed evidence so `Verifier` V1-V4 preserves `leveled_range`/`ordering_statement`; shared lines flagged in `core/store/schema.py`, `tests/integration/store/test_migrations.py`, and `config/rulepacks/bid_leveling.yaml`. — 2026-12-02
- [A/A9] — Eval result files (`EvalCaseResult`/`EvalRunManifest`, DOC3-private §P.2.7) live in `eval/results.py` and `outcome_digest` in `eval/digest.py` until A12 creates `tasks/deployment.py`/`amber.deployment`. Renderer packages are the uv `gen` group (default for dev, never a runtime image). augraphy's `AugraphyPipeline` is not deterministic (it caches inputs in `./augraphy_cache`, downloads fonts in `Scribbles`, and crashes on some seeds), so `render/scan.py` applies a fixed, seeded subset; byte identity is per platform and lockfile. Splits are families x seeds in `config/eval/*.yaml`, locked by `case_set_hash` in `<name>.lock.json`; the sealed split needs `--i-know-this-is-sealed` plus the committed `prereg.lock` hash, which does not exist until SP11. `reextract.py` uses pypdf (the runtime uses pdfplumber/pypdfium2) and an import contract keeps it off verifier/evidence/ingest. The toy family borrows `reviewer_challenger` as its SpecialistId, so toy scorecard rows carry that id. `eval/stats.py` matches B8's temporary `scorers/_stats.py` API, so B switches only the import. — 2026-12-02
- [A/A11] — Console = Next 16 App Router + TS strict (stack CR-overall-34; TanStack Table is v9: `useTable` + `tableFeatures`, no `useReactTable`; shadcn/ui not adopted, Radix via cmdk + plain CSS tokens, system font stacks so nothing is fetched). The browser only calls same-origin `/api/v1/*`; a pass-through route handler forwards to `AMBER_API_URL` (local hosts only) with `AMBER_API_KEY`, so native EventSource works without headers and keeps `Last-Event-ID` resume. SSE frames are named by kind, so the UI lists core kinds in `ui/src/lib/event-kinds.ts` (pytest guards it against `CORE_EVENT_PAYLOADS`) plus panel domain kinds; the server ends a stream at `run.finished`, so the client reopens once from the last seq to drain later events and closes on the empty reply. Reducer parity: `fixtures/events/*.json` folded by both reducers; new `console_review.json` (real Emitter + fold, regenerated by `tests/e2e/console_fixtures.py`, byte-checked by `tests/e2e/test_console_parity.py`) adds open items, stale/recompute, llm/verifier/gate coverage; its envelope sits in `fixtures/events/console/` (outside the Python glob). rjsf v6 ignores `enumNames` and pre-fills `const` defaults: answer schemas should label choices with `oneOf: [{const, title}]`, and the inbox sets `constAsDefaults: never`. Server gaps found (outside A11, not built): no runs list route (mission control lists runs this desk opened, kept in localStorage); `finding_ref` points at a node result that `GET /v1/results` does not return (toy demo: 404), so findings show only on the stand-in; no event carries `handoff_id` (H-...) or the run result id, so Release/Deny takes a typed id unless the envelope is readable; no `answer_open_item`/`cancel_run`/`rerun_specialist`/`dispute_finding`/`inject_revision` controls; no documents/readiness/changes/findings/scorecard/blob/egress-chain routes. Playwright flows run on `tests/e2e/server.py`: the real `create_app` + toy coordinator (flow 1 fully real), plus labelled stand-ins (document original, answer control, recorded review run). `make ui` now starts the console (build + start on :3000); checks moved to `make ui-check`. — 2026-12-02
