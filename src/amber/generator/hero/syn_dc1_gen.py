"""Compose the SYN-DC1-GEN hero procurement package (DOC1 F15, DOC3 §3.11, DOC4 A14).

SYN-DC1-GEN models four 2,000 kW standby diesel generator sets (OFCI) under UFGS 26 32 15
and 01 33 00. One command deterministically regenerates all synthetic documents, requests,
and answer keys across specialist families, carrying explicit `(synthetic, generator_version, seed)`
provenance in every case file and `hero_manifest.json`.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from amber.core.contract.base import OpenModel, SpecialistId, StrictModel
from amber.generator.case import Provenance, Split, canonical_bytes, write_case
from amber.generator.families import get_family, load_families

__all__ = [
    "HERO_COMPONENTS",
    "HERO_GENERATOR_VERSION",
    "HERO_PACKAGE_ID",
    "HERO_SEED",
    "HERO_UFGS_SECTIONS",
    "HeroCaseEntry",
    "HeroComponentSpec",
    "HeroDocumentEntry",
    "HeroManifest",
    "HeroProvenance",
    "generate_hero_package",
    "main",
]

HERO_PACKAGE_ID: Final[str] = "SYN-DC1-GEN"
HERO_DESCRIPTION: Final[str] = (
    "Four 2,000 kW standby diesel generator sets (OFCI), UFGS 26 32 15 and 01 33 00"
)
HERO_GENERATOR_VERSION: Final[str] = "1.0.0"
HERO_SEED: Final[int] = 2026
HERO_UFGS_SECTIONS: Final[tuple[str, ...]] = ("26 32 15", "01 33 00")


@dataclass(frozen=True, slots=True)
class HeroComponentSpec:
    role: str
    family_name: str
    seed_offset: int = 0


HERO_COMPONENTS: Final[tuple[HeroComponentSpec, ...]] = (
    HeroComponentSpec(role="bids", family_name="bid_leveling.genset_dealer_quote"),
    HeroComponentSpec(role="compliance", family_name="compliance.hero_compliance"),
    HeroComponentSpec(role="lead_time", family_name="lead_time.f1_clean_quote"),
    HeroComponentSpec(role="schedule", family_name="schedule_risk.procurement_assess"),
    HeroComponentSpec(role="prequal", family_name="prequal.safety"),
)


class HeroProvenance(StrictModel):
    synthetic: Literal[True] = True
    package_id: str
    generator: str
    generator_version: str
    seed: int
    split: Literal["dev", "adversarial", "ood"]


class HeroDocumentEntry(OpenModel):
    document_id: str
    file_name: str
    media_type: str
    sha256: str


class HeroCaseEntry(OpenModel):
    role: str
    specialist: SpecialistId
    family: str
    case_id: str
    tool: str
    dir_rel: str
    provenance: Provenance
    case_sha256: str
    request_sha256: str
    key_sha256: str
    documents: list[HeroDocumentEntry]


class HeroManifest(OpenModel):
    package_id: str
    description: str
    ufgs_sections: list[str]
    provenance: HeroProvenance
    cases: list[HeroCaseEntry]


def _sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def generate_hero_package(
    out_dir: Path,
    *,
    seed: int = HERO_SEED,
    split: Split = "dev",
) -> HeroManifest:
    """Regenerate every file in SYN-DC1-GEN under `out_dir` from `seed` and write the manifest."""
    if split == "sealed":
        raise ValueError("SYN-DC1-GEN hero package never writes or reads the sealed split")
    load_families()
    out_dir.mkdir(parents=True, exist_ok=True)
    entries: list[HeroCaseEntry] = []

    for spec in HERO_COMPONENTS:
        family = get_family(spec.family_name)
        params = family.params_model.model_validate({"split": split})
        case = family.generate(seed + spec.seed_offset, params)
        target_dir = out_dir / case.split / case.case_id
        if target_dir.exists():
            shutil.rmtree(target_dir)
        written_dir = write_case(case, out_dir)
        entries.append(
            HeroCaseEntry(
                role=spec.role,
                specialist=case.specialist,
                family=case.family,
                case_id=case.case_id,
                tool=case.tool,
                dir_rel=written_dir.relative_to(out_dir).as_posix(),
                provenance=case.provenance,
                case_sha256=_sha256_file(written_dir / "case.json"),
                request_sha256=_sha256_file(written_dir / "request.json"),
                key_sha256=_sha256_file(written_dir / "key.json"),
                documents=[
                    HeroDocumentEntry(
                        document_id=doc.document_id,
                        file_name=doc.file_name,
                        media_type=doc.media_type,
                        sha256=_sha256_file(written_dir / "documents" / doc.file_name),
                    )
                    for doc in case.documents
                ],
            )
        )

    manifest = HeroManifest(
        package_id=HERO_PACKAGE_ID,
        description=HERO_DESCRIPTION,
        ufgs_sections=list(HERO_UFGS_SECTIONS),
        provenance=HeroProvenance(
            package_id=HERO_PACKAGE_ID,
            generator="amber.generator.hero.syn_dc1_gen",
            generator_version=HERO_GENERATOR_VERSION,
            seed=seed,
            split=split,
        ),
        cases=entries,
    )
    (out_dir / "hero_manifest.json").write_bytes(canonical_bytes(manifest.model_dump(mode="json")))
    return manifest


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m amber.generator.hero.syn_dc1_gen")
    p.add_argument("--out", type=Path, default=Path("fixtures/hero"), help="hero package directory")
    p.add_argument("--seed", type=int, default=HERO_SEED, help="deterministic seed")
    p.add_argument(
        "--split",
        default="dev",
        choices=["dev", "adversarial", "ood"],
        help="non-sealed split for generated cases",
    )
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    manifest = generate_hero_package(args.out, seed=args.seed, split=args.split)
    print(f"{manifest.package_id} ({len(manifest.cases)} specialist cases) -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
