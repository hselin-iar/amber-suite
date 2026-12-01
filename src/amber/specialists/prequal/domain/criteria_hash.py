"""Freeze the substantive contents of a criterion set and its source hashes."""

import hashlib
import json

from amber.core.contract.tasks.prequal import Sha256
from amber.specialists.prequal.models import CriteriaSet

_WORKFLOW_FIELDS = {"frozen_at", "hash", "first_vendor_read_at", "created_by_result_id"}


def canonical_criteria_json(cs: CriteriaSet) -> bytes:
    return json.dumps(
        cs.model_dump(mode="json", exclude=_WORKFLOW_FIELDS),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def criteria_set_hash(cs: CriteriaSet) -> Sha256:
    digest = hashlib.sha256(canonical_criteria_json(cs))
    for value in sorted(cs.source_document_hashes.values()):
        digest.update(value.encode("utf-8"))
    return "sha256:" + digest.hexdigest()
