"""Behavioural tests for the matching engine (run: python -m pytest -q)."""
from __future__ import annotations

import numpy as np
import pytest

from trach.audit import summary
from trach.candidates import exhaustive, score_all_pairs
from trach.model import N_LEVELS, T, TOPIC_INDEX as TI, UNKNOWN, Cohort, Room
from trach.pipeline import run_job
from trach.scoring import Scorer, ScoringConfig, phi
from trach.solver import attach_rooms, build_candidates, solve
from trach.synth import make_cohort, make_rooms


def blank(n: int) -> Cohort:
    """n identical, maximally easy-going students (everything level 0, tolerate all)."""
    beh = np.zeros((n, T), np.int8)
    acc = np.tile((N_LEVELS - 1).astype(np.int8), (n, 1))
    acc[:, TI["fan_ac"]] = 4
    pref = acc.copy()
    pref[:, TI["fan_ac"]] = 0
    return Cohort(np.array([f"s{i}" for i in range(n)]), beh, beh.copy(), pref, acc,
                  np.ones((n, T), np.int8), np.full(n, 2, np.int8), np.zeros(n, np.uint16),
                  np.zeros(n, np.int8))


def score(c, *groups):
    """Score groups of mixed sizes; returns per-group (feasible, burden, norms, change)."""
    sc = Scorer(c)
    out = [None] * len(groups)
    for size in (2, 3):
        pos = [i for i, g in enumerate(groups) if len(g) == size]
        if pos:
            r = sc.score(np.array([groups[i] for i in pos]))
            for k, i in enumerate(pos):
                out[i] = r.__class__(*(getattr(r, f)[k:k + 1] for f in r.__dataclass_fields__))
    from types import SimpleNamespace as NS
    cat = lambda f: [getattr(o, f)[0] for o in out]  # noqa: E731
    return NS(feasible=np.array(cat("feasible")), burden=cat("burden"), norms=cat("norms"),
              change=cat("change"), review=np.array(cat("review")), unknowns=np.array(cat("unknowns")),
              cost=np.array(cat("cost")))


# ---------------------------------------------------------------- scoring rules

def test_identical_easygoing_students_have_zero_burden():
    r = score(blank(3), (0, 1), (0, 1, 2))
    assert r.feasible.all() and all((b == 0).all() for b in r.burden)


def test_one_sided_conflict_burdens_only_the_affected_student():
    c = blank(2)
    t = TI["late_activity"]
    c.behaviour[1, t] = 3            # night owl
    c.flex[1, t] = 3                 # cannot change
    c.pref[0, t] = 1                 # early sleeper prefers <= 23:30 but accepts anything
    r = score(c, (0, 1))
    assert r.feasible[0]
    assert r.burden[0][0] > 0 and r.burden[0][1] == 0


def test_firm_limit_without_alternative_is_infeasible():
    c = blank(2)
    t = TI["late_activity"]
    c.behaviour[1, t] = c.flex[1, t] = 3
    c.pref[0, t] = c.acc[0, t] = 1   # firm limit
    assert not score(c, (0, 1)).feasible[0]


def test_confirmed_change_makes_firm_limit_workable_and_is_counted():
    c = blank(2)
    t = TI["late_activity"]
    c.behaviour[1, t] = 3
    c.flex[1, t] = 1                 # commits to lights out by 23:30
    c.pref[0, t] = c.acc[0, t] = 1
    r = score(c, (0, 1))
    assert r.feasible[0]
    assert r.change[0][1, t] == 2 and r.norms[0][t] == 1
    assert r.burden[0][1] == 2 and r.burden[0][0] == 0


def test_additive_load_makes_triple_infeasible_although_every_pair_is_feasible():
    """A accepts friends visiting at most weekly. B and C each have friends over weekly.
    A+B: weekly. A+C: weekly. A+B+C: twice weekly -> past A's firm limit."""
    c = blank(3)
    t = TI["guests"]
    c.behaviour[:, t] = c.flex[:, t] = [0, 2, 2]
    c.pref[0, t] = c.acc[0, t] = 2
    r = score(c, (0, 1), (0, 2), (1, 2), (0, 1, 2))
    assert r.feasible[:3].all()
    assert not r.feasible[3]
    # If B and C both commit to 'monthly', the room works (1 + 1 visits <= weekly).
    c.flex[1:, t] = 1
    r = score(c, (0, 1, 2))
    assert r.feasible[0] and r.norms[0][t] == 1 and r.change[0][1:, t].tolist() == [1, 1]


def test_threshold_topics_are_pairwise_decomposable():
    """Helly property: for 'max'-aggregated and shared-setting topics, a triple whose three
    pairs are feasible is itself feasible. Checked on random cohorts with additive topics
    neutralised, so joint checks are only needed for additive load."""
    c = make_cohort(120, seed=11)
    for key in ("guests", "in_room_audio"):
        t = TI[key]
        c.acc[:, t] = N_LEVELS[t] - 1
    sc = Scorer(c)
    pt = score_all_pairs(sc)
    rng = np.random.default_rng(0)
    tri = rng.integers(0, 120, (60_000, 3))
    tri = tri[(tri[:, 0] != tri[:, 1]) & (tri[:, 0] != tri[:, 2]) & (tri[:, 1] != tri[:, 2])]
    ok = (np.isfinite(pt.cost[tri[:, 0], tri[:, 1]]) & np.isfinite(pt.cost[tri[:, 0], tri[:, 2]])
          & np.isfinite(pt.cost[tri[:, 1], tri[:, 2]]))
    r = sc.score_chunked(tri[ok])
    # 'review' groups depend on imputation and may differ; everything else must be feasible
    assert r.feasible.all()


def test_triple_burden_is_not_the_sum_of_pair_burdens():
    """A night owl's two roommates both carry the late-lights cost; pair sums double count
    the owl's side and miss that the norm must be shared."""
    c = blank(3)
    t = TI["late_activity"]
    c.behaviour[0, t] = c.flex[0, t] = 3
    c.pref[1:, t] = 1
    r = score(c, (0, 1), (0, 2), (1, 2), (0, 1, 2))
    assert r.burden[3].tolist() == [0, r.burden[0][1], r.burden[1][1]]


def test_channel_dedup_counts_same_disruption_less_than_twice():
    c = blank(2)
    for key in ("late_activity", "early_alarm"):   # both 'sleep' channel
        t = TI[key]
        c.behaviour[1, t] = c.flex[1, t] = 2
        c.pref[0, t] = 0
    r = score(c, (0, 1))
    raw = 2 + 2
    assert r.burden[0][0] == pytest.approx(2 + 0.5 * 2) and r.burden[0][0] < raw


def test_unknown_answer_that_could_break_eligibility_goes_to_review():
    c = blank(2)
    t = TI["late_activity"]
    c.pref[0, t] = c.acc[0, t] = 0
    c.behaviour[1, t] = c.flex[1, t] = UNKNOWN
    # cohort conservative imputation of late_activity is 0 here (everyone else 0) -> need variety
    c2 = make_cohort(50, seed=3)
    c2.behaviour[:2] = c.behaviour; c2.flex[:2] = c.flex; c2.pref[:2] = c.pref; c2.acc[:2] = c.acc
    r = Scorer(c2).score(np.array([(0, 1)]))
    assert r.unknowns[0] >= 1
    assert r.review[0] or not r.feasible[0] or r.cost[0] > 0


def test_convex_phi_prefers_balance_only_when_totals_match():
    assert phi(np.array([3.0, 3.0]), 0.125).sum() < phi(np.array([6.0, 0.0]), 0.125).sum()
    assert phi(np.array([8.0, 0, 0, 0]), 0.125).sum() < phi(np.array([7.0, 7, 7, 7]), 0.125).sum()


# ---------------------------------------------------------------- optimisation

def test_best_looking_pair_is_not_chosen_when_it_blocks_a_better_whole():
    """Pair AB is the cheapest, but A-B leaves C and D incompatible; AC + BD is better overall."""
    c = blank(4)
    t = TI["in_room_audio"]
    c.behaviour[:, t] = c.flex[:, t] = [0, 0, 3, 3]
    c.pref[:, t] = [0, 0, 3, 3]
    c.acc[:, t] = [4, 4, 0, 0]    # C, D cannot stand each other's... (they need silence)
    sc = Scorer(c)
    cand = build_candidates(c, *exhaustive(sc, sizes=(2,)))
    r = solve(4, cand, {2: 2})
    assert r.placed == 4
    assert sorted(map(sorted, r.groups)) in ([[0, 2], [1, 3]], [[0, 3], [1, 2]])


def test_locked_groups_survive_reruns():
    c = make_cohort(60, seed=5)
    rooms = make_rooms(60)
    first = run_job(c, rooms, time_limit=20)
    lock = first.solve.groups[:5]
    again = run_job(c, rooms, ScoringConfig(gamma=0.5), locked=lock, time_limit=20)
    for g in lock:
        assert tuple(g) in {tuple(x) for x in again.solve.groups}


def test_room_inventory_is_respected_and_nobody_is_placed_twice():
    c = make_cohort(120, seed=6)
    rooms = make_rooms(120, triple_share=0.5)
    r = run_job(c, rooms, time_limit=20)
    seen = [s for g in r.solve.groups for s in g]
    assert len(seen) == len(set(seen))
    assert sum(len(g) == 3 for g in r.solve.groups) <= sum(x.capacity == 3 for x in rooms)
    assert sum(len(g) == 2 for g in r.solve.groups) <= sum(x.capacity == 2 for x in rooms)
    assert all(r.scorer.score(np.array([g])).feasible[0] for g in r.solve.groups)


def test_odd_roster_leaves_a_flagged_student_not_a_half_room():
    c = make_cohort(41, seed=7)
    rooms = [Room(f"D{i}", 2) for i in range(25)]
    r = run_job(c, rooms, time_limit=20)
    assert all(len(g) == 2 for g in r.solve.groups)
    assert len(r.unplaced) >= 1 and all(isinstance(v, str) for v in r.unplaced.values())


def test_manual_mode_returns_groups_by_size_without_room_numbers():
    c = make_cohort(30, seed=8)
    r = run_job(c, make_rooms(30), mode="manual", time_limit=20)
    assert set(r.assignment) <= {2, 3}


def test_shortlist_matches_exhaustive_on_small_cohort():
    c = make_cohort(30, seed=9)
    rooms = make_rooms(30)
    sc = Scorer(c)
    from collections import Counter
    rbs = dict(Counter(x.capacity for x in rooms))
    ex = solve(30, build_candidates(c, *exhaustive(sc)), rbs)
    sh = run_job(c, rooms, time_limit=20)
    assert sh.solve.placed == ex.placed
    assert sh.solve.cost <= ex.cost * 1.02


def test_determinism():
    c = make_cohort(150, seed=10)
    rooms = make_rooms(150)
    a = run_job(c, rooms, time_limit=20)
    b = run_job(c, rooms, time_limit=20)
    assert sorted(a.solve.groups) == sorted(b.solve.groups)
