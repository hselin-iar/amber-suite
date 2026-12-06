"""deploy/private.yml and the macOS dev override (DOC3-private_deployment §P.3.10, RT-07; 12c).

Static checks read the YAML with PyYAML; `docker compose config` runs when the Docker CLI is
present (it needs no daemon) against a synthetic env file."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

from tests.unit.deployment.dp_helpers import REPO_ROOT

DEPLOY = REPO_ROOT / "deploy"
PRIVATE = DEPLOY / "private.yml"
MACOS = DEPLOY / "private.macos.yml"
ENV_EXAMPLE = DEPLOY / ".env.example"
SERVICES = {"llm", "checker", "api", "ui"}

TEST_ENV = """\
AMBER_HOME=/srv/amber
AMBER_EDGE_SUBNET=172.30.10.0/24
AMBER_CORE_SUBNET=172.30.20.0/24
MODEL_FILE=model.gguf
MODEL_SHA256=9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08
CTX_TOKENS=8192
AMBER_API_KEY=synthetic-key
AMBER_API_KEYS='{"00": {"caller": "console", "roles": ["viewer"], "price_view": false}}'
"""


class _ComposeLoader(yaml.SafeLoader):
    """SafeLoader that keeps compose's `!reset` / `!override` tags as tagged values."""


def _tagged(loader: yaml.SafeLoader, suffix: str, node: yaml.Node) -> dict[str, Any]:
    if isinstance(node, yaml.ScalarNode):
        value: Any = loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node)
    else:
        value = loader.construct_mapping(cast(yaml.MappingNode, node))
    return {"__tag__": "!" + suffix, "value": value}


_ComposeLoader.add_multi_constructor("!", _tagged)  # pyright: ignore[reportUnknownMemberType]


def _load(path: Path) -> dict[str, Any]:
    return cast(dict[str, Any], yaml.load(path.read_text(encoding="utf-8"), Loader=_ComposeLoader))


def _services(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return cast(dict[str, dict[str, Any]], doc["services"])


def _networks_of(service: dict[str, Any]) -> set[str]:
    nets = service.get("networks", [])
    return set(cast(list[str], nets) if isinstance(nets, list) else cast(dict[str, Any], nets))


@pytest.fixture(scope="module")
def private() -> dict[str, Any]:
    return _load(PRIVATE)


@pytest.fixture(scope="module")
def macos() -> dict[str, Any]:
    return _load(MACOS)


def test_services_are_llm_checker_api_ui_with_no_parser(private: dict[str, Any]) -> None:
    assert set(_services(private)) == SERVICES  # U3: ingest folded into api, no parser service
    assert "parser" not in PRIVATE.read_text(encoding="utf-8").split("services:", 1)[1]


def test_core_network_is_internal_and_only_ui_is_on_edge(private: dict[str, Any]) -> None:
    nets = private["networks"]
    assert nets["core"]["internal"] is True
    assert nets["edge"].get("internal") is not True
    opts = nets["edge"]["driver_opts"]
    assert opts["com.docker.network.bridge.enable_ip_masquerade"] == "false"
    for name, service in _services(private).items():
        assert "core" in _networks_of(service), name
        assert ("edge" in _networks_of(service)) == (name == "ui"), name


def test_only_ui_publishes_and_only_on_loopback_3000(private: dict[str, Any]) -> None:
    published = {name: s.get("ports") for name, s in _services(private).items() if s.get("ports")}
    assert published == {"ui": ["127.0.0.1:3000:3000"]}
    for service in _services(private).values():
        assert "expose" not in service
        assert service.get("network_mode") is None


def test_every_service_is_hardened(private: dict[str, Any]) -> None:
    for name, service in _services(private).items():
        assert service["cap_drop"] == ["ALL"], name
        assert "no-new-privileges:true" in service["security_opt"], name
        assert service["restart"] == "no", name
        assert service["init"] is True, name  # python/node/bash as PID 1 would ignore SIGTERM
        assert not service.get("privileged"), name
        assert "cap_add" not in service, name
    for name in ("llm", "checker", "api"):
        assert _services(private)[name]["read_only"] is True, name
        assert _services(private)[name]["tmpfs"] == ["/tmp"], name


def test_api_waits_for_a_healthy_llm(private: dict[str, Any]) -> None:
    depends = _services(private)["api"]["depends_on"]
    assert depends["llm"] == {"condition": "service_healthy"}
    assert depends["checker"] == {"condition": "service_started"}
    assert _services(private)["ui"]["depends_on"]["api"] == {"condition": "service_started"}


def test_llm_healthcheck_runs_under_bash(private: dict[str, Any]) -> None:
    # CMD-SHELL is /bin/sh -c (dash on Ubuntu), which has no /dev/tcp.
    test = _services(private)["llm"]["healthcheck"]["test"]
    assert test[:3] == ["CMD", "bash", "-c"]
    assert "/dev/tcp/127.0.0.1/8080" in test[3]
    assert "GET /health" in test[3]


def test_weights_and_probe_mounts(private: dict[str, Any]) -> None:
    svc = _services(private)
    assert (
        "${AMBER_HOME:?set AMBER_HOME in deploy/.env}/weights:/models:ro" in svc["llm"]["volumes"]
    )
    assert "${AMBER_HOME}/probes:/run/probes" in svc["llm"]["volumes"]
    assert "${AMBER_HOME}/probes:/run/probes" in svc["checker"]["volumes"]
    assert "${AMBER_HOME}/probes:/run/probes:ro" in svc["api"]["volumes"]
    assert "../config:/etc/amber:ro" in svc["api"]["volumes"]
    assert "volumes" not in svc["ui"]


def test_only_api_mounts_the_switch_request_directory(private: dict[str, Any]) -> None:
    mount = "${AMBER_HOME:?set AMBER_HOME in deploy/.env}/requests:/var/amber/requests"
    mounted = [n for n, s in _services(private).items() if mount in s.get("volumes", [])]
    assert mounted == ["api"]


def test_no_hf_download_or_dev_mode_anywhere_in_the_reference_stack() -> None:
    text = PRIVATE.read_text(encoding="utf-8")
    assert not re.search(r"(^|\s|\")-hf\b|--hf-", text)
    assert "AMBER_DEV_MODE" not in text
    assert "host.docker.internal" not in text


def test_offline_env_on_checker_and_api(private: dict[str, Any]) -> None:
    for name in ("checker", "api"):
        env = _services(private)[name]["environment"]
        assert env["HF_HUB_OFFLINE"] == "1", name
        assert env["TRANSFORMERS_OFFLINE"] == "1", name


def test_ui_proxies_to_api_by_service_name(private: dict[str, Any]) -> None:
    env = _services(private)["ui"]["environment"]
    assert env["AMBER_API_URL"] == "http://api:8000"
    assert env["AMBER_API_EXTRA_HOSTS"] == "api"
    assert env["NEXT_TELEMETRY_DISABLED"] == "1"
    assert env["AMBER_API_KEY"].startswith("${AMBER_API_KEY:?")
    assert _services(private)["api"]["environment"]["AMBER_API_KEYS"].startswith(
        "${AMBER_API_KEYS:?"
    )


def test_every_compose_variable_is_in_env_example() -> None:
    names: set[str] = set()
    for path in (PRIVATE, MACOS):
        names |= set(re.findall(r"\$\{([A-Z_][A-Z0-9_]*)", path.read_text(encoding="utf-8")))
    assert names, "no ${VAR} found"
    example = ENV_EXAMPLE.read_text(encoding="utf-8")
    defined = set(re.findall(r"^([A-Z_][A-Z0-9_]*)=", example, flags=re.MULTILINE))
    assert names <= defined, names - defined
    for name in (
        "AMBER_HOME",
        "AMBER_EDGE_SUBNET",
        "AMBER_CORE_SUBNET",
        "MODEL_FILE",
        "MODEL_SHA256",
        "CTX_TOKENS",
        "AMBER_API_KEYS",
        "AMBER_API_KEY",
    ):
        assert name in defined, name
    assert "AMBER_API_EXTRA_HOSTS" in example


def test_env_example_holds_placeholders_only() -> None:
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            name, _, value = line.partition("=")
            assert "<" in value, f"{name} is not a placeholder"
            assert ">" in value, f"{name} is not a placeholder"


def test_macos_override_replaces_llm_with_a_dev_relay(macos: dict[str, Any]) -> None:
    llm = _services(macos)["llm"]
    assert llm["build"]["__tag__"] == "!reset"
    assert llm["deploy"]["__tag__"] == "!reset"  # no nvidia reservation
    assert llm["volumes"]["__tag__"] == "!reset"  # no weights mount
    assert llm["platform"] == "linux/arm64"
    assert re.search(r"@sha256:[0-9a-f]{64}$", llm["image"])
    assert set(llm["networks"]) == {"core", "llm_host"}
    relay = llm["entrypoint"][2]
    assert "DEV MODE: NOT A PROOF" in relay
    assert '("host.docker.internal", 8080)' in relay
    assert '"0.0.0.0", 8080' in relay
    assert "/health" in llm["healthcheck"]["test"][-1]
    assert "DEV MODE" in MACOS.read_text(encoding="utf-8").splitlines()[0]
    for name in ("checker", "api", "ui"):
        assert _services(macos)[name] == {"platform": "linux/arm64"}, name
    assert macos["networks"]["llm_host"].get("internal") is not True


# --- docker compose config (offline; no daemon needed) ----------------------------------------


def _compose_config(tmp_path: Path, *files: Path) -> dict[str, Any]:
    docker = shutil.which("docker")
    if docker is None:
        pytest.skip("docker CLI not installed")
    env = tmp_path / "test.env"
    env.write_text(TEST_ENV, encoding="utf-8")
    args = [docker, "compose"]
    for f in files:
        args += ["-f", str(f)]
    args += ["--env-file", str(env), "config", "--format", "json"]
    proc = subprocess.run(args, capture_output=True, text=True, check=False, timeout=60)
    if proc.returncode != 0 and "is not a docker command" in proc.stderr:
        pytest.skip("docker compose plugin not installed")
    assert proc.returncode == 0, proc.stderr
    return cast(dict[str, Any], json.loads(proc.stdout))


def test_compose_config_reference_stack(tmp_path: Path) -> None:
    cfg = _compose_config(tmp_path, PRIVATE)
    services = cfg["services"]
    assert set(services) == SERVICES
    assert cfg["networks"]["core"]["internal"] is True
    assert cfg["networks"]["core"]["ipam"]["config"] == [{"subnet": "172.30.20.0/24"}]
    ports = {n: s["ports"] for n, s in services.items() if s.get("ports")}
    assert list(ports) == ["ui"]
    assert [(p["host_ip"], p["published"], p["target"]) for p in ports["ui"]] == [
        ("127.0.0.1", "3000", 3000)
    ]
    assert all(s["init"] is True for s in services.values())
    llm = services["llm"]
    assert llm["environment"]["MODEL_FILE"] == "model.gguf"
    assert llm["deploy"]["resources"]["reservations"]["devices"][0]["driver"] == "nvidia"
    assert any(v["target"] == "/models" and v["read_only"] for v in llm["volumes"])
    api_probe = [v for v in services["api"]["volumes"] if v["target"] == "/run/probes"]
    assert api_probe
    assert api_probe[0]["read_only"] is True


def test_compose_config_macos_dev_variant(tmp_path: Path) -> None:
    cfg = _compose_config(tmp_path, PRIVATE, MACOS)
    services = cfg["services"]
    assert set(services) == SERVICES
    llm = services["llm"]
    for gone in ("build", "deploy", "volumes"):
        assert gone not in llm, gone
    assert not llm.get("environment")
    assert set(llm["networks"]) == {"core", "llm_host"}
    assert llm["init"] is True
    assert cfg["networks"].get("llm_host", {}).get("internal") is not True
    for name, service in services.items():
        if name != "llm":
            assert "llm_host" not in service["networks"], name
            assert service["platform"] == "linux/arm64", name
    assert [n for n, s in services.items() if s.get("ports")] == ["ui"]
    assert services["api"]["environment"]["AMBER_API_KEYS"].startswith('{"00"')


def test_compose_refuses_a_missing_variable(tmp_path: Path) -> None:
    docker = shutil.which("docker")
    if docker is None:
        pytest.skip("docker CLI not installed")
    env = tmp_path / "partial.env"
    env.write_text(TEST_ENV.replace("MODEL_SHA256=", "UNUSED="), encoding="utf-8")
    proc = subprocess.run(
        [docker, "compose", "-f", str(PRIVATE), "--env-file", str(env), "config", "-q"],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert proc.returncode != 0
    assert "MODEL_SHA256" in proc.stderr
