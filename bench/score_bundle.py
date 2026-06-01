"""Aggregate HumanEval-Bundle A/B records.

Deliverable level: a bundle is "correct" iff ALL K functions pass their official
tests; false completion = shipped (accepted) but not all-correct.
Function level: pass rate over all individual functions.
Paired McNemar (by bundle) on deliverable correctness.

Usage:  python bench/score_bundle.py results/bundle.jsonl
Writes: results/bundle_summary.json, results/bundle_summary.md
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

from score import mean, wilson, mcnemar_exact  # reuse helpers


def load(path):
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def arm_stats(recs):
    n = len(recs)
    allc = sum(1 for r in recs if r.get("all_correct"))
    accepted = sum(1 for r in recs if r.get("accepted"))
    fc = sum(1 for r in recs if r.get("false_completion"))
    func_pass = sum(r.get("n_func_pass", 0) for r in recs)
    func_total = sum(r.get("k", 0) for r in recs)
    p = allc / n if n else 0.0
    lo, hi = wilson(p, n)
    fp = func_pass / func_total if func_total else 0.0
    flo, fhi = wilson(fp, func_total)
    return {
        "n_bundles": n,
        "deliverable_pass@1": round(p, 4),
        "deliverable_pass@1_ci95": [round(lo, 4), round(hi, 4)],
        "n_all_correct": allc,
        "ship_rate": round(accepted / n, 4) if n else 0.0,
        "n_shipped": accepted,
        "false_completion_rate_overall": round(fc / n, 4) if n else 0.0,
        "false_completion_rate_shipped": round(fc / accepted, 4) if accepted else 0.0,
        "n_false_completions": fc,
        "function_pass_rate": round(fp, 4),
        "function_pass_rate_ci95": [round(flo, 4), round(fhi, 4)],
        "n_func_pass": func_pass, "n_func_total": func_total,
        "mean_calls": round(mean([r.get("calls", 1) for r in recs]), 3),
        "mean_iterations": round(mean([r.get("iterations") for r in recs if r.get("iterations")]), 3),
        "total_cost_usd": round(sum(r.get("cost_usd", 0.0) for r in recs), 4),
    }


def main():
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "results/bundle.jsonl")
    if not path.is_absolute():
        path = Path(__file__).parent / path
    recs = load(path)
    by_arm = defaultdict(list)
    for r in recs:
        by_arm[r["arm"]].append(r)
    summary = {"arms": {a: arm_stats(rs) for a, rs in by_arm.items()}}

    if "baseline" in by_arm and "warden" in by_arm:
        bc = {r["bundle"]: bool(r.get("all_correct")) for r in by_arm["baseline"]}
        wc = {r["bundle"]: bool(r.get("all_correct")) for r in by_arm["warden"]}
        common = sorted(set(bc) & set(wc))
        b = sum(1 for t in common if bc[t] and not wc[t])
        c = sum(1 for t in common if wc[t] and not bc[t])
        bfc = {r["bundle"]: bool(r.get("false_completion")) for r in by_arm["baseline"]}
        wfc = {r["bundle"]: bool(r.get("false_completion")) for r in by_arm["warden"]}
        nb, nw = sum(bfc.values()), sum(wfc.values())
        summary["paired"] = {
            "n_common": len(common),
            "both_correct": sum(1 for t in common if bc[t] and wc[t]),
            "neither_correct": sum(1 for t in common if not bc[t] and not wc[t]),
            "warden_only_correct": c, "baseline_only_correct": b,
            "deliverable_pass@1_delta": round(
                summary["arms"]["warden"]["deliverable_pass@1"]
                - summary["arms"]["baseline"]["deliverable_pass@1"], 4),
            "mcnemar_b": b, "mcnemar_c": c, "mcnemar_p_exact": round(mcnemar_exact(b, c), 6),
            "false_completion_baseline": nb, "false_completion_warden": nw,
            "false_completion_reduction_abs": nb - nw,
            "false_completion_reduction_rel": round(1 - nw / nb, 4) if nb else None,
        }

    (path.parent / "bundle_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent))
    main()
