"""Production registry boundaries."""

from studio.engines.registry import build_default_registry


def test_production_registry_contains_no_test_doubles():
    engine_ids = {engine.id for engine in build_default_registry().all()}
    assert engine_ids
    assert not any(engine_id.startswith("stub-") for engine_id in engine_ids)
