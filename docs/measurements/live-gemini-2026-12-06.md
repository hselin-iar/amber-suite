# Live Gemini Free-Tier Measurements (`SYN-DC1-GEN`, 2026-12-06 / 2026-12-07)

Measured in `feat/a-live-gemini` (`~/amber-a-live`) using real Google Gemini API free-tier endpoints (`https://generativelanguage.googleapis.com/v1beta/openai`) on synthetic `SYN-*` hero requests in **agentic** mode via `LiveWiring` (`tests/e2e/live_run.py`).

> **Scope & Limitations**
> - **Synthetic data only (`SYN-*`):** free-tier prompts may be retained by Google; no real client data was used.
> - **Accuracy & Parity Unmeasured:** these runs measure end-to-end orchestration, latency, call counts, tokens, and failure modes under live free-tier rate limits (`AMBER_LIVE_LLM_RETRIES=4`). Gold accuracy (`make eval SPLIT=dev`), cloud-vs-private parity (`make private-parity`), and held-out `SPLIT=sealed` remain **unmeasured**.
> - **Cost Unbilled (`$0.00`):** `config/models.yaml` records `costs: []` on free tier.
> - **`reviewer` (`gemma-4-26b-a4b-it`) Not Triggered End-to-End:** in `BL-GENSET-dev-2026`, `bid_leveling` exhausted its tool/unit budget (`status: partial`, `BUDGET_EXHAUSTED`) before reviewer escalation ran. `gemma-4-26b-a4b-it` was verified via direct OpenAI-compat probes (`json_schema`, `json_object`, tool calls, `<thought>` stripping).

---

## 1. Configured Profile (`config/profiles/cloud.yaml`, `config/models.yaml`)

| Role Alias | Model ID | Family | Provider | Key Env | Ctx Tokens |
|---|---|---|---|---|---|
| `small` | `gemini-3.1-flash-lite-preview` | `gemini` | `byok:google` | `AMBER_PRIMARY_API_KEY` | `32000` |
| `mid`, `strong`, `vlm` | `gemini-3.1-flash-lite` | `gemini` | `byok:google` | `AMBER_PRIMARY_API_KEY` | `128000` |
| `reviewer` | `gemma-4-26b-a4b-it` | `gemma` | `byok:google` | `AMBER_REVIEWER_API_KEY` | `128000` |

*Constraint satisfied:* `reviewer` differs from `strong` in model family (`gemma` vs `gemini`, §3.7 invariant 4).

---

## 2. Direct Endpoint Probes (`v1beta/openai`, Free Tier)

Single-turn OpenAI-compatible probes run against `generativelanguage.googleapis.com/v1beta/openai`:

| Model ID | Outcome & Observed Behaviour |
|---|---|
| `gemini-3.1-flash-lite` | Tool-call probe `200 OK` in `0.76 s` (`extra_content.google.thought_signature` present); `json_schema` `200 OK`. |
| `gemini-3.5-flash-lite` | Tool-call probe `200 OK` in `0.83 s` (`thought_signature` present); `json_schema` `200 OK`. Hit daily `429` cap after heavy batch runs. |
| `gemini-3.1-flash-lite-preview` | Tool-call probe `200 OK` in `1.60 s` (`thought_signature` present). |
| `gemini-3-flash-preview` | Tool calls `1.5–2 s` initially, then `429` (`20` RPD free-tier cap, no `Retry-After` header). |
| `gemini-3.6-flash` | Tool-call probe `200 OK` in `4.19 s`; timed out (`ReadTimeout`, `>20–25 s`) on `json_schema`. |
| `gemini-3.5-flash`, `3.7-flash`, `3.8-flash`, `gemma-4-31b-it` | `ReadTimeout` (`>25 s`) on tool-call probe (`gemma-4-31b-it` also returned `503`). |
| `gemini-2.5-flash-lite` | `404` (`0.20 s`; deprecated/unavailable on endpoint). |
| `gemma-4-26b-a4b-it` | Tool-call probe `200 OK` in `1.12 s` (`extra_content.google.thought=True`); `json_schema` `200 OK` in `0.81 s`; `json_object` `200 OK` in `9.13 s` (text starts with `<thought>...</thought>`, stripped in `OpenAICompatAdapter`). Returned `503 UNAVAILABLE` during peak demand spikes. |

---

## 3. Five-Family Hero Package Measurements (`gemini-3.1-flash-lite`, After Core Fixes)

All five hero families ran against `LiveWiring` after fixing finding persistence (`ProductionRunWiring.record_envelope`), asyncio log-flush deadlock, `CiteError`/`EvidenceError` observation handling, non-PDF schedule rejection, and `SearchHit` token-boundary/bbox hints. Notice `lt_f1-2026` and `pq_saf-2026` ran with synthetic snapshots `SNAP-LT-2026` / `SNAP-PQ-2026` and frozen `CS-PQ-2026` seeded into the live temporary store by `tests/e2e/live_run.py`.

| Family / Case | Route | Status | Findings | Evidence | Open Items | Errors | LLM Calls (`failed` retried) | Tokens In | Tokens Out | LLM Latency Sum | Wall Time |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `BL-GENSET-dev-2026` (`bid_leveling`) | `/v1/suite/assess_package` | `partial` | `10` | `10` | `5` | `BUDGET_EXHAUSTED` (bidder units); `0` `SCOPE_VIOLATION` | `73` (`13`: `2`×`503`, `11`×`429`) | `389,019` | `5,000` | `143.8 s` | `218.4 s` |
| `SC-HEROCO-dev-2026` (`compliance`) | `/v1/spec_submittal_compliance/check_submittal` | `partial` | `0` | `0` | `2` | `BUDGET_EXHAUSTED` | `29` (`3`: `2`×`503`, `1`×`429`) | `112,400` | `1,886` | `93.3 s` | `128.2 s` |
| `SR-PA-dev-2026` (`schedule_risk`) | `/v1/schedule_delivery_risk/assess_delivery_risk` | `needs_human` | `11` | `1` | `3` | `none` (`[]`) | `11` (`1`: `1`×`503`) | `41,185` | `434` | `42.8 s` | `46.6 s` |
| `lt_f1-2026` (`lead_time`) | `/v1/lead_time_prediction/estimate_lead_time` | `needs_human` | `0` | `0` | `1` | `none` (`[]`) | `23` (`4`: `2`×`429`, `2`×`503`) | `86,076` | `908` | `73.0 s` | `109.5 s` |
| `pq_saf-2026` (`prequal`) | `/v1/vendor_prequalification/assess_vendors` | `abstained` | `0` | `0` | `1` | `BUDGET_EXHAUSTED` | `10` (`0`) | `34,048` | `606` | `18.1 s` | `18.5 s` |

### Notes per Family (`gemini-3.1-flash-lite`)
- **`BL-GENSET-dev-2026`**: Produced `baseline_line: 4`, `bid_intake: 3`, `leveled_range: 2`, `ordering_statement: 1` (`info: 7`, `review: 3`) with `mid: 5` (`6,684` in / `137` out) + `strong: 68` (`382,335` in / `4,863` out), `schema_repair_calls: 0`. Hit `BUDGET_EXHAUSTED` on `BID-A`/`BID-B`/`BID-C` `bidder` sub-units due to `CiteError` retries (`cite`: 22 calls). Note that `/v1/suite/assess_package` only executed `bid_leveling` (`specialists: {bid_leveling: 73}`); `0` `SCOPE_VIOLATION`s (fixed from pre-patch `sc_bl.json` which raised 2 `SCOPE_VIOLATION`s).
- **`SC-HEROCO-dev-2026`**: Completed `outline_spec`, `read_page`, `search_doc`, `record_claim`, but spent `14` `cite` calls on quote/bbox mismatches and hit the medium tool budget before finishing `run[build]` and `DOC-SC-SUB-2026[claims]`.
- **`SR-PA-dev-2026`**: Completed cleanly (`errors: []`) with `11` findings (`dcma_check: 4`, `delivery_risk_class: 1`, `item_link: 2`, `procurement_check: 3`, `schedule_read: 1`). Recovered cleanly from initial model guesswork on schedule handle and schedule `cite`/`search_doc` page count.
- **`lt_f1-2026`**: Completed (`errors: []`) in `needs_human` with `1` open item; model issued `lt_classify`, `lt_extract_quote`, `11` `lt_registry_sources` queries, and `2` `cite` calls (`1` `CiteError`).
- **`pq_saf-2026`**: Exhausted the `10`-call small budget (`status: abstained`, `BUDGET_EXHAUSTED`) after spending `4` `cite` calls (`1` `CiteError` on multi-line newline quote formatting).

---

## 4. Comparison: Earlier `gemini-3.5-flash-lite` Hero Runs

Before `gemini-3.5-flash-lite` exhausted its free-tier daily cap (`HTTP 429`), all 5 families were also measured on it (`AMBER_LIVE_LLM_RETRIES=3`):

| Family / Case | Status | Findings | Errors | LLM Calls (`429` retried) | Tokens In / Out | LLM Sum / Wall | Notes |
|---|---|---|---|---|---|---|---|
| `BL-GENSET-dev-2026` (`sc_bl.json`, suite, pre-fix) | `partial` | `8` | `BUDGET_EXHAUSTED` + `2×SCOPE_VIOLATION` | `78` (`18`) | `380,158` / `4,715` | `96.2 s` / `240.2 s` | Observed the `SCOPE_VIOLATION` bug before fixing `record_envelope`. |
| `BL-GENSET-dev-2026` (`blonly2.json`, direct BL) | `partial` | `4` | `BUDGET_EXHAUSTED` | `35` (`7`) | `160,876` / `1,525` | `34.6 s` / `76.6 s` | `3` `bid_intake` + `1` `ordering_statement`. |
| `SC-HEROCO-dev-2026` (`sc_bl.json`) | `partial` | `0` | `BUDGET_EXHAUSTED` | `29` (`2`) | `114,344` / `1,555` | `38.0 s` / `83.7 s` | Spent budget on `search_doc`/`cite` errors. |
| `SR-PA-dev-2026` (`sc_sr_blonly.json`) | `needs_human` | `13` | `none` (`[]`) | `19` (`3`) | `76,553` / `675` | `16.8 s` / `78.4 s` | `item_link: 4`, `dcma_check: 4`, `procurement_check: 3`, `delivery_risk_class: 1`, `schedule_read: 1`. |
| `lt_f1-2026` (`pq_lt.json`) | `needs_human` | `0` | `none` (`[]`) | `12` (`1`) | `48,612` / `891` | `13.4 s` / `28.9 s` | Fast clean termination. |
| `pq_saf-2026` (`pq_lt.json`) | `abstained` | `0` | `none` (`[]`) | `10` (`0`) | `33,726` / `562` | `24.8 s` / `25.1 s` | Terminated `abstained` at 10 calls. |

---

## 5. Adapter & Runtime Bugs Fixed During the Live Pass

1. **Gemini 3 `thought_signature` Echo (`src/amber/core/agent/loop.py`, `openai_compat.py`):** Multi-turn tool calls on Gemini 3 models require echoing `tool_calls[i].extra_content` (`thought_signature`) verbatim on assistant tool-call turns; captured in `OpenAICompatAdapter` and echoed in `_Unit._pass1_step`.
2. **Gemma `<thought>` Prefix Stripping (`src/amber/core/llm/openai_compat.py`):** `gemma-4-26b-a4b-it` emits `<thought>...</thought>` inside text content on OpenAI-compat responses; `_split_thought()` strips closed `<thought>` blocks before downstream JSON parsing.
3. **Headerless HTTP `429` & `503` Bounded Retries (`src/amber/core/llm/gateway.py`):** Google's OpenAI-compat endpoint omits `Retry-After` headers on free-tier `429` bursts (~15 RPM). `_retry_delay` falls back to `min(RETRY_CAP_S, 15.0 * (attempt + 1))` when `retry_after_s is None` while still failing immediately when an explicit `Retry-After` exceeds `RETRY_CAP_S`.
4. **Production Finding Persistence / Reviewer `SCOPE_VIOLATION` (`src/amber/core/wiring.py`, `scheduler.py`):** Specialist envelopes previously stayed only in `Coordinator` memory (`live.envelopes`), so downstream `reviewer_challenger` calls failed with `SCOPE_VIOLATION` reading `FindingRepo`. Added idempotent `ProductionRunWiring.record_envelope()` at the end of `Scheduler._run_specialist`.
5. **Async Event-Loop Deadlock on Flush (`tests/e2e/live_run.py`):** `env.coordinator.log.flush()` ran `concurrent.futures.wait` synchronously inside the asyncio thread, starving `Store._writer`; moved into `await asyncio.to_thread(...)`.
6. **Tool-Call Failure Recovery & Non-PDF Guard (`core/agent/loop.py`, `core/ingest/pages.py`, `core/tools/shared.py`, `tests/e2e/hero_wiring.py`):** Converted `EvidenceError`/`CiteError` into structured tool observations (while re-raising `ScopeViolation`/`OriginalCorrupted`), rejected non-PDF schedule files before calling `pdf_page_count()`, snapped `SearchHit` spans to token boundaries with `bbox`/`matched_text`, and mapped `"spec"`/`"rfq"` in `CiteTool` to `EvidenceSide.REQUIREMENT`.
