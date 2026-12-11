# Trach — roommate matching engine (reference implementation)

The design is in **[docs/MATCHING_DESIGN.md](docs/MATCHING_DESIGN.md)**. This repo is the
working engine behind it: every benchmark number in §12 of the design comes from `bench/`.

```
trach/
  model.py       topics, the 3-layer answer model (behaviour / tolerance / flexibility), cohort arrays
  synth.py       fictional-student generator (correlated latent model, firm-limit budget)
  scoring.py     room-as-negotiation scoring, disruption channels, convex fairness, unknown handling
  candidates.py  exact pair scoring, shortlists, triple generation, exhaustive mode for validation
  solver.py      set-packing MIP (HiGHS, warm-started; CP-SAT fallback), lexicographic stages, room numbers
  pipeline.py    the end-to-end placement job with adaptive widening and unplaced-reason codes
  explain.py     warden room cards and student agreement drafts
  audit.py       burden/fairness summary, misreporting robustness, exchange-stability audit
tests/           17 behavioural tests (rules, triples, Helly property, locks, inventory, determinism)
bench/           scale, shortlist loss, exact baselines, fairness, robustness, exploration, power
```

## Run

```bash
pip install numpy scipy highspy ortools pytest
```

```bash
python -m pytest -q tests
```

```bash
python -m bench.run_bench && python -m bench.report
```

## Use

```python
from trach.synth import make_cohort, make_rooms
from trach.pipeline import run_job
from trach.explain import fit_card

cohort = make_cohort(1000, seed=1)          # fictional students
job = run_job(cohort, make_rooms(1000))     # automatic mode: groups + room numbers
room_id, group = next(iter(job.assignment.items()))
print(room_id, fit_card(job.scorer, group))
print(job.unplaced)                         # {student_row: reason}
```
