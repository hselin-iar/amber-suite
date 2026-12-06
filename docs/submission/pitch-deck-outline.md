# Pitch deck outline (8 to 10 slides) — Track 03: Vertical Agents (Amber sub-agents)

DRAFT for the team to edit. Written from the repository state on 6 Dec 2026 (`main`). Every claim below is backed by a file or test named next to it. Items marked **[HUMAN]** need a person; items marked **[NOT MEASURED]** must not be presented as results until the run that produces them has happened.

## Slide 1: Title
- **Amber Specialist Suite**: eight procurement specialists that Amber can rely on without a person checking every answer.
- Track 03: Vertical Agents. Division: **[HUMAN: Student or Professional]**. Team names and affiliations: **[HUMAN]**.
- One line: "Specialists with sources on every answer, a verifier that refuses to guess, and a private mode that never leaves the box."

## Slide 2: The problem
- Procurement jobs that take days and still miss things: uneven bids, supplier documents against the spec, late equipment, vendor safety.
- Cost of a miss: rework, schedule slip, or an unsafe vendor. A generalist agent cannot be trusted with these without a checker behind it.

## Slide 3: What we built (the suite)
- Eight specialists, one product (README "Architecture & Specialist Suite"): bid leveling, spec/submittal compliance, schedule and delivery risk, lead time prediction (T1); product discovery, vendor discovery, vendor pre-qualification (T2); reviewer/challenger. Plus a private-deployment stack.
- A contract-first Coordinator calls them; one specialist's output is the next one's input (hero chain: bid leveling -> compliance -> lead time -> schedule risk -> prequal -> reviewer).
- Shared typed contracts, one envelope for every answer (`src/amber/core/contract/`).

## Slide 4: Trust by construction (what separates us)
- **Sources on every finding**: the verifier resolves each cited page and region (V1 to V5); the console highlights the exact bounding box on the source page.
- **Never invents**: unverifiable items become `abstained`, `needs_human` or an `OpenItem`, never a guessed value (`core/verifier`). A vocabulary ban keeps "approved / qualified / awarded" out of every status; humans record decisions, agents never do.
- **Confidence plus handoff**: low confidence routes to the Needs-you inbox.
- **No built-in answers**: families generate unseen cases from a seed; held-out split is sealed and read once (`make eval-sealed`), `make eval` refuses it.

## Slide 5: How the suite works together (live architecture)
- Diagram: Amber -> Coordinator -> specialists (MCP/API callable, structured in and out) -> verifier -> envelope -> console. Show handoffs `BL-HO-1..5` and the operator gate.
- Every tool call and model call is an event; the run can be replayed step by step (the scrub-through timeline).

## Slide 6: Private deployment (the harder half of the brief)
- Four independent egress layers: gateway -> guarded transport -> Python audit-hook socket guard -> Linux host firewall rule. Private profile has `allowlist: []` and no telemetry (`config/profiles/private.yaml`).
- Hash-chained `egress.jsonl` and posture probes RT-01 to RT-12; `make private-proof` captures traffic and cross-checks the log.
- Open-weight local models only. Shortlist (all Apache-2.0, weights pinned by Hugging Face commit and sha256): Qwen3.5 (4B and 9B), Gemma 4 12B, Ministral 3 (8B and 14B), gpt-oss-20b as stretch (`config/deployment/smoke_candidates.yaml`). Checker: MiniCheck-Flan-T5 (MIT).
- **Hardware disclosure**: NVIDIA GeForce RTX 4050 Laptop GPU, 6141 MiB VRAM; AMD Ryzen 7 7445HS; 15.2 GiB RAM; Windows 11 with WSL2 Ubuntu; Docker 29.10.1. A 6 GB tier candidate was added for this box.
- **[NOT MEASURED]** Live local-model accuracy, latency and cloud-vs-private parity: waiting on the SP10 GPU smoke run and SP11 sign-offs. Say so on the slide: "measurement protocol pre-registered; run in progress".

## Slide 7: Evidence we can show today
- Deterministic hero package `SYN-DC1-GEN` (`make setup`; byte-identical regeneration, seed 2026; every file carries synthetic / generator version / seed provenance). It is marked `status: partial` with explicit gaps in the manifest: be upfront about it.
- Gates on main: ruff, pyright strict, import-linter contracts, contract guard, schema generation, thousands of tests (3,790 pytest on main on 6 Dec; confirm the current number before printing), console typecheck/lint/Vitest/Playwright, a no-CDN offline scan.
- Offline coordinator demo: `make demo`, 0 LLM calls, $0.
- **[NOT MEASURED]** dev scorecards per specialist and fabricated-entity/unsupported-claim counts on dev: needs the cloud dev eval (Reviewer provider and quota pending).

## Slide 8: Models, cost and latency (required by the brief)
- Cloud dev profile: `claude-haiku-5-5` (small), `claude-sonnet-5-5` (mid, strong, vlm). Reviewer: **[HUMAN: provider and model still to be named; must differ from `strong`]**.
- Private: open-weight GGUF from the shortlist above, chosen by the pre-registered smoke decision rule (zero dangerous errors, JSON-valid after repair, context at least 16384, p95 latency cap).
- Per-run cost and response time: **[NOT MEASURED]** until a live run. Offline demo and hero chain test cost $0 because they make no model calls. Do not quote any other figure.

## Slide 9: Honest limits and what is next
- Pending human gates: SP10 (GPU smoke run on the reference box), SP11 (domain sign-offs on thresholds, then one sealed evaluation, then tag `v1.0`).
- Values with no public default stay marked `no_public_default` and are refused at runtime until signed.
- Known gaps listed in the README: 6 GB VRAM vs the 8 to 12 GB shortlist, WSL2/Linux required for the network proof, parity not yet measured.
- Why this is a strength: the system fails closed and says what it does not know.

## Slide 10: Ask / close
- "Something a procurement manager would use tomorrow": run `make setup && make demo`, open the console, follow one finding to its source page.
- Repository link **[HUMAN]**, demo video link **[HUMAN]**, contact **[HUMAN]**.

## Claims checklist (do not go beyond these)
| Safe to say | Not yet |
|---|---|
| Eight specialists plus coordinator, typed contracts, one envelope | "World-class accuracy" or any accuracy figure |
| Every finding cites source page and region; verifier V1 to V5 | Cost per run or latency for live models |
| Abstains and hands to a human instead of guessing | "Close to cloud accuracy offline" (parity unmeasured) |
| Private mode: empty allowlist, four egress layers, hash-chained log | Full offline proof on the reference box (needs `private-proof` run) |
| Synthetic data only; deterministic generator with provenance | Anything about real client data |
