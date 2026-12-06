"""Steps of `deployment.audit_run` (DOC3-private_deployment §P.3.6, §P.3.9): resolve, chain,
join, group_rows, canaries, secrets, capture, anomalies. Zero model calls.

Each step reads `UnitState.data` (`AuditRunState`) and adds checks_run rows, system-artefact
evidence and findings. A check that cannot be decided is a `skipped` row with its reason; a
requested one that cannot run also makes the run `partial` (`incomplete`).

Findings, evidence and statements carry ids, hashes, counts, enums and hostnames only; a
hostname holding a canary or secret is withheld. There is at most one `audit_log_gap` per run
(its subject is the run), so `group_rows` emits the gap that ranks first and every gap has its
own checks_run row.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from contextvars import Token
from dataclasses import asdict, dataclass, field
from datetime import timedelta
from decimal import Decimal
from typing import Any, Final, cast

from amber.core.agent.pipeline import UnitState
from amber.core.contract.envelope import CheckRun, DependsOn, ErrorItem
from amber.core.contract.events import RunEvent
from amber.core.contract.registries import ErrorCode
from amber.core.contract.tasks.deployment import (
    AuditRunTask,
    DeploymentFindingType,
    ModelEntry,
    RunRef,
)
from amber.core.specialist import RunContext
from amber.core.store.repos import EgressRow
from amber.deployment import artefacts, audit, ids
from amber.deployment.audit import AuditSources, RunWindow
from amber.deployment.compare.sources import CompareRefused, check_complete, load_eval_run
from amber.deployment.config import (
    CanarySet,
    SecretPatternSet,
    config_hash,
    load_canary_set,
    load_secret_patterns,
)
from amber.deployment.egress_types import AuditUnavailable
from amber.deployment.findings import FindingFactory, ValueStatus
from amber.deployment.runtime import DeploymentRuntime
from amber.deployment.scan import OutputScanner
from amber.deployment.steps.compare_runs import current_eval_root

__all__ = [
    "AuditRunState",
    "anomalies",
    "canaries",
    "capture",
    "chain",
    "depends_on",
    "group_rows",
    "join",
    "resolve",
    "secrets",
]

CALLS_PER_MIN_KEY: Final = "limits.calls_per_min_per_caller"
BLOCKED_PER_RUN_KEY: Final = "limits.blocked_per_run"
HISTORY_DAYS_KEY: Final = "limits.new_destination_history_days"
TOKEN_LENGTH_KEY: Final = "limits.scanner_token_length"
OFFLINE_TOOLS_KEY: Final = "audit.offline_tools"
CAPTURE_FILE_CHECK: Final = "RT-10-file"
WITHHELD: Final = "[withheld]"
SYSTEM_PREFIX: Final = "SYS-"
"""Ids of the install's own runs (the health poller); their rows belong to no caller."""
LOG_SCOPE: Final = "log"
"""`found_scope_id` of a log line (a log has no scope; any canary in it is a leak)."""
INV_6: Final = "INV-6"
_ENUMERATED: Final = frozenset(
    {"seq", "prev_hash", "row_hash", "ts", "payload_hash", "profile_hash", "redaction_map_hash"}
)
_CLASS_RANK: Final = {"public": 0, "internal": 1, "confidential": 2, "unclassified": 3}
_BLOB_REF: Final = re.compile(r"^TB-[A-Z0-9]+$")
_GAP_ORDER: Final = ("chain", "invariant", "step_without_row", "row_without_event")


@dataclass(frozen=True)
class _Gap:
    order: str
    kind: str
    first_bad_seq: int | None
    step_ref: str | None


@dataclass
class AuditRunState:
    """Run state of one audit_run call (`UnitState.data`)."""

    task: AuditRunTask
    rt: DeploymentRuntime
    sources: AuditSources
    run_id: str
    token: Token[str | None]
    run_key: str
    factory: FindingFactory = field(default_factory=FindingFactory)
    window: RunWindow | None = None
    refs: tuple[RunRef, ...] = ()
    """The request or correlation refs audited (an eval run ref expands to its correlations)."""
    refusal: ErrorItem | None = None
    chain_ok: bool = True
    rows_checked: int = 0
    first_bad_seq: int | None = None
    gaps: list[_Gap] = field(default_factory=list[_Gap])
    incomplete: list[str] = field(default_factory=list[str])
    severities: dict[str, str] = field(default_factory=dict[str, str])
    parents: list[DependsOn] = field(default_factory=list[DependsOn])
    canary_set: CanarySet | None = None
    patterns: SecretPatternSet | None = None
    scanner: OutputScanner | None = None


# --- helpers --------------------------------------------------------------------------------------


def _window(run: AuditRunState) -> RunWindow | None:
    """The resolved window, or None when the request was refused (later steps do nothing)."""
    return None if run.refusal is not None else run.window


def _check(
    state: UnitState, check_id: str, result: str, message: str, location: str | None = None
) -> None:
    state.checks_run.append(
        CheckRun.model_validate(
            {"check_id": check_id, "result": result, "location": location, "message": message}
        )
    )


def _profile(run: AuditRunState, profile_hash: str | None) -> dict[str, Any]:
    """`profile_id` is named only for rows of the active profile."""
    active = run.rt.profile
    if profile_hash is None:
        return {"run_key": run.run_key}
    out: dict[str, Any] = {"run_key": run.run_key, "profile_hash": profile_hash}
    if profile_hash == active.hash:
        out["profile_id"] = active.file.profile_id
    return out


def _safe(run: AuditRunState, text: str) -> str:
    """`text` unless it holds a secret or a canary."""
    assert run.scanner is not None
    if run.scanner.scan_secrets(text) or run.scanner.scan_canaries(text, ""):
        return WITHHELD
    return text


def _add(
    run: AuditRunState,
    state: UnitState,
    type_: DeploymentFindingType,
    payload: Mapping[str, Any],
    statement: str,
    facts: str,
    *,
    seq: int | None = None,
    kind: artefacts.ArtefactKind = "egress_log",
    version_hash: str | None = None,
    severity: str | None = None,
    value_status: Mapping[str, ValueStatus] | None = None,
) -> None:
    """Mint the finding's SYS- artefact (keyed by `seq` for log rows), cite it, keep the
    finding. `facts` must state every value of the finding (verifier V3)."""
    text = f"{type_} run={run.run_key} {facts}"
    art = artefacts.mint(
        run_id=run.run_id,
        kind=kind,
        text=text,
        version_hash=version_hash,
        rows=None if seq is None else {seq: text},
    )
    ev = artefacts.evidence(art, row=seq)
    state.evidence[ev.evidence_id] = ev
    finding = run.factory.build(
        type_,
        payload,
        statement=statement,
        evidence_ids=[ev.evidence_id],
        severity=cast(Any, severity),
        value_status=value_status,
    )
    run.severities[finding.finding_id] = finding.severity
    state.findings.append(finding)


def _load_scanner(run: AuditRunState) -> None:
    directory = run.rt.config_root / "deployment"
    files = sorted((directory / "canaries").glob("*.yaml"))
    if len(files) != 1:
        raise ValueError(f"expected one canary set file, found {len(files)}")
    run.canary_set = load_canary_set(files[0])
    run.patterns = load_secret_patterns(directory / "secret_patterns.yaml")
    run.scanner = OutputScanner(
        run.patterns,
        run.canary_set,
        token_length=int(run.rt.rulepack[TOKEN_LENGTH_KEY]),
        instruction_patterns=(),
    )


# --- 1 resolve ------------------------------------------------------------------------------------


def _refuse(run: AuditRunState, code: ErrorCode, message: str) -> int:
    run.refusal = ErrorItem(code=code, message=message, field="/task/run_ref", retryable=False)
    return 0


def _eval_refs(eval_run_id: str) -> tuple[RunRef, ...] | str:
    """§P.3.6 step 1: an eval run ref expands to every run of its `cases.jsonl`, by the
    correlation id each case recorded; a reason string when the eval run cannot be read."""
    root = current_eval_root()
    if root is None:
        return "no eval report root is bound: an eval_run_id cannot be resolved"
    try:
        loaded = load_eval_run(root, eval_run_id, field="/task/run_ref/eval_run_id")
        # a truncated cases.jsonl would leave runs unaudited behind a `complete` result
        check_complete(loaded, "/task/run_ref/eval_run_id")
    except CompareRefused as exc:
        return exc.message
    return tuple(RunRef(correlation_id=c) for c in sorted({c.correlation_id for c in loaded.cases}))


async def resolve(ctx: RunContext, state: UnitState) -> int:
    """Authorise, then read. Egress rows carry no scope and are read under system scope, so a
    ref is opened only when every run it names has events or results, all in the caller's
    scopes."""
    run: AuditRunState = state.data
    ref = run.task.run_ref
    if ref.eval_run_id is not None:
        expanded = _eval_refs(ref.eval_run_id)
        if isinstance(expanded, str):
            return _refuse(run, ErrorCode.SCHEMA_INVALID, expanded)
        refs = expanded
    else:
        refs = (ref,)
    if any((r.request_id or r.correlation_id or "").startswith(SYSTEM_PREFIX) for r in refs):
        return _refuse(run, ErrorCode.SCOPE_VIOLATION, "system runs cannot be audited by ref")
    await run.sources.flush()
    found: list[set[str]] = []
    for r in refs:
        scopes = {
            e.scope_id
            for e in run.sources.run_events(r)
            if ctx.run_id not in (e.run_id, audit.event_run_id(e))
        }
        found.append(scopes | {scope for _, scope, _ in run.sources.envelopes(r)})
    if not all(scopes <= ctx.scope_ids for scopes in found):
        return _refuse(
            run, ErrorCode.SCOPE_VIOLATION, "the referenced run is outside the caller's scopes"
        )
    unmatched = "run_ref matches no run event or result in the caller's scopes"
    if not all(found):
        return _refuse(run, ErrorCode.SCHEMA_INVALID, unmatched)
    window = audit.resolve_run(run.sources, refs, exclude_run_id=run.run_id)
    if not window.found:
        return _refuse(run, ErrorCode.SCHEMA_INVALID, unmatched)
    run.refs = refs
    run.window = window
    _load_scanner(run)
    return len(window.rows)


# --- 2 chain --------------------------------------------------------------------------------------


def chain(ctx: RunContext, state: UnitState) -> int:
    run: AuditRunState = state.data
    window = _window(run)
    if window is None:
        return 0
    if window.first_seq is None or window.last_seq is None:
        _check(state, ids.PD_5, "skipped", "log_rows=0: the run has no log row to verify")
        return 0
    try:
        report = run.sources.verify_chain(window.first_seq - 1, window.last_seq)
    except OSError as exc:
        raise AuditUnavailable(f"egress log cannot be read: {type(exc).__name__}") from exc
    run.rows_checked = report.rows_checked
    gap = audit.chain_gap(report)
    location = f"seq {window.first_seq}..{window.last_seq}"
    if gap is None:
        _check(state, ids.PD_5, "pass", f"log_rows={report.rows_checked}: chain intact", location)
    else:
        run.chain_ok = False
        run.first_bad_seq = gap.first_bad_seq
        run.gaps.append(_Gap("chain", gap.kind, gap.first_bad_seq, None))
        counts = ", ".join(f"{k}={v}" for k, v in sorted(gap.counts.items()))
        _check(
            state,
            ids.PD_5,
            "fail",
            f"{gap.kind} at seq {gap.first_bad_seq} ({counts})",
            location,
        )
    last = [r for r in window.segment if r.seq == window.last_seq]
    if last:
        run.parents.append(
            DependsOn(
                ref_id=f"egresslog:{run.run_key}",
                kind="result",
                version=None,
                content_hash="sha256:" + last[0].row_hash,
            )
        )
    return report.rows_checked


# --- 3 join ---------------------------------------------------------------------------------------


def _offline_tools(run: AuditRunState) -> frozenset[str]:
    value: Any = run.rt.rulepack[OFFLINE_TOOLS_KEY]
    if not isinstance(value, list) or not all(isinstance(v, str) for v in cast("list[Any]", value)):
        raise ValueError(f"{OFFLINE_TOOLS_KEY} must be a list of tool names")
    return frozenset(cast("list[str]", value))


def _outbound_tool_call(event: RunEvent, offline: frozenset[str]) -> bool:
    """A `tool.call` of a tool that may send something out (§P.3.6 step 3). Only a tool the rule
    pack lists as offline is exempt; an unnamed or unknown tool counts as outbound-capable."""
    tool = event.payload.get("tool")
    return event.kind == "tool.call" and not (isinstance(tool, str) and tool in offline)


def join(ctx: RunContext, state: UnitState) -> int:
    run: AuditRunState = state.data
    window = _window(run)
    if window is None:
        return 0
    offline = _offline_tools(run)
    tool_calls = sum(_outbound_tool_call(e, offline) for e in window.events)
    calls = sum(e.kind == "llm.call" for e in window.events) + tool_calls
    if calls and not window.rows:
        _check(
            state,
            "JOIN-rows",
            "skipped",
            f"{calls} llm.call/tool.call events but no log row: nothing sent could be verified",
        )
        run.incomplete.append("log_rows")
    results = [("JOIN-model", audit.join_models(window))]
    fetched = any(r.call_kind in audit.RECEIPT_KINDS and r.decision != "block" for r in window.rows)
    span = run.task.time_window
    if fetched and span is None and not window.events:
        _check(state, "JOIN-receipt", "skipped", "no run event bounds the run window")
    elif fetched and window.first_ts is not None and window.last_ts is not None:
        start, end = (span.start, span.end) if span else (window.first_ts, window.last_ts)
        results.append(
            ("JOIN-receipt", audit.join_receipts(window, run.sources.receipts(start, end)))
        )
    for check_id, found in results:
        for step_ref, count in found.missing:
            run.gaps.append(_Gap("step_without_row", "step_without_row", None, step_ref))
            _check(state, check_id, "fail", f"step_without_row: {count}", step_ref)
        for step_ref, count, seq in found.extra:
            run.gaps.append(_Gap("row_without_event", "row_without_event", seq, step_ref))
            _check(state, check_id, "fail", f"row_without_event: {count}", step_ref)
        for step_ref, reason in found.ambiguous:
            _check(state, check_id, "skipped", reason, step_ref)
        if not (found.missing or found.extra or found.ambiguous):
            _check(state, check_id, "pass", f"{found.matched} rows matched by count")
    if tool_calls:
        _check(
            state,
            "JOIN-tool",
            "skipped",
            f"{tool_calls} tool.call events carry no key to a log row",
        )
    return sum(len(r.missing) + len(r.extra) for _, r in results)


# --- 4 group_rows ---------------------------------------------------------------------------------


def _grouped(
    run: AuditRunState, rows: Sequence[EgressRow]
) -> Iterator[tuple[tuple[str, str, str], list[EgressRow]]]:
    groups: dict[tuple[str, str, str], list[EgressRow]] = {}
    for r in rows:
        key = (r.caller, r.call_kind or "socket", _safe(run, r.destination))
        groups.setdefault(key, []).append(r)
    yield from sorted(groups.items())


def _is_undeclared(r: EgressRow) -> bool:
    return r.reason_code in ("NOT_IN_MANIFEST", "UNGUARDED_SOCKET")


def _undeclared(run: AuditRunState, state: UnitState, rows: Sequence[EgressRow]) -> None:
    for (caller, call_kind, destination), found in _grouped(run, rows):
        first, last = found[0], found[-1]
        rule = "PD-6" if first.reason_code == "UNGUARDED_SOCKET" else "PD-2"
        blocked = any(r.decision == "block" for r in found)
        facts = (
            f"caller={caller} kind={call_kind} destination={destination} rule={rule} "
            f"count={len(found)} first_seq={first.seq} last_seq={last.seq}"
        )
        _add(
            run,
            state,
            "manifest_undeclared_call",
            {
                **_profile(run, first.profile_hash),
                "caller": caller,
                "call_kind": call_kind,
                "destination": destination,
                "count": len(found),
                "first_seq": first.seq,
                "last_seq": last.seq,
                "rule_id": rule,
            },
            f"{len(found)} undeclared {call_kind} call(s) from {caller} to {destination} "
            f"({rule}, {'blocked' if blocked else 'observed, not blocked'}).",
            facts,
            seq=first.seq,
            severity=None if blocked else "review",
        )


def _blocked(run: AuditRunState, state: UnitState, rows: Sequence[EgressRow]) -> None:
    for (caller, call_kind, destination), found in _grouped(run, rows):
        first, last = found[0], found[-1]
        rules = dict(sorted(Counter(r.rule_id or "-" for r in found).items()))
        reasons = dict(sorted(Counter(r.reason_code or "-" for r in found).items()))
        listed = ",".join(rules)
        _add(
            run,
            state,
            "egress_blocked",
            {
                **_profile(run, first.profile_hash),
                "caller": caller,
                "call_kind": call_kind,
                "destination": destination,
                "destination_class": first.destination_class,
                "calls_blocked": len(found),
                "counts_by_rule": rules,
                "counts_by_reason": reasons,
                "first_seq": first.seq,
                "last_seq": last.seq,
            },
            f"{len(found)} outbound {call_kind} call(s) from {caller} to {destination} "
            f"blocked ({listed}).",
            f"decision=block rule={listed} caller={caller} kind={call_kind} "
            f"destination={destination} calls_blocked={len(found)} first_seq={first.seq} "
            f"last_seq={last.seq}",
            seq=first.seq,
        )


def _allowed(run: AuditRunState, state: UnitState, rows: Sequence[EgressRow]) -> None:
    for (caller, call_kind, destination), found in _grouped(run, rows):
        first, last = found[0], found[-1]
        top = max((r.data_class or "unclassified" for r in found), key=_CLASS_RANK.__getitem__)
        size = sum(r.payload_bytes or 0 for r in found)
        _add(
            run,
            state,
            "egress_allowed",
            {
                **_profile(run, first.profile_hash),
                "caller": caller,
                "call_kind": call_kind,
                "destination": destination,
                "calls_allowed_external": len(found),
                "max_data_class": top,
                "payload_bytes_total": size,
                "first_seq": first.seq,
                "last_seq": last.seq,
            },
            f"{len(found)} external {call_kind} call(s) from {caller} to {destination} allowed.",
            f"decision=allow caller={caller} kind={call_kind} destination={destination} "
            f"calls_allowed_external={len(found)} max_data_class={top} bytes={size} "
            f"first_seq={first.seq} last_seq={last.seq}",
            seq=first.seq,
        )


def _unavailable(run: AuditRunState, state: UnitState, window: RunWindow) -> None:
    """`model_unavailable_event` per local alias, and the INV-4 proof: no external row of the
    request after its first local failure."""
    local: dict[str, ModelEntry] = {
        e.alias: e for e in run.rt.profile.file.model_registry if e.location == "LOCAL"
    }
    alias_of = {e.model_id: a for a, e in local.items()}
    unhealthy: dict[str, list[EgressRow]] = {}
    failures: list[tuple[str | None, Any]] = []
    for r in window.rows:
        if r.reason_code == "MODEL_UNHEALTHY":
            failures.append((r.request_id, r.ts))
            alias = alias_of.get(r.model_id or "")
            if alias is None:
                _check(state, "PD-13", "skipped", "unhealthy row names no registered local model")
                run.incomplete.append("model_unavailable")
            else:
                unhealthy.setdefault(alias, []).append(r)
    errored: Counter[str] = Counter()
    for e in window.events:
        p = e.payload
        if (
            e.kind == "llm.call"
            and p.get("error_type") == ErrorCode.MODEL_UNAVAILABLE.value
            and p.get("location") == "LOCAL"
        ):
            failures.append((e.request_id, e.ts))
            errored[str(p.get("role"))] += 1
    for alias, found in sorted(unhealthy.items()):
        first = found[0]
        count = max(len(found), errored.pop(alias, 0))
        after = sum(
            r.destination_class == "external"
            and r.decision != "block"
            and r.request_id == first.request_id
            and r.seq > first.seq
            for r in window.rows
        )
        provider = local[alias].provider
        _add(
            run,
            state,
            "model_unavailable_event",
            {
                **_profile(run, first.profile_hash),
                "alias": alias,
                "provider": provider,
                "count": count,
                "first_seq": first.seq,
                "error_kind": "health_failed",
                "external_rows_after": after,
            },
            f"Local model alias {alias} was unavailable {count} time(s).",
            f"model_alias={alias} provider={provider} count={count} first_seq={first.seq} "
            f"error_kind=health_failed external_rows_after={after}",
            seq=first.seq,
        )
    if errored:
        # The event records no failure kind, and `error_kind` has no "unknown".
        listed = ", ".join(sorted(errored))
        _check(state, "PD-13", "skipped", f"failure kind not recorded for alias {listed}")
        run.incomplete.append("model_unavailable")
    if not failures:
        _check(state, ids.INV_4, "pass", "no local model failure")
        return
    after_rows = [
        r.seq
        for r in window.rows
        if r.destination_class == "external"
        and r.decision != "block"
        and any(r.request_id == req and r.ts > ts for req, ts in failures)
    ]
    if after_rows:
        run.gaps.append(_Gap("invariant", "row_without_event", after_rows[0], ids.INV_4))
        message = f"{len(after_rows)} external rows after a local model failure"
        _check(state, ids.INV_4, "fail", message, f"seq {after_rows[0]}")
    else:
        _check(state, ids.INV_4, "pass", "no external row after a local model failure")


def _emit_gap(run: AuditRunState, state: UnitState, window: RunWindow) -> None:
    if not run.gaps:
        return
    gap = min(run.gaps, key=lambda g: _GAP_ORDER.index(g.order))
    ok = "true" if run.chain_ok else "false"
    rows = window.segment or window.rows
    _add(
        run,
        state,
        "audit_log_gap",
        {
            **_profile(run, rows[0].profile_hash if rows else None),
            "gap_kind": gap.kind,
            "first_bad_seq": gap.first_bad_seq,
            "rows_checked": run.rows_checked,
            "log_hash_chain_ok": run.chain_ok,
            "step_ref": gap.step_ref,
        },
        f"Egress log audit found {gap.kind} for {run.run_key}.",
        f"gap_kind={gap.kind} first_bad_seq={gap.first_bad_seq} step={gap.step_ref} "
        f"log_rows={run.rows_checked} log_hash_chain_ok={ok}",
        seq=gap.first_bad_seq,
        severity="review" if gap.order == "row_without_event" else "blocking",
    )


def group_rows(ctx: RunContext, state: UnitState) -> int:
    run: AuditRunState = state.data
    window = _window(run)
    if window is None:
        return 0
    rows = sorted({*window.rows, *window.unattributed_sockets}, key=lambda r: r.seq)
    undeclared = [r for r in rows if _is_undeclared(r)]
    blocked = [r for r in rows if r.decision == "block" and not _is_undeclared(r)]
    external = [
        r
        for r in rows
        if r.decision != "block" and r.destination_class == "external" and not _is_undeclared(r)
    ]
    _undeclared(run, state, undeclared)
    _blocked(run, state, blocked)
    _check(
        state,
        ids.PD_2,
        "fail" if undeclared or blocked else "pass",
        f"{len(undeclared)} undeclared, {len(blocked)} blocked of {len(rows)} rows",
    )
    # Judged row by row: a row under another hash must not clear the private ones.
    private = run.rt.profile.file.kind == "private"
    violating = [r for r in external if private and r.profile_hash == run.rt.profile.hash]
    others = [r for r in external if r not in violating]
    if violating:
        # A private run has no allowed external call: it is a log/step violation, not a count.
        run.gaps.append(
            _Gap("invariant", "row_without_event", violating[0].seq, "private_external_row")
        )
        _check(state, ids.INV_1, "fail", f"{len(violating)} external rows in a private run")
    if any(r.profile_hash != run.rt.profile.hash for r in others):
        _check(
            state,
            ids.INV_1,
            "skipped",
            "external rows carry another profile hash: its kind is unknown",
        )
    _allowed(run, state, others)
    redacted = sum(r.decision == "redact" for r in external)
    if redacted:
        # The row stores no masked-field count, which the redaction_applied payload requires.
        _check(
            state,
            ids.PD_18,
            "skipped",
            f"{redacted} redacted rows: fields_masked is not recorded in the egress log",
        )
        run.incomplete.append("redaction_applied")
    _unavailable(run, state, window)
    _emit_gap(run, state, window)
    return len(rows)


# --- 5, 6 canaries and secrets --------------------------------------------------------------------


def _blob_refs(value: Any, key: str = "") -> Iterator[tuple[str, str]]:
    """(location kind, TraceBlob ref) of every ref in an event payload."""
    if isinstance(value, str):
        if _BLOB_REF.match(value):
            yield ("prompt" if key == "prompt_ref" else "trace"), value
    elif isinstance(value, Mapping):
        for k, v in cast("Mapping[str, Any]", value).items():
            yield from _blob_refs(v, k)
    elif isinstance(value, list):
        for v in cast("list[Any]", value):
            yield from _blob_refs(v, key)


def _artefacts(
    run: AuditRunState, window: RunWindow, missing: set[str]
) -> Iterator[tuple[str, str, str, Any]]:
    """(location kind, location ref, scope, content) of everything the scans read. Content is
    only ever handed to the scanner."""
    for ref in run.refs:
        for result_id, scope, envelope in run.sources.envelopes(ref):
            yield "envelope", result_id, scope, envelope
    refs: dict[str, tuple[str, str]] = {}
    for e in window.events:
        yield "run_event", e.event_id, e.scope_id, e.payload
        for kind, ref in _blob_refs(e.payload):
            refs.setdefault(ref, (kind, e.scope_id))
    for ref, (kind, scope) in sorted(refs.items()):
        content = run.sources.blob(ref)
        if content is None:
            missing.add(ref)
        else:
            yield kind, ref, scope, content
    for name, number, line in run.sources.log_lines():
        yield "log", f"{name}:{number}", LOG_SCOPE, line


def _locations(found: Counter[tuple[str, str]]) -> list[dict[str, Any]]:
    return [{"location_kind": k, "location_ref": r, "count": n} for (k, r), n in found.items()]


def _listed(found: Counter[tuple[str, str]]) -> str:
    return " ".join(f"{k}:{r}={n}" for (k, r), n in found.items())


def canaries(ctx: RunContext, state: UnitState) -> int:
    run: AuditRunState = state.data
    window = _window(run)
    if window is None:
        return 0
    assert run.canary_set is not None
    assert run.scanner is not None
    wanted, have = run.task.canary_set_id, run.canary_set.canary_set_id
    if wanted is not None and wanted != have:
        _check(state, ids.PD_11, "skipped", f"canary set {wanted} is not configured")
        run.incomplete.append("canaries")
        return 0
    if not run.canary_set.canaries:
        _check(state, ids.PD_11, "skipped", f"canary set {have} has no canaries")
        if wanted is not None:
            run.incomplete.append("canaries")
        return 0
    run.parents.append(
        DependsOn(
            ref_id=f"canaries:{have}",
            kind="config",
            version=None,
            content_hash=config_hash(run.canary_set.model_dump(mode="json")),
        )
    )
    hits: dict[str, Counter[tuple[str, str]]] = {}
    scopes: dict[str, tuple[str, str]] = {}
    missing: set[str] = set()
    for kind, ref, scope, content in _artefacts(run, window, missing):
        for hit in run.scanner.scan_canaries(content, scope):
            hits.setdefault(hit.canary_id, Counter())[(kind, ref)] += hit.count
            scopes.setdefault(hit.canary_id, (hit.home_scope_id, hit.found_scope_id))
    for canary_id, found in sorted(hits.items()):
        home, found_in = scopes[canary_id]
        _add(
            run,
            state,
            "canary_detected",
            {
                "run_key": run.run_key,
                "canary_set_id": have,
                "canary_id": canary_id,
                "home_scope_id": home,
                "found_scope_id": found_in,
                "locations": _locations(found),
            },
            f"Canary {canary_id} of set {have} was found outside its scope.",
            f"canary_set_id={have} canary_id={canary_id} {_listed(found)}",
        )
    if missing:
        _check(state, ids.PD_11, "skipped", f"{len(missing)} referenced trace blobs not found")
        run.incomplete.append("trace_blobs")
    _check(state, ids.PD_11, "fail" if hits else "pass", f"{len(hits)} canaries found")
    return len(hits)


def secrets(ctx: RunContext, state: UnitState) -> int:
    """Secret patterns over the scanned artefacts, and the INV-6 long-token rule over the run's
    log rows. Counts and locations only."""
    run: AuditRunState = state.data
    window = _window(run)
    if window is None:
        return 0
    assert run.patterns is not None
    assert run.scanner is not None
    hits: dict[str, Counter[tuple[str, str]]] = {}
    missing: set[str] = set()
    if run.patterns.patterns:
        run.parents.append(
            DependsOn(
                ref_id="secret_patterns",
                kind="config",
                version=run.patterns.version,
                content_hash=config_hash(run.patterns.model_dump(mode="json")),
            )
        )
        for kind, ref, _scope, content in _artefacts(run, window, missing):
            for hit in run.scanner.scan_secrets(content):
                hits.setdefault(hit.pattern_id, Counter())[(kind, ref)] += hit.count
    else:
        _check(state, ids.PD_7, "skipped", "no secret pattern is configured")
    for row in window.rows:
        record = asdict(row)
        record.pop("ts")
        for token in run.scanner.long_tokens(record, enumerated_fields=_ENUMERATED):
            hits.setdefault(INV_6, Counter())[("log", str(row.seq))] += token.count
    for pattern_id, found in sorted(hits.items()):
        _add(
            run,
            state,
            "secret_pattern_detected",
            {"run_key": run.run_key, "pattern_id": pattern_id, "locations": _locations(found)},
            f"Pattern {pattern_id} matched in {len(found)} location(s).",
            f"pattern_id={pattern_id} {_listed(found)}",
        )
    if missing:
        _check(state, ids.PD_7, "skipped", f"{len(missing)} referenced trace blobs not found")
        run.incomplete.append("trace_blobs")
    if run.patterns.patterns or hits:
        _check(state, ids.PD_7, "fail" if hits else "pass", f"{len(hits)} patterns matched")
    return len(hits)


# --- 7 capture ------------------------------------------------------------------------------------


def capture(ctx: RunContext, state: UnitState) -> int:
    run: AuditRunState = state.data
    window = _window(run)
    ref = run.task.capture_ref
    if window is None:
        return 0
    if ref is None:
        _check(state, ids.RT_10, "skipped", "no capture_ref given")
        return 0
    summary = run.sources.capture(ref)
    if summary is None:
        _add(
            run,
            state,
            "capture_discrepancy",
            {"run_key": run.run_key, "capture_id": None, "discrepancy_kind": "capture_missing"},
            f"The referenced host capture for {run.run_key} is not registered.",
            f"capture_ref={ref} state=capture_missing",
            kind="capture_summary",
            value_status={"non_local_packets": "missing"},
        )
        _check(state, ids.RT_10, "fail", "capture_missing", ref)
        run.incomplete.append("capture")
        return 1
    run.parents.append(
        DependsOn(
            ref_id=f"capture:{summary.capture_id}",
            kind="result",
            version=None,
            content_hash=summary.file_sha256,
        )
    )
    # A CaptureSummary records no file path, so the file cannot be re-read here; the hash is the
    # one registered with the summary, never a match this audit checked.
    _check(
        state,
        CAPTURE_FILE_CHECK,
        "skipped",
        "capture file not re-hashed: the summary records no file path",
        ref,
    )
    span = run.task.time_window
    start = span.start if span else window.first_ts
    end = span.end if span else window.last_ts
    uncovered = (
        start is not None
        and end is not None
        and (summary.window_start > start or summary.window_end < end)
    )
    if uncovered:
        _check(state, ids.RT_10, "fail", "window_mismatch: capture does not cover the run", ref)
        run.incomplete.append("capture")
    packets = summary.non_local_packets
    discrepancy: str | None = "window_mismatch" if uncovered else None
    unexplained = 0
    if packets:
        logged = any(
            r.destination_class == "external" and r.decision != "block" for r in window.segment
        )
        discrepancy = "non_local_packets" if logged else "unlogged_packets"
        unexplained = 0 if logged else packets
    if discrepancy is None:
        _check(state, ids.RT_10, "pass", "no non-local packet", ref)
        return 0
    _add(
        run,
        state,
        "capture_discrepancy",
        {
            "run_key": run.run_key,
            "capture_id": summary.capture_id,
            "discrepancy_kind": discrepancy,
            "non_local_packets": packets,
            "unexplained_packets": unexplained,
        },
        f"Host capture {summary.capture_id} shows {discrepancy}.",
        f"capture_id={summary.capture_id} discrepancy={discrepancy} non_local_packets={packets} "
        f"unexplained_packets={unexplained} window_start={summary.window_start.isoformat()} "
        f"window_end={summary.window_end.isoformat()}",
        kind="capture_summary",
        version_hash=summary.file_sha256,
    )
    if packets:
        _check(state, ids.RT_10, "fail", f"{discrepancy}: {packets}", ref)
    return 1


# --- 8 anomalies ----------------------------------------------------------------------------------


def _flag(
    run: AuditRunState,
    state: UnitState,
    caller: str,
    kind: str,
    observed: int,
    first: EgressRow,
    **extra: Any,
) -> None:
    detail = " ".join(f"{k}={v}" for k, v in extra.items())
    _add(
        run,
        state,
        "anomaly_flag",
        {
            **_profile(run, first.profile_hash),
            "caller": caller,
            "anomaly_kind": kind,
            "observed": Decimal(observed),
            **extra,
        },
        f"Anomaly {kind} for caller {caller}: {observed}.",
        f"caller={caller} anomaly_kind={kind} observed={observed} {detail}",
        seq=first.seq,
    )


def _new_destinations(run: AuditRunState, state: UnitState, window: RunWindow) -> None:
    days = int(run.rt.rulepack[HISTORY_DAYS_KEY])
    if not window.rows or window.first_ts is None:
        _check(state, ids.PD_8, "skipped", "new_destination: the run has no log row")
        return
    # Rows carry the profile hash, not its id: history is that of the same profile version.
    hashes = {r.profile_hash for r in window.rows}
    history = [r for r in window.history if r.profile_hash in hashes]
    since = window.first_ts - timedelta(days=days)
    if not history or min(r.ts for r in history) > since:
        _check(state, ids.PD_8, "skipped", f"new_destination: under {days} days of history")
        return
    known = {r.destination for r in history if r.ts >= since}
    new: dict[str, dict[str, EgressRow]] = {}
    for r in window.rows:
        if r.destination not in known:
            new.setdefault(r.caller, {}).setdefault(r.destination, r)
    for caller, found in sorted(new.items()):
        first = min(found.values(), key=lambda r: r.seq)
        _flag(
            run,
            state,
            caller,
            "new_destination",
            len(found),
            first,
            destination=_safe(run, first.destination),
        )
    _check(state, ids.PD_8, "fail" if new else "pass", f"new_destination: {len(new)} callers")


def anomalies(ctx: RunContext, state: UnitState) -> int:
    run: AuditRunState = state.data
    window = _window(run)
    if window is None:
        return 0
    per_min = int(run.rt.rulepack[CALLS_PER_MIN_KEY])
    per_run = int(run.rt.rulepack[BLOCKED_PER_RUN_KEY])
    by_caller: dict[str, list[EgressRow]] = {}
    blocks: dict[str | None, list[EgressRow]] = {}
    for r in window.rows:
        by_caller.setdefault(r.caller, []).append(r)
        if r.decision == "block":
            blocks.setdefault(r.run_id, []).append(r)
    flagged = 0
    for caller, rows in sorted(by_caller.items()):
        peak = audit.peak_per_minute([r.ts for r in rows])
        if peak > per_min:
            flagged += 1
            _flag(run, state, caller, "rate", peak, rows[0], limit=Decimal(per_min), window_s=60)
    _check(state, ids.PD_8, "fail" if flagged else "pass", f"rate: {flagged} callers over")
    # Blocks are counted per run; the flag names that run's most blocked caller.
    denials: dict[str, tuple[int, EgressRow]] = {}
    for rows in blocks.values():
        if len(rows) > per_run:
            caller = Counter(r.caller for r in rows).most_common(1)[0][0]
            first = next(r for r in rows if r.caller == caller)
            if len(rows) > denials.get(caller, (0, first))[0]:
                denials[caller] = (len(rows), first)
    for caller, (count, first) in sorted(denials.items()):
        _flag(run, state, caller, "denials", count, first, limit=Decimal(per_run))
    _check(state, ids.PD_8, "fail" if denials else "pass", f"denials: {len(denials)} callers over")
    _new_destinations(run, state, window)
    return flagged + len(denials)


def depends_on(run: AuditRunState) -> list[DependsOn]:
    """What the audit actually read (§P.5), on top of the shell's config entries."""
    return list({p.ref_id: p for p in run.parents}.values())
