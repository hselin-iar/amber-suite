"""Scoped repository for schedule delivery risk working state (DOC3 §P.5)."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Date,
    DateTime,
    Integer,
    MetaData,
    String,
    Table,
    select,
)
from sqlalchemy.dialects.sqlite import insert

from amber.core.contract.registries import DataClass
from amber.core.store import ScopeGuard, Store, TraceBlobRepo
from amber.specialists.schedule_risk.models import (
    ClassDecision,
    CpmResult,
    ItemEvaluation,
    LinkRecord,
    ProcurementChain,
    RiskSummary,
    ScheduleModel,
)

__all__ = ["ScheduleRiskRepo", "build_sr_tables"]


def build_sr_tables() -> dict[str, Table]:
    """Local Table bindings matching schema_schedule_risk.py (avoids private core imports)."""
    meta = MetaData()
    return {
        "sr_schedule_version": Table(
            "sr_schedule_version",
            meta,
            Column("scope_id", String, primary_key=True),
            Column("schedule_version_id", String, primary_key=True),
            Column("document_id", String, nullable=False),
            Column("document_version_hash", String, nullable=False),
            Column("format", String, nullable=False),
            Column("reader", String, nullable=False),
            Column("data_date", Date, nullable=False),
            Column("project_finish_ref", String, nullable=False),
            Column("baseline_present", Boolean, nullable=False),
            Column("lag_calendar", String, nullable=False),
            Column("progressed_mode", String, nullable=False),
            Column("total_float_mode", String, nullable=False),
            Column("reader_agreement", Boolean, nullable=False),
            Column("record", JSON, nullable=False),
            Column("created_at", DateTime(timezone=True), nullable=False),
        ),
        "sr_activity": Table(
            "sr_activity",
            meta,
            Column("scope_id", String, primary_key=True),
            Column("schedule_version_id", String, primary_key=True),
            Column("activity_ref", String, primary_key=True),
            Column("name", String, nullable=False),
            Column("wbs_path", String, nullable=False),
            Column("activity_type", String, nullable=False),
            Column("original_duration_wd", String, nullable=False),
            Column("remaining_duration_wd", String, nullable=False),
            Column("total_float_wd", String),
            Column("constraint_type", String),
            Column("constraint_date", Date),
            Column("calendar_id", String),
            Column("row_ordinal", Integer, nullable=False),
            Column("record", JSON, nullable=False),
            Column("created_at", DateTime(timezone=True), nullable=False),
        ),
        "sr_relationship": Table(
            "sr_relationship",
            meta,
            Column("scope_id", String, primary_key=True),
            Column("schedule_version_id", String, primary_key=True),
            Column("pred_ref", String, primary_key=True),
            Column("succ_ref", String, primary_key=True),
            Column("rel_type", String, primary_key=True),
            Column("lag_wd", String, nullable=False),
            Column("lag_raw", String, nullable=False),
            Column("lag_raw_unit", String, nullable=False),
            Column("lag_is_elapsed", Boolean, nullable=False),
            Column("lag_is_percent", Boolean, nullable=False),
            Column("record", JSON, nullable=False),
            Column("created_at", DateTime(timezone=True), nullable=False),
        ),
        "sr_calendar": Table(
            "sr_calendar",
            meta,
            Column("scope_id", String, primary_key=True),
            Column("schedule_version_id", String, primary_key=True),
            Column("calendar_id", String, primary_key=True),
            Column("name", String, nullable=False),
            Column("hours_per_day", String, nullable=False),
            Column("is_default", Boolean, nullable=False),
            Column("record", JSON, nullable=False),
            Column("created_at", DateTime(timezone=True), nullable=False),
        ),
        "sr_cpm_run": Table(
            "sr_cpm_run",
            meta,
            Column("scope_id", String, primary_key=True),
            Column("computation_id", String, primary_key=True),
            Column("run_id", String, nullable=False),
            Column("schedule_version_id", String, nullable=False),
            Column("engine", String, nullable=False),
            Column("finish_date", Date, nullable=False),
            Column("finish_ref", String, nullable=False),
            Column("results_ref", String),
            Column("record", JSON, nullable=False),
            Column("created_at", DateTime(timezone=True), nullable=False),
        ),
        "sr_item_link": Table(
            "sr_item_link",
            meta,
            Column("scope_id", String, primary_key=True),
            Column("schedule_version_id", String, primary_key=True),
            Column("item_id", String, primary_key=True),
            Column("chain_stage", String, primary_key=True),
            Column("run_id", String, nullable=False),
            Column("activity_ref", String, nullable=False),
            Column("link_basis", String, nullable=False),
            Column("link_status", String, nullable=False),
            Column("decision_ref", String),
            Column("record", JSON, nullable=False),
            Column("created_at", DateTime(timezone=True), nullable=False),
        ),
        "sr_procurement_chain": Table(
            "sr_procurement_chain",
            meta,
            Column("scope_id", String, primary_key=True),
            Column("run_id", String, primary_key=True),
            Column("item_id", String, primary_key=True),
            Column("schedule_version_id", String, nullable=False),
            Column("lead_time_result_id", String),
            Column("single_bar", Boolean, nullable=False),
            Column("record", JSON, nullable=False),
            Column("created_at", DateTime(timezone=True), nullable=False),
        ),
        "sr_item_evaluation": Table(
            "sr_item_evaluation",
            meta,
            Column("scope_id", String, primary_key=True),
            Column("run_id", String, primary_key=True),
            Column("item_id", String, primary_key=True),
            Column("scenario_key", String, primary_key=True),
            Column("schedule_version_id", String, nullable=False),
            Column("risk_class", String, nullable=False),
            Column("output_hash", String, nullable=False),
            Column("need_by_date", Date),
            Column("controlling_activity_ref", String),
            Column("record", JSON, nullable=False),
            Column("created_at", DateTime(timezone=True), nullable=False),
        ),
        "sr_risk_run": Table(
            "sr_risk_run",
            meta,
            Column("scope_id", String, primary_key=True),
            Column("computation_id", String, primary_key=True),
            Column("run_id", String, nullable=False),
            Column("schedule_version_id", String, nullable=False),
            Column("scenario_key", String, nullable=False),
            Column("iterations", Integer, nullable=False),
            Column("seed", Integer, nullable=False),
            Column("finish_p50_date", Date, nullable=False),
            Column("finish_p80_date", Date, nullable=False),
            Column("sensitivity_delta_p80_wd", Integer, nullable=False),
            Column("shape_sensitive", Boolean, nullable=False),
            Column("results_ref", String),
            Column("record", JSON, nullable=False),
            Column("created_at", DateTime(timezone=True), nullable=False),
        ),
    }


def _now_utc(ts: datetime | None) -> datetime:
    if ts is None:
        return datetime.now(UTC)
    return ts.astimezone(UTC) if ts.tzinfo is not None else ts.replace(tzinfo=UTC)


class _UtcClock:
    def now(self) -> datetime:
        return datetime.now(UTC)

    def today(self) -> Any:
        return datetime.now(UTC).date()


class ScheduleRiskRepo:
    """Scope-checked repository over `sr_*` tables and `TraceBlob` arrays."""

    def __init__(
        self,
        store: Store,
        guard: ScopeGuard,
        *,
        blobs: TraceBlobRepo | None = None,
        clock: Any = None,
        tables: Mapping[str, Table] | None = None,
    ) -> None:
        self._store = store
        self._guard = guard
        self._blobs = blobs or TraceBlobRepo(store, clock or _UtcClock())
        self._tables = dict(tables) if tables is not None else build_sr_tables()

    async def save_schedule(
        self,
        model: ScheduleModel,
        *,
        scope_id: str,
        created_at: datetime | None = None,
    ) -> str:
        """Persist parsed schedule idempotently per (scope_id, document_version_hash)."""
        self._guard.check_write(scope_id)
        existing = self.find_schedule_by_hash(model.document_version_hash, scope_id=scope_id)
        if existing is not None:
            return str(existing["schedule_version_id"])

        ts = _now_utc(created_at)
        ver_table = self._tables["sr_schedule_version"]
        act_table = self._tables["sr_activity"]
        rel_table = self._tables["sr_relationship"]
        cal_table = self._tables["sr_calendar"]

        ver_row = {
            "scope_id": scope_id,
            "schedule_version_id": model.schedule_version_id,
            "document_id": model.document_id,
            "document_version_hash": model.document_version_hash,
            "format": model.format,
            "reader": model.reader,
            "data_date": model.data_date,
            "project_finish_ref": model.project_finish_ref,
            "baseline_present": model.baseline_present,
            "lag_calendar": model.lag_calendar.value,
            "progressed_mode": model.progressed_mode.value,
            "total_float_mode": model.total_float_mode.value,
            "reader_agreement": model.reader_agreement,
            "record": {
                "mpxj_version": model.mpxj_version,
                "project_short_name": model.project_short_name,
                "default_calendar_id": model.default_calendar_id,
                "parse_warnings": list(model.parse_warnings),
                "raw_row_counts": dict(model.raw_row_counts),
            },
            "created_at": ts,
        }
        act_rows = [
            {
                "scope_id": scope_id,
                "schedule_version_id": model.schedule_version_id,
                "activity_ref": ref,
                "name": act.name,
                "wbs_path": act.wbs_path,
                "activity_type": act.activity_type,
                "original_duration_wd": str(act.original_duration_wd),
                "remaining_duration_wd": str(act.remaining_duration_wd),
                "total_float_wd": (
                    str(act.file_total_float_wd) if act.file_total_float_wd is not None else None
                ),
                "constraint_type": act.constraint_type.value if act.constraint_type else None,
                "constraint_date": act.constraint_date,
                "calendar_id": act.calendar_id,
                "row_ordinal": act.row.ordinal,
                "record": {
                    "code": act.code,
                    "uid": act.uid,
                    "actual_start": act.actual_start.isoformat() if act.actual_start else None,
                    "actual_finish": act.actual_finish.isoformat() if act.actual_finish else None,
                    "file_es": act.file_es.isoformat() if act.file_es else None,
                    "file_ef": act.file_ef.isoformat() if act.file_ef else None,
                    "file_ls": act.file_ls.isoformat() if act.file_ls else None,
                    "file_lf": act.file_lf.isoformat() if act.file_lf else None,
                    "baseline_start": (
                        act.baseline_start.isoformat() if act.baseline_start else None
                    ),
                    "baseline_finish": (
                        act.baseline_finish.isoformat() if act.baseline_finish else None
                    ),
                },
                "created_at": ts,
            }
            for ref, act in sorted(model.activities.items())
        ]
        rel_rows = [
            {
                "scope_id": scope_id,
                "schedule_version_id": model.schedule_version_id,
                "pred_ref": rel.pred_ref,
                "succ_ref": rel.succ_ref,
                "rel_type": rel.type,
                "lag_wd": str(rel.lag_wd),
                "lag_raw": str(rel.lag_raw),
                "lag_raw_unit": rel.lag_raw_unit,
                "lag_is_elapsed": rel.lag_is_elapsed,
                "lag_is_percent": rel.lag_is_percent,
                "record": {"row_table": rel.row.table, "row_ordinal": rel.row.ordinal},
                "created_at": ts,
            }
            for rel in model.relationships
        ]
        cal_rows = [
            {
                "scope_id": scope_id,
                "schedule_version_id": model.schedule_version_id,
                "calendar_id": cid,
                "name": cal.name,
                "hours_per_day": str(cal.hours_per_day),
                "is_default": cid == model.default_calendar_id,
                "record": {
                    "work_weekdays": sorted(cal.work_weekdays),
                    "exceptions": {d.isoformat(): ok for d, ok in sorted(cal.exceptions.items())},
                },
                "created_at": ts,
            }
            for cid, cal in sorted(model.calendars.items())
        ]

        def _tx(conn: Any) -> None:
            conn.execute(
                insert(ver_table)
                .values(**ver_row)
                .on_conflict_do_nothing(index_elements=list(ver_table.primary_key.columns))
            )
            if act_rows:
                conn.execute(
                    insert(act_table).on_conflict_do_nothing(
                        index_elements=list(act_table.primary_key.columns)
                    ),
                    act_rows,
                )
            if rel_rows:
                conn.execute(
                    insert(rel_table).on_conflict_do_nothing(
                        index_elements=list(rel_table.primary_key.columns)
                    ),
                    rel_rows,
                )
            if cal_rows:
                conn.execute(
                    insert(cal_table).on_conflict_do_nothing(
                        index_elements=list(cal_table.primary_key.columns)
                    ),
                    cal_rows,
                )

        await self._store.write(_tx)
        return model.schedule_version_id

    def find_schedule_by_hash(
        self, document_version_hash: str, *, scope_id: str
    ) -> dict[str, Any] | None:
        self._guard.check(scope_id)
        ver_table = self._tables["sr_schedule_version"]
        with self._store.read() as conn:
            row = (
                conn.execute(
                    select(ver_table).where(
                        ver_table.c.scope_id == scope_id,
                        ver_table.c.document_version_hash == document_version_hash,
                    )
                )
                .mappings()
                .first()
            )
            return dict(row) if row is not None else None

    def get_schedule_summary(
        self, schedule_version_id: str, *, scope_id: str
    ) -> dict[str, Any] | None:
        self._guard.check(scope_id)
        ver_table = self._tables["sr_schedule_version"]
        with self._store.read() as conn:
            row = (
                conn.execute(
                    select(ver_table).where(
                        ver_table.c.scope_id == scope_id,
                        ver_table.c.schedule_version_id == schedule_version_id,
                    )
                )
                .mappings()
                .first()
            )
            return dict(row) if row is not None else None

    async def save_cpm_run(
        self,
        run_id: str,
        schedule_version_id: str,
        cpm: CpmResult,
        *,
        scope_id: str,
        created_at: datetime | None = None,
    ) -> str | None:
        """Store CPM run header plus per-activity arrays in TraceBlob (`data_class=internal`)."""
        self._guard.check_write(scope_id)
        ts = _now_utc(created_at)
        payload = {
            "es": {k: v.isoformat() for k, v in sorted(cpm.es.items())},
            "ef": {k: v.isoformat() for k, v in sorted(cpm.ef.items())},
            "ls": {k: v.isoformat() for k, v in sorted(cpm.ls.items())},
            "lf": {k: v.isoformat() for k, v in sorted(cpm.lf.items())},
            "total_float_wd": dict(sorted(cpm.total_float_wd.items())),
            "driving_paths": {
                k: [list(path) for path in paths] for k, paths in sorted(cpm.driving_paths.items())
            },
        }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        blob_ref = await self._blobs.put(
            self._guard, raw, scope_id=scope_id, data_class=DataClass.INTERNAL
        )
        table = self._tables["sr_cpm_run"]
        row = {
            "scope_id": scope_id,
            "computation_id": cpm.computation_id,
            "run_id": run_id,
            "schedule_version_id": schedule_version_id,
            "engine": cpm.engine,
            "finish_date": cpm.finish_date,
            "finish_ref": cpm.finish_ref,
            "results_ref": blob_ref.ref,
            "record": {
                "options": dict(cpm.options),
                "override_count": len(cpm.overrides),
                "activity_count": len(cpm.es),
            },
            "created_at": ts,
        }
        stmt = (
            insert(table)
            .values(**row)
            .on_conflict_do_nothing(index_elements=list(table.primary_key.columns))
        )
        await self._store.write(lambda conn: conn.execute(stmt))
        return blob_ref.ref

    def get_cpm_run(self, computation_id: str, *, scope_id: str) -> dict[str, Any] | None:
        self._guard.check(scope_id)
        table = self._tables["sr_cpm_run"]
        with self._store.read() as conn:
            row = (
                conn.execute(
                    select(table).where(
                        table.c.scope_id == scope_id,
                        table.c.computation_id == computation_id,
                    )
                )
                .mappings()
                .first()
            )
            return dict(row) if row is not None else None

    async def save_links(
        self,
        run_id: str,
        schedule_version_id: str,
        links: Sequence[LinkRecord],
        *,
        scope_id: str,
        created_at: datetime | None = None,
    ) -> None:
        self._guard.check_write(scope_id)
        if not links:
            return
        ts = _now_utc(created_at)
        table = self._tables["sr_item_link"]
        rows = [
            {
                "scope_id": scope_id,
                "schedule_version_id": schedule_version_id,
                "item_id": lnk.item_id,
                "chain_stage": lnk.chain_stage.value,
                "run_id": run_id,
                "activity_ref": lnk.activity_ref,
                "link_basis": lnk.link_basis.value,
                "link_status": lnk.link_status.value,
                "decision_ref": lnk.decision_ref,
                "record": {
                    "alternate_activity_refs": list(lnk.alternate_activity_refs),
                    "agreement": str(lnk.agreement) if lnk.agreement is not None else None,
                },
                "created_at": ts,
            }
            for lnk in links
        ]
        stmt = insert(table)
        stmt = stmt.on_conflict_do_update(
            index_elements=list(table.primary_key.columns),
            set_={
                col: stmt.excluded[col]
                for col in (
                    "run_id",
                    "activity_ref",
                    "link_basis",
                    "link_status",
                    "decision_ref",
                    "record",
                )
            },
        )
        await self._store.write(lambda conn: conn.execute(stmt, rows))

    async def save_chain(
        self,
        run_id: str,
        schedule_version_id: str,
        chain: ProcurementChain,
        *,
        scope_id: str,
        created_at: datetime | None = None,
    ) -> None:
        self._guard.check_write(scope_id)
        ts = _now_utc(created_at)
        table = self._tables["sr_procurement_chain"]
        row = {
            "scope_id": scope_id,
            "run_id": run_id,
            "item_id": chain.item_id,
            "schedule_version_id": schedule_version_id,
            "lead_time_result_id": chain.lead_time_result_id,
            "single_bar": chain.single_bar,
            "record": {
                "stages": [s.model_dump(mode="json") for s in chain.stages],
                "gaps": [g.value for g in chain.gaps],
                "lead_time_finding_id": chain.lead_time_finding_id,
            },
            "created_at": ts,
        }
        stmt = (
            insert(table)
            .values(**row)
            .on_conflict_do_update(
                index_elements=list(table.primary_key.columns),
                set_={
                    "lead_time_result_id": row["lead_time_result_id"],
                    "single_bar": row["single_bar"],
                    "record": row["record"],
                },
            )
        )
        await self._store.write(lambda conn: conn.execute(stmt))

    async def save_evaluation(
        self,
        run_id: str,
        schedule_version_id: str,
        item_id: str,
        scenario_label: str | None,
        ev: ItemEvaluation,
        decision: ClassDecision,
        *,
        scope_id: str,
        created_at: datetime | None = None,
    ) -> None:
        self._guard.check_write(scope_id)
        ts = _now_utc(created_at)
        table = self._tables["sr_item_evaluation"]
        scenario_key = scenario_label or ""
        row = {
            "scope_id": scope_id,
            "run_id": run_id,
            "item_id": item_id,
            "scenario_key": scenario_key,
            "schedule_version_id": schedule_version_id,
            "risk_class": decision.risk_class.value,
            "output_hash": ev.output_hash,
            "need_by_date": ev.need_by,
            "controlling_activity_ref": ev.controlling_activity_ref,
            "record": {
                "total_float_wd": ev.total_float_wd,
                "avail_p10": ev.avail_p10.isoformat() if ev.avail_p10 else None,
                "avail_p50": ev.avail_p50.isoformat() if ev.avail_p50 else None,
                "avail_p80": ev.avail_p80.isoformat() if ev.avail_p80 else None,
                "slack_p50_wd": ev.slack_p50_wd,
                "slack_p80_wd": ev.slack_p80_wd,
                "shift_p50_wd": ev.shift_p50_wd,
                "shift_p80_wd": ev.shift_p80_wd,
                "basis": ev.basis,
                "rule_ids": list(decision.rule_ids),
                "computation_ids": list(ev.computation_ids),
            },
            "created_at": ts,
        }
        stmt = (
            insert(table)
            .values(**row)
            .on_conflict_do_update(
                index_elements=list(table.primary_key.columns),
                set_={
                    "risk_class": row["risk_class"],
                    "output_hash": row["output_hash"],
                    "need_by_date": row["need_by_date"],
                    "controlling_activity_ref": row["controlling_activity_ref"],
                    "record": row["record"],
                },
            )
        )
        await self._store.write(lambda conn: conn.execute(stmt))

    async def save_risk_run(
        self,
        run_id: str,
        schedule_version_id: str,
        scenario_label: str | None,
        summary: RiskSummary,
        *,
        scope_id: str,
        created_at: datetime | None = None,
    ) -> str | None:
        self._guard.check_write(scope_id)
        ts = _now_utc(created_at)
        payload = {
            "criticality_index": {k: str(v) for k, v in sorted(summary.criticality_index.items())},
        }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        blob_ref = await self._blobs.put(
            self._guard, raw, scope_id=scope_id, data_class=DataClass.INTERNAL
        )
        table = self._tables["sr_risk_run"]
        row = {
            "scope_id": scope_id,
            "computation_id": summary.computation_id,
            "run_id": run_id,
            "schedule_version_id": schedule_version_id,
            "scenario_key": scenario_label or "",
            "iterations": summary.iterations,
            "seed": summary.seed,
            "finish_p50_date": summary.finish_p50_date,
            "finish_p80_date": summary.finish_p80_date,
            "sensitivity_delta_p80_wd": summary.sensitivity_delta_p80_wd,
            "shape_sensitive": summary.shape_sensitive,
            "results_ref": blob_ref.ref,
            "record": payload,
            "created_at": ts,
        }
        stmt = (
            insert(table)
            .values(**row)
            .on_conflict_do_nothing(index_elements=list(table.primary_key.columns))
        )
        await self._store.write(lambda conn: conn.execute(stmt))
        return blob_ref.ref
