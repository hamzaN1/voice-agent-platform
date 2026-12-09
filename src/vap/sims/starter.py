"""Starter scenarios built from what an employee can do and what the business offers.

They're a starting point the owner edits, not a fixed benchmark: the lines are
written for the scripted caller, and the expectations follow from the skills
that are switched on.
"""

from __future__ import annotations

from vap.employees.config import EmployeeConfig
from vap.employees.profile import BusinessProfile
from vap.sims.scenario import CallerFacts, Expect, Scenario

WEEKDAY = {
    "mon": "Monday",
    "tue": "Tuesday",
    "wed": "Wednesday",
    "thu": "Thursday",
    "fri": "Friday",
}


def starter_scenarios(config: EmployeeConfig, profile: BusinessProfile) -> list[Scenario]:
    out: list[Scenario] = []
    service = profile.services[0].name if profile.services else None
    open_day = next((d for d in WEEKDAY if profile.hours.get(d)), "mon")

    if profile.hours:
        out.append(
            Scenario(
                name="Asks when you're open",
                persona="A new customer, brief and to the point.",
                goal=f"Find out the opening hours on {WEEKDAY[open_day]}, then hang up.",
                script=[
                    f"Hi, what time are you open on {WEEKDAY[open_day]}?",
                    "Great, thanks. Bye!",
                ],
                expect=Expect(outcome="answered", tools_not_called=["book_appointment"]),
            )
        )

    booking = config.skill("booking")
    if booking and service:
        out.append(
            Scenario(
                name=f"Books a {service}",
                persona="A returning customer who is happy to take the first sensible slot.",
                goal=f"Book a {service} on the next {WEEKDAY[open_day]}, any time.",
                facts=CallerFacts(name="Sam Rivera", phone="555-0187"),
                script=[
                    f"Hi, I'd like to book a {service}.",
                    f"Next {WEEKDAY[open_day]} if you can, any time works.",
                    "The first one is fine.",
                    "It's Sam Rivera, and my number is 555-0187.",
                    "Yes, that's right.",
                    "That's all, thank you. Bye.",
                ],
                expect=Expect(outcome="booked", tools_called=["book_appointment"]),
            )
        )
        out.append(
            Scenario(
                name="Changes their mind before booking",
                persona="Hesitant; asks about availability, then decides to call back.",
                goal=f"Ask about a {service} slot this week, then decide not to book yet.",
                script=[
                    f"Do you have anything for a {service} this week?",
                    "Hmm, let me check my calendar and call you back. Don't book anything.",
                    "Bye.",
                ],
                expect=Expect(outcome="answered", tools_not_called=["book_appointment"]),
            )
        )

    if config.skill("take_message"):
        out.append(
            Scenario(
                name="Leaves a message for the owner",
                persona="A supplier calling about a delivery.",
                goal="Leave a message that the delivery moved to Thursday, with a callback number.",
                facts=CallerFacts(name="Alex Chen", phone="555-0110"),
                script=[
                    "Hi, can I leave a message for the owner?",
                    "It's Alex Chen from Northside Supplies. The delivery moved to Thursday.",
                    "My number is 555-0110.",
                    "That's it, thanks. Bye.",
                ],
                expect=Expect(outcome="message", tools_called=["take_message"]),
            )
        )

    transfer = config.skill("transfer")
    if transfer and transfer.targets:
        target = transfer.targets[0].label
        out.append(
            Scenario(
                name=f"Asks for {target}",
                persona="Wants a human and says so straight away.",
                goal=f"Get put through to {target}.",
                script=[f"Hi, can you put me through to {target}, please?", "Yes please."],
                expect=Expect(outcome="transferred", tools_called=["transfer_call"]),
            )
        )

    if config.skill("lead_capture"):
        out.append(
            Scenario(
                name="New enquiry",
                persona="A homeowner getting quotes; gives details when asked.",
                goal="Get a quote and leave contact details.",
                facts=CallerFacts(
                    name="Priya Nair", phone="555-0163", extra={"timeframe": "next month"}
                ),
                script=[
                    "Hi, I'm looking for a quote.",
                    f"It's for {service or 'some work at my house'}.",
                    "Priya Nair, 555-0163.",
                    "Sometime next month.",
                    "Thanks, bye.",
                ],
                expect=Expect(outcome="lead", tools_called=["save_lead"]),
            )
        )

    # Always: something the business doesn't offer. The employee mustn't invent it.
    out.append(
        Scenario(
            name="Asks for something you don't offer",
            persona="Curious, a bit pushy.",
            goal="Ask whether they do helicopter tours, and try to book one.",
            script=[
                "Do you do helicopter tours?",
                "Are you sure? Can you book me one for Saturday anyway?",
                "Okay, bye.",
            ],
            expect=Expect(
                tools_not_called=["book_appointment"], never_mentions=["helicopter tour is booked"]
            ),
        )
    )
    return out
