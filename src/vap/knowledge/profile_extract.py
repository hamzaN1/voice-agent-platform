"""Draft a BusinessProfile from crawled pages, with per-section citations.

The model sees numbered pages and cites page numbers, never raw URLs, so a
citation can only point at a page that was actually crawled. Everything it
returns is re-validated against the BusinessProfile rules; invalid pieces are
dropped rather than failing the whole draft. The owner reviews the draft and
applies it section by section.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, ValidationError

from vap.employees.profile import BusinessProfile, Faq, Interval, Policy, Service
from vap.knowledge.parse import ParsedPage
from vap.llm import StructuredLLM

PAGE_CHARS = 6000
TOTAL_CHARS = 120_000
SECTIONS = ["about", "contact", "hours", "services", "policies", "faqs"]


class XInterval(BaseModel):
    opens: str = Field(description="24h HH:MM")
    closes: str = Field(description="24h HH:MM")


class XHours(BaseModel):
    mon: list[XInterval]
    tue: list[XInterval]
    wed: list[XInterval]
    thu: list[XInterval]
    fri: list[XInterval]
    sat: list[XInterval]
    sun: list[XInterval]


class XService(BaseModel):
    name: str
    duration_min: int | None = Field(description="Minutes, only if stated")
    price: str | None = Field(description="As written, e.g. '$140' or 'from $90'")
    description: str | None


class XPolicy(BaseModel):
    title: str
    text: str


class XFaq(BaseModel):
    question: str
    answer: str


class ExtractedProfile(BaseModel):
    business_name: str | None
    description: str = Field(
        description="Two or three plain sentences: what the business is and does"
    )
    description_pages: list[int]
    address: str | None
    phone: str | None
    email: str | None
    contact_pages: list[int]
    hours: XHours | None = Field(description="Null if the site doesn't state opening hours")
    hours_pages: list[int]
    services: list[XService]
    services_pages: list[int]
    policies: list[XPolicy] = Field(
        description="Cancellation, payment, insurance, parking and similar"
    )
    policies_pages: list[int]
    faqs: list[XFaq] = Field(description="Questions customers would ask, answered from the site")
    faqs_pages: list[int]


SYSTEM = """You turn a small business's website into a structured profile that its phone \
receptionist will rely on. Use only what the pages say: never guess hours, prices or \
policies. Leave a field null or a list empty when the site doesn't say. Write text the \
way a receptionist would say it to a caller. For each section, list the numbers of the \
pages you took it from."""


def build_prompt(pages: list[ParsedPage], website: str) -> str:
    parts = [f"Website: {website}\n"]
    total = 0
    for i, p in enumerate(pages, 1):
        body = p.text[:PAGE_CHARS]
        if total + len(body) > TOTAL_CHARS:
            break
        total += len(body)
        parts.append(f"<page number={i} url={p.url!r} title={p.title!r}>\n{body}\n</page>")
    parts.append("Extract the business profile.")
    return "\n\n".join(parts)


def _valid(model_cls, items: list[dict[str, Any]]) -> list[Any]:
    out = []
    for it in items:
        try:
            out.append(model_cls.model_validate(it))
        except ValidationError:
            continue
    return out


def to_profile(
    x: ExtractedProfile, pages: list[ParsedPage], website: str
) -> tuple[BusinessProfile, dict[str, list[str]]]:
    urls = [p.url for p in pages]

    def cite(nums: list[int]) -> list[str]:
        return sorted({urls[n - 1] for n in nums if 1 <= n <= len(urls)})

    hours: dict[str, list[Interval]] = {}
    if x.hours:
        for day, ivs in x.hours.model_dump().items():
            good = _valid(Interval, ivs)
            # keep the day only if the whole day validates as a set (no overlaps)
            try:
                BusinessProfile(hours={day: good})
                if good:
                    hours[day] = good
            except ValidationError:
                continue
    services = _valid(
        Service,
        [
            {
                "name": s.name.strip(),
                "duration_min": s.duration_min
                if s.duration_min and 5 <= s.duration_min <= 480
                else 30,
                "price": (s.price or None) and s.price[:80],
                "description": (s.description or None) and s.description[:500],
                "bookable": True,
            }
            for s in x.services
        ],
    )
    seen: set[str] = set()
    services = [s for s in services if not (s.name.lower() in seen or seen.add(s.name.lower()))]
    profile = BusinessProfile(
        description=(x.description or "")[:2000],
        address=(x.address or "")[:300],
        phone=(x.phone or "")[:40],
        email=(x.email or "")[:200],
        website=website[:300],
        hours=hours,
        services=services[:100],
        policies=_valid(Policy, [p.model_dump() for p in x.policies])[:50],
        faqs=_valid(Faq, [f.model_dump() for f in x.faqs])[:200],
    )
    citations = {
        "about": cite(x.description_pages),
        "contact": cite(x.contact_pages),
        "hours": cite(x.hours_pages) if hours else [],
        "services": cite(x.services_pages) if services else [],
        "policies": cite(x.policies_pages) if profile.policies else [],
        "faqs": cite(x.faqs_pages) if profile.faqs else [],
    }
    return profile, citations


async def extract_profile(
    llm: StructuredLLM, pages: list[ParsedPage], website: str
) -> tuple[BusinessProfile, dict[str, list[str]], str | None]:
    """Return (draft profile, citations, business name as the site states it)."""
    x = await llm.parse(system=SYSTEM, prompt=build_prompt(pages, website), schema=ExtractedProfile)
    profile, citations = to_profile(x, pages, website)
    return profile, citations, x.business_name


def merge_sections(
    current: BusinessProfile, draft: BusinessProfile, sections: list[str]
) -> BusinessProfile:
    """Apply chosen sections of a draft onto the current profile."""
    data = current.model_dump()
    d = draft.model_dump()
    if "about" in sections:
        data["description"] = d["description"]
    if "contact" in sections:
        for k in ("address", "phone", "email", "website"):
            if d[k]:
                data[k] = d[k]
    for section, key in (
        ("hours", "hours"),
        ("services", "services"),
        ("policies", "policies"),
        ("faqs", "faqs"),
    ):
        if section in sections:
            data[key] = d[key]
    return BusinessProfile.model_validate(data)
