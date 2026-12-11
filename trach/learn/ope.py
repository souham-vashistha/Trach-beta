"""Off-policy evaluation of placement rules from logged, randomised placements.

Logging policy pi0: K diverse near-optimal drafts of the live ruleset, one chosen uniformly
at random (docs §9.3). A student's propensity for the room they got is the share of the K
drafts that put them in exactly that room. A candidate ruleset pi1 is represented the same
way (K drafts of its own, uniform), so pi1(room | student) is also a share of drafts.

Estimators of V(pi1) = mean P(recurring disruption) under pi1, from responders only:

  * DM    direct method: a fitted outcome model averaged over pi1's rooms
  * IPS   inverse propensity: mean of w_i * y_i,  w_i = pi1(G_i | i) / pi0(G_i | i)
  * SNIPS self-normalised IPS: sum(w y) / sum(w)
  * DR    doubly robust: DM + mean of w_i * (y_i - q(i, G_i))

The unit is the student-in-room. This ignores that a student's outcome depends on who else
is in the room (and who else got moved) - an approximation that is exact only when pi1 and
pi0 agree on the whole room, which is exactly the event the weights condition on.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass

import numpy as np


def room_shares(drafts) -> dict[int, Counter]:
    """drafts: list of K drafts (each a list of groups) -> student -> Counter(room -> share)."""
    k = len(drafts)
    out: dict[int, Counter] = defaultdict(Counter)
    for d in drafts:
        for g in d:
            key = tuple(sorted(g))
            for s in key:
                out[s][key] += 1.0 / k
    return out


@dataclass
class OPEResult:
    dm: float
    ips: float
    snips: float
    dr: float
    overlap: float       # share of logged responders whose logged room has pi1 > 0
    ess: float           # effective sample size of the IPS weights
    n: int

    def as_dict(self):
        return {k: round(float(v), 4) for k, v in self.__dict__.items()}


def evaluate(logged_groups, y: dict, responded: dict, pi0: dict, pi1: dict,
             q_logged: dict, dm_value: float) -> OPEResult:
    """y, responded, q_logged: student -> value for the logged room; pi0/pi1 from room_shares;
    dm_value: the direct model's estimate of V(pi1)."""
    w, ys, qs = [], [], []
    for g in logged_groups:
        key = tuple(sorted(g))
        for s in key:
            if not responded.get(s, False):
                continue
            p0 = pi0[s][key]
            p1 = pi1.get(s, Counter())[key]
            w.append(p1 / p0 if p0 > 0 else 0.0)
            ys.append(float(y[s]))
            qs.append(float(q_logged[s]))
    w, ys, qs = map(np.array, (w, ys, qs))
    n = len(w)
    ips = float((w * ys).mean())
    snips = float((w * ys).sum() / w.sum()) if w.sum() > 0 else float("nan")
    dr = float(dm_value + (w * (ys - qs)).mean())
    ess = float(w.sum() ** 2 / (w ** 2).sum()) if (w ** 2).sum() > 0 else 0.0
    return OPEResult(dm_value, ips, snips, dr, float((w > 0).mean()), ess, n)
