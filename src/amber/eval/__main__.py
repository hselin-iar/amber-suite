"""`python -m amber.eval {run,lock,prereg,scorecard}` (Makefile: eval, eval-sealed).

`run` refuses the sealed split unless `--i-know-this-is-sealed` and `--prereg-hash` equal to the
committed pre-registration are both given (only `make eval-sealed` passes them).
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import sys
from pathlib import Path
from typing import cast, get_args

from amber.eval import prereg, splits
from amber.eval.ablations import AblationUnsupported, RunConfig, get_ablation
from amber.eval.harness import EvalRun, QuotaPaused, load_scorers, run_eval
from amber.eval.scorecard import load_run, write_scorecard
from amber.generator.case import Split


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m amber.eval")
    sub = p.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="run a split and write the scorecard")
    run.add_argument("--split", required=True, choices=get_args(Split))
    run.add_argument("--specialist")
    run.add_argument("--ablation", action="append", default=None, help="A0 (default), A1 ... A9")
    run.add_argument("--mode", choices=("agentic", "pipeline"), default="agentic")
    run.add_argument("--profile", default="cloud")
    run.add_argument("--repeats", type=int, default=3)
    run.add_argument("--splits", type=Path, default=splits.SPLITS_PATH)
    run.add_argument("--plugin", action="append", default=[], help="module that registers runners")
    run.add_argument("--reports", type=Path, default=Path("reports"))
    run.add_argument("--i-know-this-is-sealed", dest="sealed_flag", action="store_true")
    run.add_argument("--prereg-hash")
    run.add_argument(
        "--checkpoint",
        type=Path,
        default=None,
        help="dev-only checkpoint directory to pause/resume incomplete repeats",
    )
    run.add_argument(
        "--expected-profile-hash",
        default=None,
        help="pinned deployment profile hash required with --checkpoint",
    )
    run.add_argument(
        "--execution-hash",
        default=None,
        help="pinned runner/prompt/rulepack hash required with --checkpoint",
    )
    lock = sub.add_parser("lock", help="record a split's case_set_hash")
    lock.add_argument("--split", required=True, choices=get_args(Split))
    lock.add_argument("--splits", type=Path, default=splits.SPLITS_PATH)
    pre = sub.add_parser("prereg", help="print or freeze the pre-registration hash")
    pre.add_argument("--freeze", action="store_true")
    card = sub.add_parser("scorecard", help="rebuild the scorecard from eval run folders")
    card.add_argument("runs", nargs="+", type=Path)
    card.add_argument("--reports", type=Path, default=Path("reports"))
    return p


def _run(args: argparse.Namespace) -> int:
    split = cast(Split, args.split)
    access = None
    if split == "sealed":
        access = splits.sealed_access(explicit_flag=args.sealed_flag, prereg_hash=args.prereg_hash)
    for module in args.plugin:
        importlib.import_module(module)
    load_scorers()
    cases, digest = splits.materialise(
        split, access=access, specialist=args.specialist, config_path=args.splits
    )
    runs: list[EvalRun] = []
    for ablation_id in args.ablation or ["A0"]:
        ablation = get_ablation(ablation_id)
        config = ablation.apply(
            RunConfig(mode=args.mode, profile=args.profile, ablation=ablation_id)
        )
        runs.append(
            asyncio.run(
                run_eval(
                    cases,
                    split=split,
                    case_set_hash=digest,
                    config=config,
                    repeats=args.repeats,
                    reports=args.reports,
                    checkpoint=args.checkpoint,
                    expected_profile_hash=args.expected_profile_hash,
                    execution_hash=args.execution_hash,
                )
            )
        )
    md, js = write_scorecard(runs, args.reports)
    for run in runs:
        print(f"eval run {run.manifest.eval_run_id}: {len(run.results)} results -> {run.out_dir}")
    print(f"scorecard: {md} {js}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.cmd == "run":
            return _run(args)
        if args.cmd == "lock":
            print(splits.lock_split(cast(Split, args.split), config_path=args.splits))
            return 0
        if args.cmd == "prereg":
            print(prereg.freeze() if args.freeze else prereg.current_hash())
            return 0
        md, js = write_scorecard([load_run(d) for d in args.runs], args.reports)
        print(f"scorecard: {md} {js}")
        return 0
    except QuotaPaused as exc:
        print(
            f"amber.eval: quota pause: {exc} (re-run with the same --checkpoint to resume)",
            file=sys.stderr,
        )
        return 4
    except AblationUnsupported as exc:
        print(f"amber.eval: ablation not run: {exc}", file=sys.stderr)
        return 3
    except (splits.SealedSplitRefused, splits.SplitDrift, LookupError, ValueError) as exc:
        print(f"amber.eval: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
