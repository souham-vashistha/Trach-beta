"""Stage-1 learning: calibrate the rules' severities from week-6 outcomes.

We keep the rule *structure* (negotiated norms, channels, firm limits as hard
constraints) and learn only how much each kind of friction matters:

    logit P(student reports recurring disruption)
        = a + sum_c beta_c * channel_cost_c + beta_chg * levels_changed
            + beta_iso * isolation + beta_unk * unknowns_in_room

Features come from the *engine's* view of the room (reported answers), because
that is all the engine will ever have at placement time. Coefficients are
constrained >= 0 (more friction never helps: a monotonicity prior that also
stops noise from flipping signs), lightly L2-regularised, with room-cluster
bootstrap intervals. The learned betas, rescaled to mean 1 over channels, become
the next ruleset's ``ScoringConfig``.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.optimize import minimize

from ..model import CHANNELS
from ..scoring import ScoringConfig, Scorer, _isolation, channel_costs

FEATURES = [f"channel:{c}" for c in CHANNELS] + ["levels_changed", "isolation", "unknowns_in_room"]


def features(scorer: Scorer, groups) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per-student feature matrix from the engine's (reported) view. Returns X, rows, room."""
    X, rows, room = [], [], []
    rid = 0
    for size in (2, 3):
        gl = [g for g in groups if len(g) == size]
        if not gl:
            continue
        idx = np.array(gl, dtype=np.int64)
        gs = scorer.score(idx)
        cc = channel_costs(gs.tol, scorer.cfg.channel_rest_factor)
        chg = gs.change.sum(2).astype(np.float32)
        iso = _isolation(scorer.c, idx) if size == 3 else np.zeros(idx.shape, np.float32)
        unk = np.repeat(gs.unknowns[:, None], size, 1).astype(np.float32)
        f = np.concatenate([cc, chg[..., None], iso[..., None], unk[..., None]], 2)
        X.append(f.reshape(-1, f.shape[2]))
        rows.append(idx.ravel())
        room.append(np.repeat(np.arange(rid, rid + len(idx)), size))
        rid += len(idx)
    return np.concatenate(X), np.concatenate(rows), np.concatenate(room)


def _fit(X, y, l2=0.05):
    k = X.shape[1]

    def nll(w):
        a, b = w[0], w[1:]
        z = a + X @ b
        ll = np.logaddexp(0, z) - y * z
        p = 1 / (1 + np.exp(-z))
        g = np.r_[(p - y).sum(), X.T @ (p - y)] + np.r_[0, 2 * l2 * b * len(y) / 100]
        return ll.sum() + l2 * (b @ b) * len(y) / 100, g

    w0 = np.r_[np.log(max(y.mean(), 1e-3) / max(1 - y.mean(), 1e-3)), np.zeros(k)]
    bounds = [(None, None)] + [(0, None)] * k
    return minimize(nll, w0, jac=True, method="L-BFGS-B", bounds=bounds).x


@dataclass
class Calibration:
    intercept: float
    coef: dict
    ci90: dict
    n_obs: int
    n_rooms: int

    def config(self, base: ScoringConfig | None = None, version: str = "calibrated") -> ScoringConfig:
        base = base or ScoringConfig()
        ch = np.array([self.coef[f"channel:{c}"] for c in CHANNELS])
        mean = ch.mean() if ch.mean() > 1e-6 else 1.0
        # A channel the data says is harmless keeps a floor: absence of evidence in one
        # intake is not evidence of absence, and a zero weight invites exploitation.
        cw = {c: float(max(v / mean, 0.1)) for c, v in zip(CHANNELS, ch)}
        return ScoringConfig(gamma=base.gamma, channel_rest_factor=base.channel_rest_factor,
                             isolation=base.isolation, channel_weight=cw,
                             change_weight=float(max(self.coef["levels_changed"] / mean, 0.1)),
                             isolation_weight=float(self.coef["isolation"] / mean), version=version)

    def normalised_channels(self) -> dict:
        ch = np.array([self.coef[f"channel:{c}"] for c in CHANNELS])
        return {c: round(float(v / ch.mean()), 2) if ch.mean() > 0 else 0.0 for c, v in zip(CHANNELS, ch)}


def calibrate(X, y, room, responded, boot: int = 200, seed: int = 0) -> Calibration:
    keep = responded.astype(bool)
    X, y, room = X[keep], y[keep].astype(float), room[keep]
    w = _fit(X, y)
    rng = np.random.default_rng(seed)
    rooms = np.unique(room)
    members = {r: np.flatnonzero(room == r) for r in rooms}
    bs = []
    for _ in range(boot):
        pick = rng.choice(rooms, len(rooms))
        ii = np.concatenate([members[r] for r in pick])
        bs.append(_fit(X[ii], y[ii]))
    bs = np.array(bs)
    lo, hi = np.quantile(bs, [0.05, 0.95], axis=0)
    coef = {f: float(v) for f, v in zip(FEATURES, w[1:])}
    ci = {f: (round(float(a), 3), round(float(b), 3)) for f, a, b in zip(FEATURES, lo[1:], hi[1:])}
    return Calibration(float(w[0]), coef, ci, int(keep.sum()), len(rooms))
