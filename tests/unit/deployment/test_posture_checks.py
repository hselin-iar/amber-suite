"""RT-01..RT-12 over fixture probe and host-facts files (DOC3-private_deployment §P.3.5, §P.11
`posture/`, T-6): pass, fail, and stale / missing / forged inputs. A stale, missing or forged
fact never passes."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from amber.deployment.models import PostureInputs, PostureResult
from amber.deployment.posture import (
    rt01_profile,
    rt02_route,
    rt03_dns,
    rt04_env,
    rt05_weights,
    rt06_snapshot,
    rt07_ports,
    rt08_gpu,
    rt09_console_offline,
    rt10_edge_drop,
    rt11_licence,
    rt12_litellm,
)
from amber.deployment.posture.runner import POSTURE_EVENT, run_runtime_checks
from tests.unit.deployment.posture_rig import (
    HOSTFACTS_MAX,
    PROBE_MAX,
    REQUIRED_ENV,
    ROUTE_DEFAULT,
    hostfact,
    inputs,
    loaded,
    probe,
    stack,
)

Check = Callable[[PostureInputs], PostureResult]


@pytest.fixture
def tmp(tmp_path: Path) -> Path:
    stack(tmp_path)
    return tmp_path


def _fails(r: PostureResult, detail: str) -> None:
    assert (r.result, r.detail) == ("fail", detail), r
    assert r.check_id in r.source_text


# --- RT-01 ------------------------------------------------------------------------------------


def test_rt01_passes_when_every_decision_ref_resolves(tmp: Path) -> None:
    r = rt01_profile.check(inputs(tmp, profile=loaded(approved=True)))
    assert r.result == "pass"
    assert r.observed["refs_with_issue"] == 0


def test_rt01_fails_on_unresolved_decision_refs(tmp: Path) -> None:
    r = rt01_profile.check(inputs(tmp))
    _fails(r, "decision_ref_unresolved")
    assert "profile:private:unresolved" in r.source_text


# --- RT-02 / RT-03 (probe flags) ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("check", "flag", "bad", "detail"),
    [
        (rt02_route.check, "default_route", True, "llm_route_or_egress_open"),
        (rt02_route.check, "egress_unreachable", False, "llm_route_or_egress_open"),
        (rt03_dns.check, "dns_blocked", False, "llm_dns_resolves"),
    ],
)
def test_probe_flag_checks_pass_then_fail(
    tmp: Path, check: Check, flag: str, bad: bool, detail: str
) -> None:
    assert check(inputs(tmp)).result == "pass"
    probe(tmp, "llm", **{flag: bad})
    _fails(check(inputs(tmp)), detail)


@pytest.mark.parametrize("check", [rt02_route.check, rt03_dns.check])
def test_probe_checks_stale_missing_forged_fail_closed(tmp: Path, check: Check) -> None:
    probe(tmp, "checker", age_s=PROBE_MAX + 1)
    r = check(inputs(tmp))
    _fails(r, "checker_probe_stale")
    assert r.fresh_until is not None
    assert r.fresh_until < inputs(tmp).now
    (tmp / "probes" / "checker.json").unlink()
    _fails(check(inputs(tmp)), "checker_probe_missing")
    probe(tmp, "checker", service="llm")  # forged: names another service
    _fails(check(inputs(tmp)), "checker_probe_invalid")
    probe(tmp, "checker", age_s=-30)  # dated in the future
    _fails(check(inputs(tmp)), "checker_probe_invalid")
    (tmp / "probes" / "checker.json").write_text("{not json")
    _fails(check(inputs(tmp)), "checker_probe_invalid")


def test_probe_checks_skip_outside_private(tmp: Path) -> None:
    for module in (
        rt02_route,
        rt03_dns,
        rt05_weights,
        rt06_snapshot,
        rt07_ports,
        rt08_gpu,
        rt10_edge_drop,
    ):
        r = module.check(inputs(tmp, profile=loaded("cloud")))
        assert (r.result, r.skipped_reason) == ("skipped", "not_private_profile")


def test_rt02_checks_api_route_table_in_process(tmp: Path) -> None:
    r = rt02_route.check(inputs(tmp, route_table=ROUTE_DEFAULT))
    _fails(r, "api_default_route")
    assert r.observed["api_default_route"] == "True"
    # Non-Linux (no /proc/net/route) or an unparseable table: unknown posture fails closed.
    _fails(rt02_route.check(inputs(tmp, route_table=None)), "api_route_table_unavailable")
    _fails(rt02_route.check(inputs(tmp, route_table="garbage")), "api_route_table_unavailable")


@pytest.mark.parametrize("mode", [None, "observe"])
def test_rt03_needs_the_strict_in_process_socket_hook(tmp: Path, mode: str | None) -> None:
    _fails(rt03_dns.check(inputs(tmp, socket_mode=mode)), "api_socket_hook_not_strict")


def test_api_route_table_reader(tmp_path: Path) -> None:
    from amber.deployment.posture.probes import api_default_route, api_route_table

    assert api_route_table(tmp_path / "absent") is None
    (tmp_path / "route").write_text(ROUTE_DEFAULT)
    assert api_default_route(api_route_table(tmp_path / "route")) is True


def test_stale_facts_mark_the_result_stale(tmp: Path) -> None:
    hostfact(tmp, "compose_ps", age_s=HOSTFACTS_MAX + 1)
    assert rt07_ports.check(inputs(tmp)).stale
    assert not rt07_ports.check(inputs(tmp, profile=loaded("cloud"))).stale


def test_rt07_null_publishers_means_no_port(tmp: Path) -> None:
    services = [
        {"Service": "ui", "Publishers": [{"URL": "127.0.0.1", "PublishedPort": 3000}]},
        {"Service": "llm", "Publishers": None},
    ]
    hostfact(tmp, "compose_ps", services=services)
    assert rt07_ports.check(inputs(tmp)).result == "pass"


# --- RT-04 ------------------------------------------------------------------------------------


def test_rt04_env(tmp: Path) -> None:
    assert rt04_env.check(inputs(tmp)).result == "pass"
    env = {k: v for k, v in REQUIRED_ENV.items() if k != "DO_NOT_TRACK"}
    r = rt04_env.check(inputs(tmp, environ=env))
    _fails(r, "api_env_missing")
    assert "DO_NOT_TRACK" in r.source_text
    _fails(
        rt04_env.check(inputs(tmp, environ={**REQUIRED_ENV, "HF_HUB_OFFLINE": "0"})),
        "api_env_missing",
    )
    probe(tmp, "checker", env_present={"HF_HUB_OFFLINE": False})
    _fails(rt04_env.check(inputs(tmp)), "checker_env_missing")
    probe(tmp, "checker", age_s=PROBE_MAX + 1)
    _fails(rt04_env.check(inputs(tmp)), "checker_probe_stale")
    probe(tmp, "checker", env_present="yes")  # forged shape
    _fails(rt04_env.check(inputs(tmp)), "checker_probe_invalid")


def test_rt04_cloud_reads_api_env_only(tmp: Path) -> None:
    for f in (tmp / "probes").iterdir():
        f.unlink()
    assert rt04_env.check(inputs(tmp, profile=loaded("cloud"))).result == "pass"
    _fails(rt04_env.check(inputs(tmp, profile=loaded("cloud"), environ={})), "api_env_missing")


# --- RT-05 ------------------------------------------------------------------------------------


def test_rt05_weights(tmp: Path) -> None:
    r = rt05_weights.check(inputs(tmp))
    assert r.result == "pass"
    assert r.observed["entries_checked"] == 5
    r = rt05_weights.check(inputs(tmp, verified=lambda alias: alias != "checker"))
    _fails(r, "weights_unverified")
    assert "unverified=checker" in r.source_text
    assert "llm_probe=" in r.source_text


def test_rt05_freshness_covers_the_checker_probe(tmp: Path) -> None:
    fresh = rt05_weights.check(inputs(tmp))
    assert not fresh.stale
    probe(tmp, "checker", age_s=100000)
    r = rt05_weights.check(inputs(tmp))
    assert r.stale
    assert r.fresh_until is not None
    assert fresh.fresh_until is not None
    assert r.fresh_until < fresh.fresh_until


# --- RT-06 ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "snapshot", "detail"),
    [
        ("ONLINE", "SNAP-1", "mode_not_offline_snapshot"),
        ("OFFLINE_SNAPSHOT", None, "snapshot_missing"),
        ("OFFLINE_SNAPSHOT", "SNAP-1", "snapshot_hash_unverifiable"),
    ],
)
def test_rt06_snapshot_never_passes_unverified(
    tmp: Path, mode: str, snapshot: str | None, detail: str
) -> None:
    _fails(rt06_snapshot.check(inputs(tmp, mode=mode, snapshot_id=snapshot)), detail)


# --- RT-07 ------------------------------------------------------------------------------------


def test_rt07_ports(tmp: Path) -> None:
    assert rt07_ports.check(inputs(tmp)).result == "pass"
    services = [
        {"Service": "ui", "Publishers": [{"URL": "0.0.0.0", "PublishedPort": 3000}]},
        {"Service": "api", "Publishers": [{"URL": "127.0.0.1", "PublishedPort": 8000}]},
    ]
    hostfact(tmp, "compose_ps", services=services)
    r = rt07_ports.check(inputs(tmp))
    _fails(r, "non_loopback_publish")
    assert r.observed["offending_ports"] == 2
    hostfact(tmp, "compose_ps", age_s=HOSTFACTS_MAX + 1)
    _fails(rt07_ports.check(inputs(tmp)), "compose_ps_stale")
    hostfact(tmp, "compose_ps", services="ui")
    _fails(rt07_ports.check(inputs(tmp)), "compose_ps_invalid")
    (tmp / "hostfacts" / "compose_ps.json").unlink()
    _fails(rt07_ports.check(inputs(tmp)), "compose_ps_missing")


# --- RT-08 ------------------------------------------------------------------------------------


def test_rt08_gpu(tmp: Path) -> None:
    r = rt08_gpu.check(inputs(tmp))
    assert r.result == "pass"
    assert (r.observed["gpu_name"], r.observed["vram_total_mb"]) == ("SYN-GPU-24G", 24576)
    probe(tmp, "llm", gpu=[])
    _fails(rt08_gpu.check(inputs(tmp)), "no_gpu_visible")
    probe(tmp, "llm", gpu=None)
    _fails(rt08_gpu.check(inputs(tmp)), "gpu_fact_missing")
    probe(tmp, "llm", gpu=[{"name": 7}])
    _fails(rt08_gpu.check(inputs(tmp)), "gpu_fact_missing")
    probe(tmp, "llm", age_s=PROBE_MAX + 1)
    _fails(rt08_gpu.check(inputs(tmp)), "llm_probe_stale")


# --- RT-09 ------------------------------------------------------------------------------------


def test_rt09_console_offline(tmp: Path) -> None:
    assert rt09_console_offline.check(inputs(tmp)).result == "pass"
    assert rt09_console_offline.check(inputs(tmp, profile=loaded("cloud"))).result == "pass"
    result = tmp / "reports" / "gates" / "console_offline.json"
    result.write_text(json.dumps({"passed": False}))
    _fails(rt09_console_offline.check(inputs(tmp)), "console_offline_failed")
    result.write_text(json.dumps({"passed": "yes"}))
    _fails(rt09_console_offline.check(inputs(tmp)), "console_offline_invalid")
    result.unlink()
    _fails(rt09_console_offline.check(inputs(tmp)), "console_offline_missing")


# --- RT-10 ------------------------------------------------------------------------------------


def test_rt10_edge_rule(tmp: Path) -> None:
    assert rt10_edge_drop.check(inputs(tmp)).result == "pass"
    hostfact(tmp, "edge_rule", rule_present=False)
    _fails(rt10_edge_drop.check(inputs(tmp)), "edge_rule_absent")
    hostfact(tmp, "edge_rule", rule_present="true")
    _fails(rt10_edge_drop.check(inputs(tmp)), "edge_rule_invalid")
    (tmp / "hostfacts" / "edge_rule.json").unlink()
    _fails(rt10_edge_drop.check(inputs(tmp)), "edge_rule_missing")


def test_hostfacts_stale_fails_closed(tmp: Path) -> None:
    """DOC3 §P.7 row 20: the refresher was killed; RT-10 fails, never passes."""
    hostfact(tmp, "edge_rule", age_s=HOSTFACTS_MAX + 1)
    r = rt10_edge_drop.check(inputs(tmp))
    _fails(r, "edge_rule_stale")
    assert r.fresh_until is not None
    hostfact(tmp, "edge_rule")
    hostfact(tmp, "runtime", age_s=HOSTFACTS_MAX + 1)
    _fails(rt10_edge_drop.check(inputs(tmp)), "runtime_stale")


@pytest.mark.parametrize(
    ("runtime", "reason"), [("docker_desktop_wsl2", "docker_desktop"), ("native", "native_runtime")]
)
def test_rt10_skips_with_reason_off_linux(tmp: Path, runtime: str, reason: str) -> None:
    hostfact(tmp, "runtime", runtime=runtime)
    (tmp / "hostfacts" / "edge_rule.json").unlink()
    r = rt10_edge_drop.check(inputs(tmp))
    assert (r.result, r.skipped_reason) == ("skipped", reason)


# --- RT-11 ------------------------------------------------------------------------------------


def test_rt11_licence(tmp: Path) -> None:
    _fails(rt11_licence.check(inputs(tmp)), "licence_undeclared")  # shipped private: licence TBD
    assert rt11_licence.check(inputs(tmp, profile=loaded("cloud"))).result in ("pass", "fail")
    p = loaded()
    entries = [e.model_copy(update={"licence": "apache-2.0"}) for e in p.file.model_registry]
    ok = replace(p, file=p.file.model_copy(update={"model_registry": entries}))
    assert rt11_licence.check(inputs(tmp, profile=ok)).result == "pass"
    banned = [entries[0].model_copy(update={"model_id": "Bespoke-MiniCheck-7B"}), *entries[1:]]
    bad = replace(p, file=p.file.model_copy(update={"model_registry": banned}))
    _fails(rt11_licence.check(inputs(tmp, profile=bad)), "licence_rejected")
    (tmp / "config" / "licences.yaml").unlink()
    _fails(rt11_licence.check(inputs(tmp, profile=ok)), "licences_file_unreadable")


# --- RT-12 ------------------------------------------------------------------------------------


def test_rt12_litellm(tmp: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert rt12_litellm.check(inputs(tmp)).result == "pass"  # not in this environment

    def only_litellm(name: str) -> bool:
        return name == "litellm"

    monkeypatch.setattr(rt12_litellm, "installed", only_litellm)
    _fails(rt12_litellm.check(inputs(tmp)), "litellm_installed")


# --- runner -----------------------------------------------------------------------------------


def test_runner_runs_all_twelve_in_order_and_emits_one_event_each(tmp: Path) -> None:
    events: list[tuple[str, dict[str, object]]] = []
    results = run_runtime_checks(inputs(tmp), emit=lambda k, p: events.append((k, dict(p))))
    ids = [f"RT-{n:02d}" for n in range(1, 13)]
    assert [r.check_id for r in results] == ids
    assert [e[1]["check_id"] for e in events] == ids
    assert {e[0] for e in events} == {POSTURE_EVENT}
    assert all(e[1]["profile_hash"] == loaded().hash for e in events)


def test_runner_cloud_runs_five_and_skips_the_rest(tmp: Path) -> None:
    results = run_runtime_checks(inputs(tmp, profile=loaded("cloud")))
    ran = [r.check_id for r in results if r.result != "skipped"]
    assert ran == ["RT-01", "RT-04", "RT-09", "RT-11", "RT-12"]
