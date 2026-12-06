"""Register a vetted local SAM capture in the existing production snapshot registry."""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path

from amber.core.registry_snapshot import load_registered_sam
from amber.core.store import SnapshotRecord, SnapshotRepo, open_store


async def register(root: Path, folder: Path, db_url: str, provenance_sha256: str) -> str:
    root = root.resolve()
    folder = folder.resolve()
    relative = folder.relative_to(root)
    raw = (folder / "capture-provenance.json").read_bytes()
    if sha256(raw).hexdigest() != provenance_sha256.lower():
        raise ValueError("Capture provenance hash does not match the supplied hash")
    provenance = json.loads(raw)
    artifacts = provenance["artifacts"]
    for name in (
        "capture.json",
        "snapshot-manifest.json",
        "verifier-manifest.json",
        "source-records.jsonl",
    ):
        if sha256((folder / name).read_bytes()).hexdigest() != artifacts[name]:
            raise ValueError(f"Capture artifact hash mismatch: {name}")

    manifest = json.loads((folder / "snapshot-manifest.json").read_bytes())
    snapshot_id = manifest["snapshot_id"]
    if (
        provenance["snapshot_id"] != snapshot_id
        or provenance["publication_date"] != manifest["as_of"]
        or manifest["content_hash"] != "sha256:" + artifacts["capture.json"]
    ):
        raise ValueError("Capture metadata does not agree with the snapshot manifest")
    manifest.update(
        records_path=(relative / "capture.json").as_posix(),
        verifier_manifest_path=(relative / "verifier-manifest.json").as_posix(),
        verifier_manifest_hash="sha256:" + artifacts["verifier-manifest.json"],
        provenance_path=(relative / "capture-provenance.json").as_posix(),
        provenance_hash="sha256:" + provenance_sha256.lower(),
    )
    load_registered_sam(root, snapshot_id, manifest, as_of=date.fromisoformat(manifest["as_of"]))

    store = await open_store(db_url)
    try:
        repo = SnapshotRepo(store)
        existing = repo.get(snapshot_id)
        if existing is None:
            await repo.add(SnapshotRecord(snapshot_id, datetime.now(UTC), manifest))
        elif dict(existing.manifest) != manifest:
            raise ValueError("Snapshot ID already registered with different metadata")
    finally:
        await store.stop()
        store.close()
    return snapshot_id


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshots-dir", required=True, type=Path)
    parser.add_argument("--capture-dir", required=True, type=Path)
    parser.add_argument("--db-url", required=True)
    parser.add_argument("--provenance-sha256", required=True)
    args = parser.parse_args()
    print(
        asyncio.run(
            register(args.snapshots_dir, args.capture_dir, args.db_url, args.provenance_sha256)
        )
    )


if __name__ == "__main__":
    main()
