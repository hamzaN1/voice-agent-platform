"""Caller keypad presses (RFC 4733 -> Asterisk -> AudioSocket DTMF frames).

"0" on its own is the escape hatch to a person, when the employee has one
set up. Other digits are collected until the caller pauses, then handed to
the employee as one entry ("the caller typed 4471"), for account numbers,
ZIP codes and the like, which speech recognition gets wrong more often.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from pipecat.frames.frames import Frame, InputDTMFFrame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

DIGIT_GAP_S = 1.5


class Keypad(FrameProcessor):
    def __init__(
        self,
        *,
        on_zero: Callable[[], Awaitable[None]] | None,
        on_digits: Callable[[str], Awaitable[None]],
        gap_s: float = DIGIT_GAP_S,
    ):
        super().__init__()
        self._on_zero = on_zero
        self._on_digits = on_digits
        self._gap = gap_s
        self._buf = ""
        self._timer: asyncio.Task | None = None

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if not isinstance(frame, InputDTMFFrame):
            await self.push_frame(frame, direction)
            return
        digit = str(frame.button.value)
        if digit == "0" and not self._buf and self._on_zero:
            await self._on_zero()
            return
        self._buf += digit
        if self._timer:
            await self.cancel_task(self._timer)
        self._timer = self.create_task(self._flush_later(), name="keypad-flush")

    async def _flush_later(self):
        await asyncio.sleep(self._gap)
        entry, self._buf, self._timer = self._buf, "", None
        if entry:
            await self._on_digits(entry)

    async def cleanup(self):
        if self._timer:
            await self.cancel_task(self._timer)
        await super().cleanup()
