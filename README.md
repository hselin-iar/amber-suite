# Amber Specialist Suite

Synthetic-data construction procurement audit and pre-qualification workbench: **8 domain specialists**, a **contract-first Coordinator**, verifier-backed **bbox evidence**, an **Operator Console**, and a **local-only Private Deployment stack** with four egress layers.

> **Important status disclosures:**
> - All packages, benchmarks, bids, certificates, and schedules shipped in this repository are **synthetic** (`SYN-*`). No real client data, real vendor quotes, or unverified claims are included.
> - **Human gates still pending (`SP10` / `SP11`):** live local-GPU smoke selection (`eval/smoke/protocol.lock` + `config/deployment/smoke_candidates.yaml`), live cloud eval runs, human sign-offs on `basis: no_public_default` thresholds, and `config/eval/prereg.lock` sealed evaluation (`make eval-sealed`) have **not** been executed yet. Pending values stay explicitly marked as placeholders and are refused at runtime until signed.

---

## Architecture & Specialist Suite

| Tier | Specialist ID (`src/amber/specialists/`) | Purpose |
|---|---|---|
| T1 | `bid_leveling` | Multi-bidder quote extraction, scope/commercial normalization, arithmetic/escalation checks, price-gated handoffs (`BL-HO-1..5`) |
| T1 | `spec_submittal_compliance` | Requirement extraction, submittal comparison, unit/numeric normalization, `cannot_determine` abstention |
| T1 | `schedule_delivery_risk` | CPM schedule ingestion (`XER`/`MSPDI`/raw tables), factory clock anchors (`PO_PLACED` / `SUBMITTAL_APPROVED`), risk classification |
| T1 | `lead_time_prediction` | Factory delivery estimation (quantile pool) and vendor quote reasonableness checks |
| T2 | `product_discovery` | Alternative product matching against technical constraints & UCUM unit equivalence |
| T2 | `vendor_discovery` | Entity resolution, canonical `company_id` minting/redirects, snapshot provenance |
| T2 | `vendor_prequalification` | Safety (OSHA 300A TRIR/DART), EMR, bonding, COI, licence, and offline SAM screening |
| Review | `reviewer_challenger` | Code-only consistency (`check_consistency`), source-support verification, injection screening, pairwise challenge |
| Deploy | `private_deployment` (`amber.deployment`) | Four-layer egress guard, PEP 578 socket hook, hash-chained `egress.jsonl`, posture probes (`RT-01..RT-12`), smoke/proof/parity CLIs |

Core platform modules live in `src/amber/core/` (`contract`, `domain`, `ingest`, `evidence`, `verifier`, `store`, `agent`, `tools`, `llm`, `coordinator`, `events`, `fetch`, `wiring`). UI resides in `ui/` (Next.js App Router + Vitest + Playwright).

---

## Quickstart (Fresh Clone to Demo)

### Prerequisites
- Python `>=3.12` and [`uv`](https://docs.astral.sh/uv/)
- Node.js `>=20` (for UI build/checks and `make schemas`)
- **Cloud / Hybrid mode:** BYOK keys exported in your environment (`AMBER_PRIMARY_API_KEY`, `AMBER_REVIEWER_API_KEY`, and optional `SAM_API_KEY`). Private mode uses **zero** cloud API keys.
- **Private mode (reference box):** Docker Compose v2 on Linux or WSL2 with NVIDIA Container Toolkit (for host `DOCKER-USER` proof, see [Private Mode & Empty Endpoint Allowlist](#private-mode--empty-endpoint-allowlist)). Copy `deploy/.env.example` to `deploy/.env` for Docker private compose runs.

### Setup & Verification

```bash
# 1. Install Python environment and deterministically generate the SYN-DC1-GEN hero package
make setup

# 2. Apply SQLite WAL migrations (defaults to data/amber.db; override with AMBER_DB_URL)
make db-upgrade

# 3. Run static, import-boundary, schema-guard, and structural gates
make gates

# 4. Run tests
make test
```

### Run the Offline Demo & Operator Console

```bash
# Offline Coordinator comparison (Small vs. Large plan on the toy multi-specialist chain)
make demo
```

**Observed `make demo` output (`tests/integration/coordinator/demo.py`):**
- **Small plan:** `1` specialist run, `3` tool calls, `0` LLM calls, `$0` token cost, `0` operator decisions.
- **Large plan:** `3` specialist runs, `9` tool calls, `0` LLM calls, `$0` token cost, `3` operator handoff decisions.

To start the local HTTP API (`http://127.0.0.1:8765`) and Operator Console (`http://127.0.0.1:3000`):

```bash
# Terminal 1: local API demo server (API key: demo-key)
make ui-api

# Terminal 2: build and serve the console (proxying /api/v1/* to loopback only)
make ui
```

Run frontend checks and Playwright end-to-end console verification:

```bash
make ui-check
make ui-e2e
```

---

## Models Used, Cost & Latency

Model assignments are configured per profile in `config/models.yaml`, `config/profiles/cloud.yaml`, `config/profiles/hybrid.yaml`, and `config/profiles/private.yaml`:

| Profile | Role Alias | Configured Model (`config/models.yaml`) | Status |
|---|---|---|---|
| `cloud` / `hybrid` | `small` | `gemini-3.1-flash-lite-preview` (`byok:google`, Gemini API free tier OpenAI-compat, `32k` ctx) | Live demo default (`decision_ref: pending-nilesh-a5`, free tier / no `costs` rows, synthetic data only) |
| `cloud` / `hybrid` | `mid`, `strong`, `vlm` | `gemini-3.1-flash-lite` (`byok:google`, Gemini API free tier OpenAI-compat, `128k` ctx) | Live demo default (`decision_ref: pending-nilesh-a5`, free tier / no `costs` rows, synthetic data only) |
| `cloud` / `hybrid` | `reviewer` | `gemma-4-26b-a4b-it` (`byok:google`, `family: gemma`, `128k` ctx, `AMBER_REVIEWER_API_KEY`) | **Demo default** (same provider, different family from `strong`; free tier, synthetic data only; verified via direct probe, not triggered end-to-end in `BL`; replace with a paid private key later) |
| `private` | `small`, `mid`, `strong`, `reviewer` | `TBD-local-*` (`llamacpp` at `http://llm:8080/v1`, `16384` ctx) | **Unsigned placeholder** (`weights_sha256: sha256:000...`, pending `SP10` GPU smoke pick) |
| `private` | `checker` | `TBD-checker` (`minicheck` at `http://checker:8081`) | MiniCheck-Flan-T5-Large weights manifest pinned in `deploy/weights/checker_weights.json`; container build/smoke pending `SP10` |

### Measured Cost & Latency Disclosure
- **Offline Coordinator Demo (`make demo`) & Hero Chain E2E (`tests/e2e/test_hero_syn_dc1_gen.py`):** `$0.00` token cost (`0` LLM calls; deterministic orchestration & contract verification).
- **Live Cloud Hero Runs (Gemini Free Tier, Synthetic `SYN-DC1-GEN`):** Measured in [docs/measurements/live-gemini-2026-12-06.md](docs/measurements/live-gemini-2026-12-06.md) via `tests/e2e/live_run.py` (`gemini-3.1-flash-lite`, `AMBER_LIVE_LLM_RETRIES=4`, `$0.00` free tier, synthetic data only): `10`–`73` LLM calls and `18.5 s`–`218.4 s` wall time across the 5 hero requests (`SR-PA-dev-2026` completed `needs_human` with `11` findings; `lt_f1-2026` completed `needs_human` with `0` findings / `1` open item; `BL-GENSET-dev-2026` reached `partial` with `10` findings and `BUDGET_EXHAUSTED`; `SC-HEROCO-dev-2026` and `pq_saf-2026` hit `BUDGET_EXHAUSTED` on `cite`/tool retries; `gemma-4-26b-a4b-it` verified by direct probe only). Gold accuracy (`make eval SPLIT=dev`), cloud-vs-private parity, and paid `costs` remain **unmeasured**.
- **Private LLM & Sealed Evaluation (`SP10` / `SP11`):** **Unmeasured** in repository state because `SP10` GPU GGUF smoke weights and `SP11` sealed runs have not yet executed. Once `SP10` and `SP11` execute, run:
  - `make private-smoke` (applies pre-registered `eval/smoke/protocol.yaml` thresholds: `max_dangerous_errors: 0`, `min_json_valid_after_repair: 29`, `min_max_stable_ctx: 16384`, `max_latency_p95_ms: 90000`, `allowed_licences: [Apache-2.0, MIT]`)
  - `make eval SPLIT=dev` (dev benchmarks + latency/cost capture)
  - `make private-parity BASELINE=<id> CANDIDATE=<id> CASE_SET_HASH=<sha256>` (compares cloud vs. private with bootstrap CIs & `PD-20` disclosure)

---

## Hero Package (`SYN-DC1-GEN`) & Data Provenance

`SYN-DC1-GEN` is marked **`status: partial`** in `fixtures/hero/hero_manifest.json` (with an explicit `gaps` list): it composes 5 independent per-family dev fixtures (quantity `1` per request with standalone per-family `package_id`s; `lt_f1-2026` uses `ups_static` / `263353`) targeting UFGS **`26 32 15`** and **`01 33 00`**.

- **Regeneration command:**
  ```bash
  make gen-hero
  # or directly:
  uv run --frozen python -m amber.generator.hero --out fixtures/hero --seed 2026
  ```
- **Composition (`src/amber/generator/hero/syn_dc1_gen.py`):**
  1. `bid_leveling.genset_dealer_quote` (`BL-GENSET-dev-2026`)
  2. `compliance.hero_compliance` (`SC-HEROCO-dev-2026`)
  3. `lead_time.f1_clean_quote` (`lt_f1-2026`)
  4. `schedule_risk.procurement_assess` (`SR-PA-dev-2026`)
  5. `prequal.safety` (`pq_saf-2026`)
- **Provenance & Determinism:** `make setup` regenerates `fixtures/hero/` cleanly. Every generated artifact carries `(synthetic: true, generator_version: "1.0.0", seed: 2026)` in `fixtures/hero/hero_manifest.json` along with per-file SHA-256 digests, and repeated runs produce byte-identical outputs (`tests/e2e/test_hero_syn_dc1_gen.py`).
- **Held-Out Sealed Split Protection:** `make eval` refuses `SPLIT=sealed`. Sealed evaluation runs strictly once via `make eval-sealed PREREG_HASH=<sha256>` after `SP11` sign-offs freeze `config/eval/prereg.yaml`.

---

## Private Mode & Empty Endpoint Allowlist

Private deployment (`config/profiles/private.yaml`, `config/egress_manifests/private_deployment.yaml`) enforces zero outbound network access across four independent layers (`LLMGateway`/`FetchGateway` -> `GuardedTransport` -> PEP 578 `sys.addaudithook` socket guard -> Linux host `DOCKER-USER` DROP firewall rule):

- **Private-mode external endpoint allowlist (`config/profiles/private.yaml`):**
  ```yaml
  web_mode: OFFLINE_SNAPSHOT_ONLY
  allowlist: []
  telemetry:
    otel_endpoint: null
    sinks: []
  ```
- **Private deployment specialist egress manifest (`config/egress_manifests/private_deployment.yaml`):**
  ```yaml
  specialist_id: private_deployment
  entries: []
  ```

Operators manage the containerized stack on a connected-then-disconnected Linux/WSL2 host using:

```bash
make private-smoke DRY_RUN=1          # verify protocol/shortlist readiness without starting containers
make private-build CANDIDATE=<id>     # connected host: pin & hash weights + build images
make private-egress-rule ACTION=install
make private-up
make private-check
make private-proof DURATION=<seconds> # capture + audit cross-check (Linux/WSL2 only)
make private-down
```

---

## Hardware Disclosure, Parity Gaps & Known Failure Modes

### Reference Private-Deployment Hardware
Recorded on the project's GPU reference box:
- **Host:** Windows 11 laptop (`15.2 GiB` host RAM, `AMD Ryzen 7 7445HS`), WSL2 `Ubuntu` (`7.4 GiB` RAM), Docker CLI `29.10.1`
- **GPU:** `NVIDIA GeForce RTX 4050 Laptop GPU` (`6141 MiB` VRAM, CUDA UMD `13.3`)

### Known Gaps & Platform Constraints
1. **6 GB VRAM vs. 8–12 GB Shortlist:** `config/deployment/smoke_candidates.yaml` now lists a 6 GB tier candidate, `C0-6gb` (`unsloth/Qwen3.5-4B-GGUF`, Q4_K_M, `2.74 GB`, Apache-2.0), so on the reference box (`6141 MiB`) `select_candidates_for_vram` returns `C0-6gb`, `C1-8gb` and `C3a-8gb`. The 8 GB candidates (`5.2` to `5.68 GB` of weights) are unlikely to leave room for a `16384` context at `6141 MiB`; the smoke run measures that. All revisions and sha256 values stay `basis: no_public_default` placeholders until `SP10` pins them, and a 4B-class model may score below the 8 GB tier.
2. **WSL2/Linux vs. Native Windows & macOS Dev Mode:** Hash-chained `egress.jsonl` locking (`fcntl.flock`) and `DOCKER-USER` network-off proof require a POSIX host (WSL2/Linux). On native Windows, file-lock/LF-hash tests fail closed; on macOS (`Darwin`), `make private-up` runs in unproofed `DEV MODE (macOS)` and `private-proof` / `private-smoke` / `private-parity` refuse to write decision reports.
3. **Cloud vs. Private Parity Gaps (Pending `SP10`/`SP11`):** Until `SP10` pins local model weights and both cloud BYOK and private evals run, `private-parity` has not measured cloud-vs-local delta (`DRY_RUN=1` validates synthetic parity fixtures only). If private mode fails smoke criteria, DOC3 specifies falling back to `t1_extraction_only`.

### Safe Failure Modes (Fail-Closed Design)
- **Unsigned Config Placeholders:** Gateway calls fail closed with `MODEL_UNAVAILABLE`; smoke runner refuses unsigned revisions/protocol locks (`ProtocolLockError`).
- **Missing Call Context / Unauthorized Destination:** Blocked immediately by `GuardedTransport` (`PD-1 NO_CALL_CONTEXT`, `PD-2 NOT_IN_MANIFEST` / `NOT_ON_ALLOWLIST`) and recorded in `security_event`.
- **Unverified Citations or Numeric Drift:** Rejected by `Verifier` (V1–V5); unverifiable items become `abstained`, `needs_human`, or structured `OpenItem` records rather than guessed values or prohibited approval terms.
- **Recursive Follow-Ups Beyond Depth 1:** Blocked by `Coordinator` with a structured `OpenItem` instead of launching nested child chains.
