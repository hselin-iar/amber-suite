"""Scoped document access for the pre-qualification pipeline."""

from collections.abc import Sequence

from amber.core.contract import DataClass
from amber.core.specialist import RunContext
from amber.core.store import ScopeViolation
from amber.specialists.prequal.prepass.classify_guess import FormLayout
from amber.specialists.prequal.prepass.runner import PrepassResult, run_prepass


def read_vendor_prepasses(
    ctx: RunContext,
    document_ids: Sequence[str],
    layouts: Sequence[FormLayout],
) -> tuple[PrepassResult, ...]:
    documents = set(ctx.request.document_ids)
    if not set(document_ids) <= documents:
        raise ScopeViolation("Vendor documents must be listed on the assessment request")
    results: list[PrepassResult] = []
    for document_id in dict.fromkeys(document_ids):
        document = ctx.docs.document(document_id)
        if document.scope_id != ctx.store.write_scope:
            raise ScopeViolation(
                "Assessment documents must belong to the writable assessment scope"
            )
        if document.doc_type != DataClass.PRICE:
            results.append(run_prepass(ctx, document_id, layouts))
    return tuple(results)
