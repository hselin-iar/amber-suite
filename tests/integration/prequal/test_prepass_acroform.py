from pathlib import Path

import pytest
from reportlab.pdfgen.canvas import Canvas

from amber.specialists.prequal.prepass.acroform import acroform_extract
from tests.integration.toy.toy import DOC_A, SCOPE_A, make_context


@pytest.mark.parametrize("value_in_text_layer", [True, False])
def test_widget_requires_confirmation_in_text_layer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value_in_text_layer: bool
) -> None:
    path = tmp_path / "certificate.pdf"
    pdf = Canvas(str(path))
    pdf.acroForm.textfield(  # pyright: ignore[reportUnknownMemberType]
        name="SYN_POLICY", value="SYN-123", x=30, y=400
    )
    pdf.showPage()
    pdf.save()
    page_text = "Policy number: SYN-123" if value_in_text_layer else "Policy number:"
    ctx = make_context({}, texts={DOC_A: (SCOPE_A, page_text)}).ctx

    def original(_reader: object, _document_id: str) -> Path:
        return path

    monkeypatch.setattr(type(ctx.docs), "open_original", original)
    rows = acroform_extract(ctx, DOC_A, "coi_liability_cert", {"SYN_POLICY": "policy_number"})
    if not value_in_text_layer:
        assert not rows
        return
    (candidate,) = rows
    assert candidate.field == "policy_number"
    assert candidate.raw_text == "SYN-123"
    assert candidate.method == "acroform"
    assert candidate.locator.char_span == (15, 22)
