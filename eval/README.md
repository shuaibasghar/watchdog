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

## Known gaps the first run shows (not hidden)

- Memory and disk only alarm past 90%, so a slow leak is found late (about 19 minutes for the memory case).
- There is no `error_spike` rule, so a 5xx spike is only found as `site_down` by chance, and not by the right type.
- Nothing covers redundant API polling yet.
