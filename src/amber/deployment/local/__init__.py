"""Local serving (DOC3-private_deployment §P.3.11): `serving.py` (llm readiness, registry facts,
PD-13 health, PD-14 weights) and `checker_service.py` (the standalone `checker` HTTP service,
run as a file in its own image; it imports nothing from `amber`)."""

__all__: list[str] = []
