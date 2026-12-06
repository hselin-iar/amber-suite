"""Writes `reports/build_manifest.json` for `make private-build` (DOC3-private_deployment §P.3.10):
the image of every compose service with its local image id (and registry digests when pulled)
and the weights pinned by fetch_weights.py (MODEL_FILE, MODEL_SHA256, MODEL_REPO, MODEL_REVISION,
read from the env file; nothing else is read from it).

    build_manifest.py --env-file deploy/.env --out reports/build_manifest.json \\
        -f deploy/private.yml [-f ...]

Shape (schema 1): {schema, ts, compose_files, images: {service: {image, id, repo_digests}},
weights: {file, sha256, repo, revision}}. Records facts only; no check reads it yet.
Exit: 0 written; 2 a value could not be read (nothing written).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

REPO_ROOT = Path(__file__).resolve().parents[2]
WEIGHT_KEYS = {"file": "MODEL_FILE", "sha256": "MODEL_SHA256", "repo": "MODEL_REPO"}
IMAGE_ID = re.compile(r"^sha256:[0-9a-f]{64}$")


class CannotRead(Exception):
    pass


def env_values(env_file: Path, keys: Sequence[str]) -> dict[str, str]:
    pattern = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
    found: dict[str, str] = {}
    try:
        text = env_file.read_text(encoding="utf-8")
    except OSError as exc:
        raise CannotRead(f"cannot read {env_file} ({type(exc).__name__})") from exc
    for line in text.splitlines():
        m = pattern.match(line)
        if m and m.group(1) in keys:
            value = m.group(2).strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            found[m.group(1)] = value
    missing = [k for k in keys if not found.get(k) or found[k].startswith("<")]
    if missing:
        raise CannotRead(f"{env_file} has no value for {', '.join(missing)} (run fetch_weights)")
    return found


def docker(*args: str) -> str:
    proc = subprocess.run(["docker", *args], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise CannotRead(f"docker {args[0]} failed: {proc.stderr.strip()[:200]}")
    return proc.stdout


def images(compose_files: Sequence[str], env_file: Path) -> dict[str, dict[str, Any]]:
    files = [a for f in compose_files for a in ("-f", f)]
    raw: Any = json.loads(
        docker("compose", *files, "--env-file", str(env_file), "config", "--format", "json")
    )
    config = cast("dict[str, Any]", raw) if isinstance(raw, dict) else {}
    project = config.get("name")
    services = config.get("services")
    if not isinstance(project, str) or not isinstance(services, dict) or not services:
        raise CannotRead("docker compose config has no project name or services")
    out: dict[str, dict[str, Any]] = {}
    for name, svc in sorted(cast("dict[str, Any]", services).items()):
        spec = cast("dict[str, Any]", svc) if isinstance(svc, dict) else {}
        image = spec.get("image") or f"{project}-{name}"
        image_id = docker("image", "inspect", "--format", "{{.Id}}", str(image)).strip()
        if not IMAGE_ID.match(image_id):
            raise CannotRead(f"image {image} has no sha256 id")
        digests: Any = json.loads(
            docker("image", "inspect", "--format", "{{json .RepoDigests}}", str(image)) or "null"
        )
        out[name] = {
            "image": str(image),
            "id": image_id,
            "repo_digests": sorted(cast("list[str]", digests)) if isinstance(digests, list) else [],
        }
    return out


def write_json(path: Path, data: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="build_manifest.py")
    p.add_argument("--env-file", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("-f", dest="compose_files", action="append", required=True)
    args = p.parse_args(argv)
    env_file = Path(args.env_file)
    try:
        env = env_values(env_file, [*WEIGHT_KEYS.values(), "MODEL_REVISION"])
        manifest = {
            "schema": 1,
            "ts": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "compose_files": [
                Path(f).resolve().relative_to(REPO_ROOT).as_posix() for f in args.compose_files
            ],
            "images": images(args.compose_files, env_file),
            "weights": {
                **{field: env[key] for field, key in WEIGHT_KEYS.items()},
                "revision": env["MODEL_REVISION"],
            },
        }
    except (CannotRead, ValueError) as exc:
        print(f"build_manifest: {exc}", file=sys.stderr)
        return 2
    write_json(Path(args.out), manifest)
    print(f"build_manifest: wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
