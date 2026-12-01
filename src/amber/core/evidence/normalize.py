"""Quote normalisation (DOC3-overall §3.3): NFKC, whitespace, ligatures, hyphenation, minus.

`normalize_quote` is the one canonical form both `cite()` and verifier V2 compare in. It never
changes a digit, a decimal separator or a sign other than mapping the unicode minus family to
ASCII '-', so a normalised number is still the number that was printed.
"""

from __future__ import annotations

import re
import unicodedata

__all__ = ["bounded_find", "normalize_prose", "normalize_quote"]

_MINUS = dict.fromkeys(map(ord, "\u2212\u2012\u2013\u2010\u2011\ufe63\uff0d"), "-")
"""Unicode minus, figure dash, en dash, hyphen, non-breaking hyphen, small/fullwidth minus."""
_QUOTES = {
    ord("\u2018"): "'",
    ord("\u2019"): "'",
    ord("\u201a"): "'",
    ord("\u201c"): '"',
    ord("\u201d"): '"',
    ord("\u201e"): '"',
}
_SOFT_HYPHEN = "­"
_LINE_BREAK_HYPHEN = re.compile(r"(?<=[^\W\d_])-[ \t]*\n[ \t]*(?=[^\W\d_])")
"""A hyphen at a line end between two letters: a typesetting break, joined. Digits are never
joined (a range like '10-\n20' keeps its hyphen)."""
_WS = re.compile(r"\s+")


def _keeps_digit_meaning(ch: str) -> bool:
    """Superscript, subscript and vulgar-fraction characters: NFKC would turn 10\u2076 into
    106 and \u00bd into 1\u20442, changing a number, so they are kept as printed."""
    return unicodedata.decomposition(ch).startswith(("<super>", "<sub>", "<fraction>"))


def _nfkc(text: str) -> str:
    out: list[str] = []
    run: list[str] = []
    for ch in text:
        if _keeps_digit_meaning(ch):
            out.append(unicodedata.normalize("NFKC", "".join(run)))
            run = []
            out.append(ch)
        else:
            run.append(ch)
    out.append(unicodedata.normalize("NFKC", "".join(run)))
    return "".join(out)


def normalize_quote(text: str) -> str:
    """Canonical comparison form for a quote. Case is kept; numbers are untouched."""
    text = _nfkc(text)  # ligatures (\ufb01 -> fi), fullwidth, nbsp; super/sub digits kept
    text = text.replace(_SOFT_HYPHEN, "")
    text = _LINE_BREAK_HYPHEN.sub("", text)
    text = text.translate(_MINUS).translate(_QUOTES)
    return _WS.sub(" ", text).strip()


def normalize_prose(text: str) -> str:
    """`normalize_quote` plus casefold, for fuzzy prose comparison only (never numbers)."""
    return normalize_quote(text).casefold()


_NUM_CHARS = frozenset("0123456789.,")
_SIGNS = frozenset("-+")


def _left_ok(first: str, left: str) -> bool:
    if left == "":
        return True
    if first.isalnum() and left.isalnum():
        return False  # mid-word / mid-number
    if (first.isdigit() or first in _NUM_CHARS) and (left in _NUM_CHARS or left in _SIGNS):
        return False  # ".5" out of "11.5", "5" out of "-5", "234" out of "1,234"
    return not (first in _SIGNS and left.isdigit())  # "-20" out of "10-20"


def _right_ok(last: str, right: str, after: str) -> bool:
    if right == "":
        return True
    if last.isalnum() and right.isalnum():
        return False  # "kV" out of "kVA", "15" out of "150"
    if last in _NUM_CHARS and right.isdigit():
        return False  # "11." out of "11.50"
    return not (last.isdigit() and right in ".," and after.isdigit())  # "15" out of "15.5"


def bounded_find(needle: str, haystack: str) -> int:
    """Index of `needle` in `haystack` where it starts and ends on token boundaries, else -1.

    Both are compared as given (normalise first). A match may not start or end inside a word
    or a number, whatever character the quote starts or ends with: "5 s" is not found in
    "15 s", "1.5" not in "11.50", ".5 s" not in "11.5 s", "11." not in "11.50", "15" not in
    "15.5", "kV" not in "kVA", "5 mm" not in "-5 mm"; "15 s." is found in "15 s. Next".
    """
    if not needle:
        return -1
    start = haystack.find(needle)
    while start >= 0:
        end = start + len(needle)
        left = haystack[start - 1] if start > 0 else ""
        right = haystack[end] if end < len(haystack) else ""
        after = haystack[end + 1] if end + 1 < len(haystack) else ""
        if _left_ok(needle[0], left) and _right_ok(needle[-1], right, after):
            return start
        start = haystack.find(needle, start + 1)
    return -1
