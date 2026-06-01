# Warden benchmark — reproducible A/B on HumanEval

This directory contains everything needed to reproduce the numbers in the paper
and on the landing page. No numbers are hand-edited; they come from these scripts.

## What is measured

We compare an agent **without** governance (baseline) against the same agent
**with** a Warden contract loop, on two settings built from
[HumanEval](https://github.com/openai/human-eval) (OpenAI, 164 problems):

1. **HumanEval (single function)** — the standard public benchmark; our anchor
   result. The deliverable is one function.
2. **HumanEval-Bundle (long-horizon proxy)** — the deliverable is a *mini-library
   of K functions in one file*, "done" only if **all K** work. This reproduces
   the dominant long-horizon failure mode: partial / incomplete deliverables.

In both settings the Warden **contract** uses only deployer-visible information:
each function must (a) parse and define its entry point (`python_defines`) and
(b) pass the assertions extracted from its own **docstring examples**
(`python_assert`). The official HumanEval `test` field (hidden tests) is used
**only** by an independent grader to score real correctness — it is never shown
to the agent or used in any check.

## Arms

- **baseline**: one generation, accept the first answer (the agent self-declares
  done; trivial gate).
- **warden**: the governed loop — generate, evaluate the contract, and on
  rejection feed the failing-check evidence back and retry, up to `--max-iters`.

Both arms use the same model, prompt template, program assembler, and grader.

## Reproduce

```bash
# from the repo root, with the package installed (see top-level README)
pip install -e .            # or: uv pip install -e .

# 1) single-function HumanEval A/B (anchor)
python bench/run_ab.py  --n 164 --max-iters 3 --workers 10 \
    --model claude-haiku-4-5-20251001 --out results/run.jsonl
python bench/score.py   results/run.jsonl          # -> results/summary.json

# 2) HumanEval-Bundle A/B (long-horizon proxy)
python bench/bundle.py  --n 164 --k 8 --max-iters 3 --workers 10 \
    --model claude-haiku-4-5-20251001 --out results/bundle.jsonl
python bench/score_bundle.py results/bundle.jsonl  # -> results/bundle_summary.json
```

The agent backend is the local `claude` CLI by default; any model can be used by
editing `ShellAgent.claude(...)` or pointing the harness at another command.

## Files

| file | role |
|---|---|
| `data/HumanEval.jsonl` | the dataset (SHA-256 recorded in `results/run_meta.json`) |
| `humaneval.py` | loader, program assembler, docstring-example extraction, official grader |
| `run_ab.py` | single-function A/B runner |
| `bundle.py` | HumanEval-Bundle A/B runner |
| `score.py`, `score_bundle.py` | aggregation + paired McNemar / Wilson CIs |
| `results/*.jsonl` | **raw per-task / per-bundle logs** (one JSON record per line) |
| `results/*summary.json` | aggregate metrics used by the paper and landing page |
| `logs/*.out` | stdout/stderr of the runs |

## Honesty notes

- HumanEval is saturated for a strong model (single-function pass@1 ≈ 0.98), so
  the single-function setting shows governance as near-cost-free insurance with
  little to repair. The bundle setting is where long-horizon false completion —
  and thus governance's value — becomes visible. Both are reported.
- The grader executes model-written code in a subprocess with timeouts; this is
  not a security sandbox. Run in an isolated environment.
