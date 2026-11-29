"""List NAICS prefixes in decreasing specificity."""

import re


def naics_fallback_chain(code: str) -> list[str]:
    if re.fullmatch(r"[0-9]{2,6}", code) is None:
        raise ValueError("NAICS code must have two to six digits")
    return [code[:length] for length in range(len(code), 1, -1)]
