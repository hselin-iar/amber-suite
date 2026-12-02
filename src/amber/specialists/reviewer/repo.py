"""ReviewerRepo: the only module with SQL for the reviewer (DOC3-reviewer_challenger §P.5).

Tables are a local copy of `core/store/schema_reviewer.py` (a test asserts they match), so
`amber.specialists` never imports `amber.core.store.**` internals. Every method is scope-checked
through the run's `ScopeGuard`. Coordinator-only writes are not exposed: `ReviewLink.state` is
only ever created as `open` (the coordinator moves it), `decision_ref` and the spot-check answer
columns are never written here, and nothing touches `Finding.dispute_state` or `freshness`.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    select,
)
from sqlalchemy.engine import Connection, Dialect
from sqlalchemy.types import TypeDecorator

from amber.core.contract import StrictModel
from amber.core.contract.tasks.reviewer import (
    CheckerLabel,
    CheckKind,
    Heterogeneity,
    LinkState,
    SampleRule,
    Verdict,
)
from amber.core.ports import Clock
from amber.core.store import ScopeGuard, Store

__all__ = [
    "CachedReview",
    "CheckerResultRow",
    "ReviewLinkRow",
    "ReviewTrialRow",
    "ReviewerRepo",
    "Rubric",
    "SpotCheckRow",
    "SpotCheckStats",
]


class _UtcDT(TypeDecorator[datetime]):
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        del dialect
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime refused")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: Any, dialect: Dialect) -> datetime | None:
        del dialect
        if value is None:
            return None
        assert isinstance(value, datetime)
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


_META = MetaData()

_link = Table(
    "reviewer_review_link",
    _META,
    Column("review_finding_id", String, primary_key=True),
    Column("target_finding_id", String, primary_key=True),
    Column("scope_id", String, nullable=False),
    Column("result_id", String, nullable=False),
    Column("target_subject_key", String, nullable=False),
    Column("target_output_hash", String, nullable=False),
    Column("check_kind", String, nullable=False),
    Column("verdict", String, nullable=False),
    Column("rubric_version", String, nullable=False),
    Column("heterogeneity", String, nullable=False),
    Column("round_no", Integer, nullable=False),
    Column("correlation_id", String, nullable=False),
    Column("parent_correlation_id", String, nullable=True),
    Column("state", String, nullable=False),
    Column("decision_ref", String, nullable=True),
    Column("cache_key", String, nullable=False),
    Column("created_at", _UtcDT(), nullable=False),
)

_trial = Table(
    "reviewer_review_trial",
    _META,
    Column("review_finding_id", String, primary_key=True),
    Column("trial_no", Integer, primary_key=True),
    Column("order", String, primary_key=True),
    Column("scope_id", String, nullable=False),
    Column("result_id", String, nullable=False),
    Column("model_alias", String, nullable=False),
    Column("model_id", String, nullable=False),
    Column("provider", String, nullable=False),
    Column("family", String, nullable=False),
    Column("prompt_version", String, nullable=False),
    Column("span_order_seed", Integer, nullable=False),
    Column("statement_answers", JSON, nullable=False),
    Column("verdict", String, nullable=False),
    Column("evidence_ids", JSON, nullable=False),
    Column("tokens_in", Integer, nullable=False),
    Column("tokens_out", Integer, nullable=False),
    Column("duration_ms", Integer, nullable=False),
    Column("blob_ref", String, nullable=True),
    Column("created_at", _UtcDT(), nullable=False),
)

_check = Table(
    "reviewer_checker_result",
    _META,
    Column("review_finding_id", String, primary_key=True),
    Column("claim_sentence_idx", Integer, primary_key=True),
    Column("scope_id", String, nullable=False),
    Column("result_id", String, nullable=False),
    Column("checker_id", String, nullable=False),
    Column("checker_version", String, nullable=False),
    Column("weights_sha256", String, nullable=False),
    Column("family", String, nullable=False),
    Column("claim_sentence_hash", String, nullable=False),
    Column("span_hash", String, nullable=False),
    Column("chunk_count", Integer, nullable=False),
    Column("label", String, nullable=False),
    Column("raw_score", Float, nullable=True),
    Column("skipped_reason", String, nullable=True),
    Column("duration_ms", Integer, nullable=False),
    Column("created_at", _UtcDT(), nullable=False),
)

_spot = Table(
    "reviewer_spot_check",
    _META,
    Column("spot_check_id", String, primary_key=True),
    Column("scope_id", String, nullable=False),
    Column("result_id", String, nullable=False),
    Column("finding_id", String, nullable=False),
    Column("package_id", String, nullable=False),
    Column("sampled_at", _UtcDT(), nullable=False),
    Column("seed", Integer, nullable=False),
    Column("sample_rule", String, nullable=False),
    Column("answered_by", String, nullable=True),
    Column("answer", String, nullable=True),
    Column("answered_at", _UtcDT(), nullable=True),
    Column("decision_ref", String, nullable=True),
    Column("created_at", _UtcDT(), nullable=False),
)

_rubric = Table(
    "reviewer_rubric",
    _META,
    Column("rubric_version", String, primary_key=True),
    Column("items", JSON, nullable=False),
    Column("worked_examples", JSON, nullable=False),
    Column("owner", String, nullable=False),
    Column("frozen_at", _UtcDT(), nullable=False),
    Column("sha256", String, nullable=False),
    Column("created_at", _UtcDT(), nullable=False),
)

REPO_TABLES: tuple[Table, ...] = (_link, _trial, _check, _spot, _rubric)


class ReviewLinkRow(StrictModel):
    review_finding_id: str
    target_finding_id: str
    result_id: str
    target_subject_key: str
    target_output_hash: str
    check_kind: CheckKind
    verdict: Verdict
    rubric_version: str
    heterogeneity: Heterogeneity
    round_no: int
    correlation_id: str
    parent_correlation_id: str | None = None
    cache_key: str
    # Read-side only: the coordinator owns these. `save_review` refuses anything but a new open row.
    state: LinkState = "open"
    decision_ref: str | None = None


class ReviewTrialRow(StrictModel):
    review_finding_id: str
    trial_no: int
    order: str
    result_id: str
    model_alias: str
    model_id: str
    provider: str
    family: str
    prompt_version: str
    span_order_seed: int
    statement_answers: dict[str, Any] | list[Any]
    verdict: Verdict
    evidence_ids: list[str]
    tokens_in: int
    tokens_out: int
    duration_ms: int
    blob_ref: str | None = None


class CheckerResultRow(StrictModel):
    review_finding_id: str
    claim_sentence_idx: int
    result_id: str
    checker_id: str
    checker_version: str
    weights_sha256: str
    family: str
    claim_sentence_hash: str
    span_hash: str
    chunk_count: int
    label: CheckerLabel
    raw_score: float | None = None
    skipped_reason: str | None = None
    duration_ms: int


class SpotCheckRow(StrictModel):
    spot_check_id: str
    result_id: str
    finding_id: str
    package_id: str
    sampled_at: datetime
    seed: int
    sample_rule: SampleRule
    # Read-side only: answers are written by the coordinator from a HumanDecision.
    answered_by: str | None = None
    answer: str | None = None
    answered_at: datetime | None = None
    decision_ref: str | None = None


class Rubric(StrictModel):
    rubric_version: str
    items: list[dict[str, Any]]
    worked_examples: list[dict[str, Any]]
    owner: str
    frozen_at: datetime
    sha256: str


class CachedReview(StrictModel):
    cache_key: str
    review_finding_ids: list[str]
    links: list[ReviewLinkRow]
    trials: list[ReviewTrialRow]
    checks: list[CheckerResultRow]


class SpotCheckStats(StrictModel):
    n_sampled: int
    n_answered: int
    n_disagree: int
    disagree_share: float | None


def _link_row(m: Any) -> ReviewLinkRow:
    return ReviewLinkRow.model_validate({k: m[k] for k in ReviewLinkRow.model_fields})


class ReviewerRepo:
    """Scope-checked reviewer persistence over the SQLite WAL / Postgres `Store`."""

    def __init__(self, store: Store, clock: Clock, guard: ScopeGuard) -> None:
        self._store = store
        self._clock = clock
        self._guard = guard

    async def register_rubric(self, rubric: Rubric) -> None:
        """Idempotent by sha256; a different sha256 for a frozen version is refused."""
        now = self._clock.now()

        def _op(conn: Connection) -> None:
            existing = conn.execute(
                select(_rubric.c.sha256).where(_rubric.c.rubric_version == rubric.rubric_version)
            ).scalar_one_or_none()
            if existing is not None:
                if existing != rubric.sha256:
                    raise ValueError(
                        f"rubric {rubric.rubric_version} is frozen with another sha256"
                    )
                return
            conn.execute(
                _rubric.insert().values(**rubric.model_dump(), created_at=now),
            )

        await self._store.write(_op)

    def get_rubric_sha256(self, rubric_version: str) -> str | None:
        with self._store.read() as conn:
            return conn.execute(
                select(_rubric.c.sha256).where(_rubric.c.rubric_version == rubric_version)
            ).scalar_one_or_none()

    def get_cached_review(self, cache_key: str, *, scope_id: str) -> CachedReview | None:
        """RC-14: the stored review of an identical request (superseded links never hit)."""
        self._guard.check(scope_id)
        with self._store.read() as conn:
            link_rows = (
                conn.execute(
                    select(_link)
                    .where(
                        _link.c.scope_id == scope_id,
                        _link.c.cache_key == cache_key,
                        _link.c.state != "superseded",
                    )
                    .order_by(_link.c.review_finding_id, _link.c.target_finding_id)
                )
                .mappings()
                .all()
            )
            if not link_rows:
                return None
            ids = sorted({str(r["review_finding_id"]) for r in link_rows})
            trials = (
                conn.execute(
                    select(_trial)
                    .where(_trial.c.scope_id == scope_id, _trial.c.review_finding_id.in_(ids))
                    .order_by(_trial.c.review_finding_id, _trial.c.trial_no, _trial.c.order)
                )
                .mappings()
                .all()
            )
            checks = (
                conn.execute(
                    select(_check)
                    .where(_check.c.scope_id == scope_id, _check.c.review_finding_id.in_(ids))
                    .order_by(_check.c.review_finding_id, _check.c.claim_sentence_idx)
                )
                .mappings()
                .all()
            )
        return CachedReview(
            cache_key=cache_key,
            review_finding_ids=ids,
            links=[_link_row(r) for r in link_rows],
            trials=[
                ReviewTrialRow.model_validate({k: r[k] for k in ReviewTrialRow.model_fields})
                for r in trials
            ],
            checks=[
                CheckerResultRow.model_validate({k: r[k] for k in CheckerResultRow.model_fields})
                for r in checks
            ],
        )

    async def save_review(
        self,
        links: Sequence[ReviewLinkRow],
        trials: Sequence[ReviewTrialRow],
        checks: Sequence[CheckerResultRow],
        *,
        scope_id: str,
    ) -> None:
        """One transaction per envelope. Links are always created `open`."""
        self._guard.check_write(scope_id)
        for link in links:
            if link.state != "open" or link.decision_ref is not None:
                raise ValueError(
                    "the reviewer only creates open links; the coordinator moves state"
                )
        now = self._clock.now()
        link_vals = [{**r.model_dump(), "scope_id": scope_id, "created_at": now} for r in links]
        trial_vals = [{**r.model_dump(), "scope_id": scope_id, "created_at": now} for r in trials]
        check_vals = [{**r.model_dump(), "scope_id": scope_id, "created_at": now} for r in checks]

        def _op(conn: Connection) -> None:
            if link_vals:
                conn.execute(_link.insert(), link_vals)
            if trial_vals:
                conn.execute(_trial.insert(), trial_vals)
            if check_vals:
                conn.execute(_check.insert(), check_vals)

        await self._store.write(_op)

    def open_links_for_target(
        self, target_finding_id: str, *, scope_id: str
    ) -> list[ReviewLinkRow]:
        self._guard.check(scope_id)
        with self._store.read() as conn:
            rows = (
                conn.execute(
                    select(_link)
                    .where(
                        _link.c.scope_id == scope_id,
                        _link.c.target_finding_id == target_finding_id,
                        _link.c.state == "open",
                    )
                    .order_by(_link.c.review_finding_id)
                )
                .mappings()
                .all()
            )
        return [_link_row(r) for r in rows]

    def round_chain(self, target_subject_key: str, *, scope_id: str) -> list[ReviewLinkRow]:
        """RC-6 input: every link of the subject, oldest round first."""
        self._guard.check(scope_id)
        with self._store.read() as conn:
            rows = (
                conn.execute(
                    select(_link)
                    .where(
                        _link.c.scope_id == scope_id,
                        _link.c.target_subject_key == target_subject_key,
                    )
                    .order_by(
                        _link.c.round_no,
                        _link.c.created_at,
                        _link.c.review_finding_id,
                        _link.c.target_finding_id,
                    )
                )
                .mappings()
                .all()
            )
        return [_link_row(r) for r in rows]

    async def save_spot_check(self, row: SpotCheckRow, *, scope_id: str) -> None:
        self._guard.check_write(scope_id)
        if any(
            v is not None for v in (row.answered_by, row.answer, row.answered_at, row.decision_ref)
        ):
            raise ValueError("spot-check answers are written by the coordinator, not the reviewer")
        now = self._clock.now()
        vals = {**row.model_dump(), "scope_id": scope_id, "created_at": now}
        await self._store.write(lambda conn: conn.execute(_spot.insert().values(**vals)))

    def spot_check_stats(self, package_id: str, *, scope_id: str) -> SpotCheckStats:
        self._guard.check(scope_id)
        with self._store.read() as conn:
            answers = (
                conn.execute(
                    select(_spot.c.answer).where(
                        _spot.c.scope_id == scope_id, _spot.c.package_id == package_id
                    )
                )
                .scalars()
                .all()
            )
        answered = [a for a in answers if a is not None]
        disagree = sum(1 for a in answered if a == "disagree")
        return SpotCheckStats(
            n_sampled=len(answers),
            n_answered=len(answered),
            n_disagree=disagree,
            disagree_share=disagree / len(answered) if answered else None,
        )
