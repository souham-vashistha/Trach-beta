"""Stage 0.5: learn the reporting-error prior from week-2 roommate reports (docs §5.6, §9.1).

At the week-2 pulse each student privately reports what their roommate actually does on
the topics in their agreement. Comparing a student's *self-report* with what roommates
observe gives, per topic, how often people describe themselves one level less disruptive
than they are. That is the `prior_idealise` that robust scoring plans for.

Estimator: with self = true - I (I ~ Bernoulli(q), idealisation) plus symmetric ±1 slips
on both the self-report and the roommate's observation, E[observed - self] = q: the slips
average to zero. (Counting only differences of exactly +1 is biased low: a slip on top of an
idealised answer gives a difference of 2 or 0.) Small topics are shrunk toward the pooled rate.
"""
from __future__ import annotations

import numpy as np

from ..model import INTENSITY, N_LEVELS, UNKNOWN


def roommate_observations(true_behaviour: np.ndarray, groups, pulse_responded: np.ndarray,
                          seed: int = 0, slip: float = 0.10) -> np.ndarray:
    """Simulated week-2 roommate reports: for each student, a roommate who answered the pulse
    reports their actual behaviour (with symmetric ±1 slips); UNKNOWN if nobody answered."""
    rng = np.random.default_rng(seed + 90_000)
    obs = np.full(true_behaviour.shape, UNKNOWN, np.int16)
    hi = (N_LEVELS - 1)[None, :]
    for g in groups:
        for s in g:
            if any(pulse_responded[o] for o in g if o != s):
                row = true_behaviour[s].astype(np.int16)
                e = (rng.random(row.shape) < slip) * rng.choice([-1, 1], row.shape)
                obs[s] = np.clip(row + e, 0, hi[0])
    return obs


def estimate_idealisation(self_behaviour: np.ndarray, observed: np.ndarray, shrink: float = 50.0) -> np.ndarray:
    """Per-topic idealisation rate (T,). Topics without intensity semantics get 0."""
    T = self_behaviour.shape[1]
    ok = (observed != UNKNOWN) & (self_behaviour != UNKNOWN)
    d = np.where(ok, observed.astype(np.int16) - self_behaviour.astype(np.int16), 0).astype(float)
    n = ok.sum(0).astype(float)
    raw = np.where(n > 0, d.sum(0) / np.maximum(n, 1), 0.0)
    pooled = d[:, INTENSITY].sum() / max(n[INTENSITY].sum(), 1)
    q = (raw * n + pooled * shrink) / (n + shrink)
    return np.where(INTENSITY, np.clip(q, 0.0, 0.6), 0.0)[:T]
