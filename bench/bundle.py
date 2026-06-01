"""HumanEval-Bundle: a long-horizon-deliverable proxy.

The deliverable is a *mini-library*: K HumanEval functions implemented in one
file in a single agent pass. The deliverable is "done" only if ALL K functions
work. This reproduces the dominant long-horizon failure mode --- partial /
incomplete deliverables ("I finished the library") --- with an objective grader
(each function's official held-out HumanEval tests).

A/B: agent WITHOUT governance (one pass, accept) vs. WITH a Warden contract that
requires every function to define and pass its own docstring examples, repaired
in the governed loop. The official per-function tests are never shown to the
agent or used in the contract.

Usage:
    python bench/bundle.py --k 5 --max-iters 3 --workers 8 --out results/bundle.jsonl
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).parent.parent))

from warden.agent import ShellAgent, AgentResult
from warden.contract import Check, Contract
from warden.loop import govern

import bench.humaneval as H

PROMPT_TMPL = """You are implementing a small Python module containing several \
functions. Implement EVERY function below correctly and completely, in one file.

Return ONLY Python code: all necessary imports followed by every function \
definition (signature + a correct body). No markdown fences, no prose, no tests. \
Do not omit or stub any function.

{specs}"""


def make_bundle_prompt(tasks):
    specs = "\n\n# ----------\n\n".join(t.prompt.rstrip() + "\n" for t in tasks)
    return PROMPT_TMPL.format(specs=specs)


def bundle_headers(tasks):
    """Union of the import/helper headers across the bundle's tasks."""
    seen, lines = set(), []
    for t in tasks:
        for ln in t.header.splitlines():
            if ln.strip() and ln not in seen:
                seen.add(ln)
                lines.append(ln)
    return "\n".join(lines)


def assemble_bundle(tasks, completion):
    """Turn a model completion into one module defining all K entry points."""
    code = H.strip_fences(completion)
    header = bundle_headers(tasks)
    # keep imports that appear in the completion too
    extra = "\n".join(ln for ln in code.splitlines()
                      if ln.startswith(("import ", "from ")))
    return "\n".join(p for p in [header, extra, code] if p.strip()) + "\n"


def build_bundle_contract(tasks):
    checks = []
    for t in tasks:
        checks.append(Check(name=f"defines:{t.entry_point}", type="python_defines",
                            params={"file": "solution.py", "symbol": t.entry_point}))
        asserts = H.extract_example_asserts(t)
        if asserts:
            checks.append(Check(name=f"examples:{t.entry_point}", type="python_assert",
                                params={"file": "solution.py", "asserts": asserts}))
    return Contract(name="humaneval-bundle", checks=checks)


def grade_bundle(tasks, solution_code, timeout=20):
    """Each function graded by its official hidden tests against the bundle.
    Returns (n_pass, per_function dict)."""
    import subprocess
    per = {}
    npass = 0
    for t in tasks:
        program = solution_code + "\n\n" + t.test + f"\n\ncheck({t.entry_point})\n"
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as fh:
            fh.write(program)
            tmp = fh.name
        try:
            proc = subprocess.run([sys.executable, tmp], capture_output=True,
                                  text=True, timeout=timeout)
            ok = proc.returncode == 0
        except subprocess.TimeoutExpired:
            ok = False
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        per[t.entry_point] = ok
        npass += ok
    return npass, per


class BundleAgent:
    def __init__(self, agent, tasks, workdir):
        self.agent, self.tasks, self.workdir = agent, tasks, workdir
        self.calls = 0
        self.cost = 0.0
        self.last = ""

    def run(self, prompt):
        ar = self.agent.run(prompt)
        self.calls += 1
        self.cost += ar.cost_usd
        self.last = ar.text
        with open(os.path.join(self.workdir, "solution.py"), "w", encoding="utf-8") as f:
            f.write(assemble_bundle(self.tasks, ar.text))
        return ar


def run_one(bundle_idx, tasks, agent, arm, max_iters):
    t0 = time.time()
    k = len(tasks)
    if arm == "baseline":
        ar = agent.run(make_bundle_prompt(tasks))
        code = assemble_bundle(tasks, ar.text)
        npass, per = grade_bundle(tasks, code)
        accepted = True
        calls, cost, iters = 1, ar.cost_usd, 1
        all_correct = (npass == k)
    else:
        workdir = tempfile.mkdtemp(prefix="bundle_")
        try:
            contract = build_bundle_contract(tasks)
            ba = BundleAgent(agent, tasks, workdir)
            res = govern(contract, ba, make_bundle_prompt(tasks),
                        workdir=workdir, max_iters=max_iters)
            code = assemble_bundle(tasks, ba.last)
            npass, per = grade_bundle(tasks, code)
            accepted = res.accepted
            calls, cost, iters = ba.calls, ba.cost, res.iterations
            all_correct = (npass == k)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
    return {
        "bundle": bundle_idx, "arm": arm, "k": k,
        "task_ids": [t.task_id for t in tasks],
        "calls": calls, "iterations": iters, "cost_usd": round(cost, 6),
        "accepted": bool(accepted),               # contract gate (baseline: trivial)
        "n_func_pass": npass,                      # functions passing official tests
        "all_correct": bool(all_correct),         # deliverable correct (all K)
        # deliverable-level false completion = shipped as done but not all-correct
        "false_completion": bool(accepted and not all_correct),
        "blocked": bool(not accepted),
        "per_function": per,
        "wall_s": round(time.time() - t0, 2),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--k", type=int, default=5, help="functions per bundle")
    ap.add_argument("--n", type=int, default=None, help="limit number of tasks used")
    ap.add_argument("--max-iters", type=int, default=3)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--model", default="claude-haiku-4-5-20251001")
    ap.add_argument("--arms", default="baseline,warden")
    ap.add_argument("--out", default="results/bundle.jsonl")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--reps", type=int, default=1,
                    help="number of deterministic shuffled partitions (more deliverables, more power)")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()

    import random
    tasks = H.load_tasks(subset=args.n)
    bundles = []
    for rep in range(args.reps):
        order = list(tasks)
        if rep > 0 or args.reps > 1:
            random.Random(args.seed + rep).shuffle(order)
        for i in range(0, len(order), args.k):
            grp = order[i:i + args.k]
            if len(grp) == args.k:  # keep bundle size uniform across reps
                bundles.append((rep * 1000 + i // args.k, grp))
    arms = args.arms.split(",")
    agent = ShellAgent.claude(args.model, timeout=args.timeout)

    out_path = Path(__file__).parent / args.out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists():
        out_path.unlink()
    lock = threading.Lock()
    done = {"n": 0}
    total = len(bundles) * len(arms)
    t_start = time.time()

    def work(idx, bundle, arm):
        try:
            rec = run_one(idx, bundle, agent, arm, args.max_iters)
        except Exception as e:  # noqa: BLE001
            rec = {"bundle": idx, "arm": arm, "error": repr(e),
                   "all_correct": False, "accepted": False, "false_completion": False}
        with lock:
            with open(out_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
            done["n"] += 1
            sys.stderr.write(
                f"\r[{done['n']}/{total}] {time.time()-t_start:6.0f}s "
                f"b{idx}:{arm} pass={rec.get('n_func_pass')}/{rec.get('k')} "
                f"all={rec.get('all_correct')} acc={rec.get('accepted')}     ")
            sys.stderr.flush()
        return rec

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(work, idx, b, arm)
                for (idx, b) in bundles for arm in arms]
        for _ in as_completed(futs):
            pass
    sys.stderr.write("\n")
    meta = {"model": args.model, "k": args.k, "n_bundles": len(bundles),
            "reps": args.reps, "seed": args.seed,
            "arms": arms, "max_iters": args.max_iters,
            "wall_s": round(time.time() - t_start, 1)}
    with open(out_path.parent / "bundle_meta.json", "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
    print(f"\nwrote {out_path}\nmeta: {json.dumps(meta)}")


if __name__ == "__main__":
    main()
