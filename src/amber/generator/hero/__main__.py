"""CLI entrypoint (`python -m amber.generator.hero`) without pre-importing submodules."""

from __future__ import annotations

from amber.generator.hero.syn_dc1_gen import main

if __name__ == "__main__":
    raise SystemExit(main())
