"""Workspace SIP trunks -> Asterisk PJSIP config.

Trunks are stored per workspace (password encrypted). This module renders
every active trunk into one include file that pjsip.conf pulls in with
``#tryinclude``, then asks Asterisk over ARI to reload PJSIP. The file lives
on the volume Asterisk mounts; the database stays the source of truth, and
the worker re-applies on start so a restarted Asterisk gets its trunks back.

Inbound calls from a trunk carry ``VAP_TRUNK=<endpoint>`` (``set_var``), and
the voice runtime only routes a DID to an employee in that same workspace.

Values are validated strictly before they get here (hostnames, digits,
usernames); the renderer still rejects anything that could break out of a
config line.
"""

from __future__ import annotations

import hashlib
import ipaddress
import os
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx
from loguru import logger
from sqlalchemy import select

from vap.config import get_settings
from vap.core.crypto import decrypt
from vap.core.db import system_session
from vap.core.jobs import job
from vap.models import SipTrunk

HOST_RE = re.compile(
    r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$"
)
USER_RE = re.compile(r"^[A-Za-z0-9_.+@-]{1,80}$")
FILE_NAME = "pjsip_workspaces.conf"


class TrunkError(ValueError):
    pass


def valid_host(host: str) -> str:
    host = host.strip().lower()
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if not HOST_RE.match(host):
            raise TrunkError("Enter a hostname like sip.carrier.com or an IP address") from None
        return host
    if not ip.is_global and not get_settings().allow_private_trunks:
        raise TrunkError("The trunk host must be a public address")
    return str(ip)


def valid_username(u: str) -> str:
    u = u.strip()
    if not USER_RE.match(u):
        raise TrunkError("Usernames can use letters, digits and _ . + @ -")
    return u


def valid_secret(p: str) -> str:
    if not p or len(p) > 128 or any(c in p for c in "\r\n\0") or not p.isprintable():
        raise TrunkError("Passwords must be 1-128 printable characters")
    return p


def e164_digits(number: str) -> str:
    """'+1 (555) 010-0142' -> '15550100142'. DIDs are stored as digits."""
    digits = re.sub(r"\D", "", number or "")
    if not 7 <= len(digits) <= 15:
        raise TrunkError("Enter a full phone number with country code, e.g. +1 555 010 0142")
    return digits


@dataclass
class RenderedTrunk:
    endpoint: str
    workspace: str
    host: str
    port: int
    transport: str
    username: str
    password: str
    register: bool
    caller_id: str | None


def _esc(value: str) -> str:
    """Asterisk config: ';' starts a comment unless escaped."""
    if any(c in value for c in "\r\n\0[]"):
        raise TrunkError("Invalid character in trunk settings")
    return value.replace("\\", "\\\\").replace(";", r"\;")


def render(trunks: list[RenderedTrunk]) -> str:
    out = [
        "; Managed by voice-agent-platform from each workspace's trunk settings.",
        "; Do not edit: changes are overwritten on the next apply.",
        "",
    ]
    for t in trunks:
        e, host = t.endpoint, f"{t.host}:{t.port}"
        transport = "transport-tcp" if t.transport == "tcp" else "transport-udp"
        out += [
            f"; ---- workspace {t.workspace}",
            f"[{e}-auth]",
            "type=auth",
            "auth_type=userpass",
            f"username={_esc(t.username)}",
            f"password={_esc(t.password)}",
            "",
            f"[{e}-aor]",
            "type=aor",
            f"contact=sip:{host}",
            "qualify_frequency=60",
            "",
            f"[{e}](endpoint-tpl)",
            "context=from-trunk",
            f"transport={transport}",
            f"outbound_auth={e}-auth",
            f"aors={e}-aor",
            f"from_user={_esc(t.caller_id or t.username)}",
            f"from_domain={t.host}",
            "send_pai=yes",
            "trust_id_inbound=no",
            f"set_var=VAP_TRUNK={e}",
            "",
            f"[{e}-identify]",
            "type=identify",
            f"endpoint={e}",
            f"match={t.host}",
            "",
        ]
        if t.register:
            out += [
                f"[{e}-reg]",
                "type=registration",
                f"transport={transport}",
                f"outbound_auth={e}-auth",
                f"server_uri=sip:{host}",
                f"client_uri=sip:{_esc(t.username)}@{host}",
                f"contact_user={_esc(t.caller_id or t.username)}",
                "retry_interval=60",
                "forbidden_retry_interval=300",
                "expiration=3600",
                "line=yes",
                f"endpoint={e}",
                "",
            ]
    return "\n".join(out) + "\n"


async def ari_reload() -> None:
    """Reload PJSIP (endpoints, auths, AORs) and outbound registrations."""
    s = get_settings()
    base = f"http://{s.ari_host}:{s.ari_port}/ari/asterisk/modules"
    async with httpx.AsyncClient(auth=(s.ari_user, s.ari_password), timeout=10) as c:
        for module in (
            "res_pjsip.so",
            "res_pjsip_outbound_registration.so",
            "res_pjsip_endpoint_identifier_ip.so",
        ):
            r = await c.put(f"{base}/{module}")
            if r.status_code not in (200, 204):
                raise RuntimeError(
                    f"Asterisk refused to reload {module}: HTTP {r.status_code} {r.text[:200]}"
                )


# Tests swap this for a recorder.
reloader: Callable[[], Awaitable[None]] = ari_reload


def config_path() -> Path:
    return get_settings().vap_data_dir / "asterisk" / FILE_NAME


@job
async def apply_trunks(force: bool = False) -> str:
    """Render all active trunks, write the include file if it changed, reload Asterisk.
    Cross-tenant by nature (one Asterisk), so it runs as the schema owner."""
    async with system_session() as s:
        rows = list(
            (
                await s.execute(
                    select(SipTrunk).where(SipTrunk.active).order_by(SipTrunk.created_at)
                )
            ).scalars()
        )
        trunks = [
            RenderedTrunk(
                endpoint=t.endpoint,
                workspace=str(t.workspace_id),
                host=t.host,
                port=t.port,
                transport=t.transport,
                username=t.username,
                password=decrypt(t.password_enc),
                register=t.register,
                caller_id=t.caller_id,
            )
            for t in rows
        ]
    text = render(trunks)
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    old = path.read_text() if path.exists() else ""
    changed = old != text
    if changed:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(text)
        os.chmod(tmp, 0o644)  # Asterisk runs as its own user in its container
        tmp.replace(path)
    error: str | None = None
    if changed or force:
        try:
            await reloader()
        except Exception as e:
            error = f"Saved, but Asterisk didn't reload: {e}"[:500]
            logger.warning(error)
    async with system_session() as s:
        for t in (await s.execute(select(SipTrunk))).scalars():
            t.applied_at = datetime.now(UTC) if error is None else t.applied_at
            t.apply_error = error
    digest = hashlib.sha256(text.encode()).hexdigest()[:12]
    logger.info(f"Trunks applied: {len(trunks)} active, config {digest}, changed={changed}")
    return digest
