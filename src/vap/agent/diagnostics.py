"""Diagnostic pipeline: echo the caller's audio back through the agent.

Dial 7001 to hear yourself via AudioSocket -> Pipecat -> AudioSocket. If 600
(Asterisk's own echo) works but 7001 does not, the problem is between Asterisk
and the agent, not SIP/RTP.
"""

from __future__ import annotations

from pipecat.frames.frames import (
    Frame,
    InputAudioRawFrame,
    InputDTMFFrame,
    OutputAudioRawFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor


class EchoProcessor(FrameProcessor):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.dtmf: list[str] = []
        self.audio_frames = 0

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, InputAudioRawFrame):
            self.audio_frames += 1
            await self.push_frame(
                OutputAudioRawFrame(frame.audio, frame.sample_rate, frame.num_channels)
            )
        elif isinstance(frame, InputDTMFFrame):
            self.dtmf.append(frame.button.value)
        else:
            await self.push_frame(frame, direction)
