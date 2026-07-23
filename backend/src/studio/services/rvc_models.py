"""Import user-uploaded RVC weights into Studio-owned storage.

No server-side source directories are discovered or retained. The API stages explicit
uploads, this service validates them with Studio's native runtime, and the resulting
profile references only content-addressed ``local://`` assets.
"""

import asyncio
from datetime import UTC, datetime
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import AssetKind, AuditEvent, ConsentType, VoiceProfile, VoiceProfileStatus
from studio.rvc_native.checkpoint import load_checkpoint
from studio.services import assets as assets_svc
from studio.storage import Storage
from studio.storage.local import sha256_file


def validate_model_files(model_path: Path, index_path: Path | None) -> None:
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
    except (RuntimeError, ValueError):
        raise
    except Exception as exc:
        raise ValueError(f"invalid RVC upload: {exc}") from None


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
    consent_type: ConsentType,
    consent_reference: str,
    attested_by: str,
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
        consent_type=consent_type,
        consent_reference=consent_reference.strip(),
        consent_attested_by=attested_by.strip(),
        consent_attested_at=datetime.now(UTC),
    )
    session.add(profile)
    await session.flush()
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
