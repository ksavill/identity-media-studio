from studio.engines.face_insight import model_root


def test_insightface_model_root_prefers_request_then_persistent_environment(
    monkeypatch,
    tmp_path,
):
    environment_root = tmp_path / "environment-models"
    request_root = tmp_path / "request-models"
    monkeypatch.setenv("STUDIO_INSIGHTFACE_MODEL_DIR", str(environment_root))

    assert model_root({}) == environment_root.resolve()
    assert environment_root.is_dir()
    assert model_root({"model_root": str(request_root)}) == request_root.resolve()
    assert request_root.is_dir()
