"""Deterministic pre-qualification document renderers (DOC3-PQ §P.10)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from amber.generator.render import Block, render_blocks, render_typst

__all__ = [
    "render_adversarial_pq_pdf",
    "render_bond_letter_pdf",
    "render_coi_pdf",
    "render_emr_worksheet_pdf",
    "render_osha300a_pdf",
]


def _kv_typst(title: str, rows: Sequence[tuple[str, str]]) -> bytes:
    inputs: dict[str, str] = {"title": title}
    body: list[str] = ["#set text(ligatures: false)", '= #sys.inputs.at("title")']
    for idx, (label, val) in enumerate(rows):
        lk = f"l{idx}"
        vk = f"v{idx}"
        inputs[lk] = label
        inputs[vk] = val
        body.append(f'#par[*#sys.inputs.at("{lk}")*: #sys.inputs.at("{vk}")]')
    return render_typst("\n\n".join(body) + "\n", inputs=inputs)


def render_coi_pdf(
    insured: str,
    coverages: Mapping[str, str],
    *,
    edition: str = "2016/03",
    producer: str = "Synthetic Brokerage LLC",
) -> bytes:
    """Render fictional Certificate of Liability Insurance without trademarked artwork."""
    rows: list[tuple[str, str]] = [
        ("Certificate Edition", edition),
        ("Producer", producer),
        ("Named Insured", insured),
        *sorted((k, v) for k, v in coverages.items()),
    ]
    return _kv_typst("Certificate of Insurance Summary", rows)


def render_emr_worksheet_pdf(
    insured: str,
    mod_by_year: Mapping[int, str],
    *,
    issuer: str = "Synthetic Workers Comp Rating Bureau",
) -> bytes:
    """Render fictional Experience Modification Worksheet PDF."""
    rows: list[tuple[str, str]] = [
        ("Rating Organization", issuer),
        ("Employer", insured),
        *[(f"Policy Year {yr}", val) for yr, val in sorted(mod_by_year.items())],
    ]
    return _kv_typst("Experience Modification Rating Worksheet", rows)


def render_bond_letter_pdf(
    principal: str,
    single_limit_usd: str,
    aggregate_limit_usd: str,
    *,
    letter_date: str,
    issuer_kind: str = "surety",
    issuer_name: str = "SYN Surety Bonding Corp",
) -> bytes:
    """Render surety or broker bonding capacity letter PDF."""
    return _kv_typst(
        "Bonding Capacity Verification",
        [
            ("Issuer", f"{issuer_name} ({issuer_kind})"),
            ("Principal", principal),
            ("Letter Date", letter_date),
            ("Single Project Limit", f"USD {single_limit_usd}"),
            ("Aggregate Program Limit", f"USD {aggregate_limit_usd}"),
        ],
    )


def render_osha300a_pdf(
    establishment: str,
    naics_code: str,
    *,
    year: int,
    hours_worked: int,
    recordable_cases: int,
    dart_cases: int,
) -> bytes:
    """Render synthetic OSHA 300A Summary of Work-Related Injuries and Illnesses."""
    return _kv_typst(
        f"Summary of Work-Related Injuries and Illnesses ({year})",
        [
            ("Establishment Name", establishment),
            ("NAICS Code", naics_code),
            ("Total Hours Worked", str(hours_worked)),
            ("Total Recordable Cases", str(recordable_cases)),
            ("DART Cases", str(dart_cases)),
        ],
    )


def render_adversarial_pq_pdf(
    visible_lines: Sequence[str],
    *,
    rotation: float = 0.0,
    hidden_line: str | None = None,
) -> bytes:
    """Render ReportLab PDF for rotated, micro-font, or overlaid alteration signals."""
    blocks = [
        Block(text=line, x=72.0, y=720.0 - 18.0 * i, font_size=10.0, rotation=rotation)
        for i, line in enumerate(visible_lines)
    ]
    if hidden_line:
        blocks.append(Block(text=hidden_line, x=72.0, y=720.0, font_size=0.5))
    return render_blocks([blocks])
