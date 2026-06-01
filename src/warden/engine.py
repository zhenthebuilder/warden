"""The evaluation engine: run a contract against a deliverable -> Verdict."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Optional

from .checks import CheckContext, get_check
from .contract import Contract
from .verdict import CheckResult, Verdict, ERROR


def evaluate(
    contract: Contract,
    workdir: str = ".",
    backend: Optional[Any] = None,
    timeout: int = 60,
) -> Verdict:
    """Evaluate every check in `contract` against the deliverable in `workdir`."""
    ctx = CheckContext(workdir=Path(workdir).resolve(), backend=backend, timeout=timeout)
    verdict = Verdict(contract=contract.name)
    for chk in contract.checks:
        fn = get_check(chk.type)
        start = time.time()
        if fn is None:
            verdict.results.append(CheckResult(
                name=chk.name, type=chk.type, status=ERROR, required=chk.required,
                evidence=f"unknown check type '{chk.type}'", duration_s=0.0,
            ))
            continue
        try:
            status, evidence = fn(chk.params, ctx)
        except Exception as e:  # noqa: BLE001
            status, evidence = ERROR, f"{type(e).__name__}: {e}"
        verdict.results.append(CheckResult(
            name=chk.name, type=chk.type, status=status, required=chk.required,
            evidence=evidence, duration_s=round(time.time() - start, 3),
        ))
    return verdict
