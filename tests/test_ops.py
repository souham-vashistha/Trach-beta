"""Warden operations: edit validation, minimal-disruption reruns, swap exchange."""
from __future__ import annotations

import numpy as np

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
