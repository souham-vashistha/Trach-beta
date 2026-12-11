# Trach — maintainer guide

Roommate matching for college hostels (India first). The **direction** lives in
`docs/MATCHING_DESIGN.md`; read its one-page summary before changing behaviour. The code
here is a reference engine that tests that direction on fictional students. It is not yet
the production product.

## Layout

| Path | What | Notes |
|---|---|---|
| `trach/model.py` | Topics, the 3-layer answer model, `Cohort`, `firm_mask` | One definition of "firm limit" for every topic kind. Don't redefine it elsewhere |
| `trach/scoring.py` | Room-as-negotiation scoring, channels, convex fairness, unknowns, robust scoring | `ScoringConfig` holds every tunable; defaults are the published ruleset |
| `trach/candidates.py` | Exact pair scoring, shortlists, triple generation, exhaustive mode | Pairwise feasibility is necessary for triple feasibility; keep that invariant |
| `trach/solver.py` | Set-packing MIP (HiGHS default, CP-SAT fallback), lexicographic stages | Reported `cost` excludes stability discounts and tiebreaks |
| `trach/pipeline.py` | End-to-end placement job, widening, unplaced reasons, minimal-disruption reruns | |
| `trach/ops.py` | Warden edit validation, swap exchange | Proposals only; nothing mutates state |
| `trach/explain.py` | Room cards and agreement drafts | |
| `trach/audit.py` | Burden and fairness summaries, exchange-stability audit | |
| `trach/instrument/` | The survey: items, best–worst scaling, adaptive session, profile builder, simulated respondents | Text changes bump `INSTRUMENT_VERSION` |
| `trach/sim/world.py` | Simulated world: misreporting, broken commitments, true outcome model | A test harness, never evidence about real students |
| `trach/learn/calibrate.py` | Stage-1 calibration of severities from outcomes | Coefficients constrained ≥ 0 |
| `bench/` | Benchmarks; `report.py` writes §12 of the design doc from the JSON results | Never hand-edit numbers between `<!-- BENCH -->` markers |
| `tests/` | Behavioural tests | |

## Commands

```bash
pip install -r requirements.txt
```

```bash
python -m pytest -q tests                      # ~25 s, must stay green
```

```bash
python -m bench.run_bench && python -m bench.learning_bench && python -m bench.instrument_bench --match --ablations && python -m bench.report
```

The full benchmark run takes about an hour on 4 cores. Run it before changing any number
in the design doc.

## Rules for changes

- **Firm limits are hard constraints.** No change may let the optimiser place a student
  past a firm limit they reported. Learning only tunes *soft* severities.
- **No identity inputs.** Never add caste, religion, region, language, disability,
  sexuality or mental-health fields to matching. Accommodations go through the staff path.
- **Determinism.** A draft must be reproducible from `(inputs, ScoringConfig, seed)`. No
  unseeded randomness in `trach/`.
- **Every behavioural rule gets a test** in `tests/`, named after the behaviour.
- **Numbers in the doc come from `bench/`.** If a change moves them, rerun the benchmarks
  and regenerate with `python -m bench.report`.
- **Simulation results are about the method, not about students.** Say so whenever you
  quote them.
