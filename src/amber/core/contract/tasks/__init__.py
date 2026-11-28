"""Per-specialist task and payload models, one module per folder (ruling R1).

Each module is owned by its specialist's track and lists its models in `__all__`;
`export.build_all()` discovers every module here. Inputs are StrictModel, outputs OpenModel.
"""

__all__: list[str] = []
