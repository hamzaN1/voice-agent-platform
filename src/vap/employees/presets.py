"""Sample business profiles per industry (all fictional), for demos and pre-fill."""

from __future__ import annotations

from vap.employees.profile import BusinessProfile

_WEEKDAY_SPLIT = [{"opens": "09:00", "closes": "12:00"}, {"opens": "13:00", "closes": "17:00"}]

PRESETS: dict[str, dict] = {
    "dental": {
        "description": (
            "Maple Grove Dental is a family dental clinic offering cleanings, checkups, "
            "fillings and cosmetic consultations."
        ),
        "address": "214 Orchard Lane, Suite 3, Maple Grove",
        "phone": "555-0142",
        "hours": {
            "mon": _WEEKDAY_SPLIT,
            "tue": _WEEKDAY_SPLIT,
            "wed": _WEEKDAY_SPLIT,
            "thu": [{"opens": "09:00", "closes": "12:00"}, {"opens": "13:00", "closes": "19:00"}],
            "fri": [{"opens": "09:00", "closes": "12:00"}, {"opens": "13:00", "closes": "16:00"}],
            "sat": [{"opens": "09:00", "closes": "13:00"}],
        },
        "services": [
            {"name": "Cleaning", "duration_min": 60, "price": "$140 self-pay"},
            {"name": "Checkup", "duration_min": 30, "price": "$75"},
            {"name": "Filling", "duration_min": 60, "price": "Depends on the tooth"},
            {"name": "Whitening consultation", "duration_min": 30, "price": "Free"},
            {"name": "Emergency visit", "duration_min": 30},
        ],
        "policies": [
            {
                "title": "Insurance",
                "text": (
                    "We accept most PPO plans, including Delta Dental PPO, Cigna PPO and "
                    "MetLife. We don't accept HMO plans. Self-pay patients get 10 percent off."
                ),
            },
            {"title": "Cancellations", "text": "Please give 24 hours notice to cancel."},
            {
                "title": "Parking",
                "text": "Free parking behind the building, enter on Birch Street.",
            },
        ],
        "faqs": [
            {
                "question": "Do you see children?",
                "answer": "Yes, we see patients from age three.",
            }
        ],
        "booking": {"slot_minutes": 30, "min_notice_minutes": 60, "capacity": 1},
    },
    "salon": {
        "description": "Sunset Salon is a hair and nail salon.",
        "address": "88 Harbor Road, Bayview",
        "hours": {d: [{"opens": "10:00", "closes": "19:00"}] for d in ["tue", "wed", "thu", "fri"]}
        | {"sat": [{"opens": "09:00", "closes": "17:00"}]},
        "services": [
            {"name": "Women's haircut", "duration_min": 60, "price": "from $65"},
            {"name": "Men's haircut", "duration_min": 30, "price": "$40"},
            {"name": "Color", "duration_min": 120, "price": "from $120"},
            {"name": "Manicure", "duration_min": 45, "price": "$35"},
        ],
        "policies": [
            {"title": "Late arrivals", "text": "Arriving 15 minutes late may mean rescheduling."}
        ],
        "booking": {"slot_minutes": 15, "min_notice_minutes": 120, "capacity": 3},
    },
    "home_services": {
        "description": "Harbor Plumbing & Heating fixes leaks, water heaters and furnaces.",
        "address": "Serving the Bayview area",
        "hours": {
            d: [{"opens": "08:00", "closes": "18:00"}] for d in ["mon", "tue", "wed", "thu", "fri"]
        },
        "services": [
            {"name": "Estimate visit", "duration_min": 60, "price": "Free"},
            {"name": "Repair visit", "duration_min": 120, "price": "$95 call-out plus parts"},
        ],
        "policies": [
            {
                "title": "Emergencies",
                "text": "For burst pipes or gas smells we dispatch an on-call technician 24/7.",
            }
        ],
        "booking": {"slot_minutes": 60, "min_notice_minutes": 240, "capacity": 2},
    },
    "restaurant": {
        "description": "Olive & Ember is a Mediterranean restaurant with a wood-fired grill.",
        "address": "12 Market Street, Old Town",
        "hours": {
            d: [{"opens": "17:00", "closes": "22:00"}]
            for d in ["tue", "wed", "thu", "fri", "sat", "sun"]
        },
        "services": [
            {"name": "Table for 2", "duration_min": 90},
            {"name": "Table for 4", "duration_min": 90},
            {"name": "Table for 6 to 8", "duration_min": 120},
        ],
        "policies": [{"title": "Large groups", "text": "Groups over 8 please email us."}],
        "booking": {"slot_minutes": 15, "min_notice_minutes": 60, "capacity": 6},
    },
}


def preset_profile(industry: str | None) -> BusinessProfile | None:
    data = PRESETS.get(industry or "")
    return BusinessProfile.model_validate(data) if data else None
