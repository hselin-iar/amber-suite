from amber.specialists.prequal.prepass.anchors import anchor_extract
from tests.integration.toy.toy import DOC_A, SCOPE_A, make_context


def test_anchor_extract_locates_only_the_field_value() -> None:
    text = "Synthetic certificate\nPolicy number: SYN-123\nNot a Policy number: SYN-456"
    ctx = make_context({}, texts={DOC_A: (SCOPE_A, text)}).ctx
    (candidate,) = anchor_extract(
        ctx, DOC_A, "coi_liability_cert", {"policy_number": ("Policy number",)}
    )
    assert candidate.field == "policy_number"
    assert candidate.raw_text == "SYN-123"
    start, end = candidate.locator.char_span or (-1, -1)
    assert text[start:end] == candidate.raw_text
