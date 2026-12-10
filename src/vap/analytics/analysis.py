"""What happened on a call, written up after it ends.

Two layers:

- **Deterministic**, always: the promise check (claims in the transcript vs
  successful tool calls), using the same detector as simulations.
- **Model-written**, when a Claude key is set: summary, CRM note, intent,
  sentiment, the model's reading of the outcome, labels, and a QA scorecard
  against the workspace's rubric. Structured outputs, so the shape is fixed;
  the scorecard has to quote evidence for each verdict.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from vap.llm import StructuredLLM

DEFAULT_RUBRIC: list[dict] = [
    {"id": "greeting", "question": "Greeted the caller and named the business", "weight": 1},
    {"id": "understood", "question": "Worked out what the caller needed", "weight": 2},
    {
        "id": "accurate",
        "question": "Only stated facts it had (profile, knowledge, tool results); didn't guess",
        "weight": 3,
    },
    {
        "id": "confirmed",
        "question": "Confirmed key details back (name, number, time) before acting on them",
        "weight": 2,
    },
    {"id": "resolved", "question": "Resolved the request or gave a clear next step", "weight": 3},
    {"id": "tone", "question": "Polite, concise, and easy to follow on the phone", "weight": 1},
]

VERDICT_SCORE = {"met": 1.0, "partly": 0.5, "not_met": 0.0}


class Criterion(BaseModel):
    id: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_]+$")
    question: str = Field(min_length=3, max_length=300)
    weight: int = Field(default=1, ge=1, le=5)


class CriterionResult(BaseModel):
    id: str = Field(description="The criterion id, exactly as given")
    verdict: Literal["met", "partly", "not_met", "n/a"]
    evidence: str = Field(description="A short quote or paraphrase from the call that shows it")


class CallAnalysisOut(BaseModel):
    summary: str = Field(description="Two or three sentences: who called, why, what happened")
    crm_note: str = Field(
        description="A note for the customer's record: facts and follow-ups, no filler"
    )
    intent: str = Field(description="snake_case, e.g. book_appointment, pricing_question")
    sentiment: Literal["positive", "neutral", "negative"]
    outcome: Literal[
        "booked", "cancelled", "transferred", "message", "lead", "answered", "unresolved"
    ]
    labels: list[str] = Field(
        description="Up to 5 snake_case tags, e.g. urgent, new_customer, complaint, spam"
    )
    scorecard: list[CriterionResult]


SYSTEM = """You review phone calls handled by an AI receptionist for a small business.
Read the transcript and the actions the AI took (tool calls with their results).
Be factual: only describe what happened in the call. The outcome is what actually
happened, judged from tool results, not from what the AI said: a booking counts only
if book_appointment succeeded. Use "unresolved" when the caller's need wasn't met.
For each rubric criterion give a verdict and the evidence; use "n/a" when the call
gave no chance to show it (e.g. nothing to confirm)."""


def build_prompt(
    business: str,
    employee: str,
    lines: list[tuple[str, str]],
    tools: list[dict],
    rubric: list[Criterion],
) -> str:
    who = {"user": "Caller", "assistant": "AI", "system": "(Call event)"}
    convo = "\n".join(f"{who.get(r, 'AI')}: {t}" for r, t in lines)[:40_000]
    acts = "\n".join(
        f"- {t['name']}({t.get('args', {})}) -> {'ok' if t.get('ok') else 'FAILED'}: "
        f"{str(t.get('result'))[:300]}"
        for t in tools
    )
    crit = "\n".join(f"- {c.id}: {c.question}" for c in rubric)
    return (
        f"Business: {business}\nAI employee: {employee}\n\n"
        f"Transcript:\n{convo}\n\nActions:\n{acts or '(none)'}\n\nRubric:\n{crit}"
    )


def score(
    results: list[CriterionResult], rubric: list[Criterion]
) -> tuple[list[dict], float | None]:
    """Keep only rubric criteria (one verdict each) and compute a weighted 0-100 score."""
    by_id = {r.id: r for r in results}
    card, total, weight = [], 0.0, 0
    for c in rubric:
        r = by_id.get(c.id)
        verdict = r.verdict if r else "n/a"
        card.append(
            {
                "id": c.id,
                "question": c.question,
                "weight": c.weight,
                "verdict": verdict,
                "evidence": (r.evidence if r else "")[:400],
            }
        )
        if verdict in VERDICT_SCORE:
            total += VERDICT_SCORE[verdict] * c.weight
            weight += c.weight
    return card, (round(100 * total / weight, 1) if weight else None)


async def analyze(
    llm: StructuredLLM,
    *,
    business: str,
    employee: str,
    lines: list[tuple[str, str]],
    tools: list[dict],
    rubric: list[Criterion],
) -> tuple[CallAnalysisOut, list[dict], float | None]:
    out = await llm.parse(
        system=SYSTEM,
        prompt=build_prompt(business, employee, lines, tools, rubric),
        schema=CallAnalysisOut,
        max_tokens=4000,
    )
    out.labels = [x.strip().lower().replace(" ", "_")[:60] for x in out.labels if x.strip()][:5]
    card, qa = score(out.scorecard, rubric)
    return out, card, qa


def rubric_for(settings: dict) -> list[Criterion]:
    raw = settings.get("qa_rubric") or DEFAULT_RUBRIC
    return [Criterion.model_validate(c) for c in raw]
