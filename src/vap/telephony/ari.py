"""Minimal Asterisk REST Interface (ARI) client: just what the evals need."""

from __future__ import annotations

import httpx

from vap.config import Settings


class AriClient:
    def __init__(self, settings: Settings):
        self.base = f"http://{settings.ari_host}:{settings.ari_port}/ari"
        self._client = httpx.AsyncClient(
            auth=(settings.ari_user, settings.ari_password), timeout=10
        )

    async def close(self):
        await self._client.aclose()

    async def originate(
        self,
        endpoint: str,
        context: str,
        extension: str = "s",
        variables: dict[str, str] | None = None,
        caller_id: str | None = None,
        ring_timeout: int = 30,
    ) -> dict:
        params = {
            "endpoint": endpoint,
            "context": context,
            "extension": extension,
            "priority": 1,
            "timeout": ring_timeout,
        }
        if caller_id:
            params["callerId"] = caller_id
        r = await self._client.post(
            f"{self.base}/channels", params=params, json={"variables": variables or {}}
        )
        r.raise_for_status()
        return r.json()

    async def send_dtmf(self, channel_id: str, digits: str) -> None:
        r = await self._client.post(
            f"{self.base}/channels/{channel_id}/dtmf", params={"dtmf": digits, "between": 200}
        )
        r.raise_for_status()

    async def hangup(self, channel_id: str) -> None:
        r = await self._client.delete(f"{self.base}/channels/{channel_id}")
        if r.status_code not in (204, 404):
            r.raise_for_status()

    async def channels(self) -> list[dict]:
        r = await self._client.get(f"{self.base}/channels")
        r.raise_for_status()
        return r.json()

    async def info(self) -> dict:
        r = await self._client.get(f"{self.base}/asterisk/info")
        r.raise_for_status()
        return r.json()
