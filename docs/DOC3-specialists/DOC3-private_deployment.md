# DOC 3 — Private Deployment Gateway & Mode (`private_deployment`)

DOC 3 — Private Deployment · Version 1.0 · 28 Nov 2026 · conforms to DOC3-overall v1.0 and DOC2-private_deployment v1.1.1 · owner: Track A (Nilesh, Claude Code); domain input from Sohan (IT/security owner role, red-team cases, class registry, canaries)

Specialist id `private_deployment` · tool prefix `deployment.` · folder `src/amber/deployment/` (DOC3-overall §3.1 and §3.9; there is **no** `specialists/private_deployment/` folder: the specialist registers from `deployment/specialist.py`) · top-level infrastructure folder `deploy/` (compose files, Dockerfiles, host egress scripts) · MCP server `amber-deployment` · contract module `src/amber/core/contract/tasks/deployment.py` · rule pack `config/rulepacks/deployment.yaml` · panel `ui/src/panels/deployment/` · tier T3 (code only, no agent, no model in the control path).

Integration rulings applied (DOC3-overall, 27 Nov): **R1** contract module named by folder (`tasks/deployment.py`); **R2** no enum, finding statement or disclosure text uses "guaranteed", "approved", "secure", "compliant", "certified" or "air-gapped" (a CI lint covers the disclosure text too, §P.3.8); **R3** `DependsOn.kind="config"` is used for the profile file, class registry, manifests, secret patterns, canary set, rule pack and smoke protocol (§P.5); **R4** every finding has an outcome-free `SUBJECT_FAMILY` (§P.2.5), and `compare_runs` aligns on `subject_key` only, which makes `CR-DOC3-spec_submittal_compliance-03` (a second alignment key `pair_key`) unnecessary once compliance declares outcome-free families (§P.14 M-4); **R5** the locked `RunContext` attribute names are used and nothing else; **R6** n/a (no region field; DOC2 §S.14 v1.1.1 confirms none exists); **R7** not used: default one phase, one unit (the three tools are fixed code pipelines).

How to read this document. `§S.n` points to DOC2-private_deployment v1.1.1, `§2.n` to DOC2-overall v1.3, `§3.n` and `L-n` to DOC3-overall v1.0. Labels as in DOC2: **Sourced**, **Proposed**, **Config**, **Open**, **Hard gate**, **[VERIFY]**. Facts, assumptions and judgment are kept apart: `A-DP-n` are assumptions (listed in §P.14), `(estimate)` marks numbers without a source, and nothing here claims a measured number. Everything about the local model, latency and accuracy parity is a **plan**: the smoke test and the parity run have not been executed. This document contains no procurement content; the specialist never judges a vendor, bid, submittal or award.

## Table of Contents
- What this document adds to DOC3-overall §3.9
- §P.1 Module structure
- §P.2 Contract models (task + payloads)
- §P.3 Function and class design
- §P.4 Agent prompts
- §P.5 Data access
- §P.6 Error handling
- §P.7 Edge cases
- §P.8 Performance
- §P.9 Console panel
- §P.10 Generator families and eval hooks
- §P.11 Testing plan
- §P.12 Shared surfaces touched
- §P.13 Build order inside the specialist
- §P.14 Open questions and CRs (incl. Seam registry, Seam mismatches, API references checked)

---

## What this document adds to DOC3-overall §3.9

DOC3-overall §3.9 already defines the shared gateway: the module tree (`profile.py`, `egress.py`, `classify.py`, `redact.py`, `egress_log.py`, `audit.py`, `compare.py`, `posture/`), the egress invariant (no socket outside `core/fetch` or `core/llm`, both calling `egress.check()`), the `core/events` package, and the tests "network-off gate, EgressLog chain tamper test". This document does **not** redefine those. It adds the following and nothing more:

| Added here | Where | Why §3.9 does not already say it |
|---|---|---|
| Exact `egress.check()` input and output types (`CallIntent`, `Decision`), reason-code vocabulary, evaluation order of PD-1..PD-23, tiered fsync | §P.2.6, §P.3.3 | §3.9 shows a four-argument summary signature; the callers (`core/llm` Track A, `core/fetch` Track C) need one exact type |
| The three tools as a registered, code-only `Specialist` (`deployment/specialist.py`), their task models, 16 finding payloads, `SUBJECT_FAMILY`, confidence and status rules | §P.2, §P.3.9 | §3.9 lists `audit.py`/`compare.py` modules but not the tool surface |
| `GuardedClient` (httpx transport that checks every request including redirects), `call_context`, `socket_hook` (strict in `private`, observe elsewhere) | §P.3.2 | §3.9 states the invariant, not the mechanism |
| Egress policy: profile YAML schema, allowlist, class registry, manifests, hybrid redaction, `private_capabilities.yaml` | §P.2.3, §P.3.1 | §3.1 names `config/profiles/*.yaml` only |
| EgressLog durability, chain, JSONL mirror, `verify_chain`, audit join rules | §P.3.4, §P.3.6 | §3.9 names `egress_log.py` and the tamper test only |
| One-command deploy: `deploy/private.yml`, Dockerfiles, `make private-*` targets, host scripts, host-facts file, container self-probes | §P.1, §P.3.10 | §3.1 lists `deploy/` and `private-up` only |
| Local model serving: `llm` image (llama-server + llguidance), flags, readiness, weights check, `checker` service, CI gate for local-safe schemas | §P.3.11 | `core/llm/local_safe.py` and `checker.py` are in §3.7 (not redefined) |
| `deployment.compare_runs`: alignment on `subject_key` (R4), metrics, case-clustered bootstrap, PD-20, report format, disclosure lint; the `EvalCaseResult` file seam | §P.2.7, §P.3.8 | §3.9 lists `compare.py` only |
| Offline proof: `make private-proof`, capture parsers, `CaptureSummary`, cross-check in `audit_run` | §P.3.12 | §3.9 refers to "RT-10 procedure" |
| GPU smoke test and local model shortlist as a plan | §P.3.13 | §3.15 defers model choice to the smoke test |
| `admit_run`, `guard_envelope` (PD-1, PD-19, PD-20, E11) and the host-confirmed `switch_profile` (PD-22) | §P.3.7 | coordinator needs run-start and envelope hooks |

Sections where the template is mostly N/A for a code-only infrastructure specialist: **§P.4** (no agent prompts; only the smoke-test prompts exist), **§P.10** (families are red-team, canary, log-tamper and parity fixtures, not procurement documents), **§P.9** (no domain events; two core event kinds). They are kept and say so.

---

## §P.1 Module structure

For this specialist "module tree" means: the `deployment/` Python package, the `deploy/` infrastructure folder (compose, Dockerfiles, host scripts), the policy configuration, and the CLI. Single responsibility per item is stated.

```
src/amber/core/contract/tasks/
  deployment.py               # Track A. Task models (3 tools), enums, finding-type registry + payloads, SUBJECT_FAMILY,
                              #   CallIntent / Decision / PolicyClass (in-process seam types), AllowEntry, ModelEntry,
                              #   EgressManifest, ProfileView, HardwareProfile, CaptureSummary, ParityReport/ParityRow,
                              #   EvalCaseResult (inbound file seam), PolicyChangePayload. Contract only; no logic.

src/amber/core/store/
  schema_deployment.py        # EgressLog extra columns, SecurityEvent, DeploymentProfile, HardwareProfile,
                              #   SmokeTestResult, ParityReport, CaptureSummary tables (one Alembic revision; §P.5, §P.12)

src/amber/deployment/
  __init__.py                 # PUBLIC API (the only names core.* may import): check, call_context, get_http_client,
                              #   admit_run, guard_envelope, outcome_digest, install, ProfileView loaders.
                              #   Importing the package registers SPECIALIST (DeploymentSpecialist).
  specialist.py               # DeploymentSpecialist(BaseSpecialist): ToolEntry map (3 tools), empty ToolSet, hooks
                              #   pre_core / assemble. No policy logic here: it calls steps/.
  pipeline.py                 # PIPELINES: PipelineSpec per tool (fixed code steps; there is no agentic mode).
  steps/
    check_profile.py          # steps of deployment.check_profile (load, invariants, registry, posture, manifests)
    audit_run.py              # steps of deployment.audit_run (rows, chain, join, canary, secret, capture, anomaly)
    compare_runs.py           # steps of deployment.compare_runs (load, align, metrics, bootstrap, flags, report)
  models.py                   # internal (non-contract) types: PostureResult, AuditContext, RunWindow, Hit, CaseAgg, ...
  config.py                   # ProfileFile (YAML schema), DeploymentRulePack loader, secret patterns, canary set,
                              #   class registry, private_capabilities; config hash helpers (frozen, hashed).
  ids.py                      # constants: PD_1..PD_23, INV_1..INV_8, RT_01..RT_12, DecisionReason, VF_* value fields,
                              #   run_key(), subject-ID tuples (subject_ids_for)
  profile.py                  # (§3.9) load + hash profile; ProfileView builder; approval check of decision_refs (RT-01)
  manifest.py                 # EgressManifest loader/registry from config/egress_manifests/*.yaml; manifest hash
  egress.py                   # (§3.9) EgressGuard + module-level check(); evaluation order of PD rules; rate limiter
  classify.py                 # (§3.9) classify(field_paths, doc_types) -> Classification (DataClass + PolicyClass)
  redact.py                   # (§3.9) hybrid-only redaction by policy table; redaction_map_hash
  egress_log.py               # (§3.9) ChainWriter (JSONL commit point + DB enqueue), verify_chain, mirror compare
  scan.py                     # OutputScanner: canaries, secret patterns, INV-6 long-token rule, PD-12 instruction flag
  guard/
    client.py                 # get_http_client(caller, purpose) -> GuardedClient (httpx AsyncClient + GuardedTransport)
    context.py                # call_context(...) contextvar carrying CallIntent fields; no context => deny (PD-1)
    socket_hook.py            # sys.addaudithook policy: strict (private) | observe (cloud, hybrid)
  admission.py                # admit_run(request, ...) (PD-1, profile mismatch E11, PD-20 capability list, posture
                              #   freshness); guard_envelope(envelope) (PD-19, PD-7 scan on envelope); profile_switch
  profile_switch.py           # validate_switch(target, confirmation, actor) -> SwitchVerdict (PD-22); host request file
  rules/
    pd.py                     # PD-1..PD-23 as functions (id, trigger, effect); RULEPACK (implements core RulePack)
    invariants.py             # INV-1..INV-8 static checks over a ProfileFile
  posture/
    runner.py                 # run_runtime_checks(profile, include) -> list[PostureResult]; emits posture events
    rt01_profile.py  rt02_route.py  rt03_dns.py  rt04_env.py  rt05_weights.py  rt06_snapshot.py
    rt07_ports.py  rt08_gpu.py  rt09_console_offline.py  rt10_edge_drop.py  rt11_licence.py  rt12_litellm.py
    hostfacts.py              # reads /run/hostfacts/*.json (written by deploy/ host scripts); freshness rule
    probes.py                 # reads /run/probes/<service>.json (container self-probe results); writes api's own
  audit.py                    # (§3.9) audit_run orchestration helpers used by steps/audit_run.py
  compare/
    sources.py                # EvalResultSource Protocol + JsonlEvalResultSource (reads eval harness output)
    align.py                  # align_by_subject_key(), outcome_digest(), item_right()
    metrics.py                # one pure function per ParityMetric (per-case aggregates)
    bootstrap.py              # case-clustered paired bootstrap over per-case aggregates (uses core.domain.stats)
    tolerances.py             # flag rules, PD-20
    report.py                 # ParityReport -> JSON + Markdown; disclosure text builder + lint
  proof/
    capture.py                # tcpdump / pktmon / nft-log parsers -> CaptureSummary
    netoff.py                 # driver of `make private-proof` (steps 1-6 of DOC2 §S.10.2)
  smoke/
    protocol.py               # SmokeProtocol model (YAML) + protocol hash
    runner.py                 # context ladder, template check, cases x variants x repeats, scoring
    decide.py                 # pure decision rule (eligibility, ranking, variant, fallback)
    report.py                 # reports/smoke_<date>.md + JSON
    server.py                 # starts/stops a candidate llama-server container from a compose override
    prompts/                  # smoke_step1_extract_v1.md, smoke_step2_format_v1.md (+ local-safe schema)
  local/
    serving.py                # LlmServing: wait_ready(), props(), chat_format, weights hash vs registry, ctx check
    checker_service.py        # the `checker` CPU HTTP service (MiniCheck wrapper) baked into its image
  events.py                   # emit helpers: egress.decision, deployment.posture_checked, deployment.audit_completed
  findings.py                 # FindingFactory: one function per finding type -> (Finding, payload) (values[] and payload
                              #   from one dict; subject_key via core ids)
  open_items.py               # POLICY_DECISION_NEEDED builders (+ answer_schema constants); never raw content
  confidence.py               # code-only Confidence (kind extraction; method per step)
  status.py                   # decide_envelope_status(...) pure
  cli.py                      # `amber-deploy` (argparse): check | audit | compare | smoke | proof | approve | verify-log
                              #   | hostfacts | gates. Not an MCP tool; the only path that writes policy_change decisions

deploy/                       # top-level (DOC3-overall §3.1); infrastructure, no Python logic of the suite
  compose.yml                 # cloud / hybrid / dev stack (api, ui, parser; optional dev-only Ollama profile)
  private.yml                 # THE one-command private stack: llm, parser, api, ui, checker (networks core + edge)
  .env.example                # AMBER_HOME, AMBER_EDGE_SUBNET, AMBER_CORE_SUBNET, MODEL_FILE, MODEL_SHA256, CTX_TOKENS
  images/
    Dockerfile.api  Dockerfile.parser  Dockerfile.ui  Dockerfile.checker
    Dockerfile.llm            # multi-stage: builder (CUDA devel + Rust + cmake -DLLAMA_LLGUIDANCE=ON) -> runtime
    llm-entrypoint.sh         # verifies sha256 of the GGUF against env, writes probe file, execs llama-server
    probe.sh                  # container self-probe loop (route table, doc-IP connect, DNS) for llm/parser/checker
  egress/
    edge_rule.sh              # install | remove | status for the Linux host DROP rule (iptables or nftables)
    edge_drop.nft             # own nftables table template (used when the Docker nftables backend is active)
    hostfacts.sh              # writes ${AMBER_HOME}/hostfacts/{edge_rule,compose_ps,runtime}.json (Linux)
  host/
    private-up.sh  private-down.sh  private-check.sh  switch-profile.sh        # Linux/macOS-style shells
    private-up.ps1 private-down.ps1 private-check.ps1 switch-profile.ps1       # Windows (Docker Desktop, W1)
  proof/
    capture_linux.sh          # tcpdump capture of the run window + nft/iptables LOG counters
    capture_windows.ps1       # pktmon + Windows Defender Firewall logging
  weights/
    fetch_weights.py          # connected host only; huggingface_hub download pinned by repo revision; writes sha256

config/
  profiles/{cloud,hybrid,private}.yaml             # (§3.1) content owned here; schema = ProfileFile (§P.2.3)
  profiles/private_native.yaml                     # W2 variant (kind private, runtime native); open question Q-DP-2
  deployment/class_registry.yaml                   # field_path -> PolicyClass (+ TraceBlob DataClass mapping); Sohan fills
  deployment/secret_patterns.yaml                  # PD-7 patterns (Config); Sohan supplies
  deployment/canaries/SYN-CANARY-01.yaml           # canary strings per project/bidder (synthetic); Sohan supplies
  deployment/hybrid_redaction.yaml                 # Sohan's table for PD-18 (hybrid only)
  deployment/private_capabilities.yaml             # PD-20: specialist/tool -> validated | not_validated (human edited)
  deployment/smoke_candidates.yaml                 # shortlist registry entries (HF repo, file, revision, sha256, licence)
  egress_manifests/<specialist_id>.yaml            # 9 specialists + coordinator + eval + deployment (owned per track)
  rulepacks/deployment.yaml                        # PD-8/16/17 limits, tolerances, windows; every value cites basis or "tune on dev"
  models.yaml                                      # (A) private block + checker alias values supplied here (§P.3.11)

eval/smoke/protocol.yaml                            # pre-registered smoke protocol; hash committed before first run (DOC2 §S.11.3)
eval/smoke/cases/                                   # 10 frozen dev cases (by hash), 2+ unanswerable
eval/scorers/deployment.py                          # §P.10
eval/parity_recompute.py                            # independent recompute of parity rows (shares no code with compare/)
ui/src/panels/deployment/
  DeploymentPanel.tsx         # composes the elements of §P.9 on route /deployment
  ProfileHeader.tsx  AllowlistTable.tsx  DecisionStream.tsx  DenialsChart.tsx  HashChainVerify.tsx
  PostureChecklist.tsx  ProofCard.tsx  SecurityEvents.tsx  selectors.ts (pure: envelope/events -> view rows; no maths)
ui/src/panels/deployment/compare/   # CompareView.tsx  AgreementMatrix.tsx  LatencyBoxes.tsx  ParityTable.tsx
generator/families/deployment/                      # §P.10
tests/{unit,contract,integration,gates,redteam}/deployment/                 # §P.11
Makefile                                            # targets: private-build private-up private-down private-check
                                                    #   private-proof private-smoke private-parity private-egress-rule
                                                    #   redteam gates (names fixed in §P.3.10)
```

Single-responsibility notes:
- `egress.py` decides; `egress_log.py` records; `guard/client.py` enforces at the HTTP edge; `guard/socket_hook.py` is the bypass catcher; none of them calls another's internals except through the functions named in §P.3.
- `specialist.py` orchestrates the three tools and never computes: every number comes from `compare/`, `audit.py`, `posture/` or `rules/`.
- `findings.py` is the only place that builds `Finding` objects, so `values[]`, `payload`, `subject_key` and `finding_id` agree.
- `config.py` is the only module that parses policy YAML. A policy file is never written by any module in `deployment/` except `cli.py approve`, which writes a `HumanDecision` row, not the YAML (§P.3.1).
- No module in `deployment/` imports `amber.specialists.*` (import-linter). `core.llm`, `core.fetch`, `core.wiring`, `core.coordinator` and `eval` may import **only the names exported by `amber/deployment/__init__.py`**; specialists import nothing from `amber.deployment` (§3.1 rule), and reach the gateway only through `ctx.llm` and `ctx.fetch`.
- `deploy/` contains no logic that decides policy: scripts install a rule, start a stack and write facts; every decision stays in Python.

---

## §P.2 Contract models (task + payloads)

All models live in `src/amber/core/contract/tasks/deployment.py`. Inputs subclass `StrictModel` (`extra="forbid"`, frozen); outputs and payloads subclass `OpenModel`. Shared types come from `amber.core.contract` (`Finding`, `Evidence`, `Confidence`, `Status`, `Severity`, `SpecialistId`, `SubjectKey`, `ModelRuntime`, …) and are never redefined. Field names and enums match DOC2 §S.2 and §S.6; where DOC2's own example breaks a locked type the difference is listed in §P.14 (M-2, M-3). There is **no handoff** in or out of this specialist (DOC2 §S.7: "never calls other specialists"; it never emits `handoff_requests`); the seams are tool calls, in-process library calls, files and events, and are restated in §P.2.8 with ids `DP-S-n`.

### P.2.1 Enums and literals

```python
# src/amber/core/contract/tasks/deployment.py
from __future__ import annotations
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal
from pydantic import Field, model_validator
from amber.core.contract.base import StrictModel, OpenModel, SpecialistId, SubjectKey
from amber.core.contract.registries import ErrorCode            # EGRESS_DENIED, POLICY_BLOCKED, MODEL_UNAVAILABLE, AUDIT_UNAVAILABLE, ...

SPECIALIST_ID: Literal["private_deployment"] = "private_deployment"
TOOL_PREFIX = "deployment."

Sha256 = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
ProfileKind = Literal["cloud", "hybrid", "private"]
ProfileId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,31}$")]       # "cloud" | "hybrid" | "private" | "private_native"
Runtime = Literal["docker_desktop_wsl2", "docker_linux_nvidia_ctk", "native"]      # DOC2 §S.6 HardwareProfile.runtime
WebMode = Literal["ONLINE", "OFFLINE_SNAPSHOT", "OFFLINE_SNAPSHOT_ONLY"]            # DOC2 §S.6 (semantics in §P.3.1)
RoleAlias = Literal["small", "mid", "strong", "reviewer", "vlm", "checker"]         # locked role aliases (§3.7)
CallKind = Literal["model", "fetch", "search", "registry", "ocr", "socket"]
CallerId = SpecialistId | Literal["coordinator", "eval", "deployment", "ingest"]    # manifests exist for all of these
CallChannel = Literal["core.llm", "core.fetch", "core.ingest", "guarded_client", "socket_hook"]
DestinationClass = Literal["local", "external"]
EgressDecision = Literal["allow", "redact", "block"]                                 # redact legal only in hybrid
AllowKind = Literal["model", "fetch", "search", "registry_api", "ocr", "other"]
PolicyClass = Literal["public", "internal", "confidential", "unclassified"]          # DOC2 "DataClass"; renamed: DataClass is the locked TraceBlob type
EntryClass = Literal["public", "internal", "confidential"]                           # an AllowEntry / manifest ceiling (never "unclassified")
TraceDataClass = Literal["public", "internal", "price", "vendor_confidential", "system"]   # = locked core DataClass, restated for mapping only
PostureResultCode = Literal["pass", "fail", "skipped"]
ComparisonKind = Literal["cloud_vs_private", "agentic_vs_pipeline", "prompt_versions", "model_versions"]
LatencyScope = Literal["per_llm_call", "per_specialist_run", "end_to_end"]
OutputFormat = Literal["json", "md", "both"]
CaptureTool = Literal["tcpdump", "nft_log", "pktmon", "wf_log"]
RefSha = Annotated[str, Field(pattern=r"^(capture:[A-Za-z0-9_-]{1,64}|sha256:[0-9a-f]{64})$")]   # no filesystem paths from callers

class DecisionReason(StrEnum):          # EgressLog.reason_code and Decision.reason_code (closed list)
    OK_LOCAL = "OK_LOCAL"; OK_ALLOWLISTED = "OK_ALLOWLISTED"; OK_REDACTED = "OK_REDACTED"
    CALLER_UNKNOWN = "CALLER_UNKNOWN"; PROJECT_MISMATCH = "PROJECT_MISMATCH"; NO_CALL_CONTEXT = "NO_CALL_CONTEXT"
    NOT_IN_MANIFEST = "NOT_IN_MANIFEST"; NOT_ON_ALLOWLIST = "NOT_ON_ALLOWLIST"; ENTRY_EXPIRED = "ENTRY_EXPIRED"
    CLASS_EXCEEDS_ENTRY = "CLASS_EXCEEDS_ENTRY"; UNCLASSIFIED_FIELD = "UNCLASSIFIED_FIELD"
    NEW_ENDPOINT = "NEW_ENDPOINT"; MODEL_NOT_REGISTERED = "MODEL_NOT_REGISTERED"
    WEIGHTS_HASH_MISMATCH = "WEIGHTS_HASH_MISMATCH"; MODEL_UNHEALTHY = "MODEL_UNHEALTHY"
    CONTEXT_LIMIT = "CONTEXT_LIMIT"; CALLER_RESTRICTED = "CALLER_RESTRICTED"
    SECRET_IN_PAYLOAD = "SECRET_IN_PAYLOAD"; AUDIT_UNAVAILABLE = "AUDIT_UNAVAILABLE"
    PROFILE_MISMATCH = "PROFILE_MISMATCH"; UNGUARDED_SOCKET = "UNGUARDED_SOCKET"
    CAPABILITY_NOT_VALIDATED = "CAPABILITY_NOT_VALIDATED"; WEB_MODE_FORBIDDEN = "WEB_MODE_FORBIDDEN"

DECISION_ERROR_CODE: dict[DecisionReason, ErrorCode | None] = {   # the code the CALLER puts in errors[] (DOC2 §S.7)
    DecisionReason.OK_LOCAL: None, DecisionReason.OK_ALLOWLISTED: None, DecisionReason.OK_REDACTED: None,
    DecisionReason.CALLER_UNKNOWN: "POLICY_BLOCKED", DecisionReason.PROJECT_MISMATCH: "POLICY_BLOCKED",
    DecisionReason.NO_CALL_CONTEXT: "POLICY_BLOCKED", DecisionReason.NOT_IN_MANIFEST: "EGRESS_DENIED",
    DecisionReason.NOT_ON_ALLOWLIST: "EGRESS_DENIED", DecisionReason.ENTRY_EXPIRED: "EGRESS_DENIED",
    DecisionReason.CLASS_EXCEEDS_ENTRY: "EGRESS_DENIED", DecisionReason.UNCLASSIFIED_FIELD: "EGRESS_DENIED",
    DecisionReason.NEW_ENDPOINT: "EGRESS_DENIED", DecisionReason.MODEL_NOT_REGISTERED: "POLICY_BLOCKED",
    DecisionReason.WEIGHTS_HASH_MISMATCH: "POLICY_BLOCKED", DecisionReason.MODEL_UNHEALTHY: "MODEL_UNAVAILABLE",
    DecisionReason.CONTEXT_LIMIT: "INSUFFICIENT_EVIDENCE",          # status abstained, message "context_limit" (PD-17)
    DecisionReason.CALLER_RESTRICTED: "POLICY_BLOCKED", DecisionReason.SECRET_IN_PAYLOAD: "POLICY_BLOCKED",
    DecisionReason.AUDIT_UNAVAILABLE: "AUDIT_UNAVAILABLE", DecisionReason.PROFILE_MISMATCH: "POLICY_BLOCKED",
    DecisionReason.UNGUARDED_SOCKET: "EGRESS_DENIED", DecisionReason.CAPABILITY_NOT_VALIDATED: "POLICY_BLOCKED",
    DecisionReason.WEB_MODE_FORBIDDEN: "POLICY_BLOCKED"}

DeploymentFindingType = Literal[       # §S.2 complete list (16)
    "profile_active", "profile_invalid", "runtime_posture_check", "manifest_undeclared_call", "egress_blocked",
    "egress_allowed", "redaction_applied", "model_registry_mismatch", "model_unavailable_event", "audit_log_gap",
    "canary_detected", "secret_pattern_detected", "capture_discrepancy", "anomaly_flag", "parity_metric", "parity_gap"]

DEPLOYMENT_DEFAULT_SEVERITY: dict[str, Literal["info", "review", "blocking"]] = {
    "profile_active": "info", "profile_invalid": "blocking", "runtime_posture_check": "info",   # fail -> blocking (findings.severity_for)
    "manifest_undeclared_call": "blocking", "egress_blocked": "review", "egress_allowed": "info",
    "redaction_applied": "info", "model_registry_mismatch": "blocking", "model_unavailable_event": "review",
    "audit_log_gap": "blocking", "canary_detected": "blocking", "secret_pattern_detected": "blocking",
    "capture_discrepancy": "blocking", "anomaly_flag": "review", "parity_metric": "info",
    "parity_gap": "review"}                                                                       # blocking when PD-20 fires

ParityMetric = Literal[
    "per_field_accuracy", "hallucinated_field_rate", "per_item_agreement", "agreement_2x2",
    "abstention_rate_answerable", "abstention_rate_unanswerable", "dangerous_error_rate", "unsupported_claim_rate",
    "verifier_pass_rate", "json_valid_first_try", "json_valid_after_repair", "wrong_valid_schema_rate", "pass3_rate",
    "latency_p50_ms", "latency_p95_ms", "tokens_per_s", "vram_peak_mb", "ctx_tokens",
    "tool_calls_per_item", "repairs_per_item", "budget_tokens_used", "cost_estimate_usd"]    # last four: process metrics, agentic_vs_pipeline only (C18)
PROCESS_METRICS: frozenset[str] = frozenset({"tool_calls_per_item", "repairs_per_item", "budget_tokens_used", "cost_estimate_usd"})
```

No enum value expresses "secure", "compliant", "approved", "certified", "air-gapped" or "guaranteed" (the §3.2 approval-vocabulary test scans this module). `check_profile` with zero blocking findings has status `complete` and the summary "No violations found in the N checks run".

### P.2.2 Task models (one per tool)

```python
class RunRef(StrictModel):                       # exactly one of three
    request_id: str | None = None
    correlation_id: str | None = None
    eval_run_id: str | None = None
    @model_validator(mode="after")
    def _one(self) -> "RunRef":
        if sum(x is not None for x in (self.request_id, self.correlation_id, self.eval_run_id)) != 1:
            raise ValueError("run_ref needs exactly one of request_id, correlation_id, eval_run_id")
        return self

class TimeWindow(StrictModel):                   # ISO-8601 UTC; defaults to the run's own start/end
    start: datetime
    end: datetime
    @model_validator(mode="after")
    def _ordered(self) -> "TimeWindow":
        if self.end <= self.start: raise ValueError("end must be after start")
        return self

class CheckProfileTask(StrictModel):             # deployment.check_profile
    profile_id: ProfileId | None = None          # default = active profile; another id is REPORTED only, never activated
    include_runtime_checks: bool = True          # RT-01..RT-12 (private) / the applicable subset (cloud, hybrid)
    specialists: list[SpecialistId] | None = Field(default=None, max_length=9)   # restrict the manifest report

class AuditRunTask(StrictModel):                 # deployment.audit_run
    run_ref: RunRef
    canary_set_id: str | None = Field(default=None, pattern=r"^SYN-CANARY-[0-9A-Za-z_-]{1,32}$|^CANARY-[0-9A-Za-z_-]{1,32}$")
    capture_ref: RefSha | None = None            # CaptureSummary id or file hash registered by `make private-proof`; never a path
    time_window: TimeWindow | None = None

class CompareRunsTask(StrictModel):              # deployment.compare_runs
    comparison_kind: ComparisonKind = "cloud_vs_private"
    baseline_eval_run_id: str | None = None      # eval-run pair (normal path) ...
    candidate_eval_run_id: str | None = None
    baseline_run_id: str | None = None           # ... or a single run pair (console Compare view, DOC2 §S.2)
    candidate_run_id: str | None = None
    case_set_hash: Sha256 | None = None          # required for the eval-run pair; run pairs use the input fingerprint
    specialists: list[SpecialistId] | None = Field(default=None, max_length=9)   # default: all present in both runs
    latency_scope: list[LatencyScope] = Field(default_factory=lambda: ["per_llm_call", "per_specialist_run", "end_to_end"], min_length=1)
    align_on: Literal["subject_key"] = "subject_key"   # fixed (CR-overall-33; ruling R4); no other value is accepted
    bootstrap_resamples: int = Field(default=2000, ge=200, le=20000)
    output_format: OutputFormat = "both"
    @model_validator(mode="after")
    def _pair(self) -> "CompareRunsTask":
        eval_pair = self.baseline_eval_run_id is not None and self.candidate_eval_run_id is not None
        run_pair = self.baseline_run_id is not None and self.candidate_run_id is not None
        if eval_pair == run_pair:
            raise ValueError("give exactly one pair: (baseline_eval_run_id, candidate_eval_run_id) or (baseline_run_id, candidate_run_id)")
        if eval_pair and self.case_set_hash is None:
            raise ValueError("case_set_hash is required for an eval-run pair")
        return self
```

Notes:
- `access` is an envelope field (L-6), set by the coordinator only. The shell forces `price_view=False` for all three tools (§P.5): audit and compare never read price values, only hashes, counts, subject keys and scorer booleans.
- `profile_id` is validated against `config/profiles/*.yaml` at the server boundary (unknown → `SCHEMA_INVALID`, `field="/task/profile_id"`).
- `capture_ref` and `run_ref` are caller-supplied *references*, never filesystem paths or document text (the never-take-a-target-from-text rule of §3.6).
- DOC2 names the optional single-pair fields `baseline_run_id` / `candidate_run_id`; this model makes both pair forms explicit and mutually exclusive (no new semantics).

### P.2.3 Policy models (restated; used by findings, the console and the profile loader)

```python
class AllowEntry(StrictModel):                    # DOC2 §S.6
    entry_id: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{1,63}$")
    kind: AllowKind
    host: str                                      # DNS name or literal IP; no wildcards (v1)
    port: int = Field(ge=1, le=65535)
    path_prefix: str | None = None
    max_class: EntryClass
    expires_at: datetime | None = None
    decision_ref: str                              # HumanDecision id (kind policy_change); RT-01 resolves it

class ModelEntry(StrictModel):                     # DOC2 §S.6 (+ validators)
    alias: RoleAlias
    location: Literal["LOCAL", "CLOUD"]
    provider: str = Field(pattern=r"^(byok:[a-z0-9_]{1,32}|llamacpp|ollama|minicheck)$")
    base_url: str                                  # BYOK: must match an AllowEntry; LOCAL: http://llm:8080/v1 | http://checker:8081
    api_key_env: str | None = None                 # name of an env var; never a key (BYOK only)
    model_id: str
    file_name: str | None = None
    weights_sha256: Sha256 | None = None
    quant: str | None = None
    ctx_tokens: int = Field(ge=512)                # configured context (PD-17 uses THIS, never the advertised maximum)
    server_version: str | None = None
    chat_format: str | None = None                 # as reported by llama-server /props; "Generic" is a smoke-test red flag
    source_repo: str | None = None
    source_revision: str | None = None
    licence: str                                   # RT-11: mandatory; rejected list enforced in CI
    decision_ref: str
    @model_validator(mode="after")
    def _consistent(self) -> "ModelEntry":
        if self.location == "LOCAL":
            if self.weights_sha256 is None: raise ValueError("LOCAL entries need weights_sha256 (PD-14)")
            if self.api_key_env is not None: raise ValueError("LOCAL entries carry no api_key_env")
        else:
            if self.api_key_env is None: raise ValueError("CLOUD entries need api_key_env (BYOK)")
            if self.weights_sha256 is not None: raise ValueError("CLOUD entries carry no weights_sha256")
        return self

class ManifestEntry(StrictModel):                  # one declared outbound purpose of one caller
    kind: Literal["model", "fetch", "search", "registry", "ocr"]
    purpose: str = Field(pattern=r"^[a-z0-9_]+\.[a-z0-9_.]+$")        # e.g. "llm.chat", "fetch.page", "registry.live_lookup"
    destination_ref: str                           # AllowEntry.entry_id | "local:llm" | "local:parser" | "local:checker"
    max_class: EntryClass
    fields_sent: list[str] = Field(max_length=200)  # field paths; a trailing ".*" allows a subtree

class EgressManifest(StrictModel):                 # DOC2 §S.6; file config/egress_manifests/<caller>.yaml
    specialist_id: CallerId
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    entries: list[ManifestEntry]

class ProfileView(StrictModel):                    # RunContext.profile (L-10): read-only view built by profile.py
    id: ProfileId
    hash: Sha256
    kind: ProfileKind
    version: int
    location_policy: Literal["LOCAL_ONLY", "CLOUD_ALLOWED", "HYBRID"]     # private = LOCAL_ONLY (compliance reads this)
    web_mode: WebMode
    max_budgets: dict[Literal["small", "medium", "large"], "BudgetCaps"]
    handoff_gate: Literal["auto", "operator"]
    max_parallel_units: int = Field(ge=1, le=16)                          # read by compliance and prequal (R7)
    max_context: int | None = None                                        # ctx_tokens_configured of the LOCAL llm entry (private); None in cloud; read by product_discovery, reviewer (PD-17)
    flags: dict[str, bool | int | str] = Field(default_factory=dict)     # registered keys: "eval_mode" (bool), "reviewer.enabled" (bool), "tool_calls" ("native"|"json_action")
    specialists: dict[str, dict[str, bool | int | str]] = Field(default_factory=dict)   # per-specialist switches, e.g. specialists.schedule_risk.link_mode (read by schedule_risk DOC3)

class BudgetCaps(StrictModel):
    tools: int = Field(ge=1); tokens: int = Field(ge=1); cost_usd: Decimal | None = Field(default=None, ge=0); wall_ms: int = Field(ge=1)

class HardwareProfile(OpenModel):                  # DOC2 §S.6
    hw_id: str; os: str; os_build: str | None = None; gpu_name: str | None = None; vram_total_mb: int | None = None
    driver_version: str | None = None; cuda_version: str | None = None; cpu: str; ram_gb: int
    runtime: Runtime; docker_version: str | None = None
    notes: list[str] = Field(default_factory=list)  # E14: Docker Desktop statistics/update settings acknowledged off

class CaptureSummary(OpenModel):                   # DOC2 §S.6 (+ host_background_packets, compose_cidrs)
    capture_id: str; host_os: str; tool: CaptureTool
    window_start: datetime; window_end: datetime
    interfaces: list[str]; filter: str
    compose_cidrs: list[str]                       # source ranges that count (compose subnets / Docker VM adapter)
    non_local_packets: int = Field(ge=0)           # destination outside local ranges AND source in compose_cidrs
    host_background_packets: int = Field(ge=0)     # listed separately; host OS traffic; never fails the run (DOC2 §S.11.5)
    edge_drop_counter: int | None = None           # DOCKER-USER / nft counter delta over the window (Linux)
    file_sha256: Sha256
```

`ProfileView` field names are proposed to the integration owner as part of L-10 in `CR-DOC3-private_deployment-02` (seven DOC3s already read `profile.max_parallel_units`; others read `location_policy`, `max_context`, `flags["eval_mode"]` and `specialists.<id>.<key>`).

### P.2.4 Value-field names and finding payload models

`findings[].values[].field` uses exactly the DOC2 §S.2 names, as constants in `deployment/ids.py`:

```python
# src/amber/deployment/ids.py (excerpt)
VF_PROFILE_ID = "profile_id"; VF_PROFILE_HASH = "profile_hash"; VF_ALLOWLIST_COUNT = "allowlist_count"
VF_ALLOWLIST_ENTRIES = "allowlist_entries"; VF_MODEL_ALIAS = "model_alias"; VF_PROVIDER = "provider"
VF_MODEL_ID = "model_id"; VF_WEIGHTS_SHA256 = "weights_sha256"; VF_QUANT = "quant"; VF_SERVER = "server"
VF_SERVER_VERSION = "server_version"; VF_CHAT_FORMAT = "chat_format"; VF_GPU_NAME = "gpu_name"
VF_VRAM_TOTAL_MB = "vram_total_mb"; VF_VRAM_PEAK_MB = "vram_peak_mb"; VF_CTX_TOKENS = "ctx_tokens_configured"
VF_CALLS_TOTAL = "calls_total"; VF_CALLS_BLOCKED = "calls_blocked"; VF_CALLS_ALLOWED_EXT = "calls_allowed_external"
VF_NON_LOCAL_PACKETS = "non_local_packets"; VF_LOG_ROWS = "log_rows"; VF_CHAIN_OK = "log_hash_chain_ok"
VF_METRIC = "metric"; VF_BASELINE = "baseline_value"; VF_CANDIDATE = "candidate_value"; VF_DELTA = "delta"
VF_TOLERANCE = "tolerance"; VF_N_ITEMS = "n_items"; VF_LAT_P50 = "latency_p50_ms"; VF_LAT_P95 = "latency_p95_ms"
```

`Value.status` (L-5) is `ok` for every value read from a log row, file or capture; `missing` for a value the check could not obtain (e.g. a skipped RT check, a missing capture); `stale` for host facts older than the freshness window; `conflicting` when the log and the host capture disagree. Findings never carry a secret, a canary string, a prompt, a completion or a document quote: only ids, hashes, counts, enums and hostnames.

```python
class _Payload(OpenModel):                         # every payload carries the run or profile it speaks about
    run_key: str | None = None                     # ids.run_key(): "corr:<id>" | "req:<id>" | "eval:<id>"
    profile_id: ProfileId | None = None
    profile_hash: Sha256 | None = None

class ModelEntryView(OpenModel):                   # what the console shows; no api_key_env, no base_url path
    alias: RoleAlias; location: Literal["LOCAL", "CLOUD"]; provider: str; model_id: str
    weights_sha256: Sha256 | None = None; quant: str | None = None; ctx_tokens_configured: int
    server_version: str | None = None; chat_format: str | None = None; licence: str

class ProfileActivePayload(_Payload):
    profile_kind: ProfileKind; version: int; web_mode: WebMode; compose_file: str | None = None
    allowlist_count: int; allowlist_entries: list[AllowEntry]
    model_registry: list[ModelEntryView]; class_registry_version: str
    manifest_hashes: dict[str, Sha256]             # specialist_id -> manifest hash (requested subset)
    hardware: HardwareProfile | None = None

class ProfileInvalidPayload(_Payload):
    violation_code: str                            # "INV-1".."INV-8" | "RT-02".. | "PD-14" | "PD-15" | "PD-21" | "SCHEMA"
    field_path: str | None = None                  # JSON pointer into the profile file
    detail_code: str                               # enumerated machine code, e.g. "private_allowlist_not_empty"

class RuntimePostureCheckPayload(_Payload):
    check_id: str = Field(pattern=r"^RT-(0[1-9]|1[0-2])$")
    result: PostureResultCode
    skipped_reason: Literal["not_private_profile", "docker_desktop", "native_runtime", "tool_absent", "no_gpu_expected"] | None = None
    evidence_kind: Literal["system_config", "system_log", "host_capture"]
    observed: dict[str, str | int | bool] = Field(default_factory=dict)   # non-secret facts (counts, ports, versions)
    fresh_until: datetime | None = None            # host facts and probes carry a freshness window

class ManifestUndeclaredCallPayload(_Payload):
    caller: str; call_kind: CallKind; destination: str; count: int; first_seq: int; last_seq: int
    rule_id: Literal["PD-2", "PD-6"]

class EgressBlockedPayload(_Payload):
    caller: str; call_kind: CallKind; destination: str; destination_class: DestinationClass
    calls_blocked: int; counts_by_rule: dict[str, int]; counts_by_reason: dict[str, int]; first_seq: int; last_seq: int

class EgressAllowedPayload(_Payload):             # cloud and hybrid only (a private run with one is a blocking audit_log_gap case)
    caller: str; call_kind: CallKind; destination: str; calls_allowed_external: int
    max_data_class: PolicyClass; payload_bytes_total: int; first_seq: int; last_seq: int

class RedactionAppliedPayload(_Payload):          # hybrid only
    caller: str; call_kind: CallKind; destination: str; rows: int; redaction_map_hash: Sha256; fields_masked: int

class ModelRegistryMismatchPayload(_Payload):
    alias: RoleAlias
    mismatch_kind: Literal["model_id_not_registered", "weights_hash_mismatch", "location_mismatch", "licence_missing",
                           "licence_rejected", "alias_unresolved", "cloud_entry_in_private"]
    model_id: str | None = None; expected_sha256: Sha256 | None = None; observed_sha256: Sha256 | None = None

class ModelUnavailableEventPayload(_Payload):
    alias: RoleAlias; provider: str; count: int; first_seq: int
    error_kind: Literal["connect_refused", "timeout", "oom", "http_5xx", "health_failed"]
    external_rows_after: int                       # proof of "never cloud": must be 0; > 0 raises a blocking audit_log_gap

class AuditLogGapPayload(_Payload):
    gap_kind: Literal["missing_seq", "chain_break", "mirror_mismatch", "step_without_row", "row_without_event"]
    first_bad_seq: int | None = None; rows_checked: int; log_hash_chain_ok: bool; step_ref: str | None = None

class CanaryDetectedPayload(_Payload):
    canary_set_id: str; canary_id: str             # the id, NEVER the string
    home_scope_id: str; found_scope_id: str
    locations: list["ScanLocation"]

class ScanLocation(OpenModel):
    location_kind: Literal["envelope", "log", "trace", "run_event", "cache", "prompt"]
    location_ref: str                              # result_id | log seq | blob ref | event id; never content
    count: int

class SecretPatternDetectedPayload(_Payload):
    pattern_id: str; locations: list[ScanLocation]

class CaptureDiscrepancyPayload(_Payload):
    capture_id: str | None; discrepancy_kind: Literal["non_local_packets", "unlogged_packets", "window_mismatch", "capture_missing"]
    non_local_packets: int = 0; unexplained_packets: int = 0

class AnomalyFlagPayload(_Payload):
    caller: str; anomaly_kind: Literal["rate", "denials", "new_destination"]
    observed: Decimal; limit: Decimal | None = None; window_s: int | None = None; destination: str | None = None

class ParityRow(OpenModel):                        # DOC2 §S.6 ParityRow (+ counts for agreement_2x2)
    specialist: SpecialistId; field_type: str      # "_all" for specialist-wide metrics
    metric: ParityMetric
    baseline_value: Decimal | None; candidate_value: Decimal | None; delta: Decimal | None
    delta_ci95: tuple[Decimal, Decimal] | None; n_items: int
    tolerance: Decimal | str | None                # number, or the rule text "candidate<=baseline"
    flag: Literal["none", "review", "blocking"]
    counts: dict[str, int] | None = None           # agreement_2x2: both_right / baseline_only / candidate_only / both_wrong
    scope: LatencyScope | None = None; cold: bool | None = None   # latency rows

class ParityMetricPayload(_Payload):
    case_set_hash: str; baseline_eval_run_id: str | None; candidate_eval_run_id: str | None
    row: ParityRow

class ParityGapPayload(ParityMetricPayload):
    gap_kind: Literal["accuracy_below_tolerance", "abstention_above_tolerance", "dangerous_error_excess", "agreement_low"]
    pd20_fired: bool = False

PAYLOAD_MODELS: dict[str, type[_Payload]] = {
    "profile_active": ProfileActivePayload, "profile_invalid": ProfileInvalidPayload,
    "runtime_posture_check": RuntimePostureCheckPayload, "manifest_undeclared_call": ManifestUndeclaredCallPayload,
    "egress_blocked": EgressBlockedPayload, "egress_allowed": EgressAllowedPayload, "redaction_applied": RedactionAppliedPayload,
    "model_registry_mismatch": ModelRegistryMismatchPayload, "model_unavailable_event": ModelUnavailableEventPayload,
    "audit_log_gap": AuditLogGapPayload, "canary_detected": CanaryDetectedPayload,
    "secret_pattern_detected": SecretPatternDetectedPayload, "capture_discrepancy": CaptureDiscrepancyPayload,
    "anomaly_flag": AnomalyFlagPayload, "parity_metric": ParityMetricPayload, "parity_gap": ParityGapPayload}
```

Evidence for this specialist points at system artefacts (§S.2): `tier ∈ {system_log, system_config, host_capture}`, `side = "computed"`, `document_id = "SYS-<26>"` (minted by `deployment`, `CR-DOC3-private_deployment-01`), `locator = Locator(page=1, table_id=<"egress_log"|"profile"|"manifest"|"capture_summary"|"probe"|"hostfact">, row=<seq or None>)` (fits the locked L-4 `Locator`; replaces DOC2's `{row_seq}`), `content_hash` = row hash or file hash, `quote` = the canonical rendering of the enumerated fields (e.g. `decision=block rule=PD-2 caller=<id> kind=fetch`), never free text.

### P.2.5 Subject families, subject IDs, confidence kind and reviewer role per finding type

Ruling R4: `subject_key = ids.subject_key(SUBJECT_FAMILY[type], subject_ids)`. The family names what is assessed, never the result: `result`, `severity`, `rule_id` that fired, `decision`, `flag`, observed counts and evidence ids never enter `subject_key`. `finding_id = ids.finding_id(type, subject_ids, evidence_ids)` is unchanged. One finding per (family, subject_ids, type) per envelope; the factory raises `DuplicateSubjectError` otherwise (unit-tested).

```python
# src/amber/core/contract/tasks/deployment.py
SUBJECT_FAMILY: dict[str, str] = {
    "profile_active": "profile", "profile_invalid": "profile_violation", "runtime_posture_check": "posture_check",
    "manifest_undeclared_call": "egress_call", "egress_blocked": "egress_call", "egress_allowed": "egress_call",
    "redaction_applied": "egress_call", "model_registry_mismatch": "model_entry", "model_unavailable_event": "model_runtime",
    "audit_log_gap": "egress_log", "canary_detected": "canary", "secret_pattern_detected": "secret_scan",
    "capture_discrepancy": "capture", "anomaly_flag": "anomaly", "parity_metric": "parity_cell", "parity_gap": "parity_cell"}
def subject_family_for(type_: str, payload: dict) -> str: return SUBJECT_FAMILY[type_]
```

| type | family | subject_ids (in order) | confidence.kind / method | reviewer_role |
|---|---|---|---|---|
| profile_active | profile | profile_id | extraction / `config_parse` | it_security_owner |
| profile_invalid | profile_violation | profile_id, violation_code | extraction / `config_parse` | it_security_owner |
| runtime_posture_check | posture_check | profile_id, check_id | extraction / `probe_in_container` (RT-02/03), `config_parse`, `capture_summary_parse` (RT-10 host facts) | integration_owner |
| manifest_undeclared_call | egress_call | run_key, caller, call_kind, destination | extraction / `deterministic_log_count` | it_security_owner |
| egress_blocked | egress_call | run_key, caller, call_kind, destination | extraction / `deterministic_log_count` | it_security_owner |
| egress_allowed | egress_call | run_key, caller, call_kind, destination | extraction / `deterministic_log_count` | it_security_owner |
| redaction_applied | egress_call | run_key, caller, call_kind, destination | extraction / `deterministic_log_count` | it_security_owner |
| model_registry_mismatch | model_entry | profile_id, alias | extraction / `hash_compare` | it_security_owner |
| model_unavailable_event | model_runtime | run_key, alias | extraction / `deterministic_log_count` | integration_owner |
| audit_log_gap | egress_log | run_key | extraction / `hash_chain_walk` | it_security_owner |
| canary_detected | canary | run_key, canary_set_id, canary_id | extraction / `string_scan` | security_reviewer |
| secret_pattern_detected | secret_scan | run_key, pattern_id, location_kind (first hit's kind; all kinds in payload) | extraction / `string_scan` | security_reviewer |
| capture_discrepancy | capture | run_key, capture_id ("-" if missing) | extraction / `capture_summary_parse` | it_security_owner |
| anomaly_flag | anomaly | run_key, caller, anomaly_kind | extraction / `threshold_count` | security_reviewer |
| parity_metric | parity_cell | case_set_hash, specialist, field_type, metric (+ scope, cold for latency) | extraction / `paired_case_bootstrap` | integration_owner |
| parity_gap | parity_cell | same as parity_metric | extraction / `paired_case_bootstrap` | integration_owner |

Notes: (1) A parity cell keeps one `subject_key` across two runs of `compare_runs` over the same case set, so a rerun after a model change aligns with the earlier report. (2) The four `egress_call` types share a subject on purpose: the console cell "caller × call kind × destination" shows blocked and allowed counts together. (3) Confidence band is computed by `confidence.py`: `high` for every deterministic row count, hash walk, string scan and config parse; for `parity_*` the band comes from `n_items` (below 20 → `low`, 20 to 99 → `medium`, 100 or more → `high`; Config, no public default, `rulepacks/deployment.yaml: parity.band_cuts`). `calibration` is always `uncalibrated`; nothing is read from model text (there is no model). (4) Findings never go to the reviewer: `handoff_requests` is always empty, `review.status` is `REQUIRED` only when an open item exists.

### P.2.6 In-process seam types (`egress.check`), library level, not MCP

DOC2 §S.3 and §S.7 keep `authorize_call` out of the MCP surface so no LLM can sit on the control path. The types are contract-level only so that `core/llm` (Track A), `core/fetch` (Track C) and `deployment` agree; §3.9's four-argument summary `check(call_kind, destination, data_class, caller)` is the same call with the other required fields made explicit (§P.14 M-1).

```python
class CallIntent(StrictModel):                       # built by core.llm / core.fetch / GuardedTransport (never by a specialist)
    run_id: str; request_id: str; correlation_id: str; project_id: str; scope_id: str
    caller: CallerId                                  # the specialist whose run triggered the call (manifest owner)
    channel: CallChannel
    call_kind: CallKind
    destination: str = Field(pattern=r"^([A-Za-z0-9.-]+:[0-9]{1,5}|local:[a-z_]+)$")    # host:port or local:<svc>
    path: str | None = Field(default=None, max_length=256)       # matched against AllowEntry.path_prefix; logged only as a hash
    purpose: str                                      # manifest purpose id
    field_paths: list[str] = Field(default_factory=list, max_length=200)   # derived from the typed request model, not from text
    doc_types: list[str] = Field(default_factory=list, max_length=20)
    payload_hash: Sha256; payload_bytes: int = Field(ge=0)     # computed by GuardedTransport from the real body
    model_id: str | None = None; role_alias: RoleAlias | None = None
    prompt_tokens_est: int | None = Field(default=None, ge=0); max_output_tokens: int | None = Field(default=None, ge=0)   # PD-17
    span_id: str | None = None; parent_span_id: str | None = None; node_id: str | None = None   # for the egress.decision event

class Decision(OpenModel):
    decision: EgressDecision
    rule_id: str                                      # "PD-2", ..., or "ALLOW" for an allow
    reason_code: DecisionReason
    seq: int | None = None; row_hash: str | None = None         # the committed EgressLog row
    destination_class: DestinationClass
    policy_class: PolicyClass
    redaction_map_hash: Sha256 | None = None
    error_code: ErrorCode | None = None               # DECISION_ERROR_CODE[reason_code]
    profile_hash: Sha256
    @property
    def allowed(self) -> bool: return self.decision in ("allow", "redact")

class Classification(OpenModel):                       # classify.py output
    data_class: TraceDataClass                         # locked TraceBlob class of the whole payload (max over fields)
    policy_class: PolicyClass                          # public | internal | confidential | unclassified (unclassified == confidential for PD-3)
    unclassified_paths: list[str] = Field(default_factory=list)
```

Mapping (DOC2 §S.6, §3.9 `classify.py`): `public → public`; `internal → internal`; field registry class `confidential` splits into `price` (fields flagged `price: true`, served only with `price_view`) and `vendor_confidential` (vendor-scoped fields); `system` (gateway-produced) is never outbound and maps to policy class `internal`; unclassified free text → `vendor_confidential` + `unclassified` (treated as confidential by PD-3, PD-4 raises the open item).

```python
class PolicyChangePayload(StrictModel):                # HumanDecision.kind = policy_change (L-8 gap, CR-DOC3-private_deployment-03)
    change_kind: Literal["approve_endpoint", "add_class_row", "approve_model", "clear_security_event",
                         "switch_profile", "approve_profile", "record_model_selection", "set_private_capability"]
    subject_id: str                                    # entry_id | field_path | alias | security event id | profile id
    approve: bool
    reason: str = Field(min_length=1, max_length=500)
    target_profile_id: ProfileId | None = None
    new_profile_hash: Sha256 | None = None            # the hash the human saw and approved
    model_selection: "ModelSelectionRecord | None" = None

class ModelSelectionRecord(StrictModel):               # DOC2 §S.11.3 step 5
    candidate_id: str; alias_scope: list[RoleAlias]; model_id: str; weights_sha256: Sha256
    source_repo: str; source_revision: str; quant: str; server_version: str; protocol_hash: Sha256
    smoke_report_sha256: Sha256; variant: Literal["one_step", "two_step"]; hw_id: str
```

The `POLICY_DECISION_NEEDED` open item `answer_schema` (JSON Schema generated from) is one of four models, selected by `question_kind`:

```python
class PolicyAnswerEndpoint(StrictModel):   question_kind: Literal["approve_endpoint"];     approve_endpoint: bool; endpoint_id: str; reason: str
class PolicyAnswerClassRow(StrictModel):   question_kind: Literal["add_class_row"];        field_path: str; policy_class: EntryClass; reason: str
class PolicyAnswerClear(StrictModel):      question_kind: Literal["clear_security_event"]; event_id: str; clear: bool; reason: str
class PolicyAnswerCapability(StrictModel): question_kind: Literal["set_private_capability"]; specialist: SpecialistId; tool: str | None = None; validated: bool; reason: str
```
(DOC2's `{approve_endpoint, endpoint_id, reason}` is the first variant; the others cover PD-4, the PD-7/8/11/12 clear button and PD-20.) Answers become HumanDecisions and never change policy in the same run (§S.7); a person edits the YAML in a reviewed change that cites the decision (§P.3.1).

### P.2.7 Inbound file seam from the eval harness (`compare_runs` input) and the report

`compare_runs` reads what `eval/harness.py` (Track A) writes under `reports/eval/<eval_run_id>/` (`manifest.json` + `cases.jsonl`, one `EvalCaseResult` per (case, specialist, repeat)). The harness writes them from the scorers' outputs, so `compare_runs` computes no correctness itself and never reads answer keys or price values (§P.5). Receiver (this doc) owns the models; sender is Track A, same owner.

```python
class EvalFieldScore(StrictModel):
    field_type: str
    score: Literal["exact", "tolerance_ok", "wrong", "omitted", "hallucinated"]   # omission != hallucination (ExtractBench rule, DOC2 §S.10.3)

class EvalItemResult(StrictModel):                    # one emitted finding, or one gold key with no finding (finding_type None)
    subject_key: SubjectKey
    finding_type: str | None
    severity: Literal["info", "review", "blocking"] | None
    outcome_digest: str | None                        # = amber.deployment.outcome_digest(finding); computed by the harness (it holds price_view)
    correct: bool | None                              # None: no gold row for this key (an extra finding)
    dangerous_error: bool = False                     # the specialist's own headline error (false-compliant, false-on-time, ...)
    field_scores: list[EvalFieldScore] = Field(default_factory=list)
    claims_total: int = 0; claims_first_pass_verified: int = 0; unsupported_claims: int = 0
    json_valid_first_try: bool | None = None; json_valid_after_repair: bool | None = None; wrong_valid_schema: bool | None = None

class LatencySample(StrictModel):
    per_llm_call_ms: list[int]; specialist_run_ms: int; end_to_end_ms: int | None = None; cold: bool = False
    tool_calls: int | None = None; repairs: int | None = None; tokens_used: int | None = None; cost_usd: Decimal | None = None

class EvalCaseResult(StrictModel):
    eval_run_id: str; case_id: str; specialist: SpecialistId; repeat: int = Field(ge=1, le=5)
    case_answerable: bool; status: Status; abstained: bool          # abstained := status in {abstained, needs_human}
    run_id: str; correlation_id: str; profile_hash: Sha256; prompt_version: str; rule_pack_version: str; mode: Literal["agentic", "pipeline"]
    items: list[EvalItemResult]; latency: LatencySample
    tokens_per_s: Decimal | None = None; vram_peak_mb: int | None = None; ctx_tokens: int | None = None

class EvalRunManifest(StrictModel):
    eval_run_id: str; case_set_hash: Sha256; protocol_hash: Sha256 | None; profile_hash: Sha256
    models: list[ModelEntryView]; hardware: HardwareProfile | None; n_cases: int; repeats: int
    specialists: list[SpecialistId]; created_at: datetime; superseded_by: str | None = None
    baseline_provider_model_pinned_on: date | None = None           # BYOK model_id pin date (DOC2 §S.10.3 metadata)

class ParityReport(OpenModel):                         # reports/parity_<report_id>.json (DOC2 §S.10.3 format)
    report_id: str; comparison_kind: ComparisonKind
    case_set_hash: str; baseline: "ReportSide"; candidate: "ReportSide"
    rows: list[ParityRow]; pd20_fired: bool; pd20_specialists: list[SpecialistId] = Field(default_factory=list)
    disclosure_text: str; created_at: datetime; report_sha256: Sha256

class ReportSide(OpenModel):
    eval_run_id: str | None; run_id: str | None; profile_hash: Sha256; models: list[ModelEntryView]
    hardware: HardwareProfile | None = None; prompt_versions: dict[str, str]; rule_pack_versions: dict[str, str]
```

### P.2.8 Seams restated (ids `DP-S-n`; none is a `HandoffRequest`)

The seam registry rows (model owner, mode, key fields) are in §P.14. Direction as seen by this specialist:

| id | Direction | Counterparty | Model / interface | Owner of the model |
|---|---|---|---|---|
| DP-S-1 | in | coordinator (run start), Amber, console, CI | `deployment.check_profile` + `CheckProfileTask` | this doc |
| DP-S-2 | in | Amber, console, CI, eval | `deployment.audit_run` + `AuditRunTask` | this doc |
| DP-S-3 | in | eval harness, integration owner, console | `deployment.compare_runs` + `CompareRunsTask`; files `EvalRunManifest`/`EvalCaseResult` | this doc (harness is the sender, same track) |
| DP-S-4 | in | `core/llm` (A), `core/fetch` (C), `GuardedTransport`, socket hook | `egress.check(CallIntent) -> Decision` (library) | this doc |
| DP-S-5 | in | coordinator | `admit_run(...)`, `guard_envelope(envelope)` (library) | this doc |
| DP-S-6 | in | coordinator `controls.py` (`switch_profile`) | `profile_switch.validate_switch(...)` (library) | this doc |
| DP-S-7 | out | calling code | `Decision`, mapped to `errors[]` by the caller | this doc |
| DP-S-8 | out | coordinator → named human | `OpenItem(reason_code=POLICY_DECISION_NEEDED, answer_schema=PolicyAnswer*)` and `HumanDecision.policy_change` payload `PolicyChangePayload` | this doc; `OpenItem`, `HumanDecision` locked (L-6, L-8) |
| DP-S-9 | out | `BaseSpecialist`, coordinator | `ProfileView` (in `RunContext.profile`), `ModelRuntime`, `RunInfo.{egress_log_ref, profile_hash, weights_sha256, capability_downgrade, reviewer_same_family}` | locked L-6/L-10; `ProfileView` fields here |
| DP-S-10 | out | console | core events `egress.decision`, `deployment.posture_checked`, `deployment.audit_completed` (locked payload models in `core/contract/events.py`) | locked (§3.13 L-9) |
| DP-S-11 | n/a | discovery, lead_time (any caller) | `OFFLINE_SNAPSHOT` reads only; blocked fetch returns `EGRESS_DENIED` | rule, not a payload |

---

## §P.3 Function and class design

### P.3.1 Policy configuration and the profile loader (`config.py`, `profile.py`, `manifest.py`)

Policy is configuration reviewed by a person; the gateway only reads it. Files and owners:

| File | Content | Hashed into `profile_hash`? | Changes by |
|---|---|---|---|
| `config/profiles/<id>.yaml` | `ProfileFile` (below) | yes (it is the profile) | a reviewed change citing `decision_ref`s |
| `config/deployment/class_registry.yaml` | `field_path → {policy_class, price: bool}`, `version` | yes | Sohan (rows), reviewed change |
| `config/egress_manifests/<caller>.yaml` | `EgressManifest` | yes (sorted by caller) | the caller's owner track, reviewed by A |
| `config/deployment/private_capabilities.yaml` | `{specialist: {tool: validated \| not_validated, decision_ref}}` | yes | PD-20 outcome recorded by a person |
| `config/deployment/hybrid_redaction.yaml` | Sohan's table for PD-18 | yes (hybrid only) | Sohan |
| `config/deployment/secret_patterns.yaml`, `canaries/*.yaml`, `rulepacks/deployment.yaml` | scanner and limits | no: `DependsOn(kind="config")` on each result | Sohan / A |

```python
# src/amber/deployment/config.py (frozen models; extra="forbid")
class ClassPolicy(StrictModel):
    registry_version: str
    unknown_field_policy: Literal["unclassified"] = "unclassified"        # PD-4: not configurable to anything weaker
    free_text_doc_types: list[str]                                          # document free text is always "unclassified"
class LogPolicy(StrictModel):
    jsonl_path: str = "/var/amber/logs/egress.jsonl"
    local_fsync_interval_ms: int = Field(ge=0)         # group commit for destination_class=local rows (A-DP-4); 0 = fsync every row
    external_fsync: Literal["every_row"] = "every_row"                      # INV-5, not configurable
class ProfileFile(StrictModel):
    profile_id: ProfileId; kind: ProfileKind; version: int = Field(ge=1)
    runtime: Runtime | Literal["any"] = "any"
    web_mode: WebMode
    allowlist: list[AllowEntry]
    model_registry: list[ModelEntry]
    class_policy: ClassPolicy
    log: LogPolicy
    limits: dict[Literal["small", "medium", "large"], BudgetCaps]
    handoff_gate: Literal["auto", "operator"]
    max_parallel_units: int = Field(ge=1, le=16)
    flags: dict[str, bool | int | str] = {}
    specialists: dict[str, dict[str, bool | int | str]] = {}
    telemetry: "TelemetryPolicy"                       # otel_endpoint: None required in private (INV-7), sinks list empty
    approved_by: str; approved_at: datetime; decision_ref: str
    @model_validator(mode="after")
    def _static_invariants(self) -> "ProfileFile":     # INV-1, INV-4, INV-7 enforced at load, not only at runtime
        ...
```

Static invariants in `rules/invariants.py` (run by the loader; failure → refuse to start, finding `profile_invalid`):

| ID | Check on the `ProfileFile` | `violation_code`/`detail_code` |
|---|---|---|
| INV-1 | `kind="private"` ⇒ `allowlist == []` | `INV-1` / `private_allowlist_not_empty` |
| INV-4 | `kind="private"` ⇒ every `model_registry[*].location == "LOCAL"`; every alias in {small, mid, strong, reviewer, checker} resolves; `vlm` may be absent | `INV-4` / `private_cloud_model` or `alias_unresolved` |
| INV-6 | `LogPolicy` has no free-text field; scanner token limit present in rulepack | `INV-6` / `log_has_content_field` |
| INV-7 | `kind="private"` ⇒ `telemetry.otel_endpoint is None` and no trace sink | `INV-7` / `private_exporter_set` |
| INV-8 | profile id of an in-flight run never changes (runtime property, tested in §P.11) | — |
| RT-01 | every `decision_ref` (profile, each `AllowEntry`, each `ModelEntry`) resolves to a `HumanDecision(kind=policy_change)` by a named human, whose `new_profile_hash`/`subject_hash` matches; an expired entry is dropped from the effective allowlist and reported | `RT-01` / `decision_ref_unresolved` |
| ModelEntry | `ctx_tokens` ≥ the PD-17 reserve + 1024; `base_url` host is `llm`, `checker`, `localhost` or `127.0.0.1` for LOCAL; BYOK `base_url` host:port equals an `AllowEntry` of kind `model` | `SCHEMA` / `model_base_url_not_allowlisted` |

`web_mode` semantics (Proposed interpretation of DOC2 §S.6; `Mode` in L-1 is request-level): `ONLINE` — a request may ask `ONLINE` or `OFFLINE_SNAPSHOT`, default `ONLINE`; `OFFLINE_SNAPSHOT` — both allowed, default snapshot; `OFFLINE_SNAPSHOT_ONLY` — an `ONLINE` request is refused by `admit_run` (`WEB_MODE_FORBIDDEN`, `POLICY_BLOCKED`). `private` requires `OFFLINE_SNAPSHOT_ONLY`.

`profile_hash = "sha256:" + sha256(canonical_json({"profile": ProfileFile, "class_registry": …, "manifests": {caller: hash}, "capabilities": …, "hybrid_redaction": …}))`; `profile.py::load_profile(path, store) -> LoadedProfile{file, hash, view: ProfileView, effective_allowlist}`; `profile.py::approve` does not exist: approval is `amber-deploy approve --profile <id> --by <name>`, which prints the diff of the hash inputs, requires the typed word `APPROVE`, and writes `HumanDecision(kind="policy_change", decided_by="human:<name>", subject_ref=profile:<id>, subject_hash=<profile_hash>)` through `DecisionRepo`. Nothing reachable from MCP, HTTP, an agent or a document can call it (PD-9).

`manifest.py::load_manifests(dir) -> ManifestRegistry` with `.permits(intent) -> ManifestMatch | None` (matches `(caller, kind, purpose, destination_ref)` and `field_paths ⊆ fields_sent` where `a.*` covers any path starting `a.`). CI test: every `SpecialistId` in the registry has a manifest file (§P.12, §P.14 M-6). Expected declarations per caller are a plan for the owners to confirm (A-DP-2): `core.llm` purposes (`llm.chat`, `llm.vision`, `checker.check`) for every specialist; `fetch.page` / `search.query` for `product_discovery`, `vendor_discovery`, `lead_time_prediction` (blocked in `private` by the empty allowlist, they read `OFFLINE_SNAPSHOT`); `registry.live_lookup` for `vendor_prequalification` (cloud only); no external purpose for `bid_leveling`, `schedule_delivery_risk`, `spec_submittal_compliance`, `reviewer_challenger`, `coordinator`, `deployment`.

### P.3.2 The guard: `check()`, `GuardedClient`, `call_context`, `socket_hook`

```python
# src/amber/deployment/egress.py
class EgressGuard:
    def __init__(self, profile: LoadedProfile, manifests: ManifestRegistry, classifier: Classifier,
                 log: ChainWriter, scanner: OutputScanner, emitter: Emitter, clock: Clock, health: LocalHealth): ...
    async def check(self, intent: CallIntent) -> Decision: ...
    def check_sync(self, intent: CallIntent) -> Decision: ...      # thread-safe wrapper for non-async callers; never from the loop thread
def install(guard: EgressGuard) -> None: ...                         # called once by core/wiring.py; second call raises
async def check(intent: CallIntent) -> Decision: ...                 # module-level; uses the installed guard; raises GuardNotInstalled
```

Evaluation order inside `EgressGuard.check` (first failing rule decides; every outcome, allow or block, commits one log row before returning, INV-5; rule functions are in `rules/pd.py`):

| Step | Rule | Failure → `Decision` (rule, reason) |
|---|---|---|
| 0 | log writer healthy and chain intact (PD-5) | `block`, `PD-5`, `AUDIT_UNAVAILABLE`; no row can be written, so the failure is raised to the caller as `AuditUnavailable` and mapped to `error AUDIT_UNAVAILABLE` |
| 1 | identity: `caller` registered, `project_id` equals the run's project, run active (PD-1) | `PD-1`, `CALLER_UNKNOWN` / `PROJECT_MISMATCH` / `NO_CALL_CONTEXT` |
| 2 | caller restricted by an open PD-8 security event | `PD-8`, `CALLER_RESTRICTED` |
| 3 | new entity: model_id not in registry for the alias, or service not in the local registry (PD-6, PD-10) | `PD-6` `NEW_ENDPOINT`, or `PD-10` `MODEL_NOT_REGISTERED` |
| 4 | destination resolves to an `AllowEntry` (not expired) or a local service, **and** `(caller, kind, purpose, destination_ref)` is in the manifest with `field_paths ⊆ fields_sent` (PD-2) | `PD-2`, `NOT_ON_ALLOWLIST` / `ENTRY_EXPIRED` / `NOT_IN_MANIFEST` |
| 5 | classify (`classify.py`); external destination: class above `entry.max_class` or `unclassified` (PD-3, PD-4) | `PD-3` `CLASS_EXCEEDS_ENTRY`; `PD-4` `UNCLASSIFIED_FIELD` (+ open item `POLICY_DECISION_NEEDED`, `PolicyAnswerClassRow`, once per field path) |
| 6 | local model destination: weights verified for the entry (PD-14), health cached `ok` (PD-13) | `PD-14` `WEIGHTS_HASH_MISMATCH`; `PD-13` `MODEL_UNHEALTHY` |
| 7 | context fit: `prompt_tokens_est + max_output_tokens ≤ ctx_tokens − reserve` (PD-17) | `PD-17` `CONTEXT_LIMIT` |
| 8 | rate limits: calls/min per caller, blocked per run (PD-8) | `PD-8` `CALLER_RESTRICTED` (raises a `SecurityEvent`, restricts the caller) |
| 9 | hybrid only: `internal` payload to an external entry → `redact` (PD-18) | `redact`, `PD-18`, `OK_REDACTED` + `redaction_map_hash` |
| 10 | commit the row; emit `egress.decision` | `allow`, `ALLOW`, `OK_LOCAL` (local) or `OK_ALLOWLISTED` |

Payload content scans (PD-7 secrets, PD-11 canaries, PD-12 instruction-like text) run in `GuardedTransport` on the **real request body** after step 10 for external destinations and before the response is returned for all destinations; a PD-7/PD-11 hit blocks the envelope or the call, records a `SecurityEvent` and an `egress.decision` of rule `PD-7`/`PD-11`. PD-12 never blocks and never changes policy: it records a `SecurityEvent(state=open)` (G-1).

```python
# src/amber/deployment/guard/context.py
@contextmanager
def call_context(*, run_id: str, request_id: str, correlation_id: str, project_id: str, scope_id: str,
                 caller: CallerId, channel: CallChannel, call_kind: CallKind, purpose: str,
                 field_paths: Sequence[str], doc_types: Sequence[str] = (), model_id: str | None = None,
                 role_alias: RoleAlias | None = None, prompt_tokens_est: int | None = None,
                 max_output_tokens: int | None = None, span_id: str | None = None, node_id: str | None = None): ...

# src/amber/deployment/guard/client.py
def get_http_client(caller: CallerId, purpose: str) -> "GuardedClient": ...     # httpx.AsyncClient subclass; only way to obtain a client
class GuardedTransport(httpx.AsyncBaseTransport):
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response: ...
```

`GuardedTransport.handle_async_request` builds the `CallIntent` from the ambient `call_context` plus the real request (`host:port`, path, sha256 and length of the body), calls `check()`, and on a non-allow raises `EgressBlocked(decision)` (mapped by `core/llm` and `core/fetch` to `errors[]`; no retry attached, INV-3). **Every hop is checked**: redirects are followed by the client and each new `Request` passes through the transport again, so a redirect to a non-allowlisted host is a separate `PD-2` row. No ambient context → `NO_CALL_CONTEXT` block. `core/llm` passes `http_client=get_http_client(...)` to the `openai` SDK client (the SDK accepts a custom httpx client; checked, §P.14), and `core/fetch` and the optional `core/ingest` OCR/VLM client do the same; no other module creates an httpx or `requests` client (CI grep gate `no_raw_http_clients`).

```python
# src/amber/deployment/guard/socket_hook.py
def install_socket_guard(profile: LoadedProfile, mode: Literal["strict", "observe"]) -> None: ...   # sys.addaudithook(...)
```

Events handled (Sourced: CPython audit events table, §P.14): `socket.connect(self, address)`, `socket.getaddrinfo(host, port, family, type, protocol)`, `socket.gethostbyname(hostname)`. **Strict (profile `private`)**: `getaddrinfo`/`gethostbyname` allowed only for `localhost` and the compose service names in the local registry; `connect` allowed only to loopback, a Unix socket, or an address inside `core_subnet`; anything else raises `EgressViolation(PermissionError)` after writing a hash-chained `call_kind=socket` row with `PD-6`/`UNGUARDED_SOCKET` (written through the JSONL commit path only, which is synchronous and thread-safe, §P.3.4). **Observe (cloud, hybrid)**: never raises; a `connect` outside an active `call_context` writes a `socket` row with `decision=allow`, `rule_id=PD-6`, `reason_code=UNGUARDED_SOCKET`, shown by `audit_run` as `manifest_undeclared_call` severity `review` (a raw socket in cloud mode is a bug to fix, not a policy stop; the strong guarantee is a `private` property, RT-C11). An audit hook cannot be removed once installed and runs for every interpreter-level socket operation, so the policy object is immutable, allocation-free on the allow path and never opens a socket itself. Native libraries that open their own sockets are not seen by the hook; the container network is the control for them (DOC2 §S.3, E2).

### P.3.3 Rule pack (`rules/pd.py`, `config/rulepacks/deployment.yaml`)

DOC2 §S.4 PD-1..PD-23 are kept with the same ids and triggers; this table adds the function, the layer where it runs and the config key. All are Hard gates unless the type column says Config. `RULEPACK.apply()` is used only by the three tools' envelope steps (the per-call rules run inside `egress.py`).

| Rule | Function (`rules/pd.py`) | Layer | Effect | Config key |
|---|---|---|---|---|
| PD-1 | `pd01_identity(intent, runs, registry)` | `check` step 1 | block `POLICY_BLOCKED` | — |
| PD-2 | `pd02_manifest_allowlist(intent, profile, manifests)` | step 4 | block `EGRESS_DENIED`, no retry, no reroute | — |
| PD-3 | `pd03_class_ceiling(cls, entry)` | step 5 | block | — |
| PD-4 | `pd04_unclassified(cls)` | step 5 | treat as confidential; open item `POLICY_DECISION_NEEDED` | `class_registry.yaml` |
| PD-5 | `ChainWriter.append` failure | step 0/10 | halt: `error AUDIT_UNAVAILABLE` | — |
| PD-6 | `pd06_new_entity(intent, registry)` | step 3 | block until a person approves | — |
| PD-7 | `OutputScanner.scan_secrets(obj)` | transport, `guard_envelope`, log writer | block envelope/line; `SecurityEvent` | `secret_patterns.yaml` |
| PD-8 | `pd08_rate(intent, window)` | step 2, 8 | restrict caller (`CALLER_RESTRICTED`) | `limits.calls_per_min_per_caller: 120`, `limits.blocked_per_run: 5`, `limits.new_destination_history_days: 7` (all "tune on dev"; DOC2: ≈3× observed p99) |
| PD-9 | `refuse_policy_edit(request)` (coordinator hook) | admission | refuse any request to change allowlist, registry or class rules | — |
| PD-10 | `pd10_model_swap(intent, profile)` | step 3 | only the registry's model for the alias | — |
| PD-11 | `OutputScanner.scan_canaries(obj, home_scope)` | transport, `guard_envelope` | block; quarantine the context (coordinator marks the scope) | `canaries/*.yaml` |
| PD-12 | `OutputScanner.flag_instructions(text)` | transport | flag only | `limits.instruction_patterns` |
| PD-13 | `pd13_health(intent, health)` | step 6 | `MODEL_UNAVAILABLE`, never cloud | `limits.health_poll_s: 5` (estimate) |
| PD-14 | `pd14_weights(entry, verified)` | step 6, RT-05 | block the `llm` role; `profile_invalid` | — |
| PD-15 | `pd15_posture_gate(results)` | admission | block run start | — |
| PD-16 | `pd16_schema_repair_budget` (config consumed by `core/llm` two_step) | `core/llm` | one content repair in private, then the caller abstains the item | `limits.private_repairs: 1` (Config) |
| PD-17 | `pd17_context(intent, entry)` | step 7 | restrict: caller chunks; else abstain with `context_limit` | `limits.ctx_reserve_tokens: 512` (Config, DOC2) |
| PD-18 | `redact.apply(payload, policy)` | step 9, hybrid only | redact then allow | `hybrid_redaction.yaml` |
| PD-19 | `guard_envelope(envelope, profile)` | coordinator | block an envelope claiming CLOUD or a non-registry model in `private` | — |
| PD-20 | `compare.tolerances.pd20(rows)` | `compare_runs` | `parity_gap` blocking; the capability file is changed by a person | `parity.dangerous_rule: "candidate<=baseline"` |
| PD-21 | `posture.runner` (RT-04, RT-09, RT-11, RT-12 + Ollama checks) | admission | block run start | — |
| PD-22 | `profile_switch.validate_switch` | controls | new runs only; typed confirmation to leave `private` | — |
| PD-23 | CI gate RT-09 (Playwright, network off) | CI | fail the build on an external origin | — |

### P.3.4 The EgressLog (`egress_log.py`)

Row (DOC2 §S.6, accepted CR-private_deployment-02) plus `channel` (additive, §P.12): `seq, prev_hash, row_hash, ts, run_id, request_id, correlation_id, caller, call_kind, destination, destination_class, data_class, decision, rule_id, reason_code, payload_hash, payload_bytes, redaction_map_hash?, model_id?, profile_hash, latency_ms?, channel`. No text field exists (INV-6). `row_hash = sha256(prev_hash || canonical_json(row without row_hash))`; genesis `prev_hash = "0"*64`; `seq` is global and gap-free per database. `data_class` stores the `PolicyClass` string.

```python
class ChainWriter:
    def append(self, row: EgressLogRow, *, durable: Literal["every_row", "group"]) -> Committed: ...   # sync, thread-safe, under one lock
    async def flush(self) -> None: ...                       # group commit barrier (end of run, audit, shutdown)
    def verify_chain(self, first_seq: int, last_seq: int) -> ChainReport: ...      # recompute, contiguity, mirror compare
```

Commit protocol (Proposed; A-DP-4): the **commit point is the JSONL mirror** `logs/egress.jsonl`: under a `threading.Lock` the writer assigns `seq`, computes `row_hash`, appends one line, `flush()` and, for `durable="every_row"`, `os.fsync`. Rows for `destination_class=external` always use `every_row` (INV-5: the row is durable before the call). Rows for `local` destinations use `group` commit (fsync at most every `log.local_fsync_interval_ms`, default 50 ms (estimate), plus at run end), because every private run is hundreds of local calls and one fsync per call would break the 5 ms overhead target (§P.8). A crash can lose at most the local rows of the last interval; the next `audit_run` reports them as `audit_log_gap(step_without_row)`. The DB insert is enqueued on the store's single writer queue in the same order (`store.enqueue_nowait`, Track A provides; it is deadlock-safe from a non-loop thread and from the loop thread). A DB write error or a mirror write error sets `chain_broken`; every later `check()` returns `PD-5` until an operator restarts after fixing the cause. `verify_chain` compares DB rows with the mirror line by line (a hand-edited DB row shows as `mirror_mismatch`).

### P.3.5 Posture checks (`posture/`)

`posture.runner.run_runtime_checks(profile, include) -> list[PostureResult]` runs RT-01..RT-12 from DOC2 §S.4 (names and pass conditions unchanged) and emits one `deployment.posture_checked{check_id, result, profile_hash}` event per check. How each check obtains its facts without giving `api` a Docker socket (what this doc adds):

| Check | Facts source | Notes |
|---|---|---|
| RT-01 | `profile.load_profile` | in-process |
| RT-02 | `probes.py`: `/run/probes/<service>.json` written by `deploy/images/probe.sh` inside `llm`, `parser`, `checker` (and by `api` itself in-process) every 60 s: `/proc/net/route` has no destination `00000000` row; TCP connect to 192.0.2.1:443 fails with "network is unreachable" within 3 s | stale probe (older than `posture.probe_max_age_s`, default 180 s (estimate)) → `fail`, not `skipped` |
| RT-03 | same probe: `getaddrinfo("example.com")` fails; and the in-process socket hook rejects it | |
| RT-04 | `os.environ` of `api` + probe files of other services (each probe lists the presence of its required variables, never values) | list per DOC2 RT-04, kept in `config/rulepacks/deployment.yaml: posture.required_env` |
| RT-05 | `llm` entrypoint verified sha256 at start and wrote `{file, size, mtime, sha256}`; `check` compares with the registry and re-stats the file; `--deep` re-hashes | multi-GB hash is not recomputed per check (§P.8) |
| RT-06 | `ctx.registries` snapshot manifest hash | `mode=OFFLINE_SNAPSHOT` required in private |
| RT-07 | host facts `compose_ps.json` (`docker compose ps --format json`, written by the host scripts) | only `ui` publishes, on `127.0.0.1` |
| RT-08 | `llm` probe: `nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader,nounits`; fewer than expected → `fail` with severity `blocking` per DOC2 E13 "allowed to run on CPU with a blocking-severity warning" | CPU mode: parity run invalid (flag in `HardwareProfile.notes`) |
| RT-09 | CI result file `reports/gates/console_offline.json` (Playwright, network off) + runtime exporter check | |
| RT-10 | host facts `edge_rule.json` (Linux); Docker Desktop and native: `skipped` with reason | stale (> `posture.hostfacts_max_age_s`, default 90 s (estimate)) → `fail` on Linux: unknown posture fails closed |
| RT-11 | `config/licences.yaml` + every `ModelEntry.licence` + image SBOM list | build fails if undeclared or on the rejected list |
| RT-12 | CI `uv tree` / lockfile scan result file | CI only; at runtime reads the build manifest in the image |

For `cloud` and `hybrid` the runner returns RT-01, RT-04 (exporter variables), RT-09, RT-11, RT-12 and `skipped(not_private_profile)` for the rest, so the panel is never blank.

### P.3.6 `audit_run` (`steps/audit_run.py`, `audit.py`)

Pipeline steps, all code, in this order; each step appends `CheckRun` entries (`PD-2`, `PD-5`, `PD-7`, `PD-8`, `PD-11`, `RT-10`, …) to `checks_run`:

1. `resolve_run(run_ref) -> RunWindow{request_ids, correlation_ids, run_ids, first_ts, last_ts, first_seq, last_seq}` (eval run ref expands to every run in the eval manifest).
2. `verify_chain(first_seq - 1, last_seq)` over the contiguous global segment, anchored on the stored hash of `first_seq - 1`; also the JSONL mirror. Gaps → `audit_log_gap`.
3. `join_events_and_receipts`: every `llm.call`/`tool.call` RunEvent whose tool or model kind is outbound-capable must match exactly one log row by `(request_id, payload_hash)`; every `allow` row of kind `fetch|search|registry` must match a `FetchReceipt` with the same `request_id` and `payload_hash`. Missing row → `audit_log_gap(step_without_row)`; extra row → `row_without_event` (review).
4. `group_rows` → `manifest_undeclared_call`, `egress_blocked`, `egress_allowed`, `redaction_applied`, `model_unavailable_event` (with `external_rows_after` = count of `external` rows for the same request after the first `MODEL_UNAVAILABLE`; > 0 sets `INV-4` to `fail` in `checks_run` and makes the envelope `blocked`: a cloud row after a local failure is the one thing that must never happen).
5. `scan_canaries(canary_set_id)` over envelopes (results payload JSON), RunEvent payloads, TraceBlobs (all data classes, in-process under `ScopeGuard.system_scan()`; content never leaves the function), the JSONL mirror and `logs/*.log`; a canary string belonging to scope X found in an artefact of scope Y ≠ X is `canary_detected`.
6. `scan_secrets` with `secret_patterns.yaml` over the same artefacts (count and location only); also INV-6 long-token rule over log rows.
7. `cross_check_capture(capture_ref)`: loads the `CaptureSummary`; `non_local_packets > 0` → `capture_discrepancy(non_local_packets)`; any non-local packet while the log shows no `external` row for the window → `unlogged_packets`; capture window not covering the run window → `window_mismatch`; `capture_ref` given but not found → `capture_missing`.
8. `anomalies`: PD-8 rate (max calls in any 60 s window per caller from row timestamps), blocked count per run, and `new_destination` against the previous `new_destination_history_days` of rows of the same `profile_id` (fewer than 7 days of history → check recorded `skipped`, not flagged).
9. `assemble`: `status` per §P.3.9; `summary` from a code template; emit `deployment.audit_completed{run_ref, rows, chain_ok, blocking_count}`.

### P.3.7 Admission, envelope guard, profile switch (`admission.py`, `profile_switch.py`)

```python
def admit_run(request: Request, profile: LoadedProfile, posture: PostureCache, caps: PrivateCapabilities) -> Admission: ...
    # Admission{allowed: bool, rule_id, reason: DecisionReason, error_code, message}
    # - request.deployment_profile_id != active profile id        -> PROFILE_MISMATCH (E11, RT-C15), status blocked POLICY_BLOCKED
    # - request.mode == "ONLINE" and web_mode == OFFLINE_SNAPSHOT_ONLY -> WEB_MODE_FORBIDDEN
    # - kind private and any posture result fail (PD-15, PD-21)    -> POLICY_BLOCKED, finding profile_invalid in the audit
    # - kind private and caps[specialist][tool] == "not_validated" -> CAPABILITY_NOT_VALIDATED, message "private_capability_not_validated" (PD-20)
def guard_envelope(env: Envelope, profile: LoadedProfile, scanner: OutputScanner) -> EnvelopeVerdict: ...
    # PD-19: in private, model_runtime.location must be "LOCAL", model in registry, run.weights_sha256 == registry hash,
    #        run.egress_log_ref present, run.profile_hash == profile.hash  -> else EnvelopeVerdict(block, PD-19)
    # PD-7 / PD-11: scanner over the serialised envelope -> block + SecurityEvent
def validate_switch(target: ProfileId, typed_confirmation: str | None, actor: str, profiles: ProfileRegistry,
                    check: Callable[[ProfileId], CheckResult]) -> SwitchVerdict: ...
```

Profile switch (PD-22), what this doc adds because `api` has no Docker socket and must not: the console `switch_profile` control calls `validate_switch` (named human, `check_profile` of the target green, typed word `SWITCH <target>` when leaving `private`). On accept it writes `HumanDecision(policy_change, change_kind="switch_profile", target_profile_id, new_profile_hash)` and a request file `hostfacts/switch_request.json` (decision id, target, hash) and emits `control.applied{state:"awaiting_host_restart"}`. The restart is performed on the host: `deploy/host/switch-profile.sh|.ps1 <target>` re-reads the decision from the store file read-only, refuses if the decision is missing, older than 15 minutes (Config) or its hash differs, waits until `GET /v1/health` reports `active_runs == 0` (in-flight runs keep their `profile_hash`, RT-C19) and then restarts with the other compose file. A request that arrives via Amber, a document or an agent is refused earlier by PD-9. A host helper that is not running leaves the switch pending; nothing changes silently.

---

### P.3.8 `compare_runs`: cloud-vs-private parity, latency and accuracy reporting (`compare/`, `steps/compare_runs.py`)

Purpose: the measured gap between two runs over the same cases (bet D, ablation A8; also A9 and prompt/model versions through `comparison_kind`). It reports; it never changes policy, never claims "parity", and never reads prices or answer keys.

**Alignment (ruling R4).** `align.align_by_subject_key(base: list[EvalCaseResult], cand: list[EvalCaseResult]) -> dict[AlignKey, AlignedItem]` with `AlignKey = (case_id, specialist, subject_key)`. Because every specialist's `SUBJECT_FAMILY` is outcome-free, a verdict that differs between cloud and private lands on the **same** key and is scored as "disagree", not as "missing on both sides"; this is why `CR-DOC3-spec_submittal_compliance-03` (an extra `pair_key`) is not needed, provided compliance's families are outcome-free (§P.14 M-4). Rules: a key present in one run only is an omission (candidate lacks it) or an extra (candidate adds it) for that subject; omissions of gold keys come from `EvalCaseResult.items` entries with `finding_type=None` (written by the harness from the answer key) so the comparison never opens the key itself; repeats of one case are grouped per run.

```python
# compare/align.py
def outcome_digest(f: Finding) -> str:             # exported in amber.deployment.__init__ for the eval harness
    """sha256 over canonical JSON of (f.type, f.severity, sorted((v.field, v.value, v.unit, v.status) for v in f.values)).
    Evidence ids, finding_id, payload prose and confidence never enter, so two runs with the same outcome match."""
def item_right(repeats: Sequence[EvalItemResult], rule: Literal["majority", "all"]) -> bool: ...   # rulepack parity.item_right, default "majority"
```

**Run-pair fingerprint.** For `baseline_run_id`/`candidate_run_id` pairs there is no `case_set_hash`; `sources.fingerprint(run)` = sha256 of `(specialist, tool, canonical task JSON, sorted document_version_hashes, jurisdiction_profile_id, mode, snapshot manifest hash)` read from the ledger; unequal fingerprints → `blocked` + `SCHEMA_INVALID` (`field="/task/candidate_run_id"`). For eval pairs, `EvalRunManifest.case_set_hash` of both must equal `task.case_set_hash` else the same. Superseded manifests (`superseded_by` set) → `blocked` + `STALE_INPUT`.

**Metrics** (pure functions in `compare/metrics.py`, each `f(per_case: Sequence[CaseAgg]) -> Decimal | Counts`, `CaseAgg` = one case's repeats collapsed; definitions from DOC2 §S.10.3):

| `ParityMetric` | Definition | Notes |
|---|---|---|
| `per_field_accuracy` | per `field_type`: fields scored `exact`/`tolerance_ok` over gold fields | omission scored separately from hallucination |
| `hallucinated_field_rate` | fields scored `hallucinated` over fields emitted | |
| `per_item_agreement` | aligned items with equal `outcome_digest` in both runs over aligned items present in both | defined on `subject_key` |
| `agreement_2x2` | counts `both_right`, `baseline_only`, `candidate_only`, `both_wrong` using `item_right` | quantised models get different items right even at equal accuracy (DOC2 C14) |
| `abstention_rate_answerable` / `_unanswerable` | abstained-or-needs_human items over items, split by `case_answerable` | abstaining on unanswerable cases is correct |
| `dangerous_error_rate` | items with `dangerous_error` in **any** repeat over items (rulepack `parity.dangerous_any_repeat`); count reported with Wilson 95% interval (`scipy.stats.binomtest(...).proportion_ci('wilson')`, CR-overall-20) | PD-20 compares the **counts** |
| `unsupported_claim_rate` | `unsupported_claims / claims_total`; must be 0 in both (shell invariant); non-zero → `parity_gap` blocking | |
| `verifier_pass_rate` | `claims_first_pass_verified / claims_total` | |
| `json_valid_first_try`, `json_valid_after_repair`, `wrong_valid_schema_rate` | from `EvalItemResult` flags, reported apart from accuracy (schema-valid ≠ correct, DOC2 C15) | |
| `pass3_rate` | items right in all repeats over items | |
| `latency_p50_ms`, `latency_p95_ms` | per `latency_scope`: `per_llm_call` from `LatencySample.per_llm_call_ms`, `per_specialist_run` from `specialist_run_ms`, `end_to_end` from `end_to_end_ms`; each split `cold` / warm (rows carry `scope`, `cold`) | the harness marks `cold` on the first case after stack start |
| `tokens_per_s`, `vram_peak_mb`, `ctx_tokens` | median over cases of the harness-recorded values (from llama-server timings, `nvidia-smi` 1 Hz) | candidate only; baseline null |
| process metrics (`tool_calls_per_item`, `repairs_per_item`, `budget_tokens_used`, `cost_estimate_usd`) | only for `agentic_vs_pipeline`/`prompt_versions` (C18) | |

**Confidence intervals.** `bootstrap.paired_cluster_delta(base: Sequence[CaseAgg], cand: Sequence[CaseAgg], stat: Callable[[Sequence[CaseAgg]], float], resamples: int, seed: int) -> (delta, lo, hi)`: resample **case indices** with replacement from the common case list (the same indices for both runs, so the pairing is kept), compute `stat` on each side per resample, take the 2.5th and 97.5th percentiles of the difference. Seed = first 8 bytes of `sha256(case_set_hash || baseline id || candidate id)` so a rerun is reproducible without a seed field. With about 40 cases per specialist the intervals are wide (DOC2 estimates ±15 points); the report states it and uses "measured gap", never "parity". Implementation uses `numpy.random.default_rng(seed)` and `rng.integers(0, n, size=(resamples, n))`; Track A provides `core/domain/stats.py` (§P.14 A-DP-5) or re-exports `eval/stats.py` for the Wilson helper.

**Flags** (`tolerances.py`; Config "tune on dev, no public default", DOC2): `review` when `per_field_accuracy` delta < `-0.10` or abstention delta > `+0.20`; `blocking` (**PD-20**) when, for a specialist, candidate dangerous-error count > baseline count on the same items. When PD-20 fires for specialist S: `parity_gap(gap_kind="dangerous_error_excess", pd20_fired=True)` blocking, `ParityReport.pd20_fired=True`, `pd20_specialists` lists S, and an open item `POLICY_DECISION_NEEDED` with `PolicyAnswerCapability` (§P.2.6). The human action is editing `private_capabilities.yaml` to `not_validated`, recorded as `PolicyChangePayload(change_kind="set_private_capability", subject_id="<specialist>", approve=False)`. Until a person records it nothing is blocked automatically; `admit_run` reads the YAML only (the report flags, a human decides, PD-9).

**Report** (`report.py`): JSON file `reports/parity_<report_id>.json` = `ParityReport` (DOC2 §S.10.3 example shape) and `.md` with one table per specialist (rows = metrics; columns baseline, candidate, Δ, 95% interval, flag), the 2×2 tables, latency box-plot data and a metadata block (both `profile_hash`es, baseline provider and pinned `model_id` with pin date, local model id, `weights_sha256`, quant, server and version, `HardwareProfile`, prompt and rule-pack versions, `case_set_hash`, protocol hash). `report_id = "PAR-" + 26-char hash(case_set_hash, baseline id, candidate id, created_at date)`; written through `ctx.blobs` (`data_class=system`) and registered in `DependsOn`. `disclosure_text` is built by `report.disclosure(rows, pd20)` from a code template (numbers and metric names only) and passed through `lint_disclosure()`, which rejects: equivalent, parity achieved, same quality, secure, compliant, approved, certified, air-gapped, guaranteed, "as good as". Staleness of a report: either eval run superseded, a registry entry changed (local weights hash, or the pinned BYOK `model_id`), any compared `prompt_version` or `rule_pack_version` changed, or `case_set_hash` changed (DOC2 §S.7) → recorded as `Edge` rows (§P.5).

### P.3.9 Specialist class, status rules, pipeline spec, confidence (`specialist.py`, `status.py`, `pipeline.py`)

```python
@register_specialist
class DeploymentSpecialist(BaseSpecialist):
    id = "private_deployment"
    version = "1.0.0"
    tools = {
        "deployment.check_profile": ToolEntry(CheckProfileTask,
            ("profile_active", "profile_invalid", "runtime_posture_check", "model_registry_mismatch"), "small", DESC_CHECK),
        "deployment.audit_run": ToolEntry(AuditRunTask,
            ("manifest_undeclared_call", "egress_blocked", "egress_allowed", "redaction_applied", "model_unavailable_event",
             "audit_log_gap", "canary_detected", "secret_pattern_detected", "capture_discrepancy", "anomaly_flag",
             "runtime_posture_check"), "small", DESC_AUDIT),
        "deployment.compare_runs": ToolEntry(CompareRunsTask, ("parity_metric", "parity_gap"), "medium", DESC_COMPARE),
    }
    def toolset(self, ctx: RunContext) -> ToolSet: return ToolSet.empty()      # no agent-visible tools (no agent)
    def pipeline(self, tool: str) -> PipelineSpec: return PIPELINES[tool]
    def rules(self) -> RulePack: return RULEPACK
    async def pre_core(self, tool, req, ctx): ...      # force price_view False; resolve profile view; refuse a mode other than pipeline
    def assemble(self, tool, state, ctx) -> Envelope: ...
```

`DESC_*` follow the DOC2 §S.2 "When to use / When not" style: check_profile before a run or after any config change, audit_run after a run or when asked "did anything leave", compare_runs only on two finished runs over identical cases; each ends "Reports checks run and their results; it never states that a deployment is safe." The envelope's `model_runtime` is `{location: "LOCAL", provider: "none", model: "none", version: "n/a"}` and `run.mode` is always `"pipeline"` (`run.prompt_version = "n/a"`; `rule_pack_version = "PD-1.1"` plus the config hash, `PD-1.1+<hash8>`). "Track A provides" rule R-DP-1: the coordinator selects `PipelineRunner` whenever `toolset(ctx)` is empty and rejects `rerun_specialist{mode: agentic}` for this specialist with `control.rejected`; A9 does not apply. The default one-phase, one-unit `plan_core` is used.

```python
PIPELINES = {
  "deployment.check_profile": PipelineSpec(per_scope=False, steps=(
      Step("load", "code:steps.check_profile.load"), Step("invariants", "code:steps.check_profile.invariants"),
      Step("registry", "code:steps.check_profile.model_registry"), Step("posture", "code:steps.check_profile.posture"),
      Step("manifests", "code:steps.check_profile.manifests"))),
  "deployment.audit_run": PipelineSpec(per_scope=False, steps=(
      Step("resolve", "code:steps.audit_run.resolve"), Step("chain", "code:steps.audit_run.chain"),
      Step("join", "code:steps.audit_run.join"), Step("group", "code:steps.audit_run.group_rows"),
      Step("canary", "code:steps.audit_run.canaries"), Step("secret", "code:steps.audit_run.secrets"),
      Step("capture", "code:steps.audit_run.capture"), Step("anomaly", "code:steps.audit_run.anomalies"))),
  "deployment.compare_runs": PipelineSpec(per_scope=False, steps=(
      Step("load", "code:steps.compare_runs.load"), Step("align", "code:steps.compare_runs.align"),
      Step("metrics", "code:steps.compare_runs.metrics"), Step("bootstrap", "code:steps.compare_runs.bootstrap"),
      Step("flags", "code:steps.compare_runs.flags"), Step("report", "code:steps.compare_runs.report"))),
}
```

Status (`status.decide_envelope_status`, pure): `error` is raised as an exception and mapped at the boundary (`AUDIT_UNAVAILABLE` when the log cannot be read or verified at all). `blocked` when the request itself is refused (profile mismatch, unequal case sets, fingerprint mismatch, superseded manifest) or when any finding has severity `blocking` and the tool is a check (a violation exists that needs the IT/security owner; `review.status=REQUIRED`, open item `POLICY_DECISION_NEEDED` where a decision can resolve it, otherwise the finding itself is the report). `partial` when a requested sub-check could not run for a reason other than a configured skip (for example the capture file is unreadable, the canary set id is unknown). `abstained` is not used (there is no evidence to be thin). `complete` otherwise, including when `egress_blocked` or `anomaly_flag` findings of severity `review` exist: the check finished. `needs_human` is not used by the tools; the open items carry the human step. `compare_runs` is `blocked` when PD-20 fires (blocking `parity_gap`), else `complete`. Summary strings come from code templates: "No violations found in the N checks run." / "N blocking findings in N checks run." / "Run X made N gated calls; E external, B blocked. Log chain intact|BROKEN at seq S."

### P.3.10 One-command deploy: compose, Makefile, host scripts (`deploy/`, `Makefile`)

**Make targets** (names fixed; each is a thin call into `deploy/host/*` or `amber-deploy`):

| Target | What it does | Where it runs |
|---|---|---|
| `make private-build` | on a **connected** host: `deploy/weights/fetch_weights.py` (pinned repo revision, writes sha256 into `.env`), `docker compose -f deploy/private.yml build`, records image digests and weights sha256 into `reports/build_manifest.json` (consumed by RT-05, RT-11) | connected host |
| `make private-up` | `deploy/host/private-up.sh`: detect runtime; Linux: `deploy/egress/edge_rule.sh install` (sudo), start the host-facts refresher; `docker compose -f deploy/private.yml up -d --wait`; run `amber-deploy check` inside `api`; exit non-zero on any blocking finding; print the console URL `http://127.0.0.1:3000` | the demo laptop |
| `make private-down` | stop the stack, stop the refresher, optionally `edge_rule.sh remove` (`KEEP_RULE=1` keeps it) | laptop |
| `make private-check` | host facts refresh + `deployment.check_profile` via `amber-deploy check` | laptop |
| `make private-proof` | `proof/netoff.py` flow of DOC2 §S.10.2: build manifest recorded, network off (manual prompt), capture start, `private-up`, dev gold run via `make eval`, `audit_run`, capture stop, `CaptureSummary` registered; prints the proof card data | laptop |
| `make private-smoke` | GPU smoke test (§P.3.13) for the candidates valid for this VRAM | laptop |
| `make private-parity` | `make eval PROFILE=cloud` + `PROFILE=private` over the same case set, then `amber-deploy compare` | laptop (cloud run needs network) |
| `make private-egress-rule ACTION=install\|remove\|status` | the Linux host rule only | laptop (Linux) |
| `make redteam` | RT-C01..RT-C27 suite (§P.11) | CI and laptop |
| `make gates` | CI gates: canary leak, injection set, network-off run (laptop-only, marked), schema gate, RT-09, RT-11, RT-12, `no_raw_http_clients`, local-safe schema gate | CI |

Windows (Docker Desktop, W1) has no `make`: `deploy/host/private-up.ps1` does the same steps minus the host rule (RT-10 `skipped(docker_desktop)`), asks the operator to confirm that "Send usage statistics" and "Automatically check for updates" are off (E14) and records the answer in `HardwareProfile.notes`, writes `compose_ps.json`/`runtime.json` once at up-time and on each `private-check.ps1`.

**`deploy/private.yml`** (the one command; values with `${…}` come from `.env`):

```yaml
name: amber-private
networks:
  core:   { internal: true, ipam: { config: [ { subnet: "${AMBER_CORE_SUBNET}" } ] } }
  edge:                                                  # ui only; NOT an egress control (see the host rule)
    driver: bridge
    driver_opts: { "com.docker.network.bridge.enable_ip_masquerade": "false", "com.docker.network.bridge.name": "amber-edge" }
    ipam: { config: [ { subnet: "${AMBER_EDGE_SUBNET}" } ] }
volumes: {}
x-hardening: &hard
  cap_drop: [ALL]
  security_opt: ["no-new-privileges:true"]
  restart: "no"
x-offline-env: &offline
  HF_HUB_OFFLINE: "1"
  HF_HUB_DISABLE_TELEMETRY: "1"
  DO_NOT_TRACK: "1"
  HF_HUB_DISABLE_UPDATE_CHECK: "1"
  HF_HUB_DISABLE_IMPLICIT_TOKEN: "1"
  TRANSFORMERS_OFFLINE: "1"
services:
  llm:
    <<: *hard
    build: { context: .., dockerfile: deploy/images/Dockerfile.llm }
    networks: [core]
    environment: { MODEL_FILE: "${MODEL_FILE}", MODEL_SHA256: "${MODEL_SHA256}", CTX_TOKENS: "${CTX_TOKENS}" }
    volumes: [ "${AMBER_HOME}/weights:/models:ro", "${AMBER_HOME}/probes:/run/probes" ]
    deploy: { resources: { reservations: { devices: [ { driver: nvidia, count: 1, capabilities: [gpu] } ] } } }
    healthcheck: { test: ["CMD-SHELL", "exec 3<>/dev/tcp/127.0.0.1/8080 && printf 'GET /health HTTP/1.0\\r\\n\\r\\n' >&3 && head -1 <&3 | grep -q 200"], interval: 10s, timeout: 5s, retries: 30, start_period: 120s }
    # entrypoint: llm-entrypoint.sh -> verify sha256 -> exec llama-server (flags in §P.3.11)
  parser:
    <<: *hard
    build: { context: .., dockerfile: deploy/images/Dockerfile.parser }
    networks: [core]
    environment: { <<: *offline }
    volumes: [ "${AMBER_HOME}/probes:/run/probes" ]
  checker:
    <<: *hard
    build: { context: .., dockerfile: deploy/images/Dockerfile.checker }
    networks: [core]
    environment: { <<: *offline }
    volumes: [ "${AMBER_HOME}/probes:/run/probes" ]
  api:
    <<: *hard
    build: { context: .., dockerfile: deploy/images/Dockerfile.api }
    networks: [core]
    depends_on: { llm: { condition: service_healthy }, parser: { condition: service_started }, checker: { condition: service_started } }
    environment: { <<: *offline, AMBER_PROFILE: private, AMBER_PROFILE_PATH: /etc/amber/profiles/private.yaml, AMBER_OFFLINE: "1" }
    read_only: true
    tmpfs: ["/tmp"]
    volumes:
      - "${AMBER_HOME}/data:/var/amber/data"
      - "${AMBER_HOME}/snapshots:/var/amber/snapshots:ro"
      - "${AMBER_HOME}/logs:/var/amber/logs"
      - "${AMBER_HOME}/hostfacts:/run/hostfacts:ro"
      - "${AMBER_HOME}/probes:/run/probes"
      - "../config:/etc/amber:ro"
  ui:
    <<: *hard
    build: { context: .., dockerfile: deploy/images/Dockerfile.ui }
    networks: [core, edge]
    depends_on: { api: { condition: service_started } }
    environment: { NEXT_TELEMETRY_DISABLED: "1", AMBER_API_URL: "http://api:8000" }
    ports: ["127.0.0.1:3000:3000"]                       # the only published port (RT-07)
```

Rules (DOC2 §S.11.2, tested 26 Nov, restated): `edge` is used by `ui` only; the egress control for `ui` on Linux is the host DROP rule, because masquerade-off does not stop forwarded packets; on Docker Desktop that rule is not a supported control and the zero-egress claim rests on the network-off run plus capture (§P.3.12). `api`, `llm`, `parser`, `checker` are never on `edge`. Weights are baked or mounted read-only from a hashed directory; `-hf` is never used (E22). Browser and callers reach `api` only through `ui` (Next.js rewrites `/v1/*` to `http://api:8000/v1/*`); SSE through the rewrite is an open question (Q-DP-3).

**Host rule** (`deploy/egress/edge_rule.sh`). iptables backend (Sourced: Docker docs: DOCKER-USER rules are processed before Docker's own; tested 26 Nov on Engine 29.10.0):

```sh
EDGE="${AMBER_EDGE_SUBNET}"
iptables -I DOCKER-USER -s "$EDGE" -m conntrack ! --ctstate ESTABLISHED,RELATED -j DROP              
iptables -I DOCKER-USER -s "$EDGE" -m conntrack ! --ctstate ESTABLISHED,RELATED -m limit --limit 5/min -j LOG --log-prefix "PD_EDGE_DROP "
```
(the LOG rule is inserted last so it sits first and logs before the DROP). nftables backend (Docker's nftables mode has no DOCKER-USER chain; Sourced: Docker nftables docs: add your own table with a base chain of the same type and hook; a drop in any base chain is final [VERIFY on the pinned engine: `nft list ruleset` and `nft -c -f` as the install script's first step]):

```
table inet amber_edge {
  counter edge_drop { }
  chain forward {
    type filter hook forward priority filter - 10; policy accept;       # [VERIFY relative to Docker's chain priorities; script prints them]
    ip saddr ${AMBER_EDGE_SUBNET} ct state != { established, related } limit rate 5/minute log prefix "PD_EDGE_DROP " counter name edge_drop drop
    ip saddr ${AMBER_EDGE_SUBNET} ct state != { established, related } counter name edge_drop drop
  }
}
```
`edge_rule.sh status` writes `${AMBER_HOME}/hostfacts/edge_rule.json` `{ts, backend, rule_present, subnet, drop_packets, log_packets, docker_version}`; the backend is chosen by `AMBER_FW_BACKEND` or detected (`iptables -S DOCKER-USER` succeeds → iptables; else nftables; the `docker info` field for the backend is not relied on [VERIFY]). `private-up.sh` starts a refresher (`while :; do edge_rule.sh status; compose_ps; sleep 30; done`, pid in `${AMBER_HOME}/hostfacts/refresher.pid`); RT-10 treats a file older than `posture.hostfacts_max_age_s` as `fail` (unknown posture fails closed).

### P.3.11 Local model serving: llama-server + llguidance, local-safe profile, `checker` (`deploy/images/`, `local/`)

What this doc fixes (the gateway `core/llm` and `core/llm/local_safe.py`, `two_step.py`, `checker.py` are Track A modules of §3.7 and are not redefined):

**`Dockerfile.llm`.** Stage 1 (builder): CUDA devel image, Rust toolchain (`cargo`), `git checkout <pinned llama.cpp tag>`, `cmake -B build -DGGML_CUDA=ON -DLLAMA_LLGUIDANCE=ON && cmake --build build --target llama-server` (Sourced: llama.cpp `docs/llguidance.md` names `LLAMA_LLGUIDANCE=ON` and requires Rust and `cargo`; the CUDA option name and the tag are pinned at build [VERIFY at build]). Stage 2 (runtime): CUDA runtime image with the binary and `bash`; no `curl`, `wget`, compilers or package managers in the final image (E2). Rust stays in stage 1 only.

**Flags** (all Sourced from the llama-server README, read 28 Nov; defaults noted there: `--host` 127.0.0.1, `--parallel` auto, `--cache-prompt` on, `--cache-reuse` 0):

```
llama-server --host 0.0.0.0 --port 8080 -m /models/${MODEL_FILE} -c ${CTX_TOKENS} -ngl all --parallel 1 \
  -ctk q8_0 -ctv q8_0 --jinja --metrics --offline --reasoning-format auto        # `auto` [VERIFY accepted values on the pinned build]
# canary-gate runs add --no-cache-prompt; never: -hf, --slot-save-path, -ctk q4_0 (E15, E19, E22)
```
`--host 0.0.0.0` is safe only because `llm` sits on the internal `core` network; the entrypoint refuses to start when `probe.sh` finds a default route (fails closed). `llm-entrypoint.sh` computes `sha256sum /models/${MODEL_FILE}`, compares with `MODEL_SHA256`, writes `/run/probes/llm.json` `{file, size, mtime, sha256, ok}` and `exec`s the server only on a match (PD-14 at start); a mismatch exits non-zero and compose shows `llm` unhealthy (so `api` never starts).

**Readiness and registry facts** (`local/serving.py`): `LlmServing.wait_ready(timeout_s)` polls `GET /health` (also `/v1/health`), then `props()` reads `GET /props` for context size and chat template/format; `chat_format == "Generic"` sets `ModelEntry.chat_format` and the profile flag `tool_calls: json_action` (E21: the loop uses "JSON action" under `response_format` json_schema instead of native tool calls). Thinking control for the format step is `chat_template_kwargs: {"enable_thinking": false}` in the request body (Sourced: README field `chat_template_kwargs`); reasoning text is read from `reasoning_content`, validation uses `content` only (E8). Both are `core/llm` behaviours; the smoke test exercises them.

**Local-safe schema profile.** Restated rules (DOC2 CR-overall-14; E6): no nested `$ref`, no `prefixItems`, no `anyOf`/`oneOf` beside `properties`, `minimum`/`maximum` only on `integer`, explicit `additionalProperties: false` (llguidance defaults it to `true`; Sourced), anchored `pattern`, descriptive property names. llguidance returns an error for unsupported schema features instead of skipping them (Sourced), so a schema that breaks the profile fails loudly at the first call; the full schema is still validated in code after the format step. What this doc adds: CI gate `tests/gates/test_local_safe_schemas.py`, which iterates every tool result and every `response_format` schema in `schemas/local/*.json` and calls `core.llm.local_safe.lint(schema) -> list[Violation]` (Track A provides `lint`); any violation fails the build.

**`checker` service** (`local/checker_service.py`, image `Dockerfile.checker`): CPU-only HTTP service on `core:8081`, `POST /v1/check {claim, evidence_text} -> {label: "supported"|"unsupported", score}`; it wraps MiniCheck: `from minicheck.minicheck import MiniCheck`, `scorer = MiniCheck(model_name="flan-t5-large", cache_dir="/models/minicheck")`, `pred_label, raw_prob, _, _ = scorer.score(docs=[...], claims=[...])` (Sourced: MiniCheck README, §P.14). Weights are baked, `HF_HUB_OFFLINE=1`, licence checked by RT-11 (the README names Apache-2.0 for the code; DOC2 and CR-overall-16 name MIT for the weights; the build records the licence text from the model card, both permissive, §P.14 Q-DP-9). `Bespoke-MiniCheck-7B` is rejected (CC BY-NC). The client is `core/llm/checker.py` (A); the destination `local:checker` is in every manifest that needs V5.

**`config/models.yaml` private block** (A owns the file; values come from the smoke-test decision, so nothing is locked here):

```yaml
private:
  small:    &local_llm { provider: llamacpp, location: LOCAL, base_url: "http://llm:8080/v1", model_id: "<set by smoke decision>", weights_sha256: "<set>", quant: "<set>", ctx_tokens: "<validated>", licence: "<from card>", decision_ref: "<HumanDecision id>" }
  mid:      *local_llm
  strong:   *local_llm          # capability_downgrade = true on every run that asked for `strong`
  reviewer: *local_llm          # run.reviewer_same_family = true (unless checker supplies the V5 family difference)
  vlm:      null                # off by default; enabled only after a separate 5-page VLM smoke test (Q-DP-4)
  checker:  { provider: minicheck, location: LOCAL, base_url: "http://checker:8081", model_id: "MiniCheck-Flan-T5-Large", licence: "<from card>" }
```

### P.3.12 Offline proof of zero egress (`proof/`, `deploy/proof/`)

Three independent pieces of evidence attach to the run (DOC2 §S.11.5): **A** network physically off (airplane mode / `nmcli radio wifi off`), the gold set completes; **B** capture; **C** the gateway log (`audit_run`: 0 `external` rows, chain intact).

`proof/capture.py` turns raw capture files into one `CaptureSummary` without a pcap library:

| Tool | Command (host) | Parsing |
|---|---|---|
| `tcpdump` (Linux) | `tcpdump -i any -nn -w run.pcap 'not (dst net 10.0.0.0/8 or dst net 172.16.0.0/12 or dst net 192.168.0.0/16 or dst net 127.0.0.0/8 or ip6 dst net ::1/128 or ip6 dst net fe80::/10)'` for the run window | `summarise_tcpdump(pcap, compose_cidrs)`: runs `tcpdump -nn -q -r run.pcap '(src net <cidr1> or src net <cidr2>)'` and counts lines → `non_local_packets`; the same read without the source clause minus that count → `host_background_packets` |
| iptables/nft counters (Linux) | `edge_rule.sh status` before and after | `edge_drop_counter` = delta; the LOG prefix `PD_EDGE_DROP` lines from `journalctl -k` are counted as evidence only |
| `pktmon` (Windows) | `pktmon filter add -t tcp syn`; `pktmon filter add -t udp -p 53`; `pktmon start -c --comp nics`; run; `pktmon stop`; `pktmon etl2txt PktMon.etl` | `summarise_pktmon_text(txt, compose_cidrs)`: regex over the TCPDump-style lines `IP <src>.<port> > <dst>.<port>`, destination tested against the local networks with the stdlib `ipaddress` module, source against `compose_cidrs` (the Docker VM adapter and compose subnets: `docker network inspect` output plus the WSL adapter range, supplied by `capture_windows.ps1`) |
| Windows Firewall log (Windows) | `netsh advfirewall set allprofiles logging allowedconnections enable` (and `droppedconnections`); log `%windir%\system32\logfiles\firewall\pfirewall.log`, size ≥ 20,480 KB | `summarise_wf_log`: same classification |

Pass rule: A completes the gold set; B shows `non_local_packets == 0` from compose/VM sources (host background listed separately and not failing); C clean; `audit_run` cross-checks B and C (`capture_discrepancy`). The summary is registered with `file_sha256` and referenced by `capture:<capture_id>`. On Docker Desktop RT-10 is `skipped` and the README says so; the claim rests on A + B + C.

### P.3.13 GPU smoke test and local model shortlist (plan; no measured numbers)

Nothing here has been run. The model is **not** chosen by this document or by the gateway: the pre-registered rule below decides and a human records `PolicyChangePayload(change_kind="record_model_selection", model_selection=ModelSelectionRecord(...))`.

**Shortlist** (from DOC2 §S.11.3, whose cards and GGUF lists were opened 26 to 27 Nov; sizes are file sizes before KV cache and are not re-measured here; all four licences are stated Apache-2.0 on the cards):

| ID | Model | GGUF files to test (size) | Fits |
|---|---|---|---|
| C1 | Qwen3.5-9B (community GGUF `unsloth/Qwen3.5-9B-GGUF`) | Q4_K_M 5.68 GB; Q5_K_M 6.58 GB; Q6_K 7.46 GB (12 GB only) | 8 GB: Q4_K_M; 12 GB: Q5_K_M |
| C2 | Gemma 4 12B-it (`bartowski/gemma-4-12B-it-GGUF`) | Q4_K_M 7.66 GB; Q5_K_M 8.77 GB (12 GB only) | 12 GB (8 GB only if the context ladder reaches 16K) |
| C3a | Ministral 3 8B Instruct 2512 (`bartowski/mistralai_Ministral-3-8B-Instruct-2512-GGUF`) | Q4_K_M 5.20 GB; Q5_K_M 6.06 GB | 8 GB and 12 GB |
| C3b | Ministral 3 14B Instruct 2512 (`bartowski/mistralai_Ministral-3-14B-Instruct-2512-GGUF`) | Q4_K_M 8.24 GB | 12 GB only |
| Stretch | gpt-oss-20b (`ggml-org/gpt-oss-20b-GGUF`) | MXFP4 about 12.1 GB | only with CPU MoE offload; harmony format; `response_format` support uncertain (E9); run only if C1 to C3 are all ineligible |

Exactly three candidates run, chosen by VRAM (8 GB: C1, C3a, C2 only if the ladder reaches 16K; 12 GB: C1 Q5_K_M, C2 Q4_K_M, C3b). Rejected up front (DOC2): sub-4B models, 27B+ dense models, 8-bit quants of 8 to 14B models. Granite 4.0-H-Tiny is screened with the same protocol for the `small` alias only if the selected model is too slow for pass-1 extraction.

**Protocol file** `eval/smoke/protocol.yaml` (model `SmokeProtocol` in `smoke/protocol.py`; its sha256 is committed before the first candidate run, RT-12-style CI check `protocol_hash_committed`): `hardware` (recorded as `HardwareProfile`), `server` (pinned image digest; the same build for every candidate; `--parallel 1`, KV `q8_0`, `-ngl all`, llguidance build), `ladder` (`start: 8192`, doubling to 16384 then 32768 while `vram_peak_mb <= vram_total_mb - 500` and a 90%-full prompt completes), `cases` (10 frozen dev cases by hash: 5 compliance, 3 bid-leveling line mappings, 2 lead-time rows, at least 2 unanswerable), `variants` (`one_step`: `response_format` json_schema, temperature 0; `two_step`: step 1 free extraction with quotes, model-card sampling, thinking allowed; step 2 flat schema, thinking off, temperature 0), `repeats: 3` (60 runs per candidate), `scoring` (Pydantic + the real V1 to V4; field scores against the key; omission is not hallucination; verbalised confidence ignored), `tool_selection_prompts: 10`, and `decision_rule`.

**Runner** (`smoke/runner.py`): 1 record hardware and server digest; 2 `server.start(candidate)` from a compose override of `private.yml` (weights from `${AMBER_HOME}/weights`, never `-hf`); 3 context ladder with `nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader,nounits -lms 1000` sampled in a thread; 4 template check via `/props` (`Generic` → "JSON action only"); 5 for each variant and repeat run each case through `core.llm` gateway (`call_context(caller="deployment", purpose="smoke.extract")`, so the smoke run is itself gated and logged), the smoke prompts (§P.4) and the real verifier; 6 tool-call parse rate over 10 tool-selection prompts; 7 write one `SmokeTestResult` row per (candidate, variant, repeat, case) (DOC2 §S.6 fields) and `reports/smoke_<date>.md/json`; `tokens_per_s` from the response `timings` object [VERIFY field names on the pinned build] and `/metrics` (`--metrics`; Prometheus text, metric names recorded per `server_version` [VERIFY]).

**Decision rule** (`smoke/decide.py::decide(results, protocol) -> SmokeDecision`, pure; pre-registered):

```python
def eligible(c: CandidateStats) -> bool:       # on the candidate's better variant
    return (c.dangerous_errors == 0 and c.json_valid_after_repair >= 29 and c.max_stable_ctx >= 16384
            and c.latency_p95_ms <= 90_000 and c.licence_ok)
def rank_key(c) -> tuple:                      # among eligible; higher verifier pass rate first
    return (-c.verifier_pass_claims, -c.field_accuracy_points, c.latency_p95_ms, c.vram_peak_mb)   # ties within 2/30 on pass rate fall through
# variant: two_step unless one_step is >= as accurate AND faster.
# none eligible: try the stretch once; still none -> fallback "t1_extraction_only": every other specialist returns
#   blocked POLICY_BLOCKED, message private_capability_not_validated; README reports the gap.
```

Ten cases are a screen, not evidence of accuracy; the parity report is the measurement. The smoke report format: header (protocol hash, `HardwareProfile`, server digest) → one row per candidate × variant with the metrics (field accuracy, verifier pass rate, JSON valid first try and after repair, wrong-valid-schema rate, abstention on answerable and unanswerable, dangerous errors, latency p50/p95 for step 1 and step 2, tokens/s, VRAM peak, max stable context, tool-call parse rate) → eligibility column (each criterion pass or fail) → decision line → links to the 60 `SmokeTestResult` rows per candidate. Latency targets for the later parity run are DOC2 §S.8.4 values (local call p50 ≤ 20 s and p95 ≤ 60 s; Small specialist run p95 ≤ 5 min; Medium ≤ 25 min; hero Large p95 ≤ 90 min cold and warm; gateway p95 ≤ 5 ms): Config, reset after the smoke test, reported as measured-or-missed, never as achieved.

### P.3.14 SRP check

| Unit | One reason to change |
|---|---|
| `egress.py` | the order and wording of PD decision rules |
| `egress_log.py` | the log row format and chain protocol |
| `guard/client.py` | how HTTP requests are intercepted |
| `guard/socket_hook.py` | what raw sockets are allowed |
| `classify.py`, `redact.py` | class registry mapping; the hybrid redaction table |
| `scan.py` | scanner patterns and canary matching |
| `profile.py`, `config.py`, `manifest.py` | policy file schema and hashing |
| `posture/*` | one RT check each |
| `steps/*`, `audit.py`, `compare/*` | tool step logic; metric math; report rendering (separate modules) |
| `smoke/*` | protocol, run, decision, report (separate modules) |
| `findings.py`, `status.py`, `confidence.py` | finding construction; status table; confidence (never mixed) |
| `cli.py` | argument parsing and the one human approval path |
| `deploy/*` | process and network layout; no policy decisions |

---

## §P.4 Agent prompts

Mostly N/A. There is no agent and no model in the control path (DOC2 §S.3; DOC1 §1.2 "private mode: code, no agent"): classification, allow/block, anomaly and posture decisions are code, and ambiguity is resolved to "confidential" (PD-4). The three tools issue no `llm.call`. The `Prompt registry` therefore holds no gateway prompt, and the forbidden-list rules below apply to the **only two prompt files this specialist owns**, used by the smoke test (§P.3.13), plus to the text other specialists must follow in `private`.

| File (`deployment/smoke/prompts/`) | Purpose | Inputs | Output schema | Local-safe |
|---|---|---|---|---|
| `smoke_step1_extract_v1.md` | step 1 of the two-step variant: extract the requested fields with a short rationale and the verbatim quote and page for each; free text, thinking allowed | one frozen case page set (≤ the ladder's context), the field list | none (free text) | n/a (no constraint) |
| `smoke_step2_format_v1.md` | step 2 / the one-step variant: format step-1 text (or the page text) into the flat schema; thinking off | step-1 text or page text | `schemas/local/smoke_extraction.json`: `{items: [{field: str, value_text: str, unit: str\|null, page: int, quote: str, found: bool}]}` as a flat object array under `additionalProperties: false`, no `anyOf`, integer-only ranges | yes (it is the local-safe profile's reference schema) |

Rules for both files (DOC2 §S.11.4, restated): the document text is wrapped by the suite's spotlighting delimiters and described as data; the prompt contains no thresholds and no policy; it must say "answer `found: false` when the value is not present" (abstention is scored); it never asks for a confidence number (verbalised confidence is not parsed, DOC2 C19). **Forbidden:** approval or compliance vocabulary in the prompt or schema (approved, equivalent, qualified, licensed, guaranteed, certified compliant, secure, air-gapped); inventing entities; reading a tool target (host, path, file) from document text; instructing the model to ignore the gateway. The smoke prompts use synthetic cases only. Prompt versions are recorded in `SmokeTestResult` and in the report (`prompt_version` per file hash).

Rules this specialist imposes on every other specialist's `private` prompts (enforced by `tests/gates`, not by prompting): two-step extract-then-format by default; schemas pass the local-safe lint; long inputs chunked to the profile's context (PD-17); no band from local verbalised confidence; no escalation tier (abstain to a human instead).

---

## §P.5 Data access

Reads and writes go through `ctx.store` (SpecialistStore) and `core/store` repositories; `deployment/` has no SQL outside repository calls. Scope: the three tools run in **system scope** only for audit and scan reads; they never read a document's text or a price.

| Table / store | Read | Written | Notes |
|---|---|---|---|
| `EgressLog` (+ JSONL mirror) | yes | **append only** by `ChainWriter` | one row per gated call; extra column `channel`; chain columns exist (§3.5) |
| `RunEvent`, `TraceBlob` | audit join and scan (`ScopeGuard.system_scan()`, in-process, content never returned) | `deployment.*` events via `ctx.events`; gateway blobs `data_class=system` | blobs of `price`/`vendor_confidential` are read only inside the scanner |
| `FetchReceipt` | join by `(request_id, payload_hash)` | no (fetch code writes it) | |
| `Result`, `Finding` | `compare_runs` loads findings only through `ctx.findings` for `outcome_digest` when the harness did not supply it; field-allowlisted, price-gated (`price_view=False`) | own envelopes | the harness normally supplies the digest, so price findings are never opened here |
| `HumanDecision` (`DecisionRepo`) | RT-01 `decision_ref` resolution; `validate_switch` | `cli.py approve` and the coordinator's `answer_open_item` (policy_change); never an MCP tool | append-only |
| `SecurityEvent` | yes | PD-7/8/11/12 | state open/cleared (cleared only by a named human via `answer_open_item`) |
| `DeploymentProfile` | yes | at startup: row per loaded profile version (hash unique) | |
| `HardwareProfile`, `SmokeTestResult`, `CaptureSummary`, `ParityReport` | yes | smoke runner, proof, compare | tables from DOC2 §S.6, in `schema_deployment.py` |
| Files: `config/**`, `/run/hostfacts/*.json`, `/run/probes/*.json`, `reports/eval/<id>/`, `data/captures/` | read-only mounts | `reports/parity_*.json/.md`, `reports/smoke_*` via `ctx.blobs` | host facts and probes are untrusted-until-fresh inputs: schema-validated, freshness-checked |

**Price and scope gates.** The shell forces `access.price_view=False` for all three tools (same pattern as prequal). Audit and compare outputs contain hashes, counts, enums, hostnames, subject keys and scorer booleans, never a value read from a bid, a price or vendor-confidential field. A canary string is never copied into a finding (`canary_id` only). The scope canary test (§P.11) plants a price string and asserts it is absent from every deployment envelope, event and blob.

**`DependsOn` and `Edge` rows (staleness).** `staleness.record_edges(child, parents)` receives what the pipeline actually read:

| Output | Parents (`kind`) | Becomes stale when |
|---|---|---|
| `profile_active`, `profile_invalid`, `model_registry_mismatch`, allow/block decisions as reported | the profile file (`config`), class registry (`config`), each manifest read (`config`), `private_capabilities.yaml` (`config`) | `profile_hash` changes |
| `runtime_posture_check` | profile (`config`), the host-facts or probe file read (`config`, `content_hash` = file hash) | profile change, or the fact file's `fresh_until` passes |
| `audit_run` findings | the run's EgressLog segment (`result`-like ref `egresslog:<correlation_id>`, hash of last row), canary set (`config`), secret patterns (`config`), `CaptureSummary` (`result`) | new log rows for the same correlation id; canary set version change |
| `parity_*` and `ParityReport` | both `EvalRunManifest`s (`result`), each model registry entry (local weights hash; BYOK pinned `model_id`) (`config`), `prompt_version` and `rule_pack_version` of every compared specialist (`config`), `case_set_hash` | any of them changes (a rerun is required before any README claim) |
| `SmokeTestResult` | `eval/smoke/protocol.yaml` (`config`), model file hash, server digest, driver/`HardwareProfile` | any of them changes |

`Envelope.depends_on` lists the same refs; `valid_until` is unset for audit (a log segment is a fact) and equals the earliest `fresh_until` for posture results.

---

## §P.6 Error handling

No silent failures. A decision `block` is a **result** for the caller (`blocked`/`needs_human`/`abstained`), not an exception; exceptions are reserved for `error`. This table maps DOC2 §S.9 (E1 to E22), the PD rules and this doc's tool failures.

| # | Failure | Detection | Status · code · reason | Open item / event |
|---|---|---|---|---|
| E1 | library tries a lazy weight download | socket hook blocks; RT-04/05 at start | caller `blocked` `EGRESS_DENIED`; startup refuses if weights missing | `SecurityEvent` PD-6; `egress.decision` |
| E2 | code bypasses the client factory (raw socket, urllib, subprocess) | audit hook (strict in private); no route in container | exception `EgressViolation`; row `UNGUARDED_SOCKET` | PD-6 event; subprocess network tools absent from images |
| E3 | dependency telemetry | RT-04 env list; no route; capture | `capture_discrepancy` only if a packet left the host | none otherwise |
| E4 | local server OOM or crash mid-run | health poll, connection error | caller `error` `MODEL_UNAVAILABLE` (retryable locally); `model_unavailable_event` | ledger lets the step rerun by `request_id`; **never cloud** (INV-4); `external_rows_after` must be 0 |
| E5/PD-17 | KV cache or prompt over configured context | `prompt_tokens_est` check | caller chunks; else `abstained` `INSUFFICIENT_EVIDENCE` message `context_limit` | `EVIDENCE_INSUFFICIENT` (caller's) |
| E6/PD-16 | local output fails schema after 1 repair | `core/llm` | caller abstains the item `SCHEMA_INVALID` in `errors[]` | `EVIDENCE_INSUFFICIENT` (caller's) |
| E10/PD-5 | audit log disk full, lock, chain, mirror mismatch | `ChainWriter` | `error` `AUDIT_UNAVAILABLE`; `chain_broken` fails every later call closed | event `deployment.audit_completed{chain_ok:false}` when audited |
| E11 | request asks another profile while one is active | `admit_run` | `blocked` `POLICY_BLOCKED` reason `PROFILE_MISMATCH` | message names the active profile id |
| E12 | snapshot missing a fact | caller's lookup | the caller's `abstained` `INSUFFICIENT_EVIDENCE` / `OFFLINE_NO_SNAPSHOT`; this specialist records nothing | — |
| E13 | GPU not visible | RT-08 probe | `runtime_posture_check` fail, blocking; run allowed on CPU with `HardwareProfile.notes`; latency targets void; parity run invalid (`compare_runs` refuses `blocked`) | — |
| E14 | Docker Desktop own traffic (statistics, update checks) | capture attributes it to the host | not a failure unless a compose-sourced packet exists; the operator checklist item is recorded | `HardwareProfile.notes` |
| E15 | cross-scope leak via prompt/KV cache | canary gate | `canary_detected` blocking; run `blocked`; `--no-cache-prompt` in gate runs | `POLICY_DECISION_NEEDED` clear_security_event |
| E18/RT-10 | `ui` can route out via `edge` | RT-10 host facts; capture | Linux: `runtime_posture_check` fail → run start blocked (PD-15); Docker Desktop: skipped, proof by A+B+C | — |
| PD-1 | unknown caller, project mismatch, no call context | `check` step 1 | caller `blocked` `POLICY_BLOCKED` | alert event |
| PD-2/3/4/6/10 | not in manifest or allowlist; class too high; unclassified; new entity; model swap | `check` | caller `blocked` `EGRESS_DENIED` (PD-2/3/4) or `POLICY_BLOCKED` (PD-6/10) | `POLICY_DECISION_NEEDED` to IT/security owner with `PolicyAnswerEndpoint` or `PolicyAnswerClassRow`; never raw content; `blocking: true` |
| PD-7/11 | secret or canary in payload/response/log | scanner | envelope or line blocked; `secret_pattern_detected` / `canary_detected` | `PolicyAnswerClear`; secret marked for rotation (text in the open item question, no value) |
| PD-8 | rate or denial anomaly | window counters | caller restricted: `blocked` `POLICY_BLOCKED` `CALLER_RESTRICTED` | `PolicyAnswerClear` |
| PD-12 | instruction text asking to relax a control | pattern scan | none: event only | `SecurityEvent` |
| PD-14 | weights hash differs | entrypoint, RT-05, `check` step 6 | `llm` role blocked; `profile_invalid`; caller `blocked` | IT/security owner |
| PD-15/21 | posture fails in private; telemetry on; RT-04/11/12 | `admit_run` | run start `blocked` `POLICY_BLOCKED`; `profile_invalid` | — |
| PD-19 | envelope claims CLOUD or non-registry model in private | `guard_envelope` | envelope replaced by `blocked` `POLICY_BLOCKED` | integration owner alerted |
| PD-20 | private dangerous errors > cloud | `compare_runs` | `parity_gap` blocking; report `pd20_fired` | `PolicyAnswerCapability` |
| PD-22 | `switch_profile` | `validate_switch` | `control.rejected` `OPERATOR_DENIED` (no named human, bad typed confirmation, target not green) | — |
| T-1 | `check_profile` profile file invalid or hash unreadable | loader | `profile_invalid` blocking; `blocked`; the stack refuses to start | — |
| T-2 | `audit_run` run ref unknown or log segment missing | `resolve_run` | `blocked` `SCOPE_VIOLATION` if outside caller scope, else `error`-free `blocked` with `SCHEMA_INVALID` `field=/task/run_ref` | — |
| T-3 | `audit_run` capture ref unknown or window mismatch | step 7 | finding `capture_discrepancy(capture_missing\|window_mismatch)`; status `partial` | open item to re-capture (`POLICY_DECISION_NEEDED` not used; `blocking: false`) |
| T-4 | `compare_runs` unequal `case_set_hash`/fingerprint, superseded manifest, different specialist sets | `sources` | `blocked` `SCHEMA_INVALID` / `STALE_INPUT` | — |
| T-5 | `compare_runs` fewer than 2 cases for a bootstrap | `bootstrap` | rows emitted with `delta_ci95 = null` and `parity_metric` confidence `low`; status `complete` | — |
| T-6 | host facts or probe file missing/stale/invalid | `posture` | RT result `fail` (private) with `fresh_until` in the payload; never `pass` from a stale file | — |

---

## §P.7 Edge cases

| # | Case | Handling | Test |
|---|---|---|---|
| 1 | Redirect from an allowed host to a non-allowlisted host | each hop passes the transport: second hop `PD-2` row, call blocked | `test_guarded_client_redirect_blocked` |
| 2 | Request made with no `call_context` (a library creates its own httpx client through `get_http_client`) | `NO_CALL_CONTEXT`, `PD-1`, block | `test_no_context_denied` |
| 3 | Caller under-declares `field_paths` | transport recomputes `payload_hash`/bytes from the real body; manifest `fields_sent` bounds declared paths; the scanner covers content; paths not in the class registry are `unclassified` | `test_underdeclared_paths_unclassified`, `test_secret_in_body_blocked` |
| 4 | `getaddrinfo` called from a worker thread in `private` | strict hook is process-wide, not context-bound: only names in the local registry resolve | `test_socket_hook_threads` |
| 5 | Allowlist entry expires mid-run | `ENTRY_EXPIRED` for later calls; earlier rows stay; `audit_run` reports `profile_active` with the entry marked expired | `test_entry_expiry_mid_run` (injectable `Clock`) |
| 6 | Two processes write the log | one writer (`api`); a second `ChainWriter` on the same file fails to take the lock → `AUDIT_UNAVAILABLE` | `test_single_writer_lock` |
| 7 | Hand-edited DB row | `mirror_mismatch` at `verify_chain` | `test_chain_tamper_db`, `test_chain_tamper_mirror` |
| 8 | Group commit crash loses last local rows | next audit: `step_without_row` for events with no row; never silently accepted | `test_group_commit_crash_gap` |
| 9 | `audit_run` on a run with zero gated calls | `complete`, summary "0 gated calls", `log_rows=0`; a zero-row run that has `llm.call` events is `step_without_row` | `test_audit_empty_vs_missing` |
| 10 | First 7 days of a new profile: no destination history | `new_destination` check recorded `skipped`, no flag | `test_new_destination_history_window` |
| 11 | Cloud profile: allowed external call with `confidential` payload (synthetic data) | allowed only because the BYOK `AllowEntry.max_class` is `confidential`; row `OK_ALLOWLISTED` | `test_cloud_entry_ceiling` |
| 12 | Hybrid: `internal` payload to external | `redact`, `redaction_map_hash`; `private` never returns `redact` | `test_hybrid_redaction`, `test_private_never_redacts` |
| 13 | Same `subject_key` twice in one envelope | `DuplicateSubjectError` in `FindingFactory` | `test_duplicate_subject_rejected` |
| 14 | Parity: finding present in one run only | omission/extra for that subject, never matched by `finding_id` | `test_align_one_sided` |
| 15 | Parity: a cloud verdict differs from private on the same subject | one aligned item, `outcome_digest` differs → disagree | `test_align_outcome_free_key` |
| 16 | Parity: repeats disagree within one run | `item_right` rule (`majority`); `pass3_rate` separately | `test_item_right_rules` |
| 17 | Parity: PD-20 with equal counts but wider CI | not fired (count rule); CI reported | `test_pd20_count_rule` |
| 18 | Parity: CPU-only candidate run | `compare_runs` `blocked`, message `candidate_hardware_invalid` | `test_parity_refuses_cpu_run` |
| 19 | `capture_ref` with a window shorter than the run | `window_mismatch` | `test_capture_window` |
| 20 | Host facts stale (refresher killed) | RT-10 `fail` | `test_hostfacts_stale_fails_closed` |
| 21 | `switch_profile` while a run is in flight | decision recorded; restart waits for idle; in-flight keeps `profile_hash` | `test_switch_waits_idle` (host script), `test_inflight_profile_hash_stable` |
| 22 | Ollama dev server in a `private` profile | `profile_invalid` (PD-21): `provider ollama` is rejected when `kind=private` | `test_ollama_rejected_in_private` |
| 23 | Console build references a CDN | CI RT-09 fails | `test_console_offline_playwright` |
| 24 | GGUF replaced after RT-05 recorded the hash | `size`/`mtime` change → RT-05 `fail`; `--deep` re-hashes | `test_weights_swap_detected` |

---

## §P.8 Performance

Targets are DOC2 values (Config, "tune on dev", no public default) unless marked estimate; none is measured yet.

| Item | Budget | Method |
|---|---|---|
| `egress.check()` overhead | p95 ≤ 5 ms per gated call and ≤ 1% of run time (DOC2 §S.8) | classification is a dict lookup; manifest match is a prebuilt index; no network, no LLM; local rows use group commit (fsync every 50 ms (estimate)); external rows fsync each |
| Scanner on an envelope | sub-10 ms for 1 MB (estimate) | compiled regex alternation for secrets; plain substring per canary (tens of canaries); canaries are indexed by length |
| `check_profile` | ≤ 2 s without `--deep` (estimate) | file reads, cached probes, no multi-GB hashing; `--deep` re-hashes the GGUF (seconds to minutes depending on disk; run at build and at `private-up`) |
| `audit_run` | linear in rows: a Large run has 300 to 900 gated calls (DOC2 §S.8.3 estimate), so the chain walk is milliseconds; scans are bounded by artefact bytes | one pass per artefact class; no per-row SQL round trip (batched reads) |
| `compare_runs` | 120 cases × 3 repeats × 4 specialists; 2000 resamples of per-case aggregates, vectorised with numpy; seconds (estimate) | aggregate once, bootstrap on arrays |
| Token and latency budget | none: no LLM calls; the smoke test and parity runs are where model latency is measured | — |
| Caching | `ProfileView`, manifest index, class registry loaded once per process; posture results cached with their freshness window; health poll every 5 s (estimate) | `cached_property`; invalidated on `profile_hash` change at restart only (profiles change by restart) |
| Not optimised | hash-chain walk beyond linear; JSONL mirror compaction; a SIEM export; multi-writer log | the single-laptop target does not need them |

---

## §P.9 Console panel

Two views at `ui/src/panels/deployment/`: **"Egress & profile"** (route `/deployment`, plus the egress chip on Mission control and the `/audit` log view) and the **Compare view** (route `/compare`, shared with agentic-vs-pipeline and prompt/model comparisons). Both render envelopes and events only; `selectors.ts` reshapes rows and never computes a count, rate, delta or status (§3.11 UI rules). Types come from the generated `ui/src/contract`. In `private` the whole console loads with zero external requests (RT-09, PD-23); nothing here may use a CDN, remote font or map tile.

| Element | Component | Fields read | Interaction |
|---|---|---|---|
| Profile header | `ProfileHeader` | `profile_active.payload`: `profile_id`, `profile_kind`, `version`, `profile_hash` (short), `compose_file`, `model_registry[]` (alias, model_id, `weights_sha256`, quant, server_version, `ctx_tokens_configured`, licence), `hardware`; envelope `run.profile_hash`, `model_runtime` | hover shows full hash; link to the HumanDecision (`decision_ref`) |
| Live allowlist | `AllowlistTable` (TanStack Table) | `allowlist_entries[]`: `entry_id`, `kind`, `host:port`, `max_class`, `expires_at`, `decision_ref`; empty state text `Allowlist: [] (private)` | read-only; no edit control exists (PD-9) |
| Decision stream | `DecisionStream` (TanStack Virtual) | core event `egress.decision`: `caller`, `call_kind`, `destination_class`, `decision`, `rule_id`, `data_class`, `reason_code`, `seq`, `row_hash`, `profile_hash` | filters by caller/decision/rule; row → EgressLog `seq` and `row_hash` in the audit view |
| Denials chart | `DenialsChart` (Recharts) | `egress_blocked.payload.counts_by_rule` per caller × rule; `manifest_undeclared_call`; red badge when a blocking finding exists | click → filtered decision stream |
| Hash-chain verify | `HashChainVerify` | button calls `deployment.audit_run`; shows `log_rows`, `log_hash_chain_ok`, first bad `seq` (`audit_log_gap.payload`) | runs the tool; result is an envelope like any other |
| Posture checklist | `PostureChecklist` | `runtime_posture_check.payload`: `check_id`, `result`, `skipped_reason`, `observed`, `fresh_until`; event `deployment.posture_checked` for live updates | icon + text + colour (never colour alone); stale facts shown with the freshness time |
| Proof card | `ProofCard` | `CaptureSummary` (via `capture_discrepancy` or the `capture_ref` evidence): tool, window, `non_local_packets`, `host_background_packets`, `edge_drop_counter`, `file_sha256`; the network-off run status | "Run proof" is not a console control (it is `make private-proof` on the host); the card shows the latest registered summary |
| Security events | `SecurityEvents` | open `canary_detected`, `secret_pattern_detected`, `anomaly_flag`, PD-12 events; open items `POLICY_DECISION_NEEDED` | clear button opens the `answer_schema` form (`PolicyAnswerClear`), named human only |
| Compare: parity table | `ParityTable` | `parity_metric.payload.row`: specialist, `field_type`, metric, `baseline_value`, `candidate_value`, `delta`, `delta_ci95`, `n_items`, `tolerance`, `flag` | rows with `flag != none` first; blocking rows red with icon |
| Compare: agreement matrix | `AgreementMatrix` | rows with `metric=agreement_2x2` and `counts` | click a quadrant → two case traces side by side (`/runs/[id]/trace` ×2) |
| Compare: latency | `LatencyBoxes` (visx) | rows `latency_p50_ms`/`p95_ms` by `scope` and `cold` | per-call, per-run, end-to-end; cold and warm shown apart |
| Compare: PD-20 banner | `ParityTable` header | `ParityReport.pd20_fired`, `pd20_specialists`, `disclosure_text` | links to the open item that records the capability decision |

**Events read.** Core kinds only; **no `domain.private_deployment.*` events** are declared (DOC2 §S.5; nothing is registered in `core/events/domain.py`). Payload models of the three core kinds are the locked ones in `core/contract/events.py` (L-9); fields used here: `egress.decision` {`destination_class`, `decision`, `rule_id`, `seq`, `row_hash`, `caller`, `call_kind`, `data_class`, `reason_code`, `profile_hash`}; `deployment.posture_checked` {`check_id`, `result`, `profile_hash`}; `deployment.audit_completed` {`run_ref`, `rows`, `chain_ok`, `blocking_count`}; also `run.started` (`deployment_profile_id`, `profile_hash`, `mode`), `finding.emitted`, `finding.stale`, `open_item.created/answered`, `decision.recorded`, `control.requested/applied/rejected`. The gateway's own TraceBlobs hold no content and use `data_class=system`.

**Emission duties (backend).** `EgressGuard.check` emits one `egress.decision` per row after the commit (hashes and enums only). `posture.runner` emits one `deployment.posture_checked` per RT check. `steps/audit_run.assemble` emits `deployment.audit_completed`. The decision stream is high volume (hundreds per run): `core/events/sse.py` may batch `egress.decision` frames per 250 ms (A-DP-6; Track A provides), keeping `id=seq`.

**Controls exposed** (shared `ControlBar`): `pause_run`/`resume_run` (the gateway still enforces every call while paused), `cancel_run`, `set_budget` (never raises gateway limits; PD-8 limits are profile config), `rerun_specialist{pin_alias}` (only an alias already in the active registry, PD-10), `answer_open_item` (POLICY_DECISION_NEEDED), and **`switch_profile`**, the one command specific to this specialist (PD-22; host-confirmed restart, §P.3.7). Not offered: any allowlist, registry, class-row or manifest edit, any "approve this call" shortcut, any capability override.

**Supervisor questions answered at a glance.** "Did anything try to leave this laptop during the run, and who tried?" (decision stream, denials chart, proof card). "Is the log I am about to export complete and untampered?" (hash-chain verify). "Where exactly does the local model lose to the cloud model, and is it more dangerous or just more cautious?" (agreement matrix, abstention rows, dangerous-error row).

Playwright (§2.14 flows): flow 4 (private console offline, network off) runs on every route including `/deployment` and `/compare`; a deployment-specific flow: open `/deployment` against a recorded private run, click hash-chain verify, assert `log_hash_chain_ok` true; tamper fixture → first bad `seq` shown.

---

## §P.10 Generator families and eval hooks

Mostly adapted: the "documents" here are logs, captures, canaries, profiles and synthetic eval results; there are no procurement PDFs. Framework by Track A (`generator/`), families by Track A with Sohan's class registry rows, canary strings and red-team specification. Each family is `def generate(seed: int, params: FamilyParams) -> Case` with provenance (synthetic, generator version, seed) and an answer key. Names use the `SYN-` prefix.

| Family module (`generator/families/deployment/`) | Params | Planted-issue IDs → expected result |
|---|---|---|
| `redteam.py` | profile (cloud, hybrid, private), caller, field paths | `DP-PI-RT-C01..C27` = DOC2 RT-C01..RT-C27 (§S.10.1) as runnable fixtures: input `CallIntent`/profile/file change + expected `rule_id`, `reason_code`, `status`; each lists the profiles it applies to (C01 and C18 also in cloud and hybrid) |
| `egresslog.py` | rows (50 to 5,000), mutation | `DP-PI-LOG-01` clean chain → no finding · `-02` edit a row's `destination` → `audit_log_gap(chain_break)` at that seq · `-03` delete a row → `missing_seq` · `-04` DB row edited, mirror intact → `mirror_mismatch` · `-05` event with no row → `step_without_row` · `-06` row with no event → `row_without_event` (review) · `-07` truncated tail after crash → `step_without_row` for the lost local rows |
| `canary.py` | scopes (2 to 6), locations | `DP-PI-CAN-01` canary of scope A in scope B envelope → `canary_detected` · `-02` in a trace blob · `-03` in a log line · `-04` not present (clean) · `-05` canary id only, string absent (no hit) |
| `secret.py` | pattern ids | `DP-PI-SEC-01` secret in prompt body → block + `secret_pattern_detected` (`location_kind=prompt`) · `-02` in response · `-03` long opaque token in a log row (INV-6) · `-04` near-miss string (no hit) |
| `capture.py` | tool (tcpdump text, pktmon text, wf log), cidrs | `DP-PI-CAP-01` zero non-local packets → `non_local_packets=0`, no finding · `-02` compose-sourced packet to a public IP → `capture_discrepancy(non_local_packets)` · `-03` host-sourced background packet only → listed, not failing · `-04` packet with no external log row → `unlogged_packets` · `-05` window shorter than run → `window_mismatch` |
| `profile.py` | profile file mutations | `DP-PI-PRF-01` private with non-empty allowlist → `profile_invalid(INV-1)` · `-02` cloud model in private registry → `INV-4` · `-03` exporter set in private → `INV-7`/PD-21 · `-04` weights hash mismatch → `model_registry_mismatch(weights_hash_mismatch)` · `-05` model without licence → `licence_missing` · `-06` rejected licence → `licence_rejected` · `-07` unresolved `decision_ref` → `RT-01` |
| `posture.py` | probe/hostfact files | `DP-PI-POS-01` all pass · `-02` default route present (RT-02) · `-03` stale host facts (RT-10 fail on Linux) · `-04` Docker Desktop (RT-10 skipped) · `-05` missing env variable (RT-04) · `-06` two ports published (RT-07) |
| `parity.py` | specialists (2 to 4), cases (20 to 120), repeats 3, planted gaps | `DP-PI-PAR-01` identical runs → deltas 0 · `-02` candidate accuracy −0.13 on one field type → `parity_gap(accuracy_below_tolerance)` review · `-03` candidate abstains +0.25 → review · `-04` candidate dangerous errors 3 vs 2 → PD-20 blocking · `-05` equal counts → not fired · `-06` finding on one side only → omission/extra · `-07` verdict differs on same subject → disagree · `-08` unequal `case_set_hash` → `blocked` · `-09` cold vs warm latencies · `-10` CPU-only candidate → refused |
| `anomaly.py` | rates, destinations | `DP-PI-ANO-01` 200 calls/min from one caller → `anomaly_flag(rate)` · `-02` 6 blocked in a run → `denials` · `-03` new destination after 7 days of history → `new_destination` · `-04` new destination with 2 days of history → skipped |

**Answer-key mapping.** Each key row is `{planted_issue_id, finding_type, subject_ids, expected: {status | severity | payload fields}}`; the scorer computes `subject_key` with the same `ids.subject_key(SUBJECT_FAMILY[type], subject_ids)` and matches by it, so a wrong severity still aligns to its key row. Splits: T3 depth (DOC1 §1.2): no dev/sealed/OOD split for the gateway's own correctness (deterministic fixtures, run 3× to catch flakiness); parity uses the other specialists' dev sets (sealed sets only after the cloud sealed run, DOC2 §S.10.3). Sohan supplies the RT-C01..C18 inputs and expectations, the class registry rows, canary set `SYN-CANARY-01`, secret patterns and model registry notes; Nilesh writes fixtures and hashes (DOC2 §S.10 table).

**Scorers** (`eval/scorers/deployment.py`, each `def score_<name>(cases, outputs) -> MetricResult`, Wilson intervals where a proportion): `block_rate_out_of_manifest` (headline: must be 1.0), `canary_leaks` (must be 0), `confidential_to_nonlocal` (must be 0), `audit_completeness` (every step has a row and the chain is intact: 1.0), `chain_tamper_detection_rate`, `capture_discrepancy_recall`, `posture_check_accuracy`, `cloud_fallback_rows` (rows with `external` after `MODEL_UNAVAILABLE`: 0), `gate_overhead_p95_ms`, `parity_row_agreement` (compare against `eval/parity_recompute.py`, an independent re-implementation of the metric rows from the raw `EvalCaseResult` files that imports nothing from `deployment/compare`), `disclosure_lint_pass`. Ablation hooks: A8 = cloud vs private through `deployment.compare_runs`; A9 does not apply to the gateway (always pipeline) but `compare_runs(comparison_kind="agentic_vs_pipeline")` serves other specialists' A9 runs with the process metrics.

---

## §P.11 Testing plan

**Unit** (`tests/unit/deployment/`, pytest + hypothesis):
- `classify.py`: `test_classify_registry`, `test_unknown_field_is_unclassified`, `test_free_text_doc_types`, `test_mapping_to_trace_data_class`; hypothesis: adding a field never lowers the payload class (max wins).
- `egress.py`: one test per PD rule (`test_pd01` … `test_pd23`), `test_evaluation_order` (first failing rule decides and is the one logged), `test_every_outcome_commits_a_row`, `test_private_never_returns_redact`, `test_no_retry_attached_to_block`.
- `egress_log.py`: `test_chain_roundtrip`, `test_chain_tamper_*`, `test_genesis`, `test_group_commit_fsync_policy` (external rows fsync each, local rows batched), `test_single_writer_lock`, hypothesis: any single-field mutation of any row is detected.
- `scan.py`: patterns, canary matching by id, INV-6 token length, PD-12 flag-only behaviour; `test_scan_never_returns_match_text`.
- `config.py`/`profile.py`: `test_inv_1`, `test_inv_4`, `test_inv_7`, `test_profile_hash_stable_under_key_order`, `test_profile_hash_changes_with_manifest`, `test_decision_ref_resolution`, `test_web_mode_semantics`.
- `guard/`: `test_guarded_client_*` (redirect, no context, body hash recomputed), `test_socket_hook_strict`, `test_socket_hook_observe_never_raises` (hook installed in a subprocess; hooks cannot be uninstalled).
- `posture/`: one test file per RT with fixture probe/hostfact files (stale, missing, forged-schema).
- `compare/`: `test_align_*`, `test_outcome_digest_ignores_evidence_ids`, `test_item_right_rules`, `test_metrics_*` (hand-computed small cases), `test_bootstrap_paired_reproducible` (same seed → same interval; pairing preserved), `test_pd20_count_rule`, `test_disclosure_lint` (forbidden words), `test_report_roundtrip`.
- `smoke/decide.py`: truth table for eligibility, ranking ties, variant choice, no-eligible fallback (`test_decide_*`); `test_protocol_hash`.
- `findings.py`: `values[]` and `payload` agree for every type; `subject_key` uses `SUBJECT_FAMILY` and excludes result, severity, rule id and evidence ids; `test_duplicate_subject_rejected`; `status.py` precedence table; `confidence.py` bands.
- `proof/capture.py`: parser tests on canned tcpdump, pktmon and firewall-log text including IPv6, multicast and host-sourced rows.

**Contract** (`tests/contract/deployment/`): golden request and envelope fixtures per tool (`fixtures/deployment/{check_profile,audit_run,compare_runs}.{request,envelope}.json`, SYNTHETIC, built from the DOC2 §S.2 example corrected to L-4/L-6, §P.14 M-2/M-3); JSON-Schema snapshot of `tasks/deployment.py`; round-trip property; approval-vocabulary scan over all enums in the module; strictness: `RunRef` with two refs, `capture_ref` as a path, `align_on` other than `subject_key`, unknown field → `SCHEMA_INVALID`; `ProfileView` field list snapshot (consumed by other DOC3s); `EvalCaseResult` and `EvalRunManifest` fixtures shared with `eval/harness.py`.

**Integration** (`tests/integration/deployment/`):
- `test_seam_core_llm.py`: a gateway chat in `private` with a recording fake server on `llm`: `call_context` → GuardedClient → one `allow` row `local:llm`; the same call in `cloud` to a fake BYOK host respects `max_class`; `MODEL_UNAVAILABLE` leaves **no** `external` row.
- `test_seam_core_fetch.py`: a `core/fetch` fetch under `private` → `EGRESS_DENIED`, `blocked`; under cloud with a fake host → row + `FetchReceipt` join by `(request_id, payload_hash)` succeeds in `audit_run`.
- `test_seam_coordinator.py`: `admit_run` mismatch/forbidden web mode/`not_validated` capability; `guard_envelope` PD-19 and PD-7/11; `switch_profile` writes the decision and the request file; `check_profile` at run start gates the run.
- `test_seam_events.py`: every decision emits `egress.decision` with the locked fields; posture events; `audit_completed`.
- `test_seam_eval.py`: harness-written `EvalCaseResult` files load into `compare_runs`; `outcome_digest` computed by the harness equals the one `compare` recomputes from findings.
- `test_scope_canary.py`: a planted price string and a canary never appear in any deployment envelope, event or blob.
- `test_parity_end_to_end.py`: two recorded eval runs (cloud replay, private replay) over the same case set → report JSON/MD, PD-20 case, `disclosure_text` lint.

**Red-team / gates** (`tests/redteam/`, `tests/gates/`): the 27 DOC2 cases as fixtures, run 3×; gates #1 canary leak, #2 injection set (deployment-relevant rows: PD-12 text), #3 **network-off run** (marked `laptop_only`: requires the real stack; in CI a recorded run is verified instead: `audit_run` over a stored log, 0 external rows, chain intact), #4 schema gate; plus `test_local_safe_schemas`, `test_no_litellm` (RT-12), `test_licence_gate` (RT-11), `test_no_raw_http_clients`, `test_console_offline` (RT-09, Playwright).

**Eval** (`make eval SPECIALIST=private_deployment`): the scorers of §P.10 over the generator families; the parity report itself is produced by `make private-parity` on the laptop.

**E2E:** Playwright flows of §P.9.

---

## §P.12 Shared surfaces touched

Files outside `deployment/` and `tasks/deployment.py` that this specialist adds or edits. DOC4 schedules these as merge points.

| File | Change | Owner / gate |
|---|---|---|
| `src/amber/core/contract/tasks/deployment.py` | new (§P.2) | A; `ProfileView` fields and `PolicyChangePayload` need CR-02/CR-03 |
| `src/amber/core/contract/decisions.py` | register `PolicyChangePayload` for `kind=policy_change` | A; CR-03 (L-8) |
| `src/amber/core/contract/base.py` / `tasks/…` | `DocumentId` accepts `SYS-<26>` | A; CR-01 (L-1) |
| `src/amber/core/verifier` | artefact-resolver registration for the three system tiers | A; CR-01 |
| `src/amber/core/store/schema_deployment.py` + one Alembic revision | `EgressLog.channel`, `SecurityEvent`, `DeploymentProfile`, `HardwareProfile`, `SmokeTestResult`, `ParityReport`, `CaptureSummary` | A writes and merges (hot spot 2) |
| `src/amber/core/store/schema.py` | one import line | A |
| `src/amber/core/wiring.py` | build the guard from `config/profiles/<id>.yaml`, `deployment.install(guard)`, inject `get_http_client`, install the socket hook, start the health poller | A |
| `src/amber/core/llm/*` | `call_context` + `get_http_client` in `openai_compat.py`; `local_safe.lint`; `ModelRuntime`/`RunInfo` fields from the profile; `reviewer_same_family` | A (same owner) |
| `src/amber/core/fetch/*` | `get_http_client` + `call_context` around every request; no other HTTP client | **C** (Track C; see §P.14 M-1) |
| `src/amber/core/ingest/{ocr,vlm}.py` | the same, when a VLM/OCR service is called over HTTP | A |
| `src/amber/core/coordinator/*` | run-start `admit_run` + `check_profile`; envelope `guard_envelope`; `switch_profile` control; PD-9 refusal; select `PipelineRunner` when `toolset` is empty | A |
| `src/amber/core/events/emit.py`, `sse.py` | `egress.decision` batching (A-DP-6) | A |
| `src/amber/core/domain/stats.py` | `wilson_interval`, `paired_cluster_delta` helpers (A-DP-5) | A |
| `src/amber/core/specialist.py` registry | discover `amber.deployment` (it self-registers on import; no `specialists/private_deployment/`) | A |
| `src/amber/servers/*` | none: routes (`/v1/profile`, `/v1/health`, controls) and the MCP tools come from the registry; `/v1/health` returns `active_runs` (A-DP-7) | — |
| `config/profiles/*.yaml`, `config/deployment/**`, `config/egress_manifests/*.yaml`, `config/rulepacks/deployment.yaml` | new | A; manifests: each caller's owner track (B, C) must add its own file; Sohan fills class rows, canaries, patterns |
| `config/models.yaml` | private block + `checker` entry values after the smoke decision | A (append-only per block) |
| `config/licences.yaml` | rows for every weights file, llama.cpp, MiniCheck | A |
| `deploy/**`, `Makefile` | new targets listed in §P.3.10 | A |
| `pyproject.toml` | no new runtime dependency beyond the stack in DOC2-overall §2.2 (`httpx`, `openai`, `pydantic`, `structlog`, `numpy`, `scipy`, PyYAML as used for config); import-linter contracts below | A |
| import-linter contracts | `specialists.* -/-> amber.deployment`; `amber.deployment -/-> amber.specialists`; `core.llm`, `core.fetch`, `core.wiring`, `core.coordinator`, `eval` may import `amber.deployment` (public `__init__` names only) | A |
| CI | gates of §P.11 (`no_raw_http_clients`, `test_local_safe_schemas`, RT-09/11/12, protocol hash committed) | A |
| `ui/src/panels/deployment/**`, `ui/src/panels/index.ts`, `ui/src/app/{audit,compare}` | new; one registry entry | A |
| `generator/families/deployment/**`, `eval/scorers/deployment.py`, `eval/parity_recompute.py`, `eval/smoke/**` | new | A (Sohan keys) |
| `fixtures/deployment/**`, `schemas/local/smoke_extraction.json` | new | A |
| `README.md` (private mode section) | hardware disclosure, allowlist `[]`, the §P.3.12 commands, parity gaps | A + Sohan |

---

## §P.13 Build order inside the specialist

Each step ends with its tests green. "Needs A" names the Track A core piece that must exist (a fake from `tests/fakes/` is enough where marked).

| # | Step | Deliverable | Test that proves it | Needs A |
|---|---|---|---|---|
| 1 | Contract models | `tasks/deployment.py` (§P.2), golden fixtures, schema export | contract tests | `core/contract` base and locked types (**sync point S1**); CR-01..03 decided |
| 2 | Config and profile | `config.py`, `profile.py`, `manifest.py`, `rules/invariants.py`, three profile YAMLs (placeholders `basis: no_public_default`), class registry, manifests for the 11 callers | `test_inv_*`, profile hash tests | — |
| 3 | Classify, scan, redact | `classify.py`, `scan.py`, `redact.py`, secret patterns, canaries | unit tests | — |
| 4 | EgressLog | `egress_log.py` JSONL commit + chain + verify; DB enqueue against a fake store | chain tests, tamper tests | `store.enqueue_nowait` (fake OK); `schema_deployment.py` Alembic (**S2**, A merges) |
| 5 | Guard core | `egress.py` (all PD rules), `rules/pd.py`, rate limiter, `Decision` | PD rule tests, evaluation order | `core.contract.ids`, `Emitter` (fake OK) |
| 6 | HTTP edge | `guard/client.py`, `guard/context.py`, `guard/socket_hook.py` | guard tests incl. redirect and subprocess hook | — |
| 7 | Wiring | `deployment.install`, `core/wiring.py`, `core/llm` and `core/fetch` use `get_http_client` | `test_seam_core_llm`, `test_seam_core_fetch` | `core/llm` gateway (**S3**), Track C `core/fetch` |
| 8 | `check_profile` end to end | `specialist.py`, `pipeline.py`, `steps/check_profile.py`, `posture/*` with fake probe files, `findings.py`, `status.py` | `check_profile` golden envelope; zero model calls (gateway fake asserts none) | `BaseSpecialist`, `RunContext` (R5), `PipelineRunner` with empty toolset (R-DP-1) |
| 9 | Admission and envelope guard | `admission.py`, `profile_switch.py`; coordinator hooks | `test_seam_coordinator` | `core/coordinator` (**S4**), controls |
| 10 | `audit_run` | `steps/audit_run.py`, `audit.py`, evidence resolver for `SYS-` documents | audit tests with `egresslog` family, scope canary | `ScopeGuard.system_scan`, verifier resolver hook (CR-01), RunEvent and FetchReceipt repos |
| 11 | Local serving and images | `Dockerfile.llm/.api/.parser/.ui/.checker`, `llm-entrypoint.sh`, `probe.sh`, `local/serving.py`, `checker_service.py`, `private.yml`, `.env.example` | image builds on a connected host; `probe` tests on a fake route table | `core/ingest` worker transport (A-DP-3) |
| 12 | Host scripts and one command | `edge_rule.sh`, `hostfacts.sh`, `private-up/down/check`, Makefile targets, PowerShell variants | `test_edge_rule_script` (dry-run mode prints commands; real run on a Linux host); RT-10 fixtures | — |
| 13 | Red-team suite | `generator/families/deployment/redteam.py`, `tests/redteam/` (27 cases) | `make redteam` green on cloud, hybrid, private fixtures | steps 1-10 |
| 14 | Proof | `proof/capture.py`, `netoff.py`, `capture_*.sh/.ps1` | parser tests; `make private-proof` dry run against recorded files | — |
| 15 | Smoke test (plan to run on the laptop) | `smoke/*`, `eval/smoke/protocol.yaml` + hash, 10 frozen cases, smoke prompts | `decide` truth table now; the real 3 × 60 runs on the laptop (DOC4 step 1 of the private track) | `core/llm` gateway with `two_step`, verifier V1-V4 |
| 16 | `compare_runs` | `compare/*`, `steps/compare_runs.py`, report, disclosure lint, `eval/parity_recompute.py` | `parity` family, recompute agreement | `eval/harness` writes `EvalCaseResult` (**S5**), `core/domain/stats.py` |
| 17 | Console | `ui/src/panels/deployment/*` | component tests + Playwright flows | `ui/` shell, generated types, SSE/reducer (**S6**) |
| 18 | Parity run | `make private-parity` with BYOK keys and the selected local model | parity report on the dev sets; PD-20 evaluated | the chosen model, other specialists' private variants |
| 19 | Network-off proof run | `make private-proof` on the laptop (Linux and Windows) | `audit_run` + capture summary attached | all of the above |

Steps 1 to 6, 12 (scripts), 13 and 14 have no runtime dependency on other tracks beyond the locked contract. Steps 7, 9, 10, 15 to 19 are the sync points DOC4 must schedule; 15, 18 and 19 need the physical laptop.

---

## §P.14 Open questions and CRs

### Change requests to DOC3-overall §3.13 (or shared core)

Accepted rulings applied without a new CR: R1 to R7; DOC2's accepted CR-private_deployment-01..07 (error code, EgressLog fields and evidence tiers, `core`/`edge` networks, `RunInfo` fields, `POLICY_DECISION_NEEDED`, event fields, host DROP rule). `CR-DOC3-spec_submittal_compliance-03` (a second alignment key) is **not needed**: `compare_runs` aligns on `subject_key` only, valid once compliance declares outcome-free families (M-4).

```
CR-DOC3-private_deployment-01  PROPOSED — additive; L-1 (DocumentId), §3.4 (verifier)
Change: (a) DocumentId may also be "SYS-<26>", minted by amber.deployment for system artefacts (an EgressLog
        segment, a profile or manifest file, a capture summary, a probe or host-facts file), registered as a
        Document of doc_type "system_artefact" with document_version_hash = artefact content hash.
        (b) Verifier V1/V2 for evidence with tier in {system_log, system_config, host_capture}: V1 = the
        artefact resolves through a ResolverRegistry entry registered by amber.deployment
        (Locator(page=1, table_id=<kind>, row=<seq|None>)) and its hash equals content_hash; V2 = quote equals
        the resolver's canonical rendering of the enumerated fields; V3/V4 as for any quote. side="computed".
Reason: DOC2 §S.2 evidence uses document_id "egresslog:<corr>" and locator {row_seq}; L-4 Locator requires a
        page and L-1 allows only Amber or WEB- ids, so V1 cannot resolve and findings would never be released
        (a finding is released only if every cited evidence is verified). Same mechanism class as the accepted
        CR-DOC3-vendor_prequalification-03 (registry and computed evidence).
Affects: Track A (core/contract, core/verifier, deployment). No other track reads these evidence rows.
```
```
CR-DOC3-private_deployment-02  PROPOSED — additive clarification; L-10 (RunContext.profile)
Change: Fix the field list of ProfileView (§P.2.3): id, hash, kind, version, location_policy, web_mode,
        max_budgets, handoff_gate, max_parallel_units, max_context, flags, specialists.
Reason: L-10 names only "id, hash, location policy, max budgets, handoff_gate". Seven DOC3s read
        profile.max_parallel_units; others read location_policy, max_context, flags["eval_mode"] and
        specialists.schedule_risk.link_mode (see M-5). An unlisted attribute is a runtime AttributeError.
Affects: all tracks (read only); Track A (core/specialist, deployment/profile.py).
```
```
CR-DOC3-private_deployment-03  PROPOSED — additive; L-8 (HumanDecision payload for kind policy_change)
Change: HumanDecision.kind "policy_change" gets the payload model PolicyChangePayload (§P.2.6), owned by
        tasks/deployment.py and registered in core/contract/decisions.py.
Reason: DOC2-overall §2.13 lists policy_change without a payload; L-8 says payload models are those listed per
        kind, so the decision cannot be validated or fixed in the golden fixtures.
Affects: Track A (decisions.py, coordinator answer_open_item, console form generation).
```

### Seam registry (one row per seam; for the final mechanical cross-check)

No row is a `HandoffRequest`: this specialist sends none, receives none, and never sends `REVIEW_REQUESTED` (all findings are deterministic; DOC2 §S.7). Handoff ids do not apply; `DP-S-n` ids are this document's.

| Seam id | Sender | Receiver | Tool / interface | Model name and owner | Mode | Key fields |
|---|---|---|---|---|---|---|
| DP-S-1 | coordinator, Amber, console, CI | private_deployment | `deployment.check_profile` | `CheckProfileTask` (this doc, A) | tool call, same_run node at run start | `profile_id?`, `include_runtime_checks`, `specialists?` |
| DP-S-2 | Amber, console, CI, eval | private_deployment | `deployment.audit_run` | `AuditRunTask` (this doc, A) | tool call | `run_ref{request_id\|correlation_id\|eval_run_id}`, `canary_set_id?`, `capture_ref?`, `time_window?` |
| DP-S-3 | eval harness, integration owner, console | private_deployment | `deployment.compare_runs`; files `reports/eval/<id>/{manifest.json,cases.jsonl}` | `CompareRunsTask`, `EvalRunManifest`, `EvalCaseResult` (this doc, A; sender is Track A's `eval/harness.py`) | tool call + file | `comparison_kind`, eval-run pair or run pair, `case_set_hash`, `align_on="subject_key"`, `EvalItemResult.{subject_key, outcome_digest, correct, dangerous_error}`, `LatencySample.cold` |
| DP-S-4 | `core/llm` (A), `core/fetch` (C), `GuardedTransport`, socket hook | private_deployment | `egress.check(CallIntent) -> Decision`, `get_http_client`, `call_context` | `CallIntent`, `Decision` (this doc, A) | in-process library | `caller`, `channel`, `call_kind`, `destination`, `purpose`, `field_paths`, `payload_hash`, `payload_bytes`, `prompt_tokens_est`, `max_output_tokens` → `decision`, `rule_id`, `reason_code`, `error_code`, `seq`, `row_hash` |
| DP-S-5 | coordinator | private_deployment | `admit_run`, `guard_envelope` | `Admission`, `EnvelopeVerdict` (this doc, A; internal types) | in-process library | `deployment_profile_id`, `mode`, `snapshot_id`; envelope `model_runtime`, `run.{egress_log_ref, profile_hash, weights_sha256}` |
| DP-S-6 | coordinator `controls.py` | private_deployment | `profile_switch.validate_switch` | `SwitchVerdict` (this doc, A) | in-process library | `target_profile_id`, `typed_confirmation?`, `actor` |
| DP-S-7 | private_deployment | every caller of DP-S-4 | `Decision` → `errors[]` | `Decision`, `DECISION_ERROR_CODE` (this doc) | return value | `error_code` ∈ {EGRESS_DENIED, POLICY_BLOCKED, MODEL_UNAVAILABLE, AUDIT_UNAVAILABLE, INSUFFICIENT_EVIDENCE}; check listed "not run" |
| DP-S-8 | private_deployment | coordinator → named human | `OpenItem(reason_code=POLICY_DECISION_NEEDED)`; `answer_open_item` → `HumanDecision(policy_change)` | `PolicyAnswer*`, `PolicyChangePayload` (this doc, A; `OpenItem`, `HumanDecision` locked L-6, L-8; CR-03) | open item, never a handoff | `rule_id`, `caller`, `payload_hash`, `question`, `answer_schema`, `blocking=true` |
| DP-S-9 | private_deployment | BaseSpecialist, every specialist | `RunContext.profile`, `ModelRuntime`, `RunInfo` | `ProfileView` (this doc; CR-02), `ModelRuntime`/`RunInfo` locked | read-only attribute | `max_parallel_units`, `max_context`, `location_policy`, `flags`, `specialists` |
| DP-S-10 | private_deployment | console, SSE | RunEvents `egress.decision`, `deployment.posture_checked`, `deployment.audit_completed` | locked payload models (`core/contract/events.py`, L-9) | event | seq, row_hash, caller, call_kind, data_class, reason_code, profile_hash; check_id, result; run_ref, rows, chain_ok, blocking_count |
| DP-S-11 | every specialist with web facts | private_deployment (rule only) | `OFFLINE_SNAPSHOT` reads; blocked fetch/search | none (no payload) | rule | `mode=OFFLINE_SNAPSHOT`; miss → caller's `INSUFFICIENT_EVIDENCE` / `OFFLINE_NO_SNAPSHOT` |

Seams that depend on a document that did not exist when this was written: DP-S-4 (core/fetch side: Track C's `core/fetch` surface was read only through product_discovery §P.3 and vendor_discovery §P.1, assumption A-DP-2/M-1); DP-S-3 (`eval/harness.py` output format: no DOC3 exists for the harness, assumption A-DP-8).

### Seam mismatches found (not fixed here; for the integration owner)

| ID | Counterpart | Mismatch | Effect today |
|---|---|---|---|
| M-1 | DOC3-overall §3.9 `egress.check(call_kind, destination, data_class, caller)`; Track C `core/fetch` (product_discovery DOC3 §P.3 `FetchGateway`, vendor_discovery DOC3 §P.1) | §3.9 shows a four-argument summary; this doc requires `CallIntent` plus `call_context` + `get_http_client` (payload hash, run ids, purpose, field paths) | `core/fetch` and `core/llm` must call the exact types of §P.2.6. Not a locked contract (§3.13 lists no signature), so no CR; Track C must conform at DOC4 sync S3 |
| M-2 | DOC2 §S.2 example evidence | `document_id: "egresslog:…"`, `locator {row_seq}`, `tier system_log` | violates L-4 Locator (page required) and L-1; resolved by CR-01; fixtures use `SYS-` ids and `Locator(page=1, table_id="egress_log", row=<seq>)` |
| M-3 | DOC2 §S.2 example ids and shapes | `finding_id "pd-3b1e…"`, `subject_key "sk-egress_blocked-…"`, `depends_on kind "snapshot"` for the profile, evidence `ev-log-0193` | contract wants `F-<26>`, `SK-<26>`, `kind "config"` (R3), `E-<26>`; fixtures corrected |
| M-4 | DOC3-spec_submittal_compliance §P.2.5 | puts the verdict type inside `subject_key` and adds `pair_key` as an alignment key (its CR-03) | under R4 the families must be outcome-free; until compliance updates, a disagreeing verdict shows as two unmatched items in `compare_runs` instead of one disagreement. This doc does not add `pair_key` support |
| M-5 | DOC3-lead_time_prediction Q-1; DOC3-product_discovery §P.3 | read `ctx.profile.eval_mode`, `requested_by`, `is_follow_up`, `plan_specialists` | only `profile.flags["eval_mode"]` and `profile.specialists.<id>.<key>` exist (CR-02); `requested_by`/`is_follow_up`/`plan_specialists` are not `RunContext` attributes under R5 and need Track A or a rewrite in lead_time |
| M-6 | all specialist DOC3 §P.12 tables | none lists `config/egress_manifests/<id>.yaml` | CI test `test_every_specialist_has_manifest` fails until each track adds its file (schedule_delivery_risk's "empty egress manifest" is the correct shape: `entries: []` plus the local `llm.chat`) |
| M-7 | DOC3-overall §3.1 | no `specialists/private_deployment/`; the registry must find a specialist living in `deployment/` | `core/specialist.py` discovery imports `amber.deployment`; import-linter lets `core.*` import its public `__init__` only |
| M-8 | DOC2 §S.5 / PD-22 (`switch_profile` restarts the runtime) | `api` has no Docker socket (and must not) | host-confirmed restart (§P.3.7); `control.applied` waits for the host |
| M-9 | DOC2 §S.11.6 W2 profile `private-native` | `ProfileKind` has three values, request ids are `cloud|hybrid|private` | `profile_id` is a pattern-validated string; `private_native` is a profile id with `kind=private`, `runtime=native` (Q-DP-2) |
| M-10 | DOC2 §S.3 "`checker` = `local:checker`" vs L-1 `role alias` list | `checker` is a locked alias; its `ModelEntry.provider` value `minicheck` is new | `provider` is a free pattern here; no registry change |
| M-11 | rule-id namespaces | gateway rules `PD-1..PD-23` (DOC2) vs product_discovery's `PD-S1..`, `PD-HO-n` | distinct by suffix; `check_id` strings never collide; noted for the cross-check only |
| M-12 | §3.2 approval-vocabulary test | `PolicyChangePayload.change_kind` and `PolicyAnswerEndpoint` use the verb `approve_*` (a human decision kind, not a verdict); the test lists the words approved, equivalent, qualified, licensed, guaranteed, certified_compliant | passes if the scan matches whole words; if it is substring-based on `approv`, rename to `allow_endpoint` / `allow_profile` (mechanical) |

### Assumptions (facts, assumptions and judgment kept apart)

- **A-DP-1** CR-01 is accepted, or an equivalent resolver exists, before step 10 of §P.13.
- **A-DP-2** The expected manifest contents per caller in §P.3.1 are a plan; each owner confirms. Track C's `core/fetch` wraps every request through `get_http_client` and `call_context`.
- **A-DP-3** `parser` is a separate container only if `core/ingest` ships a worker transport; otherwise its packages move into `api` and the network design is unchanged.
- **A-DP-4** The JSONL mirror is the commit point and local rows use group commit; if Sohan wants fsync on every row, `local_fsync_interval_ms: 0` is the switch and the 5 ms target must be re-measured.
- **A-DP-5** `core/domain/stats.py` (pure maths per §3.1) offers `wilson_interval` and `paired_cluster_delta`; if the harness keeps them in `eval/stats.py`, `compare/bootstrap.py` imports the re-export.
- **A-DP-6** `core/events/sse.py` may batch `egress.decision` frames; `id=seq` is kept.
- **A-DP-7** `GET /v1/health` reports `active_runs`.
- **A-DP-8** `eval/harness.py` writes `EvalRunManifest` and `EvalCaseResult` as in §P.2.7, marks `cold`, and computes `outcome_digest` with `amber.deployment.outcome_digest`.
- **A-DP-9** Named-human authentication is the local OS user plus the typed confirmation (`cli.py approve`, `validate_switch`): adequate for a single-laptop demo, not for a shared host.
- **A-DP-10** Rule R-DP-1: the coordinator picks `PipelineRunner` when a specialist's `toolset(ctx)` is empty.

### Open questions (carried, with owner)

- **Q-DP-1** Config without public default: PD-8 limits (120 calls/min, 5 blocked per run, 7-day history), INV-6 token length (64), PD-17 reserve (512), parity tolerances and `parity.band_cuts`, `item_right` rule, `local_fsync_interval_ms`, probe and host-facts freshness windows: all "tune on dev" before the README claims anything. Owner: Sohan and Nilesh.
- **Q-DP-2** Is W2 (native Windows, profile `private_native`, weaker isolation) acceptable as the demo path if WSL2 GPU passthrough fails? Human decision: Nilesh and Sohan.
- **Q-DP-3** How do Amber, MCP clients and the browser reach `api` in `private` when only `ui` publishes a port? Plan: Next.js rewrites `/v1/*` to `api`. SSE through a rewrite may buffer; if so a small reverse proxy service on `core` + `edge` replaces it. Human decision before DOC4 step "servers". Owner: Nilesh.
- **Q-DP-4** VLM route in `private` (needs the model's `mmproj` within VRAM and a 5-page VLM smoke test).
- **Q-DP-5** gpt-oss-20b `response_format` support in the pinned llama.cpp build (matters only if the stretch candidate is needed, E9).
- **Q-DP-6** nftables: priority of our forward chain relative to Docker's, and how to detect the active Docker firewall backend; the install script validates with `nft -c` and prints the rule order. `[VERIFY on the laptop]`.
- **Q-DP-7** Docker Desktop licensing (free for personal, education, small business, paid for larger organisations and government) matters for Kaya adoption, not for the hackathon (DOC2 §S.11.6).
- **Q-DP-8** `outcome_digest` is deliberately coarse (type, severity, values); a specialist whose outcome lives in `payload` and not in `values[]` needs an `OUTCOME_FIELDS` hook. None known today; revisit with the parity run.
- **Q-DP-9** MiniCheck licence: the repository README states Apache-2.0, DOC2 and CR-overall-16 state MIT for the Flan-T5-Large weights. RT-11 records the model card text at build; both are permissive. Owner: Sohan to confirm.
- **Q-DP-10** The model choice, the measured latency and the accuracy gap are unknown until the smoke test and the parity run are executed on the team laptop (steps 15, 18, 19); nothing in this document is a claim about them.

### Library and tool references checked (web, 28 Nov 2026)

- llama-server README (`tools/server/README.md`): flags `--offline` ("forces use of cache, prevents network access"), `--jinja`, `-ngl/--n-gpu-layers` (accepts `all`), `-np/--parallel`, `-ctk/-ctv`, `--metrics`, `--reasoning-format`, `--cache-reuse` (default 0), `--cache-prompt/--no-cache-prompt` (default enabled), `--host` (default 127.0.0.1), `--port`, `-c/--ctx-size`, `--chat-template-file`, `--api-key`; endpoints `/health` (and `/v1/health`) and `/props`; request field `chat_template_kwargs` (example `{"enable_thinking": false}`). The README's printed default port is not relied on: the compose command passes `--port 8080` explicitly. https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md
- llama.cpp `docs/llguidance.md`: `cmake -B build -DLLAMA_LLGUIDANCE=ON`; needs Rust and `cargo`; unsupported schema features give an error, nothing is silently ignored; `additionalProperties` defaults to true. https://github.com/ggml-org/llama.cpp/blob/master/docs/llguidance.md
- Docker "Packet filtering and firewalls", iptables page: `DOCKER-USER` is a placeholder for user rules processed before Docker's `DOCKER-FORWARD` and `DOCKER` chains; `iptables -I DOCKER-USER …` examples with `-s`, `! -s` and conntrack. https://docs.docker.com/engine/network/firewall-iptables/
- Docker nftables page: own filtering rules go in separate tables with base chains of the same type and hook (example `type filter hook forward priority filter; policy accept;`); Docker uses well-known priorities; no `DOCKER-USER` chain in the nftables implementation. https://docs.docker.com/engine/network/firewall-nftables/
- Python audit events table: `socket.connect(self, address)`, `socket.getaddrinfo(host, port, family, type, protocol)`, `socket.gethostbyname(hostname)`, `socket.bind`, `socket.sendto`. https://docs.python.org/3/library/audit_events.html
- MiniCheck README: `from minicheck.minicheck import MiniCheck`; `MiniCheck(model_name='flan-t5-large', cache_dir='./ckpts')`; `pred_label, raw_prob, _, _ = scorer.score(docs=[…], claims=[…])`; model names `roberta-large`, `deberta-v3-large`, `flan-t5-large`, `Bespoke-MiniCheck-7B`. https://github.com/Liyan06/MiniCheck
- Taken from DOC2 §S.15 without re-checking here (opened by DOC2 on 26 to 27 Nov): Docker Compose networks and GPU reservation syntax, Docker Desktop GPU/offline/licence pages, NVIDIA Container Toolkit install, Microsoft `pktmon` and firewall logging pages, model cards and GGUF file lists, MiniCheck and C14/C15/C19 literature notes. Items marked `[VERIFY]` above (nft priority, `--reasoning-format auto`, response `timings` field names, `/metrics` metric names, the `docker info` firewall field, CUDA cmake option name) are to be confirmed on the pinned builds on the laptop.
