"""Smoke runner, server control, report writer, protocol lock and store repos (DOC3 §P.3.13)."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from amber.core.contract.registries import DataClass, RoleAlias
from amber.core.contract.tasks.deployment import HardwareProfile
from amber.core.llm import ChatResult, SchemaInvalid, ToolCallResult
from amber.core.store import open_store, sqlite_url
from amber.core.store.repos.deployment import HardwareProfileRepo, SmokeTestResultRepo
from amber.deployment.local.serving import LlmProps
from amber.deployment.smoke.protocol import (
    CANDIDATES_PATH,
    PROTOCOL_PATH,
    ProtocolLockError,
    SmokeCandidateEntry,
    SmokeCase,
    freeze,
    load_candidates,
    load_protocol,
    load_smoke_cases,
    verify_protocol_lock,
)
from amber.deployment.smoke.report import render_markdown, write_report
from amber.deployment.smoke.runner import run_smoke, select_candidates_for_vram
from amber.deployment.smoke.server import (
    StartedServer,
    VramMonitor,
    compose_override_yaml,
    parse_nvidia_smi_csv,
    parse_prometheus_tokens_per_s,
    probe_hardware_profile,
    timings_tokens_per_s,
)

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
REV = "0123456789abcdef0123456789abcdef01234567"
SHA = "sha256:" + "ab" * 32


def _pinned_entry(
    cid: str,
    *,
    is_stretch: bool = False,
    vram_tiers: list[int] | None = None,
) -> SmokeCandidateEntry:
    return SmokeCandidateEntry(
        id=cid,
        family="syn-family",
        repo="synthetic-org/syn-model-GGUF",
        file=f"{cid}.gguf",
        quant="Q4_K_M",
        size_gb=5.5,
        vram_tiers=vram_tiers or [8, 12],
        revision=REV,
        licence="Apache-2.0",
        sha256=SHA,
        is_stretch=is_stretch,
        basis="synthetic test entry",
    )


def test_parsers_and_vram_monitor() -> None:
    assert parse_nvidia_smi_csv("4096, 12288\n6144, 12288\n") == [
        (4096, 12288),
        (6144, 12288),
    ]
    assert parse_nvidia_smi_csv("bad\n") == []
    assert parse_prometheus_tokens_per_s("llamacpp:predicted_tokens_seconds 42.5\n") == 42.5
    assert parse_prometheus_tokens_per_s("# empty\n") is None
    assert timings_tokens_per_s({"predicted_per_second": 38.2}) == 38.2
    assert timings_tokens_per_s({"predicted_n": 100, "predicted_ms": 2000}) == 50.0

    samples = iter([(2048, 12288), (7400, 12288), (6900, 12288)])
    mon = VramMonitor(sample_fn=lambda: [next(samples, (6000, 12288))], interval_s=0.01)
    mon.sample_once()
    mon.sample_once()
    mon.sample_once()
    assert mon.peak_mb == 7400


def test_compose_override_and_hardware_probe() -> None:
    cand = _pinned_entry("C1-12gb")
    text = compose_override_yaml(
        cand,
        16384,
        amber_home="/var/amber",
        server_image_digest="ghcr.io/amber/llm@sha256:" + "0" * 64,
    )
    assert "-hf" not in text
    assert "-ctk" in text
    assert "q8_0" in text
    assert "--offline" in text
    assert "/var/amber/weights:/models:ro" in text

    stretch = _pinned_entry("stretch", is_stretch=True)
    assert "--cpu-moe" in compose_override_yaml(stretch, 16384, amber_home="/var/amber")

    placeholder = load_candidates(CANDIDATES_PATH).by_id("C1-12gb")
    with pytest.raises(ValueError, match="placeholder"):
        compose_override_yaml(placeholder, 16384, amber_home="/var/amber")

    def fake_cmd(
        argv: Sequence[str], _env: Mapping[str, str] | None
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            argv, 0, stdout="SYN-GPU-12GB, 12288, 560.35\n", stderr=""
        )

    hw = probe_hardware_profile(run_cmd=fake_cmd)
    assert hw.gpu_name == "SYN-GPU-12GB"
    assert hw.vram_total_mb == 12288
    assert hw.driver_version == "560.35"


def test_protocol_lock_refuses_placeholders_and_detects_tamper(tmp_path: Path) -> None:
    lock = tmp_path / "protocol.lock"
    with pytest.raises(ProtocolLockError, match="placeholder"):
        freeze(PROTOCOL_PATH, lock, candidates_path=CANDIDATES_PATH)
    with pytest.raises(ProtocolLockError, match="missing"):
        verify_protocol_lock(PROTOCOL_PATH, lock)

    # Copy protocol + cases into tmp_path with non-placeholder digest & pinned candidates
    smoke_dir = tmp_path / "smoke"
    shutil.copytree(PROTOCOL_PATH.parent, smoke_dir)
    proto_file = smoke_dir / "protocol.yaml"
    raw_proto = yaml.safe_load(proto_file.read_text(encoding="utf-8"))
    raw_proto["basis"] = "frozen for test"
    raw_proto["server_image_digest"] = "ghcr.io/amber/llm@sha256:" + "1" * 64
    proto_file.write_text(yaml.safe_dump(raw_proto), encoding="utf-8")

    cands_file = tmp_path / "cands.yaml"
    cands_file.write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "basis": "frozen for test",
                "candidates": [_pinned_entry("C1-12gb").model_dump()],
            }
        ),
        encoding="utf-8",
    )

    digest = freeze(proto_file, lock, candidates_path=cands_file)
    assert verify_protocol_lock(proto_file, lock) == digest

    # Tamper a case file -> verify case load fails closed
    c1 = smoke_dir / "cases" / "SMK-01.json"
    c1.write_text(c1.read_text(encoding="utf-8") + " ", encoding="utf-8")
    with pytest.raises(ProtocolLockError, match="hash mismatch"):
        load_smoke_cases(proto_file)


def test_select_candidates_for_vram_tiers() -> None:
    all_cands = load_candidates(CANDIDATES_PATH).candidates
    c_8gb, st_8 = select_candidates_for_vram(all_cands, 8192)
    assert [c.id for c in c_8gb] == ["C1-8gb", "C3a-8gb", "C2-12gb"]
    assert st_8 is not None
    assert st_8.id == "stretch"

    c_12gb, st_12 = select_candidates_for_vram(all_cands, 12288)
    assert [c.id for c in c_12gb] == ["C1-12gb", "C2-12gb", "C3b-12gb"]
    assert st_12 is not None
    assert st_12.id == "stretch"

    c_6gb_fallback, st_6 = select_candidates_for_vram(all_cands, 6141)
    assert [c.id for c in c_6gb_fallback] == ["C1-8gb", "C3a-8gb", "C2-12gb"]
    assert st_6 is not None

    six_gb_entry = all_cands[0].model_copy(update={"id": "C0-6gb", "vram_tiers": [6]})
    c_6gb_pref, _ = select_candidates_for_vram([six_gb_entry, *all_cands], 6141)
    assert [c.id for c in c_6gb_pref] == ["C0-6gb", "C1-8gb", "C3a-8gb"]


class _FakeServer:
    def __init__(
        self, *, chat_formats: dict[str, str] | None = None, fail_32k: set[str] | None = None
    ) -> None:
        self._chat_formats = chat_formats or {}
        self._fail_32k = fail_32k or set()
        self.stops = 0

    async def start(self, candidate: SmokeCandidateEntry, ctx_tokens: int) -> StartedServer:
        peak = 12_000 if (ctx_tokens >= 32768 and candidate.id in self._fail_32k) else 7_200
        fmt = self._chat_formats.get(candidate.id, "llama3")
        return StartedServer(
            candidate_id=candidate.id,
            ctx_tokens=ctx_tokens,
            base_url="http://llm:8080/v1",
            props=LlmProps(
                ctx_tokens=ctx_tokens, chat_format=fmt, chat_template=None, build_info="b1"
            ),
            json_action_only=(fmt == "Generic"),
            vram_peak_mb=peak,
            server_digest="sha256:" + "9" * 64,
        )

    async def stop(self) -> None:
        self.stops += 1

    async def read_metrics_tokens_per_s(self) -> float | None:
        return 48.0


class _FakeGateway:
    def __init__(
        self,
        cases_by_id: Mapping[str, SmokeCase],
        *,
        hallucinate: bool = False,
        schema_fail: bool = False,
        one_step_faster: bool = False,
    ) -> None:
        self._cases = cases_by_id
        self._hallucinate = hallucinate
        self._schema_fail = schema_fail
        self._one_step_faster = one_step_faster

    async def chat(
        self,
        role: RoleAlias | str,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None = None,
        response_schema: Any = None,
        *,
        ctx: Any,
        purpose: str = "llm.chat",
        prompt_version: str = "unversioned",
        two_step: bool | None = None,
        max_output_tokens: int | None = None,
        temperature: float | None = None,
        data_class: DataClass = DataClass.INTERNAL,
        field_paths: Sequence[str] = (),
    ) -> ChatResult:
        _ = (
            two_step,
            max_output_tokens,
            temperature,
            data_class,
            field_paths,
            ctx,
            purpose,
            prompt_version,
        )
        if tools is not None:
            return ChatResult(
                role=RoleAlias(role),
                provider="llamacpp",
                model_id="syn",
                location="LOCAL",
                text=None,
                parsed=None,
                tool_calls=[
                    ToolCallResult(
                        id="tc-1",
                        name="read_spec_section",
                        arguments_json='{"page": 1}',
                        arguments={"page": 1},
                    )
                ],
                finish_reason="tool_calls",
                tokens_in=50,
                tokens_out=15,
                latency_ms=100,
                cost_estimate=None,
                call_ids=["c1"],
                two_step=False,
                repairs=0,
            )

        user_msg = str(messages[-1]["content"])
        if response_schema is None:
            # Step 1 free-text notes carrying the case id & facts from the prompt
            return ChatResult(
                role=RoleAlias(role),
                provider="llamacpp",
                model_id="syn",
                location="LOCAL",
                text=user_msg,
                parsed=None,
                tool_calls=[],
                finish_reason="stop",
                tokens_in=400,
                tokens_out=120,
                latency_ms=400,
                cost_estimate=None,
                call_ids=["s1"],
                two_step=False,
                repairs=0,
            )

        if self._schema_fail:
            raise SchemaInvalid("bad json", role=role)

        case_id = next(cid for cid in self._cases if cid in user_msg)
        case = self._cases[case_id]
        items: list[dict[str, Any]] = []
        for spec in case.fields:
            exp = spec.expected
            if exp.found:
                quote = "NOT_IN_DOCUMENT_FABRICATED" if self._hallucinate else exp.quote
                items.append(
                    {
                        "field": spec.field,
                        "value_text": exp.value_text or "",
                        "unit": exp.unit,
                        "page": exp.page or 1,
                        "quote": quote or "",
                        "found": True,
                    }
                )
            elif self._hallucinate:
                items.append(
                    {
                        "field": spec.field,
                        "value_text": "99 g/(kW*h)",
                        "unit": "g/(kW*h)",
                        "page": 1,
                        "quote": "Invented emission limit.",
                        "found": True,
                    }
                )
            else:
                items.append(
                    {
                        "field": spec.field,
                        "value_text": "",
                        "unit": None,
                        "page": 0,
                        "quote": "",
                        "found": False,
                    }
                )

        # In two-step, user_msg contains SOURCE_TEXT with case_id inside step-1 notes.
        is_one_step = "<<DOC_PAGE" in user_msg
        lat = 150 if (is_one_step and self._one_step_faster) else 350
        return ChatResult(
            role=RoleAlias(role),
            provider="llamacpp",
            model_id="syn",
            location="LOCAL",
            text=json.dumps({"items": items}),
            parsed={"items": items},
            tool_calls=[],
            finish_reason="stop",
            tokens_in=450,
            tokens_out=110,
            latency_ms=lat,
            cost_estimate=None,
            call_ids=["s2"],
            two_step=False,
            repairs=0,
        )


@pytest.mark.asyncio
async def test_run_smoke_end_to_end_real_verifier_and_store_repos(tmp_path: Path) -> None:
    proto, _ = load_protocol(PROTOCOL_PATH)
    cases = load_smoke_cases(PROTOCOL_PATH, proto)
    cases_by_id = {c.case_id: c for c in cases}

    cands = [
        _pinned_entry("C1-12gb", vram_tiers=[12]),
        _pinned_entry("C2-12gb", vram_tiers=[12]),
        _pinned_entry("C3b-12gb", vram_tiers=[12]),
        _pinned_entry("stretch", is_stretch=True, vram_tiers=[12]),
    ]
    hw = HardwareProfile(
        hw_id="hw-syn-12",
        os="Linux",
        gpu_name="SYN-12GB",
        vram_total_mb=12288,
        cpu="SYN-CPU",
        ram_gb=32,
        runtime="docker_linux_nvidia_ctk",
    )

    def gw_for(cand: SmokeCandidateEntry, _started: StartedServer) -> _FakeGateway:
        if cand.id == "C1-12gb":
            return _FakeGateway(cases_by_id, hallucinate=True)  # blocked by dangerous errors
        if cand.id == "C2-12gb":
            return _FakeGateway(cases_by_id, schema_fail=True)  # blocked by json_valid_after_repair
        return _FakeGateway(cases_by_id, one_step_faster=True)  # C3b passes & picks one_step

    server = _FakeServer(chat_formats={"C2-12gb": "Generic"}, fail_32k={"C1-12gb"})
    outcome = await run_smoke(
        cands,
        server=server,
        gateway_for=gw_for,
        require_lock=False,
        hardware=hw,
        now=NOW,
    )
    # 3 primary candidates x 2 variants x 3 repeats x 10 cases = 180 rows
    assert len(outcome.results) == 180
    assert outcome.decision.outcome == "selected"
    assert outcome.decision.selected_candidate_id == "C3b-12gb"
    assert outcome.decision.selected_variant == "one_step"
    assert outcome.decision.used_stretch is False

    # Write report & check markdown/json
    json_path, md_path = write_report(outcome.report, tmp_path / "reports")
    assert json_path.exists()
    assert md_path.exists()
    md = render_markdown(outcome.report)
    assert "C3b-12gb" in md
    assert outcome.report.report_sha256 in md

    # Persist into real SQLite repositories
    store = await open_store(sqlite_url(tmp_path / "amber.db"))
    try:
        hw_repo = HardwareProfileRepo(store)
        await hw_repo.put(hw)
        assert hw_repo.get(hw.hw_id) == hw

        res_repo = SmokeTestResultRepo(store)
        await res_repo.put_many([r.model_dump(mode="json") for r in outcome.results])
        stored = res_repo.by_protocol(outcome.report.protocol_hash, candidate_id="C3b-12gb")
        assert len(stored) == 60
    finally:
        await store.stop()
        store.close()
