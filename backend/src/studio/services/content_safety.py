"""Upload safety checks that run before media reaches decoder processes."""

import asyncio
import struct
from contextlib import suppress
from pathlib import Path

from studio.core.config import Settings

_CHUNK = 1024 * 1024


class MalwareDetectedError(ValueError):
    pass


class MalwareScannerUnavailableError(RuntimeError):
    pass


async def scan_file(path: Path, settings: Settings) -> dict:
    if settings.malware_scan_mode == "disabled":
        return {"scanner": "disabled", "status": "not_scanned"}
    response_task: asyncio.Task[bytes] | None = None
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(settings.clamd_host, settings.clamd_port),
            timeout=settings.malware_scan_timeout_seconds,
        )
        response_task = asyncio.create_task(reader.readuntil(b"\0"))
        try:
            writer.write(b"zINSTREAM\0")
            with path.open("rb") as source:
                while chunk := await asyncio.to_thread(source.read, _CHUNK):
                    writer.write(struct.pack(">I", len(chunk)))
                    writer.write(chunk)
                    await writer.drain()
                    if response_task.done():
                        break
            if response_task.done():
                response = response_task.result()
            else:
                writer.write(struct.pack(">I", 0))
                await writer.drain()
                response = await asyncio.wait_for(
                    response_task,
                    timeout=settings.malware_scan_timeout_seconds,
                )
        except OSError:
            # clamd may send a protocol error and close as soon as a configured
            # limit is reached. Preserve that useful response instead of
            # replacing it with the socket's BrokenPipeError.
            if response_task.done():
                response = response_task.result()
            else:
                response = await asyncio.wait_for(
                    response_task,
                    timeout=min(2.0, settings.malware_scan_timeout_seconds),
                )
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()
    except (OSError, TimeoutError, asyncio.IncompleteReadError) as exc:
        if response_task is not None and not response_task.done():
            response_task.cancel()
            await asyncio.gather(response_task, return_exceptions=True)
        raise MalwareScannerUnavailableError(f"ClamAV scan failed: {type(exc).__name__}") from exc
    result = response.rstrip(b"\0").decode("utf-8", errors="replace")
    if result.endswith(" FOUND"):
        signature = result.rsplit(":", 1)[-1].removesuffix(" FOUND").strip()
        raise MalwareDetectedError(f"upload rejected by malware scanner: {signature}")
    if not result.endswith(" OK"):
        raise MalwareScannerUnavailableError(f"unexpected ClamAV response: {result[:300]}")
    return {"scanner": "clamd", "status": "clean", "result": result}
