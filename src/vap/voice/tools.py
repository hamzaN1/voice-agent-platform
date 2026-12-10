"""Tool execution for one call, independent of Pipecat.

``ToolRuntime.call(name, args)`` runs a tool the compiled employee offers and
returns a JSON-able result. Every call is recorded (``tool_calls``), which is
the audit trail and the ground truth for detecting unbacked promises. The
Pipecat adapter at the bottom wires it into an LLM service; phase 5's text
simulations call ``ToolRuntime`` directly.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from loguru import logger
from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.frames.frames import EndWorkerFrame, FunctionCallResultProperties
from pipecat.services.llm_service import FunctionCallParams, LLMService

from vap.core.db import tenant_session
from vap.employees.compiler import ToolSpec
from vap.models import Contact, Message
from vap.scheduling.scheduler import BookingError, Clock, Scheduler, digits
from vap.voice.recorder import Recorder
from vap.voice.setup import CallSetup

ENDING_TOOLS = {"end_call", "transfer_call"}


@dataclass
class CallState:
    next_action: str = "hangup"  # what the dialplan does after AudioSocket returns
    transfer_to: str | None = None
    transfer_label: str | None = None
    ended_by: str | None = None
    outcomes: list[str] = field(default_factory=list)
    # Transfers that rang out; the employee won't try the same person again.
    failed_transfers: list[str] = field(default_factory=list)
    # Carried across a transfer that came back: the conversation so far, where
    # turn numbering continues, and what the employee is told happened.
    messages: list[dict[str, Any]] = field(default_factory=list)
    next_turn_idx: int = 0
    resume_note: str | None = None
    resumes: int = 0
    active: bool = False
    started_at: float | None = None  # monotonic, first connect

    def transfer_failed(self, status: str) -> None:
        """The dialplan's Dial() ended without an answer: back to the employee."""
        who = self.transfer_label or "That person"
        if self.transfer_to:
            self.failed_transfers.append(self.transfer_to)
        if "transferred" in self.outcomes:
            self.outcomes.remove("transferred")
        why = {
            "BUSY": "was busy",
            "CONGESTION": "couldn't be reached",
            "CHANUNAVAIL": "couldn't be reached",
        }.get(status, "didn't answer")
        self.resume_note = (
            f"[System note: {who} {why}, so the caller is back with you. Apologise briefly, "
            "then offer to take a message or help another way. Don't transfer to them again.]"
        )
        self.next_action, self.ended_by, self.transfer_to = "hangup", None, None
        self.resumes += 1

    def outcome(self) -> str:
        for o in ("transferred", "booked", "cancelled", "lead", "message"):
            if o in self.outcomes:
                return o
        return "answered"


class ToolRuntime:
    def __init__(self, setup: CallSetup, state: CallState, recorder: Recorder | None, clock: Clock):
        self.setup = setup
        self.state = state
        self.recorder = recorder
        self.clock = clock
        self.specs: dict[str, ToolSpec] = {t.name: t for t in setup.compiled.tools}

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        started = time.perf_counter()
        ok = True
        if name not in self.specs:
            result: dict[str, Any] = {"error": f"Tool {name} is not available."}
            ok = False
        else:
            try:
                result = await getattr(self, f"_{name}")(**(args or {}))
            except BookingError as e:
                result, ok = {"error": str(e)}, False
            except TypeError as e:
                result, ok = {"error": f"Bad arguments: {e}"}, False
            except Exception:
                logger.exception(f"Tool {name} failed")
                result, ok = (
                    {"error": "Something went wrong. Apologize and offer a message."},
                    False,
                )
        ms = int((time.perf_counter() - started) * 1000)
        if self.recorder:
            self.recorder.tool_call(name, args or {}, result, ok, ms)
        return result

    async def _notify(self, event: str, data: dict[str, Any]) -> None:
        if self.setup.channel == "simulation":  # tests don't reach the customer's systems
            return
        from vap.webhooks import safe_emit

        await safe_emit(
            self.setup.workspace_id,
            event,
            {
                **data,
                "conversation_id": str(self.setup.conversation_id),
                "employee_id": str(self.setup.employee_id),
            },
        )

    def _scheduler(self, session) -> Scheduler:
        booking = self.setup.config.skill("booking")
        return Scheduler(
            session,
            self.setup.workspace_id,
            self.setup.profile,
            self.clock,
            allowed_services=(booking.services if booking else None) or None,
        )

    def _session(self):
        return tenant_session(workspace_id=self.setup.workspace_id)

    # -- booking ---------------------------------------------------------------
    async def _check_availability(self, date: str, service: str, part_of_day: str = "any"):
        async with self._session() as s:
            return await self._scheduler(s).availability(date, service, part_of_day)

    async def _book_appointment(
        self, name: str, phone: str, service: str, date: str, time: str, notes: str | None = None
    ):
        async with self._session() as s:
            res = await self._scheduler(s).book(
                name=name,
                phone=phone,
                service=service,
                day=date,
                at=time,
                notes=notes,
                conversation_id=self.setup.conversation_id,
                employee_id=self.setup.employee_id,
                contact_id=await self._remember_contact(s, phone, name),
            )
        self.state.outcomes.append("booked")
        await self._notify("appointment.created", {"appointment": res})
        return res

    async def _find_appointments(self, phone: str):
        async with self._session() as s:
            return {"appointments": await self._scheduler(s).find(phone)}

    async def _cancel_appointment(self, confirmation_code: str, phone: str):
        async with self._session() as s:
            res = await self._scheduler(s).cancel(confirmation_code, phone)
        self.state.outcomes.append("cancelled")
        return res

    # -- messages and leads ------------------------------------------------------
    async def _remember_contact(self, s, phone: str, name: str | None):
        """Upsert the caller in contacts so the next call greets them by name."""
        num = digits(phone)
        if len(num) < 7:
            return self.setup.contact_id
        from sqlalchemy import select

        contact = (
            await s.execute(
                select(Contact).where(
                    Contact.workspace_id == self.setup.workspace_id, Contact.phone == num
                )
            )
        ).scalar_one_or_none()
        if not contact:
            contact = Contact(workspace_id=self.setup.workspace_id, phone=num)
            s.add(contact)
        if name and name.strip():
            contact.name = name.strip()
        await s.flush()
        return contact.id

    async def _search_knowledge(self, query: str) -> dict[str, Any]:
        from vap.knowledge import service

        skill = self.setup.config.skill("knowledge")
        sources = list(skill.sources) if skill else []
        hits = await service.index_factory().search(
            self.setup.workspace_id, query, k=4, source_ids=sources or None
        )
        if not hits:
            return {"results": [], "note": "Nothing found. Say you don't know."}
        return {"results": [{"title": h.title, "text": h.text[:700]} for h in hits]}

    async def _take_message(self, name: str, phone: str, message: str, urgent: bool = False):
        if not (message or "").strip():
            raise BookingError("I need the message itself.")
        if len(digits(phone)) < 7:
            raise BookingError("I need a callback number with at least seven digits.")
        skill = self.setup.config.skill("take_message")
        keywords = [k.lower() for k in (skill.urgent_keywords if skill else [])]
        urgent = bool(urgent) or any(k in message.lower() for k in keywords)
        async with self._session() as s:
            contact_id = await self._remember_contact(s, phone, name)
            m = Message(
                workspace_id=self.setup.workspace_id,
                kind="message",
                conversation_id=self.setup.conversation_id,
                employee_id=self.setup.employee_id,
                contact_id=contact_id,
                name=(name or "").strip() or None,
                phone=digits(phone),
                body=message.strip(),
                urgent=urgent,
            )
            s.add(m)
            await s.flush()
        self.state.outcomes.append("message")
        await self._notify("message.created", {"message": _message_dict(m)})
        return {"ok": True, "message_id": str(m.id)[-6:], "urgent": urgent}

    async def _save_lead(self, summary: str = "", **fields: str):
        phone = fields.get("phone", "")
        if len(digits(phone)) < 7:
            raise BookingError("I need a callback number with at least seven digits.")
        async with self._session() as s:
            contact_id = await self._remember_contact(s, phone, fields.get("name"))
            m = Message(
                workspace_id=self.setup.workspace_id,
                kind="lead",
                conversation_id=self.setup.conversation_id,
                employee_id=self.setup.employee_id,
                contact_id=contact_id,
                name=fields.get("name"),
                phone=digits(phone),
                body=summary or fields.get("need", "New enquiry"),
                data=fields,
            )
            s.add(m)
            await s.flush()
        self.state.outcomes.append("lead")
        await self._notify("message.created", {"message": _message_dict(m)})
        return {"ok": True}

    # -- call control ---------------------------------------------------------------
    async def _transfer_call(self, target: str, reason: str = ""):
        skill = self.setup.config.skill("transfer")
        match = next(
            (t for t in (skill.targets if skill else []) if t.label.lower() == target.lower()),
            None,
        )
        if not match:
            raise BookingError(f"There's no one called {target} to transfer to.")
        if match.number in self.state.failed_transfers:
            raise BookingError(
                f"{match.label} didn't pick up a moment ago. Offer to take a message instead."
            )
        self.state.transfer_to = match.number
        self.state.transfer_label = match.label
        self.state.ended_by = "transfer"
        self.state.outcomes.append("transferred")
        if self.setup.channel == "phone":
            ring = skill.ring_seconds if skill else 25
            self.state.next_action = f"transfer:{ring}:{dial_string(match.number, self.setup)}"
            return {"ok": True, "transferring_to": match.label}
        # Browser test calls have no phone line to hand over: record and end.
        return {"ok": True, "transferring_to": match.label, "simulated": True}

    async def _end_call(self):
        self.state.ended_by = self.state.ended_by or "agent"
        return {"ok": True}


def _message_dict(m: Message) -> dict[str, Any]:
    return {
        "id": str(m.id),
        "kind": m.kind,
        "name": m.name,
        "phone": m.phone,
        "body": m.body,
        "urgent": m.urgent,
        "data": m.data or {},
    }


def tools_schema(specs: list[ToolSpec]) -> ToolsSchema:
    return ToolsSchema(
        standard_tools=[
            FunctionSchema(
                name=t.name,
                description=t.description,
                properties=t.properties,
                required=t.required,
            )
            for t in specs
        ]
    )


def dial_string(number: str, setup: CallSetup) -> str:
    """Asterisk Dial() target. Extensions ring locally; full numbers leave through
    the workspace's own trunk, or the platform trunk if it has none."""
    n = number.strip()
    if n.startswith("+") or len(digits(n)) >= 7:
        number = ("+" if n.startswith("+") else "") + digits(n)
        return f"PJSIP/{number}@{setup.trunk_endpoint or 'trunk'}"
    return f"PJSIP/{digits(n)}"


def register_tools(llm: LLMService, runtime: ToolRuntime) -> None:
    async def handler(params: FunctionCallParams):
        name = params.function_name
        result = await runtime.call(name, dict(params.arguments or {}))
        ends = name in ENDING_TOOLS and "error" not in result
        props = FunctionCallResultProperties(run_llm=False) if ends else None
        await params.result_callback(result, properties=props)
        if ends:
            logger.info(f"Conversation {runtime.setup.conversation_id}: {name}, ending")
            # Downstream, so the goodbye/handoff line already queued for TTS plays
            # before the pipeline ends and the transport hangs up.
            await params.llm.push_frame(EndWorkerFrame())

    for name in runtime.specs:
        llm.register_function(name, handler)
