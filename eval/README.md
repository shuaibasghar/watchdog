# Evaluation

How WatchDog is measured (plan: `docs/CONTEXT.md` section 15). **Every fault here is simulated**, and every result file says
`"simulated": true`.

| File | What it is |
|---|---|
| `cases.yaml` | The cases: 21, in the 7 groups of the plan (9 injected faults, 5 normal-traffic cases that must raise no alarm, 7 conversation cases for the agent) |
| `faults/simulated.py` | Synthetic server behaviour for each scenario, deterministic for a seed |
| `harness.py` | Loads and checks the cases, runs a system, scores it, freezes the cases |
| `runners/rules_baseline.py` | **B2**: the rule engine alone, the real code from `apps/api/app/rules` |
| `stats.py` | Mean and 95% confidence interval for repeated runs |
| `results/` | One JSON file per run |
| `cases.lock` | Written by `--freeze`: a hash of `cases.yaml` and `faults/simulated.py` |

## Run

From the repo root, with the API requirements installed:

```
python -m eval.runners.rules_baseline --allow-unfrozen   # development run, not a result
python -m eval.runners.rules_baseline --freeze           # once, before the results that count
python -m eval.runners.rules_baseline                    # the run that counts (refuses if a case changed)
```

Tests: `cd apps/api` and `pytest` (the harness tests are `tests/test_eval_harness.py`).

## What is measured now (B2)

For every case with an expected incident: found or not (and whether it is the exact type), seconds from the start of the fault
to the incident, seconds from the end of the fault to the incident closing, incidents that should not have opened (false alarms),
and incidents that opened more than once (flaps). Each case runs 3 times with the seeds in `cases.yaml`; times are given as
mean and 95% confidence interval. The conversation cases need the agent and are not scored yet.

## Rules for honest results

- Freeze the cases before the run that counts. Changing a case afterwards makes the runner refuse to start.
- The scenario code is frozen with the cases, because a case result depends on it.
- Label simulated faults and traffic as simulated in any report.
- Agent systems (B1: one LLM call on raw logs, B3: the WatchDog agent) will be scored on the same cases by the same functions.

## What the harness has already shown (not hidden)

The first run found three gaps in the rules, and they were fixed before freezing the cases:

| Gap | Before | After |
|---|---|---|
| Memory leak (55% to 98% in 20 min) | found after 1160 s, past 90% | 410 s, by the trend rule |
| Disk filling (82% to 96% in 20 min) | 720 s | 330 s |
| 5xx spike | only as `site_down`, by chance (never the right type) | `error_spike`, 150 s in every run |

Still open: **redundant API polling** has no rule (it needs request-rate analysis), so B2 misses it in every run.
No false alarm and no flapping on the 5 normal-traffic cases, including CPU hovering at the limit.

These rules were designed from general reasoning (time to exhaustion, intermittent failures), not by searching for values that make
the cases pass, but the cases are still few and simulated: say so in any report.
