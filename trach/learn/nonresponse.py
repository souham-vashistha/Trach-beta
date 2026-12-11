"""Correcting outcome-dependent non-response with the week-2 pulse.

Week-6 follow-up is answered less by students who are unhappy (docs §9.6). The week-2
pulse is answered by most students and its "is anything recurring?" answer predicts the
week-6 outcome, so it can stand in for the missing outcome when modelling who responds:

    P(respond at week 6 | week-2 status)   for status in {disrupted, fine, no pulse}

Each week-6 responder is weighted by the inverse of that probability (inverse probability
of response weighting). This removes the bias to the extent that week-2 status explains
week-6 response; any part of non-response that depends on the week-6 outcome *beyond*
week-2 status remains, so report it as a bound, not a correction.
"""
from __future__ import annotations

import numpy as np


def ipw_weights(week2_status: np.ndarray, responded6: np.ndarray, floor: float = 0.05) -> np.ndarray:
    """week2_status: per student 0 = fine, 1 = disrupted, -1 = no pulse answer.
    Returns a weight per student (0 for week-6 non-responders)."""
    w = np.zeros(len(week2_status))
    for s in (-1, 0, 1):
        m = week2_status == s
        if m.any():
            p = max(responded6[m].mean(), floor)
            w[m & responded6] = 1.0 / p
    return w


def weighted_rate(y6: np.ndarray, w: np.ndarray) -> float:
    return float((w * y6).sum() / w.sum()) if w.sum() > 0 else float("nan")


def bounds(y6: np.ndarray, responded6: np.ndarray) -> tuple[float, float]:
    """Worst-case (Manski) bounds: every non-responder fine vs. every non-responder disrupted."""
    n = len(y6)
    obs = (y6 * responded6).sum()
    return float(obs / n), float((obs + (~responded6).sum()) / n)
