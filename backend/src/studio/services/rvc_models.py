"""Import user-uploaded RVC weights into Studio-owned storage.

No server-side source directories are discovered or retained. The API stages explicit
uploads, this service validates them with Studio's native runtime, and the resulting
profile references only content-addressed ``local://`` assets.
"""

import asyncio
import hashlib
import json
import re
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import Asset, AssetKind, AuditEvent, VoiceProfile, VoiceProfileStatus
from studio.rvc_native.checkpoint import CheckpointInfo, load_checkpoint
from studio.services import assets as assets_svc
from studio.services import identities as identities_svc
from studio.storage import Storage
from studio.storage.local import sha256_file

EXPORT_SCHEMA = "identity-media-studio.rvc-model-bundle.v1"
RVC_ENGINE_IDS = frozenset({"rvc-native", "rvc-applio"})
_PORTABLE_ARTIFACT_KEYS = (
    "rvc_source",
    "rvc_epochs",
    "rvc_dataset_seconds",
    "rvc_training_plan_hash",
    "rvc_training_sample_count",
    "rvc_training_average_quality",
    "rvc_training_scorer_version",
    "rvc_sample_rate",
)


class RvcModelExportError(ValueError):
    """The selected profile cannot be exported as a verified RVC bundle."""


def validate_model_files(model_path: Path, index_path: Path | None) -> CheckpointInfo:
    """Validate model structure without allowing arbitrary pickle globals."""
    try:
        _, info = load_checkpoint(model_path)
        if index_path is not None:
            import faiss

            index = faiss.read_index(str(index_path))
            expected_dimension = 768 if info.version == "v2" else 256
            if index.d != expected_dimension:
                raise ValueError(
                    f"retrieval index dimension {index.d} does not match "
                    f"{info.version} checkpoint dimension {expected_dimension}"
                )
            if index.ntotal <= 0:
                raise ValueError("retrieval index contains no vectors")
        return info
    except (RuntimeError, ValueError):
        raise
    except Exception as exc:
        raise ValueError(f"invalid RVC upload: {exc}") from None


async def _resolve_export_artifact(
    session: AsyncSession,
    storage: Storage,
    *,
    uri: str,
    declared_sha256: str | None,
    role: str,
) -> tuple[Asset | None, Path, str, int]:
    asset = (
        (
            await session.execute(
                sa.select(Asset)
                .where(Asset.kind == AssetKind.VOICE_MODEL, Asset.uri == uri)
                .order_by(Asset.created_at.desc())
                .limit(1)
            )
        )
        .scalars()
        .first()
    )
    try:
        path = await asyncio.to_thread(storage.path_for, uri)
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        raise RvcModelExportError(f"{role} artifact is unavailable: {exc}") from None
    digest = await asyncio.to_thread(sha256_file, path)
    size = path.stat().st_size
    expected = declared_sha256 or (asset.sha256 if asset is not None else None)
    if expected is not None and digest != expected:
        raise RvcModelExportError(f"{role} artifact failed its SHA-256 integrity check")
    if asset is not None:
        if digest != asset.sha256:
            raise RvcModelExportError(f"{role} asset record has an invalid SHA-256 digest")
        if size != asset.size_bytes:
            raise RvcModelExportError(f"{role} asset record has an invalid byte size")
    return asset, path, digest, size


def export_filename(profile_name: str) -> str:
    """Return a filesystem-neutral download name without trusting profile text as a path."""
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", profile_name.strip()).strip(".-_")
    return f"{(stem or 'rvc-model')[:120]}.rvc.zip"


def _portable_original_name(asset: Asset | None) -> str | None:
    if asset is None or not asset.meta.get("original_name"):
        return None
    return re.split(r"[/\\]", str(asset.meta["original_name"]))[-1] or None


async def export_model_bundle(
    session: AsyncSession,
    storage: Storage,
    *,
    profile: VoiceProfile,
    destination: Path,
) -> dict:
    """Write a portable, integrity-verifiable RVC model bundle."""
    artifacts = profile.artifacts if isinstance(profile.artifacts, dict) else {}
    if profile.engine_id not in RVC_ENGINE_IDS or not artifacts.get("rvc_model_uri"):
        raise RvcModelExportError("voice profile does not contain an exportable RVC model")

    model_asset, model_path, model_sha256, model_size = await _resolve_export_artifact(
        session,
        storage,
        uri=str(artifacts["rvc_model_uri"]),
        declared_sha256=artifacts.get("rvc_model_sha256"),
        role="RVC weight",
    )
    index_uri = artifacts.get("rvc_index_uri")
    index_asset: Asset | None = None
    index_path: Path | None = None
    index_sha256: str | None = None
    index_size: int | None = None
    if index_uri:
        index_asset, index_path, index_sha256, index_size = await _resolve_export_artifact(
            session,
            storage,
            uri=str(index_uri),
            declared_sha256=artifacts.get("rvc_index_sha256"),
            role="RVC retrieval index",
        )

    try:
        info = await asyncio.to_thread(validate_model_files, model_path, index_path)
    except (RuntimeError, ValueError) as exc:
        raise RvcModelExportError(f"stored RVC model is invalid: {exc}") from None
    if not isinstance(info, CheckpointInfo):
        raise RvcModelExportError("stored RVC model inspection returned no compatibility data")

    files = [
        {
            "role": "rvc_weight",
            "path": "model/model.pth",
            "sha256": model_sha256,
            "size_bytes": model_size,
            "original_name": _portable_original_name(model_asset),
        }
    ]
    if index_path is not None and index_sha256 is not None and index_size is not None:
        files.append(
            {
                "role": "rvc_index",
                "path": "index/model.index",
                "sha256": index_sha256,
                "size_bytes": index_size,
                "original_name": _portable_original_name(index_asset),
            }
        )
    manifest = {
        "schema": EXPORT_SCHEMA,
        "exported_at": datetime.now(UTC).isoformat(),
        "profile": {
            "source_profile_id": str(profile.id),
            "name": profile.name,
            "description": profile.description,
            "engine_id": profile.engine_id,
        },
        "compatibility": {
            "rvc_version": info.version,
            "sample_rate": info.sample_rate,
            "pitch_guidance": info.pitch_guidance,
            "vocoder": info.vocoder,
            "speaker_count": info.speakers,
        },
        "metadata": {key: artifacts[key] for key in _PORTABLE_ARTIFACT_KEYS if key in artifacts},
        "files": files,
        "reference_audio_included": False,
    }
    manifest_bytes = (
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode()
    readme_bytes = (
        b"Identity Media Studio portable RVC model bundle\n"
        b"\n"
        b"Upload model/model.pth and, when present, index/model.index through the\n"
        b"Studio Voices > Import RVC model form. Verify payloads against\n"
        b"checksums.sha256 before importing into another system.\n"
        b"\n"
        b"Reference audio and training source recordings are intentionally excluded.\n"
    )
    checksum_lines = [
        f"{model_sha256}  model/model.pth",
        *(
            [f"{index_sha256}  index/model.index"]
            if index_path is not None and index_sha256 is not None
            else []
        ),
        f"{hashlib.sha256(manifest_bytes).hexdigest()}  manifest.json",
        f"{hashlib.sha256(readme_bytes).hexdigest()}  README.txt",
    ]
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(
            destination, mode="w", compression=zipfile.ZIP_STORED, allowZip64=True
        ) as bundle:
            bundle.writestr("manifest.json", manifest_bytes)
            bundle.write(model_path, "model/model.pth")
            if index_path is not None:
                bundle.write(index_path, "index/model.index")
            bundle.writestr("checksums.sha256", "\n".join(checksum_lines) + "\n")
            bundle.writestr("README.txt", readme_bytes)
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return {
        "manifest": manifest,
        "bundle_sha256": await asyncio.to_thread(sha256_file, destination),
        "size_bytes": destination.stat().st_size,
    }


async def import_uploaded_model(
    session: AsyncSession,
    storage: Storage,
    *,
    model_path: Path,
    model_filename: str,
    index_path: Path | None,
    index_filename: str | None,
    profile_name: str,
    description: str,
    actor: str,
) -> VoiceProfile:
    """Validate and persist an uploaded inference weight plus optional FAISS index."""
    name = profile_name.strip()
    if not name:
        raise ValueError("profile name is required")
    if len(name) > 200:
        raise ValueError("profile name must be at most 200 characters")

    await asyncio.to_thread(validate_model_files, model_path, index_path)
    model_digest = await asyncio.to_thread(sha256_file, model_path)
    model_uri = f"local://{model_digest}.pth"
    rows = (await session.execute(sa.select(VoiceProfile.name, VoiceProfile.artifacts))).all()
    if any(profile == name for profile, _ in rows):
        raise FileExistsError(f"a voice profile named {name!r} already exists")
    if any(
        isinstance(artifacts, dict) and artifacts.get("rvc_model_uri") == model_uri
        for _, artifacts in rows
    ):
        raise FileExistsError("this RVC model is already uploaded")

    model_asset = await assets_svc.add_asset(
        session,
        storage,
        project_id=None,
        media_file_id=None,
        kind=AssetKind.VOICE_MODEL,
        src=model_path,
        ext="pth",
        meta={"role": "rvc_weight", "original_name": Path(model_filename).name},
        known_sha256=model_digest,
    )
    artifacts = {
        "rvc_model_uri": model_asset.uri,
        "rvc_model_sha256": model_asset.sha256,
        "rvc_source": "uploaded",
    }
    if index_path is not None:
        index_asset = await assets_svc.add_asset(
            session,
            storage,
            project_id=None,
            media_file_id=None,
            kind=AssetKind.VOICE_MODEL,
            src=index_path,
            ext="index",
            meta={"role": "rvc_index", "original_name": Path(index_filename or "model.index").name},
        )
        artifacts["rvc_index_uri"] = index_asset.uri
        artifacts["rvc_index_sha256"] = index_asset.sha256

    profile = VoiceProfile(
        name=name,
        description=description.strip(),
        status=VoiceProfileStatus.READY,
        engine_id="rvc-native",
        artifacts=artifacts,
    )
    session.add(profile)
    await session.flush()
    await identities_svc.create_voice_reference(session, profile, actor=actor)
    session.add(
        AuditEvent(
            actor=actor,
            action="rvc_model_uploaded",
            entity_type="voice_profile",
            entity_id=str(profile.id),
            details={
                "name": profile.name,
                "model_sha256": model_asset.sha256,
                "has_index": index_path is not None,
            },
        )
    )
    await session.commit()
    await session.refresh(profile)
    return profile
