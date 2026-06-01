"""Warden command-line interface.

    warden verify  --contract c.yaml [--dir .] [--json]   # gate a deliverable
    warden run     --contract c.yaml --agent '<cmd>' ...   # governed agent loop
    warden init    [--out contract.yaml]                   # scaffold a contract
    warden types                                           # list check types
"""

from __future__ import annotations

import argparse
import sys

from . import __version__
from .agent import ShellAgent
from .checks import registered_types
from .contract import load_contract
from .engine import evaluate
from .loop import govern

STARTER = """\
# Warden deliverable contract.
# A deliverable is ACCEPTED only if every required check passes.
# Run `warden verify --contract contract.yaml` to gate a deliverable,
# or `warden run --contract contract.yaml --agent '<your-agent-cmd>'`
# to let Warden drive an agent until the contract is satisfied.
name: my-deliverable
description: What an acceptable deliverable must satisfy.
checks:
  - name: readme-present
    type: file_exists
    path: README.md

  - name: tests-pass
    type: command
    run: "python -m pytest -q"

  - name: no-todos-left
    type: regex_absent
    path: src/main.py
    pattern: "TODO|FIXME"
    required: false   # advisory: shows in the verdict but does not block

  # - name: meets-spec
  #   type: llm_judge
  #   prompt: "Does README.md document installation AND usage? Answer YES/NO."
  #   file: README.md
"""


def _add_common(p):
    p.add_argument("--contract", "-c", required=True, help="path to contract YAML")
    p.add_argument("--dir", "-d", default=".", help="deliverable directory (default: .)")
    p.add_argument("--timeout", type=int, default=60, help="per-check timeout (s)")
    p.add_argument("--model", default=None, help="model for llm_judge / agent backend (claude CLI)")


def cmd_verify(args) -> int:
    contract = load_contract(args.contract)
    backend = ShellAgent.claude(args.model) if args.model else None
    verdict = evaluate(contract, workdir=args.dir, backend=backend, timeout=args.timeout)
    if args.json:
        print(verdict.to_json())
    else:
        print(verdict.render(color=sys.stdout.isatty()))
    return 0 if verdict.accepted else 1


def cmd_run(args) -> int:
    contract = load_contract(args.contract)
    if args.agent:
        agent = ShellAgent(args.agent, json_result=args.agent_json,
                           timeout=args.agent_timeout, cwd=args.dir)
    else:
        agent = ShellAgent.claude(args.model or "claude-haiku-4-5-20251001",
                                  timeout=args.agent_timeout, cwd=args.dir)
    backend = ShellAgent.claude(args.model) if args.model else None
    task = args.task
    if args.task_file:
        with open(args.task_file, encoding="utf-8") as f:
            task = f.read()
    if not task:
        print("error: provide --task or --task-file", file=sys.stderr)
        return 2

    def report(i, verdict):
        status = "ACCEPTED" if verdict.accepted else "rejected"
        sys.stderr.write(f"[warden] iteration {i}: {status} "
                         f"({sum(1 for r in verdict.results if r.ok)}/{len(verdict.results)})\n")

    result = govern(contract, agent, task, workdir=args.dir,
                    max_iters=args.max_iters, backend=backend, on_iteration=report)
    if args.json:
        import json as _json
        print(_json.dumps({
            "accepted": result.accepted,
            "iterations": result.iterations,
            "total_cost_usd": result.total_cost_usd,
            "final_verdict": result.final.to_dict() if result.final else None,
        }, indent=2))
    else:
        print(result.final.render(color=sys.stdout.isatty()) if result.final else "no verdict")
        print(f"\n[warden] {'ACCEPTED' if result.accepted else 'NOT ACCEPTED'} "
              f"after {result.iterations} iteration(s); "
              f"cost ${result.total_cost_usd:.4f}")
    return 0 if result.accepted else 1


def cmd_init(args) -> int:
    out = args.out
    import os
    if os.path.exists(out) and not args.force:
        print(f"refusing to overwrite {out} (use --force)", file=sys.stderr)
        return 1
    with open(out, "w", encoding="utf-8") as f:
        f.write(STARTER)
    print(f"wrote starter contract to {out}")
    return 0


def cmd_types(args) -> int:
    print("Built-in check types:")
    for t in registered_types():
        print(f"  - {t}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="warden",
        description="Govern the deliverables of long-horizon agent tasks.")
    p.add_argument("--version", action="version", version=f"warden {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    pv = sub.add_parser("verify", help="evaluate a contract against a deliverable (the gate)")
    _add_common(pv)
    pv.add_argument("--json", action="store_true", help="machine-readable verdict")
    pv.set_defaults(func=cmd_verify)

    pr = sub.add_parser("run", help="run an agent under contract governance (the loop)")
    _add_common(pr)
    pr.add_argument("--agent", default=None,
                    help="agent shell command (prompt via stdin or {prompt}); "
                         "defaults to the claude CLI")
    pr.add_argument("--agent-json", action="store_true",
                    help="parse agent stdout as claude --output-format json")
    pr.add_argument("--agent-timeout", type=int, default=600)
    pr.add_argument("--task", default=None, help="task prompt for the agent")
    pr.add_argument("--task-file", default=None, help="file containing the task prompt")
    pr.add_argument("--max-iters", type=int, default=3, help="repair attempts after first try")
    pr.add_argument("--json", action="store_true")
    pr.set_defaults(func=cmd_run)

    pi = sub.add_parser("init", help="write a starter contract")
    pi.add_argument("--out", "-o", default="contract.yaml")
    pi.add_argument("--force", action="store_true")
    pi.set_defaults(func=cmd_init)

    pt = sub.add_parser("types", help="list built-in check types")
    pt.set_defaults(func=cmd_types)
    return p


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
