"""RC-19 / RC-20 (`rules/second_signal.py`) and the checker client over the fake checker."""

from __future__ import annotations

import pytest

from amber.core.contract.registries import ErrorCode
from amber.core.llm import EgressDenied
from amber.specialists.reviewer.checker import check_claims
from amber.specialists.reviewer.rules import second_signal
from tests.fakes.checker import FakeChecker
from tests.integration.reviewer.rv_model_harness import EvidenceFindings, gateway_over, make_ctx


@pytest.mark.parametrize(
    ("sentences", "table_only", "tokens", "limit", "expected"),
    [
        (["a claim."], False, 10, None, None),
        (["a claim."], True, 10, None, "table_only"),
        (None, False, 10, None, "not_atomizable"),
        ([], False, 10, None, "not_atomizable"),
        (["a claim."], False, 500, 400, "span_over_limit"),
        (["a claim."], False, 500, None, None),  # no signed limit: length never skips
    ],
)
def test_skip_rules(
    sentences: list[str] | None,
    table_only: bool,
    tokens: int,
    limit: int | None,
    expected: str | None,
) -> None:
    got = second_signal.skip_reason(
        sentences, table_only=table_only, span_tokens=tokens, max_span_tokens=limit
    )
    assert got == expected


def test_combine_and_disagree() -> None:
    assert second_signal.combine(["supported", "supported"]) == "supported"
    assert second_signal.combine(["supported", "unsupported"]) == "unsupported"
    assert second_signal.combine(["supported", "n/a"]) == "n/a"
    assert second_signal.combine([]) == "n/a"
    assert second_signal.disagrees("supported", "unsupported")
    assert second_signal.disagrees("not_supported", "supported")
    assert not second_signal.disagrees("not_supported", "unsupported")
    assert not second_signal.disagrees("supported", "n/a")
    assert not second_signal.disagrees("cannot_assess", "supported")


def _ctx(checker: FakeChecker):  # type: ignore[no-untyped-def]
    return make_ctx(
        EvidenceFindings(),
        {"target_finding_ids": []},
        tool="reviewer.review_findings",
        mode="pipeline",
        llm=gateway_over(checker.transport(), "cloud"),
    )


@pytest.mark.asyncio
async def test_client_checks_each_sentence_up_to_the_cap() -> None:
    checker = FakeChecker()
    run = await check_claims(
        ["Lead time 14 weeks.", "Rated 480 V.", "Third.", "Fourth."],
        "Lead time 14 weeks ARO. Rated 480 V.",
        _ctx(checker),
        max_calls=3,
    )
    assert run.calls == 3
    assert len(checker.requests) == 3
    assert run.label == "n/a"  # a fourth sentence was left unchecked
    assert run.checker_id == "minicheck-flan-t5-large"
    assert run.family == "t5"


@pytest.mark.asyncio
async def test_client_labels_supported_and_unsupported() -> None:
    checker = FakeChecker()
    ok = await check_claims(
        ["Lead time 14 weeks."], "Lead time 14 weeks ARO", _ctx(checker), max_calls=3
    )
    assert (ok.label, ok.raw_score) == ("supported", 1.0)
    bad = await check_claims(
        ["Lead time 9 weeks."], "Lead time 14 weeks ARO", _ctx(checker), max_calls=3
    )
    assert bad.label == "unsupported"


@pytest.mark.asyncio
async def test_checker_down_is_n_a_not_an_error() -> None:
    run = await check_claims(["x."], "x", _ctx(FakeChecker(down=True)), max_calls=3)
    assert (run.label, run.reason, run.error) == ("n/a", "checker_down", None)


@pytest.mark.asyncio
async def test_egress_denied_is_n_a_with_a_non_blocking_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = _ctx(FakeChecker())

    async def deny(*a: object, **kw: object) -> object:
        raise EgressDenied("blocked by manifest", role="checker")

    monkeypatch.setattr(ctx.llm, "check", deny)
    run = await check_claims(["x."], "x", ctx, max_calls=3)
    assert (run.label, run.reason) == ("n/a", "egress_denied")
    assert run.error is not None
    assert run.error.code == ErrorCode.EGRESS_DENIED
    assert run.error.retryable is False
