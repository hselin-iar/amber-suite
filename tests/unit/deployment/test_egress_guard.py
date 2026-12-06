"""EgressGuard (DOC3-private_deployment §P.3.2, §P.11; 12b): evaluation order, one row per
outcome, PD-4 open items, PD-8 restriction, PD-18 redaction, U2 posture, U3 declared fields,
transport scans, PD-5 and the module-level install/check."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from amber.core import errors
from amber.core.contract.registries import ErrorCode, OpenItemReason
from amber.core.contract.tasks.deployment import (
    DECISION_ERROR_CODE,
    CallIntent,
    Decision,
    DecisionReason,
)
from amber.deployment import egress
from amber.deployment.classify import POLICY_ORDER
from amber.deployment.config import HybridRedactionTable, config_hash
from amber.deployment.egress_types import (
    AuditUnavailable,
    GuardNotInstalled,
    ScannerPosture,
    SecurityEventRow,
)
from tests.unit.deployment.dp_helpers import NOW
from tests.unit.deployment.egress_fakes import (
    CANARY_HOME,
    CANARY_OTHER,
    INSTRUCTION,
    KNOWN_PATHS,
    REDACTION,
    SECRET,
    FakeEvents,
    FakeHealth,
    FakeWeights,
    Rig,
    external,
    fetch,
    intent,
    rulepack,
)


def _restricted(caller: str) -> FakeEvents:
    return FakeEvents(
        SecurityEventRow(
            event_id="SE-SYN", ts=NOW, rule_id="PD-8", caller=caller, severity="review"
        )
    )


def _decide(rig: Rig, i: CallIntent) -> tuple[str, DecisionReason]:
    d = rig.guard.check_sync(i)
    return d.rule_id, d.reason_code


# --- evaluation order ----------------------------------------------------------------------------


def test_evaluation_order() -> None:
    """Each intent fails several rules; the first in §P.3.2 order decides."""
    restricted = Rig(events=_restricted("bid_leveling"))
    restricted_eval = Rig(events=_restricted("eval"))
    plain = Rig()
    sick = Rig(health=FakeHealth("llm"), weights=FakeWeights("small"))
    unwell = Rig(health=FakeHealth("llm"))
    hybrid = Rig("hybrid")
    hybrid_closed = Rig("hybrid", posture=ScannerPosture(True, True))
    throttled = Rig(pack=rulepack(limits__calls_per_min_per_caller=0))
    throttled_closed = Rig(
        "hybrid",
        pack=rulepack(limits__calls_per_min_per_caller=0),
        posture=ScannerPosture(True, False),
    )
    over_ctx = {"prompt_tokens_est": 40_000}

    # 1 PD-1 before 2 PD-8, 3 PD-6
    assert _decide(restricted_eval, intent(caller="eval", destination="local:vectordb")) == (
        "PD-1",
        DecisionReason.CALLER_UNKNOWN,
    )
    # 2 PD-8 before 3 PD-6
    assert _decide(restricted, intent(destination="local:vectordb")) == (
        "PD-8",
        DecisionReason.CALLER_RESTRICTED,
    )
    # 3 PD-6 before PD-10 and 4 PD-2
    assert _decide(plain, intent(destination="local:vectordb", model_id="swap")) == (
        "PD-6",
        DecisionReason.NEW_ENDPOINT,
    )
    # 3 PD-10 before 4 PD-2
    assert _decide(plain, intent(model_id="swap", purpose="llm.vision")) == (
        "PD-10",
        DecisionReason.MODEL_NOT_REGISTERED,
    )
    # 4 PD-2 before 6 PD-14/PD-13
    assert _decide(sick, intent(purpose="llm.vision")) == (
        "PD-2",
        DecisionReason.NOT_IN_MANIFEST,
    )
    # 5 PD-4 before PD-3 and 7 PD-17
    assert _decide(hybrid, external(field_paths=["misc.x", "bid.vendor"], **over_ctx)) == (
        "PD-4",
        DecisionReason.UNCLASSIFIED_FIELD,
    )
    # 5 PD-3 before 7 PD-17 and 9 PD-18
    assert _decide(hybrid, external(field_paths=["bid.vendor"], **over_ctx)) == (
        "PD-3",
        DecisionReason.CLASS_EXCEEDS_ENTRY,
    )
    # 6 PD-14 before PD-13 and 7 PD-17
    assert _decide(sick, intent(**over_ctx)) == ("PD-14", DecisionReason.WEIGHTS_HASH_MISMATCH)
    # 6 PD-13 before 7 PD-17
    assert _decide(unwell, intent(**over_ctx)) == ("PD-13", DecisionReason.MODEL_UNHEALTHY)
    # 7 PD-17 before 8 PD-8
    assert _decide(throttled, intent(**over_ctx)) == ("PD-17", DecisionReason.CONTEXT_LIMIT)
    # 8 PD-8 before U2 posture
    assert _decide(throttled_closed, external()) == ("PD-8", DecisionReason.CALLER_RESTRICTED)
    # U2 posture before 9 PD-18 redact
    assert _decide(hybrid_closed, external(field_paths=["item.note"])) == (
        "PD-7",
        DecisionReason.SECRET_IN_PAYLOAD,
    )
    # 9 PD-18, then 10 allow
    assert _decide(hybrid, external(field_paths=["item.note"])) == (
        "PD-18",
        DecisionReason.OK_REDACTED,
    )
    assert _decide(hybrid, external()) == ("ALLOW", DecisionReason.OK_ALLOWLISTED)
    assert _decide(plain, intent()) == ("ALLOW", DecisionReason.OK_LOCAL)


# --- one row per outcome -------------------------------------------------------------------------

Case = tuple[Callable[[], Rig], CallIntent, str, DecisionReason]
CASES: list[Case] = [
    (Rig, intent(), "ALLOW", DecisionReason.OK_LOCAL),
    (lambda: Rig("hybrid"), external(), "ALLOW", DecisionReason.OK_ALLOWLISTED),
    (
        lambda: Rig("hybrid"),
        external(field_paths=["item.note"]),
        "PD-18",
        DecisionReason.OK_REDACTED,
    ),
    (Rig, intent(caller="eval"), "PD-1", DecisionReason.CALLER_UNKNOWN),
    (Rig, intent(project_id="P9"), "PD-1", DecisionReason.PROJECT_MISMATCH),
    (Rig, intent(run_id="RUN-OFF"), "PD-1", DecisionReason.NO_CALL_CONTEXT),
    (
        lambda: Rig(events=_restricted("bid_leveling")),
        intent(),
        "PD-8",
        DecisionReason.CALLER_RESTRICTED,
    ),
    (Rig, intent(destination="local:vectordb"), "PD-6", DecisionReason.NEW_ENDPOINT),
    (Rig, intent(model_id="swap"), "PD-10", DecisionReason.MODEL_NOT_REGISTERED),
    (Rig, intent(purpose="llm.vision"), "PD-2", DecisionReason.NOT_IN_MANIFEST),
    (Rig, fetch(), "PD-2", DecisionReason.NOT_ON_ALLOWLIST),
    (
        lambda: Rig("hybrid"),
        fetch(destination="old.syn.test:443", purpose="fetch.old"),
        "PD-2",
        DecisionReason.ENTRY_EXPIRED,
    ),
    (
        lambda: Rig("hybrid"),
        external(field_paths=["bid.vendor"]),
        "PD-3",
        DecisionReason.CLASS_EXCEEDS_ENTRY,
    ),
    (
        lambda: Rig("hybrid"),
        external(field_paths=["misc.x"]),
        "PD-4",
        DecisionReason.UNCLASSIFIED_FIELD,
    ),
    (
        lambda: Rig(weights=FakeWeights("small")),
        intent(),
        "PD-14",
        DecisionReason.WEIGHTS_HASH_MISMATCH,
    ),
    (lambda: Rig(health=FakeHealth("llm")), intent(), "PD-13", DecisionReason.MODEL_UNHEALTHY),
    (Rig, intent(prompt_tokens_est=16_000), "PD-17", DecisionReason.CONTEXT_LIMIT),
    (
        lambda: Rig(pack=rulepack(limits__calls_per_min_per_caller=0)),
        intent(),
        "PD-8",
        DecisionReason.CALLER_RESTRICTED,
    ),
    (
        lambda: Rig("hybrid", posture=ScannerPosture(False, True)),
        external(),
        "PD-11",
        DecisionReason.SECRET_IN_PAYLOAD,
    ),
    (
        lambda: Rig("hybrid", redaction=None),
        external(field_paths=["item.note"]),
        "PD-18",
        DecisionReason.CLASS_EXCEEDS_ENTRY,
    ),
]


@pytest.mark.parametrize(("make", "call", "rule_id", "reason"), CASES)
def test_every_outcome_commits_a_row(
    make: Callable[[], Rig], call: CallIntent, rule_id: str, reason: DecisionReason
) -> None:
    rig = make()
    decision = rig.guard.check_sync(call)
    assert (decision.rule_id, decision.reason_code) == (rule_id, reason)
    assert len(rig.log.rows) == 1
    row, durable = rig.log.rows[0]
    assert (row.rule_id, row.reason_code, row.decision) == (
        rule_id,
        reason,
        decision.decision,
    )
    assert durable == ("every_row" if decision.destination_class == "external" else "group")
    assert row.destination_class == decision.destination_class
    assert row.data_class == decision.policy_class
    assert row.payload_hash == call.payload_hash
    assert row.profile_hash == rig.profile.hash
    assert decision.seq == 1
    assert decision.row_hash == rig.log.last_hash
    assert decision.error_code == DECISION_ERROR_CODE[reason]
    assert decision.profile_hash == rig.profile.hash
    assert rig.emitter.emitted == [(call, decision)]


def test_block_has_no_retry_attached() -> None:
    """INV-3: a block is answered once, with one row; the caller maps it, nothing re-checks."""
    rig = Rig()
    decision = rig.guard.check_sync(intent(purpose="llm.vision"))
    assert not decision.allowed
    assert decision.error_code == ErrorCode.EGRESS_DENIED
    assert len(rig.log.rows) == 1
    assert len(rig.emitter.emitted) == 1
    assert errors.registered()[AuditUnavailable] == (ErrorCode.AUDIT_UNAVAILABLE, False)
    mapped = errors.map_exception(AuditUnavailable("x"))
    assert (mapped.code, mapped.retryable) == (ErrorCode.AUDIT_UNAVAILABLE, False)


# --- PD-5 ----------------------------------------------------------------------------------------


def test_chain_broken_raises_audit_unavailable_without_a_row() -> None:
    rig = Rig()
    rig.log.broken = True
    with pytest.raises(AuditUnavailable):
        rig.guard.check_sync(intent())
    assert rig.log.rows == []
    assert rig.emitter.emitted == []


def test_write_failure_is_pd5_now_and_after() -> None:
    rig = Rig()
    rig.log.fail_next = True
    with pytest.raises(AuditUnavailable):
        rig.guard.check_sync(intent())
    assert rig.emitter.emitted == []
    with pytest.raises(AuditUnavailable):
        rig.guard.check_sync(intent())


# --- PD-18 / private -----------------------------------------------------------------------------


def test_private_never_returns_redact() -> None:
    rig = Rig()
    calls = [
        intent(field_paths=paths)
        for paths in (["item.note"], ["item.qty"], ["bid.price"], ["misc.x"], [])
    ] + [external(field_paths=["item.note"]), fetch()]
    decisions = [rig.guard.check_sync(c) for c in calls]
    assert all(d.decision != "redact" for d in decisions)
    assert all(d.redaction_map_hash is None for d in decisions)
    cloud = Rig("cloud")
    assert cloud.guard.check_sync(external(field_paths=["item.note"])).decision == "allow"


def test_hybrid_redaction_hash_matches_redact_definition() -> None:
    rig = Rig("hybrid")
    decision = rig.guard.check_sync(external(field_paths=["item.note", "item.qty"]))
    assert decision.decision == "redact"
    assert decision.allowed
    expected = config_hash([{"path": "item.note", "action": "mask"}])
    assert decision.redaction_map_hash == expected
    assert rig.log.rows[0][0].redaction_map_hash == expected


def test_redaction_refused_blocks() -> None:
    placeholder = HybridRedactionTable.model_validate(
        {**REDACTION.model_dump(), "basis": "no_public_default: pending"}
    )
    for table in (None, placeholder):
        rig = Rig("hybrid", redaction=table)
        decision = rig.guard.check_sync(external(field_paths=["item.note"]))
        assert (decision.decision, decision.rule_id) == ("block", "PD-18")
        assert decision.redaction_map_hash is None


# --- PD-4 open items -----------------------------------------------------------------------------


def test_pd4_open_item_once_per_field_path() -> None:
    rig = Rig("hybrid")
    rig.guard.check_sync(external(field_paths=["misc.a"]))
    rig.guard.check_sync(external(field_paths=["misc.a", "misc.b"]))
    rig.guard.check_sync(external(field_paths=["item.qty"], doc_types=["spec"]))
    items = rig.guard.open_items()
    assert [i.needed for i in items] == [
        "class row for field path misc.a",
        "class row for field path misc.b",
    ]
    first = items[0]
    assert first.reason_code == OpenItemReason.POLICY_DECISION_NEEDED
    assert first.blocking
    assert first.from_role == "private_deployment"
    assert first.answer_schema["properties"]["question_kind"]["const"] == "add_class_row"
    assert len({i.open_item_id for i in items}) == 2


def test_pd3_block_raises_no_open_item() -> None:
    rig = Rig("hybrid")
    assert rig.guard.check_sync(external(field_paths=["bid.vendor"])).rule_id == "PD-3"
    assert rig.guard.open_items() == ()


# --- PD-8 ----------------------------------------------------------------------------------------


def test_pd8_rate_records_event_and_restricts_caller() -> None:
    rig = Rig(pack=rulepack(limits__calls_per_min_per_caller=2))
    assert rig.guard.check_sync(intent()).allowed
    assert rig.guard.check_sync(intent()).allowed
    third = rig.guard.check_sync(intent())
    assert (third.rule_id, third.reason_code) == ("PD-8", DecisionReason.CALLER_RESTRICTED)
    pd8 = rig.events.open_events(rule_id="PD-8")
    assert [(e.caller, e.run_id) for e in pd8] == [("bid_leveling", "RUN-1")]
    rig.clock.advance(120)  # the rate window is clear, the restriction stays
    fourth = rig.guard.check_sync(intent())
    assert fourth.rule_id == "PD-8"
    assert len(rig.events.open_events(rule_id="PD-8")) == 1
    assert rig.guard.check_sync(intent(caller="coordinator", purpose="llm.vision")).rule_id == (
        "PD-2"
    )


def test_pd8_blocked_per_run() -> None:
    rig = Rig(pack=rulepack(limits__blocked_per_run=1))
    rig.guard.check_sync(intent(purpose="llm.vision"))
    rig.guard.check_sync(intent(purpose="llm.vision"))
    assert rig.guard.check_sync(intent()).rule_id == "PD-8"
    assert rig.guard.check_sync(intent(caller="coordinator", run_id="RUN-2")).rule_id == "PD-2"


def test_restricted_callers_rebuilt_from_open_pd8_events() -> None:
    cleared = SecurityEventRow(
        event_id="SE-OLD",
        ts=NOW,
        rule_id="PD-8",
        caller="coordinator",
        severity="review",
        state="cleared",
    )
    events = _restricted("bid_leveling")
    events.events.append(cleared)
    rig = Rig(events=events)
    assert rig.guard.check_sync(intent()).rule_id == "PD-8"
    assert len(events.events) == 2  # no new event for an already restricted caller


# --- U2 / U3 -------------------------------------------------------------------------------------


def test_u2_external_blocked_while_placeholder_local_allowed() -> None:
    rig = Rig("hybrid", posture=ScannerPosture(True, True))
    first = rig.guard.check_sync(external())
    second = rig.guard.check_sync(fetch())
    assert (first.rule_id, first.reason_code) == ("PD-7", DecisionReason.SECRET_IN_PAYLOAD)
    assert second.rule_id == "PD-7"
    assert not second.allowed
    posture_events = [e for e in rig.events.events if e.caller == "deployment"]
    assert len(posture_events) == 1
    assert posture_events[0].rule_id == "PD-7"
    local = rig.guard.check_sync(
        intent(
            call_kind="ocr",
            channel="core.ingest",
            destination="local:parser",
            purpose="ocr.page",
            model_id=None,
            role_alias=None,
        )
    )
    assert local.reason_code == DecisionReason.OK_LOCAL
    private = Rig(posture=ScannerPosture(True, True))
    assert private.guard.check_sync(intent()).reason_code == DecisionReason.OK_LOCAL


def test_u3_empty_field_paths_classified_from_manifest_fields() -> None:
    rig = Rig("hybrid")
    page = rig.guard.check_sync(fetch())
    assert (page.reason_code, page.policy_class) == (DecisionReason.OK_ALLOWLISTED, "public")
    bare = rig.guard.check_sync(fetch(purpose="fetch.bare"))
    assert (bare.rule_id, bare.policy_class) == ("PD-4", "unclassified")
    subtree = rig.guard.check_sync(fetch(purpose="fetch.items"))
    assert subtree.rule_id == "PD-4"  # `item.*` -> parent `item`: no row, never below `item.*`
    assert [i.needed for i in rig.guard.open_items()] == ["class row for field path item"]


@settings(max_examples=60, deadline=None)
@given(
    base=st.lists(st.sampled_from(KNOWN_PATHS), min_size=1, max_size=4, unique=True),
    extra=st.sampled_from((*KNOWN_PATHS, "misc.x")),
)
def test_adding_a_field_path_never_lowers_the_class(base: list[str], extra: str) -> None:
    rig = Rig("hybrid")
    before = rig.guard.check_sync(external(field_paths=base)).policy_class
    after = rig.guard.check_sync(external(field_paths=[*base, extra])).policy_class
    assert POLICY_ORDER[after] >= POLICY_ORDER[before]


# --- transport scans -----------------------------------------------------------------------------


async def _allowed_external(rig: Rig) -> tuple[CallIntent, Decision]:
    call = external()
    decision = await rig.guard.check(call)
    assert decision.allowed
    return call, decision


@pytest.mark.asyncio
async def test_scan_outbound_secret_blocks_with_row_and_event() -> None:
    rig = Rig("hybrid")
    call, decision = await _allowed_external(rig)
    blocked = await rig.guard.scan_outbound(call, decision, f"x {SECRET} y".encode())
    assert (blocked.decision, blocked.rule_id) == ("block", "PD-7")
    assert blocked.error_code == ErrorCode.POLICY_BLOCKED
    assert len(rig.log.rows) == 2
    assert rig.log.rows[1][1] == "every_row"
    assert rig.log.rows[1][0].payload_hash == call.payload_hash
    assert [(e.rule_id, e.severity) for e in rig.events.events] == [("PD-7", "blocking")]
    assert rig.emitter.emitted[-1] == (call, blocked)


@pytest.mark.asyncio
async def test_scan_outbound_canary_of_other_scope_blocks() -> None:
    rig = Rig("hybrid")
    call, decision = await _allowed_external(rig)
    assert await rig.guard.scan_outbound(call, decision, CANARY_HOME.encode()) is decision
    blocked = await rig.guard.scan_outbound(call, decision, CANARY_OTHER.encode())
    assert blocked.rule_id == "PD-11"
    assert not blocked.allowed
    assert [e.rule_id for e in rig.events.events] == ["PD-11"]


@pytest.mark.asyncio
async def test_a_canary_hit_quarantines_the_calls_scope_and_project() -> None:
    rig = Rig("hybrid")
    call, decision = await _allowed_external(rig)
    await rig.guard.scan_outbound(call, decision, CANARY_HOME.encode())  # its own canary
    assert not rig.guard.quarantined(call.scope_id)
    await rig.guard.scan_inbound(call, decision, CANARY_OTHER.encode())
    assert rig.guard.quarantined(call.scope_id)
    assert rig.guard.quarantined(call.project_id)
    assert not rig.guard.quarantined("SCOPE-OTHER")  # the canary's own scope leaked nothing


@pytest.mark.asyncio
async def test_pd12_flags_only() -> None:
    rig = Rig("hybrid")
    call, decision = await _allowed_external(rig)
    out = await rig.guard.scan_inbound(call, decision, INSTRUCTION.encode())
    assert out is decision
    assert len(rig.log.rows) == 1
    assert [(e.rule_id, e.state) for e in rig.events.events] == [("PD-12", "open")]


@pytest.mark.asyncio
async def test_scan_local_inbound_only_and_skips_blocks() -> None:
    rig = Rig()
    call = intent()
    decision = await rig.guard.check(call)
    body = SECRET.encode()
    assert await rig.guard.scan_outbound(call, decision, body) is decision
    blocked = await rig.guard.scan_inbound(call, decision, body)
    assert blocked.rule_id == "PD-7"
    row, durable = rig.log.rows[-1]
    assert durable == "group"
    assert row.payload_hash == "sha256:" + hashlib.sha256(body).hexdigest()
    assert await rig.guard.scan_inbound(call, blocked, body) is blocked


# --- sync wrapper and module functions -----------------------------------------------------------


@pytest.mark.asyncio
async def test_check_sync_refuses_the_loop_thread_and_works_off_it() -> None:
    rig = Rig()
    with pytest.raises(RuntimeError):
        rig.guard.check_sync(intent())
    decision = await asyncio.to_thread(rig.guard.check_sync, intent())
    assert decision.reason_code == DecisionReason.OK_LOCAL


@pytest.mark.asyncio
async def test_install_once_and_module_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(egress, "_guard", None)
    with pytest.raises(GuardNotInstalled):
        await egress.check(intent())
    rig = Rig()
    egress.install(rig.guard)
    assert egress.installed() is rig.guard
    with pytest.raises(RuntimeError):
        egress.install(Rig().guard)
    assert (await egress.check(intent())).reason_code == DecisionReason.OK_LOCAL


def test_scanner_posture_is_derived_from_the_scanner_sets() -> None:
    """U2 reads the secret-pattern and canary sets themselves, never a caller's flag."""
    unsigned = Rig("hybrid", posture=ScannerPosture(True, False))
    assert unsigned.guard.check_sync(external()).rule_id == "PD-7"
    no_canaries = Rig("hybrid", posture=ScannerPosture(False, True))
    assert no_canaries.guard.check_sync(external()).rule_id == "PD-11"
    signed = Rig("hybrid")
    assert signed.guard.check_sync(external()).rule_id == "ALLOW"


def test_failed_security_event_sink_is_pd5() -> None:
    events = FakeEvents()
    rig = Rig(events=events)
    assert rig.guard.check_sync(intent()).allowed
    events.failed = True
    with pytest.raises(AuditUnavailable):
        rig.guard.check_sync(intent())
    assert len(rig.log.rows) == 1


def test_security_event_write_error_is_audit_unavailable() -> None:
    class Refusing(FakeEvents):
        def record(self, event: SecurityEventRow) -> None:
            self.failed = True
            raise RuntimeError("store writer not running")

    rig = Rig(events=Refusing(), pack=rulepack(limits__calls_per_min_per_caller=0))
    with pytest.raises(AuditUnavailable):
        rig.guard.check_sync(intent())  # PD-8 row committed, its event could not be recorded
    with pytest.raises(AuditUnavailable):
        rig.guard.check_sync(intent())


def test_internal_payload_no_rule_matches_is_allowed_not_redacted() -> None:
    """Nothing in the table applies to these paths: the row says ALLOW, never an empty
    OK_REDACTED."""
    rig = Rig("hybrid")
    decision = rig.guard.check_sync(external(field_paths=["item.other"]))
    assert decision.policy_class == "internal"
    assert (decision.decision, decision.rule_id, decision.reason_code) == (
        "allow",
        "ALLOW",
        DecisionReason.OK_ALLOWLISTED,
    )
    assert decision.redaction_map_hash is None


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["project_id", "scope_id"])
async def test_a_quarantined_context_makes_no_further_call(field: str) -> None:
    rig = Rig("hybrid")
    call, _ = await _allowed_external(rig)
    rig.guard.quarantine(getattr(call, field))
    again = await rig.guard.check(call)
    assert (again.decision, again.rule_id) == ("block", "PD-11")
