"""Rig for `deployment.audit_run`: a real store, a real `DeploymentRuntime` whose `ChainWriter`
writes the JSONL mirror and the DB, test-local canaries and secret patterns, and the real
specialist shell and verifier. Synthetic data only."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import insert

from amber.core.contract.envelope import Envelope, Request
from amber.core.contract.events import RunEvent
from amber.core.contract.evidence import FetchReceipt
from amber.core.contract.ids import canonical_json, digest26
from amber.core.contract.registries import DataClass
from amber.core.contract.tasks.deployment import DecisionReason
from amber.core.store import EventContext, Store
from amber.core.store.repos import FetchReceiptRepo, ResultRepo, RunEventRepo, TraceBlobRepo
from amber.core.store.schema_deployment import capture_summary
from amber.core.store.scope import ScopeGuard
from amber.deployment import bind_runtime
from amber.deployment.audit import StoreAuditSources, bind_audit_sources
from amber.deployment.egress_types import Committed, EgressLogRow
from amber.deployment.specialist import DeploymentSpecialist
from tests.fakes import FakeEventSink
from tests.integration.deployment.test_check_profile import (
    SCOPE,
    NoModelCalls,
    _ctx,  # pyright: ignore[reportPrivateUsage]
)
from tests.unit.deployment.dp_helpers import NOW, write
from tests.unit.deployment.dp_runtime import Rig, build, config_root, opened_store

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "deployment"
TOOL = "deployment.audit_run"
AUDIT_RUN_ID = "RUN-SYN-DP-AUDIT_RUN-1"
CORR = "COR-SYN-DC1-RUN-7"
REQ = "REQ-SYN-DC1-RUN-7"
ROOT_RUN = "RUN-SYN-DC1-ROOT"
NODE = "N-vd"
NODE_RUN = "RUN-" + digest26([ROOT_RUN, NODE])
CANARY_SET = "SYN-CANARY-dc1"
CANARY = "zq-canary-other-bidder-7731"
SECRET = "SYNKEY-0123456789abcdef"
GUARD = ScopeGuard(scope_ids=frozenset({SCOPE}), price_view=True)
LOCAL = "llm:8080"


def _policy(root: Path) -> None:
    directory = root / "deployment"
    for old in (directory / "canaries").glob("*.yaml"):
        old.unlink()
    write(
        directory / "canaries" / f"{CANARY_SET}.yaml",
        {
            "canary_set_id": CANARY_SET,
            "basis": "synthetic",
            "canaries": [{"canary_id": "C-1", "scope_id": "SC-SYN-OTHER", "value": CANARY}],
        },
    )
    write(
        directory / "secret_patterns.yaml",
        {
            "version": "syn-1",
            "basis": "synthetic",
            "patterns": [{"pattern_id": "syn.key", "regex": "SYNKEY-[0-9a-f]{16}", "basis": "s"}],
        },
    )


@dataclass
class AuditRig:
    store: Store
    rig: Rig
    sources: StoreAuditSources

    @property
    def mirror(self) -> Path:
        return self.rig.rt.logs_dir / "egress.jsonl"

    def row(self, **over: Any) -> Committed:
        """Append one row of the audited run through the real writer."""
        values: dict[str, Any] = {
            "ts": self.rig.clock.now(),
            "caller": "vendor_discovery",
            "channel": "core.llm",
            "call_kind": "model",
            "destination": LOCAL,
            "destination_class": "local",
            "data_class": "internal",
            "decision": "allow",
            "rule_id": "ALLOW",
            "reason_code": DecisionReason.OK_LOCAL,
            "payload_hash": "sha256:" + "1" * 64,
            "payload_bytes": 10,
            "profile_hash": self.rig.rt.profile.hash,
            "run_id": NODE_RUN,
            "request_id": REQ,
            "correlation_id": CORR,
            **over,
        }
        return self.rig.rt.log.append(EgressLogRow(**values), durable="every_row")

    def external(self, **over: Any) -> Committed:
        return self.row(
            **{
                "channel": "core.fetch",
                "call_kind": "fetch",
                "destination": "registry.example.invalid:443",
                "destination_class": "external",
                "data_class": "public",
                "reason_code": DecisionReason.OK_ALLOWLISTED,
                **over,
            }
        )

    def blocked(self, **over: Any) -> Committed:
        return self.external(
            **{
                "decision": "block",
                "rule_id": "PD-2",
                "reason_code": DecisionReason.NOT_ON_ALLOWLIST,
                **over,
            }
        )

    async def event(
        self,
        kind: str,
        payload: Mapping[str, Any],
        *,
        scope_id: str = SCOPE,
        correlation_id: str = CORR,
        request_id: str = REQ,
        run_id: str = ROOT_RUN,
    ) -> RunEvent:
        ctx = EventContext(
            run_id=run_id,
            request_id=request_id,
            correlation_id=correlation_id,
            scope_id=scope_id,
            clock=self.rig.clock,
            span_id="SP-1",
            node_id=NODE,
        )
        guard = ScopeGuard(scope_ids=frozenset({scope_id}), price_view=True)
        return await RunEventRepo(self.store).append(guard, ctx.event(kind, payload))

    async def progress(self, **extra: Any) -> RunEvent:
        """An event that is not a model call (it also extends the run window)."""
        payload = {"call_id": "c", "done": 1, "total": 1, "unit": "item", **extra}
        return await self.event("tool.progress", payload)

    async def llm_call(self, **over: Any) -> RunEvent:
        payload = {
            "call_id": "c",
            "role": "small",
            "provider": "llamacpp",
            "location": "LOCAL",
            "error_type": None,
            "model_id": "m",
            "tokens_in": 1,
            "tokens_out": 1,
            "latency_ms": 1,
            "cost_estimate": None,
            "prompt_ref": "-",
            "completion_ref": None,
            "finish_reason": "stop",
            "prompt_version": "p1",
            "response_model": None,
            **over,
        }
        return await self.event("llm.call", payload)

    async def paired(self, n: int = 1) -> None:
        """`n` model calls, each with its row and its event."""
        for _ in range(n):
            self.row()
            await self.llm_call()
            self.rig.clock.advance(1)

    async def blob(self, content: bytes, data_class: DataClass = DataClass.INTERNAL) -> str:
        repo = TraceBlobRepo(self.store, self.rig.clock)
        return (await repo.put(GUARD, content, scope_id=SCOPE, data_class=data_class)).ref

    async def envelope(self, envelope: Envelope, *, scope_id: str = SCOPE) -> None:
        guard = ScopeGuard(scope_ids=frozenset({scope_id}), price_view=True)
        await ResultRepo(self.store).save(guard, scope_id, envelope)

    async def receipt(self, url: str, fetched_at: datetime) -> None:
        await FetchReceiptRepo(self.store).add(
            FetchReceipt(
                receipt_id="FR-SYN-1",
                url=url,
                final_url=url,
                http_status=200,
                fetched_at=fetched_at,
                content_hash="sha256:" + "2" * 64,
                warc_record_id=None,
                provider="http",
                terms_decision="allowed",
                liveness_checked_at=None,
            )
        )

    def eval_run(self, eval_run_id: str, correlation_ids: Sequence[str]) -> Path:
        """`reports/eval/<eval_run_id>/{manifest.json,cases.jsonl}` with one case per correlation
        id; returns the eval report root."""
        root = self.rig.rt.logs_dir.parent / "reports" / "eval"
        directory = root / eval_run_id
        directory.mkdir(parents=True, exist_ok=True)
        manifest = json.loads((FIXTURES / "eval_run.manifest.json").read_text())
        manifest.update(eval_run_id=eval_run_id, n_cases=len(correlation_ids))
        (directory / "manifest.json").write_text(json.dumps(manifest))
        case = json.loads((FIXTURES / "eval_run.case.json").read_text())
        lines = [
            json.dumps(
                {
                    **case,
                    "eval_run_id": eval_run_id,
                    "case_id": f"SYN-CASE-{n}",
                    "run_id": f"RUN-SYN-EVAL-{n}",
                    "correlation_id": corr,
                }
            )
            for n, corr in enumerate(correlation_ids, start=1)
        ]
        (directory / "cases.jsonl").write_text("\n".join(lines) + "\n")
        return root

    async def capture(self, **over: Any) -> None:
        values: dict[str, Any] = {
            "capture_id": "SYN-CAP-1",
            "host_os": "linux",
            "tool": "tcpdump",
            "window_start": NOW - timedelta(hours=1),
            "window_end": NOW + timedelta(hours=1),
            "interfaces": ["eth0"],
            "filter": "ip",
            "compose_cidrs": ["172.30.20.0/24"],
            "non_local_packets": 0,
            "host_background_packets": 3,
            "edge_drop_counter": None,
            "file_sha256": "sha256:" + "c" * 64,
            **over,
        }
        await self.store.write(lambda c: c.execute(insert(capture_summary).values(**values)))

    def edit_mirror(self, seq: int, **changes: Any) -> None:
        lines = self.mirror.read_text().splitlines()
        record = {**json.loads(lines[seq - 1]), **changes}
        lines[seq - 1] = canonical_json(record)
        self.mirror.write_text("\n".join(lines) + "\n")

    async def run(
        self,
        task: dict[str, Any] | None = None,
        *,
        sink: FakeEventSink | None = None,
        run_id: str = AUDIT_RUN_ID,
    ) -> Envelope:
        raw = json.loads((FIXTURES / "audit_run.request.json").read_text())
        raw["task"] = {"run_ref": {"correlation_id": CORR}} if task is None else task
        req = Request.model_validate(raw)
        llm = NoModelCalls()
        ctx = _ctx(self.rig, req, tool=TOOL, llm=llm, sink=sink or FakeEventSink(), run_id=run_id)
        env = await DeploymentSpecialist().run(TOOL, ctx.request, ctx)
        assert llm.calls == []
        return env


@asynccontextmanager
async def audit_rig(tmp_path: Path, *, kind: str = "private") -> AsyncGenerator[AuditRig]:
    root = config_root(tmp_path)
    _policy(root)
    async with opened_store(tmp_path) as store:
        rig = build(tmp_path, store, kind=kind, root=root)
        sources = StoreAuditSources.for_runtime(rig.rt, store)
        bind_runtime(rig.rt)
        bind_audit_sources(sources)
        try:
            audited = AuditRig(store, rig, sources)
            # A run is auditable only through an event or result in the caller's scopes.
            await audited.progress()
            yield audited
        finally:
            bind_audit_sources(None)
            bind_runtime(None)
            await rig.rt.close()
