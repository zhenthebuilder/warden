"""Warden: govern the deliverables of long-horizon agent tasks.

Write a *contract* (machine-checkable acceptance criteria), *verify* a
deliverable against it, *gate* acceptance, and *govern* the agent loop by
feeding failing-check evidence back until the contract passes.
"""

from .contract import Check, Contract, load_contract
from .verdict import CheckResult, Verdict
from .engine import evaluate
from .agent import ShellAgent, AgentResult
from .loop import govern, GovernResult

__version__ = "0.1.0"

__all__ = [
    "Check",
    "Contract",
    "load_contract",
    "CheckResult",
    "Verdict",
    "evaluate",
    "ShellAgent",
    "AgentResult",
    "govern",
    "GovernResult",
    "__version__",
]
