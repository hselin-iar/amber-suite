"""Eval runner for the toy specialist (DOC4 A9 framework self-test).

Loaded with `--plugin tests.integration.eval.toy_plugin` (`make eval SPLIT=dev TOY=1`). It feeds
the case's documents to the toy specialist's fake reader and runs it in the configured mode.
"""

from __future__ import annotations

from amber.eval.ablations import AblationUnsupported, RunConfig
from amber.eval.harness import RunOutput, register_runner
from amber.eval.results import LatencySample
from amber.generator.case import Case
from amber.generator.families.toy.rated_value import TOY_SPECIALIST
from tests.integration.toy.toy import SCOPE_A, SCOPE_B, TOY_TOOL, ToySpecialist, make_context

SCOPES = (SCOPE_A, SCOPE_B)


async def toy_runner(case: Case, config: RunConfig, repeat: int) -> RunOutput:
    if config.flags or config.profile != "cloud":
        raise AblationUnsupported(f"toy runner supports A0/A9 only, not {config.ablation}")
    texts = {
        d.document_id: (SCOPES[i % 2], d.content.decode())
        for i, d in enumerate(sorted(case.documents, key=lambda d: d.document_id))
    }
    h = make_context(dict(case.request["task"]), mode=config.mode, texts=texts)
    envelope = await ToySpecialist().run(TOY_TOOL, h.ctx.request, h.ctx)
    return RunOutput(
        envelope=envelope,
        latency=LatencySample(per_llm_call_ms=[], specialist_run_ms=envelope.run.duration_ms),
    )


register_runner(TOY_SPECIALIST, toy_runner)
