"""A term whose structured fields cannot be read is still recorded; it never ends the run."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest

from amber.core.contract.tasks.bid_leveling import TermFields
from amber.specialists.bid_leveling import tools


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("code", "fields"),
    [("C-LD", {}), ("C-LD", {"present": "perhaps"}), ("C-PAY", {"schedule": "net 30"})],
)
async def test_unreadable_term_fields_are_dropped_not_fatal(
    code: str, fields: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    def _in_scope(*_args: object) -> None:
        return None

    monkeypatch.setattr(tools, "_check_bidder_scope", _in_scope)
    session = cast(Any, SimpleNamespace(cfg=SimpleNamespace(bl20_agreement=0), terms={}))
    args = tools.RecordTermArgs(
        bidder_id="BID-A",
        taxonomy_code=cast(Any, code),
        polarity="conditional",
        fields=fields,
        clause_ids=["CL-1"],
        evidence_ids=["EV-1"],
    )
    result = await tools.RecordTermTool(session).run(args, cast(Any, None))
    (record,) = session.terms["BID-A"]
    assert result.term_id == record.term_id
    assert record.taxonomy_code == code
    assert type(record.fields) is TermFields
