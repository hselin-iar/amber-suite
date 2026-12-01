import re
from difflib import SequenceMatcher
from typing import Literal

from amber.core.contract.tasks.compliance import StrictModel
from amber.specialists.compliance.models import Identity


class IdentityResult(StrictModel):
    result: Literal["same", "different", "undetermined"]
    field: Literal["maker", "model", "options", "serial"] | None = None
    similarity: int | None = None


def normalize(value: str) -> str:
    normalized = value.upper().strip()
    token = re.sub(r"[\s.\-]", "", normalized)
    if any(character.isdigit() for character in token):
        token = token.replace("O", "0").replace("L", "1")
    return token


def compare(a: Identity, b: Identity, *, ratio_min: int) -> IdentityResult:
    if not 0 <= ratio_min <= 100:
        raise ValueError("ratio_min must be between 0 and 100")
    if a.model and b.model and normalize(a.model) != normalize(b.model):
        return IdentityResult(
            result="different",
            field="model",
            similarity=_token_set_ratio(a.model, b.model),
        )
    if a.serial and b.serial and _normalize_text(a.serial) != _normalize_text(b.serial):
        return IdentityResult(result="different", field="serial", similarity=0)
    if a.maker and b.maker:
        similarity = _token_set_ratio(a.maker, b.maker)
        if similarity < ratio_min:
            return IdentityResult(result="different", field="maker", similarity=similarity)
    elif a.maker != b.maker:
        return IdentityResult(result="undetermined", field="maker")
    if a.options and b.options:
        similarity = _token_set_ratio(" ".join(a.options), " ".join(b.options))
        if similarity < ratio_min:
            return IdentityResult(result="different", field="options", similarity=similarity)
    elif a.options != b.options and (a.options or b.options):
        return IdentityResult(result="undetermined", field="options")
    if not a.model or not b.model:
        return IdentityResult(result="undetermined", field="model")
    return IdentityResult(result="same")


def _token_set_ratio(left: str, right: str) -> int:
    left_set = set(re.findall(r"\w+", left.casefold()))
    right_set = set(re.findall(r"\w+", right.casefold()))
    if not left_set and not right_set:
        return 100
    intersection = sorted(left_set & right_set)
    left_text = " ".join([*intersection, *sorted(left_set - right_set)])
    right_text = " ".join([*intersection, *sorted(right_set - left_set)])
    common_text = " ".join(intersection)
    return max(
        round(100 * SequenceMatcher(None, left_text, right_text).ratio()),
        round(100 * SequenceMatcher(None, common_text, left_text).ratio()),
        round(100 * SequenceMatcher(None, common_text, right_text).ratio()),
    )


def _normalize_text(value: str) -> str:
    return re.sub(r"[\s.\-]", "", value.upper().strip())
