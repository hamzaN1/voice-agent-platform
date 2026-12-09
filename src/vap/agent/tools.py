"""Tools the voice agent can call, bound to one call's state."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from loguru import logger
from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.frames.frames import EndWorkerFrame, FunctionCallResultProperties
from pipecat.services.llm_service import FunctionCallParams, LLMService

from vap.clinic.scheduling import CLINIC_INFO, SERVICES, BookingError, Clinic
from vap.store.db import Store


@dataclass
class CallState:
    call_id: str
    next_action: str = "hangup"  # what the dialplan does after AudioSocket returns
    transfer_to: str | None = None
    ended_by: str | None = None
    bookings: list[dict] = field(default_factory=list)


SCHEMAS = [
    FunctionSchema(
        name="check_availability",
        description=(
            "List open appointment start times for a service on a date. Always call this "
            "before offering times; never invent availability."
        ),
        properties={
            "date": {"type": "string", "description": "Date as YYYY-MM-DD."},
            "service": {"type": "string", "enum": list(SERVICES)},
            "part_of_day": {"type": "string", "enum": ["any", "morning", "afternoon"]},
        },
        required=["date", "service"],
    ),
    FunctionSchema(
        name="book_appointment",
        description=(
            "Book an appointment. Only call after the caller confirmed the service, date, time, "
            "their full name and phone number. The booking exists only if this returns a "
            "confirmation code."
        ),
        properties={
            "patient_name": {"type": "string"},
            "phone": {"type": "string", "description": "Callback number, digits."},
            "service": {"type": "string", "enum": list(SERVICES)},
            "date": {"type": "string", "description": "YYYY-MM-DD"},
            "time": {"type": "string", "description": "24-hour HH:MM"},
        },
        required=["patient_name", "phone", "service", "date", "time"],
    ),
    FunctionSchema(
        name="find_appointments",
        description="Look up a caller's upcoming appointments by phone number.",
        properties={"phone": {"type": "string"}},
        required=["phone"],
    ),
    FunctionSchema(
        name="cancel_appointment",
        description=(
            "Cancel an appointment by confirmation code. Requires the phone number on file."
        ),
        properties={
            "confirmation_code": {"type": "string"},
            "phone": {"type": "string"},
        },
        required=["confirmation_code", "phone"],
    ),
    FunctionSchema(
        name="get_clinic_info",
        description="Clinic facts: address, hours, insurance, prices, parking, cancellation.",
        properties={"topic": {"type": "string", "enum": list(CLINIC_INFO)}},
        required=["topic"],
    ),
    FunctionSchema(
        name="end_call",
        description=(
            "Hang up. Use when the caller is done. Say your goodbye in the same reply, "
            "before calling this."
        ),
        properties={},
        required=[],
    ),
]


def tools_schema() -> ToolsSchema:
    return ToolsSchema(standard_tools=SCHEMAS)


class AgentTools:
    def __init__(self, clinic: Clinic, store: Store, state: CallState):
        self.clinic = clinic
        self.store = store
        self.state = state

    def register(self, llm: LLMService) -> None:
        llm.register_function("check_availability", self.check_availability)
        llm.register_function("book_appointment", self.book_appointment)
        llm.register_function("find_appointments", self.find_appointments)
        llm.register_function("cancel_appointment", self.cancel_appointment)
        llm.register_function("get_clinic_info", self.get_clinic_info)
        llm.register_function("end_call", self.end_call)

    async def _reply(self, params: FunctionCallParams, result: Any, **props):
        self.store.add_transcript(
            self.state.call_id,
            "tool",
            json.dumps({"name": params.function_name, "args": params.arguments, "result": result}),
        )
        properties = FunctionCallResultProperties(**props) if props else None
        await params.result_callback(result, properties=properties)

    async def _guard(self, params: FunctionCallParams, fn) -> None:
        try:
            result = fn(**params.arguments)
        except BookingError as e:
            result = {"error": str(e)}
        except TypeError as e:
            result = {"error": f"bad arguments: {e}"}
        await self._reply(params, result)

    async def check_availability(self, params: FunctionCallParams):
        a = params.arguments
        await self._guard(
            params,
            lambda **_: self.clinic.check_availability(
                a.get("date", ""), a.get("service", ""), a.get("part_of_day", "any")
            ),
        )

    async def book_appointment(self, params: FunctionCallParams):
        a = params.arguments

        def run(**_):
            res = self.clinic.book(
                a.get("patient_name", ""),
                a.get("phone", ""),
                a.get("service", ""),
                a.get("date", ""),
                a.get("time", ""),
                call_id=self.state.call_id,
            )
            self.state.bookings.append(res)
            self.store.add_event(self.state.call_id, "booking", res)
            return res

        await self._guard(params, run)

    async def find_appointments(self, params: FunctionCallParams):
        await self._guard(
            params,
            lambda **_: {"appointments": self.clinic.find(params.arguments.get("phone", ""))},
        )

    async def cancel_appointment(self, params: FunctionCallParams):
        a = params.arguments

        def run(**_):
            res = self.clinic.cancel(
                a.get("confirmation_code", ""), a.get("phone", ""), call_id=self.state.call_id
            )
            self.store.add_event(self.state.call_id, "cancellation", res)
            return res

        await self._guard(params, run)

    async def get_clinic_info(self, params: FunctionCallParams):
        topic = params.arguments.get("topic", "")
        await self._reply(params, {"info": CLINIC_INFO.get(topic, "No information on that.")})

    async def end_call(self, params: FunctionCallParams):
        logger.info(f"Call {self.state.call_id}: agent ending call")
        self.state.ended_by = "agent"
        await self._reply(params, {"ok": True}, run_llm=False)
        # Downstream, so the goodbye already queued for TTS plays before the
        # pipeline ends and the transport tells Asterisk to hang up.
        await params.llm.push_frame(EndWorkerFrame())
