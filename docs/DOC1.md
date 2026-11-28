# DOC 1 — Project Brief & Feature Specification

Project: **Amber Specialist Suite** (Kaya AI Hackathon, Track 03: Vertical Agents)
Version: 1.2 · 26 Nov 2026 · Status: **signed off** (Nilesh, 22 Nov) with bet priorities in §1.5 · v1.2: BYOK models (no Claude API); F14 expanded to the operator console

## Table of Contents
- §1.0 — Intake Summary & Team Roster
- §1.1 — Design Thinking Foundation
- §1.2 — Feature Set (MoSCoW)
- §1.3 — Novel Feature Suggestions
- §1.4 — User Flow Overview
- §1.5 — Technical Differentiator
- §1.6 — Assumptions & Open Questions

---

## §1.0 — Intake Summary & Team Roster

**What we are building.** A suite of nine callable specialist agents that Kaya's generalist agent, Amber, can invoke one at a time or in chains. Eight come from the problem statement: bid leveling, schedule and delivery risk, spec and submittal compliance, product discovery, lead-time prediction, vendor/subcontractor discovery, vendor pre-qualification, and private deployment. The ninth is Sohan's reviewer-challenger. Every specialist takes structured input, returns structured output with verified citations and a confidence band, abstains when evidence is thin, and never makes an award, approval or contact.

**Inputs this plan builds on.**
- Research: `research/00_SYNTHESIS.md` (v2) and streams G1–G6, plus 17 Consensus topic files.
- Teammate designs:
  - Yash: bid leveling, schedule risk and compliance (20 Nov).
  - Arya: product discovery, lead time and vendor discovery (22 Nov).
  - Sohan: pre-qualification, private deployment and reviewer-challenger (22 Nov).

**Constraints confirmed in intake.**
- Deadline more than 2 weeks away.
- Two coding tracks, A (Nilesh) and B (Yash), with sync and merge points.
- Stack: Python core, Next.js UI. Cloud models are bring-your-own-key through a provider-agnostic gateway: **no Claude API is available** (corrected 26 Nov).
- Private mode on a Windows/Linux laptop with an 8–12 GB NVIDIA GPU.
- All nine specialists ship, at tiered depth.

```
TEAM ROSTER (time is not a constraint — no per-person hour budgets):
  Nilesh — codes fluently with coding agents — architecture, eval, UI, integration — Track A
  Yash   — codes — domain lead for leveling/schedule/compliance (authored their designs) — Track B
  Sohan  — non-coder track — pre-qual domain, security red-team set, reviewer rubric, private-mode test runs
  Arya   — non-coder track — product/lead-time/vendor domain, source registry, lead-time evidence rows, discovery gold lists
INTEGRATION OWNER: Nilesh (confirmed)
```

---

## §1.1 — Design Thinking Foundation

Framework: Jobs-to-be-Done for the procurement manager, with Double Diamond discipline. The first diamond (discover and define) was the research phase. This document closes it.

```
PROJECT NAME: Amber Specialist Suite
TAGLINE: Nine evidence-first procurement specialists that Amber can call, each one
         showing its sources, admitting what it doesn't know, and handing every
         decision to a named human.

PROBLEM STATEMENT
  Who:           Procurement managers, estimators and schedulers buying long-lead
                 mission-critical equipment (generators, switchgear, UPS, chillers)
                 for data center projects.
  Pain:          The decisions that move cost and schedule rest on reading dozens of
                 inconsistent PDFs by hand: bids that each cover different scope,
                 datasheets that may not meet the spec, delivery claims that may not
                 hold, vendors nobody has vetted. Misses surface months later as
                 change orders, revise-and-resubmit cycles or late equipment.
  Current state: Spreadsheet leveling sheets, manual submittal review (owner review
                 averages ~22 days; ~35% revise-and-resubmit, which roughly doubles
                 lead time), lead times from memory or a supplier's word, vendor
                 lists from someone's contacts. Incumbent tools (Procore Submittal
                 Review agent, Autodesk Bid Proposal Agent, beta) now *extract*
                 exclusions and flag deviations.
  Root insight:  Extraction is becoming table stakes. What a manager can't get today
                 is a *defensible* answer: a leveled range with every adjustment's
                 basis shown, commercial-term risk kept separate from price, an honest
                 "too close to call" or "cannot assess", and findings that stay
                 correct when one document changes. That defensibility is what they
                 would pay for, because it is what they must justify upward.

POINT OF VIEW
  A procurement manager awarding a multi-million-dollar long-lead package needs
  findings they can defend line by line, because the cost of a confident wrong
  answer (a missed exclusion, an undisclosed deviation, a delivery that misses
  need-by) is far higher than the cost of a flagged unknown.

HOW MIGHT WE
  HMW-1 (amplify): How might we keep the estimator's leveling-sheet habit (columns,
         adjustments, notes) but make every cell clickable to its source?
  HMW-2 (eliminate): How might we remove the hours spent re-reading the same PDFs
         when one addendum or datasheet revision arrives?
  HMW-3 (reframe from goal): How might we help a manager reach "ready to award"
         with a short, owned list of blocking items rather than a pile of analysis?
  HMW-4 (question assumption): What if the most valuable thing an AI specialist
         says is "I can't verify this, and here is who can"?
  HMW-5 (goal behind goal): How might we make the award memo the manager sends
         upward write itself from verified evidence?

CORE VALUE PROPOSITION
  Each specialist turns a messy document set into findings where every claim is
  re-checked against its page and box, every number is computed by code, and every
  gap becomes a precise question with an owner. The suite chains these findings:
  a bid's alternate product goes to compliance, its delivery claim goes to lead time
  and schedule risk, and its vendor goes to pre-qual. When one document changes,
  only the findings built on it are recomputed. Nothing else on the market
  combines leveled ranges, commercial-risk tracking, measured accuracy and
  abstention.
```

**Who calls us.** The direct "user" of every specialist is Amber, an agent. Tool descriptions, schemas and error messages are therefore product surfaces, and measured studies show interface quality changes agent success (synthesis finding 10). The human user is the procurement manager who reads Amber's package and our evidence viewer.

---

## §1.2 — Feature Set (MoSCoW)

**Depth tiers** (applies to every specialist feature below):

| Tier | Specialists | Eval depth | Agentic core |
|---|---|---|---|
| T1 (deepest) | Bid leveling, spec & submittal compliance, schedule & delivery risk, lead-time prediction | 40 dev / 50 sealed / 15 adversarial / 15 OOD cases; pass^3; ablations | Full tool-using loop |
| T2 (solid) | Vendor pre-qualification, product discovery, vendor discovery | 30 dev / 40 held-out; adversarial subset | Full loop (discovery: bounded search loop) |
| T3 (narrow, essential) | Reviewer-challenger, private deployment | Targeted tests: reviewer ablation A2/A3; private-mode network-off + parity runs | Reviewer: one-round triggered loop; private mode: code, no agent |

### MUST HAVE (MVP — the submission fails without these)

**F1 — Shared contract and tool surface**
- Description: one `amber.handoff` envelope merging Yash's, Sohan's and Arya's drafts, served over MCP and plain HTTP from the same JSON Schemas. Each specialist exposes 2–4 workflow-level tools.
- Why load-bearing: the brief requires agents that are callable, take and return structured data, and share formats. Without this, nothing chains.
- Acceptance criteria:
  - Every tool declares `inputSchema` and `outputSchema`, and returns `structuredContent` plus the same JSON as text.
  - Golden fixtures for every tool validate in CI.
  - No output enum can express "approved", "equivalent", "qualified" or "guaranteed".
  - `abstained` and `needs_human` are normal results; `isError` is set only for real failures.

**F2 — Document ingestion and evidence layer**
- Description: parse PDFs into pages, words with boxes and tables. Route hard pages to OCR or a VLM. Stitch tables that split across pages. Mint locators as page + bbox + table cell + char span + document hash + verbatim quote. Run the verifier V1–V4 in code and V5 for judgment claims.
- Why load-bearing: "show sources for every answer" and "never make things up" are the two heaviest judging rules.
- Acceptance criteria:
  - Unsupported-claim rate is 0 on the held-out set.
  - An independent re-extraction script confirms ≥98% of locators.
  - Numeric cells are cross-checked against raw words.
  - Hidden and off-page text is flagged as a finding.

**F3 — Coordinator and findings store**
- Description: deterministic code for task sizing (Small/Medium/Large), the call plan, the step ledger with idempotency keys, a 2-retry cap, budgets, human gates (block and resume by `request_id`), and build-system staleness with early cutoff.
- Why load-bearing: covers state and recovery, selective orchestration, and "add up to more than the sum".
- Acceptance criteria:
  - After a datasheet revision, only the dependent findings are marked stale and recomputed (verified by test). Unchanged outputs stop propagation.
  - Re-calling a request with the same `request_id` after a human decision skips completed steps.
  - A Small request costs measurably less than a Large one (reported in the README).

**F4 — Bid leveling (T1)**
- Description:
  - Builds a scope baseline and maps each bid line as included, excluded, silent, conditional or alternate.
  - Classifies items with the 26-code exclusion and commercial taxonomy.
  - Computes leveled ranges, keeping stated, estimated and unpriced adjustments separate, with a separate commercial-risk column.
  - Runs the World Bank price screens.
  - Drafts neutral clarification questions.
  - Gives a conditional recommendation, or "too close to call".
- Why load-bearing: it is the first specialist in the brief and the core of the award story.
- Acceptance criteria: on the held-out set, precision and recall for planted scope gaps and exclusions are reported. False-recommendation rate is reported as a headline, with a target of 0 on near-ties. Every adjustment cites its basis. No cross-bidder leakage (canary test).

**F5 — Spec & submittal compliance (T1)**
- Description:
  - Splits the spec into atomic requirement records (parameter, operator, value, unit, condition, locator).
  - Extracts supplier claims, ranking evidence by document type.
  - Issues one of six verdicts: compliant, deviation_declared, deviation_undisclosed, missing_evidence, conflicting_evidence, cannot_assess.
  - Drafts RFIs.
  - Routes safety, listing and code items to the design professional.
- Acceptance criteria: false-compliant rate is the headline, with a target of 0 on safety items. Precision and recall are reported per deviation type. Every verdict cites both sides.

**F6 — Schedule & delivery risk (T1)**
- Description:
  - Reads XER, MSPDI or CSV schedules.
  - Builds each procurement item's chain from submittal to set.
  - Runs our own CPM on a copy and cross-checks it.
  - Runs the DCMA-14 checks as flags, plus procurement-specific checks.
  - Combines P50/P80 delivery with need-by.
  - Classifies each item as can-delay-finish, watch, no-impact or cannot-determine, and proposes mitigation options.
- Acceptance criteria: at-risk recall is checked against an independent CPM. False-on-time rate is the headline. The agent switches to restricted mode when schedule health fails. It never edits the source schedule.

**F7 — Lead-time prediction (T1)**
- Description:
  - Builds evidence-pooled reference ranges from dated sources weighted by rank.
  - Adds explicit driver lines and a stage breakdown, with clock-start normalization.
  - Lets a supplier quote override the range, with a sanity check against it.
  - Attaches an as-of date, evidence count and confidence to every estimate.
  - Hands off to a human when evidence is thin (for example, chillers).
- Acceptance criteria:
  - Reports MAE and P80 coverage (target about 80%).
  - Under-prediction rate on long-lead items is the headline.
  - Never answers from memory: every figure traces to a fetched evidence row.

**F8 — Vendor pre-qualification (T2)**
- Description:
  - Runs checks PQC-01 to PQC-15. Code owns expiry, limits, ratios and the TRIR maths; the LLM reads exclusions and narrative; humans own adverse history and references.
  - Computes `screen_result` (criteria_met, flagged, criterion_failed, insufficient_evidence) in code.
  - Hard fails only on an expired licence, insurance or workers' comp, or a UEI exclusion hit.
- Acceptance criteria: false-pass rate is the headline. Missing-document recall is reported. Every threshold lives in config.

**F9 — Product discovery (T2)**
- Description: produces a requirement-by-candidate comparison matrix (Arya's cell statuses) with must-match parameters per equipment type. Fetch-then-verify applies to every model string, and the spec's substitution clause is honoured. Output is a review package, never "equivalent".
- Acceptance criteria:
  - Fabricated-entity rate = 0.
  - Precision@5 is reported against a frozen gold list.
  - A must-match parameter that is missing gives UNKNOWN, never MET.

**F10 — Vendor/subcontractor discovery (T2)**
- Description: a bounded search loop proposes candidates. Code verifies each one against registries and official sites (name match ≥0.92). Output is a ranked list with role and evidence gaps.
- Acceptance criteria:
  - Fabricated-vendor rate = 0.
  - Precision@10 is reported.
  - Absence from a registry is reported with its coverage, never as a negative finding.

**F11 — Reviewer-challenger (T3)**
- Description: a triggered, tool-using reviewer from a different model family that checks meaning-level equivalence and cross-agent consistency. It runs one round and can only flag, never approve.
- Acceptance criteria: ablation A2 (without the reviewer) shows its effect on false-compliant and false-recommendation rates. If it shows none, the reviewer is cut and its findings go straight to humans.

**F12 — Private deployment mode (T3)**
- Description: one command (`docker compose -f private.yml up`) starts the suite with a local open-weight model on an 8–12 GB GPU. The egress allowlist is empty, an internal network is used, and weights are baked into the image. Logs hold hashes only.
- Acceptance criteria:
  - The gold set runs to completion with the network off.
  - Zero outbound packets are captured.
  - A side-by-side report against the cloud mode covers per-field accuracy, per-item agreement and p50/p95 latency.
  - Expected gaps are reported honestly.

**F13 — Evaluation harness and synthetic generator**
- Description: a seeded generator produces documents with planted issues and answer keys. The harness covers dev, sealed, adversarial and OOD splits, runs pass^3, reports Wilson intervals and a dangerous-error headline, and runs ablations A0, A1, A2 and A9 (A3–A8 are Should). It produces a scorecard and pre-registers metrics with a committed hash.
- Why load-bearing: judges test on unseen inputs, and measured accuracy is our biggest differentiator.
- Acceptance criteria:
  - `make eval` reproduces the scorecard from a clean checkout.
  - The held-out set has not been seen during tuning (enforced by hash).

**F14 — Operator console and award-readiness viewer (Next.js)** — *expanded 26 Nov: the UI is a first-class deliverable*
- Who it serves: a human at a desk who supervises the specialists working under Amber. The more this person can see, interact with, audit, visualise and control, the better.
- Description: one console with linked views (full design in DOC2-overall §2.14):
  - **Live run view.** The call plan as a graph (coordinator → specialists → handoffs → follow-up runs). Each node shows status, budget used, model alias and runtime (LOCAL/CLOUD) and elapsed time, and updates live.
  - **Agent trace inspector.** For any specialist run, every step of the agentic core in order: model call (role alias, tokens, latency, cost), tool call with arguments and result, verifier verdict, repair attempt, gate fired. Includes prompt and completion text, which is stored locally and scope-locked.
  - **Evidence viewer.** Clicking any finding, value or citation opens the PDF page with its bbox highlighted. A side panel shows the verifier checks (V1–V5) and the independent re-extraction result.
  - **Award-readiness screen.** Status and blocking items, leveled ranges, a commercial-risk strip with a validity countdown, delivery vs need-by, compliance counts, and Verified / Check / Needs-you bands. No award is pre-selected.
  - **"Needs you" queue.** Open items grouped by owner role and sorted by deadline. They can be answered inline through their `answer_schema`, and each answer is written as a HumanDecision.
  - **Controls:**
    - pause, resume or cancel a run
    - approve or deny a pending handoff or follow-up run
    - raise or lower a run's budget within profile limits
    - rerun one specialist, or rerun in pipeline mode (A9) for comparison
    - pin a model alias for a rerun
    - mark a finding disputed, with a reason
    - inject a document revision and watch the "what changed" diff
    - switch deployment profile (with a confirmation step)

    Controls never let the agent approve anything: humans record decisions, and agents never do.
  - **Audit and replay.** The step ledger, HumanDecision log and hash-chained EgressLog, all searchable. Any run can be replayed step by step from stored fixtures, and two runs can be diffed (`deployment.compare_runs`, cloud vs private).
  - **Visualisations:**
    - the staleness dependency graph (before and after)
    - the leveling spreadsheet with clickable cells
    - the delivery Gantt with P50/P80 bands against need-by
    - the compliance requirement × claim matrix
    - the confidence heatmap overlay on pages
    - cost and latency per specialist
    - the eval scorecard with CIs
- Acceptance criteria:
  - Every finding opens its cited region.
  - Every agent step of a run is visible in order within 1 s of happening.
  - Every control is recorded as an attributable event in the audit log.
  - A paused run resumes from the ledger without repeating completed steps.
  - The console renders the hero scenario end to end from stored data, with no hardcoded content.
  - The console works fully in private mode, with no CDN or external fonts.

**F15 — Hero scenario package**
- Description: SYN-DC1-GEN, four 2,000 kW standby generator sets (OFCI), built on public UFGS 26 32 15 and 01 33 00. Synthetic bids, datasheets, certificates and a CPM schedule are generated from seeds, with the planted issues from synthesis §5.
- Acceptance criteria: one command regenerates every file, and every file carries its provenance (synthetic, generator version, seed).

**F16 — Operability: README and disclosures**
- Description: setup commands, models used, cost and latency per run (measured), data provenance, limits and failure cases, and the private-mode endpoint list (empty).
- Acceptance criteria: a fresh machine reaches a demo run following only the README.

### SHOULD HAVE (high value, not blocking MVP)
- **Second package: static UPS (UFGS 26 33 53).** Deferred because one package proves the chain; a second proves generality.
- **Ablations A3–A8.** Deferred because A0/A1/A2/A9 carry the architecture claim.
- **Live registry connectors** (SAM.gov, DOL OSHA, ENERGY STAR APIs). Deferred because offline snapshots plus a frozen gold list are enough for the eval. Live calls need allow-listing and API keys (SAM free keys allow 10 requests/day).
- **VLM fallback for hard pages** (scans, borderless tables). Deferred because text-layer + OCR covers the hero set; the VLM adds robustness for OOD.
- **MCP elicitation mirroring of `open_items`.** Deferred because client support is patchy.
- **Prompt optimization (DSPy/GEPA) for 1–2 extraction prompts.** Deferred until a dev set exists.

### COULD HAVE (backlog)
- Cooling package (chiller/CRAH) with an expert-elicitation UI for lead times.
- Native MPP schedule import.
- Collusion/bid-pattern flags.
- A2A Agent Card per specialist.
- Kaya data adapters (their submittal and lead-time records as inputs).

### WON'T HAVE (explicitly cut)
- **Contacting bidders or vendors, sending email, negotiating.** Hard gate in the jurisdiction profile; a human sends.
- **Awards, approvals, stamps, waivers, qualification decisions.** Schema cannot express them; humans record decisions.
- **Scraping UL Product iQ or AHRI.** Their terms forbid it or require a licence; human lookup only.
- **Fine-tuning models.** Time and data cost with no clear gain at hackathon scale.
- **Real client data.** The brief forbids confidential data; everything is public or synthetic.
- **The Amber generalist itself.** That is Track 01. We ship a thin demo coordinator only.
- **User accounts and multi-tenant auth.** Not needed for the demo; isolation is per project and per bidder scope.

### ⚠️ SCOPE CREEP FLAGS
- Building a "team of agents" per specialist (debating sub-agents). The evidence says it hurts sequential work. One agent per job.
- Building console views for data the backend does not emit yet. The run-event stream (DOC2-overall §2.14) comes first, then each view is built on real events. The console is a headline deliverable, so this flag is about order, not priority.
- Chasing live registry APIs before the offline snapshots work.
- Adding equipment packages before the generator package passes its held-out run.
- An LLM orchestrator inside the suite that duplicates Amber.

---

## §1.3 — Novel Feature Suggestions

*Suggestions for consideration, not requirements.*

1. **"What changed" recompute diff** (lens: SCAMPER, Modify; analogous: Git diff and build systems).
   - What it does: when a datasheet revision or addendum lands, the viewer shows exactly which findings went stale, which were recomputed, and which stayed fresh because their output didn't change (early cutoff).
   - Hint: render the `edges` table as a dependency graph with before/after values.
   - Why it compounds: it makes F3 visible, and it is the strongest live-demo moment.
2. **Bbox evidence overlay with a confidence heatmap** (lens: analogous inspiration from 3D/vision annotation tools).
   - What it does: highlights every cited region on the page image, coloured by band, so a reviewer sees at a glance which parts of a bid drove which findings. Uncited dense regions hint at missed content.
   - Hint: draw locator bboxes on pdf.js canvases.
   - Fit: suits Nilesh's vision background.
3. **Clarification pack generator** (lens: worst-idea reversed; the worst version leaks one bidder's price to another).
   - What it does: produces one neutral question set per bidder, identical in form for the same issue, passed through the CG-2 linter, ready for a human to send.
   - Why it compounds: it turns abstentions into action.
4. **Award scenario chaining: "what if we award to B?"** (lens: SCAMPER, Combine).
   - What it does: chains leveling (B's leveled range), lead time (B's delivery claim vs reference range), schedule (finish effect) and pre-qual (B's status) into one scenario card per bidder.
   - Hint: the coordinator runs a fixed call plan per scenario label (already in Yash's design).
5. **"Needs you" routing with deadlines** (lens: JTBD, the goal behind the goal).
   - What it does: groups abstentions and open items by owner role and sorts them by the earliest hard deadline (price-validity expiry, factory slot reservation). The manager's to-do list writes itself.

---

## §1.4 — User Flow Overview

```
Amber request ("Compare these 3 generator bids; can we award by 4 Dec without
hurting the schedule?")
  → Coordinator sizes task (Large) and plans calls; checks document currency
  → Bid leveling (agentic core) ──alternate model──→ Compliance
            │                    └─delivery claim──→ Lead time → Schedule risk
            └─vendor IDs───────────────────────────→ Pre-qualification
  → Verifier re-opens every locator (code); failures → located repair → abstain
  → Reviewer-challenger on triggers (judgment findings, near-ties, disagreement)
  → Coordinator assembles the package (status, findings, open items, depends_on)
  → Amber relays it; the manager opens the award-readiness viewer
  → Value moment: "Not ready: 4 blocking items, each with an owner and a cited
    page; A and B too close to call; B's start time 15 s vs 10 s spec,
    undisclosed"
  → Manager records decisions / sends clarification packs (human action)
  → A new datasheet revision arrives → only dependent findings recompute →
    the viewer shows the "what changed" diff
        ↓
  Error / edge paths:
  missing or unreadable file → partial result + open item;
  stale addendum → provisional, no recommendation;
  evidence too thin → abstain with "who can supply";
  private mode and model down → MODEL_UNAVAILABLE, never falls back to cloud;
  injection text in a PDF → quoted as a finding, no status change
```

---

## §1.5 — Technical Differentiator

**Decision (Nilesh, 22 Nov): all five bets are taken, at unequal priority.**

| Priority | Bets | Meaning |
|---|---|---|
| P1 — prove the core works | A (verified evidence), B (agentic core beats fixed pipeline), E (fair, pre-registered evaluation) | Built and measured first; nothing in P2/P3 starts until A, B and E have a working end-to-end slice |
| P2 — next | C (staleness graph + "what changed" diff) | Rerun only affected work; demo moment |
| P3 — experiment | D (private-mode on the laptop GPU) | Measured honestly, not promised: report the local model's errors, abstentions and latency vs cloud. **Do not lock model size until a smoke test on the actual 8–12 GB GPU.** |

```
DIFFERENTIATOR A: Verified-evidence layer — bbox locators + code verifier + independent
                  re-extraction check, proven by an unsupported-claim rate of 0.
  WHY IT FITS:     The two heaviest judging rules (sources for every answer; never
                   invent) become measurable guarantees instead of claims. LLM
                   citations are often wrong (up to 57% post-rationalized; best open
                   model 22.5 strict attributed accuracy).
  FEASIBILITY:     High — pdfplumber gives char boxes; verifier is plain code.
  FALLBACK:        Page-level locators + quote match (V1–V2 only).
  LITERATURE-BACKED: yes — already grounded (synthesis §3.2; C03, C05).

DIFFERENTIATOR B: Agentic core, deterministic shell — each specialist is one
                  tool-using agent; code guarantees arithmetic, citations, budgets,
                  permissions; proven by an OOD layout suite and ablation A9
                  (rigid pipeline vs agentic core).
  WHY IT FITS:     Judges test unseen inputs; closed loops absorbed >40% of faults that
                   broke linear pipelines; one-agent-per-job avoids multi-agent error
                   amplification (17.2× vs 4.4×).
  FEASIBILITY:     Medium — loop + tools are standard; A9 needs a pipeline variant.
  FALLBACK:        Specialists that fail OOD run in pipeline mode (same tools, fixed
                   order); A9 reported honestly.
  LITERATURE-BACKED: yes — prompt below.

DIFFERENTIATOR C: Build-system staleness graph with early cutoff and the "what
                  changed" diff (§1.3 #1).
  WHY IT FITS:     Procurement documents change constantly (addenda, revisions,
                   quotes); recomputing only what changed is both cheaper and the
                   most convincing demo of state and recovery.
  FEASIBILITY:     Medium-high — edges table + trace hashes; ~1–2 days.
  FALLBACK:        Invalidate the whole package on any input change.
  LITERATURE-BACKED: no — engineering pattern (Build Systems à la Carte).

DIFFERENTIATOR D: Private-mode parity report on an 8–12 GB laptop GPU.
  WHY IT FITS:     Data center and government owners can't send data to a public
                   cloud; the brief asks for offline operation, near-cloud accuracy,
                   and one-command deploy. Few teams will publish a real parity table.
  FEASIBILITY:     Medium for the offline run; Low–Medium for close parity (a 7–14B
                   quantized model cites far worse than frontier models; expect more
                   abstentions).
  FALLBACK:        Offline run on the T1 extraction subset + honest gap report
                   (abstention rate up, dangerous-error rate unchanged = still safe).
  LITERATURE-BACKED: yes — prompt below.

DIFFERENTIATOR E: Pre-registered evaluation — sealed held-out set, pass^3,
                  dangerous-error headlines, Wilson intervals, committed metric hash.
  WHY IT FITS:     Turns "trust us" into numbers a judge can rerun with `make eval`.
  FEASIBILITY:     High — mostly discipline plus the generator.
  FALLBACK:        Smaller held-out set (25 cases per T1 specialist).
  LITERATURE-BACKED: yes — already grounded (synthesis §6).
```

**Research prompts for the literature tool** (optional accuracy upgrade; DOC 2 does not wait for them):

```
B: "What validated evidence (last ~5 years) compares fixed LLM extraction pipelines
    with tool-using LLM agents (ReAct-style loops) on heterogeneous document
    information extraction with citations — accuracy, robustness to unseen
    layouts, cost, and failure modes?"

D: "What are measured accuracy and grounding gaps between 7–14B quantized
    open-weight LLMs and frontier models on PDF table/field extraction with
    span-level citations, and which techniques (two-step extract-then-format,
    constrained decoding, retrieval chunking) narrow the gap?"
```

---

## §1.6 — Assumptions & Open Questions

- Nilesh is the integration owner (confirmed). Time is not a constraint.
- [ASSUMPTION: Judges may bring unseen files, so OOD and adversarial suites are first-class.]
- [ASSUMPTION: Amber may call one tool at a time, so cross-call state is keyed by `request_id`.]
- Open: what "Finish First" means (ask the organizers); whether Amber fixes an envelope or durable workflow engine; whether Kaya holds bid documents or only submittals and lead times.
- Open: a 7–14B local model on 8–12 GB is the private-mode tier. DOC 2 picks the exact model after a smoke test on 10 dev cases.
- Known tension: Sohan's private-deployment design allows redacted "internal" data to reach hosted models. DOC 2 keeps that only for a hybrid cloud profile. The `private` profile has an empty allowlist (the brief says nothing may leave).
