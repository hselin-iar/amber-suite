"""IDs: sha256 over canonical JSON, 26 base32 chars, prefixed (§3.2; L-1; R4)."""

from __future__ import annotations

import inspect
import re

from hypothesis import given
from hypothesis import strategies as st

from amber.core.contract import ids

B32_26 = r"[A-Z2-7]{26}"
SUBJECT_IDS = st.dictionaries(st.text(max_size=8), st.text(max_size=8), max_size=4)


def test_prefixes_and_shape() -> None:
    subject = {"item_id": "I-1"}
    cases = {
        "F-": ids.finding_id("bid_leveling.scope_gap", subject, ["E-2", "E-1"]),
        "SK-": ids.subject_key("bid_leveling.scope_line", subject),
        "R-": ids.result_id({"findings": []}, {"request_id": "q"}),
        "E-": ids.evidence_id({"quote": "x"}),
        "WEB-": ids.web_document_id("https://example.test/a"),
        "SYS-": ids.system_document_id({"kind": "egress_log", "segment": 1}),
    }
    for prefix, value in cases.items():
        assert re.fullmatch(re.escape(prefix) + B32_26, value), value


@given(SUBJECT_IDS)
def test_subject_key_is_deterministic_and_key_order_free(subject_ids: dict[str, str]) -> None:
    reordered = dict(reversed(list(subject_ids.items())))
    assert ids.subject_key("fam", subject_ids) == ids.subject_key("fam", reordered)


def test_subject_key_takes_only_family_and_subject_ids() -> None:
    """R4: no verdict, status, band or evidence id can enter subject_key."""
    assert list(inspect.signature(ids.subject_key).parameters) == ["subject_family", "subject_ids"]


def test_finding_id_ignores_evidence_order_but_not_content() -> None:
    a = ids.finding_id("t", {"x": 1}, ["E-1", "E-2"])
    assert a == ids.finding_id("t", {"x": 1}, ["E-2", "E-1"])
    assert a != ids.finding_id("t", {"x": 1}, ["E-1"])


def test_canonical_json_is_sorted_and_compact() -> None:
    assert ids.canonical_json({"b": 1, "a": [1, 2]}) == '{"a":[1,2],"b":1}'
