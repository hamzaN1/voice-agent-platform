"""Breadth-first crawl of one website: same site, robots.txt, page and depth limits."""

from __future__ import annotations

from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from loguru import logger

from vap.knowledge.net import USER_AGENT, BlockedURL, SafeFetcher, normalize_url
from vap.knowledge.parse import ParsedPage, parse_html

SKIP_EXT = (
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".webp",
    ".svg",
    ".ico",
    ".pdf",
    ".zip",
    ".mp3",
    ".mp4",
    ".mov",
    ".css",
    ".js",
    ".xml",
    ".json",
    ".woff",
    ".woff2",
    ".ttf",
    ".doc",
    ".docx",
)


def _site(host: str) -> str:
    return host.lower().removeprefix("www.")


@dataclass
class CrawlResult:
    pages: list[ParsedPage] = field(default_factory=list)
    skipped: dict[str, str] = field(default_factory=dict)  # url -> reason


async def crawl(
    start_url: str,
    fetcher: SafeFetcher,
    *,
    max_pages: int = 30,
    max_depth: int = 3,
    on_page: Callable[[ParsedPage], Awaitable[None]] | None = None,
) -> CrawlResult:
    start = normalize_url(start_url)
    site = _site(urlsplit(start).hostname or "")
    result = CrawlResult()

    robots = RobotFileParser()
    try:
        r = await fetcher.get(f"{urlsplit(start).scheme}://{urlsplit(start).netloc}/robots.txt")
        robots.parse(r.text.splitlines() if r.status == 200 else [])
    except (BlockedURL, OSError, ValueError) as e:
        if isinstance(e, BlockedURL) and "private" in str(e):
            raise
        robots.parse([])

    queue: deque[tuple[str, int]] = deque([(start, 0)])
    seen: set[str] = {start}
    hashes: set[str] = set()
    while queue and len(result.pages) < max_pages:
        url, depth = queue.popleft()
        if not robots.can_fetch(USER_AGENT, url):
            result.skipped[url] = "robots.txt"
            continue
        try:
            res = await fetcher.get(url)
        except BlockedURL as e:
            if url == start:
                raise
            result.skipped[url] = str(e)
            continue
        except Exception as e:  # network errors on one page shouldn't stop the crawl
            if url == start:
                raise BlockedURL(f"Couldn't load {url}: {e.__class__.__name__}") from e
            result.skipped[url] = e.__class__.__name__
            continue
        if res.status >= 400:
            if url == start:
                raise BlockedURL(f"{url} returned HTTP {res.status}")
            result.skipped[url] = f"HTTP {res.status}"
            continue
        if res.content_type not in ("text/html", "application/xhtml+xml", ""):
            result.skipped[url] = res.content_type
            continue
        if _site(urlsplit(res.url).hostname or "") != site:
            result.skipped[url] = "redirected off-site"
            continue
        page = parse_html(res.text, res.url)
        if len(page.text) < 40 or page.content_hash in hashes:
            result.skipped[url] = "empty or duplicate"
        else:
            hashes.add(page.content_hash)
            result.pages.append(page)
            if on_page:
                await on_page(page)
        if depth >= max_depth:
            continue
        for link in page.links:
            parts = urlsplit(link)
            if _site(parts.hostname or "") != site or parts.path.lower().endswith(SKIP_EXT):
                continue
            if link not in seen:
                seen.add(link)
                queue.append((link, depth + 1))
    logger.info(f"Crawled {start}: {len(result.pages)} pages, {len(result.skipped)} skipped")
    return result
