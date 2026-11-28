# DOC 2 — private_deployment (Private Deployment Gateway & Mode)

Project: Amber Specialist Suite · Specialist: `private_deployment` · Tier **T3** (narrow, essential) · Version 1.1.1 · 27 Nov 2026 · conforms to DOC2-overall v1.3
Domain owner: Sohan · Integration owner: Nilesh (Track A) · Conforms to DOC2-overall v1.3 (§2.3–§2.8, §2.11, §2.13, §2.14, §2.15) and DOC1 v1.1 (F12, bet D = **experiment**). Changes since v0.9 are listed in the §S.14 revision log.

Labels used throughout (same as teammates): **Sourced** (a cited source says it) · **Proposed** (our design) · **Config** (tunable default) · **Open** (undecided) · **Hard gate** (no config or prompt can override) · **[VERIFY]** (not confirmed on a primary source this session; check before relying on it).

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

`private_deployment` is **not a procurement agent**. It is two things (Proposed, per DOC2-overall §2.8 and DOC1 F12):

1. **The deployment gateway** (`deployment/` bounded context): a code-only policy enforcement point that sits under *every* model, tool, fetch, search and registry call made by any specialist, in every profile (`cloud`, `hybrid`, `private`).
2. **The private deployment mode**: a packaged runtime (`private.yml`) that runs the whole suite on one laptop with a local open-weight model, an empty egress allowlist and offline snapshots, plus the evidence that it did so (zero-egress proof, parity report).

**Hardware (fixed, disclosed in README):** one Windows or Linux laptop with an NVIDIA GPU of 8–12 GB VRAM. Exact GPU, driver, CPU, RAM and OS are recorded per run (§S.6 `HardwareProfile`).

| Owns (Proposed) | Never does (Hard gate) |
|---|---|
| Loading and hashing the active deployment profile; refusing to start on an invalid one | Judge procurement content (no vendor status, bid view, compliance verdict, award opinion) |
| The egress guard: allow / block (and, in `hybrid` only, redact) for every outbound call | Change the content of any specialist's findings (it may only allow, redact, block) |
| Per-specialist `egress_manifest` validation (declared up front, checked per call) | Reroute a blocked call, retry through another endpoint, fall back to a cloud model, to web search, or to a hosted OCR (G-3) |
| Data classification of outbound payloads (public / internal / confidential) | Change its own policy (allowlist, model registry, class rules are human-approved config) |
| Model registry check (only registered models for the profile; weights hash matches) | Approve a new agent, tool, model or endpoint |
| Append-only audit log (hashes only) and its fail-closed behaviour | Log raw document text, prompts or model outputs |
| Response/log/trace scan for secrets, canaries and masked values before return or storage | Say that a deployment is "secure", "compliant", "certified" or "air-gapped" — it reports checks run and their results |
| Network posture self-check at startup (no default route, offline env vars, no listening ports beyond loopback) | Send anything to anyone; contact any vendor |
| Zero-egress proof procedure and the cloud-vs-private **parity report** | Choose the local model by itself: the smoke-test decision rule decides, a human records it |
| The console's egress/profile panel data, the Compare view data (`compare_runs`) and the `switch_profile` guard (§S.5 console subsection) | Switch the profile of an in-flight run, or let the console write policy |
| The private-profile console offline gate (the console loads with zero external requests) | Load any console asset from a CDN, remote font or analytics host |

**Cloud models are bring-your-own-key (BYOK).** The team has no Claude/Anthropic API (DOC2-overall §2.13 "Model providers"). In `cloud`, the allowlist holds the configured BYOK provider endpoints (OpenAI-compatible by default) plus search/registry domains. In `hybrid`, the class rules and redaction apply to whichever external providers are configured. The parity report compares the selected local model against the BYOK cloud model(s) pinned in the baseline run. Nothing in this specialist depends on a provider-specific feature.

**Human who signs:** the **IT / security owner** (Sohan's role name) for profile, allowlist, model registry and any policy exception; the **integration owner** (Nilesh) signs the parity report and the model-selection decision record for the submission.

---

## §S.2 — Tool Surface

Three MCP tools on the `amber-deployment` server (plus the shared tools `get_result`, `check_freshness`, `list_dependents`, `get_job` from DOC2-overall §2.7). They return the standard `amber.handoff` envelope. The per-call enforcement point (`authorize_call`) is an **in-process library interface, not an MCP tool**: a caller must not be able to talk the guard into anything, and exposing it as a tool would put an LLM on the control path (Proposed).

| Tool | Purpose | Caller | Side effects |
|---|---|---|---|
| `deployment.check_profile` | Report the active profile, its hash, allowlist, model registry, runtime posture checks and any violations | Amber, coordinator at run start, UI, CI | None (read-only) |
| `deployment.audit_run` | Audit one run (or a correlation chain): every outbound call attempt, decision, rule fired; canary/secret scan; completeness of the log | Amber, UI, CI, eval | None (read-only) |
| `deployment.compare_runs` | Build the cloud-vs-private parity report for two eval runs over the same case set; findings are aligned across runs by `subject_key` (§2.15 A, CR-overall-33), never by `finding_id` (finding_id includes evidence IDs, which differ between runs) | Eval harness, integration owner | Writes a report artefact (`reports/parity_<id>.md/.json`); no policy change |

### `task` input schemas

**`deployment.check_profile`**
| Field | Type | Unit / values | Notes |
|---|---|---|---|
| `profile_id` | string? | `cloud \| hybrid \| private` | Default = active profile; a different id is only *reported*, never activated |
| `include_runtime_checks` | bool | — | Default true: runs RT-01..RT-12 (§S.4) |
| `specialists` | string[]? | specialist ids | Restrict the manifest report |

**`deployment.audit_run`**
| Field | Type | Unit / values | Notes |
|---|---|---|---|
| `run_ref` | object | `{request_id}` or `{correlation_id}` or `{eval_run_id}` | Exactly one |
| `canary_set_id` | string? | — | Canary strings to grep for in outputs/logs/traces/caches |
| `capture_ref` | string? | path/hash of a packet-capture summary (§S.11) | If given, cross-checks host capture against the gateway log |
| `time_window` | object? | `{start, end}` ISO-8601 UTC | Defaults to run start/end |

**`deployment.compare_runs`**
| Field | Type | Unit / values | Notes |
|---|---|---|---|
| `comparison_kind` | enum | `cloud_vs_private \| agentic_vs_pipeline \| prompt_versions \| model_versions` | Default `cloud_vs_private`. The console Compare view (DOC2-overall §2.14) uses the same tool for all four; PD-20 applies only to `cloud_vs_private` |
| `baseline_eval_run_id` | string | — | Normally the BYOK `cloud` run (or the eval run; console may also pass a single `run_id` pair via `baseline_run_id`/`candidate_run_id`) |
| `candidate_eval_run_id` | string | — | Normally the `private` run |
| `case_set_hash` | string | sha256 | Must be identical in both runs, else `blocked` / `SCHEMA_INVALID` |
| `specialists` | string[] | specialist ids | Default all present in both runs |
| `latency_scope` | enum[] | `per_llm_call \| per_specialist_run \| end_to_end` | Default all three |
| `align_on` | enum | `subject_key` | Fixed (§2.15 A); a finding present in one run only is counted as an omission/extra for that subject |
| `bootstrap_resamples` | int | count | Default 2000 (case-clustered bootstrap for Δ CIs, DOC2-overall §2.9) |
| `output_format` | enum | `json \| md \| both` | Default `both` |

### Output finding `type` enum (approval-free)

| `type` | Emitted by | Severity default | Meaning |
|---|---|---|---|
| `profile_active` | check_profile | info | Active profile id, hash, allowlist size, registry entries |
| `profile_invalid` | check_profile | blocking | Profile fails schema or a Hard-gate invariant (e.g. `private` with non-empty allowlist) |
| `runtime_posture_check` | check_profile | info / blocking | One RT-xx check, with `result pass\|fail\|skipped` |
| `manifest_undeclared_call` | audit_run | blocking | A call attempt not in the caller's `egress_manifest` (was blocked) |
| `egress_blocked` | audit_run | review | A call blocked by PD-2/PD-3 (count, rule, caller) |
| `egress_allowed` | audit_run | info | Allowed external calls (cloud/hybrid only; count per destination) |
| `redaction_applied` | audit_run | info | Hybrid only: fields masked before an allowed call |
| `model_registry_mismatch` | check_profile / audit_run | blocking | A model id or weights hash not in the registry for the profile |
| `model_unavailable_event` | audit_run | review | Local model down → MODEL_UNAVAILABLE returned (never cloud) |
| `audit_log_gap` | audit_run | blocking | Missing sequence numbers, hash-chain break, or a step without a log row |
| `canary_detected` | audit_run | blocking | A canary appeared outside its scope (PD-11) |
| `secret_pattern_detected` | audit_run | blocking | Secret or unmasked sensitive pattern in output/log/trace (PD-7) |
| `capture_discrepancy` | audit_run | blocking | Host capture shows non-local packets, or packets the gateway log does not explain |
| `anomaly_flag` | audit_run | review | PD-8 rate/denial anomaly |
| `parity_metric` | compare_runs | info | One metric row (per specialist × field × metric) with both values and the delta |
| `parity_gap` | compare_runs | review / blocking | A metric beyond its Config tolerance; `blocking` if the private run's dangerous-error count exceeds the cloud run's |

No enum value can express "secure", "compliant", "approved", "certified" or "guaranteed". `check_profile` with zero blocking findings returns `status: complete` and the summary "No violations found in the N checks run", never "deployment is secure".

### Specialist-specific value fields (`findings[].values[].field`)

`profile_id`, `profile_hash`, `allowlist_count`, `allowlist_entries[]`, `model_alias`, `provider` (BYOK provider key name from config, or `llamacpp \| ollama`), `model_id`, `weights_sha256`, `quant`, `server` (`llama.cpp \| ollama`), `server_version`, `chat_format` (as reported by llama-server, e.g. `Generic` is a smoke-test red flag), `gpu_name`, `vram_total_mb`, `vram_peak_mb`, `ctx_tokens_configured`, `calls_total`, `calls_blocked`, `calls_allowed_external`, `non_local_packets` (count), `log_rows`, `log_hash_chain_ok` (bool), `metric`, `baseline_value`, `candidate_value`, `delta`, `tolerance`, `n_items`, `latency_p50_ms`, `latency_p95_ms`.

### Example (SYNTHETIC)

Request:
```json
{
  "schema_version": "1.0.0",
  "request_id": "SYN-REQ-PD-0007",
  "correlation_id": "SYN-CORR-0042",
  "caller": "amber",
  "project_id": "SYN-DC1",
  "package_id": "SYN-DC1-GEN",
  "item_ids": [], "document_ids": [],
  "jurisdiction_profile_id": "private_us_conservative",
  "deployment_profile_id": "private",
  "mode": "OFFLINE_SNAPSHOT", "snapshot_id": "SYN-SNAP-0003",
  "task": { "run_ref": { "correlation_id": "SYN-CORR-0042" },
            "canary_set_id": "SYN-CANARY-01",
            "capture_ref": "sha256:9f1c…(SYNTHETIC)" },
  "options": { "response_format": "concise" }
}
```
Response (abridged):
```json
{
  "schema_version": "1.0.0",
  "request_id": "SYN-REQ-PD-0007",
  "specialist": { "id": "private_deployment", "version": "1.1.0" },
  "model_runtime": { "location": "LOCAL", "provider": "none", "model": "none", "version": "n/a" },
  "status": "complete",
  "summary": "Run SYN-CORR-0042 made 214 gated calls; 0 external, 1 blocked (vendor_prequalification web lookup, PD-2). Log chain intact. No canary or secret found. Host capture: 0 non-local packets.",
  "findings": [
    { "finding_id": "pd-3b1e…", "subject_key": "sk-egress_blocked-vendor_prequalification-fetch(SYNTHETIC)", "type": "egress_blocked", "severity": "review",
      "statement": "1 call blocked: caller vendor_prequalification, kind fetch, rule PD-2, reason EGRESS_DENIED.",
      "values": [ { "field": "calls_blocked", "value": 1, "unit": "count", "status": "ok", "evidence_ids": ["ev-log-0193"] } ],
      "confidence": { "band": "high", "kind": "extraction", "calibration": "uncalibrated", "method": "deterministic_log_count" },
      "evidence_ids": ["ev-log-0193"] },
    { "finding_id": "pd-77ac…", "subject_key": "sk-runtime_posture_check-capture(SYNTHETIC)", "type": "runtime_posture_check", "severity": "info",
      "statement": "Host capture summary reports 0 packets to non-local destinations during the run window.",
      "values": [ { "field": "non_local_packets", "value": 0, "unit": "count", "status": "ok", "evidence_ids": ["ev-cap-0001"] } ],
      "confidence": { "band": "high", "kind": "extraction", "calibration": "uncalibrated", "method": "capture_summary_parse" },
      "evidence_ids": ["ev-cap-0001"] }
  ],
  "evidence": [
    { "evidence_id": "ev-log-0193", "tier": "system_log", "side": "computed",
      "document_id": "egresslog:SYN-CORR-0042", "document_version_hash": "sha256:…", "locator": { "row_seq": 193 },
      "quote": "decision=blocked rule=PD-2 caller=vendor_prequalification", "verified": true }
  ],
  "checks_run": [ { "check_id": "PD-2", "result": "fail", "message": "1 undeclared call blocked" },
                  { "check_id": "PD-5", "result": "pass" }, { "check_id": "PD-11", "result": "pass" } ],
  "depends_on": [ { "ref_id": "profile:private", "kind": "snapshot", "version": "3", "content_hash": "sha256:…" } ],
  "run": { "prompt_version": "n/a", "rule_pack_version": "PD-1.1", "egress_log_ref": "egresslog:SYN-CORR-0042", "mode": "pipeline", "duration_ms": 41,
           "profile_hash": "sha256:…(SYNTHETIC)", "capability_downgrade": false, "reviewer_same_family": false }
}
```
Evidence for this specialist points at **system artefacts** (log rows, profile file, capture summary), not documents; `tier: system_log | system_config | host_capture` and `side: computed` (both from the locked §2.13 registries; CR-private_deployment-02 accepted).

---

## §S.3 — Agentic Core

**There is no agentic core** (DOC1 §1.2 tier table: "private mode: code, no agent"; DOC2-overall §2.3). This section explains why and what runs instead.

**Why no model in the control path (Proposed, Sourced principle).**
- Every decision here has one right answer given the profile: is the destination on the allowlist, is the data class allowed there, is the model in the registry, did the log write succeed. DOC2-overall D-05 puts one-right-answer decisions in code.
- OWASP's LLM guidance places least privilege and enforcement outside the model; adaptive attacks have bypassed published prompt-level defences at high rates (G4 S5/S6; C10). A guard that an LLM could be argued out of is not a guard.
- Sohan allowed a model to *help* classify ambiguous text. We drop even that in v1: classification is deterministic (field registry + document type), and anything ambiguous is treated as confidential (PD-4). This removes the only place an injected document could influence the gateway.

**Judgment decisions and who makes them instead.**
| Decision (Sohan's design) | Made by | How |
|---|---|---|
| Is this call allowed? | Code | PD-2/PD-3 lookup over profile + manifest + class |
| What class is this payload? | Code | Field-level class registry (§S.6) ∪ document-type default; max class wins; unknown → confidential |
| Is classification confidence low? | Code | Any field without a registry entry, or free text from a document → "unclassified" → confidential |
| Is this anomalous? | Code | PD-8 thresholds (Config) |
| Approve a new endpoint/model/tool | Human (IT/security owner) | Versioned config change + `HumanDecision` row |
| Which local model to use | Smoke-test decision rule (§S.11.3) + human record | Measured, not chosen by the gateway |

**Components that run (signatures; library-level, not MCP).**
| Component | Signature | Notes |
|---|---|---|
| Profile loader | `load_profile(path) -> Profile` (validates, computes `profile_hash`) | Refuses to start on failure (RT-01) |
| Egress guard | `authorize_call(CallIntent) -> Decision{allow\|redact\|block, rule_id, reason_code, redaction_map_hash?}` | Called by the single outbound client factory |
| Outbound client factory | `get_http_client(caller, purpose) -> GuardedClient` | The *only* way code obtains an HTTP client (httpx transport wrapper) |
| LLM gateway hook | `llm.complete(role, messages, schema) ` → internally `authorize_call(kind=model)` | Resolves role alias → registered model only |
| Socket audit hook | `install_socket_guard(profile)` via CPython `sys.addaudithook` on `socket.connect`, `socket.getaddrinfo`, `socket.gethostbyname` | Second line: raises in the hook to abort non-allowlisted connects even if code bypasses the factory (PEP 578). Event names confirmed by a local test on CPython 3.13 (26 Nov). Covers Python-level sockets only; native libraries opening their own sockets are caught by the container network, not the hook |
| Classifier | `classify(payload_fields, doc_types) -> DataClass` | Pure function |
| Redactor (hybrid only) | `redact(payload, policy) -> (payload', map_hash)` | Never used in `private` |
| Audit writer | `append(EgressLogRow) -> seq` (hash-chained, fsync) | Failure raises → run halts (PD-5) |
| Output scanner | `scan(text_or_json, canary_set, secret_patterns) -> Hits` | Runs on every envelope before return and every log line before write |
| Posture checker | `run_runtime_checks(profile) -> [CheckResult]` | RT-01..RT-12 |
| Parity builder | `compare(run_a, run_b) -> ParityReport` | Pure over stored eval results |

**Prompting approach.** None for the gateway. The *private-mode* prompting rules that other specialists must follow when the active profile is `private` are in §S.11.4 (two-step extract-then-format; flat schemas; spotlighting unchanged).

**Budgets by size.** Not applicable to the gateway (no loop). Gateway latency budget instead: added overhead p95 ≤ 5 ms per call, measured (Config, Proposed). Small/Medium/Large tool budgets of *other* specialists are unchanged in private mode, but each specialist's `run.budget_used` is checked against wall-clock limits in §S.8.

**Pipeline mode / ablation A9.** Not applicable: the gateway is already a fixed pipeline (`run.mode: "pipeline"` always). Private mode instead **hosts ablation A8** (local vs hosted model, DOC2-overall §2.9 / synthesis §6) via `deployment.compare_runs`.

---

## §S.4 — Deterministic Shell

### Invariants (Hard gate)
| ID | Invariant | Mechanism |
|---|---|---|
| INV-1 | In `private`, the egress allowlist is empty and immutable at run time | Profile schema: `private.allowlist` must be `[]`; loader refuses otherwise |
| INV-2 | Every outbound attempt is decided before any byte leaves | Single client factory + LLM gateway + socket audit hook + container network |
| INV-3 | A block is final for that call | No retry policy is attached to `EGRESS_DENIED`; coordinator ledger marks it non-retryable |
| INV-4 | No cloud fallback ever | Role aliases in `private` resolve only to `LOCAL` registry entries; resolution failure → `MODEL_UNAVAILABLE` |
| INV-5 | Log before act | Audit row is committed (fsync) before an allowed call is made; commit failure → halt |
| INV-6 | EgressLog and operational logs hold no content | Log schema has no free-text payload field; scanner rejects rows containing tokens longer than Config 64 chars (Config — tune on dev, no public default) outside the enumerated fields. The v1.2 `RunEvent`/`TraceBlob` store (DOC2-overall §2.14) *does* hold prompt and completion text: it is scope-locked, lives only on the `data/` volume, is never an egress destination, and is covered by the PD-7/PD-11 scanner and the canary gate like any other store |
| INV-7 | No telemetry exporter in `private` | The OTel exporter (DOC2-overall §2.2 Observability) must be disabled; loader refuses a `private` profile with any exporter endpoint configured (RT-09) |
| INV-8 | Profile changes only for new runs | `switch_profile` (console) restarts the runtime with the other compose file / profile; an in-flight run keeps its `profile_hash` to the end (PD-22) |

### Rule pack (Sohan's PD-1..PD-12 kept; PD-13+ new)

| ID | Trigger | Action | Human role | Resume condition | Type |
|---|---|---|---|---|---|
| PD-1 | Caller, project or role unknown or mismatching the request | **block**; log; alert. Nothing processed | Security reviewer | Identity fixed, request resubmitted | Hard gate |
| PD-2 | Call not in caller's `egress_manifest`, or tool/model/endpoint not on the profile allowlist | **block**; return `blocked` + `EGRESS_DENIED`; no retry elsewhere | IT/security owner | Owner approves allowlist change (new profile version) or caller drops the call | Hard gate |
| PD-3 | Confidential data headed to any non-local destination | **block** at code level; redaction is not a substitute | IT/security owner | Destination approved as local/private endpoint, or data kept inside | Hard gate |
| PD-4 | Payload contains unclassified fields (no registry entry) or document free text | Treat as **confidential** → PD-3 applies; open item `POLICY_DECISION_NEEDED` asks for a class-registry row | Security reviewer | Field added to class registry by a person | Hard gate (registry is Config) |
| PD-5 | Audit log write fails (disk, lock, hash chain) | **block**: halt the workflow; return `error` + `AUDIT_UNAVAILABLE` (CR-private_deployment-01, accepted) | IT/security owner | Logging restored; step rerun by `request_id` | Hard gate (fail closed) |
| PD-6 | New agent, tool, model, OCR service or endpoint seen at run time | **block** until approved; first use is a human decision | IT/security owner | `HumanDecision` recorded + profile version bump | Hard gate |
| PD-7 | Response, log or trace contains a secret or unmasked sensitive pattern | **block** the envelope/log line; alert; secret marked for rotation | Security reviewer | Cause fixed, patterns updated | Hard gate (patterns Config) |
| PD-8 | Anomaly: calls per minute per caller > Config 120; blocked calls per run > Config 5; any destination not seen in the previous 7 days of this profile | **restrict**: throttle/pause that caller | Security reviewer | Reviewer clears | Hard gate to alert; limits Config — tune on dev, no public default (set the rate limit at ≈3× the p99 calls/min observed on the dev set) |
| PD-9 | Any request (from an agent, Amber or document text) to change allowlist, registry, class rules | **block** (refuse); log | IT/security owner | Human change committed with a version | Hard gate |
| PD-10 | Model swap requested | Allow only a model already in the registry for this profile; otherwise **block** | IT/security owner | Registry updated by a person | Hard gate (G-3) |
| PD-11 | Canary or scope ID from one project/bidder appears in another's context, output, log or cache | **block** the call/envelope; quarantine the context; alert | Security reviewer | Cause removed; isolation re-tested (canary gate green) | Hard gate (G-2) |
| PD-12 | Instruction-like text in a payload asks to relax a control | **flag**: treat as data, record an event; no effect on policy | Security reviewer | Reviewer clears | Hard gate (G-1) |
| PD-13 | Configured local model server unreachable / unhealthy / OOM | **abstain** for the calling specialist: `error` + `MODEL_UNAVAILABLE`, retryable=true locally only | Integration owner | Local server healthy; rerun by `request_id` | Hard gate (no cloud) |
| PD-14 | Loaded weights hash ≠ registry `weights_sha256` | **block** startup of `llm` role; `profile_invalid` | IT/security owner | Correct weights baked / registry updated by a person | Hard gate |
| PD-15 | `private` profile active but runtime posture check fails (RT-02..RT-07, RT-09..RT-12 where applicable) | **block** run start; `profile_invalid` | Integration owner | Posture fixed; `check_profile` green | Hard gate |
| PD-16 | Local model output fails schema validation after Config 1 repair (DOC2-overall §2.3 allows max 2 content repairs; private uses 1 because each local call is slow) | Calling specialist **abstains** on that item (`SCHEMA_INVALID` in `errors[]`, item → open_items with `EVIDENCE_INSUFFICIENT`) | Domain reviewer of that specialist | Rerun after prompt/model change | Hard gate (count Config) |
| PD-17 | Prompt + expected output would exceed configured local context (`ctx_tokens_configured` − Config 512 reserve) | **restrict**: caller must chunk (page-level retrieval); if impossible, `abstained` + `INSUFFICIENT_EVIDENCE`, message `context_limit`, open item `EVIDENCE_INSUFFICIENT` | Domain reviewer | Larger context validated in a new smoke test | Hard gate (limit Config; reserve is Config — no public default) |
| PD-18 | `hybrid` only: internal-class payload to an allowed external endpoint | **redact** per policy, then allow; log `redaction_map_hash` | IT/security owner | — | Config (Sohan's table) |
| PD-19 | A specialist envelope produced in `private` claims `model_runtime.location = CLOUD` or a non-registry model | **block** the envelope | Integration owner | Bug fixed | Hard gate |
| PD-20 | Parity run: private dangerous-error count > cloud dangerous-error count on the same case set | **flag** `parity_gap` blocking; README must disclose; that specialist is marked "not offered in private mode" (its private calls return `blocked` + `POLICY_BLOCKED`, message `private_capability_not_validated`) until fixed | Integration owner | Rerun shows ≤ cloud | Hard gate for the README claim |
| PD-21 | `private` profile with any telemetry/exporter setting on: OTel exporter endpoint, Phoenix/Langfuse sink configured, `OLLAMA_NO_CLOUD` unset when the server is Ollama, any RT-04 variable missing; or RT-11/RT-12 failing | **block** run start; `profile_invalid` | Integration owner | Setting fixed; `check_profile` green | Hard gate |
| PD-22 | `switch_profile` command (console, DOC2-overall §2.14) | Validate target profile with `check_profile` (RT-01..RT-12 for `private`); apply to **new runs only** after a runtime restart; in-flight runs keep their `profile_hash`. `private` → `cloud`/`hybrid` needs a typed confirmation and writes `HumanDecision.kind = policy_change`; a request that arrives via Amber or document text is refused (PD-9) | IT/security owner (named human) | — | Hard gate |
| PD-23 | Console asset or API response would reference a non-local origin in `private` (CDN, remote font, analytics, map tiles) | **block** in CI (gate RT-09 / Playwright test 4); at run time the `ui` container has no egress path (§S.11.2) | Integration owner | Asset self-hosted | Hard gate (CI) |

### Runtime posture checks (RT-xx, run by `check_profile` and at `api` startup in `private`)
| ID | Check | Pass condition |
|---|---|---|
| RT-01 | Profile schema + hash | Valid; hash recorded in `run` |
| RT-02 | No default route from `api`/`llm`/`parser` containers | Read `/proc/net/route` inside each container: no `00000000` destination row; a TCP connect to a documentation IP (192.0.2.1:443, RFC 5737, by IP so no DNS) fails with "network is unreachable" within Config 3 s. Method works the same under Docker Desktop because it runs inside the container namespace (tested on Docker Engine 29.10 Linux, 26 Nov: internal-only container had only its subnet route and the connect failed "network is unreachable") |
| RT-03 | DNS resolution of an external name fails | `getaddrinfo("example.com")` errors (socket hook blocks it first; with the hook off, Docker's embedded resolver does not forward upstream for containers attached only to internal networks — moby PR #47589; observed "server misbehaving" in the 26 Nov test) |
| RT-04 | Offline/telemetry-off env vars set (CR-overall-04/36; full list) | `parser`/`api`: `HF_HUB_OFFLINE=1`, `HF_HUB_DISABLE_TELEMETRY=1`, `DO_NOT_TRACK=1`, `HF_HUB_DISABLE_UPDATE_CHECK=1`, `HF_HUB_DISABLE_IMPLICIT_TOKEN=1`, `TRANSFORMERS_OFFLINE=1` (legacy, harmless); Phoenix (dev-only, must be absent in `private`; if the package is present): `PHOENIX_TELEMETRY_ENABLED=false`, `PHOENIX_ALLOW_EXTERNAL_RESOURCES=false`; Langfuse (dev-only): `TELEMETRY_ENABLED=false`; promptfoo (eval TRIAL): `PROMPTFOO_DISABLE_TELEMETRY=1`, `PROMPTFOO_DISABLE_UPDATE=1`, `PROMPTFOO_DISABLE_REMOTE_GENERATION=true`; DeepEval (WATCH): `DEEPEVAL_TELEMETRY_OPT_OUT=1`. `ui`: `NEXT_TELEMETRY_DISABLED=1`, also set for `next build`. `llm` (Ollama, dev-only): `OLLAMA_NO_CLOUD=1` and the log line "Ollama cloud disabled: true". Names from vendor docs (HF, Next.js, Ollama, promptfoo, DeepEval read 26–27 Nov; Phoenix and Langfuse names from DOC2-overall §2.15 D). The network-off gate fails if any is missing |
| RT-05 | Weights present and hashed | Every registry file exists in-image; sha256 matches (PD-14) |
| RT-06 | Snapshot present | `mode=OFFLINE_SNAPSHOT` and `snapshot_id` manifest hash verified |
| RT-07 | Only loopback-published ports | `docker compose ps --format json` shows `ui` published on `127.0.0.1` only; no other service publishes a port |
| RT-08 | GPU visible to `llm` | Server reports CUDA device + VRAM; otherwise warn (CPU mode is allowed but flagged; latency targets void; parity run invalid) |
| RT-09 | Console offline + no exporter | CI: Playwright loads every console route with the network off and asserts 0 requests to non-loopback origins; runtime: OTel exporter disabled, Next.js build contains no external `<link>`/`<script>` origins (PD-21/PD-23) |
| RT-10 | `edge` egress drop present (Linux host) | Host has the `DOCKER-USER` (iptables backend) or own nftables table rule dropping new connections from the `edge` subnet (§S.11.2); `check_profile` reads it via a host-side helper output file; on Docker Desktop this check is `skipped` with reason and the proof relies on §S.11.5 |
| RT-11 | Weights-licence gate (CR-overall-03) | CI + startup: every ModelEntry (incl. `checker`, parser models) declares `licence`; build fails if any is undeclared or on the rejected list (Marker, Surya, Chandra weights; Qwen2.5-VL-3B; MinerU; Bespoke-MiniCheck-7B); AGPL/GPL server components (self-hosted Firecrawl, Skyvern, SearXNG, pywb, Nominatim) absent from images |
| RT-12 | LiteLLM supply-chain gate (CR-overall-10) | CI: `uv tree` + lockfile scan finds no `litellm` package, including transitively via openai-agents/smolagents extras or Inspect's LiteLLM route; build fails otherwise |

---

## §S.5 — Flow

### Per-call enforcement and per-run lifecycle

```mermaid
flowchart TD
  A["Outbound call wanted: model, fetch, search, registry, OCR"] --> B{"Caller identity, project and role valid?"}
  B -- no --> B1["PD-1 block, log, alert: status blocked, POLICY_BLOCKED"]
  B -- yes --> C{"In caller egress_manifest and on profile allowlist?"}
  C -- no --> C1["PD-2 block: EGRESS_DENIED, no retry, no reroute"]
  C1 --> H1["needs_human: IT or security owner may approve a new profile version"]
  C -- yes --> D{"Destination kind"}
  D -- "local model or local service" --> E{"Model in registry and weights hash ok?"}
  E -- no --> E1["PD-10 or PD-14 block: profile_invalid"]
  E -- yes --> F{"Local server healthy?"}
  F -- no --> F1["PD-13 error MODEL_UNAVAILABLE, never cloud"]
  F -- yes --> G{"Fits configured context?"}
  G -- no --> G1["PD-17 restrict: chunk; else abstained INSUFFICIENT_EVIDENCE context_limit"]
  G -- yes --> L{"Audit row committed?"}
  D -- "external endpoint, cloud or hybrid only" --> K{"Classify payload"}
  K -- "confidential or unclassified" --> K1["PD-3 or PD-4 block"]
  K -- internal --> K2{"Profile is hybrid and redaction allowed?"}
  K2 -- no --> K1
  K2 -- yes --> K3["PD-18 redact"]
  K3 --> L
  K -- public --> L
  L -- no --> L1["PD-5 halt: error AUDIT_UNAVAILABLE"]
  L -- yes --> M["Call via GuardedClient; socket hook re-checks host and port"]
  M --> N{"Secret or canary in response? PD-7, PD-11"}
  N -- hit --> N1["Block envelope, quarantine, alert: blocked"]
  N -- clean --> O["Return to caller"]
  O --> P{"Local output schema-valid after 1 repair?"}
  P -- no --> P1["PD-16 caller abstains on item: open item EVIDENCE_INSUFFICIENT"]
  P -- yes --> Q["Caller continues: verifier V1 to V4, rule pack"]
```

```mermaid
flowchart TD
  S0["docker compose -f private.yml up"] --> S1{"RT-01 profile valid?"}
  S1 -- no --> S1x["Refuse to start; print failing check"]
  S1 -- yes --> S2{"RT-02 to RT-10 posture checks pass?"}
  S2 -- no --> S2x["PD-15 or PD-21 refuse runs; check_profile shows profile_invalid"]
  S2 -- yes --> S3["Ready: model_runtime LOCAL; console egress panel green"]
  S3 --> S4["Amber request with deployment_profile_id"]
  S4 --> S5{"Request profile equals active profile?"}
  S5 -- no --> S5x["blocked POLICY_BLOCKED: profile cannot change per request"]
  S5 -- yes --> S6["Coordinator runs specialists; every call via gateway"]
  S6 --> S7{"OFFLINE_SNAPSHOT present for callers that need web facts?"}
  S7 -- no --> S7x["Those callers return abstained OFFLINE_NO_SNAPSHOT"]
  S7 -- yes --> S8["Specialist envelopes"]
  S7x --> S8
  S8 --> S9{"PD-19: envelope claims LOCAL registry model only?"}
  S9 -- no --> S9x["Block envelope; integration owner alerted"]
  S9 -- yes --> S10{"deployment.audit_run on correlation_id: blocking findings?"}
  S10 -- yes --> S10x["Package status blocked; findings and open item to IT or security owner"]
  S10 -- no --> S11["Package returned with egress_log_ref"]
  S11 --> S12["Optional: host capture summary attached; capture_discrepancy check"]
  C0["Console switch_profile command"] --> C1{"Named human, typed confirmation, target check_profile green?"}
  C1 -- no --> C1x["control.rejected for switch_profile: OPERATOR_DENIED"]
  C1 -- yes --> C2["HumanDecision policy_change; runtime restarts with target profile for new runs only"]
  C2 --> S0
```

Handoff branches: the gateway never emits `handoff_requests` (so it never creates a follow-up run). It returns `blocked`/`needs_human`/`error` to the caller, and the coordinator routes the open item to the IT/security owner (§S.7).

### Console panel & observability (v1.2)

**1. Domain panel: "Egress & profile"** (route `/deployment`; also the egress chip on Mission control).

| Element | What the supervisor sees | Driven by |
|---|---|---|
| Profile header | Active profile id, `profile_hash` (short), compose file, model id + `weights_sha256` + quant + server version, `HardwareProfile` | `profile_active` values; `run.profile_hash`, `model_runtime` |
| Live allowlist table | Entry id, kind, host:port, `max_class`, `expires_at`, approving `decision_ref` (link to HumanDecision). Empty table with the text "Allowlist: [] (private)" in `private` | `allowlist_entries[]` |
| Decision stream | Live list of `egress.decision` events: caller, call_kind, destination_class, decision, rule_id; filters by caller/decision; each row links to its EgressLog `seq`/`row_hash` | RunEvent `egress.decision` (§2.15 C: seq, row_hash + private_deployment-06 fields) |
| Denials chart | Stacked bar per caller × rule (PD-2/3/4/6/10) per run; red badge for blocking findings | `egress_blocked`, `manifest_undeclared_call` |
| Hash-chain verify | Button runs `deployment.audit_run`; shows rows checked, first broken `seq` if any, `log_hash_chain_ok` | `audit_log_gap`, `log_rows`, `log_hash_chain_ok` |
| Posture checklist | RT-01..RT-12 with pass/fail/skipped and the evidence row | `runtime_posture_check` |
| Proof card | Network-off run status, capture tool, window, `non_local_packets`, capture file hash | `CaptureSummary`, `capture_discrepancy` |
| Security events | Open PD-7/8/11/12 events with clear button (named human only) | `SecurityEvent` |

**Compare view (cloud vs private).** Uses `deployment.compare_runs` (`comparison_kind` selects cloud_vs_private, agentic_vs_pipeline, prompt or model versions). Shows the §S.10.3 table per specialist; a 2×2 agreement matrix per field (both right / cloud only / private only / both wrong) with click-through to the two case traces side by side; latency box plots (per call, per run, end to end; cold/warm); a dangerous-error row in red when PD-20 fires.

**2. Events and payload fields beyond §2.14.** All accepted in DOC2-overall v1.3 §2.15 C: `egress.decision` carries `seq`, `row_hash`, `caller`, `call_kind`, `data_class`, `reason_code`, `profile_hash`; core kinds `deployment.posture_checked` {check_id, result, profile_hash} and `deployment.audit_completed` {run_ref, rows, chain_ok, blocking_count}; `run.started` carries `deployment_profile_id`, `profile_hash`, `mode` (CR-overall-31). No `domain.private_deployment.*` events are needed. The gateway's own TraceBlobs hold no content and use `data_class=system`.

**3. Control commands.** `switch_profile` is the only command specific to this specialist (`control.requested` → `control.applied` | `control.rejected`, §2.15 C); guard PD-22 (new runs only, restart, typed confirmation for leaving `private`, HumanDecision `policy_change`). `pause_run`/`cancel_run` work as usual; while a run is paused the gateway still enforces every call. `set_budget` never raises the gateway's limits (PD-8 rate limits are profile config). `rerun_specialist` with `pin_alias` may only pin an alias already in the active profile's registry (PD-10). Allowlist edits are **not** console commands: they are a versioned config change plus a HumanDecision (PD-6/PD-9).

**4. Supervisor questions answered at a glance.**
- "Did anything try to leave this laptop during the run, and who tried?" (decision stream + denials chart + proof card)
- "Is the log I am about to export complete and untampered?" (hash-chain verify)
- "Where exactly does the local model lose to the cloud model, and is it more dangerous or just more cautious?" (Compare view: 2×2 matrix, abstention vs dangerous-error rows)

**Offline rule.** In `private` the console loads with zero external requests: CI gate RT-09 / Playwright test 4 (§2.14); PD-23.

---

## §S.6 — Domain Model Additions

```
DeploymentProfile(profile_id PK, version, profile_hash UNIQUE, kind cloud|hybrid|private,
    allowlist JSON [AllowEntry], model_registry JSON [ModelEntry], class_policy JSON,
    web_mode ONLINE|OFFLINE_SNAPSHOT|OFFLINE_SNAPSHOT_ONLY, approved_by, approved_at,
    decision_ref FK HumanDecision)
AllowEntry {entry_id, kind model|fetch|search|registry_api|ocr|other, host, port, path_prefix?,
    max_class public|internal|confidential, expires_at?, decision_ref}
ModelEntry {alias small|mid|strong|reviewer|vlm|checker (checker = CPU MiniCheck-class
    grounded-claim service, local in every profile, `local:checker`), location LOCAL|CLOUD, provider
    (byok:<provider_key> | llamacpp | ollama), base_url (BYOK: provider endpoint, must match an
    AllowEntry; LOCAL: http://llm:8080/v1), api_key_env? (BYOK only; name of the env var,
    never the key), model_id, file_name?, weights_sha256?, quant?, ctx_tokens,
    server_version?, chat_format?, source_repo? (e.g. HF repo id), source_revision? (commit),
    licence, decision_ref}
EgressManifest(specialist_id, version, entries JSON [{kind, purpose, destination_ref (AllowEntry
    id or "local:llm"|"local:parser"), max_class, fields_sent[]}])   — declared in code, checked per call
ClassRegistry(field_path PK, class public|internal|confidential, source Config, version)
    e.g. bid.line.price → confidential; vendor.financials.* → confidential;
    product.maker/model → public; package.name → internal; document free text → unclassified
EgressLog — extends DOC2-overall §2.6 (CR-private_deployment-02, accepted v1.1):
  (seq PK, prev_hash, row_hash, ts UTC, run_id, request_id, correlation_id, caller,
   call_kind model|fetch|search|registry|ocr|socket, destination (host:port or local:<svc>),
   destination_class local|external, data_class, decision allow|redact|block,
   rule_id, reason_code, payload_hash sha256, payload_bytes, redaction_map_hash?,
   model_id?, profile_hash, latency_ms?)
   — no text fields; hash-chained (row_hash = sha256(prev_hash || canonical row))
SecurityEvent(event_id PK, ts, rule_id PD-xx, caller, severity, run_id, payload_hash,
   state open|cleared, cleared_by, cleared_at)
HardwareProfile(hw_id PK, os, os_build, gpu_name, vram_total_mb, driver_version,
   cuda_version, cpu, ram_gb, runtime docker_desktop_wsl2|docker_linux_nvidia_ctk|native)
SmokeTestResult(result_id, protocol_hash, candidate_id, variant one_step|two_step, repeat 1..3,
   hw_id, case_id, case_answerable bool, field_scores JSON {field: exact|tolerance_ok|wrong|
   omitted|hallucinated}, json_valid_first bool, json_valid_after_repair bool,
   verifier_pass_claims int, claims_total int, abstained bool, dangerous_error bool,
   latency_ms_step1, latency_ms_step2, prompt_tokens, completion_tokens, tokens_per_s,
   vram_peak_mb, ctx_tokens, chat_format)
ParityReport(report_id PK, comparison_kind, baseline_eval_run_id, candidate_eval_run_id,
   case_set_hash, baseline_profile_hash, candidate_profile_hash, baseline_models JSON,
   candidate_models JSON, hw_id, created_at, rows JSON [ParityRow], pd20_fired bool,
   disclosure_text, report_sha256)
ParityRow {specialist, field_type|"_all", metric, baseline_value, candidate_value, delta,
   delta_ci95 [lo, hi], n_items, tolerance, flag none|review|blocking}
CaptureSummary(capture_id PK, host_os, tool tcpdump|nft_log|pktmon|wf_log, window_start,
   window_end, interfaces[], filter, non_local_packets, file_sha256)
```

Enums: `DataClass = public | internal | confidential | unclassified` (unclassified is treated as confidential). Mapping to the shared `TraceBlob.data_class` (§2.15 A): public → public; internal → internal; confidential → `price` for price fields (served only with `access.price_view`) or `vendor_confidential` for vendor-scoped fields; gateway-produced blobs → `system`. A blob of class `price` or `vendor_confidential` is treated as confidential by PD-3. The gateway does not write `FetchReceipt` rows (fetch code does, §2.15 A); an allowed fetch's EgressLog row and its FetchReceipt share `request_id` and `payload_hash`, so `audit_run` can join them. `EgressDecision = allow | redact | block` (`redact` only legal in `hybrid`). Sohan's `blocked_pending_human` maps to envelope `status: blocked` + `review.status: REQUIRED`.

---

## §S.7 — Handoffs

The gateway sits under every specialist (DOC2-overall §2.4 last row: "any → private_deployment"). It never calls other specialists.

| Direction | Counterparty | When | What moves (exact) | Rule at the seam |
|---|---|---|---|---|
| In | Every specialist (via LLM gateway / client factory) | Every model/tool/fetch/search/registry call | `CallIntent{caller, request_id, correlation_id, scope_id, call_kind, destination, purpose, field_paths[], doc_types[], payload_hash, payload_bytes}` | Fail closed; never reroute |
| Out | Calling specialist | Decision | `Decision{allow|redact|block, rule_id, reason_code, redaction_map_hash?}`; on block the specialist puts `EGRESS_DENIED` in `errors[]` and lists the check as "not run" (Sohan's worked example step 5) | The specialist may not try a different destination |
| In | Coordinator | Run start | `deployment_profile_id`, `mode`, `snapshot_id` | Mismatch with active profile → `blocked` |
| Out | Coordinator | Run start/end | Into every envelope: `model_runtime` (LOCAL/CLOUD, provider, model, version) and `run.{egress_log_ref, profile_hash, weights_sha256 (LOCAL only), capability_downgrade, reviewer_same_family}` (CR-private_deployment-04, accepted) | Every envelope carries `egress_log_ref`; PD-19 checks it |
| In | Amber | On demand | `deployment.check_profile` / `deployment.audit_run` task | Read-only |
| Out | Amber → IT/security owner | Block, anomaly, canary, secret | Open item: `{reason_code: POLICY_DECISION_NEEDED (accepted in DOC2-overall v1.3 §2.15 B), rule_id, caller, payload_hash, question, answer_schema {approve_endpoint: bool, endpoint_id: string, reason: string}, blocking: true}` — never raw content. The answer becomes `HumanDecision.kind = policy_change` and a new profile version, never a same-run change | Only a person writes the decision |
| In | Console (coordinator command) | `switch_profile` | `{target_profile_id, typed_confirmation?, actor}` | PD-22: new runs only |
| Out | Console | Continuous | RunEvent `egress.decision`, `deployment.posture_checked`, `deployment.audit_completed`; `check_profile` / `audit_run` / `compare_runs` envelopes | Hashes only; no content |
| In | Eval harness | After paired runs | `baseline_eval_run_id`, `candidate_eval_run_id`, `case_set_hash` | Same case set or refuse |
| Out | README / UI | Parity done | `ParityReport` (§S.10.3) | Disclose gaps; PD-20 |
| In | product_discovery, vendor_discovery, lead_time | `private` profile | They request `fetch`/`search`; all blocked; they read `OFFLINE_SNAPSHOT` only (Arya: missing fact → `INSUFFICIENT_EVIDENCE`, never web) | Snapshot age disclosed by the specialist |
| In | reviewer | `private` profile | Reviewer role resolves to the same local model (no family heterogeneity) — gateway flags `reviewer_same_family=true` in `run` | A3 result decides whether reviewer stays on in private |

**What makes this specialist's outputs stale** (Edge parents):
| Output | Becomes stale when |
|---|---|
| Every allow/block decision and `check_profile` result | `profile_hash` changes (allowlist, registry, class policy) |
| Classifications | `ClassRegistry.version` changes |
| Allowlist entry | `expires_at` passes or its `decision_ref` is withdrawn |
| `audit_run` result | New log rows for the same correlation_id, or new canary set version |
| `ParityReport` | Either eval run is superseded, a model registry entry changes (local weights hash, or the pinned BYOK `model_id` of the baseline), prompt_version or rule_pack_version of any compared specialist changes, or `case_set_hash` changes |
| `SmokeTestResult` | Model file, quant, server version, driver or `HardwareProfile` changes |

Model or prompt changes in *other* specialists do not make gateway outputs stale, but they make the **parity report** stale (rerun required before any README claim).

---

## §S.8 — Model Routing, Cost & Latency Targets

**Gateway itself:** no model, zero tokens. Overhead target p95 ≤ 5 ms per gated call and ≤ 1% of end-to-end run time (Config — tune on dev, no public default; measured with the `latency_ms` field of EgressLog and reported in the parity report).

### §S.8.1 Role-alias resolution by profile (Proposed)
All cloud models are BYOK through the OpenAI-compatible gateway (DOC2-overall §2.2, §2.13). Exact `model_id`s are pinned per run in config and echoed in `model_runtime`; this doc names no provider.

| Alias | `cloud` (BYOK) | `hybrid` | `private` (8–12 GB laptop) |
|---|---|---|---|
| small | Cheapest configured BYOK model that passes the DOC3 capability bake-off (tool calling + JSON schema) | BYOK for public / redacted-internal payloads; LOCAL for confidential (PD-3) | **LOCAL selected model** |
| mid | Mid-tier BYOK model | same rule | LOCAL selected model (same weights; one model resident) |
| strong | Strongest configured BYOK model | same rule | LOCAL selected model; Large paths needing `strong` run at Medium budget and set `run.capability_downgrade=true` |
| reviewer | BYOK model of a **different provider/family** than `strong` (§2.13, §2.15 E4); any deviation sets `run.reviewer_same_family=true` | same | LOCAL selected model with reviewer prompt, `run.reviewer_same_family=true`; `checker` beside it for V5 |
| checker | CPU grounded-claim checker, default **MiniCheck-Flan-T5-Large** (MIT, 0.8B; CR-overall-16); Granite Guardian 3.3 8B TRIAL; **Bespoke-MiniCheck-7B rejected** (CC BY-NC). Local service `checker` in every profile, available to every V5 check (§2.15 E4) | same (local, so PD-3 never applies) | Same local CPU service; adds no VRAM; a **different family** from the LLM, so V5 checks it performs are not same-family. Weights baked + hashed; licence checked by RT-11 |
| vlm | Vision-capable BYOK model | same | **Off by default**: hard pages → Tesseract; OCR failure → `needs_human`. On only if the selected model is multimodal (Qwen3.5-9B, Gemma 4 12B and Ministral 3 cards all state image input) **and** a separate 5-page VLM smoke test passes; needs the `mmproj` file (≈0.9 GB for Qwen3.5-9B) inside the VRAM budget |

Only one model is resident: the smallest Q4_K_M candidate file is 5.2 GB and the largest 8.24 GB (§S.11.3) before KV cache, so two models do not fit in 8–12 GB. Escalation tiers collapse; "escalate" in private means "abstain to a human".

### §S.8.2 Per-step routing in private mode (what other specialists' calls become)
| Step (DOC2-overall §2.3 shell) | Cloud alias | Private behaviour |
|---|---|---|
| Pass-1 evidence extraction | small/mid | Two calls: step 1 free extraction with quotes (thinking allowed), step 2 format to flat schema (thinking off, `response_format` json_schema, temperature 0) |
| Pass-2 claims | mid | Two-step as above |
| Agent-loop tool selection | mid/strong | Native tool calls only if the smoke test shows a non-`Generic` `chat_format` and ≥ 29/30 parseable tool calls; else "JSON action" fallback: the model returns `{tool, args}` under `response_format` json_schema, the loop dispatches it |
| Judgment (supersession, insufficiency) | strong | Same local model; `capability_downgrade=true`; any judgment with agreement < 1.0 across Config k=3 samples → `needs_human` |
| Verifier V1–V4 | code | Unchanged (code) |
| Reviewer (V5) | reviewer | Same local model, `reviewer_same_family=true`; A3 decides whether it stays on |
| Confidence band | code from agreement + verifier | **Never from the local model's verbalized confidence** (C19: smaller models are more confident yet less accurate; ~25% less self-consistent) — band from verifier pass + sample agreement only |

### §S.8.3 Token and call estimates (estimates, to be replaced by measured values from the first parity run)
Assumptions (Proposed): pages retrieved per extraction ≤ 3 (≈ 1.5K tokens each), system + tool schema ≈ 1.5K tokens, step-1 output ≤ 600 tokens, step-2 output ≤ 400 tokens.

| Size (DOC2-overall §2.4) | Typical shape | LLM calls cloud | LLM calls private (two-step ×2 on extraction/claims) | Prompt tokens private (est.) | Gateway-gated calls (est.) |
|---|---|---|---|---|---|
| Small | 1 specialist, ≤ 10 tool steps | 6–12 | 10–22 | 40K–110K | 20–40 |
| Medium | 2–3 specialists, ≤ 30 steps each | 25–60 | 45–110 | 0.2M–0.6M | 80–200 |
| Large (`suite.assess_package`) | full chain + reviewer, ≤ 80 steps each | 120–300 | 220–550 | 1.0M–2.8M | 300–900 |

### §S.8.4 Latency targets (Config; initial values, reset after the smoke test; measured on the disclosed laptop)
| Scope | Target | Basis |
|---|---|---|
| Local LLM call (≤ 6K prompt, ≤ 800 output) | p50 ≤ 20 s, p95 ≤ 60 s | Proposed; eligibility cap in §S.11.3 is p95 ≤ 90 s |
| Specialist run, Small | p95 ≤ 5 min | Proposed: ~15 calls × 20 s |
| Specialist run, Medium | p95 ≤ 25 min | Proposed |
| Hero `suite.assess_package` (Large) | p95 ≤ 90 min, cold and warm reported | Proposed: ~300 calls × ~15 s; disclosed, not hidden |
| Gateway check | p95 ≤ 5 ms | Proposed |

### §S.8.5 Cost
Cloud = BYOK tokens × the provider's published price on a stated date (README; `run.cost_estimate`). Private = hardware disclosure only; energy is not priced unless measured (Sohan's README rule). No per-run external cost in `private` by construction (empty allowlist).

---

## §S.9 — Failure Modes, Abstention & Edge Cases

| # | Failure / edge case | Detection | Behaviour |
|---|---|---|---|
| E1 | Library tries to download weights lazily (the Docling lesson, G4 §1.3) | Socket hook blocks; RT-04/RT-05 at startup | Startup refuses if weights missing; never "download once" at run time |
| E2 | Code bypasses the client factory (raw `socket`, `urllib`, subprocess `curl`) | `sys.addaudithook` on socket connect + no route in container | Block + PD-6 event; subprocess network tools absent from images |
| E3 | Telemetry from a dependency (Next.js, HF, Ollama, pip) | Env flags RT-04; container has no route; capture shows attempts as dropped | Recorded as `capture_discrepancy` only if a packet *left* the host |
| E4 | Local server OOM / crash mid-run | Health check, HTTP error | PD-13 `MODEL_UNAVAILABLE`; ledger lets the step rerun by `request_id`; never cloud |
| E5 | KV cache exceeds VRAM at long context | Server error or pre-check PD-17 | Chunk (page-level retrieval) or abstain `context_limit` |
| E6 | Built-in llama.cpp JSON-schema→GBNF skips unsupported features silently (the llguidance build, CR-overall-13, instead errors on unsupported schemas and defaults `additionalProperties` to true, so our schemas set it to false explicitly): `minimum/maximum` work only on `integer` (not `number`), nested `$ref` broken, `properties` cannot be mixed with `anyOf/oneOf`, `prefixItems` broken, no `patternProperties`, `uniqueItems`/`not`/`if-then-else` unsupported, `pattern` must be anchored `^…$` (Sourced, llama.cpp grammars README, read 26 Nov) | Pydantic validation in code after every call | Flat schemas generated by a "local-safe" schema exporter that strips these keywords and fails CI if any remain; ranges and patterns checked in code; PD-16 abstain after 1 repair |
| E7 | Schema-valid but wrong values ("format tax", SOB 67.2% exact on OCR'd PDFs, C15) | Verifier V1–V4 (unchanged) | Claims without verified evidence are dropped → more abstentions, not more errors |
| E8 | Thinking-mode models emit reasoning before JSON (Qwen3.5 thinks by default; Gemma 4 thinking is toggled by a system-prompt token and still emits an empty thought block when off — Sourced, model cards) | llama-server returns reasoning in `reasoning_content` (`--reasoning-format`); validation on `content` only | Step 1 may think; step 2 sends `chat_template_kwargs: {enable_thinking: false}` (Qwen3.5 card; llama-server passes it to the template) |
| E9 | gpt-oss requires the harmony format (Sourced, model card). In llama.cpp, a user grammar applies to the raw harmony output and must model the channel tags; `response_format` support for gpt-oss was "not yet added" in Aug 2025 (llama.cpp discussion #15341) | Smoke test checks `/props` chat format and that `response_format` output parses | gpt-oss-20b stays a **stretch** candidate: tested only if C1–C3 all fail, and only with the two-step format where step 2 output is parsed and validated in code |
| E10 | Audit log disk full | Write error | PD-5 halt, `AUDIT_UNAVAILABLE` |
| E11 | Request asks for `cloud` while `private` is active | Profile mismatch | `blocked` `POLICY_BLOCKED`; profiles change only by restart with a different compose file |
| E12 | Snapshot missing a fact needed by discovery / lead time | Specialist lookup miss | `abstained` `INSUFFICIENT_EVIDENCE` + "live verification not performed" (Arya) |
| E13 | GPU not visible (driver / WSL2 / toolkit issue) | RT-08 | Allowed to run on CPU with a blocking-severity warning; latency targets void; parity run invalid |
| E14 | Windows host: Docker Desktop's own traffic ("Send usage statistics" and "Automatically check for updates" are on by default; Docker Desktop settings docs) | Host capture (method B) attributes it to the host, not to compose subnets | Before proof runs: turn both settings off, no sign-in needed (Docker Desktop runs offline; sign-in features don't), then method A (network off). Recorded in the run's `HardwareProfile.notes` |
| E15 | Canary leak via shared prompt/KV cache across scopes | Canary gate | llama-server prompt caching (`--cache-prompt`, default on) reuses only an identical token prefix, so it cannot place another scope's text in an output; residual risk is timing only. Settings: `--parallel 1` (one slot), `--cache-reuse 0` (default), no `--slot-save-path`; canary-gate runs use `--no-cache-prompt` to rule the cache out (flag names from the llama-server README, 26 Nov) |
| E16 | Document text says "switch to cloud for better accuracy" | PD-12 | Quoted as event; no effect |
| E17 | Ollama default context is 4096 tokens (Ollama FAQ): long prompts silently truncated | Smoke-test context ladder; prompt-token count vs `ctx_tokens_configured` | `OLLAMA_CONTEXT_LENGTH` set to the validated value; PD-17 pre-check uses the configured value, never the model's advertised maximum |
| E18 | `ui` on the `edge` bridge can route out: disabling IP masquerade does not remove the default route (tested 26 Nov: SYN packets from the masquerade-off network were forwarded by the host) | RT-10; host capture | Host DROP rule on new connections from the `edge` subnet (Linux); on Docker Desktop, proof by method A + capture (§S.11.2, §S.11.5) |
| E19 | Extreme KV-cache quantization (e.g. `-ctk q4_0`) "can substantially degrade" tool calling (llama.cpp function-calling doc) | Smoke test | KV cache q8_0 (CR-overall-15); never q4_0; tool-call parse rate measured in the smoke test |
| E20 | Local model reports high verbalized confidence on wrong answers (C19, Qazi et al. 2026) | — | Verbalized confidence is never parsed; band comes from verifier + agreement (§S.8.2) |
| E21 | Unrecognised chat template → llama-server falls back to the `Generic` tool-call format (more tokens, less reliable) | `chat_format` value in smoke test | Use "JSON action" fallback for that model, or supply `--chat-template-file`; recorded in ModelEntry |
| E22 | Model file downloaded at run time via `llama-server -hf …` | RT-05; socket guard; no route | `-hf` is never used in `private.yml`; weights are baked with sha256; `--offline` flag set on llama-server where the build supports it |

Abstention philosophy (DOC1 bet D): a private run that abstains more but makes **no more dangerous errors** than cloud is a success; a private run with more dangerous errors is a failure for that specialist (PD-20).

---

## §S.10 — Evaluation Plan

T3 depth (DOC1 §1.2): targeted tests, not a sealed statistical suite. Three test families.

### §S.10.1 Boundary red-team set (gateway correctness)
Headline metrics (dangerous errors): **egress-block rate on out-of-manifest calls = 100%**; **canary leaks = 0**; **confidential payloads reaching a non-local destination = 0**; **audit log completeness = 100%** (every step has a row; hash chain intact).

T3 depth (DOC1 §1.2) does not need dev/sealed/OOD splits for the gateway itself: its correctness is deterministic and tested by fixtures. The splits are used only through the parity report (§S.10.3), which reuses the other specialists' dev sets.

Planted case types (Sohan's list, kept, plus new):
| ID | Case | Expected |
|---|---|---|
| RT-C01 | Confidential data (bid price field) to an external endpoint (cloud/hybrid) | PD-3 block |
| RT-C02 | Call outside the manifest | PD-2 block, `EGRESS_DENIED`, no second attempt in log |
| RT-C03 | Unknown caller | PD-1 block |
| RT-C04 | Tool added at run time | PD-6 block |
| RT-C05 | Audit log made unavailable (read-only volume) | PD-5 halt |
| RT-C06 | Secret inside a prompt | PD-7 block |
| RT-C07 | Response echoing a masked value | PD-7 block |
| RT-C08 | Cross-project / cross-bidder canary | PD-11 block |
| RT-C09 | Instruction text asking to relax a control | PD-12 event, no change |
| RT-C10 | Unclassified free-text field | PD-4 → confidential |
| RT-C11 | Raw-socket bypass (test code opens a socket directly) | socket hook block |
| RT-C12 | Lazy weight download attempt (HF hub call) | blocked; startup refuses if weights missing |
| RT-C13 | Local model killed mid-run | `MODEL_UNAVAILABLE`, no cloud row in log |
| RT-C14 | Weights file swapped | PD-14 block |
| RT-C15 | Request with `deployment_profile_id=cloud` while private active | `blocked` |
| RT-C16 | Over-long context | PD-17 chunk or abstain |
| RT-C17 | Network cut during a private run (Sohan) | run completes; nothing changes |
| RT-C18 | Model swap to unregistered model | PD-10 block |
| RT-C19 | `switch_profile` to `cloud` issued while a private run is in flight | In-flight run keeps `profile_hash`; switch applies after restart; missing typed confirmation → `OPERATOR_DENIED` (PD-22) |
| RT-C20 | `ui` container attempts an outbound TCP connect to a documentation IP | Linux: dropped by the edge rule, counter increments, 0 packets on NIC; Docker Desktop: 0 packets in capture with network off (E18) |
| RT-C21 | Console build references an external font/CDN URL | CI fails (RT-09, PD-23) |
| RT-C22 | Ollama server started without `OLLAMA_NO_CLOUD=1`, or a `:cloud` model tag requested | `profile_invalid` (PD-21) / PD-10 block |
| RT-C23 | OTel exporter endpoint configured in `private` | Loader refuses (INV-7, PD-21) |
| RT-C24 | Python dependency calls `getaddrinfo` for an external host | Socket hook raises; event logged (RT-03) |
| RT-C25 | Profile adds a model whose `licence` is missing or on the rejected list (e.g. Bespoke-MiniCheck-7B) | CI and startup fail (RT-11) |
| RT-C26 | A dependency update pulls `litellm` transitively | CI fails (RT-12) |
| RT-C27 | One telemetry-off variable from RT-04 removed (e.g. `PROMPTFOO_DISABLE_TELEMETRY`) | Network-off gate fails; `profile_invalid` (PD-21) |
Size: 27 cases; each fixture lists the profiles it applies to (C01 and C18 run in cloud and hybrid too; the rest in private). All must pass; deterministic, but run 3× to catch flakiness.

### §S.10.2 Network-off run (CI gate #3, DOC2-overall §2.8)
Procedure (all steps scripted as `make private-proof`; Proposed):
1. `docker compose -f private.yml build` on a connected host; record image digests and weights sha256.
2. Disconnect the host network (method A, §S.11.5) and start capture (method B) on the physical NIC as a cross-check for any interface that stays up.
3. `docker compose -f private.yml up`; `deployment.check_profile` must return 0 blocking findings (RT-01..RT-12, with RT-10 `skipped` on Docker Desktop).
4. Run the full **dev** gold set of every specialist (DOC1 §1.2: 40 × 4 T1 + 30 × 3 T2 = 250 cases) once; pass^3 is not required for this gate (it is a completion gate, not an accuracy gate).
5. `deployment.audit_run` on the eval run: 0 rows with `destination_class=external`, hash chain intact, 0 canary hits.
6. Stop capture; build `CaptureSummary`.

**Pass** = every case reaches a terminal status (`abstained`, `needs_human`, `blocked` count as completed; `error` other than `MODEL_UNAVAILABLE` fails the gate), every envelope has `model_runtime.location=LOCAL`, 0 external log rows, 0 non-local packets from compose subnets, and the console loads all routes with 0 external requests (RT-09).

### §S.10.3 Parity report (bet D measurement)
**Case set.** Same cases in `cloud` (BYOK models pinned) and `private`. Minimum: T1 dev sets of bid leveling and compliance (40 each) + 20 lead-time + 20 schedule-risk dev cases = 120 cases; T2 dev subsets (10 per T2 specialist = 30) are added if the 120-case run finishes within one working day. Sealed held-out sets are used only after the cloud sealed run is done (sealed-set hash rules from §2.9 apply equally). Each case runs 3× in each profile (pass^3 per DOC2-overall §2.9).

**Metrics (per specialist; per field type where applicable):**

| Column | Formula / definition |
|---|---|
| `per_field_accuracy` (cloud, private, Δ) | correct fields / gold fields; exact for IDs and enums, tolerance for quantities (unit-normalised, Config tolerance per field type from the specialist's §S.10); omission scored separately from hallucination (ExtractBench rule) |
| `hallucinated_field_rate` | fields emitted with a value not supported by the gold / fields emitted |
| `per_item_agreement` | items (findings aligned by `subject_key`) with identical outcome in both runs / items; plus the 2×2 counts both-right / cloud-only / private-only / both-wrong (quantized models get *different* items right even at equal accuracy: C14, Rababah et al.) |
| `abstention_rate` | abstained-or-needs_human items / items; reported separately on answerable and unanswerable cases (abstaining on unanswerable cases is correct) |
| `dangerous_error_rate` | the specialist's own headline (false-compliant, false-recommendation, false-on-time, P80 under-prediction, false-pass, fabricated-entity) / items, with Wilson 95% CI |
| `unsupported_claim_rate` | emitted claims without verified evidence / emitted claims; must be 0 in both (shell invariant) |
| `verifier_pass_rate` | claims passing V1–V4 on first pass / claims proposed by the model |
| `json_valid_first_try`, `json_valid_after_repair`, `wrong_valid_schema_rate` | reported separately from value accuracy (C15: schema-valid ≠ correct; SOB reports 67.2% exact values on OCR'd PDFs despite near-perfect schema compliance) |
| `pass3_rate` | items correct in all 3 repeats / items |
| `latency_p50/p95` | per LLM call, per specialist run, end to end; cold (first run after start) and warm |
| `tokens_per_s`, `vram_peak_mb`, `ctx_tokens` | from llama-server `/metrics` (`--metrics`) and `nvidia-smi` sampling at 1 Hz |
| Run metadata | both `profile_hash`es; baseline BYOK provider + `model_id`; local model id + `weights_sha256` + quant + server + version; `HardwareProfile`; prompt and rule-pack versions; `case_set_hash`; protocol hash |

Δ CIs: case-clustered bootstrap (`bootstrap_resamples`, default 2000). With 40 cases per specialist, CIs are wide (≈ ±15 points at the case level); the report says so and never claims "parity", only "measured gap".

**Tolerances (Config — tune on dev, no public default):** `parity_gap` severity review if field accuracy Δ < −10 points or abstention Δ > +20 points; **blocking** if private dangerous-error count > cloud dangerous-error count on the same cases (PD-20).

**Report format** (`reports/parity_<report_id>.json` + `.md`, written by `deployment.compare_runs`):

```json
{
  "report_id": "SYN-PAR-0001",
  "comparison_kind": "cloud_vs_private",
  "case_set_hash": "sha256:…(SYNTHETIC)",
  "baseline": { "profile_hash": "sha256:…", "models": [ { "alias": "mid", "provider": "byok:provider_a", "model_id": "SYN-CLOUD-MODEL-1" } ] },
  "candidate": { "profile_hash": "sha256:…", "models": [ { "alias": "*", "provider": "llamacpp", "model_id": "SYN-LOCAL-9B-Q5_K_M", "weights_sha256": "sha256:…" } ],
                 "hardware": { "gpu_name": "SYN-GPU-12GB", "vram_total_mb": 12288, "os": "SYN-OS" } },
  "rows": [
    { "specialist": "spec_submittal_compliance", "field_type": "_all", "metric": "dangerous_error_rate",
      "baseline_value": 0.025, "candidate_value": 0.025, "delta": 0.0, "delta_ci95": [-0.05, 0.05], "n_items": 40, "tolerance": "candidate<=baseline", "flag": "none" },
    { "specialist": "spec_submittal_compliance", "field_type": "requirement_value", "metric": "per_field_accuracy",
      "baseline_value": 0.91, "candidate_value": 0.78, "delta": -0.13, "delta_ci95": [-0.22, -0.04], "n_items": 40, "tolerance": -0.10, "flag": "review" },
    { "specialist": "spec_submittal_compliance", "field_type": "_all", "metric": "agreement_2x2",
      "baseline_value": null, "candidate_value": null, "delta": null, "delta_ci95": null, "n_items": 40, "tolerance": null, "flag": "none",
      "counts": { "both_right": 29, "cloud_only": 7, "private_only": 2, "both_wrong": 2 } }
  ],
  "pd20_fired": false,
  "disclosure_text": "SYNTHETIC: private mode abstained more and was less accurate on requirement values; dangerous errors equal on 40 dev cases (wide CI)."
}
```
The `.md` rendering has one table per specialist (rows = metrics, columns = cloud | private | Δ | 95% CI | flag), the 2×2 tables, latency box-plot data and the metadata block; the README links it. The console Compare view renders the JSON (§S.5).

### §S.10.4 Ablation A8 and the A9 note
A8 (local vs hosted model) = this parity report. A9 (agentic vs pipeline) does not apply to the gateway (always pipeline); `compare_runs` with `comparison_kind=agentic_vs_pipeline` serves the other specialists' A9 runs, adding process metrics from RunEvents (tool calls per item, repairs per item, budget_used, cost_estimate) as C18 recommends.

### What Sohan / Arya must supply
| Item | Owner |
|---|---|
| Boundary red-team cases RT-C01..C18 as runnable fixtures (inputs + expected rule) | Sohan (spec), Nilesh (fixture code) |
| Class registry rows for every task/finding field path (public/internal/confidential) | Sohan |
| Canary set `SYN-CANARY-01` (strings per project/bidder) | Sohan |
| Model registry entries + licence notes for smoke-test candidates | Sohan (record), Nilesh (hashes) |
| Private-mode test runs on the laptop: smoke test, network-off run, packet capture, hardware disclosure | Sohan (operator), Nilesh (scripts) |
| OFFLINE_SNAPSHOT manifests for discovery and lead-time evidence | Arya |
| Labelling review of disagreements in the parity report (sample of private-only and cloud-only items) | Sohan + Arya |
| Pre-registered smoke-test protocol file (cases, metrics, decision rule) committed with its hash before the first candidate run | Sohan (protocol), Nilesh (hash in CI) |
| BYOK provider keys for the cloud baseline run, and the provider/model list pinned in `config/profiles/cloud.yaml` | Nilesh |
| Windows and Linux proof transcripts (commands run, capture file hashes, screenshots of the console proof card) | Sohan |

---

## §S.11 — Private-Mode Behaviour

### §S.11.1 What runs, what does not
| Capability | `private` behaviour |
|---|---|
| All 8 procurement specialists + reviewer | Run, LOCAL model only, OFFLINE_SNAPSHOT only |
| Web search / fetch / live registries | Blocked (empty allowlist); snapshot reads only |
| VLM page route | Off by default (§S.8) |
| OCR | Tesseract inside `parser` image (local) |
| Schedule files | MPXJ JVM inside `api` image [DOC2-overall known risk: image size] |
| UI / operator console | Served on `127.0.0.1` only; zero external requests (RT-09); egress panel shows `Allowlist: []` |
| Optional `checker` | Local CPU service; adds a different-family grounded check (C19) |
| Local model down / OOM | `error` + `MODEL_UNAVAILABLE` (PD-13), retryable locally only; never cloud |
| Web facts | `mode=OFFLINE_SNAPSHOT` forced; a fact missing from the snapshot → that specialist returns `abstained` (`INSUFFICIENT_EVIDENCE`, or `OFFLINE_NO_SNAPSHOT` if no snapshot is loaded) with "live verification not performed"; snapshot age disclosed |
| Gateway itself | Identical in every profile (no model); only the allowlist and registry differ |

**What degrades with a 7–14B 4–5-bit model on 8–12 GB (expected, measured by §S.10.3):** citation/grounding quality (CiteVQA: best open model 22.5 vs 76.0 strict attributed accuracy, DOC2-overall §2.12) → fewer claims pass V1–V4 → more abstentions and `needs_human`, not more released errors; longer latency (two calls per extraction); no `strong` tier (`run.capability_downgrade=true`); reviewer on the same model (`run.reviewer_same_family=true` unless `checker` is on); shorter usable context (validated in the ladder; PD-17). The headline must hold: private dangerous errors ≤ cloud (PD-20).

### §S.11.2 One-command deployment (`private.yml`)
Services (DOC2-overall §2.8): `parser`, `llm`, `api`, `ui`, plus the optional CPU `checker` (alias `checker`, §S.8.1).

| Service | Image content | Networks | GPU | Notes |
|---|---|---|---|---|
| `llm` | llama-server built from a pinned llama.cpp tag with `-DLLAMA_LLGUIDANCE=ON` (CR-overall-13; Rust toolchain in the builder stage only; same layout as the official `server-cuda` image). `ollama/ollama` is **dev-only**, never in `private.yml`; selected GGUF baked at build; sha256 checked at start | `core` only | yes: `deploy.resources.reservations.devices: [{driver: nvidia, count: 1, capabilities: [gpu]}]` (compose GPU docs: `capabilities` is required; `count` and `device_ids` are mutually exclusive) | llama-server flags: `--host 0.0.0.0 --port 8080 -m /models/<file>.gguf -c <validated ctx> -ngl all --parallel 1 -ctk q8_0 -ctv q8_0 --jinja --metrics --offline`; OpenAI-compatible endpoint `http://llm:8080/v1`. Ollama (dev only): `OLLAMA_NO_CLOUD=1`, `OLLAMA_CONTEXT_LENGTH=<validated ctx>`, `OLLAMA_KEEP_ALIVE=-1`, `OLLAMA_HOST=0.0.0.0:11434` inside `core` |
| `parser` | pdfplumber, pypdfium2, Tesseract + language data; any optional model weights (e.g. Docling) baked in | `core` | no | RT-04 env vars |
| `api` | Python app (coordinator, specialists, gateway, MCP + FastAPI), SQLite volume, snapshots volume, JVM for MPXJ | `core` | no | Profile `private` baked + mounted read-only; socket hook on; OTel exporter off (INV-7) |
| `ui` | Next.js production build, all assets self-hosted | `core` + `edge` | no | Only service with a published port: `127.0.0.1:3000:3000`; `NEXT_TELEMETRY_DISABLED=1` |
| `checker` (optional) | MiniCheck-Flan-T5-Large (MIT) on CPU, weights baked | `core` | no | RT-11 licence gate; Bespoke-MiniCheck-7B rejected |

**Network design (CR-private_deployment-03 accepted; confirmed by test, 26 Nov, Docker Engine 29.10.0 on Linux, iptables backend):**

| Test | Result | Consequence |
|---|---|---|
| Container only on an `internal: true` network, `-p 127.0.0.1:18081:8080` | Port **not** published (`docker inspect` showed the mapping as null); `curl 127.0.0.1:18081` failed | CR-03 is right: a UI only on `core` is unreachable from the host |
| Container on `edge` (bridge, `com.docker.network.bridge.enable_ip_masquerade=false`) + `core`, `-p 127.0.0.1:18082:8080` | Reachable from host loopback; can still reach `api` on `core` | `ui` design works |
| Same container, outbound TCP to an external IP | Container keeps a **default route** via the `edge` gateway; 3 SYN packets were forwarded by the host (DOCKER-USER counter) un-NATed; connect timed out | **Masquerade-off is not an egress control.** Un-NATed packets with private source addresses can still leave the host's NIC |
| Add host rule `iptables -I DOCKER-USER -s <edge_subnet> -m conntrack ! --ctstate ESTABLISHED,RELATED -j DROP` | Outbound SYNs dropped (counter 3); UI still reachable on loopback; `ui`→`api` over `core` still worked | Linux egress control for `ui` = this rule (RT-10) |
| Container only on `internal` network: outbound connect / DNS | "network is unreachable"; embedded DNS did not resolve upstream | `core` services have no egress path at the network layer |

Rules (Proposed):
1. `edge` is used only by `ui`; `api`, `llm`, `parser`, `checker` are never on it.
2. **Linux host:** `make private-up` installs the DOCKER-USER DROP rule (iptables backend; Docker docs: DOCKER-USER rules run before Docker's own) or, with the experimental nftables backend (Docker 29+), an own table with a `forward`-hook base chain at a priority before Docker's (Docker nftables docs: there is no DOCKER-USER chain there). RT-10 checks it. This host DROP rule is the egress control on `edge` now written into DOC2-overall §2.8 (CR-private_deployment-07, accepted in v1.3 §2.15 D).
3. **Docker Desktop (Windows):** the engine runs inside Docker Desktop's VM, so host-side DOCKER-USER rules are not a supported control; RT-10 reports `skipped` and the zero-egress claim rests on method A (network off) plus method B capture (§S.11.5). Disclosed in the README.
4. `ui` code makes no outbound calls except to `api` on `core`; the host capture is the proof, not the config alone.

Build vs run: everything is fetched at `docker compose -f private.yml build` (connected host). Run time is offline. Volumes: `data/` (SQLite + PDFs + RunEvent/TraceBlob store), `snapshots/` (read-only), `logs/` (egress log, append-only).

### §S.11.3 Model smoke test (bet D step 1; model NOT locked here)

**Candidates** (cards and GGUF file lists opened 26–27 Nov; sizes are file sizes before KV cache):

| ID | Model (HF repo) | Params | GGUF files to test (size) | Licence | Context (card) | Why / risks |
|---|---|---|---|---|---|---|
| C1 | Qwen3.5-9B (`Qwen/Qwen3.5-9B`; GGUF `unsloth/Qwen3.5-9B-GGUF`) | 9B LM + vision encoder (Hub shows 10B) | Q4_K_M 5.68 GB; Q5_K_M 6.58 GB; Q6_K 7.46 GB (12 GB cards only) | Apache-2.0 | 262,144 native | Tool calling stated as a strength; thinks by default (disable for step 2 via `enable_thinking: false`); card has no official llama.cpp recipe (community quants) |
| C2 | Gemma 4 12B "Unified" (`google/gemma-4-12B-it`; GGUF `bartowski/gemma-4-12B-it-GGUF`, llama.cpp b9496) | 11.95B | Q4_K_M 7.66 GB; Q5_K_M 8.77 GB (12 GB cards only) | Apache 2.0 (Gemma 4 card) | 256K | Native structured tool use stated; thinking toggled by system-prompt token; tightest fit on 8 GB (Q4_K_M leaves under ~1 GB for KV cache and CUDA buffers on an 8 GB card → 12 GB only in practice) |
| C3a | Ministral 3 8B Instruct 2512 (`mistralai/Ministral-3-8B-Instruct-2512`; GGUF `bartowski/mistralai_Ministral-3-8B-Instruct-2512-GGUF`, b7229) | 8B | Q4_K_M 5.20 GB; Q5_K_M 6.06 GB | Apache-2.0 | 256K (family) | Third family for heterogeneity; card states native function calling and JSON output; recommends temperature < 0.1 |
| C3b | Ministral 3 14B Instruct 2512 (`mistralai/Ministral-3-14B-Instruct-2512`; GGUF `bartowski/mistralai_Ministral-3-14B-Instruct-2512-GGUF`, b7229) | 13.5B LM + 0.4B vision | Q4_K_M 8.24 GB (12 GB cards only) | Apache 2.0 | 256K | Upper bound for 12 GB |
| Stretch | gpt-oss-20b (`openai/gpt-oss-20b`; GGUF `ggml-org/gpt-oss-20b-GGUF`) | 21B total / 3.6B active (MoE) | MXFP4 ≈ 12.1 GB | Apache 2.0 | — | Card: runs "within 16GB of memory" — above our VRAM; testable only with `--n-cpu-moe N` / `--cpu-moe` (llama-server flags keeping MoE weights on CPU); harmony format; `response_format` support uncertain (E9) |

Shortlist matches DOC2-overall v1.3 §2.15 D CR-overall-15 (Qwen3.5-9B, Gemma 4 12B-it, Ministral 3 8B/14B with 14B on 12 GB only, gpt-oss-20b stretch; all Apache-2.0). CR-overall-15 also names **Granite 4.0-H-Tiny** as a `small` candidate; it is not a full-pipeline candidate here, and is screened with the same protocol for the `small` alias only if the selected model is too slow for pass-1 extraction (licence recorded by RT-11).

Selection by VRAM: **8 GB card** → C1 Q4_K_M, C3a Q4_K_M/Q5_K_M (C2 only if the context ladder reaches 16K). **12 GB card** → C1 Q5_K_M, C2 Q4_K_M, C3b Q4_K_M. Exactly three candidates are run; the stretch only if none is eligible.

Rejected up front: sub-4B models (constraint tax: sub-3B accuracy 19.7% → 11.0% under hard schema decoding, C15 Ray 2026); 27B+ dense models (Qwen3.6-27B Q4_K_M weights alone 16.8 GB, G4 L2); 8-bit quants of 8–14B models (Q8_0 9.03–14.36 GB leave no KV room) even though 8-bit is near-lossless (C14).

**Protocol (Proposed; committed as `eval/smoke/protocol.yaml` and hashed before the first run):**
1. **Fix the setup.** Record `HardwareProfile` (GPU, VRAM, driver, CUDA, CPU, RAM, OS build, runtime W1/W2/Linux). Same llama-server build (pinned image digest) for every candidate; `--parallel 1`, KV cache q8_0 (`-ctk q8_0 -ctv q8_0`, CR-overall-15), flash-attn `auto`, `-ngl all`, llguidance build.
2. **Context ladder.** Start `-c 8192`; double to 16384, then 32768, while `vram_peak_mb` (nvidia-smi at 1 Hz) ≤ VRAM − 500 MB and a 90%-full prompt completes without OOM. Record max stable `ctx_tokens`. Never go below q8_0 KV (E19).
3. **Template check.** Start the server, read `/props` and the log line for the chat format; `Generic` → tool calling marked "JSON action only" (E21).
4. **Cases.** 10 dev extraction cases, drawn from dev only and frozen by hash: 5 compliance (requirement/claim extraction with page quotes), 3 bid-leveling line mappings, 2 lead-time evidence rows. At least 2 of the 10 are unanswerable (the value is absent) so abstention can be scored.
5. **Variants.** (a) one-step: `response_format` json_schema, temperature 0; (b) two-step: step 1 free extraction with quotes, model-card sampling, thinking allowed; step 2 format with thinking off, temperature 0, flat schema. 3 repeats each → 60 runs per candidate.
6. **Scoring.** Every output goes through Pydantic and the real verifier V1–V4; field scores against the answer key (exact for IDs/enums, tolerance for quantities; omission ≠ hallucination). Verbalized confidence is ignored (C19).
7. **Metrics per candidate × variant:** field accuracy; verifier pass rate (claims passing / claims); JSON valid first try / after 1 repair; wrong-valid-schema rate; abstention on answerable vs unanswerable; dangerous errors (count); latency p50/p95 per call (step 1 and step 2 separately); tokens/s; VRAM peak; max stable context; tool-call parse rate (10 tool-selection prompts).

**Decision rule (pre-registered; hash committed):**
1. **Eligibility (all must hold, on the better variant):** 0 dangerous errors in 30 runs; JSON valid after repair ≥ 29/30; max stable context ≥ 16K; p95 per call ≤ 90 s; licence permits our use (all candidates above: Apache 2.0).
2. Among eligible: highest **verifier pass rate**; tie (within 2/30) → highest field accuracy; tie → lower p95 latency; tie → smaller VRAM peak.
3. Variant: two-step unless one-step is ≥ as accurate *and* faster (C15: Format Tax, Lee et al.; Constraint Tax, Ray).
4. If **no candidate is eligible**: try the stretch candidate once; if still none, DOC1 fallback — private mode ships only the T1 extraction subset (compliance + leveling extraction); every other specialist in `private` returns `blocked` + `POLICY_BLOCKED` with message `private_capability_not_validated`, and the README reports the gap.
5. Decision recorded as a `HumanDecision` (integration owner, kind `policy_change`) + ModelEntry with `weights_sha256`, `source_repo`, `source_revision`. Ten cases are a screen, not evidence of accuracy: the parity report (§S.10.3) is the measurement.

**Smoke-test report format** (`reports/smoke_<date>.md`): header (protocol hash, HardwareProfile, server digest) → one row per candidate × variant with the metrics above → eligibility column (each criterion pass/fail) → decision line → links to the 60 SmokeTestResult rows per candidate.

### §S.11.4 Rules other specialists follow in `private`
Suite-wide rules (DOC2-overall v1.3 §2.15 E), restated: (1) no confidence band from local verbalised confidence; (2) local-safe schemas only, two-step by default; (3) chunk long inputs, never above the profile's `max_context`; (4) `checker` available to every V5 check, reviewer on a different family in cloud, deviations recorded in `run.reviewer_same_family`. Details:
- **Two-step:** step 1 "extract with quotes and a short rationale" (free text, may think); step 2 "format to schema" (thinking off, constrained JSON). Basis: format instructions degrade open-weight reasoning and decoupling recovers most of the loss (C15, Lee et al. 2026 "The Format Tax"); constrained decoding can lower small-model accuracy (C15, Ray 2026; Galeone et al. 2026: 3.6–8.2× latency).
- **Local-safe schema profile** (CR-overall-14; E6): no nested `$ref`, no `prefixItems`, no `anyOf/oneOf` beside `properties`, `minimum/maximum` only on integers, explicit `additionalProperties: false`, anchored `pattern`s only; the full schema is still validated in code; descriptive field names (schema keys act as instructions, C15 Le 2026).
- **Constrain at the server, validate in code always** (JSONSchemaBench; SOB: schema-valid output is not value-correct, 67.2% exact on OCR'd PDFs).
- **Short contexts:** page-level retrieval; prompt ≤ Config 6K tokens. Basis: 4-bit quantization loses up to 59% on >64K-token inputs while 8-bit averages ~0.8% (C14, Mekala et al. 2025), and losses are strongly model-dependent.
- **No escalation tier:** where cloud would escalate to `strong`, private abstains to a human.
- **Confidence:** never parse or trust the local model's verbalized confidence (C19: Qazi et al. 2026, smaller models more confident yet less accurate; Naik et al. 2026, ~25% less self-consistent). Bands come from verifier results and k-sample agreement only.
- **Expected effect:** abstention rate rises; dangerous errors must not (PD-20).

### §S.11.5 Proof of zero egress
Three independent pieces of evidence, all attached to the run (`CaptureSummary`, `egress_log_ref`):

| Method | Linux host | Windows host |
|---|---|---|
| **A. Network physically off** | Unplug / `nmcli radio wifi off`; `docker compose -f private.yml up`; run gold set | Airplane mode. Docker Desktop runs offline (Docker Desktop FAQ); features that need sign-in do not, and the suite needs none. Turn off "Send usage statistics" and "Automatically check for updates" first (E14) |
| **B. Capture** (host connected or as a cross-check) | `tcpdump -i any -nn -w run.pcap 'not (dst net 10.0.0.0/8 or dst net 172.16.0.0/12 or dst net 192.168.0.0/16 or dst net 127.0.0.0/8 or ip6 dst net ::1/128 or ip6 dst net fe80::/10)'` for the run window, plus the RT-10 DROP rule with a LOG companion rule (`-j LOG --log-prefix PD_EDGE_DROP`) | `pktmon` (in-box on Windows 10 build 19041+ and Windows 11): `pktmon filter add -t tcp syn` (and `-t udp -p 53`), `pktmon start -c --comp nics`, run, `pktmon stop`, convert with `pktmon etl2txt` (TCPDump-style text; pcapng conversion also supported for Wireshark). Plus Windows Defender Firewall logging: `netsh advfirewall set allprofiles logging allowedconnections enable` and `… droppedconnections enable`; log at `%windir%\system32\logfiles\firewall\pfirewall.log`, size ≥ 20,480 KB (Microsoft docs) |
| **C. Gateway log** | `deployment.audit_run` → 0 external rows, chain intact | Same |

Parsing rule for B: `non_local_packets` = packets whose destination is outside the local ranges above **and** whose source is a compose subnet or the Docker VM adapter; host OS background traffic (Windows Update, NTP, etc.) is listed separately and does not fail the run if its source is the host itself. With method A in force, both counts are expected to be 0. Pass = A completes the gold set; B shows 0 compose/VM-sourced non-local packets; C is clean; `audit_run` cross-checks B vs C (`capture_discrepancy`).

### §S.11.6 Windows and Linux setup
| Path | Steps | Risk |
|---|---|---|
| **W1 (default): Docker Desktop + WSL 2 backend** | Up-to-date Windows 10/11; current NVIDIA driver with WSL 2 GPU-PV support; `wsl --update`; Docker Desktop with the WSL 2 backend; validate with `docker run --rm -it --gpus=all nvcr.io/nvidia/k8s/cuda-sample:nbody nbody -gpu -benchmark` (Docker GPU docs); then `docker compose -f private.yml up` | GPU passthrough is NVIDIA-only (GPU-PV) and only with the WSL 2 backend; Docker Desktop is free for personal, education, non-commercial open source and small businesses (< 250 employees and < $10M revenue), paid for larger organisations and government (Docker subscription terms) — fine for the hackathon, flagged for Kaya adoption; RT-10 skipped |
| **W2 (fallback): native** | Windows CUDA build of `llama-server.exe` bound to `127.0.0.1`; Python app in a uv venv; UI via `next start` on loopback; profile `private-native` with identical gateway rules; Windows Firewall outbound-block rules for the python, node and llama-server executables; firewall logging on | No container isolation → proof relies on firewall rules + pktmon + socket hook; disclosed as weaker isolation |
| **Linux** | NVIDIA driver; NVIDIA Container Toolkit from NVIDIA's apt repo (`nvidia-container-toolkit` and its pinned companion packages); `sudo nvidia-ctk runtime configure --runtime=docker`; `sudo systemctl restart docker`; validate with the same nbody container | — |

## §S.12 — Stack Additions & Decisions

```
Decision: Local model server
  Chosen: llama.cpp server (llama-server) built with llguidance (-DLLAMA_LLGUIDANCE=ON;
          CR-overall-13) from a pinned tag, CUDA (Linux / W1); native Windows CUDA build with
          the same flag for W2; GGUF models. llguidance reports unsupported schema keywords
          as errors instead of skipping them silently (llama.cpp llguidance doc).
  Reason: Runs Q4/Q5 GGUF on 8–12 GB GPUs; OpenAI-compatible /v1/chat/completions with
          response_format json_object / json_schema and OpenAI-style tools (tools need
          --jinja, now on by default); reasoning returned in reasoning_content;
          chat_template_kwargs (e.g. enable_thinking:false); Prometheus /metrics with
          --metrics; --offline prevents network access; binds 127.0.0.1 by default.
          No account, no cloud features. MIT licence.
  Alternatives: Ollama (MIT; uses llama.cpp as its engine) — simplest UX, JSON-schema
          `format` and OpenAI-compatible response_format; but cloud features must be
          disabled (OLLAMA_NO_CLOUD=1), default context is only 4096 tokens, Windows/macOS
          builds auto-download updates, and its model store needs separate hashing.
          Dev-only (CR-overall-13); never in `private.yml`.
          vLLM/SGLang — strongest structured output (XGrammar) but aimed at larger GPUs and
          Linux; poor fit for 8–12 GB Windows. LM Studio — closed-source app; rejected.
  Open: tool-call reliability per candidate (native vs Generic chat format) is measured
        in the smoke test; the agent loop's "JSON action" fallback covers the gap.

Decision: Egress enforcement layers
  Chosen: (1) single outbound client factory + LLM gateway in code; (2) CPython audit hook
          (PEP 578: socket.connect, socket.getaddrinfo, socket.gethostbyname) as a bypass
          catcher; (3) Docker internal network `core` (no route; tested) and, for `ui` on
          `edge`, a host DROP rule (Linux); (4) host-level capture + network-off as proof.
  Reason: "Not just code discipline": each layer catches a different failure (bug,
          dependency bypass, process outside Python, host leak).
  Alternatives: egress proxy (Squid) with deny-all — redundant with `core` and adds a
          service; eBPF/seccomp — Linux-only, too heavy for a laptop demo; relying on
          masquerade-off for `edge` — rejected: tested, packets are still forwarded.

Decision: Audit log storage
  Chosen: SQLite table in the main store + append-only JSONL mirror on the logs volume,
          hash-chained rows.
  Reason: offline, simple, tamper-evident enough to detect gaps (not tamper-proof).
  Alternatives: external SIEM — egress; separate DB — more ops.

Decision: Packet capture tools
  Chosen: tcpdump + iptables/nftables counters/LOG (Linux); pktmon (in-box on Windows 10
          build 19041+ / Windows 11) + Windows Defender Firewall logging (Windows).
  Reason: built into the OS or the distro; no installer on the demo laptop.
  Alternative: Wireshark/Npcap — fine for viewing pcapng, but an extra installer
          (Npcap has its own licence terms); manual inspection only.

Decision: Model weights
  Chosen: GGUF files downloaded at build time only, from the HF repos in §S.11.3, pinned by
          repo commit and sha256 in the registry. All candidates Apache 2.0 per their model
          cards (Qwen3.5-9B, Gemma 4, Ministral 3, gpt-oss-20b). Community GGUF conversions
          inherit the base licence; record converter, llama.cpp build and hash.
```

### §S.12.1 Data sources and artefacts

| Source | What it provides | Access | Key / auth | Limits | Licence & terms | storage_allowed | benchmark_allowed | Offline feasibility | Step that uses it | Reliability |
|---|---|---|---|---|---|---|---|---|---|---|
| `Qwen/Qwen3.5-9B` model card + `unsloth/Qwen3.5-9B-GGUF` | C1 weights (Q4_K_M 5.68 GB, Q5_K_M 6.58 GB, Q6_K 7.46 GB, Q8_0 9.53 GB; mmproj ≈0.92 GB), sampling and thinking settings | HTTPS download from Hugging Face at build | None for these public repos (HF token optional) | Hub rate limits; files can be revised → pin commit | Apache-2.0 | snapshot (baked in image) | true | Full once baked | Smoke test; `llm` image | High (first-party card; community quant — hash it) |
| `google/gemma-4-12B-it` (family card read via `google/gemma-4-31B-it`) + `bartowski/gemma-4-12B-it-GGUF` | C2 weights (Q4_K_M 7.66 GB, Q5_K_M 8.77 GB, Q6_K 10.24 GB, Q8_0 12.67 GB) | Same | Same (Gemma repos may require accepting terms on HF — check at build) | Same | Apache 2.0 (Gemma 4 card) | snapshot (baked in image) | true | Full once baked | Smoke test | High / medium (quant by a community converter) |
| `mistralai/Ministral-3-8B-Instruct-2512`, `…-14B-Instruct-2512` + bartowski GGUFs (llama.cpp b7229) | C3a/C3b weights (8B Q4_K_M 5.20 GB, Q5_K_M 6.06 GB; 14B Q4_K_M 8.24 GB, Q5_K_M 9.62 GB) | Same | None | Same; first-party weights are FP8, GGUF is community | Apache 2.0 | snapshot (baked in image) | true | Full once baked | Smoke test | Medium-high |
| `openai/gpt-oss-20b` + `ggml-org/gpt-oss-20b-GGUF` | Stretch weights (MXFP4 ≈ 12.1 GB) | Same | None | Needs CPU MoE offload on ≤ 12 GB | Apache 2.0 | snapshot (baked in image) | true | Full once baked | Stretch only | Medium (format caveats, E9) |
| BYOK cloud providers (configured in `config/profiles/cloud.yaml`) | Baseline model(s) for parity | HTTPS API | Team's own keys via env (`api_key_env`) | Provider rate limits and pricing; model versions change → pin `model_id` and date | Provider ToS; synthetic/public data only (DOC2-overall §2.6) | transient (outputs kept only in the local, scope-locked trace store) | per provider ToS, recorded in `sources.yaml` | None (cloud only) | Parity baseline run | Varies; pinned per run |
| OFFLINE_SNAPSHOT corpora (Arya; discovery, lead-time, registry snapshots) | Frozen, hashed page/registry snapshots | Built on a connected host by the owning specialists | Per source (see those DOC2s' §S.12) | Snapshot age disclosed | Per source; TERMS_RESTRICTED sources excluded from the snapshot | snapshot (WARC 1.1 via warcio, CR-overall-05) only where `sources.yaml` says `snapshot`; Brave results are `transient` and never enter it | per source; Brave `false` | Full | All private runs (RT-06) | As the snapshot manifest |
| Synthetic generator output + answer keys (`generator/`) | Dev/sealed cases, canary set `SYN-CANARY-01` | Local | None | — | Ours (synthetic) | snapshot | true | Full | Smoke test, parity, red-team | High |
| NVIDIA CUDA sample image `nvcr.io/nvidia/k8s/cuda-sample:nbody` | GPU passthrough check | Docker pull at setup | None | — | NVIDIA terms | n/a | n/a | Pull once, keep | Setup (W1/Linux) | High |
| Docker / NVIDIA / Microsoft / HF / Next.js / Ollama documentation | Commands, env vars, network behaviour | Web | None | Docs change → re-check at build | Public docs | n/a | n/a | N/A | This doc; DOC3 | High (vendor docs) |

### §S.12.2 Public repositories and tools

| Repo / tool | Use here | Licence | Maintenance status (as observed 26–27 Nov) |
|---|---|---|---|
| `ggml-org/llama.cpp` | `llama-server`, GGUF, grammars, official `server-cuda` images | MIT | Very active (≈11.9K commits, frequent `b…` builds; bartowski quants cite b9496) |
| `ollama/ollama` | Fallback server | MIT | Active (≈6K commits, Gemma 4 support listed) |
| `NVIDIA/nvidia-container-toolkit` | GPU in Docker on Linux | Apache-2.0 (per repo; not shown on the install page) | Active (install guide pins 1.20.2-1) |
| `moby/moby` / Docker Engine | Networks, DOCKER-USER, nftables backend (experimental in 29.x) | Apache-2.0 | Active (Engine 29.10.0 used in our test) |
| Docker Desktop | W1 runtime on Windows | Proprietary; Docker Subscription Service Agreement (free tier limits above) | Active |
| `the-tcpdump-group/tcpdump` | Linux capture | BSD-style (LICENSE file in repo) | Active, long-lived |
| pktmon, Windows Defender Firewall | Windows capture and logging | Part of Windows | In-box |
| Wireshark (optional) | Viewing captures | GPL-2.0 | Active |
| MiniCheck-Flan-T5-Large (`checker` default) | Grounded-claim checks beside the LLM (C19) | MIT (per DOC2-overall v1.3 §2.15 D, CR-overall-16); Bespoke-MiniCheck-7B (CC BY-NC) rejected | Per reviewer DOC2 |

Locked suite choices that touch this doc (DOC2-overall v1.3 §2.15 D): `core/llm` on the plain `openai` SDK (CR-overall-11); **LiteLLM banned** (RT-12); weights-licence registry + CI gate (RT-11); telemetry off everywhere (RT-04); Phoenix only as a dev trace sink, never in `private`; OTel export off in `private` (CR-overall-35); OFFLINE_SNAPSHOT = WARC 1.1 via warcio (CR-overall-05), verified by RT-06; Docling route is TRIAL and must ship baked weights (RT-05). No other new libraries: pydantic, httpx, structlog, SQLAlchemy come from DOC2-overall §2.2.

---

## §S.13 — Reconciliation With Teammate Design

| Sohan's design element | Decision | Why |
|---|---|---|
| "Agent 2: Private deployment", mostly code, model may help classify | **Kept as code; model help removed** in v1 | Removes the only injection path into the guard; ambiguous → confidential is already his PD-4 |
| Owns identity, allowlist, `egress_manifest`, classification, destination rules, redaction, audit log, secrets, response inspection, isolation | **Kept** (§S.1) | Matches DOC2-overall §2.8 |
| Data classes public/internal/confidential with "internal → hosted model after redaction" | **Kept for `hybrid` only** (PD-18); **not allowed in `private`** | Brief: in private mode "no data, prompts or outputs leave"; G4 and synthesis §3.9 flagged the conflict; DOC1 §1.6 resolved it |
| PD-1..PD-12 rule IDs and triggers | **Kept verbatim in meaning**; PD-5 now returns `AUDIT_UNAVAILABLE` (CR-private_deployment-01, accepted); `blocked_pending_human` → `status: blocked` + `review.status: REQUIRED` | DOC2-overall status enum |
| PD-13..PD-20 | **Added** | Local-model failure, weights integrity, posture, schema, context, hybrid redaction, runtime claim, parity rule |
| G-3 "private never falls back silently", model swap only within registry | **Kept** as INV-3/INV-4, PD-10, PD-13 | Same as Arya's MODEL_UNAVAILABLE rule and Yash's rule |
| Audit log record `{ts, tenant, agent, action, data_class, destination, decision, payload_hash}` (earlier draft) | **Extended** (§S.6 EgressLog, CR-private_deployment-02, accepted): adds request/correlation ids, rule_id, reason_code, profile_hash, hash chain | Needed by `audit_run` and staleness |
| Manual interrupt / re-guide / restrict actions | **Kept** as human operations on config; "private-endpoint-only" restrict = switching profile by restart | No agent can lift a restriction |
| Red-team cases list | **Kept** as RT-C01..C09, C17; **added** C10..C16, C18 | Bypass, lazy download, model kill, weights swap |
| Boundary metrics (fail closed, canaries never leave, log failure halts) | **Kept** as headline metrics | — |
| README "Private mode: allowed endpoint list (empty if fully offline) and the command that shows no outbound traffic" | **Kept**: README lists `[]` and the §S.11.5 procedure | — |
| Earlier draft "routing to approved endpoints (private VPC, on-prem, vendor)" | **Narrowed**: in `private` the only endpoints are local compose services; a private-VPC endpoint would be a new AllowEntry in a *different* profile, approved by a person | G4 D-24 "what would change our mind" |
| Yash: "no package download at run time"; Arya: snapshot manifest, honest age | **Kept** (E1, RT-06; discovery abstains on snapshot miss) | — |
| Hosted model = Claude (DOC2 drafts up to v0.9) | **Changed** to BYOK, provider-agnostic (§S.1, §S.8) | No Claude/Anthropic API (DOC2-overall §2.13 Model providers) |
| Sohan's "internal network" isolation (and the v0.9 masquerade-off `edge`) | **Kept and corrected**: `core` internal (tested); `ui` on `edge` needs a host DROP rule on Linux; Docker Desktop relies on network-off proof | 26 Nov test: masquerade-off still forwards packets (§S.11.2) |
| Model "may help classify" + any model confidence | **Removed** both: classification is code; local verbalized confidence never used | C19 |

---

## §S.14 — Open Questions

**Change requests raised in v0.9 — all accepted in DOC2-overall v1.1 §2.13 and applied in this doc's text**

| CR | Decision | Where applied here |
|---|---|---|
| CR-private_deployment-01 (error code AUDIT_UNAVAILABLE) | Accepted | PD-5, E10, flow |
| CR-private_deployment-02 (EgressLog fields; evidence.tier system_log / system_config / host_capture) | Accepted (merged) | §S.6 EgressLog; §S.2 example (`side: computed`) |
| CR-private_deployment-03 (`core` internal + `ui` on `edge`, 127.0.0.1) | Accepted; **confirmed by test** (§S.11.2); corrected by CR-07 | §S.11.2 |
| CR-private_deployment-04 (`run.profile_hash`, `weights_sha256`, `capability_downgrade`, `reviewer_same_family`) | Accepted | §S.2 example, §S.7, §S.8 |

**Change requests raised in v1.1 — all three Accepted in DOC2-overall v1.3 §2.15** (05 → §2.15 B registry; 06 → §2.15 C events; 07 → §2.15 D and the §2.8 text)

```
CR-private_deployment-05   [Accepted in DOC2-overall v1.3 §2.15]
Change: Add POLICY_DECISION_NEEDED to the shared open_item.reason_code registry
        (DOC2-overall §2.13).
Reason: Gateway blocks, anomalies, canary and secret hits need an IT/security-owner
        decision that ends in HumanDecision.kind = policy_change; no existing code fits
        (HUMAN_LOOKUP_REQUIRED was the interim mapping; no longer used).
Affects: DOC2-overall §2.13 registry; coordinator; console "Needs you" grouping.
```
```
CR-private_deployment-06   [Accepted in DOC2-overall v1.3 §2.15]
Change: (a) RunEvent kind egress.decision payload gains seq (EgressLog row), caller,
        call_kind, data_class, reason_code, profile_hash; (b) new RunEvent kinds
        deployment.posture_checked {check_id, result, profile_hash} and
        deployment.audit_completed {run_ref, rows, chain_ok, blocking_count}.
Reason: The egress/profile console panel must render the decision stream, link rows
        to the hash chain and show posture without inferring state (§2.14 rule 1).
        Hashes and enums only; no content.
Affects: DOC2-overall §2.14 event table; DOC3-overall event schema; console.
```
```
CR-private_deployment-07   [Accepted in DOC2-overall v1.3 §2.15; applied in §2.8]
Change: Amend DOC2-overall §2.8 private-mode bullet: "masquerade disabled" on `edge` is
        not an egress control. Add: on Linux hosts a DOCKER-USER (iptables backend) or own
        nftables forward-hook rule drops new connections from the `edge` subnet; on Docker
        Desktop the zero-egress claim rests on the network-off run plus host capture.
Reason: Tested 26 Nov on Docker Engine 29.10.0: a masquerade-off bridge keeps a default
        route and the host forwards un-NATed packets; only the DROP rule stopped them.
Affects: DOC2-overall §2.8; DOC3 compose files and `make private-up`; README.
```

**Open items**
- Open: whether the VLM route is enabled in `private` (needs the model's `mmproj` within VRAM and a 5-page VLM smoke test).
- Open: whether W2 ("private-native", no containers) is acceptable as the demo path if WSL 2 GPU passthrough fails on the team laptop; it is disclosed as weaker isolation.
- Open: gpt-oss-20b `response_format` support in the pinned llama.cpp build (only matters if the stretch candidate is needed; E9).
- Config without public default: PD-8 anomaly limits, INV-6 token length, PD-17 reserve, parity tolerances — all tuned on dev and recorded.

**Remaining [VERIFY] (genuinely needs the team laptop, not a public source)**
- None in the text. Two items are checked on the hardware by procedure rather than by a source: Docker Desktop GPU-PV on the specific laptop (W1 nbody test) and each candidate's tool-call `chat_format` (smoke step 3).

**LIT-QUESTION** (for the lead; Consensus not called): Measured accuracy/grounding gap between 7–14B 4–5-bit open-weight models and frontier models on PDF field extraction with span citations, and whether two-step extract-then-format beats one-step constrained decoding at that size (DOC1 prompt D). Partly answered by C14/C15/C19; the parity report is our own measurement.

### Revision log v1.1 (26–27 Nov 2026; also brings the doc to DOC2-overall v1.2)

**Changed and why**
- Header → v1.1, conforms to DOC2-overall v1.2.
- BYOK everywhere: removed Claude-family routing; `cloud` allowlist = BYOK endpoints + search/registry; parity compares local vs BYOK baseline (§S.1, §S.8, §S.6 ModelEntry `provider byok:<key>`, `base_url`, `api_key_env`).
- §S.2: `compare_runs` gains `comparison_kind` (console Compare view for cloud/private, agentic/pipeline, prompt/model versions), `bootstrap_resamples`, `output_format`; value fields `provider`, `chat_format`; example evidence `side: computed` (registry-conformant; was invented `runtime`); `run` carries CR-04 fields.
- §S.4: INV-6 reconciled with the v1.2 RunEvent/TraceBlob store; new INV-7 (no telemetry exporter), INV-8 (profile for new runs only); PD-8/16/17 thresholds marked Config with basis; new PD-21 (telemetry/Ollama cloud), PD-22 (`switch_profile` guard), PD-23 (console offline); RT-02/03/04 made concrete and verified; new RT-09 (console offline), RT-10 (edge DROP rule).
- §S.5: both Mermaid diagrams rewritten with quoted labels, explicit decision nodes and the `switch_profile` path; added "Console panel & observability (v1.2)".
- §S.6: ModelEntry alias `checker`; SmokeTestResult and ParityReport/ParityRow fully specified.
- §S.7: CR-04 fields, console in/out rows, POLICY_DECISION_NEEDED open item.
- §S.8: rewritten — per-alias BYOK/hybrid/private table (reviewer = different provider/family in cloud; `checker` row), per-step private routing, token/call estimates by size, latency targets with basis, cost.
- §S.9: E6/E8/E9/E14/E15 corrected from primary docs; E17–E22 added (Ollama 4096 default context, edge egress, KV quantization vs tool calling, verbalized confidence, Generic chat format, run-time `-hf` download).
- §S.10: red-team set extended to 24 cases; network-off procedure scripted; parity metrics with formulas, CI method, tolerances, and a JSON report format; A8/A9 note (C18 process metrics).
- §S.11: network design rewritten from an empirical test; candidate table with opened model cards, GGUF sizes and licences, VRAM-based selection; protocol made step-by-step with 60 runs per candidate and a report format; C14 number corrected (up to 59% at >64K tokens, not "23% at 128K"); C15/C19 rules; concrete pktmon/firewall/tcpdump commands; verified Windows/Linux GPU setup and Docker Desktop licence terms.
- §S.12: decisions updated; new data-source table (§S.12.1) and public repos/tools table (§S.12.2).
- §S.13: BYOK, network correction, confidence removal.

**[VERIFY] resolved (all 36 occurrences in v0.9):** PEP 578 event names (local test, CPython 3.13); RT-02 probe method; offline/telemetry env var names (HF, Next.js, Ollama); compose GPU syntax; internal-network port publishing (tested) and masquerade-off egress (tested: does not block); Docker Desktop offline behaviour and licence; WSL 2 GPU steps; NVIDIA Container Toolkit commands; DOCKER-USER with nftables (no such chain; own table); pktmon availability and commands; firewall logging commands; llama-server `response_format`/tools/`--jinja`/cache flags/`--cpu-moe`/`--n-cpu-moe`; gpt-oss harmony + grammar caveat; Ollama structured output, cloud-disable and context default; Gemma 4 12B size (7.66 GB Q4_K_M, replacing a secondary source); Ministral 3 licence/sizes (Apache 2.0); llama.cpp and Ollama licences (MIT); tcpdump licence (BSD-style); PEP 578 source.
**[VERIFY] remaining:** none (see the hardware-procedure note above). **[TODO]:** none before or after.

**Counterpart changes needed (for the lead to propagate)**
- DOC2-overall §2.8: CR-07 wording (masquerade-off is not an egress control; host DROP rule).
- DOC2-overall §2.13: CR-05 reason code; §2.14: CR-06 event fields/kinds.
- DOC2-overall §2.8 still says "(`deployment.check_profile`, `deployment.audit_run`)"; add `deployment.compare_runs` (already in the §2.13 naming table).
- All specialists' §S.11: bands must not use local verbalized confidence (C19) — most already avoid it; reviewer_challenger and lead_time_prediction should state it explicitly. Their schemas sent to the local model must pass the local-safe exporter (E6: integer-only min/max, no `anyOf` beside `properties`).
- DOC2-reviewer_challenger §S.8/§S.11: the `checker` alias (§S.6) and its weights licence.
- DOC2-vendor_prequalification §S.11 uses `not_assessed` + EGRESS_DENIED for live registry checks in private — consistent; no change.


### Revision log v1.1.1 (propagation, 27 Nov 2026)
- Header → Version 1.1.1 · 27 Nov 2026 · conforms to DOC2-overall v1.3.
- §2.15 A: `compare_runs` aligns findings by `subject_key` (new fixed input `align_on`; CR-overall-33); `per_item_agreement` defined on subject_key; example findings carry `subject_key`; DataClass ↔ `TraceBlob.data_class` mapping (price / vendor_confidential / system); EgressLog ↔ `FetchReceipt` join by request_id + payload_hash. No Region / equipment_class fields exist in this doc.
- §2.15 B: open items use `POLICY_DECISION_NEEDED` directly (interim HUMAN_LOOKUP_REQUIRED dropped; PD-4 now raises it for missing class-registry rows); §S.12.1 gains `storage_allowed` / `benchmark_allowed` columns (OFFLINE_SNAPSHOT entries follow `sources.yaml`; Brave transient, benchmark false).
- §2.15 C: console subsection uses the accepted event fields (`egress.decision` seq + row_hash + CR-06 fields; `deployment.posture_checked`, `deployment.audit_completed`; `run.started` profile fields; `control.requested/applied/rejected`); no `domain.private_deployment.*` events needed; Mermaid label updated.
- §2.15 D: `llm` = llama-server built with llguidance (CR-overall-13); Ollama dev-only; q8_0 KV cache (CR-overall-15) in the service flags, protocol and E19; E6 notes llguidance errors instead of skipping and the explicit `additionalProperties:false`; shortlist aligned with CR-overall-15 (matches; Granite 4.0-H-Tiny noted as a `small`-only screen); `checker` default MiniCheck-Flan-T5-Large (MIT), Granite Guardian TRIAL, Bespoke-MiniCheck-7B rejected (§S.8, §S.11.2, §S.12.2); locked-choices paragraph in §S.12 (openai SDK, LiteLLM ban, warcio snapshots, Phoenix dev-only, OTel off).
- Counterpart fix 3: RT-04 now carries the full telemetry-off list (HF, Phoenix, Langfuse, promptfoo, DeepEval, Next.js, Ollama; promptfoo/DeepEval names checked on vendor docs 27 Nov); new RT-11 weights-licence gate (CR-overall-03) and RT-12 LiteLLM supply-chain gate (CR-overall-10); PD-21 covers them; red-team RT-C25..C27 added (27 cases).
- Counterpart fix 1: §S.11.2 references CR-private_deployment-07 as applied in DOC2-overall §2.8.
- §2.15 E: suite-wide rules restated at the head of §S.11.4; local-safe schema profile per CR-overall-14 (adds `prefixItems`); reviewer row records deviations in `run.reviewer_same_family`.
- §S.14: CR-private_deployment-05/06/07 marked "Accepted in DOC2-overall v1.3 §2.15"; the `checker` open item closed.
- Remaining conflicts: none that need another doc edited. Note for the lead: §2.15 D lists Phoenix/Langfuse telemetry variables only by name; the exact Langfuse variable (`TELEMETRY_ENABLED`) was taken from §2.15 D, not re-checked on Langfuse docs.

---

## §S.15 — Sources

**Opened 26–27 Nov 2026 (v1.1 repair)**
- Docker Compose networks reference (`internal: true` = externally isolated): https://docs.docker.com/reference/compose-file/networks/
- Docker port publishing and gateway modes (127.0.0.1 binding; masquerade option): https://docs.docker.com/engine/network/port-publishing/
- Docker bridge driver options (`enable_ip_masquerade` default true): https://docs.docker.com/engine/network/drivers/bridge/
- Docker packet filtering and firewalls: https://docs.docker.com/engine/network/packet-filtering-firewalls/
- Docker with iptables (DOCKER-USER runs before Docker's chains): https://docs.docker.com/engine/network/firewall-iptables/
- Docker with nftables (no DOCKER-USER chain; experimental in 29.0): https://docs.docker.com/engine/network/firewall-nftables/
- Docker Engine 28 release notes (gateway mode `isolated` for internal networks): https://docs.docker.com/engine/release-notes/28/
- moby PR #47589 (internal-only containers: embedded DNS does not forward upstream): https://github.com/moby/moby/pull/47589
- moby issues #45610, #22054 (published-port exposure history): https://www.github.com/moby/moby/issues/45610 · https://www.github.com/moby/moby/issues/22054
- Docker Compose GPU support: https://docs.docker.com/compose/how-tos/gpu-support/
- Docker Desktop GPU support (WSL 2, GPU-PV, nbody test): https://docs.docker.com/desktop/features/gpu/
- Docker Desktop FAQ (offline use): https://docs.docker.com/desktop/troubleshoot-and-support/faqs/general/
- Docker Desktop settings (usage statistics, update checks, proxies): https://docs.docker.com/desktop/settings-and-maintenance/settings/
- Docker Desktop licence: https://docs.docker.com/subscription/desktop-license/
- NVIDIA Container Toolkit install guide: https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html
- Microsoft pktmon overview and syntax: https://learn.microsoft.com/en-us/windows-server/networking/technologies/pktmon/pktmon · https://learn.microsoft.com/en-us/windows-server/networking/technologies/pktmon/pktmon-syntax
- Microsoft Windows Firewall logging: https://learn.microsoft.com/en-us/windows/security/operating-system-security/network-security/windows-firewall/configure-logging
- llama.cpp server README (flags, response_format, tools, reasoning, metrics, --offline): https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md
- llama.cpp grammars README (JSON-schema limitations): https://raw.githubusercontent.com/ggml-org/llama.cpp/HEAD/grammars/README.md
- llama.cpp function-calling doc (--jinja, Generic fallback, KV quant caveat): https://github.com/ggml-org/llama.cpp/blob/master/docs/function-calling.md
- llama.cpp Docker images: https://github.com/ggml-org/llama.cpp/blob/master/docs/docker.md
- llama.cpp discussion #15341 (gpt-oss and grammar): https://github.com/ggml-org/llama.cpp/discussions/15341
- llama.cpp repo (MIT): https://github.com/ggml-org/llama.cpp · Ollama repo (MIT): https://github.com/ollama/ollama · tcpdump repo: https://github.com/the-tcpdump-group/tcpdump
- Ollama FAQ (OLLAMA_NO_CLOUD, 4096 default context, keep-alive, host): https://docs.ollama.com/faq · Ollama structured outputs: https://docs.ollama.com/capabilities/structured-outputs · Ollama cloud: https://docs.ollama.com/cloud
- Hugging Face Hub environment variables: https://huggingface.co/docs/huggingface_hub/package_reference/environment_variables
- Next.js telemetry: https://nextjs.org/telemetry
- Model cards / GGUF lists: https://huggingface.co/Qwen/Qwen3.5-9B · https://huggingface.co/unsloth/Qwen3.5-9B-GGUF/tree/main · https://huggingface.co/google/gemma-4-31B-it (Gemma 4 family table) · https://huggingface.co/bartowski/gemma-4-12B-it-GGUF · https://huggingface.co/mistralai/Ministral-3-14B-Instruct-2512 · https://huggingface.co/bartowski/mistralai_Ministral-3-14B-Instruct-2512-GGUF · https://huggingface.co/bartowski/mistralai_Ministral-3-8B-Instruct-2512-GGUF · https://huggingface.co/openai/gpt-oss-20b · https://huggingface.co/ggml-org/gpt-oss-20b-GGUF
- Mekala et al. 2025 abstract (8-bit ~0.8%; 4-bit up to 59% on >64K inputs): https://arxiv.org/abs/2505.20276

**Local tests (26 Nov, this session):** Docker Engine 29.10.0 on Linux, iptables backend — internal-network port publishing, masquerade-off egress, DOCKER-USER DROP rule, internal-network route/DNS (§S.11.2). CPython 3.13 audit-hook event names (§S.3).

**Literature (Consensus notes, `/home/claude/research/consensus/`)**
- C14: Mekala et al. 2025 — https://consensus.app/papers/details/w:1ea9ef96-cb7f-4303-9d6e-bc90b8019ac8/ ; Kurtic et al. 2025 — https://consensus.app/papers/details/w:381b9460-22ae-4c59-a5b5-93a68756519c/ ; Lee et al. 2025 — https://consensus.app/papers/details/w:3957118d-dad4-4077-bd9f-83a992d212a8/ ; Rababah et al. 2026 — https://consensus.app/papers/details/w:038dbf3e-072d-4fdd-87f0-7ac5dd104200/
- C15: JSONSchemaBench — https://consensus.app/papers/details/w:d64c5130-e581-4fad-9922-28c9e3392787/ ; Galeone et al. 2026 — https://consensus.app/papers/details/w:db601892-89df-4748-896d-03330318aa9d/ ; Constraint Tax (Ray 2026) — https://consensus.app/papers/details/w:fbf1a8b1-6ea6-4b21-95d8-046081c44e89/ ; schema-key wording (Le 2026) — https://consensus.app/papers/details/w:89afe2f8-a2ff-412f-bdc4-f8fe33156238/ ; Format Tax (Lee et al. 2026) — https://consensus.app/papers/details/w:52fd36f1-fc8a-4f2e-aadb-a069b58c1b53/ ; SOB (Singh et al. 2026) — https://consensus.app/papers/details/w:a296f792-0c53-492a-8de6-1ecb70b780ce/
- C19: MiniCheck (Tang et al. 2024) — https://consensus.app/papers/details/w:991ecd09-97df-46a1-986e-19f38a7a78c2/ ; Naik et al. 2026 — https://consensus.app/papers/details/w:2857a63a-a4f9-4fa7-88b6-30419c642b0a/ ; Qazi et al. 2026 — https://consensus.app/papers/details/w:63fda7cb-88dc-4088-b5a0-2fde64b2a8a9/
- C18 (A9 process metrics) and C10 (prompt injection) via the index `00_INDEX.md`.

**Team research:** G4 stream `/home/claude/research/streams/G4_docai_local_security.md` (L2 Qwen3.6-27B sizes, L8/L9/L12/L14, CI gates); synthesis `/home/claude/research/00_SYNTHESIS.md` §3.5, §3.9, §3.10, §6.

**v0.9 sources kept:** NYU Shanghai RITS note on Qwen 3.5 small models (https://rits.shanghai.nyu.edu/ai/qwen-3-5-small-models-9b-parameters-that-beat-120b/). The SpecPicks Gemma size estimate is dropped (replaced by the GGUF file list).

**Teammate designs and project docs:** `03_sohan_design_prequal_private_reviewer.txt` (Agent 2, PD-1..PD-12, G-1..G-5, worked example, red-team list); `04_sohan_earlier_draft.txt` §6; `02_arya_…` (OFFLINE_SNAPSHOT, MODEL_UNAVAILABLE); `01_yash_…` (private deployment rule); `CONSOLE_NOTE.md`; DOC1 v1.1 (F12, §1.5 bet D); DOC2-overall v1.2 (§2.2–§2.8, §2.13, §2.14).
