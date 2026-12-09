"""Outbound HTTP for user-supplied URLs, guarded against SSRF.

Every hop (including redirects and robots.txt) is resolved first; if any
address is private, loopback, link-local, multicast or reserved, the request
is refused. The connection is then pinned to the checked address (Host header
and TLS SNI keep the original name), so a DNS answer that changes between the
check and the connect (rebinding) can't redirect it.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

USER_AGENT = "VirtualEmployeesBot/0.1 (+knowledge import)"
MAX_BYTES = 3_000_000
MAX_REDIRECTS = 5

Resolver = Callable[[str, int], Awaitable[list[str]]]


class BlockedURL(Exception):
    """The URL is not allowed (scheme, address range, or too large)."""


async def system_resolver(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(
        host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
    )
    return sorted({i[4][0] for i in infos})


def is_public(ip: str) -> bool:
    addr = ipaddress.ip_address(ip.split("%", 1)[0])
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return addr.is_global and not addr.is_multicast


def normalize_url(raw: str) -> str:
    """Accept 'example.com' and 'https://Example.com/x#y'; return a clean http(s) URL."""
    raw = raw.strip()
    if "://" not in raw:
        raw = "https://" + raw
    try:
        parts = urlsplit(raw)
        parts.port  # noqa: B018  (validates the port)
    except ValueError:
        raise BlockedURL("That doesn't look like a web address") from None
    if parts.scheme not in ("http", "https"):
        raise BlockedURL(f"Only http and https URLs are allowed, not {parts.scheme}:")
    if not parts.hostname:
        raise BlockedURL("That doesn't look like a web address")
    if parts.username or parts.password:
        raise BlockedURL("URLs with credentials are not allowed")
    host = parts.hostname.lower().rstrip(".")
    netloc = host if parts.port is None else f"{host}:{parts.port}"
    if ":" in host:  # IPv6 literal
        netloc = f"[{host}]" if parts.port is None else f"[{host}]:{parts.port}"
    return urlunsplit((parts.scheme, netloc, parts.path or "/", parts.query, ""))


@dataclass
class Fetched:
    url: str  # final URL after redirects
    status: int
    content_type: str
    content: bytes

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")


class SafeFetcher:
    def __init__(
        self,
        resolver: Resolver = system_resolver,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 10.0,
    ):
        self.resolver = resolver
        self.client = httpx.AsyncClient(
            transport=transport,
            timeout=timeout,
            follow_redirects=False,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,*/*;q=0.5",
            },
        )

    async def aclose(self) -> None:
        await self.client.aclose()

    async def check(self, url: str) -> tuple[str, str]:
        """Return (url, pinned ip) or raise BlockedURL."""
        url = normalize_url(url)
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = parts.port or (443 if parts.scheme == "https" else 80)
        try:
            ips = await self.resolver(host, port)
        except OSError as e:
            raise BlockedURL(f"Couldn't find {host}") from e
        if not ips:
            raise BlockedURL(f"Couldn't find {host}")
        bad = [ip for ip in ips if not is_public(ip)]
        if bad:
            raise BlockedURL(f"{host} points to a private or reserved address")
        return url, ips[0]

    async def get(self, url: str) -> Fetched:
        for _ in range(MAX_REDIRECTS + 1):
            url, ip = await self.check(url)
            parts = urlsplit(url)
            host = parts.hostname or ""
            ip_host = f"[{ip}]" if ":" in ip else ip
            netloc = ip_host if parts.port is None else f"{ip_host}:{parts.port}"
            pinned = urlunsplit((parts.scheme, netloc, parts.path, parts.query, ""))
            headers = {"Host": parts.netloc}
            ext = {"sni_hostname": host} if parts.scheme == "https" else {}
            async with self.client.stream("GET", pinned, headers=headers, extensions=ext) as r:
                if r.status_code in (301, 302, 303, 307, 308) and "location" in r.headers:
                    url = urljoin(url, r.headers["location"])
                    continue
                declared = int(r.headers.get("content-length") or 0)
                if declared > MAX_BYTES:
                    raise BlockedURL("The page is too large")
                body = b""
                async for chunk in r.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise BlockedURL("The page is too large")
                return Fetched(
                    url=url,
                    status=r.status_code,
                    content_type=r.headers.get("content-type", "").split(";")[0].strip().lower(),
                    content=body,
                )
        raise BlockedURL("Too many redirects")

    async def post(self, url: str, content: bytes, headers: dict[str, str]) -> httpx.Response:
        """POST to a checked, pinned address. Redirects are not followed (webhooks)."""
        url, ip = await self.check(url)
        parts = urlsplit(url)
        ip_host = f"[{ip}]" if ":" in ip else ip
        netloc = ip_host if parts.port is None else f"{ip_host}:{parts.port}"
        pinned = urlunsplit((parts.scheme, netloc, parts.path, parts.query, ""))
        ext = {"sni_hostname": parts.hostname or ""} if parts.scheme == "https" else {}
        return await self.client.post(
            pinned,
            content=content,
            headers={**headers, "Host": parts.netloc},
            extensions=ext,
        )
