"""Turn HTML, PDF and plain-text files into clean markdown-ish text."""

from __future__ import annotations

import hashlib
import io
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit, urlunsplit

import lxml.html
import trafilatura

MAX_DOC_CHARS = 200_000


@dataclass
class ParsedPage:
    url: str
    title: str
    text: str
    links: list[str] = field(default_factory=list)

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()


def _squeeze(text: str) -> str:
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()[:MAX_DOC_CHARS]


def parse_html(html: str, url: str) -> ParsedPage:
    try:
        tree = lxml.html.fromstring(html)
    except (lxml.etree.ParserError, ValueError):
        return ParsedPage(url=url, title="", text="")
    title = (tree.findtext(".//title") or "").strip()
    links: list[str] = []
    for el in tree.iterfind(".//a[@href]"):
        href = el.get("href", "").strip()
        if not href or href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        absolute = urljoin(url, href)
        parts = urlsplit(absolute)
        if parts.scheme in ("http", "https"):
            links.append(
                urlunsplit((parts.scheme, parts.netloc.lower(), parts.path or "/", parts.query, ""))
            )
    text = trafilatura.extract(
        html,
        url=url,
        output_format="markdown",
        include_tables=True,
        include_links=False,
        include_images=False,
        favor_recall=True,
    )
    if not text:  # tiny or unusual pages: fall back to all visible text
        for bad in tree.xpath("//script|//style|//noscript|//nav|//footer"):
            bad.drop_tree()
        text = tree.text_content()
    return ParsedPage(
        url=url, title=title or _first_heading(text), text=_squeeze(text or ""), links=links
    )


def _first_heading(text: str | None) -> str:
    for line in (text or "").splitlines():
        line = line.strip("# ").strip()
        if line:
            return line[:200]
    return ""


def parse_pdf(data: bytes, name: str) -> ParsedPage:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    pages = [(p.extract_text() or "") for p in reader.pages]
    title = (reader.metadata.title if reader.metadata else None) or name
    return ParsedPage(url=name, title=str(title), text=_squeeze("\n\n".join(pages)))


def parse_file(data: bytes, filename: str, content_type: str = "") -> ParsedPage:
    lower = filename.lower()
    if lower.endswith(".pdf") or content_type == "application/pdf":
        return parse_pdf(data, filename)
    text = data.decode("utf-8", errors="replace")
    if lower.endswith((".html", ".htm")) or content_type == "text/html":
        page = parse_html(text, filename)
        page.links = []
        return page
    return ParsedPage(url=filename, title=_first_heading(text) or filename, text=_squeeze(text))


SUPPORTED_FILES = (".pdf", ".txt", ".md", ".markdown", ".html", ".htm", ".csv")
