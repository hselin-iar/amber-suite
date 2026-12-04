"""`amber.deployment.serve` (A12 12c, user decision U1): the module Dockerfile.api runs exists and
refuses to start until 12d wires it."""

from __future__ import annotations

import importlib.util
import subprocess
import sys

import pytest

from amber.deployment import serve

API_MODULE = "amber.deployment.serve"
"""Pinned: Dockerfile.api's CMD is ["python", "-m", "amber.deployment.serve"]."""


def test_the_api_module_exists() -> None:
    assert importlib.util.find_spec(API_MODULE) is not None
    assert serve.__name__ == API_MODULE


def test_main_refuses_with_not_wired(capsys: pytest.CaptureFixture[str]) -> None:
    assert serve.main() != 0
    assert "not wired (12d)" in capsys.readouterr().err


def test_python_dash_m_exits_non_zero() -> None:
    done = subprocess.run(
        [sys.executable, "-m", API_MODULE], capture_output=True, text=True, check=False, timeout=60
    )
    assert done.returncode != 0
    assert "not wired (12d)" in done.stderr
