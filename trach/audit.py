"""Assignment quality metrics: friction, fairness, robustness, exchange stability."""
from __future__ import annotations

import numpy as np

from .model import N_LEVELS, UNKNOWN, Cohort
from .scoring import Scorer


def burdens(scorer: Scorer, groups) -> np.ndarray:
    out = []
    for size in (2, 3):
        gs_ = [g for g in groups if len(g) == size]
        if gs_:
            out.append(scorer.score(np.array(gs_)).burden.ravel())
    return np.concatenate(out) if out else np.zeros(0)


def summary(scorer: Scorer, groups, n_students: int) -> dict:
    b = burdens(scorer, groups)
    placed = len(b)
    sb = np.sort(b)
    gini = float((2 * np.arange(1, placed + 1) - placed - 1).dot(sb) / (placed * sb.sum())) if sb.sum() else 0.0
    return {
        "placed": placed, "coverage": placed / n_students,
        "total_burden": float(b.sum()), "mean": float(b.mean()), "p90": float(np.quantile(b, .9)),
        "max": float(b.max()), "share_zero": float((b == 0).mean()), "gini": round(gini, 3),
    }


def perturb(c: Cohort, rate: float, seed: int) -> Cohort:
    """Self-report noise: each known behaviour/tolerance answer shifts +-1 with prob `rate`."""
    rng = np.random.default_rng(seed)
    out = c.subset(np.arange(c.n))
    for name in ("behaviour", "pref"):
        arr = getattr(out, name).astype(np.int16)
        hit = (rng.random(arr.shape) < rate) & (arr != UNKNOWN)
        arr = np.where(hit, arr + rng.choice([-1, 1], arr.shape), arr)
        arr = np.clip(arr, 0, N_LEVELS[None, :] - 1)
        setattr(out, name, arr.astype(np.int8))
    out.flex = np.minimum(out.flex, out.behaviour).astype(np.int8)
    out.flex = np.where(out.behaviour == UNKNOWN, UNKNOWN, out.flex).astype(np.int8)
    out.acc = np.maximum(out.acc, out.pref).astype(np.int8)
    return out


def robustness(c: Cohort, groups, rate=0.15, draws=20, cfg=None) -> dict:
    """How often does a chosen room become infeasible if answers were a bit off?"""
    broken = []
    for d in range(draws):
        s = Scorer(perturb(c, rate, 1000 + d), cfg)
        bad = 0
        for size in (2, 3):
            gs_ = [g for g in groups if len(g) == size]
            if gs_:
                bad += int((~s.score(np.array(gs_)).feasible).sum())
        broken.append(bad / len(groups))
    return {"noise_rate": rate, "rooms_broken_mean": float(np.mean(broken)),
            "rooms_broken_p95": float(np.quantile(broken, .95))}


def exchange_blocking(scorer: Scorer, groups, sample: int = 20000, seed: int = 0) -> dict:
    """Exchange stability (pairs only): would two students in different rooms both be
    strictly better off swapping places, with nobody pushed past a firm limit?"""
    rng = np.random.default_rng(seed)
    doubles = [g for g in groups if len(g) == 2]
    if len(doubles) < 2:
        return {"checked": 0, "blocking_swaps": 0}
    D = np.array(doubles)
    base = scorer.score(D).burden
    pos = {}
    for r, (a, b) in enumerate(doubles):
        pos[a] = (r, 0)
        pos[b] = (r, 1)
    rr = rng.integers(0, len(doubles), (sample, 2))
    rr = rr[rr[:, 0] != rr[:, 1]]
    sa = rng.integers(0, 2, len(rr))
    sb = rng.integers(0, 2, len(rr))
    # student x = D[r0, sa] swaps with y = D[r1, sb]
    x = D[rr[:, 0], sa]; y = D[rr[:, 1], sb]
    xm = D[rr[:, 0], 1 - sa]; ym = D[rr[:, 1], 1 - sb]
    new1 = scorer.score(np.stack([y, xm], 1))  # y moves in with x's mate
    new2 = scorer.score(np.stack([x, ym], 1))
    ok = new1.feasible & new2.feasible
    x_gain = base[rr[:, 0], sa] - new2.burden[:, 0]
    y_gain = base[rr[:, 1], sb] - new1.burden[:, 0]
    # mates must not be made worse off past a firm limit (feasible) - we report strict mutual gain
    block = ok & (x_gain > 0) & (y_gain > 0)
    return {"checked": int(len(rr)), "blocking_swaps": int(block.sum()),
            "rate": float(block.mean()) if len(rr) else 0.0}
