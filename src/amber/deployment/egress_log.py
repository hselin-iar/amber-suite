"""EgressLog writer: hash chain, JSONL mirror commit point, DB insert through the store's writer
queue (DOC3-private_deployment §P.3.4, A-DP-4).

`row_hash = sha256(prev_hash || canonical_json(row without row_hash))` (hex), where the row is the
stored form (`EgressRow` fields, `seq` and `prev_hash` included, `ts` in UTC); genesis
`prev_hash` is `GENESIS_HASH` ("0"*64); `seq` is global and gap-free. A mirror line is
`canonical_json` of the whole stored row.

Commit protocol, all under one `threading.Lock`: assign `seq`, hash, append the line, flush,
fsync (`every_row` always; `group` at most every `log.local_fsync_interval_ms`, else at the next
fsync or `flush()`), then enqueue the DB insert (`EgressLogRepo.enqueue`), so the DB sees rows in
mirror order (`EgressLogRepo.enqueue` uses one FIFO whatever the calling thread). The store
writer is checked before the line is written, so a row the DB would refuse never reaches the
mirror. Any mirror or DB write error, including the store writer not running, sets
`chain_broken`; every later `append` raises `AuditUnavailable` until an operator restarts (L6).
A DB insert fails asynchronously, so `chain_broken` is set when its future settles: rows
appended in between stay in the mirror and show as `db_behind`.

One writer per mirror (DOC3 §P.11): `__init__` takes a non-blocking exclusive `flock` on the
mirror; a second writer starts broken. `close()` releases it.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import errno
import hashlib
import json
import os
import sys
import threading
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, fields
from datetime import UTC, timedelta
from pathlib import Path
from typing import Any, BinaryIO, cast

from amber.core.contract.ids import canonical_json
from amber.core.ports import Clock
from amber.core.store.repos.shared import GENESIS_HASH, EgressLogRepo, EgressRow
from amber.deployment.config import LogPolicy
from amber.deployment.egress_types import (
    AuditUnavailable,
    ChainIssue,
    ChainReport,
    Committed,
    Durability,
    EgressLogRow,
)

__all__ = [
    "GENESIS_HASH",
    "ChainWriter",
    "row_hash",
    "to_store_row",
    "verify_chain",
    "verify_log",
]

_ROW_FIELDS = tuple(f.name for f in fields(EgressLogRow))


def _record(seq: int, prev_hash: str, row: EgressLogRow) -> dict[str, Any]:
    """The stored row without `row_hash`."""
    if row.ts.tzinfo is None:
        raise ValueError("EgressLogRow.ts must be timezone-aware")
    record: dict[str, Any] = {name: getattr(row, name) for name in _ROW_FIELDS}
    record["ts"] = row.ts.astimezone(UTC)
    record["reason_code"] = row.reason_code.value
    record["seq"] = seq
    record["prev_hash"] = prev_hash
    return record


def _digest(prev_hash: str, record: dict[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k != "row_hash"}
    return hashlib.sha256(
        prev_hash.encode("utf-8") + canonical_json(body).encode("utf-8")
    ).hexdigest()


def row_hash(prev_hash: str, seq: int, row: EgressLogRow) -> str:
    """Hex sha256 over `prev_hash` and the canonical JSON of the row with its `seq` and
    `prev_hash` (everything but `row_hash`)."""
    return _digest(prev_hash, _record(seq, prev_hash, row))


def to_store_row(row: EgressLogRow, committed: Committed) -> EgressRow:
    return EgressRow(
        **_record(committed.seq, committed.prev_hash, row), row_hash=committed.row_hash
    )


def _stored_record(row: EgressRow) -> dict[str, Any]:
    record = asdict(row)
    record["ts"] = row.ts.astimezone(UTC)
    return record


@dataclass(frozen=True, slots=True)
class _Pending:
    line: bytes
    store_row: EgressRow
    durable: Durability


class ChainWriter:
    """Implements `egress_types.LogSink`.

    Reentrancy (L3): if `append` is called again on the thread that holds the lock (the socket
    audit hook firing during this writer's own file or queue I/O, in `append`, `flush` or
    `close`), the nested row is chained at once (its `seq`, `prev_hash` and `row_hash` follow
    the rows already reserved) and returned, and its line and DB insert are written by the
    lock holder before it releases the lock. So the nested call never waits on the lock, and
    the order of the chain stays the order of the mirror. If that write fails, the chain is
    broken and the nested row is never written."""

    def __init__(
        self,
        *,
        jsonl_path: Path,
        policy: LogPolicy,
        clock: Clock,
        repo: EgressLogRepo | None,
        mirror_only: bool = False,
    ) -> None:
        """`repo=None` is legal only with `mirror_only=True` (tests only, never a default, L6).
        Resumes seq and prev_hash from the last mirror line. Another writer holding the mirror,
        an undecodable last line, or a DB whose last row differs from the mirror's (L7: no
        replay) starts the writer broken."""
        if (repo is None) != mirror_only:
            raise ValueError("pass a repo, or repo=None with mirror_only=True (tests only)")
        self._path = jsonl_path
        self._clock = clock
        self._repo = repo
        self._interval = timedelta(milliseconds=policy.local_fsync_interval_ms)
        self._lock = threading.Lock()
        self._owner: int | None = None
        self._queue: list[_Pending] = []
        self._pending_lock = threading.Lock()
        self._db_pending: set[concurrent.futures.Future[None]] = set()
        self._broken: str | None = None
        self._dirty = False
        self._last_fsync = clock.now()
        self._seq, self._prev = 0, GENESIS_HASH
        self._file: BinaryIO = _open_mirror(jsonl_path)
        self._broken = _lock_mirror(self._file.fileno())
        if self._broken is None:
            self._resume()

    # --- LogSink ------------------------------------------------------------------------------

    @property
    def chain_broken(self) -> bool:
        return self._broken is not None

    def append(self, row: EgressLogRow, *, durable: Durability) -> Committed:
        """Sync, thread-safe. Raises `AuditUnavailable` when the chain is broken or this write
        fails."""
        if self._owner == threading.get_ident():
            return self._reserve(row, durable)
        with self._held():
            return self._reserve(row, durable)

    async def flush(self) -> None:
        """Group-commit barrier (end of run, audit, shutdown): fsync pending group rows and wait
        for every enqueued DB insert. Raises `AuditUnavailable` if the chain is broken."""
        await asyncio.to_thread(self._fsync_dirty)
        with self._pending_lock:
            pending = list(self._db_pending)
        if pending:
            await asyncio.wait([asyncio.wrap_future(f) for f in pending])
        if self._broken is not None:
            raise AuditUnavailable(f"egress log chain broken: {self._broken}")

    def close(self) -> None:
        """Release the mirror lock and close the file."""
        with self._held():
            pass
        with self._lock:
            if not self._file.closed:
                _unlock_mirror(self._file.fileno())
                self._file.close()

    # --- commit path --------------------------------------------------------------------------

    @contextmanager
    def _held(self) -> Generator[None]:
        """The writer lock, marked as owned by this thread; every row reserved while it is held
        (nested appends included) is written before it is released."""
        with self._lock:
            self._owner = threading.get_ident()
            try:
                yield
                self._write_queued()
            finally:
                try:
                    if self._queue and self._broken is None:
                        self._write_queued()
                finally:
                    self._queue.clear()
                    self._owner = None

    def _reserve(self, row: EgressLogRow, durable: Durability) -> Committed:
        """Chain the row and queue its write; caller holds the lock."""
        if self._broken is not None:
            raise AuditUnavailable(f"egress log chain broken: {self._broken}")
        seq, prev = self._seq + 1, self._prev
        record = _record(seq, prev, row)
        digest = _digest(prev, record)
        record["row_hash"] = digest
        self._seq, self._prev = seq, digest
        self._queue.append(
            _Pending(
                line=canonical_json(record).encode("utf-8") + b"\n",
                store_row=EgressRow(**record),
                durable=durable,
            )
        )
        return Committed(seq=seq, prev_hash=prev, row_hash=digest)

    def _write_queued(self) -> None:
        while self._queue:
            item = self._queue.pop(0)
            try:
                self._write(item)
            except (OSError, RuntimeError, ValueError) as exc:
                self._broken = f"{type(exc).__name__} at seq {item.store_row.seq}"
                self._queue.clear()
                raise AuditUnavailable(f"egress log write failed: {self._broken}") from exc

    def _write(self, item: _Pending) -> None:
        if self._repo is not None and not self._repo.accepting():
            raise RuntimeError("store writer is not running")
        self._file.write(item.line)
        self._file.flush()
        now = self._clock.now()
        if item.durable == "every_row" or now - self._last_fsync >= self._interval:
            os.fsync(self._file.fileno())
            self._last_fsync = now
            self._dirty = False
        else:
            self._dirty = True
        if self._repo is not None:
            future = self._repo.enqueue(item.store_row)
            with self._pending_lock:
                self._db_pending.add(future)
            future.add_done_callback(self._db_settled)

    def _db_settled(self, future: concurrent.futures.Future[None]) -> None:
        with self._pending_lock:
            self._db_pending.discard(future)
        exc = concurrent.futures.CancelledError() if future.cancelled() else future.exception()
        if exc is not None and self._broken is None:
            self._broken = f"DB insert failed: {type(exc).__name__}"

    def _fsync_dirty(self) -> None:
        with self._held():
            if not self._dirty or self._file.closed:
                return
            try:
                os.fsync(self._file.fileno())
            except OSError as exc:
                self._broken = f"fsync failed: {type(exc).__name__}"
                raise AuditUnavailable(f"egress log fsync failed: {self._broken}") from exc
            self._last_fsync = self._clock.now()
            self._dirty = False

    def _resume(self) -> None:
        try:
            last = _last_line(self._path)
            if last is None:
                mirror_seq, mirror_hash = 0, GENESIS_HASH
            else:
                parsed = _parse(last)
                if parsed is None or not isinstance(parsed.get("row_hash"), str):
                    raise ValueError("last mirror line does not parse")
                mirror_seq, mirror_hash = int(parsed["seq"]), str(parsed["row_hash"])
        except ValueError:
            self._broken = "undecodable last mirror line"
            return
        self._seq, self._prev = mirror_seq, mirror_hash
        if self._repo is None:
            return
        db_rows = (
            self._repo.rows(after_seq=mirror_seq - 1, until_seq=mirror_seq) if mirror_seq else []
        )
        db_seq = self._repo.last_seq()
        if db_seq != mirror_seq or (db_rows and db_rows[0].row_hash != mirror_hash):
            self._broken = f"mirror at seq {mirror_seq}, DB at seq {db_seq}"

    # --- verification -------------------------------------------------------------------------

    def verify_chain(self, first_seq: int, last_seq: int) -> ChainReport:
        """`verify_chain` over this writer's mirror and repo."""
        return verify_chain(self._path, self._repo, first_seq, last_seq)


def _open_mirror(path: Path) -> BinaryIO:
    """Open for append; a new file's directory entry is fsynced so the mirror survives a crash."""
    path.parent.mkdir(parents=True, exist_ok=True)
    created = not path.exists()
    f = path.open("ab")
    if created:
        _fsync_dir(path.parent)
    return f


if sys.platform == "win32":
    _NO_FLOCK = "no flock on win32: the EgressLog writer needs a POSIX host (fail closed)"

    def _lock_mirror(fd: int) -> str | None:
        """Returns why the writer must start broken, or None once it holds the mirror."""
        return _NO_FLOCK

    def _unlock_mirror(fd: int) -> None:
        return None

    def _fsync_dir(directory: Path) -> None:
        return None  # a directory cannot be opened for fsync here; the writer is broken anyway

else:
    import fcntl

    def _lock_mirror(fd: int) -> str | None:
        """Returns why the writer must start broken, or None once it holds the mirror."""
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EWOULDBLOCK, errno.EAGAIN):
                return "another ChainWriter holds the mirror"
            name = errno.errorcode.get(exc.errno or 0, str(exc.errno))
            return f"cannot lock the mirror: {name} {exc.strerror}"
        return None

    def _unlock_mirror(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)

    def _fsync_dir(directory: Path) -> None:
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _parse(line: bytes) -> dict[str, Any] | None:
    """A decoded mirror line with an int `seq`, or None."""
    try:
        value: Any = json.loads(line.decode("utf-8"))
    except ValueError:
        return None
    if not isinstance(value, dict):
        return None
    record = cast("dict[str, Any]", value)
    seq = record.get("seq")
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
        return None
    return record


def _parse_ok(line: bytes) -> dict[str, Any]:
    parsed = _parse(line)
    assert parsed is not None  # `_mirror_lines` keeps only lines that parse
    return parsed


def _last_line(path: Path) -> bytes | None:
    """The last line of the mirror (bytes, read from the end); None for a missing or empty
    file; b"" when the last write never completed its line."""
    if not path.exists():
        return None
    with path.open("rb") as f:
        f.seek(0, os.SEEK_END)
        end = f.tell()
        if end == 0:
            return None
        f.seek(end - 1)
        if f.read(1) != b"\n":
            return b""
        pos, tail = end - 1, b""  # bytes before the final newline
        while pos > 0:
            step = min(4096, pos)
            pos -= step
            f.seek(pos)
            tail = f.read(step) + tail
            cut = tail.rfind(b"\n")
            if cut >= 0:
                return tail[cut + 1 :]
        return tail


def _mirror_lines(
    path: Path, first_seq: int, last_seq: int
) -> tuple[dict[int, bytes], list[ChainIssue]]:
    """Mirror lines with `first_seq <= seq <= last_seq`, keyed by seq, plus `mirror_mismatch`
    issues for lines that do not decode (a torn tail included) and repeated seqs."""
    out: dict[int, bytes] = {}
    issues: list[ChainIssue] = []
    if not path.exists():
        return out, issues
    last_good = 0
    with path.open("rb") as f:
        for raw in f:
            parsed = _parse(raw.rstrip(b"\n")) if raw.endswith(b"\n") else None
            if parsed is None:
                if first_seq <= last_good + 1 <= last_seq:
                    issues.append(ChainIssue(last_good + 1, "mirror_mismatch"))
                continue
            seq: int = parsed["seq"]
            last_good = seq
            if not first_seq <= seq <= last_seq:
                continue
            if seq in out:
                issues.append(ChainIssue(seq, "mirror_mismatch"))
                continue
            out[seq] = raw.rstrip(b"\n")
    return out, issues


def verify_chain(
    jsonl_path: Path, repo: EgressLogRepo | None, first_seq: int, last_seq: int
) -> ChainReport:
    """Recompute hashes and contiguity of DB rows `first_seq+1..last_seq`, anchored on the
    stored `row_hash` of row `first_seq` (`first_seq=0` anchors on genesis; audit_run calls
    it with `first_seq - 1`, §P.3.6), and compare them with the mirror line by line. With
    `repo=None` (mirror-only) the mirror lines are the rows.

    Mirror lines that do not decode, and a second line for a seq, are `mirror_mismatch`
    (an undecodable line is reported at the seq after the line before it). Read only: takes no
    lock and writes nothing."""
    if first_seq < 0 or last_seq < first_seq:
        raise ValueError("need 0 <= first_seq <= last_seq")
    mirror, issues = _mirror_lines(jsonl_path, first_seq, last_seq)
    if repo is None:
        records: dict[int, dict[str, Any]] = {s: _parse_ok(line) for s, line in mirror.items()}
    else:
        after = first_seq - 1 if first_seq > 0 else 0
        records = {r.seq: _stored_record(r) for r in repo.rows(after_seq=after, until_seq=last_seq)}
    prev: str | None = GENESIS_HASH
    if first_seq > 0:
        anchor = records.get(first_seq)
        anchor_hash = None if anchor is None else anchor.get("row_hash")
        if not isinstance(anchor_hash, str):
            issues.append(ChainIssue(first_seq, "seq_gap"))
            prev = None
        else:
            prev = anchor_hash
    checked = 0
    expected = first_seq + 1
    body = sorted(s for s in records if s > first_seq)
    for seq in body:
        issues.extend(ChainIssue(s, "seq_gap") for s in range(expected, seq))
        rec = records[seq]
        rec_prev, rec_hash = rec.get("prev_hash"), rec.get("row_hash")
        if not isinstance(rec_prev, str) or (prev is not None and rec_prev != prev):
            issues.append(ChainIssue(seq, "prev_hash_mismatch"))
        if (
            not isinstance(rec_prev, str)
            or not isinstance(rec_hash, str)
            or _digest(rec_prev, rec) != rec_hash
        ):
            issues.append(ChainIssue(seq, "row_hash_mismatch"))
        if repo is not None:
            line = mirror.get(seq)
            if line is None:
                issues.append(ChainIssue(seq, "mirror_missing"))
            elif line != canonical_json(rec).encode("utf-8"):
                issues.append(ChainIssue(seq, "mirror_mismatch"))
        prev = rec_hash if isinstance(rec_hash, str) else None
        expected = seq + 1
        checked += 1
    if repo is not None:
        db_last = body[-1] if body else first_seq
        issues.extend(ChainIssue(s, "db_behind") for s in sorted(mirror) if s > db_last)
    issues.sort(key=lambda i: i.seq)
    return ChainReport(
        first_seq=first_seq, last_seq=last_seq, rows_checked=checked, issues=tuple(issues)
    )


def verify_log(jsonl_path: Path, repo: EgressLogRepo) -> ChainReport:
    """The whole chain (genesis to the last seq in the DB or the mirror, an undecodable mirror
    line included), read only: `amber-deploy verify-log`."""
    mirror, issues = _mirror_lines(jsonl_path, 0, sys.maxsize)
    last = max([repo.last_seq(), *mirror, *(i.seq for i in issues)])
    return verify_chain(jsonl_path, repo, 0, last)
