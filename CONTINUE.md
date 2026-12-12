# Continue here

Checkpoint: 12 Dec 2026, 08:45 IST. `main` is a **safe checkpoint**: all 82 tests pass
(`python -m pytest -q tests`, ~30 s).

Read `docs/MATCHING_DESIGN.md` → "The direction on one page" first, then `CLAUDE.md`
(the maintainer rules).

## What exists

| Area | Where | State |
|---|---|---|
| Direction document | `docs/MATCHING_DESIGN.md` | Current; §12 is generated from `bench/*.json` by `python -m bench.report` |
| Matching engine | `trach/scoring.py`, `candidates.py`, `solver.py`, `pipeline.py` | Done. HiGHS single-stage solve with exact two-stage fallback |
| Warden operations | `trach/ops.py`, `trach/explain.py` | Done: edit validation (capacity, locks, named blockers), swap exchange, stable room numbers |
| Warden console | `trach/api.py`, `web/warden/` | Working prototype: `python -m trach.api --port 8765 --run` |
| Survey engine | `trach/instrument/` | Done (v1 question order) |
| Student survey app | `trach/student_api.py`, `web/student/` | Working, gamified, minimal: `python -m trach.student_api --port 8766` |
| Simulated world + learning | `trach/sim/`, `trach/learn/` (calibrate, ope, nonresponse, reporting) | Done |
| Fairness audit | `trach/fairness.py` | Done |
| CI | `.github/workflows/tests.yml` | Tests + quick bench on every push |

## In progress (not on main)

**Branch `wip/survey-day-restructure`**: the survey reordered as one coherent day
(Morning: alarms → Afternoon: clutter, borrowing, food → Evening: guests, audio →
Night: lights, fan/AC → "Before you sleep": best–worst + about you), so the game's
time-of-day progress matches the story.

- The engine side is mostly written: `Session.reopen()`, `undo()`, `remaining_seconds()`,
  public `is_firm`, and structured summary roles.
- The student-app adapter rewrite was **cut off mid-way** (usage limit).
- **10 tests fail on that branch.** It was reviewed only for suspicious code (none found),
  not for correctness.

To finish it:

1. `git checkout wip/survey-day-restructure && git merge main`. `main` has newer commits;
   resolve any conflicts in `trach/instrument/*`, keeping main's fixes: re-ask the promise
   when behaviour changes, nearest-rule promise question, quoted promise in the summary.
2. Finish the adapter in `trach/student_api.py` on top of the new engine API and drop its
   replay/undo workarounds.
3. Update `web/student/app.js` so chapters follow the new topic order. Rewards must
   depend on progress only, never on answers (tested).
4. Show each topic's scene line once, on its first screen only.
5. Compact House Rules card: one line per topic, tap to expand.
6. Run `python -m pytest -q tests` until it's green, then
   `python -m bench.instrument_bench --match`, and compare against the previous numbers
   (~31 screens, ~6.2 min, 43/229 rooms crossing a true firm limit with realistic noise).
7. Re-capture screenshots: `NODE_PATH=$(npm root -g) node web/student/screenshots/capture.js http://127.0.0.1:8766`.
8. Merge into `main`.

## Next priorities (from the evidence, in order)

1. **Cognitive interviews and test–retest for the survey** (docs §4.6). Self-flattering
   answers are the largest measured loss (§12.9 value of information). The learned
   per-topic rates point at clutter and noise items first.
2. **Week-2 loop as a product feature:** roommate reports, rule re-agreement, swap
   exchange. It's the second-biggest lever (§12.9) and isn't in either UI yet.
3. **Turn robust scoring on in the console** (`ScoringConfig(robust_samples=8)`) and
   surface "fragile" rooms prominently.
4. **2,000-student speed:** the single-stage solve is in, but timings were measured only
   under CPU contention. Re-measure on an idle machine
   (`python -m bench.run_bench --only scale`) and update §14. If it's still over 2 min,
   try `shortlist 16/12` above ~1,500 students (cost: ~0.3% friction).
5. **Food-topic policy:** take the §12.11 trade-off to partner colleges ("limits only"
   halves segregation for +27% friction) before the pilot.
6. **Pilot prerequisites:** a legal opinion on DPDP and parental consent (§13.1), an
   in-person RA follow-up plan for flagged rooms (non-response, §9.6), and the trial
   pre-registration (§10).

## Known caveats

- All §12 results come from fictional students and a simulated world. They test the
  method, not real outcomes.
- Some benchmark timings in §12.1 were recorded while other jobs shared the CPU.
- `bench/*_bench.py` runs take 10–60 min each; `python -m bench.run_bench --quick` writes
  `results_quick.json` and never overwrites published numbers.
