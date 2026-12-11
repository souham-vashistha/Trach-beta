"""Off-policy evaluation estimators: sanity in cases with a known answer."""
from __future__ import annotations

import numpy as np

from trach.learn.ope import evaluate, room_shares


def test_same_policy_gives_weights_of_one_and_ips_equals_observed_mean():
    d1 = [(0, 1), (2, 3)]
    d2 = [(0, 2), (1, 3)]
    pi = room_shares([d1, d2])
    assert pi[0][(0, 1)] == 0.5 and pi[0][(0, 2)] == 0.5
    y = {0: 1, 1: 0, 2: 1, 3: 0}
    resp = {s: True for s in y}
    q = {s: 0.5 for s in y}
    r = evaluate(d1, y, resp, pi, pi, q, dm_value=0.5)
    assert r.ips == 0.5 and r.snips == 0.5 and r.overlap == 1.0 and r.ess == 4.0
    assert r.dr == 0.5


def test_no_overlap_is_reported_not_hidden():
    pi0 = room_shares([[(0, 1), (2, 3)]])
    pi1 = room_shares([[(0, 2), (1, 3)]])
    y = {0: 1, 1: 0, 2: 1, 3: 0}
    r = evaluate([(0, 1), (2, 3)], y, {s: True for s in y}, pi0, pi1, {s: 0.3 for s in y}, dm_value=0.3)
    assert r.overlap == 0.0 and r.ess == 0.0 and np.isnan(r.snips)
    assert r.dr == 0.3          # falls back to the direct model
