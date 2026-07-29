"""One durable event path: Postgres NOTIFY → API relay → SSE (ADR-1).

Payloads must stay small (NOTIFY caps at ~8 KB); send ids, not blobs.
"""

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.services import notifications, webhooks

CHANNEL = "studio_events"


async def emit(session: AsyncSession, kind: str, **data: Any) -> None:
    payload = json.dumps({"kind": kind, **data}, default=str)
    await session.execute(sa.select(sa.func.pg_notify(CHANNEL, payload)))
    event_id = await webhooks.enqueue(session, kind, data)
    await notifications.enqueue_from_event(
        session,
        kind,
        data,
        event_id=event_id,
    )
