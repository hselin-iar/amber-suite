"""Single long-lived JVM starter for MPXJ (DOC3 §P.8, §P.12). Only module importing jpype."""
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false, reportUnknownArgumentType=false

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import jpype
import mpxj  # pyright: ignore[reportUnusedImport]  # noqa: F401

__all__ = ["ensure_jvm", "jvm_available", "jvm_start_seconds"]

_state: dict[str, float | None] = {"jvm_start_seconds": None}


def _discover_jvm_path() -> str | None:
    try:
        return jpype.getDefaultJVMPath()
    except jpype.JVMNotFoundException:
        pass
    java_home = os.environ.get("JAVA_HOME")
    if not java_home:
        proc = subprocess.run(
            ["java", "-XshowSettings:properties", "-version"],
            capture_output=True,
            text=True,
            check=False,
        )
        for line in (proc.stderr + proc.stdout).splitlines():
            if "java.home" in line and "=" in line:
                java_home = line.split("=", 1)[1].strip()
                break
    if java_home:
        for candidate in (
            Path(java_home) / "bin" / "server" / "jvm.dll",
            Path(java_home) / "lib" / "server" / "libjvm.so",
            Path(java_home) / "lib" / "server" / "libjvm.dylib",
        ):
            if candidate.is_file():
                return str(candidate)
    return None


def jvm_available() -> bool:
    """Return True if a JVM is already started or discoverable."""
    return bool(jpype.isJVMStarted() or _discover_jvm_path() is not None)


def ensure_jvm(*, heap_mb: int = 1024) -> float:
    """Start the process-wide headless JVM once and return startup latency in seconds."""
    if jpype.isJVMStarted():
        return _state["jvm_start_seconds"] or 0.0
    jvm_path = _discover_jvm_path()
    if jvm_path is None:
        raise RuntimeError("No JVM found (set JAVA_HOME or install headless JRE 17+)")
    t0 = time.perf_counter()
    jpype.startJVM(
        jvm_path,
        "-Djava.awt.headless=true",
        "-Xrs",
        "-Xss8m",
        f"-Xmx{heap_mb}m",
    )
    elapsed = time.perf_counter() - t0
    _state["jvm_start_seconds"] = elapsed
    return elapsed


def jvm_start_seconds() -> float | None:
    """Return measured JVM startup latency in seconds, or None if not yet started."""
    return _state["jvm_start_seconds"]
