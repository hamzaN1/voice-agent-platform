"""A fake website, DNS and structured LLM for knowledge tests (no network, no keys)."""

from __future__ import annotations

from pathlib import Path

import httpx

from vap.knowledge.net import SafeFetcher

SITE = Path(__file__).parent / "fixtures" / "site"
PUBLIC_IP = "93.184.216.34"

DNS = {
    "harborplumbing.example": [PUBLIC_IP],
    "www.harborplumbing.example": [PUBLIC_IP],
    "evil.example": [PUBLIC_IP],
    "internal.example": ["10.0.0.5"],
    "localhost": ["127.0.0.1"],
    "rebind.example": [PUBLIC_IP, "127.0.0.1"],
    "metadata.example": ["169.254.169.254"],
    "v6local.example": ["::1"],
    "mapped.example": ["::ffff:10.0.0.1"],
}


async def fake_resolver(host: str, port: int) -> list[str]:
    if host in DNS:
        return DNS[host]
    try:  # IP literals resolve to themselves
        import ipaddress

        ipaddress.ip_address(host)
        return [host]
    except ValueError:
        raise OSError(f"NXDOMAIN {host}") from None


def _site_file(path: str) -> Path | None:
    path = path.rstrip("/") or "/"
    candidates = {
        "/": "index.html",
        "/robots.txt": "robots.txt",
    }
    rel = candidates.get(path) or path.lstrip("/")
    for c in (rel, rel + ".html", rel + "/index.html"):
        f = SITE / c
        if f.is_file():
            return f
    return None


def site_handler(request: httpx.Request) -> httpx.Response:
    host = request.headers["host"].split(":")[0]
    if host == "evil.example":  # redirect to an internal host
        return httpx.Response(302, headers={"location": "http://internal.example/secrets"})
    if host == "www.harborplumbing.example":
        return httpx.Response(
            301, headers={"location": f"https://harborplumbing.example{request.url.path}"}
        )
    if host != "harborplumbing.example":
        return httpx.Response(599, text=f"unexpected host {host}")
    f = _site_file(request.url.path)
    if f is None:
        return httpx.Response(404, text="not found")
    ctype = "text/plain" if f.suffix == ".txt" else "text/html; charset=utf-8"
    return httpx.Response(200, content=f.read_bytes(), headers={"content-type": ctype})


def fake_fetcher() -> SafeFetcher:
    return SafeFetcher(resolver=fake_resolver, transport=httpx.MockTransport(site_handler))


class FakeStructuredLLM:
    name = "fake"

    def __init__(self, answer):
        self.answer = answer
        self.prompts: list[str] = []

    async def parse(self, *, system, prompt, schema, max_tokens=8000):
        self.prompts.append(prompt)
        return schema.model_validate(self.answer(prompt) if callable(self.answer) else self.answer)
