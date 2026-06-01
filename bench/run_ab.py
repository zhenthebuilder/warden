"""A/B benchmark: agent WITHOUT governance (baseline) vs. WITH a Warden
contract loop, on HumanEval.

Both arms use the same model, the same base prompt, and the same program
assembler/grader. The only difference is whether deliverables are gated by a
Warden contract (executes + docstring-example assertions) and repaired with the
failing-check evidence. The official HumanEval grader is never shown to the
agent or the contract.

Usage:
    python bench/run_ab.py --n 80 --max-iters 3 --workers 8 \\
        --model claude-haiku-4-5-20251001 --out results/run.jsonl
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
from warden.engine import evaluate
from warden.loop import govern

import bench.humaneval as H

PROMPT_TMPL = """You are completing a Python function. Read the signature and \
docstring, then implement it correctly.

Return ONLY Python code: the complete function definition (signature + a correct \
body). No markdown fences, no prose, no tests.

{prompt}"""


STRIP_EXAMPLES = False  # set by --strip-examples; applied identically to both arms


def make_prompt(task: H.Task) -> str:
    prompt = task.prompt
    if STRIP_EXAMPLES:
        prompt, _ = H.strip_examples(task)
    return PROMPT_TMPL.format(prompt=prompt)


def build_contract(task: H.Task):
    """The deployer-visible contract: code executes + docstring examples pass."""
    checks = [Check(name="executes", type="python_defines",
                    params={"file": "solution.py", "symbol": task.entry_point})]
    asserts = H.extract_example_asserts(task)
    if asserts:
        checks.append(Check(name="examples", type="python_assert",
                            params={"file": "solution.py", "asserts": asserts}))
    return Contract(name=f"humaneval:{task.task_id}", checks=checks), len(asserts)


class MaterializingAgent:
    """Wraps the model: turns a prompt into a deliverable file (solution.py) in
    the workdir, exactly as a coding agent would. Used by warden.govern."""

    def __init__(self, agent: ShellAgent, task: H.Task, workdir: str):
        self.agent = agent
        self.task = task
        self.workdir = workdir
        self.calls = 0
        self.cost = 0.0
        self.last_completion = ""

    def run(self, prompt: str) -> AgentResult:
        ar = self.agent.run(prompt)
        self.calls += 1
        self.cost += ar.cost_usd
        self.last_completion = ar.text
        program = H.assemble_program(self.task, ar.text)
        with open(os.path.join(self.workdir, "solution.py"), "w", encoding="utf-8") as f:
            f.write(program)
        return ar


def run_baseline(task: H.Task, agent: ShellAgent) -> dict:
    t0 = time.time()
    ar = agent.run(make_prompt(task))
    passed, detail = H.official_pass(task, ar.text)
    return {
        "task_id": task.task_id, "arm": "baseline",
        "calls": 1, "cost_usd": round(ar.cost_usd, 6),
        "declared_done": True,            # baseline always self-declares done
        "accepted": True,                 # trivial gate accepts everything
        "official_pass": bool(passed),
        "false_completion": bool(not passed),  # shipped but wrong
        "wall_s": round(time.time() - t0, 2),
        "completion": ar.text, "grader_detail": "" if passed else detail,
        "agent_ok": ar.ok, "agent_error": ar.error,
    }


def run_warden(task: H.Task, agent: ShellAgent, max_iters: int) -> dict:
    t0 = time.time()
    contract, n_asserts = build_contract(task)
    workdir = tempfile.mkdtemp(prefix="warden_")
    try:
        mat = MaterializingAgent(agent, task, workdir)
        result = govern(contract, mat, make_prompt(task),
                        workdir=workdir, max_iters=max_iters)
        passed, detail = H.official_pass(task, mat.last_completion)
        accepted = result.accepted
        return {
            "task_id": task.task_id, "arm": "warden",
            "calls": mat.calls, "cost_usd": round(mat.cost, 6),
            "n_example_asserts": n_asserts,
            "iterations": result.iterations,
            "declared_done": bool(accepted),   # only "done" if contract passed
            "accepted": bool(accepted),        # warden gate
            "official_pass": bool(passed),
            # false completion = shipped (accepted) but actually wrong
            "false_completion": bool(accepted and not passed),
            # correctly blocked = gate caught a non-satisfying deliverable
            "blocked": bool(not accepted),
            "wall_s": round(time.time() - t0, 2),
            "completion": mat.last_completion,
            "grader_detail": "" if passed else detail,
            "contract_trace": [v.to_dict() for v in result.verdicts],
        }
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=None, help="number of tasks (default: all 164)")
    ap.add_argument("--max-iters", type=int, default=3)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--model", default="claude-haiku-4-5-20251001")
    ap.add_argument("--arms", default="baseline,warden")
    ap.add_argument("--out", default="results/run.jsonl")
    ap.add_argument("--timeout", type=int, default=240)
    ap.add_argument("--strip-examples", action="store_true",
                    help="remove docstring examples from the prompt (harder setting; "
                         "examples remain in the contract). Applied to BOTH arms.")
    args = ap.parse_args()

    global STRIP_EXAMPLES
    STRIP_EXAMPLES = args.strip_examples

    tasks = H.load_tasks(subset=args.n)
    arms = args.arms.split(",")
    agent = ShellAgent.claude(args.model, timeout=args.timeout)

    out_path = Path(__file__).parent / args.out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()
    done = {"n": 0}
    total = len(tasks) * len(arms)
    t_start = time.time()

    def work(task, arm):
        try:
            if arm == "baseline":
                rec = run_baseline(task, agent)
            else:
                rec = run_warden(task, agent, args.max_iters)
        except Exception as e:  # noqa: BLE001
            rec = {"task_id": task.task_id, "arm": arm, "error": repr(e),
                   "official_pass": False, "accepted": False, "false_completion": False}
        with lock:
            with open(out_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
            done["n"] += 1
            el = time.time() - t_start
            sys.stderr.write(
                f"\r[{done['n']}/{total}] {el:6.0f}s  last={task.task_id}:{arm} "
                f"pass={rec.get('official_pass')} acc={rec.get('accepted')}      ")
            sys.stderr.flush()
        return rec

    # fresh output file
    if out_path.exists():
        out_path.unlink()
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(work, t, arm) for t in tasks for arm in arms]
        for _ in as_completed(futs):
            pass
    sys.stderr.write("\n")

    meta = {
        "model": args.model, "n_tasks": len(tasks), "arms": arms,
        "max_iters": args.max_iters, "workers": args.workers,
        "strip_examples": args.strip_examples,
        "dataset_sha256_file": str(H.DATA),
        "wall_s": round(time.time() - t_start, 1),
    }
    with open(out_path.parent / "run_meta.json", "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
    print(f"\nwrote {out_path}\nmeta: {json.dumps(meta)}")


if __name__ == "__main__":
    main()
