"""Split documents into ~400-token chunks along headings, with overlap."""

from __future__ import annotations

import re
from dataclasses import dataclass

TARGET_TOKENS = 400
OVERLAP_TOKENS = 60


def tokens(text: str) -> int:
    """Cheap estimate (about 0.75 words per token for English prose)."""
    return max(1, round(len(text.split()) / 0.75))


@dataclass
class Chunk:
    idx: int
    heading: str
    text: str


def _sections(text: str) -> list[tuple[str, str]]:
    """[(heading path, body)] split at markdown headings."""
    out: list[tuple[str, str]] = []
    heads: list[str] = []
    buf: list[str] = []

    def flush():
        body = "\n".join(buf).strip()
        if body:
            out.append((" > ".join(heads), body))
        buf.clear()

    for line in text.splitlines():
        m = re.match(r"^(#{1,4})\s+(.*)", line)
        if m:
            flush()
            level = len(m.group(1))
            heads[:] = [*heads[: level - 1], m.group(2).strip()]
        else:
            buf.append(line)
    flush()
    return out


def _split_long(body: str) -> list[str]:
    paras = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
    units: list[str] = []
    for p in paras:  # break very long paragraphs into sentences
        if tokens(p) > TARGET_TOKENS:
            units += [s for s in re.split(r"(?<=[.!?])\s+", p) if s]
        else:
            units.append(p)
    pieces: list[str] = []
    cur: list[str] = []
    for u in units:
        if cur and tokens(" ".join([*cur, u])) > TARGET_TOKENS:
            pieces.append("\n\n".join(cur))
            # overlap: carry trailing units worth about OVERLAP_TOKENS
            carry: list[str] = []
            for prev in reversed(cur):
                if tokens(" ".join([prev, *carry])) > OVERLAP_TOKENS:
                    break
                carry.insert(0, prev)
            cur = carry
        cur.append(u)
    if cur:
        pieces.append("\n\n".join(cur))
    return pieces


def chunk_text(text: str, title: str = "") -> list[Chunk]:
    """Chunks keep their heading path, and small neighbouring sections are merged."""
    chunks: list[Chunk] = []
    pending_head, pending = "", ""
    for heading, body in _sections(text) or [("", text)]:
        head = heading or title
        block = f"{heading}\n{body}" if heading else body
        if pending and tokens(pending + "\n\n" + block) <= TARGET_TOKENS:
            pending = pending + "\n\n" + block
            continue
        if pending:
            chunks.append(Chunk(len(chunks), pending_head, pending))
            pending = ""
        if tokens(block) > TARGET_TOKENS:
            for piece in _split_long(body):
                chunks.append(Chunk(len(chunks), head, f"{heading}\n{piece}" if heading else piece))
        else:
            pending_head, pending = head, block
    if pending:
        chunks.append(Chunk(len(chunks), pending_head, pending))
    return chunks
