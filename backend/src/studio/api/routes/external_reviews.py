"""Expiring access to dedicated external review proxies."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession

from studio import events
from studio.api import schemas
from studio.api.deps import (
    AuthenticatedUser,
    get_app_settings,
    get_session,
    get_storage,
    require_user,
)
from studio.core.config import Settings
from studio.db.models import Asset, AssetKind, AuditEvent, ExternalReviewLink
from studio.media import ffmpeg
from studio.services import assets as assets_svc
from studio.services import content_credentials, synthetic_media
from studio.storage import Storage

router = APIRouter(tags=["external reviews"])


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _cookie_name(link: ExternalReviewLink) -> str:
    return f"ims_review_{link.id.hex}"


def _review_session(
    link: ExternalReviewLink,
    settings: Settings,
) -> tuple[str, int]:
    now = datetime.now(UTC)
    session_expiry = min(link.expires_at, now + timedelta(hours=8))
    expires = int(session_expiry.timestamp())
    nonce = secrets.token_urlsafe(18)
    payload = f"{link.id}:{expires}:{nonce}".encode()
    signature = hmac.new(
        settings.secret_key.get_secret_value().encode(),
        payload,
        hashlib.sha256,
    ).hexdigest()
    return f"{expires}.{nonce}.{signature}", expires


def _valid_review_session(
    request: Request,
    link: ExternalReviewLink,
    settings: Settings,
) -> bool:
    value = request.cookies.get(_cookie_name(link), "")
    try:
        expires_text, nonce, signature = value.split(".", 2)
        expires = int(expires_text)
    except (TypeError, ValueError):
        return False
    now = int(datetime.now(UTC).timestamp())
    if expires <= now or expires > int(link.expires_at.timestamp()):
        return False
    payload = f"{link.id}:{expires}:{nonce}".encode()
    expected = hmac.new(
        settings.secret_key.get_secret_value().encode(),
        payload,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(signature, expected)


def _content_type(asset: Asset) -> str:
    recorded = (asset.meta or {}).get("content_type")
    if isinstance(recorded, str) and "/" in recorded:
        return recorded.casefold()
    return {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".mp4": "video/mp4",
        ".webm": "video/webm",
        ".wav": "audio/wav",
        ".mp3": "audio/mpeg",
        ".m4a": "audio/mp4",
        ".flac": "audio/flac",
    }.get(Path(asset.uri).suffix.casefold(), "application/octet-stream")


def _active_or_gone(
    link: ExternalReviewLink,
    *,
    allow_at_view_limit: bool = False,
) -> None:
    now = datetime.now(UTC)
    if link.revoked_at is not None:
        raise HTTPException(410, "this external review link has been revoked")
    if link.expires_at <= now:
        raise HTTPException(410, "this external review link has expired")
    if link.view_count >= link.max_views and not (
        allow_at_view_limit and link.view_count == link.max_views
    ):
        raise HTTPException(410, "this external review link has reached its view limit")


async def _find_public_link(
    session: AsyncSession,
    token: str,
    *,
    lock: bool = False,
    allow_at_view_limit: bool = False,
) -> ExternalReviewLink:
    if len(token) < 32 or len(token) > 200:
        raise HTTPException(404, "external review link not found")
    statement = sa.select(ExternalReviewLink).where(
        ExternalReviewLink.token_hash == _token_hash(token)
    )
    if lock:
        statement = statement.with_for_update()
    link = await session.scalar(statement)
    if link is None:
        raise HTTPException(404, "external review link not found")
    _active_or_gone(link, allow_at_view_limit=allow_at_view_limit)
    return link


async def _render_review_proxy(
    source: Path,
    output_directory: Path,
    *,
    source_type: str,
    watermark_label: str,
) -> tuple[Path, str, str, dict]:
    if source_type.startswith("image/"):
        output = output_directory / "external-review.jpg"
        transform = await asyncio.to_thread(
            synthetic_media.generate_external_review_image,
            source,
            output,
            label=watermark_label,
        )
        return output, "jpg", "image/jpeg", transform

    probe = await ffmpeg.probe(source)
    video = ffmpeg.video_stream(probe)
    if video is not None:
        source_width = int(video.get("width") or 0)
        source_height = int(video.get("height") or 0)
        if source_width <= 0 or source_height <= 0:
            raise HTTPException(422, "video has invalid dimensions")
        scale = min(1.0, 960 / max(source_width, source_height))
        width = max(2, int(source_width * scale) // 2 * 2)
        height = max(2, int(source_height * scale) // 2 * 2)
        overlay = output_directory / "external-review-overlay.png"
        transform = await asyncio.to_thread(
            synthetic_media.generate_external_review_overlay,
            overlay,
            width=width,
            height=height,
            label=watermark_label,
        )
        transform["maximum_dimension"] = 960
        output = output_directory / "external-review.mp4"
        await ffmpeg.render_synthetic_video_preview(
            source,
            overlay,
            output,
            width=width,
            height=height,
        )
        return output, "mp4", "video/mp4", transform

    if ffmpeg.audio_stream(probe) is not None:
        width, height = 960, 540
        overlay = output_directory / "external-review-overlay.png"
        transform = await asyncio.to_thread(
            synthetic_media.generate_external_review_overlay,
            overlay,
            width=width,
            height=height,
            label=watermark_label,
        )
        transform["audio_wrapped_in_review_video"] = True
        output = output_directory / "external-review.mp4"
        await ffmpeg.render_watermarked_audio_preview(
            source,
            overlay,
            output,
            width=width,
            height=height,
        )
        return output, "mp4", "video/mp4", transform

    raise HTTPException(
        422,
        "external review proxies support image, video, or audio assets",
    )


@router.post(
    "/external-review-links",
    response_model=schemas.ExternalReviewLinkCreated,
    status_code=201,
)
async def create_external_review_link(
    body: schemas.ExternalReviewLinkCreate,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_app_settings),
):
    source = await session.get(Asset, body.asset_id)
    if source is None or source.project_id is None:
        raise HTTPException(404, "project asset not found")
    if source.kind == AssetKind.REVIEW_PROXY:
        raise HTTPException(409, "create review links from the source asset")
    link_id = uuid.uuid4()
    token = secrets.token_urlsafe(48)
    expires_at = datetime.now(UTC) + timedelta(hours=body.expires_in_hours)
    watermark_label = (
        f"{body.label.strip()} | {link_id.hex[:8]} | expires "
        f"{expires_at.date().isoformat()}"
    )
    work_dir = storage.tmp / f"external-review-{link_id.hex}"
    work_dir.mkdir(parents=True, exist_ok=False)
    try:
        output, ext, output_type, transform = await _render_review_proxy(
            storage.path_for(source.uri),
            work_dir,
            source_type=_content_type(source),
            watermark_label=watermark_label,
        )
        manifest = {
            "schema": "identity-media-studio.external-review-proxy.v1",
            "link_id": str(link_id),
            "source_asset_id": str(source.id),
            "source_sha256": source.sha256,
            "expires_at": expires_at.isoformat(),
            "max_views": body.max_views,
            "transform": transform,
            "download_allowed": False,
        }
        credential = await content_credentials.embed_and_verify(
            output,
            internal_manifest=manifest,
            settings=settings,
            work_dir=work_dir / "c2pa",
        )
        output = credential.path
        if credential.metadata is not None:
            manifest["content_credentials"] = credential.metadata
        canonical = json.dumps(
            manifest,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode()
        manifest["payload_sha256"] = hashlib.sha256(canonical).hexdigest()
        review_asset = await assets_svc.add_asset(
            session,
            storage,
            project_id=source.project_id,
            media_file_id=source.media_file_id,
            kind=AssetKind.REVIEW_PROXY,
            src=output,
            ext=ext,
            parents=[source],
            meta={
                "content_type": output_type,
                "restricted_review_proxy": True,
                "source_asset_id": str(source.id),
                "manifest": manifest,
            },
        )
    finally:
        for candidate in sorted(work_dir.rglob("*"), reverse=True):
            if candidate.is_file():
                candidate.unlink(missing_ok=True)
            elif candidate.is_dir():
                candidate.rmdir()
        work_dir.rmdir()

    link = ExternalReviewLink(
        id=link_id,
        project_id=source.project_id,
        source_asset_id=source.id,
        review_asset_id=review_asset.id,
        token_hash=_token_hash(token),
        token_prefix=token[:12],
        label=body.label.strip(),
        created_by=actor.email,
        expires_at=expires_at,
        max_views=body.max_views,
        view_count=0,
        revocation_reason="",
    )
    session.add(link)
    session.add(
        AuditEvent(
            actor=actor.email,
            action="external_review_link_created",
            entity_type="external_review_link",
            entity_id=str(link.id),
            details={
                "project_id": str(link.project_id),
                "source_asset_id": str(source.id),
                "review_asset_id": str(review_asset.id),
                "expires_at": expires_at.isoformat(),
                "max_views": link.max_views,
            },
        )
    )
    await events.emit(
        session,
        "delivery",
        action="external_review_link_created",
        external_review_link_id=str(link.id),
        project_id=str(link.project_id),
        source_asset_id=str(source.id),
        expires_at=expires_at.isoformat(),
    )
    await session.commit()
    await session.refresh(link)
    return schemas.ExternalReviewLinkCreated(
        link=schemas.ExternalReviewLinkOut.model_validate(link),
        url_path=f"/api/v1/external-review/{token}",
    )


@router.get(
    "/external-review-links",
    response_model=list[schemas.ExternalReviewLinkOut],
)
async def list_external_review_links(
    project_id: uuid.UUID | None = None,
    media_file_id: uuid.UUID | None = None,
    include_inactive: bool = False,
    limit: int = Query(default=100, ge=1, le=500),
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    statement = (
        sa.select(ExternalReviewLink)
        .join(Asset, Asset.id == ExternalReviewLink.source_asset_id)
        .order_by(ExternalReviewLink.created_at.desc(), ExternalReviewLink.id.desc())
        .limit(limit)
    )
    if project_id is not None:
        statement = statement.where(ExternalReviewLink.project_id == project_id)
    if media_file_id is not None:
        statement = statement.where(Asset.media_file_id == media_file_id)
    if not include_inactive:
        statement = statement.where(
            ExternalReviewLink.revoked_at.is_(None),
            ExternalReviewLink.expires_at > datetime.now(UTC),
            ExternalReviewLink.view_count < ExternalReviewLink.max_views,
        )
    rows = list((await session.execute(statement)).scalars())
    session.add(
        AuditEvent(
            actor=actor.email,
            action="external_review_links_viewed",
            entity_type="external_review_link",
            details={
                "project_id": str(project_id) if project_id else None,
                "media_file_id": str(media_file_id) if media_file_id else None,
                "count": len(rows),
                "include_inactive": include_inactive,
            },
        )
    )
    await session.commit()
    return rows


@router.post(
    "/external-review-links/{link_id}/revoke",
    response_model=schemas.ExternalReviewLinkOut,
)
async def revoke_external_review_link(
    link_id: uuid.UUID,
    body: schemas.ExternalReviewLinkRevokeIn,
    actor: AuthenticatedUser = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    link = await session.get(ExternalReviewLink, link_id)
    if link is None:
        raise HTTPException(404, "external review link not found")
    if link.revoked_at is None:
        link.revoked_at = datetime.now(UTC)
        link.revoked_by = actor.email
        link.revocation_reason = body.reason.strip()
        session.add(
            AuditEvent(
                actor=actor.email,
                action="external_review_link_revoked",
                entity_type="external_review_link",
                entity_id=str(link.id),
                details={"reason": link.revocation_reason},
            )
        )
        await events.emit(
            session,
            "delivery",
            action="external_review_link_revoked",
            external_review_link_id=str(link.id),
            project_id=str(link.project_id),
        )
        await session.commit()
        await session.refresh(link)
    return link


@router.get(
    "/external-review/{token}",
    response_class=HTMLResponse,
    include_in_schema=False,
)
async def open_external_review(
    token: str,
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    link = await _find_public_link(session, token, lock=True)
    source = await session.get(Asset, link.source_asset_id)
    review = await session.get(Asset, link.review_asset_id)
    if source is None or review is None:
        raise HTTPException(410, "this external review is no longer available")
    link.view_count += 1
    session.add(
        AuditEvent(
            actor=f"external-review:{link.id}",
            action="external_review_opened",
            entity_type="external_review_link",
            entity_id=str(link.id),
            details={
                "view_count": link.view_count,
                "max_views": link.max_views,
                "review_asset_id": str(review.id),
            },
        )
    )
    await session.commit()
    cookie, cookie_expiry = _review_session(link, settings)
    safe_label = html.escape(link.label)
    media_url = f"/api/v1/external-review/{token}/media"
    if _content_type(review).startswith("image/"):
        player = f'<img src="{media_url}" alt="{safe_label}">'
    else:
        player = (
            f'<video controls playsinline preload="metadata" src="{media_url}"></video>'
        )
    response = HTMLResponse(
        f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{safe_label} - External review</title>
  <style>
    body {{ margin: 0; background: #09090b; color: #fafafa; font: 16px system-ui; }}
    main {{ width: min(1120px, calc(100% - 32px)); margin: 32px auto; }}
    h1 {{ font-size: 1.25rem; margin: 0 0 8px; }}
    p {{ color: #a1a1aa; margin: 0 0 20px; }}
    img, video {{ display: block; width: 100%; max-height: 78vh; object-fit: contain;
      background: #000; border: 1px solid #27272a; border-radius: 12px; }}
  </style>
</head>
<body><main><h1>{safe_label}</h1>
<p>Restricted, watermarked review copy. Expires {link.expires_at.isoformat()}.
View {link.view_count} of {link.max_views}.</p>{player}</main></body>
</html>""",
        headers={
            "Cache-Control": "no-store, private",
            "Content-Security-Policy": (
                "default-src 'none'; img-src 'self'; media-src 'self'; "
                "style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'"
            ),
            "Referrer-Policy": "no-referrer",
            "X-Robots-Tag": "noindex, nofollow, noarchive",
        },
    )
    response.set_cookie(
        _cookie_name(link),
        cookie,
        expires=cookie_expiry,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="strict",
        path=f"/api/v1/external-review/{token}",
    )
    return response


@router.get(
    "/external-review/{token}/media",
    include_in_schema=False,
)
async def stream_external_review(
    token: str,
    request: Request,
    session: AsyncSession = Depends(get_session),
    storage: Storage = Depends(get_storage),
    settings: Settings = Depends(get_app_settings),
):
    link = await _find_public_link(
        session,
        token,
        allow_at_view_limit=True,
    )
    if not _valid_review_session(request, link, settings):
        raise HTTPException(403, "open the external review page before accessing media")
    source = await session.get(Asset, link.source_asset_id)
    review = await session.get(Asset, link.review_asset_id)
    if source is None or review is None:
        raise HTTPException(410, "this external review is no longer available")
    session.add(
        AuditEvent(
            actor=f"external-review:{link.id}",
            action="external_review_media_served",
            entity_type="external_review_link",
            entity_id=str(link.id),
            details={
                "review_asset_id": str(review.id),
                "review_sha256": review.sha256,
            },
        )
    )
    await session.commit()
    return FileResponse(
        storage.path_for(review.uri),
        media_type=_content_type(review),
        filename=None,
        headers={
            "Cache-Control": "no-store, private",
            "Content-Disposition": "inline",
            "Referrer-Policy": "no-referrer",
            "X-Robots-Tag": "noindex, nofollow, noarchive",
        },
    )
