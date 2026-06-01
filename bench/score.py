"""Aggregate raw A/B records into summary statistics.

Computes per-arm pass@1, acceptance/ship rate, false-completion rate, mean model
calls and cost, plus a *paired* analysis (same tasks both arms): McNemar's exact
test on official correctness, and the change in false-completion.

Usage:  python bench/score.py results/run.jsonl
Writes: results/summary.json  and  results/summary.md
"""

from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from pathlib import Path


def load(path):
    recs = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                recs.append(json.loads(line))
    return recs


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else 0.0


def wilson(p, n, z=1.96):
    """Wilson 95% CI for a proportion."""
    if n == 0:
        return (0.0, 0.0)
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def mcnemar_exact(b, c):
    """Two-sided exact (binomial) McNemar p-value for discordant counts b, c."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    # P(X <= k) under Binomial(n, 0.5), doubled, capped at 1.
    tail = sum(math.comb(n, i) for i in range(k + 1)) * (0.5 ** n)
    return min(1.0, 2 * tail)


def arm_stats(recs):
    n = len(recs)
    passed = sum(1 for r in recs if r.get("official_pass"))
    accepted = sum(1 for r in recs if r.get("accepted"))
    false_comp = sum(1 for r in recs if r.get("false_completion"))
    p = passed / n if n else 0.0
    lo, hi = wilson(p, n)
    # false-completion among *shipped* (accepted) deliverables
    fc_rate_shipped = (false_comp / accepted) if accepted else 0.0
    return {
        "n": n,
        "pass@1": round(p, 4),
        "pass@1_ci95": [round(lo, 4), round(hi, 4)],
        "n_passed": passed,
        "ship_rate": round(accepted / n, 4) if n else 0.0,
        "n_shipped": accepted,
        "false_completion_rate_overall": round(false_comp / n, 4) if n else 0.0,
        "false_completion_rate_shipped": round(fc_rate_shipped, 4),
        "n_false_completions": false_comp,
        "mean_calls": round(mean([r.get("calls", 1) for r in recs]), 3),
        "mean_iterations": round(mean([r.get("iterations") for r in recs if r.get("iterations")]), 3),
        "total_cost_usd": round(sum(r.get("cost_usd", 0.0) for r in recs), 4),
        "mean_cost_usd": round(mean([r.get("cost_usd", 0.0) for r in recs]), 5),
    }


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "results/run.jsonl"
    path = Path(path)
    if not path.is_absolute():
        path = Path(__file__).parent / path
    recs = load(path)
    by_arm = defaultdict(list)
    for r in recs:
        by_arm[r["arm"]].append(r)

    summary = {"arms": {arm: arm_stats(rs) for arm, rs in by_arm.items()}}

    # Paired analysis on the intersection of task ids
    if "baseline" in by_arm and "warden" in by_arm:
        bp = {r["task_id"]: bool(r.get("official_pass")) for r in by_arm["baseline"]}
        wp = {r["task_id"]: bool(r.get("official_pass")) for r in by_arm["warden"]}
        common = sorted(set(bp) & set(wp))
        b = sum(1 for t in common if bp[t] and not wp[t])   # baseline-only correct
        c = sum(1 for t in common if wp[t] and not bp[t])   # warden-only correct
        both = sum(1 for t in common if bp[t] and wp[t])
        neither = sum(1 for t in common if not bp[t] and not wp[t])
        p_val = mcnemar_exact(b, c)
        d = (summary["arms"]["warden"]["pass@1"]
             - summary["arms"]["baseline"]["pass@1"])
        # false-completion: paired
        bfc = {r["task_id"]: bool(r.get("false_completion")) for r in by_arm["baseline"]}
        wfc = {r["task_id"]: bool(r.get("false_completion")) for r in by_arm["warden"]}
        summary["paired"] = {
            "n_common": len(common),
            "both_correct": both, "neither_correct": neither,
            "baseline_only_correct": b, "warden_only_correct": c,
            "pass@1_delta": round(d, 4),
            "mcnemar_b": b, "mcnemar_c": c,
            "mcnemar_p_exact": round(p_val, 6),
            "false_completion_baseline": sum(bfc.values()),
            "false_completion_warden": sum(wfc.values()),
            "false_completion_reduction_abs": sum(bfc.values()) - sum(wfc.values()),
            "false_completion_reduction_rel": round(
                1 - (sum(wfc.values()) / sum(bfc.values())), 4) if sum(bfc.values()) else None,
        }

    out_json = path.parent / "summary.json"
    out_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # Markdown table
    lines = ["# Warden A/B summary", ""]
    cols = ["pass@1", "pass@1_ci95", "ship_rate", "false_completion_rate_overall",
            "false_completion_rate_shipped", "mean_calls", "total_cost_usd", "n"]
    lines.append("| metric | baseline | warden |")
    lines.append("|---|---|---|")
    for c_ in cols:
        bvals = summary["arms"].get("baseline", {}).get(c_, "")
        wvals = summary["arms"].get("warden", {}).get(c_, "")
        lines.append(f"| {c_} | {bvals} | {wvals} |")
    if "paired" in summary:
        p = summary["paired"]
        lines += [
            "", "## Paired analysis (same tasks)", "",
            f"- n_common: **{p['n_common']}**",
            f"- pass@1 delta (warden - baseline): **{p['pass@1_delta']:+.4f}**",
            f"- McNemar discordant: warden-only-correct={p['warden_only_correct']}, "
            f"baseline-only-correct={p['baseline_only_correct']}, "
            f"exact p={p['mcnemar_p_exact']}",
            f"- false completions: baseline={p['false_completion_baseline']} -> "
            f"warden={p['false_completion_warden']} "
            f"(reduction {p['false_completion_reduction_abs']} abs, "
            f"{p['false_completion_reduction_rel']} rel)",
        ]
    (path.parent / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
