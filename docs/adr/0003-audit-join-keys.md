# 0003 — Join keys for `audit_run` (llm.call events and fetch receipts)

Status: proposed (not applied; no change to `core/contract` yet)

## Context

DOC3-private_deployment §P.3.6 step 3 (`join_events_and_receipts`) requires:

- every outbound-capable `llm.call` / `tool.call` RunEvent to match exactly one egress log row by
  `(request_id, payload_hash)`;
- every `allow` row of kind `fetch`, `search` or `registry` to match a `FetchReceipt` with the same
  `request_id` and `payload_hash`.

Neither side can be joined that way today:

- `LlmCallPayload` (`core/contract/events.py`) carries no hash of the request body.
  `RunEvent.payload_hash` hashes the event JSON, not the body sent.
- `FetchReceipt` (`core/contract/evidence.py`; table `fetch_receipt`) has neither `request_id`
  nor `payload_hash`.

12d-2 therefore joins by count per `(run_id, call_kind)` for model rows, and by URL host plus
`fetched_at` inside the run window for fetch, search and registry rows. An ambiguous join is
recorded as a `skipped` `checks_run` row with its reason; it never passes silently. This cannot
tell which of two calls to the same host or model lacks its row or event.

## Proposed change (additive, minor)

| Model | Field | Written by | Owner |
|---|---|---|---|
| `LlmCallPayload` | `payload_hash: Sha256 \| None = None` | `core/llm` | A |
| `FetchReceipt` | `request_id: str \| None = None` | `core/fetch` | C |
| `FetchReceipt` | `payload_hash: Sha256 \| None = None` | `core/fetch` | C |

- Both hashes must be the value the egress guard logs, which `GuardedTransport` computes from the
  real body. The transport has to hand it back to the caller (for example on the response); the
  caller must not recompute it.
- `fetch_receipt` needs one Alembic revision with two nullable columns.
- A row written before the change has nulls. `audit_run` keeps the count and host joins for those
  and records which join it used.
- Affected: Track A (`core/llm`, `core/store`, deployment audit, `schemas/`, `ui/src/contract`),
  Track C (`core/fetch`). Track B reads neither field.

## Consequences

- The change follows DOC3-overall §3.13: a PR labelled `contract-change`, `make schemas`, approval
  from each affected track owner, then a sync point.
- The `LlmCallPayload` part can land alone. The `FetchReceipt` part needs a sync PR with Track C.
- Until then, 12d-2's weaker joins stay and are visible in `checks_run`.
