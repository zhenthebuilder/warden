# Warden A/B summary

| metric | baseline | warden |
|---|---|---|
| pass@1 | 0.9817 | 0.9756 |
| pass@1_ci95 | [0.9476, 0.9938] | [0.939, 0.9905] |
| ship_rate | 1.0 | 0.9939 |
| false_completion_rate_overall | 0.0183 | 0.0183 |
| false_completion_rate_shipped | 0.0183 | 0.0184 |
| mean_calls | 1.0 | 1.018 |
| total_cost_usd | 3.1212 | 2.4576 |
| n | 164 | 164 |

## Paired analysis (same tasks)

- n_common: **164**
- pass@1 delta (warden - baseline): **-0.0061**
- McNemar discordant: warden-only-correct=1, baseline-only-correct=2, exact p=1.0
- false completions: baseline=3 -> warden=3 (reduction 0 abs, 0.0 rel)
