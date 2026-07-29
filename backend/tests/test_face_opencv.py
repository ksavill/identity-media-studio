import io

import pytest

from studio.engines import face_opencv


def test_model_root_prefers_environment(monkeypatch, tmp_path):
    configured = tmp_path / "opencv-models"
    monkeypatch.setenv("STUDIO_OPENCV_FACE_MODEL_DIR", str(configured))

    assert face_opencv.model_root({}) == configured.resolve()
    assert configured.is_dir()


def test_ensure_model_downloads_and_verifies_atomically(monkeypatch, tmp_path):
    content = b"pinned model bytes"
    digest = face_opencv.hashlib.sha256(content).hexdigest()
    monkeypatch.setattr(
        face_opencv.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: io.BytesIO(content),
    )

    model = face_opencv.ensure_model(
        root=tmp_path,
        filename="model.onnx",
        url="https://huggingface.co/opencv/model/resolve/main/model.onnx",
        expected_sha256=digest,
    )

    assert model.read_bytes() == content
    assert list(tmp_path.glob("*.download")) == []


def test_ensure_model_rejects_existing_checksum_mismatch(tmp_path):
    model = tmp_path / "model.onnx"
    model.write_bytes(b"unexpected")

    with pytest.raises(RuntimeError, match="model checksum mismatch"):
        face_opencv.ensure_model(
            root=tmp_path,
            filename=model.name,
            url="https://models.invalid/model.onnx",
            expected_sha256="0" * 64,
        )
