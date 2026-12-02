from amber.specialists.compliance.models import RequirementRecord


def conflicts(records: list[RequirementRecord]) -> list[list[RequirementRecord]]:
    grouped: dict[
        tuple[str, tuple[tuple[str, object], ...], tuple[str, ...]], list[RequirementRecord]
    ] = {}
    for record in records:
        if record.status != "active":
            continue
        key = (
            record.draft.parameter,
            tuple(sorted(record.draft.condition.model_dump().items())),
            tuple(sorted(record.draft.applies_to)),
        )
        grouped.setdefault(key, []).append(record)
    return [
        group
        for group in grouped.values()
        if len(
            {
                (record.draft.operator, repr(record.draft.value), record.draft.unit)
                for record in group
            }
        )
        > 1
    ]
