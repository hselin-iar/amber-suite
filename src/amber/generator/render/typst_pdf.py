"""Typst -> PDF. Byte-stable: no document date, fixed clock, embedded fonts only."""

from __future__ import annotations

import re
from collections.abc import Mapping

__all__ = ["render_typst"]

_PACKAGE_IMPORT = re.compile(r"""["']@[\w-]+/""")
_PRELUDE = "#set document(date: none)\n"


def render_typst(source: str, *, inputs: Mapping[str, str] | None = None) -> bytes:
    """Compile Typst `source` to PDF; `inputs` are readable as `sys.inputs`.

    `date: none` keeps the creation date out of the metadata, `timestamp=0` pins
    `datetime.today()`, and system fonts are ignored so output does not depend on the machine.
    Typst's PDF `/ID` is derived from the content. Package imports are refused: they download.
    """
    if _PACKAGE_IMPORT.search(source):
        raise ValueError("typst package imports fetch from the network; inline the template")
    import typst

    return typst.compile(
        (_PRELUDE + source).encode(),
        ignore_system_fonts=True,
        sys_inputs=dict(inputs or {}),
        timestamp=0,
    )
