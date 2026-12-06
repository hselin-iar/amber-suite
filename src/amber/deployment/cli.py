"""`amber-deploy` / `python -m amber.deployment.cli` (DOC3-private_deployment §P.1, §P.3.1,
§P.3.7, §P.3.10): argument parsing and the one human approval path. Not an MCP tool and not a
route; nothing in `amber.servers` or `amber.core` imports it.

Exit status (the host scripts act on it; `deploy/` holds no policy):
- 0: done (check: no blocking finding; verify-log: chain intact; verify-switch: switch allowed,
  stdout is exactly the target profile id; approve: decision recorded).
- 1: a finding or a refusal (reason on stderr).
- 2: could not run (missing configuration, store or log; a command that is not built).

Environment (as in the api container, `deploy/private.yml`): `AMBER_PROFILE_PATH` (required; the
config root is two levels up), `AMBER_DB_URL` (default `sqlite:///data/amber.db` under the
working directory `/var/amber`), `AMBER_LOGS_DIR` (default `/var/amber/logs`),
`AMBER_CONTROL_SOCKET` (default `/tmp/amber-deploy-control.sock`).

`check` and `audit` execute inside the serving `api` process over `AMBER_CONTROL_SOCKET` (so they
never take a second `egress.jsonl` mirror lock); when no serving process is listening they exit 2.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any, Final, TextIO, cast
from urllib.parse import urlsplit

from pydantic import ValidationError
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from amber.core.contract.decisions import HumanDecision
from amber.core.contract.envelope import Envelope
from amber.core.contract.ids import digest26
from amber.core.contract.registries import DecisionKind, RoleAlias
from amber.core.contract.tasks.deployment import (
    PLACEHOLDER_BASIS,
    CaptureSummary,
    HardwareProfile,
    ModelSelectionRecord,
    PolicyChangePayload,
)
from amber.core.llm.capabilities import Capabilities
from amber.core.llm.egress_stub import call_context, stub_http_client_factory
from amber.core.llm.gateway import LLMGateway
from amber.core.llm.models import ModelsFile
from amber.core.ports import Clock
from amber.core.store import Store, open_store
from amber.core.store.migrate import DEFAULT_DB_PATH
from amber.core.store.repos.deployment import (
    CaptureSummaryRepo,
    HardwareProfileRepo,
    ParityReportRepo,
    SmokeTestResultRepo,
)
from amber.core.store.repos.results import DecisionRepo, ResultRepo
from amber.core.store.repos.shared import EgressLogRepo
from amber.core.store.scope import ScopeGuard
from amber.deployment.compare import (
    CompareRefused,
    build_report,
    load_eval_run,
    parity_rules,
    write_report,
)
from amber.deployment.compare.sources import BASELINE_FIELD, CANDIDATE_FIELD
from amber.deployment.config import config_hash, load_rulepack
from amber.deployment.egress_log import verify_log
from amber.deployment.models import ProfileInvalidError
from amber.deployment.profile import load_hash_inputs, load_profile
from amber.deployment.profile_switch import (
    SWITCH_MAX_AGE_KEY,
    SwitchRequestInvalid,
    newer_switches,
    read_switch_request,
    static_check,
    verify_switch,
)
from amber.deployment.proof import (
    AuditEvidence,
    EdgeCounterSummary,
    audit_evidence,
    edge_counter_delta,
    evaluate_proof,
    summarise_pktmon_text,
    summarise_tcpdump,
    summarise_wf_log,
    write_proof_report,
)
from amber.deployment.runtime import (
    DEPLOYMENT_SCOPE,
    EGRESS_LOG_FILE,
    StoreDecisionSource,
    WallClock,
)
from amber.deployment.smoke.protocol import (
    CANDIDATES_PATH,
    PROTOCOL_LOCK,
    PROTOCOL_PATH,
    ProtocolLockError,
    SmokeCandidateEntry,
    committed_hash,
    load_candidates,
    load_protocol,
    load_smoke_cases,
    verify_protocol_lock,
)
from amber.deployment.smoke.report import write_report as write_smoke_report
from amber.deployment.smoke.runner import run_smoke, select_candidates_for_vram
from amber.deployment.smoke.server import (
    GENERIC_CHAT_FORMAT,
    ManagedLlmServer,
    StartedServer,
    model_entry_for_candidate,
    probe_hardware_profile,
)
from amber.deployment.steps.compare_runs import compute

__all__ = ["CONFIRM_WORD", "EXIT_FAIL", "EXIT_OK", "EXIT_UNAVAILABLE", "NOT_COMPOSED", "main"]

EXIT_OK: Final = 0
EXIT_FAIL: Final = 1
EXIT_UNAVAILABLE: Final = 2
CONFIRM_WORD: Final = "APPROVE"
PROG: Final = "amber-deploy"
DEFAULT_LOGS_DIR: Final = "/var/amber/logs"
DEFAULT_CONTROL_SOCKET: Final = "/tmp/amber-deploy-control.sock"
DEFAULT_SMOKE_BASE_URL: Final = "http://127.0.0.1:8080/v1"
_LOCAL_SMOKE_HOSTS: Final = frozenset({"127.0.0.1", "localhost", "::1", "llm"})
NOT_COMPOSED: Final = {
    "check": (
        "serving api process is not reachable on the control socket; start the stack so "
        "deployment.check_profile runs inside the serving api process without contending for "
        "the egress log mirror lock"
    ),
    "audit": (
        "serving api process is not reachable on the control socket; start the stack so "
        "deployment.audit_run runs inside the serving api process with its live ChainWriter"
    ),
}
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$")
_PROFILE_ID = re.compile(r"^[a-z][a-z0-9_]{1,31}$")


class _Unavailable(Exception):
    """Could not run: exit 2, message on stderr."""


class _Refused(Exception):
    """A refusal: exit 1, message on stderr."""


@dataclass(frozen=True)
class _Io:
    env: Mapping[str, str]
    stdin: TextIO
    stdout: TextIO
    stderr: TextIO
    clock: Clock

    def out(self, line: str) -> None:
        self.stdout.write(line + "\n")

    def err(self, line: str) -> None:
        self.stderr.write(f"{PROG}: {line}\n")

    def config_root(self) -> Path:
        profile_path = self.env.get("AMBER_PROFILE_PATH")
        if not profile_path:
            raise _Unavailable("AMBER_PROFILE_PATH is not set")
        root = Path(profile_path).parent.parent
        if not (root / "profiles").is_dir():
            raise _Unavailable(f"no config root at {root}")
        return root

    def db_url(self) -> str:
        """The store URL; an SQLite file that does not exist is never created here."""
        url = self.env.get("AMBER_DB_URL") or f"sqlite:///{DEFAULT_DB_PATH}"
        try:
            database = make_url(url).database
        except Exception as exc:  # sqlalchemy raises ArgumentError and ValueError subclasses
            kind = type(exc).__name__
            raise _Unavailable(f"AMBER_DB_URL is not a database URL ({kind})") from exc
        if database and database != ":memory:" and not Path(database).is_file():
            raise _Unavailable(f"store not found at {database}")
        return url


# --- commands -------------------------------------------------------------------------------------


# A check or audit runs inside the serving process; this bounds a server that never answers.
CONTROL_CLIENT_TIMEOUT_S = 600.0


async def _ipc_call(sock_path: Path, payload: Mapping[str, Any]) -> dict[str, Any]:
    reader, writer = await asyncio.open_unix_connection(str(sock_path))
    try:
        writer.write((json.dumps(dict(payload)) + "\n").encode("utf-8"))
        await writer.drain()
        raw = await asyncio.wait_for(reader.readline(), timeout=CONTROL_CLIENT_TIMEOUT_S)
        data: Any = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("invalid control response")
        return {str(k): v for k, v in cast("dict[Any, Any]", data).items()}
    finally:
        writer.close()
        await writer.wait_closed()


def _via_control_socket(cmd: str, payload: Mapping[str, Any], io: _Io) -> int:
    sock_path = Path(io.env.get("AMBER_CONTROL_SOCKET") or DEFAULT_CONTROL_SOCKET)
    if not sock_path.exists():
        raise _Unavailable(f"{NOT_COMPOSED[cmd]} (missing {sock_path})")
    try:
        resp = asyncio.run(_ipc_call(sock_path, payload))
    except (OSError, ValueError) as exc:
        raise _Unavailable(f"{NOT_COMPOSED[cmd]} ({type(exc).__name__})") from exc
    out = resp.get("stdout")
    err = resp.get("stderr")
    if isinstance(out, str) and out:
        io.stdout.write(out)
    if isinstance(err, str) and err:
        io.stderr.write(err)
    code = resp.get("exit_code")
    return code if isinstance(code, int) else EXIT_UNAVAILABLE


def _remote_check(args: argparse.Namespace, io: _Io) -> int:
    _ = args
    return _via_control_socket("check", {"command": "check"}, io)


def _remote_audit(args: argparse.Namespace, io: _Io) -> int:
    return _via_control_socket(
        "audit",
        {
            "command": "audit",
            "request_id": args.request_id,
            "correlation_id": args.correlation_id,
            "scopes": list(args.scope or []),
        },
        io,
    )


class _SmokeHttpGetter:
    """`HttpGetter` backed by `stub_http_client_factory` inside a local health-poll context."""

    def __init__(self) -> None:
        self._factory = stub_http_client_factory()
        self._client = self._factory("deployment", "health.poll")

    async def get(self, url: str) -> Any:
        with call_context(
            run_id="SYS-deployment-smoke-health",
            request_id="REQ-SMOKE-HEALTH",
            correlation_id="COR-SMOKE-HEALTH",
            project_id="SYS-deployment",
            scope_id=DEPLOYMENT_SCOPE,
            caller="deployment",
            channel="guarded_client",
            call_kind="model",
            purpose="health.poll",
        ):
            return await self._client.get(url)

    async def aclose(self) -> None:
        await self._client.aclose()


def _validate_local_smoke_url(base_url: str) -> str:
    parsed = urlsplit(base_url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"} or host not in _LOCAL_SMOKE_HOSTS:
        raise _Refused(
            f"smoke --base-url must target a local llama-server host ({sorted(_LOCAL_SMOKE_HOSTS)})"
        )
    return base_url.rstrip("/")


def _smoke_gateway_for(
    candidate: SmokeCandidateEntry,
    started: StartedServer,
    *,
    base_url: str,
) -> LLMGateway:
    entry = model_entry_for_candidate(
        candidate,
        ctx_tokens=started.ctx_tokens,
        base_url=base_url,
        server_version=started.props.build_info,
    )
    caps = Capabilities(
        json_schema=True,
        tools=started.props.chat_format != GENERIC_CHAT_FORMAT,
        logprobs=False,
        vision=False,
        max_context=max(512, started.ctx_tokens),
        reasoning=False,
        basis="DOC3 §P.3.13 smoke candidate props",
    )
    models = ModelsFile.model_validate(
        {
            "version": 1,
            "capabilities": {entry.provider: caps},
            "costs": [],
            "profiles": {"smoke": {"mid": entry}},
        }
    )
    return LLMGateway(
        models,
        "smoke",
        get_http_client=stub_http_client_factory(),
        call_context=call_context,
    )


def _smoke_candidate_subset(
    all_candidates: Sequence[SmokeCandidateEntry], selected_ids: Sequence[str]
) -> list[SmokeCandidateEntry]:
    if not selected_ids:
        return list(all_candidates)
    by_id = {c.id: c for c in all_candidates}
    unknown = [cid for cid in selected_ids if cid not in by_id]
    if unknown:
        raise _Refused(f"unknown smoke candidate(s): {', '.join(unknown)}")
    return [by_id[cid] for cid in selected_ids]


def _smoke_refusal_reasons(
    proto_basis: str,
    server_digest: str,
    candidates_basis: str,
    candidates: Sequence[SmokeCandidateEntry],
) -> list[str]:
    reasons: list[str] = []
    if proto_basis.startswith(PLACEHOLDER_BASIS) or server_digest.startswith(PLACEHOLDER_BASIS):
        reasons.append(
            "smoke protocol or server_image_digest still carries an unsigned placeholder"
        )
    if candidates_basis.startswith(PLACEHOLDER_BASIS):
        reasons.append("smoke_candidates.yaml still carries an unsigned placeholder basis")
    placeholders = [c.id for c in candidates if c.is_placeholder]
    if placeholders:
        reasons.append(f"placeholder candidate revisions: {', '.join(placeholders)}")
    return reasons


def _smoke_dry_run_payload(
    *,
    hw: HardwareProfile,
    proto_hash: str,
    lock_digest: str | None,
    lock_verified: bool,
    cases_count: int,
    primaries: Sequence[SmokeCandidateEntry],
    stretch: SmokeCandidateEntry | None,
    placeholders: Sequence[str],
) -> dict[str, Any]:
    return {
        "dry_run": True,
        "hardware": hw.model_dump(mode="json"),
        "protocol_hash": proto_hash,
        "protocol_lock": lock_digest,
        "lock_verified": lock_verified,
        "cases_count": cases_count,
        "shortlist_ids": [c.id for c in primaries],
        "stretch_id": None if stretch is None else stretch.id,
        "placeholder_candidates": list(placeholders),
    }


def _smoke(args: argparse.Namespace, io: _Io) -> int:
    """DOC3 §P.3.13: evaluate pinned local GGUF candidates across the frozen 10-case harness."""
    if args.dry_run and args.register:
        raise _Refused("--register persists smoke rows; a --dry-run persists nothing")
    host_os = _host_os(args)
    if not args.dry_run and host_os == "Darwin":
        raise _Unavailable("DEV MODE (macOS): no decision report is written on this host")
    proto_path = Path(args.protocol)
    lock_path = Path(args.lock)
    candidates_path = Path(args.candidates)
    try:
        candidates_file = load_candidates(candidates_path)
        proto, proto_hash = load_protocol(proto_path)
    except (OSError, ValueError, ValidationError) as exc:
        raise _Unavailable(
            f"smoke protocol or candidates unreadable ({type(exc).__name__})"
        ) from exc
    lock_digest = committed_hash(lock_path)
    lock_verified = False
    if args.require_lock:
        try:
            verify_protocol_lock(proto_path, lock_path)
            lock_verified = True
        except ProtocolLockError as exc:
            raise _Refused(str(exc)) from exc
    elif lock_digest is not None:
        lock_verified = lock_digest == proto_hash
    try:
        cases = load_smoke_cases(proto_path, proto)
    except ProtocolLockError as exc:
        raise _Refused(str(exc)) from exc
    except (OSError, ValueError, ValidationError) as exc:
        raise _Unavailable(f"smoke cases unreadable ({type(exc).__name__})") from exc

    selected_pool = _smoke_candidate_subset(candidates_file.candidates, args.candidate)
    hw = probe_hardware_profile()
    primaries, stretch = select_candidates_for_vram(selected_pool, hw.vram_total_mb)
    placeholders = [c.id for c in selected_pool if c.is_placeholder]

    if args.dry_run:
        payload = _smoke_dry_run_payload(
            hw=hw,
            proto_hash=proto_hash,
            lock_digest=lock_digest,
            lock_verified=lock_verified,
            cases_count=len(cases),
            primaries=primaries,
            stretch=stretch,
            placeholders=placeholders,
        )
        io.out(json.dumps(payload, indent=2, sort_keys=True))
        io.err("DRY RUN: not a smoke decision (nothing started or written)")
        return EXIT_OK

    refusals = _smoke_refusal_reasons(
        proto.basis, proto.server_image_digest, candidates_file.basis, primaries
    )
    if refusals:
        raise _Refused("; ".join(refusals))
    base_url = _validate_local_smoke_url(args.base_url)
    amber_home = args.amber_home or io.env.get("AMBER_HOME") or "/var/amber"

    async def _execute() -> Any:
        http = _SmokeHttpGetter()
        server = ManagedLlmServer(
            base_url=base_url,
            http_client=http,
            compose_file=args.compose_file,
            env_file=args.env_file,
            amber_home=amber_home,
            override_dir=args.override_dir,
            server_image_digest=proto.server_image_digest,
        )
        try:
            outcome = await run_smoke(
                selected_pool,
                server=server,
                gateway_for=lambda cand, started: _smoke_gateway_for(
                    cand, started, base_url=base_url
                ),
                protocol_path=proto_path,
                lock_path=lock_path,
                require_lock=bool(args.require_lock),
                hardware=hw,
                now=io.clock.now(),
            )
            if args.register:
                store = await open_store(io.db_url())
                try:
                    await HardwareProfileRepo(store).put(hw)
                    await SmokeTestResultRepo(store).put_many(
                        [r.model_dump(mode="python") for r in outcome.results]
                    )
                finally:
                    await store.stop()
                    store.close()
            return outcome
        finally:
            await server.stop()
            await http.aclose()

    try:
        outcome = asyncio.run(_execute())
    except _Refused:
        raise
    except _Unavailable:
        raise
    except (ProtocolLockError, ValueError) as exc:
        raise _Refused(str(exc)) from exc
    except Exception as exc:
        raise _Unavailable(f"smoke run failed ({type(exc).__name__}: {exc})") from exc

    write_smoke_report(outcome.report, Path(args.out_dir))
    io.out(outcome.report.model_dump_json(indent=2))
    return EXIT_OK


def _verify_log(args: argparse.Namespace, io: _Io) -> int:
    """§P.3.4 `verify_chain` over the whole chain: DB rows against the JSONL mirror, read only."""
    logs_dir = Path(io.env.get("AMBER_LOGS_DIR") or DEFAULT_LOGS_DIR)
    if not logs_dir.is_dir():
        raise _Unavailable(f"no log directory at {logs_dir}")
    store = Store(io.db_url())
    try:
        report = verify_log(logs_dir / EGRESS_LOG_FILE, EgressLogRepo(store))
    except (SQLAlchemyError, OSError) as exc:
        raise _Unavailable(f"egress log not readable ({type(exc).__name__})") from exc
    finally:
        store.close()
    if report.ok:
        io.out(f"chain intact: {report.rows_checked} rows")
        return EXIT_OK
    io.err(f"chain broken: {len(report.issues)} issues")
    for issue in report.issues[:20]:
        io.err(f"seq {issue.seq}: {issue.kind}")
    return EXIT_FAIL


def _verify_switch(args: argparse.Namespace, io: _Io) -> int:
    """§P.3.7 host side: allowed only for a fresh, unsuperseded switch decision by a named human
    that matches the request and the target profile's current hash."""
    root = io.config_root()
    try:
        rulepack = load_rulepack(root / "rulepacks" / "deployment.yaml")
        max_age = timedelta(seconds=float(rulepack[SWITCH_MAX_AGE_KEY]))
    except (OSError, ValueError, KeyError) as exc:
        raise _Unavailable(f"rule pack {SWITCH_MAX_AGE_KEY} not readable") from exc
    try:
        request = read_switch_request(Path(args.request))
    except SwitchRequestInvalid as exc:
        raise _Refused(str(exc)) from exc
    store = Store(io.db_url())
    try:
        decisions = StoreDecisionSource(store)
        decision = decisions.get(request.decision_id)
        reason = verify_switch(
            request,
            decision,
            newer=lambda d: newer_switches(store, d),
            check=static_check(root, decisions, io.clock.now),
            now=io.clock.now(),
            max_age=max_age,
        )
    except (SQLAlchemyError, ValidationError) as exc:
        raise _Unavailable(f"decision store not readable ({type(exc).__name__})") from exc
    finally:
        store.close()
    if reason is not None:
        raise _Refused(reason)
    io.out(request.target_profile_id)
    return EXIT_OK


def _approve(args: argparse.Namespace, io: _Io) -> int:
    """§P.3.1: writes one `HumanDecision(policy_change)` under `SYS-deployment` after the typed
    word; never writes a policy file."""
    if args.profile is not None and args.alias is not None:
        raise _Refused("--alias belongs to --model-selection")
    if not _NAME.fullmatch(args.by):
        raise _Refused("--by needs a person's name (letters, digits, . _ @ -)")
    actor = f"human:{args.by}"
    reason = args.reason.strip()
    if not 1 <= len(reason) <= 500:
        raise _Refused("--reason needs 1 to 500 characters")
    root = io.config_root()
    url = io.db_url()
    return asyncio.run(_approve_async(args, io, root, url, actor, reason))


async def _approve_async(
    args: argparse.Namespace, io: _Io, root: Path, url: str, actor: str, reason: str
) -> int:
    try:
        store = await open_store(url, migrate_to_head=False)
    except SQLAlchemyError as exc:
        raise _Unavailable(f"decision store not readable ({type(exc).__name__})") from exc
    try:
        now = io.clock.now()
        guard = ScopeGuard(scope_ids=frozenset({DEPLOYMENT_SCOPE}), price_view=False)
        if args.profile is not None:
            subject_ref, subject_hash, payload = _profile_change(
                args, io, root, store, guard, now, reason
            )
        else:
            subject_ref, subject_hash, payload = _model_change(args, io, reason)
        try:
            existing = len(DecisionRepo(store).for_subject(guard, subject_ref))
        except SQLAlchemyError as exc:
            raise _Unavailable(f"decision store not readable ({type(exc).__name__})") from exc
        io.stderr.write(f"Type {CONFIRM_WORD} to record this decision as {actor}: ")
        io.stderr.flush()
        if io.stdin.readline().rstrip("\r\n") != CONFIRM_WORD:
            raise _Refused("not confirmed; nothing recorded")
        decision = HumanDecision(
            decision_id="DEC-"
            + digest26(
                [
                    payload.change_kind,
                    subject_ref,
                    subject_hash,
                    actor,
                    now.isoformat(),
                    reason,
                    str(existing),
                ]
            ),
            kind=DecisionKind.POLICY_CHANGE,
            subject_ref=subject_ref,
            subject_hash=subject_hash,
            decided_by=actor,
            decided_at=now,
            decision=payload.model_dump(mode="json", exclude_none=True),
            reasons=[reason],
        )
        try:
            await DecisionRepo(store).append(guard, DEPLOYMENT_SCOPE, decision)
        except Exception as exc:  # the store's writer surfaces any DB error here
            raise _Unavailable(f"decision not recorded ({type(exc).__name__})") from exc
        io.out(decision.decision_id)
        return EXIT_OK
    finally:
        await store.stop()
        store.close()


def _profile_change(
    args: argparse.Namespace,
    io: _Io,
    root: Path,
    store: Store,
    guard: ScopeGuard,
    now: datetime,
    reason: str,
) -> tuple[str, str, PolicyChangePayload]:
    """`approve_profile`: prints the hash inputs, by input, and the last approval of the
    profile; the decision's `new_profile_hash` is the hash shown."""
    profile_id: str = args.profile
    path = root / "profiles" / f"{profile_id}.yaml"
    if not _PROFILE_ID.fullmatch(profile_id) or not path.is_file():
        raise _Refused(f"unknown profile {profile_id!r}")
    decisions = StoreDecisionSource(store)
    subject_ref = f"profile:{profile_id}"
    try:
        loaded = load_profile(path, decisions, now=now, config_dir=root)
        inputs = load_hash_inputs(path, root)
        last = _last_profile_approval(DecisionRepo(store).for_subject(guard, subject_ref))
    except ProfileInvalidError as exc:
        raise _Refused(f"profile {profile_id} is invalid: {exc}") from exc
    except SQLAlchemyError as exc:
        raise _Unavailable(f"decision store not readable ({type(exc).__name__})") from exc
    except (OSError, ValueError) as exc:
        raise _Unavailable(f"profile {profile_id} not readable ({type(exc).__name__})") from exc
    io.out(f"profile {profile_id} (kind {loaded.file.kind}, version {loaded.file.version})")
    io.out(f"profile_hash {loaded.hash}")
    for name in sorted(inputs):
        if name == "manifests":
            for caller, digest in sorted(inputs[name].items()):
                io.out(f"  manifests/{caller} {digest}")
        else:
            io.out(f"  {name} {config_hash(inputs[name])}")
    if last is None:
        io.out("no earlier approval of this profile")
    else:
        changed = "unchanged" if last[1] == loaded.hash else "changed"
        io.out(f"last approval {last[0]} hash {last[1]}: {changed}")
    payload = PolicyChangePayload(
        change_kind="approve_profile",
        subject_id=profile_id,
        approve=True,
        reason=reason,
        target_profile_id=profile_id,
        new_profile_hash=loaded.hash,
    )
    return subject_ref, loaded.hash, payload


def _last_profile_approval(decisions: Sequence[HumanDecision]) -> tuple[str, str] | None:
    best: HumanDecision | None = None
    best_hash = ""
    for d in decisions:
        try:
            p = PolicyChangePayload.model_validate(d.decision)
        except ValidationError:
            continue
        if p.change_kind != "approve_profile" or not p.approve or p.new_profile_hash is None:
            continue
        if best is None or d.decided_at > best.decided_at:
            best, best_hash = d, p.new_profile_hash
    return None if best is None else (best.decision_id, best_hash)


def _model_change(
    args: argparse.Namespace, io: _Io, reason: str
) -> tuple[str, str, PolicyChangePayload]:
    """`record_model_selection` (A13 item 2): one decision per alias, which backs that alias's
    `ModelEntry.decision_ref` (RT-01 matches `subject_id` to the alias)."""
    if args.alias is None:
        raise _Refused("--model-selection needs --alias")
    try:
        alias = RoleAlias(args.alias)
    except ValueError as exc:
        raise _Refused(f"unknown alias {args.alias!r}") from exc
    try:
        raw: Any = json.loads(Path(args.model_selection).read_text(encoding="utf-8"))
        record = ModelSelectionRecord.model_validate(raw)
    except OSError as exc:
        raise _Refused(f"model selection file not readable ({exc.strerror})") from exc
    except (ValueError, ValidationError) as exc:
        raise _Refused("model selection file is not a ModelSelectionRecord") from exc
    if alias not in record.alias_scope:
        raise _Refused(f"alias {alias.value} is not in the record's alias_scope")
    for key, value in record.model_dump(mode="json").items():
        io.out(f"  {key} {value}")
    payload = PolicyChangePayload(
        change_kind="record_model_selection",
        subject_id=alias.value,
        approve=True,
        reason=reason,
        model_selection=record,
    )
    return f"model:{alias.value}", record.weights_sha256, payload


def _parse_iso_utc(raw: str | None, fallback: datetime) -> datetime:
    if raw is None:
        return fallback
    parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"timestamp {raw!r} requires timezone")
    return parsed


def _host_os(args: argparse.Namespace) -> str:
    """The detected host. `--host-os` replaces it only in a dry run (which writes nothing);
    elsewhere it may only declare macOS, which restricts and never unlocks."""
    detected = platform.system()
    override: str | None = args.host_os
    if override is None or override == detected:
        return detected
    if args.dry_run:
        return override
    if override == "Darwin":
        return override
    raise _Refused(
        f"--host-os {override} differs from the detected host {detected}; "
        "it overrides only a --dry-run"
    )


def _compose_cidrs(args: argparse.Namespace) -> list[str]:
    cidrs: list[str] = list(args.compose_cidr or [])
    if args.compose_cidrs_file is not None:
        try:
            text = Path(args.compose_cidrs_file).read_text(encoding="utf-8")
        except OSError as exc:
            raise _Unavailable(f"compose CIDR file not readable ({exc.strerror})") from exc
        cidrs.extend(text.split())
    if not cidrs:
        raise _Unavailable(
            "at least one compose CIDR is required (--compose-cidr or --compose-cidrs-file)"
        )
    return cidrs


def _edge_counter(args: argparse.Namespace) -> EdgeCounterSummary | None:
    if (args.before_edge is None) != (args.after_edge is None):
        raise _Unavailable("--before-edge and --after-edge must be given together")
    if args.before_edge is None or args.after_edge is None:
        return None
    try:
        before_obj: Any = json.loads(Path(args.before_edge).read_text(encoding="utf-8"))
        after_obj: Any = json.loads(Path(args.after_edge).read_text(encoding="utf-8"))
        if not isinstance(before_obj, dict) or not isinstance(after_obj, dict):
            raise ValueError("edge status files must be JSON objects")
        journal_txt = (
            Path(args.journal).read_text(encoding="utf-8", errors="replace")
            if args.journal is not None
            else ""
        )
        return edge_counter_delta(
            cast("Mapping[str, Any]", before_obj),
            cast("Mapping[str, Any]", after_obj),
            journalctl_text=journal_txt,
        )
    except (OSError, ValueError) as exc:
        raise _Unavailable(f"edge counter inputs unreadable ({exc})") from exc


def _summarise_capture(
    args: argparse.Namespace,
    path: Path,
    cidrs: list[str],
    capture_id: str,
    window: _Window,
    drop: int | None,
) -> CaptureSummary:
    common: dict[str, Any] = {
        "capture_id": capture_id,
        "window_start": window.start,
        "window_end": window.end,
        "edge_drop_counter": drop,
    }
    try:
        if args.tool == "tcpdump":
            return summarise_tcpdump(path, cidrs, **common)
        if args.tool == "pktmon":
            return summarise_pktmon_text(path, cidrs, **common)
        return summarise_wf_log(path, cidrs, local_tz=window.wf_tz, **common)
    except (OSError, RuntimeError, ValueError) as exc:
        raise _Unavailable(f"capture parse failed ({exc})") from exc


def _register_capture(summary: CaptureSummary, io: _Io) -> None:
    async def _store_summary() -> None:
        store = await open_store(io.db_url())
        try:
            await CaptureSummaryRepo(store).put(summary)
        finally:
            await store.stop()
            store.close()

    try:
        asyncio.run(_store_summary())
    except _Unavailable:
        raise
    except Exception as exc:
        raise _Unavailable(f"capture registration failed ({type(exc).__name__})") from exc


@dataclass(frozen=True)
class _Window:
    start: datetime
    end: datetime
    wf_tz: tzinfo | None


_WINDOW_KEYS: Final = ("WINDOW_START", "WINDOW_END")
_UTC_OFFSET = re.compile(r"^(?:Z|([+-])(\d{2}):(\d{2}))$")


def _read_window_file(path: str) -> _Window:
    """`capture_window.env` as the capture script writes it: `WINDOW_START` and `WINDOW_END` (ISO
    with a zone), and for the Windows Firewall log `WF_UTC_OFFSET` (`+HH:MM`, `-HH:MM` or `Z`).
    A missing, repeated or malformed value is refused."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise _Unavailable(f"capture window file not readable ({exc.strerror})") from exc
    values: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        key, sep, value = line.strip().partition("=")
        if not sep or key in values:
            raise _Unavailable(
                f"capture window file line {line.strip()[:60]!r} is not KEY=VALUE once"
            )
        values[key] = value.strip()
    missing = [k for k in _WINDOW_KEYS if not values.get(k)]
    if missing:
        raise _Unavailable(f"capture window file lacks {', '.join(missing)}")
    try:
        start = _parse_iso_utc(values["WINDOW_START"], datetime.min)
        end = _parse_iso_utc(values["WINDOW_END"], datetime.min)
    except ValueError as exc:
        raise _Unavailable(f"capture window file has an invalid timestamp ({exc})") from exc
    if end < start:
        raise _Unavailable("capture window file: WINDOW_END is before WINDOW_START")
    wf_tz: tzinfo | None = None
    if "WF_UTC_OFFSET" in values:
        m = _UTC_OFFSET.fullmatch(values["WF_UTC_OFFSET"])
        if m is None:
            raise _Unavailable("capture window file: WF_UTC_OFFSET is not +HH:MM, -HH:MM or Z")
        if m.group(1) is None:
            wf_tz = UTC
        else:
            delta = timedelta(hours=int(m.group(2)), minutes=int(m.group(3)))
            wf_tz = timezone(delta if m.group(1) == "+" else -delta)
    return _Window(start, end, wf_tz)


def _proof_window(args: argparse.Namespace, now: datetime) -> _Window:
    """Live: only from `--window-file`; a typed window is refused. Dry run: the file if given,
    else the typed bounds (defaults: the last five minutes), firewall times read as UTC."""
    typed = args.window_start is not None or args.window_end is not None
    if not args.dry_run and typed:
        raise _Refused(
            "a live proof takes its window from --window-file (capture_window.env); "
            "--window-start/--window-end are for --dry-run only"
        )
    if args.window_file is not None:
        if typed:
            raise _Refused("give --window-file or --window-start/--window-end, not both")
        return _read_window_file(args.window_file)
    try:
        end = _parse_iso_utc(args.window_end, now)
        start = _parse_iso_utc(args.window_start, end - timedelta(minutes=5))
    except ValueError as exc:
        raise _Unavailable(f"invalid proof timestamp ({exc})") from exc
    return _Window(start, end, UTC)


def _stored_envelope(io: _Io, envelope: Envelope) -> dict[str, Any]:
    """The envelope the result store holds under this result_id (unredacted)."""

    async def _lookup() -> dict[str, Any] | None:
        try:
            store = await open_store(io.db_url(), migrate_to_head=False)
        except SQLAlchemyError as exc:
            raise _Unavailable(f"result store not readable ({type(exc).__name__})") from exc
        try:
            rows = ResultRepo(store).stored_by_ref(
                ScopeGuard.system_scan(), request_id=envelope.request_id
            )
        except SQLAlchemyError as exc:
            raise _Unavailable(f"result store not readable ({type(exc).__name__})") from exc
        finally:
            await store.stop()
            store.close()
        return next((raw for rid, _, raw in rows if rid == envelope.result_id), None)

    found = asyncio.run(_lookup())
    if found is None:
        raise _Unavailable(f"audit result {envelope.result_id} is not in the result store")
    return found


def _read_audit(path: str, summary: CaptureSummary, io: _Io, *, live: bool) -> AuditEvidence:
    try:
        raw: Any = json.loads(Path(path).read_text(encoding="utf-8"))
        envelope = Envelope.model_validate(raw)
    except OSError as exc:
        raise _Unavailable(f"audit envelope not readable ({exc.strerror})") from exc
    except (ValueError, ValidationError) as exc:
        raise _Unavailable("audit envelope is not a deployment.audit_run result envelope") from exc
    if live:
        try:
            stored = Envelope.model_validate(_stored_envelope(io, envelope))
        except ValidationError as exc:
            raise _Unavailable(f"stored audit {envelope.result_id} does not validate") from exc
        if stored.model_dump(mode="json") != envelope.model_dump(mode="json"):
            raise _Refused(
                f"audit envelope {path} differs from result {envelope.result_id} in the result "
                "store; only the stored audit counts"
            )
    try:
        return audit_evidence(envelope, summary)
    except ValueError as exc:
        raise _Unavailable(f"audit envelope unusable ({exc})") from exc


def _proof(args: argparse.Namespace, io: _Io) -> int:
    """§P.3.12. Live: passes only on A (`--net-off-confirmed`) + B (the capture) + C (an
    `audit_run` envelope that cross-checked this capture). `--register` without
    `--audit-envelope` only registers the capture (the audit needs it first) and evaluates
    nothing. Live, the window comes only from `--window-file` and the audit envelope file must
    equal the envelope the result store holds under its result_id. A dry run is never a proof
    and writes or registers nothing."""
    if args.dry_run and args.out_report is not None:
        raise _Refused("--out-report writes a decision report; a --dry-run writes none")
    if args.dry_run and args.register:
        raise _Refused("--register persists a capture; a --dry-run persists nothing")
    host_os = _host_os(args)
    if not args.dry_run and host_os == "Darwin":
        raise _Unavailable("DEV MODE (macOS): no decision report is written on this host")
    register_only = args.register and args.audit_envelope is None and args.out_report is None
    if not args.dry_run:
        needed = ["--capture-id", "--window-file"]
        if not register_only:
            needed += ["--audit-envelope", "--net-off-confirmed"]
        missing = [flag for flag in needed if not getattr(args, flag[2:].replace("-", "_"))]
        if missing:
            raise _Unavailable(f"a live proof needs {', '.join(missing)}")
    input_path = Path(args.input)
    if not input_path.is_file():
        raise _Unavailable(f"capture input not found at {input_path}")
    cidrs = _compose_cidrs(args)
    now = io.clock.now()
    window = _proof_window(args, now)
    edge_counter = _edge_counter(args)
    capture_id = str(args.capture_id or f"CAP-{int(now.timestamp())}")
    summary = _summarise_capture(
        args,
        input_path,
        cidrs,
        capture_id,
        window,
        None if edge_counter is None else edge_counter.edge_drop_counter,
    )
    audit = (
        None
        if args.audit_envelope is None
        else _read_audit(args.audit_envelope, summary, io, live=not args.dry_run)
    )
    if args.register:
        _register_capture(summary, io)
    if register_only:
        io.out(summary.model_dump_json(indent=2))
        io.err(f"registered capture:{capture_id}; proof not evaluated (needs --audit-envelope)")
        return EXIT_OK
    report = evaluate_proof(
        mode="dry_run" if args.dry_run else "live",
        host_os=host_os,
        net_off_confirmed=bool(args.net_off_confirmed),
        capture=summary,
        audit_status=None if audit is None else audit.status,
        external_egress_rows=None if audit is None else audit.external_egress_rows,
        chain_intact=None if audit is None else audit.chain_intact,
        discrepancy_findings=[] if audit is None else audit.discrepancies,
        edge_counter=edge_counter,
        audit_result_id=None if audit is None else audit.result_id,
    )
    if args.out_report is not None:
        write_proof_report(report, Path(args.out_report))
    io.out(report.model_dump_json(indent=2))
    if args.dry_run:
        io.err("DRY RUN: not a proof (recorded or partial inputs; nothing is written)")
    return EXIT_OK if report.passed else EXIT_FAIL


def _rulepack_path(io: _Io) -> Path:
    if io.env.get("AMBER_PROFILE_PATH"):
        return io.config_root() / "rulepacks" / "deployment.yaml"
    return Path("config") / "rulepacks" / "deployment.yaml"


def _compare(args: argparse.Namespace, io: _Io) -> int:
    """`deployment.compare_runs` over two eval runs on this host (no serving process needed:
    the comparison reads files only and calls no model). Exit 0: report built, PD-20 did not
    fire; 1: refused or PD-20 fired; 2: could not run. Darwin writes no report (DEV MODE)."""
    if args.dry_run and args.register:
        raise _Refused("--register persists a parity report; a --dry-run persists nothing")
    host_os = _host_os(args)
    if not args.dry_run and host_os == "Darwin":
        raise _Unavailable("DEV MODE (macOS): no decision report is written on this host")
    try:
        rulepack = load_rulepack(Path(args.rulepack) if args.rulepack else _rulepack_path(io))
        rules = parity_rules(rulepack)
    except (OSError, ValueError, KeyError) as exc:
        raise _Unavailable(f"deployment rule pack unreadable ({type(exc).__name__})") from exc
    root = Path(args.eval_dir)
    try:
        base = load_eval_run(root, args.baseline_eval, field=BASELINE_FIELD)
        cand = load_eval_run(root, args.candidate_eval, field=CANDIDATE_FIELD)
        comp = compute(
            base,
            cand,
            case_set_hash=args.case_set_hash,
            comparison_kind=args.comparison_kind,
            specialists=args.specialist or None,
            latency_scopes=["per_llm_call", "per_specialist_run", "end_to_end"],
            resamples=args.resamples,
            rules=rules,
        )
    except CompareRefused as exc:
        raise _Refused(f"{exc.code} {exc.field}: {exc.message}") from exc
    assert comp.flags is not None
    report = build_report(
        comparison_kind=args.comparison_kind,
        case_set_hash=args.case_set_hash,
        base=base,
        cand=cand,
        rows=comp.flags.rows,
        pd20_specialists=comp.flags.pd20_specialists,
        created_at=io.clock.now(),
    )
    if not args.dry_run:
        write_report(report, base, cand, Path(args.out_dir), args.output_format)
    if args.register:

        async def _store_report() -> None:
            store = await open_store(io.db_url())
            try:
                await ParityReportRepo(store).put(report)
            finally:
                await store.stop()
                store.close()

        try:
            asyncio.run(_store_report())
        except Exception as exc:
            raise _Unavailable(f"parity report registration failed ({type(exc).__name__})") from exc
    io.out(report.model_dump_json(indent=2))
    return EXIT_FAIL if report.pd20_fired else EXIT_OK


# --- parsing --------------------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=PROG, description="Amber private deployment operator.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="deployment.check_profile of the active profile")
    audit = sub.add_parser("audit", help="deployment.audit_run of one run")
    ref = audit.add_mutually_exclusive_group(required=True)
    ref.add_argument("--request-id")
    ref.add_argument("--correlation-id")
    audit.add_argument("--scope", action="append", required=True, help="a scope the run is in")
    sub.add_parser("verify-log", help="verify the egress log hash chain against its mirror")
    vs = sub.add_parser("verify-switch", help="host side of a profile switch (PD-22)")
    vs.add_argument("--request", required=True, help="path of switch_request.json")
    approve = sub.add_parser("approve", help="record a policy_change decision (typed APPROVE)")
    what = approve.add_mutually_exclusive_group(required=True)
    what.add_argument("--profile", help="approve this profile's current hash")
    what.add_argument("--model-selection", help="ModelSelectionRecord JSON file (A13)")
    approve.add_argument("--alias", help="the role alias the model selection backs")
    approve.add_argument("--by", required=True, help="your name (recorded as human:<name>)")
    approve.add_argument("--reason", required=True)
    smoke = sub.add_parser("smoke", help="DOC3 §P.3.13 GPU candidate screening smoke harness")
    smoke.add_argument(
        "--dry-run",
        action="store_true",
        help="validate protocol/cases and print VRAM shortlist only",
    )
    smoke.add_argument("--protocol", default=str(PROTOCOL_PATH), help="smoke protocol.yaml path")
    smoke.add_argument("--lock", default=str(PROTOCOL_LOCK), help="smoke protocol.lock path")
    smoke.add_argument(
        "--candidates", default=str(CANDIDATES_PATH), help="smoke_candidates.yaml path"
    )
    smoke.add_argument("--candidate", action="append", default=[], help="limit to these ids")
    smoke.add_argument("--out-dir", default="reports", help="where smoke_<date>.json/.md go")
    smoke.add_argument(
        "--base-url", default=DEFAULT_SMOKE_BASE_URL, help="local llama-server OpenAI base URL"
    )
    smoke.add_argument("--compose-file", default="deploy/private.yml", help="compose stack file")
    smoke.add_argument("--env-file", default="deploy/.env", help="deployment env file")
    smoke.add_argument("--amber-home", help="AMBER_HOME directory holding weights/ and probes/")
    smoke.add_argument(
        "--override-dir",
        default="/tmp/amber-smoke-overrides",
        help="directory for generated compose smoke overrides",
    )
    smoke.add_argument(
        "--require-lock",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="require eval/smoke/protocol.lock to match protocol.yaml",
    )
    smoke.add_argument(
        "--register", action="store_true", help="persist HardwareProfile + SmokeTestResult"
    )
    smoke.add_argument("--host-os", help="override the detected host OS (dry run only)")
    compare = sub.add_parser("compare", help="deployment.compare_runs over two eval runs")
    compare.add_argument("--baseline-eval", required=True, help="baseline eval_run_id")
    compare.add_argument("--candidate-eval", required=True, help="candidate eval_run_id")
    compare.add_argument("--case-set-hash", required=True, help="sha256:<hex> of the case set")
    compare.add_argument("--eval-dir", default="reports/eval", help="harness eval report root")
    compare.add_argument("--out-dir", default="reports", help="where parity_<id>.json/.md go")
    compare.add_argument(
        "--comparison-kind",
        choices=("cloud_vs_private", "agentic_vs_pipeline", "prompt_versions", "model_versions"),
        default="cloud_vs_private",
    )
    compare.add_argument("--specialist", action="append", default=[], help="limit to these")
    compare.add_argument(
        "--resamples", type=int, default=2000, choices=range(200, 20001), metavar="N"
    )
    compare.add_argument("--output-format", choices=("json", "md", "both"), default="both")
    compare.add_argument("--dry-run", action="store_true", help="print the report; write no file")
    compare.add_argument("--register", action="store_true", help="persist into parity_report")
    compare.add_argument("--host-os", help="override the detected host OS (dry run only)")
    compare.add_argument("--rulepack", help="deployment rule pack (default: the config root's)")
    proof = sub.add_parser("proof", help="parse zero-egress capture and evaluate the A13 proof")
    proof.add_argument(
        "--dry-run", action="store_true", help="dry run against recorded capture files"
    )
    proof.add_argument("--tool", choices=("tcpdump", "pktmon", "wf_log"), required=True)
    proof.add_argument(
        "--input", required=True, help="path to capture pcap, pktmon txt, or pfirewall.log"
    )
    proof.add_argument("--capture-id", help="CaptureSummary capture_id (required live)")
    proof.add_argument("--compose-cidr", action="append", default=[], help="compose or WSL CIDR")
    proof.add_argument(
        "--compose-cidrs-file", help="whitespace-separated CIDRs (capture_linux.sh output)"
    )
    proof.add_argument(
        "--audit-envelope", help="deployment.audit_run result envelope JSON (Part C)"
    )
    proof.add_argument(
        "--net-off-confirmed",
        action="store_true",
        help="the network-off run completed the gold set (Part A)",
    )
    proof.add_argument("--before-edge", help="edge_rule.sh status JSON before run")
    proof.add_argument("--after-edge", help="edge_rule.sh status JSON after run")
    proof.add_argument("--journal", help="journalctl -k PD_EDGE_DROP log file")
    proof.add_argument(
        "--window-file",
        help="capture_window.env written by the capture script (required live: the window)",
    )
    proof.add_argument("--window-start", help="ISO UTC capture window start (--dry-run only)")
    proof.add_argument("--window-end", help="ISO UTC capture window end (--dry-run only)")
    proof.add_argument("--host-os", help="override the detected host OS (dry run only)")
    proof.add_argument("--register", action="store_true", help="persist CaptureSummary into store")
    proof.add_argument(
        "--out-report", help="write proof report JSON + sibling MD (live, non-Darwin only)"
    )
    return parser


_COMMANDS = {
    "check": _remote_check,
    "audit": _remote_audit,
    "verify-log": _verify_log,
    "verify-switch": _verify_switch,
    "approve": _approve,
    "compare": _compare,
    "smoke": _smoke,
    "proof": _proof,
}


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    clock: Clock | None = None,
) -> int:
    io = _Io(
        env=os.environ if env is None else env,
        stdin=stdin or sys.stdin,
        stdout=stdout or sys.stdout,
        stderr=stderr or sys.stderr,
        clock=clock or WallClock(),
    )
    try:
        args = _parser().parse_args(argv)
    except SystemExit as exc:  # argparse: --help (0) or a usage error (2)
        return exc.code if isinstance(exc.code, int) else EXIT_UNAVAILABLE
    try:
        return _COMMANDS[args.command](args, io)
    except _Refused as exc:
        io.err(str(exc))
        return EXIT_FAIL
    except _Unavailable as exc:
        io.err(str(exc))
        return EXIT_UNAVAILABLE


if __name__ == "__main__":
    raise SystemExit(main())
