"""Outbound webhooks: signed, retried, and safe to point anywhere public.

Each event becomes one delivery row per subscribed endpoint, so retries,
redelivery and the delivery log all work off the database. Requests go
through the same SSRF guard as the website crawler (resolve, refuse private
ranges, pin the IP); redirects are not followed.

Signature (Stripe-style, so receivers can reject replays):

    X-VAP-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from loguru import logger
from sqlalchemy import select

from vap.core.crypto import decrypt
from vap.core.db import system_session, tenant_session
from vap.core.jobs import enqueue, job
from vap.knowledge.net import BlockedURL, SafeFetcher
from vap.models import Webhook, WebhookDelivery

EVENTS = ("conversation.completed", "appointment.created", "message.created")
# Seconds to wait after attempt n fails (n = 1..). After the last, give up.
BACKOFF = (30, 120, 600, 3600, 6 * 3600)
SIGNATURE_TOLERANCE_S = 300

# Tests swap in a fetcher with a fake resolver and transport.
fetcher_factory: Callable[[], SafeFetcher] = lambda: SafeFetcher(timeout=10.0)  # noqa: E731


def new_secret() -> str:
    return "whsec_" + secrets.token_urlsafe(32)


def sign(secret: str, timestamp: int, body: bytes) -> str:
    mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return f"t={timestamp},v1={mac.hexdigest()}"


def verify(secret: str, header: str, body: bytes, now: int | None = None) -> bool:
    """What a receiver does (also used in tests and the docs)."""
    try:
        parts = dict(p.split("=", 1) for p in header.split(","))
        ts = int(parts["t"])
    except (ValueError, KeyError):
        return False
    if abs((now or int(time.time())) - ts) > SIGNATURE_TOLERANCE_S:
        return False
    expected = sign(secret, ts, body).split("v1=", 1)[1]
    return hmac.compare_digest(expected, parts.get("v1", ""))


def envelope(workspace_id: uuid.UUID, event: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": f"evt_{uuid.uuid4().hex}",
        "type": event,
        "created_at": datetime.now(UTC).isoformat(),
        "workspace_id": str(workspace_id),
        "data": data,
    }


async def emit(workspace_id: uuid.UUID, event: str, data: dict[str, Any]) -> int:
    """Queue `event` for every active endpoint subscribed to it. Call after the
    data it describes is committed. Returns the number of deliveries queued."""
    assert event in EVENTS, event
    ids: list[uuid.UUID] = []
    async with tenant_session(workspace_id=workspace_id) as s:
        hooks = (
            await s.execute(select(Webhook).where(Webhook.active, Webhook.events.contains([event])))
        ).scalars()
        for h in hooks:
            env = envelope(workspace_id, event, data)
            d = WebhookDelivery(
                workspace_id=workspace_id,
                webhook_id=h.id,
                event=event,
                event_id=env["id"],
                payload=env,
                next_attempt_at=datetime.now(UTC),
            )
            s.add(d)
            await s.flush()
            ids.append(d.id)
    for i in ids:
        await enqueue("deliver_webhook", workspace_id=str(workspace_id), delivery_id=str(i))
    return len(ids)


async def safe_emit(workspace_id: uuid.UUID, event: str, data: dict[str, Any]) -> None:
    """Webhooks must never break a call."""
    try:
        await emit(workspace_id, event, data)
    except Exception:
        logger.exception(f"Couldn't queue webhook {event}")


@job
async def deliver_webhook(workspace_id: str, delivery_id: str) -> None:
    ws, did = uuid.UUID(str(workspace_id)), uuid.UUID(str(delivery_id))
    async with tenant_session(workspace_id=ws) as s:
        d = await s.get(WebhookDelivery, did)
        if not d or d.status != "pending":
            return
        hook = await s.get(Webhook, d.webhook_id)
        url, secret_enc, active = hook.url, hook.secret_enc, hook.active
        body = json.dumps(d.payload, separators=(",", ":"), default=str).encode()
        event, event_id = d.event, d.event_id

    code: int | None = None
    error: str | None = None
    if not active:
        error = "Endpoint disabled"
    else:
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "vap-webhooks/1",
            "X-VAP-Event": event,
            "X-VAP-Delivery": event_id,
            "X-VAP-Signature": sign(decrypt(secret_enc), int(time.time()), body),
        }
        fetcher = fetcher_factory()
        try:
            r = await fetcher.post(url, body, headers)
            code = r.status_code
            if not 200 <= code < 300:
                error = f"HTTP {code}: {r.text[:200]}"
        except BlockedURL as e:
            error = str(e)
        except Exception as e:
            error = f"{type(e).__name__}: {e}"[:300]
        finally:
            await fetcher.aclose()

    retry_in: int | None = None
    async with tenant_session(workspace_id=ws) as s:
        d = await s.get(WebhookDelivery, did)
        d.attempts += 1
        d.last_status_code, d.last_error = code, error
        if error is None:
            d.status, d.delivered_at, d.next_attempt_at = "delivered", datetime.now(UTC), None
        elif d.attempts > len(BACKOFF) or not active:
            d.status, d.next_attempt_at = "failed", None
        else:
            retry_in = BACKOFF[d.attempts - 1]
            d.next_attempt_at = datetime.now(UTC) + timedelta(seconds=retry_in)
    if retry_in is not None:
        logger.info(f"Webhook {event_id} attempt failed ({error}); retry in {retry_in}s")
        await enqueue("deliver_webhook", defer=retry_in, workspace_id=str(ws), delivery_id=str(did))


@job
async def retry_due_webhooks() -> int:
    """Cron safety net: re-queue pending deliveries whose time has come (e.g. a
    deferred job lost in a restart). Cross-tenant, so it runs as the owner."""
    async with system_session() as s:
        rows = (
            await s.execute(
                select(WebhookDelivery.workspace_id, WebhookDelivery.id).where(
                    WebhookDelivery.status == "pending",
                    WebhookDelivery.next_attempt_at < datetime.now(UTC) - timedelta(seconds=60),
                )
            )
        ).all()
    for ws, did in rows:
        await enqueue("deliver_webhook", workspace_id=str(ws), delivery_id=str(did))
    return len(rows)
