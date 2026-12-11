"""Segregation audit: the index means what the docs say it means."""
from __future__ import annotations

import numpy as np

from trach.fairness import neutralise, segregation, soften_firm, synthetic_groups
from trach.model import N_LEVELS, TOPIC_INDEX as TI
from trach.synth import make_cohort


def test_full_separation_scores_one_and_random_scores_about_zero():
    labels = np.array([0] * 300 + [1] * 300)
    separated = [(i, i + 1) for i in range(0, 600, 2)]
    assert segregation(separated, labels).isolation_index == 1.0
    rng = np.random.default_rng(0)
    vals = []
    for _ in range(50):
        p = rng.permutation(600)
        vals.append(segregation([(p[i], p[i + 1]) for i in range(0, 600, 2)], labels).isolation_index)
    assert abs(np.mean(vals)) < 0.02


def test_synthetic_groups_correlate_with_diet():
    c = make_cohort(2000, seed=3)
    lab = synthetic_groups(c, 3)
    t = TI["food"]
    veg = c.acc[:, t] <= 2
    assert lab[veg].mean() > lab[~veg].mean() + 0.3


def test_neutralise_and_soften_only_touch_their_topic():
    c = make_cohort(50, seed=4)
    t = TI["food"]
    n = neutralise(c, "food")
    s = soften_firm(c, "food")
    assert (n.acc[:, t] == N_LEVELS[t] - 1).all() and (s.acc[:, t] == N_LEVELS[t] - 1).all()
    other = [k for k in range(c.acc.shape[1]) if k != t]
    assert (n.acc[:, other] == c.acc[:, other]).all() and (s.pref == c.pref).all()
