from datetime import datetime, timezone

from amber.core.fetch.registry_energystar import RegistryRecordView, query_snapshot


def test_registry_snapshot():
    row = RegistryRecordView(record_id="test", brand="Fixture", model_number="UPS-A",
                             fields={"efficiency": 0.98}, content_hash="fixture",
                             retrieved_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert query_snapshot([row], {"brand": "fixture", "model_number": "ups-a"}) == [row]
    assert query_snapshot([row], {"model_number": "UPS"}) == []
