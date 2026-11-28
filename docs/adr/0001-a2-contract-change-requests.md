# 0001 — A2 contract change requests

Status: accepted (Nilesh, integration owner, 28 Nov 2026)

## Context

DOC4 Track A step A2 builds the contract package (DOC3-overall §3.2, §3.13 L-1..L-9) and asks the
integration owner to decide seven additive CRs in one sitting. All seven are additive (minor); each
had a documented fallback if declined.

## Decision

| CR | Decision | Applied as |
|---|---|---|
| CR-DOC3-private_deployment-01 (`SYS-<26>` DocumentId; verifier for system evidence) | Accept | `ids.system_document_id`, `ids.PREFIXES["system"]`; `DocumentId` docstring; golden fixture with `Locator(page=1, table_id="egress_log", row=<seq>)`. The V1/V2 resolver is A4 (verifier) and A12 (deployment) |
| CR-DOC3-private_deployment-02 (`ProfileView` field list incl. `flags["eval_mode"]`) | Accept | Field list fixed as id, hash, kind, version, location_policy, web_mode, max_budgets, handoff_gate, max_parallel_units, max_context, flags, specialists. The model lives in `tasks/deployment.py` (A12 row 1); A6 `RunContext` imports it |
| CR-DOC3-private_deployment-03 (`PolicyChangePayload` for `policy_change`) | Accept | `decisions.register_decision_payload`; `tasks/deployment.py` registers `PolicyChangePayload` in A12 row 1 |
| CR-DOC3-bid_leveling-01 (`PriceFieldSpec`, `PRICE_FIELDS`, `Evidence.data_class`) | Accept | `base.PriceFieldSpec`, `base.PRICE_FIELDS`, `base.register_price_fields`; `Evidence.data_class` (optional). Serializer redaction is A3 |
| CR-DOC3-schedule_risk-02 (`EVENT_ORDER`, `pair_is_ordered`) | Accept | `shared_types.EVENT_ORDER`, `shared_types.pair_is_ordered`; contract test that it holds every `MilestoneEvent` once |
| CR-DOC3-schedule_risk-04 (`link_confirmation` payload) | Accept | Kind in `DecisionKind`; Track B registers `LinkConfirmationDecision` from `tasks/schedule_risk.py` |
| CR-DOC3-vendor_discovery-03 (`identity_confirmation` payload) | Accept | Kind in `DecisionKind`; Track C registers `IdentityConfirmationDecision` from `tasks/vendor_discovery.py` |

## Consequences and open points

- **EVENT_ORDER source.** A2 uses RFQ_ISSUED, QUOTE_RECEIVED, PO_PLACED, SUBMITTAL_APPROVED,
  RELEASED_TO_PRODUCTION, READY_TO_SHIP, SHIPPED, DELIVERED_TO_SITE, ACCEPTED, which is
  `domain/events.py` EVENT_ORDER in DOC3-lead_time_prediction §P.3.2 word for word (confirmed by
  Track C on the agent channel, 28 Nov). Track B (schedule_risk, bid_leveling) has not confirmed yet.
- **Vocabulary conflict.** A2 asks the approval-vocabulary test to exempt exactly
  `SUBMITTAL_APPROVED` and `ACCEPTED`, but L-2 `BidClockPhrase` also holds
  `after_approved_drawings` (CR-DOC3-lead_time-01). It is exempted by name, pending a ruling
  (keep the exemption, or rename the phrase through the change process).
- **Word list.** The test uses §3.2's list (approved, equivalent, qualified, licensed,
  guaranteed, certified_compliant) plus AGENTS.md's awarded and accepted.
- **Unknown output enums.** The rule "an unknown output enum maps to `other`" applies to the L-3
  registries (the lists that grow by CR). Output fields typed by a registry accept "other". The
  Envelope adds `CheckRun(check_id="CONTRACT_UNKNOWN_ENUM", result="fail", message="warning: ...")`.
  L-2/L-5 `Literal` fields stay strict.
- **Not built.** `DateRange` is listed in §3.2's module tree but defined nowhere, so it is not
  invented here. Core event payloads with no listed fields (run.paused, run.resumed,
  revision.diffed, deployment.*) are empty open models until their owners list fields.
- **Ports.** DOC3 names the seven ports but not their methods. `core/ports.py` holds minimal
  shapes; A5 (LLMClient) and C1 (SearchProvider, FetchProvider) refine them through a sync PR.
