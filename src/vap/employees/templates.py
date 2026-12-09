"""Generic role templates. A template is a starting point; every part is editable."""

from __future__ import annotations

from dataclasses import dataclass, field

from vap.employees.config import (
    BookingSkill,
    EmployeeConfig,
    KnowledgeSkill,
    LeadCaptureSkill,
    Persona,
    Rules,
    TakeMessageSkill,
    TransferSkill,
)


@dataclass(frozen=True)
class RoleTemplate:
    key: str
    name: str
    tagline: str
    description: str
    # Prompt scaffolding: the job, in the employee's own terms.
    job: str
    goals: tuple[str, ...]
    default_name: str
    default_voice: str
    make_skills: object = field(repr=False)  # () -> list[Skill]
    rules: Rules = field(default_factory=Rules)

    def default_config(self) -> EmployeeConfig:
        return EmployeeConfig(
            role=self.key,  # type: ignore[arg-type]
            persona=Persona(name=self.default_name, voice=self.default_voice),
            skills=self.make_skills(),  # type: ignore[operator]
            rules=self.rules.model_copy(deep=True),
        )


TEMPLATES: dict[str, RoleTemplate] = {
    t.key: t
    for t in [
        RoleTemplate(
            key="receptionist",
            name="Receptionist",
            tagline="Answers every call, handles questions, routes and takes messages.",
            description=(
                "The front desk. Greets callers, answers questions about the business, "
                "books appointments if you let it, puts callers through to the right person "
                "and takes a message when nobody is available."
            ),
            job="the receptionist who answers the phone",
            goals=(
                "Find out why the caller is calling.",
                "Answer questions using the business facts.",
                "Route the caller to a person, or take a message, when you can't help.",
            ),
            default_name="Robin",
            default_voice="aura-2-thalia-en",
            make_skills=lambda: [
                KnowledgeSkill(),
                TakeMessageSkill(),
                TransferSkill(
                    when=["the caller asks for a person", "the caller has a billing question"]
                ),
            ],
        ),
        RoleTemplate(
            key="appointment_setter",
            name="Appointment Setter",
            tagline="Books, reschedules and cancels appointments on your calendar.",
            description=(
                "Turns calls into bookings. Checks real availability, collects the caller's "
                "details, confirms everything and gives a confirmation code."
            ),
            job="the person who books, reschedules and cancels appointments",
            goals=(
                "Find the service the caller needs.",
                "Offer real open times and book the one they choose.",
                "Confirm the booking with its confirmation code.",
            ),
            default_name="Sam",
            default_voice="aura-2-andromeda-en",
            make_skills=lambda: [KnowledgeSkill(), BookingSkill(), TakeMessageSkill()],
        ),
        RoleTemplate(
            key="lead_qualifier",
            name="Lead Qualifier",
            tagline="Captures new enquiries and books a callback or consultation.",
            description=(
                "For businesses where every new caller is a potential customer. Learns what "
                "they need, when, and how to reach them, and books a consultation if you "
                "offer one."
            ),
            job="the person who handles new customer enquiries",
            goals=(
                "Understand what the caller needs and how soon.",
                "Collect their contact details.",
                "Book a consultation if one is offered; otherwise promise a callback.",
            ),
            default_name="Jordan",
            default_voice="aura-2-apollo-en",
            make_skills=lambda: [
                KnowledgeSkill(),
                LeadCaptureSkill(),
                BookingSkill(),
            ],
        ),
        RoleTemplate(
            key="after_hours",
            name="After-hours Answering",
            tagline="Covers nights and weekends: messages, urgent issues, opening hours.",
            description=(
                "Picks up when you're closed. Tells callers when you're open, takes detailed "
                "messages, and flags urgent ones (or puts them through to an on-call number)."
            ),
            job="the after-hours answering service",
            goals=(
                "Tell the caller the business is closed and when it reopens.",
                "Take a complete message, and mark it urgent when it is.",
                "Put truly urgent callers through to the on-call number if one is set.",
            ),
            default_name="Casey",
            default_voice="aura-2-orion-en",
            make_skills=lambda: [
                KnowledgeSkill(),
                TakeMessageSkill(urgent_keywords=["emergency", "urgent", "leak", "pain"]),
            ],
            rules=Rules(after_hours="take_message"),
        ),
        RoleTemplate(
            key="support",
            name="Support Agent",
            tagline="Answers customers' questions and escalates what it can't solve.",
            description=(
                "Helps existing customers. Answers from your policies and FAQs, logs the "
                "issue as a message for your team, and hands off to a person when needed."
            ),
            job="the customer support agent",
            goals=(
                "Understand the customer's problem.",
                "Solve it with the business facts when you can.",
                "Otherwise log the issue and tell them what happens next, or transfer.",
            ),
            default_name="Alex",
            default_voice="aura-2-helena-en",
            make_skills=lambda: [KnowledgeSkill(), TakeMessageSkill(), TransferSkill()],
        ),
    ]
}


def get_template(key: str) -> RoleTemplate:
    try:
        return TEMPLATES[key]
    except KeyError:
        raise ValueError(f"Unknown role '{key}'") from None
