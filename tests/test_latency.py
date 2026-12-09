from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    FunctionCallInProgressFrame,
    InterruptionFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    TTSStartedFrame,
    TTSTextFrame,
    UserStoppedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.utils.text.base_text_aggregator import TextType

from vap.voice.latency import TurnLatencyObserver


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def tts_text(s):
    return TTSTextFrame(s, text_type=TextType.SENTENCE)


def test_turn_timings():
    clock = FakeClock()
    out = []
    obs = TurnLatencyObserver(out.append, clock=clock)
    # greeting
    clock.t = 1000.4
    obs.handle(TTSStartedFrame())
    clock.t = 1000.6
    obs.handle(TTSAudioRawFrame(b"\x00" * 320, 8000, 1))
    obs.handle(BotStartedSpeakingFrame())
    obs.handle(tts_text("Hello"))
    obs.handle(BotStoppedSpeakingFrame())
    # user speaks, stops at 1005.0; VAD confirms at 1005.2 (stop_secs 0.2)
    obs.handle(VADUserStoppedSpeakingFrame(stop_secs=0.2, timestamp=1005.2))
    clock.t = 1005.35
    obs.handle(TranscriptionFrame("I need a cleaning", "u", "t"))
    clock.t = 1005.5
    obs.handle(UserStoppedSpeakingFrame())
    assert out[0]["idx"] == 0 and out[0]["ttfa_ms"] == 600.0
    clock.t = 1005.55
    obs.handle(LLMFullResponseStartFrame())
    clock.t = 1006.0
    obs.handle(LLMTextFrame("Sure"))
    clock.t = 1006.1
    obs.handle(TTSStartedFrame())
    clock.t = 1006.3
    obs.handle(TTSAudioRawFrame(b"\x00" * 320, 8000, 1))
    clock.t = 1006.32
    obs.handle(BotStartedSpeakingFrame())
    obs.handle(tts_text("Sure."))
    obs.flush()
    t = out[1]
    assert t["user_text"] == "I need a cleaning"
    assert t["stt_ms"] == 350.0
    assert t["llm_ttft_ms"] == 450.0
    assert t["tts_ttfb_ms"] == 200.0
    assert t["ttfa_ms"] == 1320.0
    assert t["bot_text"] == "Sure."
    assert t["interrupted"] == 0


def test_tool_call_counts_as_first_token_and_interruption():
    clock = FakeClock()
    out = []
    obs = TurnLatencyObserver(out.append, clock=clock)
    obs.flush()  # empty greeting is dropped
    obs.handle(VADUserStoppedSpeakingFrame(stop_secs=0.2, timestamp=1000.2))
    obs.handle(TranscriptionFrame("tuesday?", "u", "t"))
    obs.handle(UserStoppedSpeakingFrame())
    clock.t = 1000.5
    obs.handle(LLMFullResponseStartFrame())
    clock.t = 1000.9
    obs.handle(FunctionCallInProgressFrame("check_availability", "id1", {"date": "x"}))
    obs.handle(BotStartedSpeakingFrame())
    obs.handle(VADUserStartedSpeakingFrame())
    obs.handle(InterruptionFrame())
    obs.flush()
    assert out[0]["llm_ttft_ms"] == 400.0
    assert out[0]["tool_calls"][0]["name"] == "check_availability"
    assert out[0]["interrupted"] == 1


def test_pause_without_transcript_does_not_open_turn():
    clock = FakeClock()
    out = []
    obs = TurnLatencyObserver(out.append, clock=clock)
    obs.flush()
    obs.handle(VADUserStoppedSpeakingFrame(stop_secs=0.2, timestamp=1000.2))
    obs.handle(UserStoppedSpeakingFrame())
    obs.flush()
    assert out == []


def test_start_greeting_again_keeps_turn_zero():
    t = [0.0]
    out = []
    obs = TurnLatencyObserver(on_turn=out.append, clock=lambda: t[0])
    t[0] = 5.0
    obs.start_greeting()  # the pipeline calls this when the caller connects
    t[0] = 5.4
    obs.handle(BotStartedSpeakingFrame())
    obs.flush()
    assert out[0]["idx"] == 0 and out[0]["ttfa_ms"] == 400.0
