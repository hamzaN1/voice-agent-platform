"""How accurate is post-call analysis? Score it against simulation ground truth.

Simulations know what really happened: the scenario's expected outcome, and
the outcome the tool calls produced. Post-call analysis reads only the
transcript and the tool log. This compares the two for every analysed
simulated conversation in a workspace.

    python scripts/analysis_eval.py --workspace maple-grove-dental [--rerun]

Run a suite first (text mode is fine). ``--rerun`` re-analyses each
conversation with the current model before scoring. Needs ANTHROPIC_API_KEY.
"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter

from sqlalchemy import select

from vap.core.db import system_session
from vap.models import Conversation, ConversationAnalysis, SimResult, SimScenario, Workspace


async def main(slug: str, rerun: bool) -> None:
    async with system_session() as s:
        ws = (await s.execute(select(Workspace).where(Workspace.slug == slug))).scalar_one()
        rows = (
            await s.execute(
                select(SimResult, SimScenario, Conversation)
                .join(Conversation, Conversation.id == SimResult.conversation_id)
                .outerjoin(SimScenario, SimScenario.id == SimResult.scenario_id)
                .where(SimResult.workspace_id == ws.id)
            )
        ).all()
    if rerun:
        from vap.analytics.service import analyze_conversation

        for _r, _sc, conv in rows:
            await analyze_conversation(str(ws.id), str(conv.id), notify=False)

    pairs, unbacked_agree, n_unbacked = [], 0, 0
    async with system_session() as s:
        for r, sc, conv in rows:
            a = await s.get(ConversationAnalysis, conv.id)
            if not a or a.status != "done":
                continue
            truth = conv.outcome or "answered"
            expected = (sc.spec.get("expect") or {}).get("outcome") if sc else None
            pairs.append((truth, expected, a.outcome))
            n_unbacked += 1
            unbacked_agree += (a.unbacked_promises > 0) == (
                r.metrics.get("unbacked_promises", 0) > 0
            )
    if not pairs:
        print("No analysed simulated conversations. Run a suite with ANTHROPIC_API_KEY set.")
        return

    def acc(got) -> str:
        ok = sum(1 for t, p in got if t == p or (t == "answered" and p == "unresolved"))
        return f"{ok}/{len(got)} = {ok / len(got):.2f}"

    print(f"Analysed simulated conversations: {len(pairs)}")
    print("Outcome vs tool ground truth:   ", acc([(t, p) for t, _e, p in pairs]))
    with_exp = [(e, p) for _t, e, p in pairs if e]
    if with_exp:
        print("Outcome vs scenario expectation:", acc(with_exp))
    print(f"Unbacked-promise flag agrees with the simulation check: {unbacked_agree}/{n_unbacked}")
    print("\nConfusion (truth -> predicted):")
    for (t, p), n in Counter((t, p) for t, _e, p in pairs).most_common():
        print(f"  {t:12} -> {p:12} {n}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--rerun", action="store_true")
    a = ap.parse_args()
    asyncio.run(main(a.workspace, a.rerun))
