"""`deployment.audit_run` end to end (DOC3-private_deployment §P.3.6, §P.11, §P.13 row 10):
planted egress-log cases, canaries and secrets, capture cross-check, anomalies, the
FetchReceipt join, `deployment.audit_completed` and the golden envelope. Real shell, verifier,
store and ChainWriter; zero model calls.

Regenerate the golden with `AMBER_REGEN_GOLDEN=1 uv run pytest <this file>`.
"""

from __future__ import annotations

import json
import os
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import delete, text, update

from amber.core.contract.envelope import Envelope
from amber.core.contract.finding import Finding
from amber.core.contract.tasks.deployment import DecisionReason
from amber.core.store import schema as t
from amber.core.store.repos import EgressRow
from amber.deployment import artefacts
from amber.deployment.audit import bind_audit_sources
from amber.deployment.steps.compare_runs import bind_eval_root
from tests.fakes import FakeEventSink
from tests.integration.deployment.audit_rig import (
    CANARY,
    CANARY_SET,
    CORR,
    FIXTURES,
    NODE_RUN,
    REQ,
    SECRET,
    AuditRig,
    audit_rig,
)

pytestmark = pytest.mark.asyncio


def _of(env: Envelope, type_: str) -> list[Finding]:
    return [f for f in env.findings if f.type == type_]


def _clean(env: Envelope) -> None:
    """No error, nothing dropped by the verifier, every evidence a verified SYS- artefact."""
    assert env.errors == [], env.errors
    assert not [c for c in env.checks_run if c.check_id == "VERIFIER"], env.checks_run
    assert all(
        e.verified and e.document_id and e.document_id.startswith("SYS-") for e in env.evidence
    )


def _gap(env: Envelope) -> tuple[str, int | None, str]:
    [f] = _of(env, "audit_log_gap")
    return f.payload["gap_kind"], f.payload.get("first_bad_seq"), f.severity


async def _sql(rig: AuditRig, statement: Any) -> None:
    """Tamper with the DB behind the writer's back (dropping any append-only trigger)."""

    def op(conn: Any) -> None:
        names = conn.execute(
            text("select name from sqlite_master where type='trigger' and tbl_name='egress_log'")
        ).scalars()
        for name in list(names):
            conn.execute(text(f'drop trigger "{name}"'))
        conn.execute(statement)

    await rig.sources.flush()
    await rig.store.write(op)


async def test_clean_chain_is_complete(tmp_path: Path) -> None:
    async with audit_rig(tmp_path) as rig:
        await rig.paired(3)
        sink = FakeEventSink()
        env = await rig.run(sink=sink)
    _clean(env)
    assert env.findings == []
    assert env.status == "complete"
    assert env.summary == (
        f"Run corr:{CORR} made 3 gated calls; 0 external, 0 blocked. Log chain intact."
    )
    [done] = [e for e in sink.events if e.kind == "deployment.audit_completed"]
    assert done.payload == {
        "run_ref": {"correlation_id": CORR},
        "rows": 3,
        "chain_ok": True,
        "blocking_count": 0,
    }
    assert f"egresslog:corr:{CORR}" in {d.ref_id for d in env.depends_on}
    assert artefacts.bound_run() is None


async def test_request_id_ref_resolves_the_same_rows(tmp_path: Path) -> None:
    async with audit_rig(tmp_path) as rig:
        await rig.paired(2)
        env = await rig.run({"run_ref": {"request_id": REQ}})
    _clean(env)
    assert "made 2 gated calls" in env.summary


@pytest.mark.parametrize(
    ("case", "kind", "seq"),
    [
        ("edit_both", "chain_break", 2),
        ("delete_row", "missing_seq", 2),
        ("edit_db", "mirror_mismatch", 2),
        ("delete_tail", "missing_seq", 3),
        ("truncate_mirror", "mirror_mismatch", 3),
    ],
)
async def test_tampered_log_is_a_blocking_gap(
    tmp_path: Path, case: str, kind: str, seq: int
) -> None:
    table = t.egress_log
    async with audit_rig(tmp_path) as rig:
        await rig.paired(3)
        if case == "edit_both":
            await _sql(rig, update(table).where(table.c.seq == 2).values(destination="x:1"))
            rig.edit_mirror(2, destination="x:1")
        elif case == "edit_db":
            await _sql(rig, update(table).where(table.c.seq == 2).values(destination="x:1"))
        elif case == "delete_row":
            await _sql(rig, delete(table).where(table.c.seq == 2))
        elif case == "delete_tail":
            # The DB loses the last row; the process still knows the seq it committed.
            await _sql(rig, delete(table).where(table.c.seq == 3))
            rig.sources._seq_range = lambda run_id: (1, 3)  # pyright: ignore[reportPrivateUsage, reportUnknownLambdaType]
        else:
            lines = rig.mirror.read_text().splitlines()
            rig.mirror.write_text("\n".join(lines[:2]) + "\n")
        sink = FakeEventSink()
        env = await rig.run(sink=sink)
    _clean(env)
    assert _gap(env) == (kind, seq, "blocking")
    assert env.status == "blocked"
    assert env.review.status == "REQUIRED"
    assert env.summary.endswith(f"Log chain BROKEN at seq {seq}.")
    [done] = [e for e in sink.events if e.kind == "deployment.audit_completed"]
    assert done.payload["chain_ok"] is False


@pytest.mark.parametrize("rows", [0, 1])
async def test_event_without_row_is_a_step_without_row(tmp_path: Path, rows: int) -> None:
    """Also the zero-row run and the local rows lost by a crash before group commit."""
    async with audit_rig(tmp_path) as rig:
        await rig.paired(rows)
        await rig.llm_call()
        env = await rig.run()
    _clean(env)
    assert _gap(env) == ("step_without_row", None, "blocking")
    assert env.status == "blocked"
    assert f"made {rows} gated calls" in env.summary


async def test_row_without_event_is_review(tmp_path: Path) -> None:
    async with audit_rig(tmp_path) as rig:
        await rig.paired(1)
        rig.row()
        env = await rig.run()
    _clean(env)
    assert _gap(env) == ("row_without_event", 2, "review")
    assert env.status == "complete"


async def test_failed_call_without_a_row_is_ambiguous_not_a_pass(tmp_path: Path) -> None:
    async with audit_rig(tmp_path) as rig:
        await rig.paired(1)
        await rig.llm_call(error_type="SCHEMA_INVALID")
        env = await rig.run()
    _clean(env)
    assert env.findings == []
    [join] = [c for c in env.checks_run if c.check_id == "JOIN-model"]
    assert join.result == "skipped"


async def test_unknown_run_ref_and_foreign_scope_are_refused(tmp_path: Path) -> None:
    async with audit_rig(tmp_path) as rig:
        missing = await rig.run({"run_ref": {"correlation_id": "COR-NOPE"}})
        await rig.event("verifier.other", {}, scope_id="SC-SYN-SOMEONE-ELSE")
        foreign = await rig.run()
        unbuilt = await rig.run({"run_ref": {"eval_run_id": "EV-1"}})
        bind_audit_sources(None)
        unwired = await rig.run()
    assert [(e.code, e.field) for e in missing.errors] == [("SCHEMA_INVALID", "/task/run_ref")]
    assert [e.code for e in foreign.errors] == ["SCOPE_VIOLATION"]
    assert [e.code for e in unbuilt.errors] == ["SCHEMA_INVALID"]
    for env in (missing, foreign, unbuilt):
        assert env.status == "blocked"
        assert env.findings == []
    assert [e.code for e in unwired.errors] == ["AUDIT_UNAVAILABLE"]
    assert unwired.status == "error"


@pytest.mark.parametrize("field", ["request_id", "correlation_id"])
async def test_log_rows_alone_never_open_a_run(
    tmp_path: Path, field: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rows carry no scope: with no event or result in the caller's scopes they are not read."""
    async with audit_rig(tmp_path) as rig:
        rig.external(run_id="RUN-OTHER", **{field: "OTHER-PROJECT"})
        reads: list[int] = []

        def spy(after: int = 0, until: int | None = None) -> list[EgressRow]:
            reads.append(after)
            return []

        monkeypatch.setattr(rig.sources, "egress_rows", spy)
        env = await rig.run({"run_ref": {field: "OTHER-PROJECT"}})
    assert reads == []
    assert [(e.code, e.field) for e in env.errors] == [("SCHEMA_INVALID", "/task/run_ref")]
    assert env.status == "blocked"
    assert env.findings == []


@pytest.mark.parametrize("field", ["request_id", "correlation_id"])
async def test_system_run_refs_are_refused(tmp_path: Path, field: str) -> None:
    async with audit_rig(tmp_path) as rig:
        rig.external(run_id="SYS-deployment-health", **{field: "SYS-deployment-health"})
        env = await rig.run({"run_ref": {field: "SYS-deployment-health"}})
    assert [e.code for e in env.errors] == ["SCOPE_VIOLATION"]
    assert env.findings == []


@pytest.mark.parametrize("kind", ["tool.call", "llm.call"])
async def test_calls_without_any_log_row_are_not_clean(tmp_path: Path, kind: str) -> None:
    async with audit_rig(tmp_path) as rig:
        if kind == "llm.call":
            await rig.llm_call(error_type="SCHEMA_INVALID")
        else:
            call: dict[str, Any] = {"call_id": "c", "tool": "fetch.page", "args": {}}
            await rig.event(kind, {**call, "result_ref": None, "duration_ms": 1})
        env = await rig.run()
    assert env.errors == [], env.errors
    assert env.status == "partial"
    [check] = [c for c in env.checks_run if c.check_id == "JOIN-rows"]
    assert check.result == "skipped"
    assert "no log row" in (check.message or "")


async def _tool_call(rig: AuditRig, tool: str) -> None:
    args: dict[str, Any] = {}
    payload = {"call_id": "c", "tool": tool, "args": args, "result_ref": None, "duration_ms": 1}
    await rig.event("tool.call", payload)


async def test_offline_tool_calls_need_no_log_row(tmp_path: Path) -> None:
    """§P.3.6 step 3: only outbound-capable tools must have a row; read_page/calc run in-process."""
    async with audit_rig(tmp_path) as rig:
        await _tool_call(rig, "read_page")
        await _tool_call(rig, "calc")
        env = await rig.run()
    _clean(env)
    assert env.status == "complete"
    assert not [c for c in env.checks_run if c.check_id in ("JOIN-rows", "JOIN-tool")]


async def test_unknown_tool_counts_as_outbound_capable(tmp_path: Path) -> None:
    async with audit_rig(tmp_path) as rig:
        await _tool_call(rig, "read_page")
        await _tool_call(rig, "lt_registry_sources")
        env = await rig.run()
    assert env.status == "partial"
    [rows] = [c for c in env.checks_run if c.check_id == "JOIN-rows"]
    assert (rows.message or "").startswith("1 llm.call/tool.call events")
    [tool] = [c for c in env.checks_run if c.check_id == "JOIN-tool"]
    assert (tool.message or "").startswith("1 tool.call events")


EVAL_ID = "EVAL-SYN-AUDIT-1"
CORR_2 = "COR-SYN-DC1-RUN-8"


async def test_eval_run_ref_audits_every_run_of_the_eval(tmp_path: Path) -> None:
    async with audit_rig(tmp_path) as rig:
        await rig.paired(2)
        await rig.event(
            "tool.progress",
            {"call_id": "c", "done": 1, "total": 1, "unit": "item"},
            correlation_id=CORR_2,
            request_id="REQ-SYN-DC1-RUN-8",
            run_id="RUN-SYN-DC1-ROOT-8",
        )
        rig.row(run_id="RUN-SYN-DC1-ROOT-8", request_id="REQ-SYN-DC1-RUN-8", correlation_id=CORR_2)
        rig.row(run_id="RUN-OTHER", request_id="REQ-OTHER", correlation_id="COR-OTHER")
        bind_eval_root(rig.eval_run(EVAL_ID, [CORR, CORR_2]))
        try:
            env = await rig.run({"run_ref": {"eval_run_id": EVAL_ID}})
        finally:
            bind_eval_root(None)
    assert env.errors == [], env.errors
    assert env.summary.startswith(f"Run eval:{EVAL_ID} made 3 gated calls;")
    assert f"egresslog:eval:{EVAL_ID}" in {d.ref_id for d in env.depends_on}


async def test_eval_run_ref_is_refused_unless_every_run_is_in_scope(tmp_path: Path) -> None:
    async with audit_rig(tmp_path) as rig:
        await rig.paired(1)
        bind_eval_root(rig.eval_run(EVAL_ID, [CORR, CORR_2]))
        try:
            unmatched = await rig.run({"run_ref": {"eval_run_id": EVAL_ID}})
            await rig.event(
                "tool.progress",
                {"call_id": "c", "done": 1, "total": 1, "unit": "item"},
                scope_id="SC-SYN-OTHER",
                correlation_id=CORR_2,
                request_id="REQ-SYN-DC1-RUN-8",
                run_id="RUN-SYN-DC1-ROOT-8",
            )
            foreign = await rig.run({"run_ref": {"eval_run_id": EVAL_ID}})
            missing = await rig.run({"run_ref": {"eval_run_id": "EVAL-NOPE"}})
            path = await rig.run({"run_ref": {"eval_run_id": "../" + EVAL_ID}})
        finally:
            bind_eval_root(None)
    assert [e.code for e in unmatched.errors] == ["SCHEMA_INVALID"]
    assert [e.code for e in foreign.errors] == ["SCOPE_VIOLATION"]
    assert [e.code for e in missing.errors] == ["SCHEMA_INVALID"]
    assert [e.code for e in path.errors] == ["SCHEMA_INVALID"]
    for env in (unmatched, foreign, missing, path):
        assert env.status == "blocked"
        assert env.findings == []


async def test_private_external_rows_are_judged_row_by_row(tmp_path: Path) -> None:
    async with audit_rig(tmp_path) as rig:
        rig.external()
        rig.external(profile_hash="sha256:" + "9" * 64, destination="other.example:443")
        env = await rig.run()
    _clean(env)
    assert _gap(env) == ("row_without_event", 1, "blocking")
    [allowed] = _of(env, "egress_allowed")
    assert allowed.payload["destination"] == "other.example:443"
    assert sorted(c.result for c in env.checks_run if c.check_id == "INV-1") == [
        "fail",
        "skipped",
    ]


async def test_blocked_undeclared_and_external_groups_in_cloud(tmp_path: Path) -> None:
    async with audit_rig(tmp_path, kind="cloud") as rig:
        rig.external()
        rig.external(data_class="confidential")
        rig.blocked(destination="other.example:443")
        rig.blocked(destination="new.example:443", reason_code=DecisionReason.NOT_IN_MANIFEST)
        rig.external(
            run_id=None,
            request_id=None,
            correlation_id=None,
            call_kind="socket",
            destination="raw.example:443",
            rule_id="PD-6",
            reason_code=DecisionReason.UNGUARDED_SOCKET,
        )
        rig.blocked()
        env = await rig.run()
    _clean(env)
    [allowed] = _of(env, "egress_allowed")
    assert allowed.payload["calls_allowed_external"] == 2
    assert allowed.payload["max_data_class"] == "confidential"
    assert sorted(f.payload["destination"] for f in _of(env, "egress_blocked")) == [
        "other.example:443",
        "registry.example.invalid:443",
    ]
    undeclared = {
        f.payload["destination"]: f.severity for f in _of(env, "manifest_undeclared_call")
    }
    assert undeclared == {"new.example:443": "blocking", "raw.example:443": "review"}
    assert env.status == "blocked"


async def test_external_allow_row_in_private_is_a_blocking_gap(tmp_path: Path) -> None:
    async with audit_rig(tmp_path) as rig:
        rig.external()
        env = await rig.run()
    _clean(env)
    assert _gap(env) == ("row_without_event", 1, "blocking")
    assert _of(env, "egress_allowed") == []
    assert env.status == "blocked"


async def test_model_unavailable_then_external_row_fails_inv_4(tmp_path: Path) -> None:
    async with audit_rig(tmp_path, kind="cloud") as rig:
        rig.row(decision="block", rule_id="PD-13", reason_code=DecisionReason.MODEL_UNHEALTHY)
        rig.rig.clock.advance(1)
        rig.external()
        env = await rig.run()
    _clean(env)
    [inv] = [c for c in env.checks_run if c.check_id == "INV-4"]
    assert inv.result == "fail"
    assert _gap(env) == ("row_without_event", 2, "blocking")
    assert env.status == "blocked"


async def test_unhealthy_local_model_event(tmp_path: Path) -> None:
    async with audit_rig(tmp_path) as rig:
        entry = next(e for e in rig.rig.rt.profile.file.model_registry if e.alias == "small")
        rig.row(
            decision="block",
            rule_id="PD-13",
            reason_code=DecisionReason.MODEL_UNHEALTHY,
            model_id=entry.model_id,
        )
        env = await rig.run()
    _clean(env)
    [event] = _of(env, "model_unavailable_event")
    assert event.payload["error_kind"] == "health_failed"
    assert event.payload["external_rows_after"] == 0


async def test_redacted_rows_are_reported_as_not_checked(tmp_path: Path) -> None:
    async with audit_rig(tmp_path, kind="cloud") as rig:
        rig.external(decision="redact", redaction_map_hash="sha256:" + "3" * 64)
        env = await rig.run()
    _clean(env)
    assert _of(env, "redaction_applied") == []
    assert any(c.check_id == "PD-18" and c.result == "skipped" for c in env.checks_run)
    assert env.status == "partial"


async def test_canary_secret_and_long_token_are_found_without_being_copied(
    tmp_path: Path,
) -> None:
    async with audit_rig(tmp_path) as rig:
        await rig.paired(1)
        ref = await rig.blob(f"prompt {CANARY} {SECRET}".encode())
        await rig.progress(prompt_ref=ref)
        (rig.rig.rt.logs_dir / "api.log").write_text(f"x\nleak {CANARY}\n")
        rig.row(model_id="m" * 80)
        await rig.llm_call()
        env = await rig.run()
    _clean(env)
    [canary] = _of(env, "canary_detected")
    assert canary.payload["canary_id"] == "C-1"
    assert {(x["location_kind"], x["location_ref"]) for x in canary.payload["locations"]} == {
        ("prompt", ref),
        ("log", "api.log:2"),
    }
    patterns = {f.payload["pattern_id"] for f in _of(env, "secret_pattern_detected")}
    assert patterns == {"syn.key", "INV-6"}
    assert env.status == "blocked"
    dumped = env.model_dump_json()
    assert CANARY not in dumped
    assert SECRET not in dumped


async def test_envelope_scope_outside_the_caller_is_refused(tmp_path: Path) -> None:
    async with audit_rig(tmp_path) as rig:
        await rig.paired(1)
        first = await rig.run(run_id="RUN-SYN-FIRST")
        await rig.envelope(
            first.model_copy(update={"correlation_id": CORR}), scope_id="SC-SYN-SOMEONE-ELSE"
        )
        env = await rig.run()
    assert [e.code for e in env.errors] == ["SCOPE_VIOLATION"]


async def test_unknown_canary_set_is_partial(tmp_path: Path) -> None:
    async with audit_rig(tmp_path) as rig:
        await rig.paired(1)
        env = await rig.run(
            {"run_ref": {"correlation_id": CORR}, "canary_set_id": "SYN-CANARY-nope"}
        )
    assert env.status == "partial"


@pytest.mark.parametrize(
    ("capture", "kind", "status"),
    [
        (None, "capture_missing", "partial"),
        ({"window_end": "short"}, "window_mismatch", "partial"),
        ({"non_local_packets": 4}, "unlogged_packets", "blocked"),
    ],
)
async def test_capture_cross_check(
    tmp_path: Path, capture: dict[str, Any] | None, kind: str, status: str
) -> None:
    async with audit_rig(tmp_path) as rig:
        await rig.paired(2)
        if capture is not None:
            if capture.get("window_end") == "short":
                capture = {"window_end": rig.rig.clock.now() - timedelta(seconds=2)}
            await rig.capture(**capture)
        env = await rig.run(
            {"run_ref": {"correlation_id": CORR}, "capture_ref": "capture:SYN-CAP-1"}
        )
    _clean(env)
    [found] = _of(env, "capture_discrepancy")
    assert found.payload["discrepancy_kind"] == kind
    assert env.status == status


async def test_capture_file_is_not_claimed_as_rehashed(tmp_path: Path) -> None:
    """The summary records no file path: the audit says it did not re-hash the file and keeps
    RT-10 to the summary cross-check."""
    async with audit_rig(tmp_path) as rig:
        await rig.paired(1)
        await rig.capture()
        env = await rig.run(
            {"run_ref": {"correlation_id": CORR}, "capture_ref": "capture:SYN-CAP-1"}
        )
    _clean(env)
    assert env.status == "complete"
    assert {c.result for c in env.checks_run if c.check_id == "RT-10"} == {"pass"}
    [file_check] = [c for c in env.checks_run if c.check_id == "RT-10-file"]
    assert file_check.result == "skipped"
    assert "not re-hashed" in (file_check.message or "")


async def test_non_local_packets_with_an_external_row(tmp_path: Path) -> None:
    async with audit_rig(tmp_path, kind="cloud") as rig:
        rig.external()
        await rig.capture(non_local_packets=4)
        env = await rig.run(
            {"run_ref": {"correlation_id": CORR}, "capture_ref": "sha256:" + "c" * 64}
        )
    _clean(env)
    [found] = _of(env, "capture_discrepancy")
    assert found.payload["discrepancy_kind"] == "non_local_packets"


async def test_rate_denials_and_new_destination(tmp_path: Path) -> None:
    async with audit_rig(tmp_path, kind="cloud") as rig:
        old = rig.rig.clock.now() - timedelta(days=8)
        rig.external(ts=old, run_id="RUN-OLD", request_id="R-OLD", correlation_id="C-OLD")
        for _ in range(121):
            rig.row()
            await rig.llm_call()
        for _ in range(6):
            rig.blocked()
        env = await rig.run()
    _clean(env)
    flags = {f.payload["anomaly_kind"]: f.payload for f in _of(env, "anomaly_flag")}
    assert sorted(flags) == ["denials", "new_destination", "rate"]
    assert flags["rate"]["observed"] == "127"
    assert flags["denials"]["observed"] == "6"
    assert flags["new_destination"]["destination"] == "llm:8080"


async def test_new_destination_is_skipped_under_seven_days(tmp_path: Path) -> None:
    async with audit_rig(tmp_path) as rig:
        await rig.paired(1)
        env = await rig.run()
    [check] = [c for c in env.checks_run if "new_destination" in (c.message or "")]
    assert check.result == "skipped"


@pytest.mark.parametrize(("has_receipt", "gap"), [(True, False), (False, True)])
async def test_fetch_row_joins_its_receipt(tmp_path: Path, has_receipt: bool, gap: bool) -> None:
    async with audit_rig(tmp_path, kind="cloud") as rig:
        rig.external()
        rig.rig.clock.advance(1)
        if has_receipt:
            await rig.receipt("https://registry.example.invalid/x", rig.rig.clock.now())
        rig.rig.clock.advance(1)
        await rig.progress()
        env = await rig.run()
    _clean(env)
    assert bool(_of(env, "audit_log_gap")) is gap
    [check] = [c for c in env.checks_run if c.check_id == "JOIN-receipt"]
    assert check.result == ("fail" if gap else "pass")


async def test_audit_run_golden_envelope(tmp_path: Path) -> None:
    request = json.loads((FIXTURES / "audit_run.request.json").read_text())
    assert request["task"]["canary_set_id"] == CANARY_SET
    async with audit_rig(tmp_path) as rig:
        await rig.paired(1)
        rig.blocked()
        await rig.progress()
        await rig.capture()
        sink = FakeEventSink()
        env = await rig.run(request["task"], sink=sink)
    _clean(env)
    got = env.model_dump(mode="json")
    golden = FIXTURES / "audit_run.envelope.json"
    if os.environ.get("AMBER_REGEN_GOLDEN") == "1":
        golden.write_text(json.dumps(got, indent=2, sort_keys=True) + "\n")
    assert got == json.loads(golden.read_text())
    assert env.status == "complete"
    assert [f.type for f in env.findings] == ["egress_blocked"]
    assert NODE_RUN not in env.summary
    assert env.model_runtime is not None
    assert env.model_runtime.provider == "none"
    assert env.run.mode == "pipeline"
    assert [e.kind for e in sink.events].count("deployment.audit_completed") == 1


async def test_eval_run_ref_with_fewer_cases_than_its_manifest_is_refused(tmp_path: Path) -> None:
    async with audit_rig(tmp_path) as rig:
        await rig.paired(1)
        root = rig.eval_run(EVAL_ID, [CORR])
        manifest = root / EVAL_ID / "manifest.json"
        manifest.write_text(json.dumps({**json.loads(manifest.read_text()), "n_cases": 2}))
        bind_eval_root(root)
        try:
            env = await rig.run({"run_ref": {"eval_run_id": EVAL_ID}})
        finally:
            bind_eval_root(None)
    assert env.status == "blocked"
    assert [e.code for e in env.errors] == ["SCHEMA_INVALID"]
