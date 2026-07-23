from studio.rvc_native import status


def test_runtime_status_reports_missing_models(monkeypatch):
    status.runtime_status.cache_clear()
    monkeypatch.setattr(status.importlib.util, "find_spec", lambda _name: object())
    monkeypatch.setattr(status, "ready", lambda _item: False)

    result = status.runtime_status()

    assert result["installed"] is False
    assert result["kind"] == "rvc-native"
    assert "model asset: contentvec" in result["missing"]
    status.runtime_status.cache_clear()


def test_runtime_status_accepts_complete_native_runtime(monkeypatch):
    status.runtime_status.cache_clear()
    monkeypatch.setattr(status.importlib.util, "find_spec", lambda _name: object())
    monkeypatch.setattr(status, "ready", lambda _item: True)

    result = status.runtime_status()

    assert result["installed"] is True
    assert result["missing"] == []
    status.runtime_status.cache_clear()
