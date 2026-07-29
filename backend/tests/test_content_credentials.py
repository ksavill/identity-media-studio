import json
from pathlib import Path

import pytest

from studio.core.config import Settings
from studio.services import content_credentials


def _settings(tmp_path: Path, **overrides) -> Settings:
    certificate = tmp_path / "cert.pem"
    key = tmp_path / "key.pem"
    certificate.write_text("certificate", encoding="utf-8")
    key.write_text("key", encoding="utf-8")
    return Settings(
        _env_file=None,
        c2pa_mode="c2patool",
        c2pa_signing_certificate=certificate,
        c2pa_signing_key=key,
        **overrides,
    )


async def test_c2pa_embedding_validates_and_exposes_only_public_claim(monkeypatch, tmp_path):
    source = tmp_path / "output.jpg"
    source.write_bytes(b"unsigned-image")
    calls = []

    async def fake_run(settings, args):
        calls.append(args)
        if "--output" in args:
            output = Path(args[args.index("--output") + 1])
            output.write_bytes(source.read_bytes() + b"-signed")
            return b"{}"
        return json.dumps(
            {
                "active_manifest": "urn:c2pa:test",
                "validation_status": [],
            }
        ).encode()

    monkeypatch.setattr(content_credentials, "_run_tool", fake_run)
    internal = {
        "schema": "identity-media-studio.face-replacement.v1",
        "source": {"identity_id": "sensitive-source"},
        "target": {"identity_id": "sensitive-target"},
        "synthetic_media": True,
        "disclosure": "AI-assisted identity replacement",
    }
    result = await content_credentials.embed_and_verify(
        source,
        internal_manifest=internal,
        settings=_settings(tmp_path),
        work_dir=tmp_path / "credentials",
    )
    assert result.path.read_bytes().endswith(b"-signed")
    assert result.metadata["validated"] is True
    assert result.metadata["active_manifest"] == "urn:c2pa:test"
    definition_path = Path(calls[0][calls[0].index("--manifest") + 1])
    definition = json.loads(definition_path.read_text("utf-8"))
    serialized = json.dumps(definition)
    assert "sensitive-source" not in serialized
    assert "sensitive-target" not in serialized
    public = definition["assertions"][0]["data"]
    assert public["synthetic_media"] is True
    assert public["disclosure"] == "AI-assisted identity replacement"


async def test_c2pa_validation_failure_removes_untrusted_output(monkeypatch, tmp_path):
    source = tmp_path / "output.mp4"
    source.write_bytes(b"unsigned-video")
    trust = tmp_path / "anchors.pem"
    trust.write_text("anchor", encoding="utf-8")

    async def fake_run(settings, args):
        if "--output" in args:
            Path(args[args.index("--output") + 1]).write_bytes(b"signed")
            return b"{}"
        return json.dumps(
            {
                "active_manifest": "urn:c2pa:test",
                "validation_status": [{"code": "signingCredential.untrusted"}],
            }
        ).encode()

    monkeypatch.setattr(content_credentials, "_run_tool", fake_run)
    with pytest.raises(
        content_credentials.ContentCredentialError,
        match=r"signingCredential\.untrusted",
    ):
        await content_credentials.embed_and_verify(
            source,
            internal_manifest={"schema": "test"},
            settings=_settings(tmp_path, c2pa_trust_anchors=trust),
            work_dir=tmp_path / "credentials",
        )
    assert not (tmp_path / "credentials" / "output.content-credential.mp4").exists()


async def test_c2pa_disabled_leaves_output_unchanged(tmp_path):
    source = tmp_path / "output.jpg"
    source.write_bytes(b"plain")
    result = await content_credentials.embed_and_verify(
        source,
        internal_manifest={"schema": "test"},
        settings=Settings(_env_file=None, c2pa_mode="disabled"),
        work_dir=tmp_path / "credentials",
    )
    assert result.path == source
    assert result.metadata is None
