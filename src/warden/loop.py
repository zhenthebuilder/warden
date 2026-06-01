"""The governed loop: invoke an agent, gate on the contract, and on rejection
feed the failing-check evidence back to the agent until it passes or the retry
budget is exhausted.

The agent is assumed to act on the deliverable directory as a side effect
(e.g. a coding agent that writes/edits files in `workdir`). This matches how
real long-horizon agents operate.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, List, Optional

from .contract import Contract
from .engine import evaluate
from .verdict import Verdict


def default_feedback(verdict: Verdict) -> str:
    lines = [
        "",
        "--- GOVERNANCE FEEDBACK ---",
        "Your deliverable was REJECTED by the acceptance contract.",
        "Fix ONLY the failing checks below. Keep everything that already passes "
        "exactly as it is — do not rewrite or regress working parts.",
        "Return the COMPLETE corrected deliverable. Do not stop until all checks pass.",
        "",
    ]
    for r in verdict.failing:
        lines.append(f"[FAILED] {r.name} ({r.type}):")
        ev = (r.evidence or "").strip()
        for ln in ev.splitlines()[:12]:
            lines.append(f"    {ln}")
        lines.append("")
    return "\n".join(lines)


@dataclass
class GovernResult:
    accepted: bool
    iterations: int
    verdicts: List[Verdict] = field(default_factory=list)
    total_cost_usd: float = 0.0
    transcript: List[dict] = field(default_factory=list)

    @property
    def final(self) -> Optional[Verdict]:
        return self.verdicts[-1] if self.verdicts else None


def govern(
    contract: Contract,
    agent: Any,
    task_prompt: str,
    workdir: str = ".",
    max_iters: int = 3,
    backend: Optional[Any] = None,
    feedback_fn: Callable[[Verdict], str] = default_feedback,
    on_iteration: Optional[Callable[[int, Verdict], None]] = None,
    include_previous: bool = True,
) -> GovernResult:
    """Run the agent under contract governance.

    max_iters is the number of *additional* repair attempts after the first
    try (so the agent is invoked at most max_iters + 1 times).

    include_previous: carry the agent's previous output into the repair prompt
    so a *stateless* backend (e.g. a one-shot CLI call) repairs its prior work
    instead of regenerating blind. Essential for stateless agents; harmless for
    stateful ones.
    """
    res = GovernResult(accepted=False, iterations=0)
    prompt = task_prompt
    last_text = ""
    for i in range(max_iters + 1):
        ar = agent.run(prompt)
        last_text = getattr(ar, "text", "") or last_text
        res.total_cost_usd += getattr(ar, "cost_usd", 0.0)
        verdict = evaluate(contract, workdir=workdir, backend=backend)
        res.verdicts.append(verdict)
        res.iterations = i + 1
        res.transcript.append({
            "iteration": i,
            "agent_ok": getattr(ar, "ok", True),
            "agent_error": getattr(ar, "error", ""),
            "accepted": verdict.accepted,
            "verdict": verdict.to_dict(),
        })
        if on_iteration:
            on_iteration(i, verdict)
        if verdict.accepted:
            res.accepted = True
            break
        prev = ""
        if include_previous and last_text:
            prev = ("\n\n--- YOUR PREVIOUS DELIVERABLE (revise this; keep the "
                    "parts that already pass) ---\n" + last_text + "\n")
        prompt = task_prompt + prev + feedback_fn(verdict)
    return res
