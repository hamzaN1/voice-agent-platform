"""Word error rate with Whisper-style normalization.

Normalization matters more than the metric for phone audio: "555-201-3344"
and "five five five two oh one..." must compare equal, so both reference and
hypothesis go through the same normalizer, then adjacent digit tokens are
joined ("2 30" -> "230", "555 201 3344" -> "5552013344").
"""

from __future__ import annotations

import re

import jiwer
from whisper_normalizer.english import EnglishTextNormalizer

_norm = EnglishTextNormalizer()
_DIGITS = re.compile(r"(?<=\d) (?=\d)")
_TIME_SEP = re.compile(r"(?<=\d)[.:](?=\d\d\b)")  # "2.30" / "2:30" -> "230"
_LETTERS = re.compile(r"\b([a-z]) (?=[a-z]\b)")  # "m g" -> "mg", "a m" -> "am"


def normalize(text: str) -> str:
    """Normalize for WER: formatting differences are not recognition errors."""
    t = _TIME_SEP.sub("", text or "")
    t = _norm(t)
    prev = None
    while prev != t:
        prev = t
        t = _DIGITS.sub("", t)
        t = _LETTERS.sub(r"\1", t)
    return t.strip()


def wer(refs: list[str], hyps: list[str]) -> dict:
    r = [normalize(x) for x in refs]
    h = [normalize(x) for x in hyps]
    keep = [i for i, x in enumerate(r) if x]
    r = [r[i] for i in keep]
    h = [h[i] or "<empty>" for i in keep]
    out = jiwer.process_words(r, h)
    words = sum(len(x.split()) for x in r)
    return {
        "wer": out.wer,
        "substitutions": out.substitutions,
        "deletions": out.deletions,
        "insertions": out.insertions,
        "words": words,
        "utterances": len(r),
    }
