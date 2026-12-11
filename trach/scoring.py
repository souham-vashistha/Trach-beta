"""Room-level scoring: the core of the engine.

A room is scored as a *negotiation*, not as a sum of pairwise differences:
for every topic we search the room norms (e.g. "lights out by 00:30") and pick
the one that is cheapest for the whole room, where

    person cost = change cost  (levels they commit to drop to meet the norm)
                + tolerance cost (importance tier x levels above their preference
                                  that they experience from the others)

and a norm is infeasible if anyone would have to go beyond a confirmed change
or would experience something past their firm limit. Because the same norm
has to hold for everyone, a triple can be infeasible even when each of its
three pairs is fine on its own - that is checked here, by construction.

Per-person tolerance costs are then de-duplicated inside *disruption
channels* (sleep, focus, space, privacy, comfort): one late night that is
both noisy and bright is one lost night, not two. Channel cost =
max + 0.5 x (rest).

Finally, per-person burdens are combined with a convex penalty
    phi(x) = x + gamma * x^2
so that among equal totals the solver prefers spreading burden evenly, while
a small inequality never justifies a large rise in total friction
(gamma = 0 is utilitarian; large gamma approaches min-max).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .model import CHANNELS, INTENSITY, N_LEVELS, T, TOPICS, UNKNOWN, Cohort

INF = np.inf
PHI_SCALE = 8             # integerisation for CP-SAT
REVIEW_PENALTY = 400      # group only feasible if unknown answers turn out benign
RISK_PER_UNKNOWN = 4      # each unknown member-topic in a group
ISOLATION_PENALTY = 2.0   # burden added to the odd-one-out in a triple
_CHANNEL_IDX = np.array([CHANNELS.index(t.channel) for t in TOPICS])
_SUM = [t.aggregate == "sum" for t in TOPICS]
_PER_MONTH = [np.array(t.per_month, float) if t.per_month else None for t in TOPICS]


@dataclass
class ScoringConfig:
    gamma: float = 0.125
    channel_rest_factor: float = 0.5
    isolation: bool = True
    # Learnable severities (stage-1 calibration, trach.learn). Defaults = expert prior:
    # every channel equal, one level of committed change = one compromise unit.
    channel_weight: dict | None = None   # e.g. {"sleep": 1.6, "privacy": 0.4}
    change_weight: float = 1.0
    isolation_weight: float = 1.0
    version: str = "rules-v1"
    # Robust scoring (plan for misreporting): score each room under `robust_samples`
    # plausible "what they really meant" versions of the answers, drawn from a reporting-
    # error prior, and blend the expected cost in. Rooms that only work if everyone
    # answered exactly right get expensive. 0 = off.
    robust_samples: int = 0
    robust_weight: float = 0.5
    prior_idealise: float = 0.20      # P(true behaviour is one level more disruptive than reported)
    prior_noise: float = 0.10         # P(±1 error) on behaviour / preference
    prior_overclaim: float = 0.15     # P(true flexibility is one level less than claimed)
    prior_keep: float = 0.75          # P(a commitment is actually kept)
    fragile_penalty: float = 15.0     # burden units charged when a sampled version is infeasible
    robust_seed: int = 0

    def channel_vector(self) -> np.ndarray:
        cw = self.channel_weight or {}
        return np.array([float(cw.get(ch, 1.0)) for ch in CHANNELS], np.float32)


@dataclass
class GroupScores:
    idx: np.ndarray        # (m,g) student rows
    feasible: np.ndarray   # (m,) bool - usable at all (incl. review)
    review: np.ndarray     # (m,) bool - only feasible if unknown answers are benign
    cost: np.ndarray       # (m,) int  - objective contribution (phi-sum + penalties)
    burden: np.ndarray     # (m,g) float - per-person burden in compromise units
    norms: np.ndarray      # (m,T) int8 - agreed room norm per topic (-1 if infeasible)
    change: np.ndarray     # (m,g,T) int8 - levels each person commits to drop
    tol: np.ndarray        # (m,g,T) float - tolerance cost each person carries
    unknowns: np.ndarray   # (m,) int - unknown member-topics in group


class Imputer:
    """Conservative / optimistic stand-ins for unknown behaviour."""

    def __init__(self, c: Cohort):
        cons = np.zeros(T, np.int8)
        opt = np.zeros(T, np.int8)
        for t in range(T):
            known = c.behaviour[:, t][c.behaviour[:, t] != UNKNOWN]
            if known.size:
                cons[t] = int(np.quantile(known, 0.8, method="higher"))
                opt[t] = int(np.quantile(known, 0.2, method="lower"))
        self.cons, self.opt = cons, opt

    def fill(self, arr: np.ndarray, which: str) -> np.ndarray:
        rep = self.cons if which == "cons" else self.opt
        return np.where(arr == UNKNOWN, rep[None, :], arr).astype(np.int16)


def _others_max(a: np.ndarray) -> np.ndarray:
    g = a.shape[1]
    if g == 2:
        return a[:, ::-1]
    if g == 3:
        return np.stack([np.maximum(a[:, 1], a[:, 2]),
                         np.maximum(a[:, 0], a[:, 2]),
                         np.maximum(a[:, 0], a[:, 1])], axis=1)
    raise ValueError("rooms of 2 or 3 only")


def _others_sum_level(levels: np.ndarray, per_month: np.ndarray) -> np.ndarray:
    """Experienced level for additive topics: sum the others' frequencies, map back."""
    f = per_month[levels]
    g = levels.shape[1]
    tot = f.sum(1, keepdims=True) - f if g > 1 else f
    return np.minimum(np.searchsorted(per_month, tot, side="left"), len(per_month) - 1).astype(np.int16)


def _negotiate(c: Cohort, idx: np.ndarray, beh: np.ndarray, flex: np.ndarray, unk: np.ndarray,
               pref: np.ndarray | None = None):
    """Pick the cheapest feasible norm per topic for each group."""
    pref_all = c.pref if pref is None else pref
    m, g = idx.shape
    feasible = np.ones(m, bool)
    norms = np.full((m, T), -1, np.int8)
    change = np.zeros((m, g, T), np.int8)
    tol = np.zeros((m, g, T), np.float32)
    for t in range(T):
        p = pref_all[idx, t].astype(np.int16)
        a = c.acc[idx, t].astype(np.int16)
        w = c.weight[idx, t].astype(np.float32)
        b = beh[idx, t]
        best = np.full(m, INF)
        bchg = np.zeros((m, g), np.int16)
        btol = np.zeros((m, g), np.float32)
        bn = np.full(m, -1, np.int8)
        if INTENSITY[t]:
            f = flex[idx, t]
            for n in range(N_LEVELS[t]):
                need = b > n
                ok = ~need | (f <= n)
                adopted = np.minimum(b, n)
                e = (_others_sum_level(adopted, _PER_MONTH[t]) if _SUM[t] and g == 3
                     else _others_max(adopted))
                tc = np.where(e <= p, 0.0, w * (e - p))
                ok &= e <= a
                chg = np.where(need, b - n, 0)
                tot = np.where(ok.all(1), (chg + tc).sum(1), INF)
                better = tot < best
                if better.any():
                    best[better] = tot[better]
                    bchg[better] = chg[better]
                    btol[better] = tc[better]
                    bn[better] = n
        else:  # shared setting: everyone lives with the same n
            wild = unk[idx, t]
            for n in range(N_LEVELS[t]):
                dev = np.abs(n - b)
                tc = np.where(wild, 0.0, w * dev)
                ok = wild | (dev <= a)
                tot = np.where(ok.all(1), tc.sum(1), INF)
                better = tot < best
                if better.any():
                    best[better] = tot[better]
                    btol[better] = tc[better]
                    bn[better] = n
        feasible &= np.isfinite(best)
        norms[:, t] = bn
        change[:, :, t] = bchg
        tol[:, :, t] = btol
    return feasible, norms, change, tol


def channel_costs(tol: np.ndarray, rest: float) -> np.ndarray:
    """(m,g,T) per-topic tolerance costs -> (m,g,C) de-duplicated per-channel costs."""
    out = np.zeros(tol.shape[:2] + (len(CHANNELS),), np.float32)
    for ch in range(len(CHANNELS)):
        sel = tol[:, :, _CHANNEL_IDX == ch]
        mx = sel.max(2)
        out[:, :, ch] = mx + rest * (sel.sum(2) - mx)
    return out


def _burden(tol: np.ndarray, change: np.ndarray, rest: float, cw: np.ndarray | None = None,
            change_weight: float = 1.0) -> np.ndarray:
    cc = channel_costs(tol, rest)
    if cw is not None:
        cc = cc * cw[None, None, :]
    return change_weight * change.sum(2).astype(np.float32) + cc.sum(2)


def _isolation(c: Cohort, idx: np.ndarray) -> np.ndarray:
    """Two-against-one risk in triples: two similar members and a distant third."""
    s = c.sociability[idx].astype(np.int16)
    d01, d02, d12 = np.abs(s[:, 0] - s[:, 1]), np.abs(s[:, 0] - s[:, 2]), np.abs(s[:, 1] - s[:, 2])
    pen = np.zeros(s.shape, np.float32)
    pen[:, 2] = ((d01 <= 1) & (d02 >= 3) & (d12 >= 3)) * ISOLATION_PENALTY
    pen[:, 1] = ((d02 <= 1) & (d01 >= 3) & (d12 >= 3)) * ISOLATION_PENALTY
    pen[:, 0] = ((d12 <= 1) & (d01 >= 3) & (d02 >= 3)) * ISOLATION_PENALTY
    return pen


def phi(burden: np.ndarray, gamma: float) -> np.ndarray:
    return PHI_SCALE * (burden + gamma * burden ** 2)


class Scorer:
    def __init__(self, c: Cohort, cfg: ScoringConfig | None = None):
        self.c = c
        self.cfg = cfg or ScoringConfig()
        imp = Imputer(c)
        self.unk = c.behaviour == UNKNOWN
        self.beh_cons = imp.fill(c.behaviour, "cons")
        self.beh_opt = imp.fill(c.behaviour, "opt")
        # Unknown behaviour carries no confirmed flexibility.
        self.flex_cons = np.where(self.unk, self.beh_cons, c.flex).astype(np.int16)
        self.flex_opt = np.where(self.unk, self.beh_opt, c.flex).astype(np.int16)
        self.samples = self._draw_samples() if self.cfg.robust_samples else []

    def _draw_samples(self):
        """Plausible true answers given the reported ones, under the reporting-error prior."""
        cfg, c = self.cfg, self.c
        rng = np.random.default_rng(cfg.robust_seed)
        hi = (N_LEVELS - 1)[None, :].astype(np.int16)
        out = []
        for _ in range(cfg.robust_samples):
            shape = self.beh_cons.shape
            up = (rng.random(shape) < cfg.prior_idealise) & INTENSITY[None, :]
            err = (rng.random(shape) < cfg.prior_noise) * rng.choice(np.array([-1, 1], np.int16), shape)
            beh = np.clip(self.beh_cons + up + err, 0, hi).astype(np.int16)
            perr = ((rng.random(shape) < cfg.prior_noise) & INTENSITY[None, :]) * rng.choice(
                np.array([-1, 1], np.int16), shape)
            pref = np.clip(c.pref.astype(np.int16) + perr, 0, c.acc.astype(np.int16))
            flex = self.flex_cons + ((rng.random(shape) < cfg.prior_overclaim) & INTENSITY[None, :])
            broken = rng.random(shape) >= cfg.prior_keep
            flex = np.where(broken, beh, np.minimum(flex, beh)).astype(np.int16)
            out.append((beh, flex, pref))
        return out

    def score(self, idx: np.ndarray) -> GroupScores:
        idx = np.asarray(idx, dtype=np.int64)
        c, cfg = self.c, self.cfg
        f_c, n_c, ch_c, tl_c = _negotiate(c, idx, self.beh_cons, self.flex_cons, self.unk)
        unknowns = self.unk[idx].sum((1, 2))
        has_unk = unknowns > 0
        review = np.zeros(len(idx), bool)
        norms, change, tol = n_c, ch_c, tl_c
        feasible = f_c.copy()
        retry = ~f_c & has_unk
        if retry.any():
            f_o, n_o, ch_o, tl_o = _negotiate(c, idx[retry], self.beh_opt, self.flex_opt, self.unk)
            r = np.flatnonzero(retry)[f_o]
            review[r] = True
            feasible[r] = True
            norms[r], change[r], tol[r] = n_o[f_o], ch_o[f_o], tl_o[f_o]
        burden = _burden(tol, change, cfg.channel_rest_factor, cfg.channel_vector(), cfg.change_weight)
        if cfg.isolation and idx.shape[1] == 3:
            burden += cfg.isolation_weight * _isolation(c, idx)
        base = phi(burden, cfg.gamma).sum(1)
        if self.samples:
            cw = cfg.channel_vector()
            acc = np.zeros(len(idx))
            for beh_s, flex_s, pref_s in self.samples:
                f_s, _, ch_s, tl_s = _negotiate(c, idx, beh_s, flex_s, self.unk, pref_s)
                b_s = _burden(tl_s, ch_s, cfg.channel_rest_factor, cw, cfg.change_weight)
                if cfg.isolation and idx.shape[1] == 3:
                    b_s += cfg.isolation_weight * _isolation(c, idx)
                acc += np.where(f_s, phi(b_s, cfg.gamma).sum(1),
                                phi(np.full(b_s.shape, cfg.fragile_penalty), cfg.gamma).sum(1))
            base = (1 - cfg.robust_weight) * base + cfg.robust_weight * acc / len(self.samples)
        cost = base + RISK_PER_UNKNOWN * unknowns + REVIEW_PENALTY * review
        cost = np.where(feasible, np.rint(cost), np.iinfo(np.int32).max).astype(np.int64)
        burden = np.where(feasible[:, None], burden, np.inf)
        return GroupScores(idx, feasible, review, cost, burden, norms, change, tol, unknowns)

    def score_chunked(self, idx: np.ndarray, chunk: int = 200_000) -> GroupScores:
        parts = [self.score(idx[s:s + chunk]) for s in range(0, len(idx), chunk)]
        if len(parts) == 1:
            return parts[0]
        cat = lambda k: np.concatenate([getattr(p, k) for p in parts])  # noqa: E731
        return GroupScores(*(cat(k) for k in GroupScores.__dataclass_fields__))
