"""Persists a conversation (turns, transcript, tool calls) off the audio path.

Writes go through a queue drained by one background task, so a slow database
never delays the pipeline. Each item is also published as a live event.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from datetime import UTC, datetime
from typing import Any

from loguru import logger
from sqlalchemy import update

from vap.core import events
from vap.core.db import tenant_session
from vap.models import Conversation, ToolCall, TranscriptSegment, Turn


class Recorder:
    def __init__(self, workspace_id: uuid.UUID, conversation_id: uuid.UUID):
        self.workspace_id = workspace_id
        self.conversation_id = conversation_id
        self._q: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name=f"recorder-{self.conversation_id}")

    async def _emit(self, event: dict[str, Any]) -> None:
        try:
            await events.publish(self.workspace_id, self.conversation_id, event)
        except Exception as e:  # live view is best-effort
            logger.debug(f"event publish failed: {e}")

    async def _write(self, kind: str, data: dict[str, Any]) -> None:
        ws, conv = self.workspace_id, self.conversation_id
        async with tenant_session(workspace_id=ws) as s:
            if kind == "turn":
                s.add(Turn(workspace_id=ws, conversation_id=conv, **data))
            elif kind == "transcript":
                s.add(TranscriptSegment(workspace_id=ws, conversation_id=conv, **data))
            elif kind == "tool":
                s.add(ToolCall(workspace_id=ws, conversation_id=conv, **data))
            elif kind == "conversation":
                await s.execute(update(Conversation).where(Conversation.id == conv).values(**data))

    async def _run(self) -> None:
        while (item := await self._q.get()) is not None:
            kind, data = item
            try:
                await self._write(kind, data)
            except Exception:
                logger.exception(f"Recorder {self.conversation_id}: failed to write {kind}")
            if kind != "conversation":
                await self._emit({"type": kind, **_jsonable(data)})

    # -- producers (sync: safe to call from observers) --------------------------
    def turn(self, rec: dict[str, Any]) -> None:
        fields = {
            k: rec.get(k)
            for k in (
                "idx",
                "user_text",
                "bot_text",
                "interrupted",
                "stt_ms",
                "llm_ttft_ms",
                "tts_ttfb_ms",
                "ttfa_ms",
            )
        }
        for k in ("stt_ms", "llm_ttft_ms", "tts_ttfb_ms", "ttfa_ms"):
            if fields[k] is not None:
                fields[k] = round(fields[k])
        fields["service_ttfb"] = rec.get("service_ttfb") or {}
        fields["interrupted"] = bool(fields["interrupted"])
        self._q.put_nowait(("turn", fields))
        if rec.get("user_text"):
            self.transcript("user", rec["user_text"])
        if rec.get("bot_text"):
            self.transcript("assistant", rec["bot_text"])

    def transcript(self, role: str, text: str) -> None:
        self._q.put_nowait(("transcript", {"role": role, "text": text}))

    def tool_call(self, name: str, args: dict, result: Any, ok: bool, ms: int) -> None:
        self._q.put_nowait(
            ("tool", {"name": name, "args": args, "result": result, "ok": ok, "ms": ms})
        )

    def update(self, **fields: Any) -> None:
        self._q.put_nowait(("conversation", fields))

    async def finish(self, analyze: bool = True, **fields: Any) -> None:
        self.update(ended_at=datetime.now(UTC), **fields)
        self._q.put_nowait(None)
        if self._task:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._task, timeout=10)
        await self._emit({"type": "ended", **_jsonable(fields)})
        if analyze:
            await queue_analysis(self.workspace_id, self.conversation_id)


async def queue_analysis(workspace_id: uuid.UUID, conversation_id: uuid.UUID) -> None:
    """Summary, labels, QA, promise check; then the conversation.completed webhook."""
    try:
        from vap.core.jobs import enqueue

        await enqueue(
            "analyze_conversation",
            workspace_id=str(workspace_id),
            conversation_id=str(conversation_id),
        )
    except Exception:
        logger.exception(f"Couldn't queue analysis of {conversation_id}")


def _jsonable(d: dict[str, Any]) -> dict[str, Any]:
    return {k: (str(v) if isinstance(v, uuid.UUID | datetime) else v) for k, v in d.items()}
