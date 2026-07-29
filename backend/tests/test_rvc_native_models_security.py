import pytest

from studio.rvc_native import models


def test_native_model_installer_rejects_unapproved_download_origin(tmp_path, monkeypatch):
    item = models.ModelFile(
        key="untrusted",
        relative_path="model.bin",
        sha256="0" * 64,
        size_class="inference",
    )
    monkeypatch.setattr(models, "BASE_URL", "file:///etc")

    with pytest.raises(ValueError, match="approved HTTPS repository"):
        models.install(item, tmp_path)
