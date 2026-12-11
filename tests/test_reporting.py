"""Reporting-error prior: recovers known idealisation rates from roommate observations."""
from __future__ import annotations

import numpy as np

from trach.learn.reporting import estimate_idealisation
from trach.model import INTENSITY, N_LEVELS, T


def test_recovers_per_topic_idealisation_despite_symmetric_slips():
    rng = np.random.default_rng(0)
    n = 20_000
    q = np.array([0.25, 0.05, 0.30, 0.25, 0.45, 0.10, 0.20, 0.0])
    hi = (N_LEVELS - 1)[None, :]
    true = rng.integers(1, 4, (n, T))                        # interior levels: no clipping bias
    self_rep = true - ((rng.random((n, T)) < q) & INTENSITY[None, :])
    self_rep = np.clip(self_rep + (rng.random((n, T)) < 0.1) * rng.choice([-1, 1], (n, T)), 0, hi)
    obs = np.clip(true + (rng.random((n, T)) < 0.1) * rng.choice([-1, 1], (n, T)), 0, hi)
    est = estimate_idealisation(self_rep.astype(np.int16), obs.astype(np.int16), shrink=0)
    assert np.abs(est[INTENSITY] - q[INTENSITY]).max() < 0.02
    assert est[~INTENSITY].tolist() == [0.0]
