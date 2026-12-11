"""Warden operations: edit validation, minimal-disruption reruns, swap exchange."""
from __future__ import annotations

import numpy as np
import pytest

from trach.model import TOPIC_INDEX as TI
from trach.ops import apply_exchanges, swap_exchange, validate_edit
from trach.pipeline import run_job
from trach.scoring import Scorer, ScoringConfig
from trach.synth import make_cohort, make_rooms
from tests.test_engine import blank


def test_edit_validation_blocks_firm_limit_and_names_the_topic():
    c = blank(4)
    t = TI["late_activity"]
    c.behaviour[3, t] = c.flex[3, t] = 4          # owl, cannot change
    c.pref[0, t] = c.acc[0, t] = 1                # A: firm limit
    sc = Scorer(c)
    chk = validate_edit(sc, [(0, 1), (2, 3)], ("swap", 1, 3))   # puts owl with A
    assert not chk.allowed
    assert any("Lights and activity late at night" in r for r in chk.reasons)
    ok = validate_edit(sc, [(0, 1), (2, 3)], ("swap", 1, 2))   # A with an early sleeper
    assert ok.allowed and ok.new_groups


def test_edit_validation_rejects_incomplete_rooms():
    sc = Scorer(blank(4))
    chk = validate_edit(sc, [(0, 1), (2, 3)], ("move", 0, 1))
    assert not chk.allowed


def test_rerun_with_stability_changes_few_rooms():
    c = make_cohort(300, seed=12)
    rooms = make_rooms(300)
    first = run_job(c, rooms, time_limit=30)
    # A different fairness setting would normally reshuffle many rooms.
    cfg = ScoringConfig(gamma=0.5)
    free = run_job(c, rooms, cfg, time_limit=30)
    stable = run_job(c, rooms, cfg, previous=first.solve.groups, stability=40, time_limit=30)
    prev = set(map(tuple, first.solve.groups))
    changed_free = len(prev - set(map(tuple, free.solve.groups)))
    changed_stable = len(prev - set(map(tuple, stable.solve.groups)))
    assert changed_stable < changed_free
    assert stable.solve.placed == first.solve.placed


def test_swap_exchange_finds_mutually_improving_swap_and_protects_stayers():
    c = blank(4)
    t = TI["late_activity"]
    # Rooms (0,1) and (2,3): 0 and 3 are owls, 1 and 2 early sleepers who mildly mind.
    c.behaviour[[0, 3], t] = c.flex[[0, 3], t] = 3
    c.pref[[1, 2], t] = 0
    c.pref[[0, 3], t] = 4
    sc = Scorer(c)
    ex = swap_exchange(sc, [(0, 1), (2, 3)], requesters=[1], volunteers=[3])
    assert len(ex) == 1
    new = apply_exchanges([(0, 1), (2, 3)], ex)
    assert sorted(new) == [(0, 3), (1, 2)]


def test_swap_exchange_never_crosses_firm_limits():
    c = make_cohort(200, seed=13)
    job = run_job(c, make_rooms(200), time_limit=20)
    rng = np.random.default_rng(0)
    req = rng.choice(200, 30, replace=False).tolist()
    ex = swap_exchange(job.scorer, job.solve.groups, req, max_cycle=3)
    new = apply_exchanges(job.solve.groups, ex)
    for size in (2, 3):
        gl = [g for g in new if len(g) == size]
        assert job.scorer.score(np.array(gl)).feasible.all()
    assert sorted(s for g in new for s in g) == sorted(s for g in job.solve.groups for s in g)


def test_apply_exchanges_keeps_stayers_in_their_rooms():
    """Regression: the new groups must replace the right rooms (stayers don't move)."""
    c = blank(4)
    t = TI["late_activity"]
    c.behaviour[[0, 3], t] = c.flex[[0, 3], t] = 3
    c.pref[[1, 2], t] = 0
    c.pref[[0, 3], t] = 4
    sc = Scorer(c)
    groups = [(0, 1), (2, 3)]
    ex = swap_exchange(sc, groups, requesters=[1], volunteers=[3])
    new = apply_exchanges(groups, ex)
    assert 0 in new[0] and 2 in new[1]          # stayers 0 and 2 keep their rooms
    assert new == [(0, 3), (1, 2)]


def test_validate_edit_reports_true_burden_change_for_movers():
    c = make_cohort(120, seed=14)
    job = run_job(c, make_rooms(120), time_limit=20)
    groups = [g for g in job.solve.groups if len(g) == 2][:2]
    a, b = groups[0][0], groups[1][0]
    chk = validate_edit(job.scorer, groups, ("swap", a, b))
    if not chk.allowed:
        return
    before = {s: float(x) for g in groups for s, x in zip(g, job.scorer.score(np.array([g])).burden[0])}
    after = {s: float(x) for g in chk.new_groups for s, x in zip(g, job.scorer.score(np.array([g])).burden[0])}
    for s, d in chk.burden_delta.items():
        assert d == pytest.approx(after[s] - before[s], abs=0.051)


def test_edit_validation_respects_capacity_and_locks():
    sc = Scorer(blank(5))
    groups = [(0, 1), (2, 3, 4)]
    full = validate_edit(sc, groups, ("move", 0, 1), capacities=[2, 3], room_names=["D-1", "T-1"])
    assert not full.allowed and "T-1 is full" in full.reasons[0]
    locked = validate_edit(sc, groups, ("swap", 0, 2), locked={1}, room_names=["D-1", "T-1"])
    assert not locked.allowed and "locked" in locked.reasons[0]


def test_swap_exchange_ignores_locked_rooms():
    c = blank(4)
    t = TI["late_activity"]
    c.behaviour[[0, 3], t] = c.flex[[0, 3], t] = 3
    c.pref[[1, 2], t] = 0
    c.pref[[0, 3], t] = 4
    ex = swap_exchange(Scorer(c), [(0, 1), (2, 3)], requesters=[1], volunteers=[3], locked_rooms={1})
    assert ex == []


def test_rerun_keeps_surviving_groups_behind_the_same_door():
    c = make_cohort(200, seed=15)
    rooms = make_rooms(200)
    first = run_job(c, rooms, time_limit=20)
    again = run_job(c, rooms, ScoringConfig(gamma=0.5), previous=first.solve.groups,
                    previous_assignment=first.assignment, time_limit=20)
    same = {tuple(g) for g in first.assignment.values()} & {tuple(g) for g in again.assignment.values()}
    inv1 = {tuple(g): r for r, g in first.assignment.items()}
    inv2 = {tuple(g): r for r, g in again.assignment.items()}
    assert same and all(inv1[g] == inv2[g] for g in same)


def test_blocked_reason_names_the_student_and_their_limit():
    c = blank(2)
    t = TI["late_activity"]
    c.behaviour[1, t] = c.flex[1, t] = 4
    c.pref[0, t] = c.acc[0, t] = 1
    from trach.explain import explain_infeasible
    msg = explain_infeasible(Scorer(c), (0, 1))[0]
    assert "s0's firm limit" in msg and "s1" in msg and "can't change" in msg


def test_exchange_rooms_are_the_movers_current_rooms():
    c = make_cohort(200, seed=16)
    job = run_job(c, make_rooms(200), time_limit=20)
    groups = job.solve.groups
    where = {s: r for r, g in enumerate(groups) for s in g}
    rng = np.random.default_rng(1)
    ex = swap_exchange(job.scorer, groups, rng.choice(200, 40, replace=False).tolist(),
                       rng.choice(200, 20, replace=False).tolist())
    for e in ex:
        assert all(where[s] == r for s, r in zip(e.movers, e.rooms))
        for k, s in enumerate(e.movers):     # mover k ends up where mover k+1 was
            nxt = e.rooms[(k + 1) % len(e.rooms)]
            assert s in e.new_rooms[e.rooms.index(nxt)]
