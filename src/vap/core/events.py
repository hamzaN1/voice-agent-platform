"""Live conversation events (transcript, latency, tool calls) via Dragonfly streams.

The voice runtime appends; the API's SSE endpoint replays from the start and
then blocks for new entries, so a browser that connects late still sees the
whole call. Streams expire an hour after the last event.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

from vap.core.cache import get_redis

TTL_S = 3600
MAXLEN = 2000


def stream_key(workspace_id: uuid.UUID | str, conversation_id: uuid.UUID | str) -> str:
    return f"ws:{workspace_id}:conv:{conversation_id}:events"


async def publish(
    workspace_id: uuid.UUID | str, conversation_id: uuid.UUID | str, event: dict[str, Any]
) -> None:
    r = get_redis()
    key = stream_key(workspace_id, conversation_id)
    await r.xadd(key, {"e": json.dumps(event, default=str)}, maxlen=MAXLEN, approximate=True)
    await r.expire(key, TTL_S)


async def follow(
    workspace_id: uuid.UUID | str,
    conversation_id: uuid.UUID | str,
    *,
    last_id: str = "0",
    block_ms: int = 15000,
) -> AsyncIterator[tuple[str, dict[str, Any] | None]]:
    """Yield (id, event). Yields (last_id, None) on each idle timeout (for keepalives)."""
    r = get_redis()
    key = stream_key(workspace_id, conversation_id)
    while True:
        res = await r.xread({key: last_id}, block=block_ms, count=100)
        if not res:
            yield last_id, None
            continue
        for _key, entries in res:
            for entry_id, fields in entries:
                last_id = entry_id
                yield entry_id, json.loads(fields["e"])


async def history(
    workspace_id: uuid.UUID | str, conversation_id: uuid.UUID | str, *, after: str = "0"
) -> list[tuple[str, dict[str, Any]]]:
    """Events already stored after ``after`` (non-blocking; empty once expired)."""
    start = "-" if after == "0" else f"({after}"
    entries = await get_redis().xrange(stream_key(workspace_id, conversation_id), min=start)
    return [(entry_id, json.loads(fields["e"])) for entry_id, fields in entries]
