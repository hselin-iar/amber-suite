# Track C C13 — Private-Mode Parity & Pre-SP10 Gap Report

**Date:** 2026-12-03  
**Scope:** `lead_time_prediction`, `product_discovery`, `vendor_prequalification`, `vendor_discovery` (DOC4 C13).

## Replay Parity Summary (Fake Local Two-Step vs Cloud)

| Specialist | Private Path Verified | Parity Check Result |
|---|---|---|
| `lead_time_prediction` | `pre_validate` blocks `ONLINE` (`EGRESS_DENIED`), `toolset()` omits live fetch, `lt_quote_extract_local_v1` two-step replay (`fixtures/llm/lead_time/check_quote_private.json`) | Bit-identical `output_hash` across 5 network-off dev cases; `check_quote` matches cloud (`normalized_days = 84`); `MODEL_UNAVAILABLE` releases nothing without cloud fallback |
| `product_discovery` | `pre_validate` blocks `ONLINE` (`POLICY_BLOCKED`), `toolset()` registers `search_snapshot` only (`search_web` & `registry_lookup` absent), local-safe flat schemas, `pd_*_local_v1` two-step replay (`fixtures/llm/product_discovery/value_sample_private.json`) | Cloud vs private `value_sample` both produce `MET_BY_EVIDENCE`; mismatched value stays `UNKNOWN` (`false-MET = 0`); `MODEL_UNAVAILABLE` releases nothing without cloud fallback |
| `vendor_prequalification` | `registry_checks.mode = "live"` yields `not_assessed(egress_denied)` + `EGRESS_DENIED` with zero HTTP calls; `toolset()` replaces `record_claim` union with flat per-kind claim tools; `pq_coverage_local_v1` two-step replay (`fixtures/llm/prequal/coverage_private.json`) | Cloud vs private `coverage` both preserve numeric `criterion_status = "met"` and `coverage_term_issue`; `check_expiry` runs with `MODEL_UNAVAILABLE`; `assess_vendors` releases nothing on `MODEL_UNAVAILABLE` |
| `vendor_discovery` | `pre_validate` blocks `ONLINE` (`POLICY_BLOCKED`), `toolset()` omits `search_web` & `registry_lookup` and flattens `propose_candidate`/`fetch_page`, `vd_extract_local_v1` two-step replay (`fixtures/llm/vendor_discovery/listing_private.json`) | `recheck_entities` runs code-only even when local model is down (`MODEL_UNAVAILABLE`); `find_vendors` two-step replay extracts `"Synthetic Supply"`; `MODEL_UNAVAILABLE` releases nothing without cloud fallback |

## Honest Gap List (Pre-SP10)

1. **SP10 Local Weights & Reference-Box Execution Missing:** `config/models.yaml` does not yet contain the SP10 `private` model block or `minicheck` `checker` entry (`SYNC: waits SP10`), and Yash's GPU reference-box smoke run (`3 x 60`) has not executed yet; all C13 runs use recorded two-step `FakeOpenAIServer` replays (`tests/unit/llm/fake_openai.py`) against the real `LLMGateway` two-step local-safe pipeline (`to_local_safe` + `post_validate`).
2. **`deployment.compare_runs` Pending Track A (A13):** `src/amber/deployment/compare.py` (`compare_runs`) is owned by Track A (not yet landed on `main`), so cross-run `subject_key` alignment metrics and GPU `vram_peak_mb` / `tokens_per_s` telemetry will be attached after A13 and SP10 land.
3. **Full Agentic Multi-Turn Tuning:** This pre-SP10 increment covers deterministic pipeline two-step private prompts, `ToolSet` local-safe schema compliance (`local_safe.lint == []`), egress boundaries, and `MODEL_UNAVAILABLE` fail-closed behavior; full live-weight local agentic `pass^3` calibration awaits real weights on the reference box.
