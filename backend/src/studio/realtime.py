"""Realtime VC WebSocket server — lives on the worker with V4's managed RVC runtime.

Session protocol:
  client → text JSON hello: {"profile_id": "...", "sample_rate": 48000, "block_ms": 320}
  server → {"type":"loading"} … {"type":"ready","out_rate":48000,"block_ms":320}
  then binary both ways: int16 mono PCM frames, exactly block_ms per frame
  client may send {"type":"ping","t":...} → echoed as {"type":"pong","t":...}
"""

import asyncio
import contextlib
import json
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from studio.core.config import Settings
from studio.core.logging import get_logger
from studio.core.security import AuthenticationError, decode_token
from studio.db.models import (
    AuditEvent,
    User,
    UserSession,
    VoiceProfile,
    VoiceProfileStatus,
)
from studio.gpu import GpuCoordinator, GpuLease
from studio.rvc_native.status import is_installed
from studio.services import synthetic_audio
from studio.storage import Storage

log = get_logger("studio.realtime")

DEFAULT_BLOCK_MS = 250
MODEL_LOAD_TIMEOUT = 240


class SessionError(Exception):
    pass


def streaming_available(settings: Settings) -> bool:
    """The fast SOLA engine is part of Studio's managed, pinned RVC runtime."""
    return is_installed()


async def _spawn_stream(
    settings: Settings,
    model_path: Path,
    index_path: Path | None,
    in_rate: int,
    out_rate: int,
    block_ms: int,
) -> asyncio.subprocess.Process:
    """Launch V4's own SOLA/stdin adapter inside the managed RVC environment."""
    if not is_installed():
        raise SessionError(
            "Studio's managed RVC runtime is missing — rebuild the complete Docker image"
        )
    script = Path(__file__).resolve().parent / "tools" / "rvc_native_stream.py"
    return await asyncio.create_subprocess_exec(
        sys.executable,
        str(script),
        str(model_path),
        str(index_path) if index_path else "-",
        str(in_rate),
        str(out_rate),
        str(block_ms),
        "rmvpe",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )


async def _wait_ready(proc: asyncio.subprocess.Process, ws) -> None:
    assert proc.stderr is not None

    async def _read() -> None:
        tail: list[str] = []
        while True:
            line = await proc.stderr.readline()
            if not line:
                raise SessionError(f"converter exited during load: {' | '.join(tail[-4:])}")
            text = line.decode(errors="replace").strip()
            if text:
                tail.append(text)
                log.info("sidecar", line=text[:160])
            if text == "READY":
                return

    await asyncio.wait_for(_read(), timeout=MODEL_LOAD_TIMEOUT)


async def _drain_stderr(proc: asyncio.subprocess.Process) -> None:
    assert proc.stderr is not None
    while True:
        line = await proc.stderr.readline()
        if not line:
            return
        log.info("sidecar", line=line.decode(errors="replace").strip()[:160])


class RealtimeServer:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        storage: Storage,
        settings: Settings,
        gpu: GpuCoordinator | None = None,
    ):
        self.session_factory = session_factory
        self.storage = storage
        self.settings = settings
        self.gpu = gpu or GpuCoordinator()
        self._server = None

    async def start(self) -> None:
        import websockets

        self._server = await websockets.serve(
            self._handle,
            self.settings.realtime_bind_host,
            self.settings.realtime_port,
            max_size=2**22,
        )
        log.info("realtime VC server listening", port=self.settings.realtime_port)

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    async def _authorize_profile(
        self,
        profile_id: str,
    ) -> tuple[Path, Path | None, str]:
        async with self.session_factory() as session:
            try:
                parsed_profile_id = uuid.UUID(profile_id)
            except ValueError:
                raise SessionError("voice profile id is invalid") from None
            profile = await session.get(VoiceProfile, parsed_profile_id)
            if profile is None or profile.status != VoiceProfileStatus.READY:
                raise SessionError("voice profile not found or not ready")
            model_uri = (profile.artifacts or {}).get("rvc_model_uri")
            if not model_uri:
                raise SessionError(
                    "profile has no trained RVC model — realtime needs the quality tier "
                    "(train a profile, or import an RVC voice)"
                )
            # The retrieval index is optional (improves similarity; not all voices have one).
            index_uri = (profile.artifacts or {}).get("rvc_index_uri")
            return (
                self.storage.path_for(str(model_uri)),
                self.storage.path_for(str(index_uri)) if index_uri else None,
                profile.name,
            )

    async def _watch_session(self, session_id: uuid.UUID) -> None:
        """End live conversion after the parent browser session is revoked."""
        while True:
            await asyncio.sleep(10)
            async with self.session_factory() as session:
                login_session = await session.get(UserSession, session_id)
            if (
                login_session is None
                or login_session.revoked_at is not None
                or login_session.expires_at <= datetime.now(UTC)
            ):
                raise SessionError("the login session was revoked or expired")

    async def _authenticate(self, token: str | None) -> tuple[str, uuid.UUID | None]:
        if self.settings.auth_disabled:
            return "local", None
        if not token:
            raise SessionError("authentication required")
        try:
            claims = decode_token(self.settings, token, token_type="realtime")
        except AuthenticationError:
            raise SessionError("invalid or expired realtime ticket") from None
        if claims.session_id is None:
            raise SessionError("realtime ticket is not bound to a login session")
        async with self.session_factory() as session:
            user = await session.get(User, claims.subject)
            if user is None or not user.is_active or user.must_change_password:
                raise SessionError("account is unavailable")
            login_session = await session.get(UserSession, claims.session_id)
            if (
                login_session is None
                or login_session.user_id != user.id
                or login_session.revoked_at is not None
                or login_session.expires_at <= datetime.now(UTC)
            ):
                raise SessionError("login session was revoked or expired")
            return user.email, login_session.id

    async def _handle(self, ws) -> None:
        proc: asyncio.subprocess.Process | None = None
        gpu_lease: GpuLease | None = None
        try:
            hello = json.loads(await asyncio.wait_for(ws.recv(), timeout=15))
            actor, login_session_id = await self._authenticate(hello.get("auth_token"))
            profile_id = str(hello["profile_id"])
            try:
                project_id = (
                    uuid.UUID(str(hello["project_id"])) if hello.get("project_id") else None
                )
            except ValueError:
                raise SessionError("project id is invalid") from None
            in_rate = int(hello.get("sample_rate", 48_000))
            block_ms = int(hello.get("block_ms", DEFAULT_BLOCK_MS))
            if not 8_000 <= in_rate <= 192_000:
                raise SessionError("sample_rate must be between 8000 and 192000")
            if not 80 <= block_ms <= 1_000:
                raise SessionError("block_ms must be between 80 and 1000")
            out_rate = in_rate
            usage_subject_id = uuid.uuid4()

            if not is_installed():
                raise SessionError("Studio's managed RVC runtime is not installed on this worker")
            model_path, index_path, profile_name = await self._authorize_profile(profile_id)

            engine = "rvc-native-sola"
            await ws.send(
                json.dumps({"type": "loading", "engine": engine, "stage": "waiting_for_gpu"})
            )
            gpu_lease = await self.gpu.acquire(f"realtime:{profile_id}")
            log.info(
                "realtime session starting", profile=profile_name, block_ms=block_ms, engine=engine
            )
            proc = await _spawn_stream(
                self.settings, model_path, index_path, in_rate, out_rate, block_ms
            )
            await _wait_ready(proc, ws)
            watermarker = synthetic_audio.StreamingWatermarker(
                secret=self.settings.secret_key.get_secret_value(),
                sample_rate=out_rate,
                channels=1,
            )
            watermark_claim = watermarker.claim(
                context={
                    "operation": "realtime_voice_conversion",
                    "usage_subject_id": str(usage_subject_id),
                    "profile_id": profile_id,
                    "project_id": str(project_id) if project_id else None,
                    "sample_rate": out_rate,
                    "block_ms": block_ms,
                    "engine": "rvc-native-sola",
                }
            )
            await ws.send(
                json.dumps(
                    {
                        "type": "ready",
                        "out_rate": out_rate,
                        "block_ms": block_ms,
                        "gpu_wait_ms": round(gpu_lease.wait_ms, 1),
                        "concurrent_session_capacity": 1,
                        "synthetic_audio": watermark_claim,
                    }
                )
            )
            async with self.session_factory() as session:
                session.add(
                    AuditEvent(
                        actor=actor,
                        action="realtime_session_started",
                        entity_type="voice_profile",
                        entity_id=profile_id,
                        details={
                            "profile": profile_name,
                            "block_ms": block_ms,
                            "gpu_wait_ms": round(gpu_lease.wait_ms, 1),
                            "concurrent_session_capacity": 1,
                            "project_id": str(project_id) if project_id else None,
                            "synthetic_audio": {
                                "watermark_id": watermark_claim["watermark_id"],
                                "scheme": watermark_claim["scheme"],
                                "disclosure": watermark_claim["disclosure"],
                            },
                        },
                    )
                )
                await session.commit()

            in_frame = in_rate * block_ms // 1000 * 2
            out_frame = out_rate * block_ms // 1000 * 2
            stderr_task = asyncio.create_task(_drain_stderr(proc))

            # Keep only the most recent input blocks when a client outpaces inference.
            # Dropping stale audio bounds monitoring latency instead of growing it forever.
            MAX_PENDING = 3
            pending: asyncio.Queue[tuple[int, float, bytes]] = asyncio.Queue()
            inflight: asyncio.Queue[tuple[int, float, float]] = asyncio.Queue()
            input_sequence = 0

            async def pump_in() -> None:
                nonlocal input_sequence
                buffer = b""
                async for message in ws:
                    if isinstance(message, str):
                        with contextlib.suppress(Exception):
                            data = json.loads(message)
                            if data.get("type") == "ping":
                                await ws.send(json.dumps({"type": "pong", "t": data.get("t")}))
                        continue
                    buffer += message
                    while len(buffer) >= in_frame:
                        frame, buffer = buffer[:in_frame], buffer[in_frame:]
                        input_sequence += 1
                        received_at = time.perf_counter()
                        while pending.qsize() >= MAX_PENDING:
                            with contextlib.suppress(asyncio.QueueEmpty):
                                pending.get_nowait()
                        pending.put_nowait((input_sequence, received_at, frame))

            async def feed_sidecar() -> None:
                assert proc.stdin is not None
                while True:
                    sequence, received_at, frame = await pending.get()
                    fed_at = time.perf_counter()
                    proc.stdin.write(frame)
                    await proc.stdin.drain()
                    inflight.put_nowait((sequence, received_at, fed_at))

            async def pump_out() -> None:
                assert proc.stdout is not None
                while True:
                    frame = await proc.stdout.readexactly(out_frame)
                    sequence, received_at, fed_at = await inflight.get()
                    completed_at = time.perf_counter()
                    await ws.send(
                        json.dumps(
                            {
                                "type": "audio_metrics",
                                "sequence": sequence,
                                "server_pipeline_ms": round(
                                    (completed_at - received_at) * 1000,
                                    1,
                                ),
                                "queue_wait_ms": round((fed_at - received_at) * 1000, 1),
                                "conversion_ms": round((completed_at - fed_at) * 1000, 1),
                                "block_ms": block_ms,
                            }
                        )
                    )
                    await ws.send(watermarker.process_pcm16(frame))

            tasks = [
                asyncio.create_task(pump_in()),
                asyncio.create_task(feed_sidecar()),
                asyncio.create_task(pump_out()),
            ]
            if login_session_id is not None:
                tasks.append(asyncio.create_task(self._watch_session(login_session_id)))
            done, still_running = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in still_running:
                t.cancel()
            stderr_task.cancel()
            for t in done:  # surface pump errors (e.g. converter died)
                exc = t.exception()
                if exc and not isinstance(exc, asyncio.IncompleteReadError):
                    raise exc
        except SessionError as exc:
            with contextlib.suppress(Exception):
                await ws.send(json.dumps({"type": "error", "message": str(exc)}))
        except Exception as exc:
            log.exception("realtime session failed")
            with contextlib.suppress(Exception):
                await ws.send(
                    json.dumps({"type": "error", "message": f"{type(exc).__name__}: {exc}"})
                )
        finally:
            if proc is not None and proc.returncode is None:
                proc.kill()
                with contextlib.suppress(Exception):
                    await proc.wait()
            if gpu_lease is not None:
                await gpu_lease.release()
            log.info("realtime session closed")
