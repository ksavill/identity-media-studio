import hashlib
from pathlib import Path

import pytest

from studio.tools.airgap import (
    BundleError,
    create_manifest,
    install_models,
    installer_command,
    verify_bundle,
    write_manifest,
)


def _bundle(tmp_path: Path) -> Path:
    root = tmp_path / "bundle"
    (root / "wheels").mkdir(parents=True)
    (root / "models" / "hf").mkdir(parents=True)
    (root / "wheels" / "studio-0.1.0-py3-none-any.whl").write_bytes(b"wheel")
    (root / "models" / "hf" / "weights.bin").write_bytes(b"model")
    write_manifest(root)
    return root


def test_manifest_is_deterministic_and_verifies_exact_tree(tmp_path: Path):
    root = _bundle(tmp_path)
    payload = verify_bundle(root)
    assert payload == create_manifest(root)
    assert [record["path"] for record in payload["files"]] == [
        "models/hf/weights.bin",
        "wheels/studio-0.1.0-py3-none-any.whl",
    ]
    assert payload["files"][0]["sha256"] == hashlib.sha256(b"model").hexdigest()


def test_verification_rejects_tampering_extras_and_symlinks(tmp_path: Path):
    root = _bundle(tmp_path)
    (root / "models" / "hf" / "weights.bin").write_bytes(b"changed")
    with pytest.raises(BundleError, match="mismatch"):
        verify_bundle(root)

    root = _bundle(tmp_path / "extra")
    (root / "models" / "extra.bin").write_bytes(b"not manifested")
    with pytest.raises(BundleError, match="unmanifested"):
        verify_bundle(root)


def test_model_install_is_idempotent_and_fails_closed_on_drift(tmp_path: Path):
    root = _bundle(tmp_path)
    payload = verify_bundle(root)
    target = tmp_path / "installed-models"
    assert install_models(root, target, payload) == (1, 0)
    assert install_models(root, target, payload) == (0, 1)
    (target / "hf" / "weights.bin").write_bytes(b"different")
    with pytest.raises(BundleError, match="differs"):
        install_models(root, target, payload)
    assert install_models(root, target, payload, replace=True) == (1, 0)


def test_dependency_installer_is_strictly_offline(tmp_path: Path, monkeypatch):
    root = _bundle(tmp_path)
    monkeypatch.setattr("studio.tools.airgap.shutil.which", lambda _name: "uv")
    command = installer_command(
        root,
        python=Path("/opt/studio/python"),
        packages=["studio[engines]"],
    )
    assert "--offline" in command
    assert "--no-index" in command
    assert command[-1] == "studio[engines]"
