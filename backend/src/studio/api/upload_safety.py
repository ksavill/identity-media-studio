"""HTTP boundary for fail-closed malware scanning of staged uploads."""

from pathlib import Path

from fastapi import HTTPException

from studio.core.config import Settings
from studio.services import content_safety


async def scan_staged_upload(path: Path, settings: Settings) -> dict:
    try:
        return await content_safety.scan_file(path, settings)
    except content_safety.MalwareDetectedError as exc:
        raise HTTPException(422, str(exc)) from None
    except content_safety.MalwareScannerUnavailableError as exc:
        raise HTTPException(503, str(exc)) from None
