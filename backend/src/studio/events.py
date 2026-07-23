"""One durable event path: Postgres NOTIFY → API relay → SSE (ADR-1).

Payloads must stay small (NOTIFY caps at ~8 KB); send ids, not blobs.
"""

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

CHANNEL = "studio_events"


async def emit(session: AsyncSession, kind: str, **data: Any) -> None:
    payload = json.dumps({"kind": kind, **data}, default=str)
    await session.execute(sa.select(sa.func.pg_notify(CHANNEL, payload)))
