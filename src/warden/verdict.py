"""Verdict data structures: the structured output of evaluating a contract."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field, asdict
from typing import List, Optional

PASS = "pass"
FAIL = "fail"
ERROR = "error"
SKIP = "skip"


@dataclass
class CheckResult:
    name: str
    type: str
    status: str  # pass | fail | error | skip
    required: bool = True
    evidence: str = ""
    duration_s: float = 0.0

    @property
    def ok(self) -> bool:
        return self.status == PASS

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Verdict:
    contract: str
    results: List[CheckResult] = field(default_factory=list)
    timestamp: float = field(default_factory=time.time)

    @property
    def accepted(self) -> bool:
        """A deliverable is accepted iff every *required* check passes."""
        for r in self.results:
            if r.required and r.status != PASS:
                return False
        return True

    @property
    def score(self) -> float:
        """Fraction of checks that passed (informational; gate uses `accepted`)."""
        if not self.results:
            return 0.0
        passed = sum(1 for r in self.results if r.status == PASS)
        return passed / len(self.results)

    @property
    def failing(self) -> List[CheckResult]:
        return [r for r in self.results if r.status != PASS]

    def to_dict(self) -> dict:
        return {
            "contract": self.contract,
            "accepted": self.accepted,
            "score": round(self.score, 4),
            "timestamp": self.timestamp,
            "results": [r.to_dict() for r in self.results],
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent)

    def render(self, color: bool = True) -> str:
        """Human-readable verdict for the terminal."""
        def c(code: str, s: str) -> str:
            return f"\033[{code}m{s}\033[0m" if color else s

        glyph = {PASS: c("32", "PASS"), FAIL: c("31", "FAIL"),
                 ERROR: c("33", "ERR "), SKIP: c("90", "SKIP")}
        lines = []
        head = c("1", f"Contract: {self.contract}")
        lines.append(head)
        for r in self.results:
            tag = "" if r.required else c("90", " (advisory)")
            lines.append(f"  [{glyph.get(r.status, r.status)}] {r.name}{tag}")
            if r.status != PASS and r.evidence:
                ev = r.evidence.strip().splitlines()
                preview = ev[:6]
                for ln in preview:
                    lines.append(c("90", f"        {ln[:200]}"))
                if len(ev) > 6:
                    lines.append(c("90", f"        ... ({len(ev) - 6} more lines)"))
        verdict = (c("1;32", "ACCEPTED") if self.accepted
                   else c("1;31", "REJECTED"))
        lines.append(f"Verdict: {verdict}  "
                     f"({sum(1 for r in self.results if r.ok)}/{len(self.results)} checks pass)")
        return "\n".join(lines)
