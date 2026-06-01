# HumanEval-Bundle A/B summary

| metric (per deliverable) | baseline | warden |
|---|---|---|
| deliverable pass@1 | 0.7 | 0.6833 |
| ship rate | 1.0 | 0.8833 |
| false-completion rate (shipped) | 0.3 | 0.2264 |
| # false completions | 18 | 12 |
| function pass rate | 0.8604 | 0.8521 |
| mean calls | 1.0 | 1.417 |

## Paired (same deliverables)

- n = 60
- false completions: baseline 18 -> warden 12 (0.3333 rel reduction)
- McNemar: warden-only-correct=6, baseline-only-correct=7, exact p=1.0
