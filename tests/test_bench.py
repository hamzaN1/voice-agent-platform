import numpy as np

from vap.bench.audio import mulaw_roundtrip, simulate_phone
from vap.bench.wer import normalize, wer


def test_normalize_phone_numbers_and_times():
    assert normalize("My number is five five five, two zero one, three three four four.") == (
        normalize("my number is 555-201-3344")
    )
    assert normalize("two thirty") == normalize("2:30") == normalize("2.30")
    assert normalize("code M G 742 B") == normalize("code MG742B")
    assert normalize("at 11 a m") == normalize("at 11 AM")
    # a lone article between words must survive
    assert normalize("book a cleaning") == "book a cleaning"


def test_wer_counts():
    res = wer(["book a cleaning on tuesday"], ["book cleaning on thursday"])
    assert res["words"] == 5
    assert res["deletions"] == 1 and res["substitutions"] == 1
    assert abs(res["wer"] - 0.4) < 1e-9


def test_mulaw_is_close_but_lossy():
    t = np.arange(16000) / 16000
    pcm = (np.sin(2 * np.pi * 440 * t) * 10000).astype(np.int16)
    rt = mulaw_roundtrip(pcm)
    snr = 10 * np.log10(np.sum(pcm.astype(float) ** 2) / np.sum((pcm - rt.astype(float)) ** 2))
    assert 30 < snr < 45  # G.711 is ~38 dB SNR for a loud tone
    assert len(simulate_phone(pcm)) == 8000
