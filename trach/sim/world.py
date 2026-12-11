"""A simulated world ("digital twin") for testing the learning loop before real data exists.

The engine only ever sees *reported* answers. The world holds the *true* ones and a
ground-truth outcome model the engine does not know:

  * students idealise (report disruptive behaviour one level lower), make small
    errors, and over-promise flexibility;
  * commitments are kept with probability ``keep``, and far less often when the
    student promised more than they can actually do;
  * each student's probability of reporting recurring disruption at week 6 is a
    logistic function of what they *actually* experience, with channel severities
    that differ from the engine's equal-weight prior;
  * follow-up non-response is outcome-dependent (unhappy students answer less).

Nothing here is evidence about real students. It is a test harness: if a learning
method cannot recover a known truth here, it will not recover an unknown one on campus.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from ..model import CHANNELS, INTENSITY, N_LEVELS, T, UNKNOWN, Cohort
from ..scoring import _SUM, _PER_MONTH, _isolation, _others_max, _others_sum_level, channel_costs
from ..synth import make_cohort


@dataclass
class World:
    alpha: float = -2.6
    theta: dict = field(default_factory=lambda: {
        "sleep": 0.40, "focus": 0.22, "space": 0.12, "privacy": 0.05, "comfort": 0.10})
    theta_change: float = 0.06       # strain per level a student actually has to change
    theta_firm: float = 1.6          # crossing a true firm limit
    theta_isolation: float = 0.20    # per isolation unit (odd-one-out in a triple = 2 units)
    keep: float = 0.75               # commitment kept, within true ability
    keep_overclaim: float = 0.30     # commitment kept when beyond true ability
    idealise: float = 0.20           # P(report disruptive behaviour one level lower)
    noise: float = 0.10              # P(±1 error) on behaviour and preference answers
    overclaim: float = 0.15          # P(claim one more level of flexibility than true)
    unknown: float = 0.03
    respond_ok: float = 0.80         # follow-up response if not disrupted
    respond_bad: float = 0.62        # follow-up response if disrupted

    def theta_vector(self) -> np.ndarray:
        return np.array([self.theta[c] for c in CHANNELS], np.float32)

    def oracle_config(self):
        """The scoring config a perfectly calibrated system would use (same scale as defaults)."""
        from ..scoring import ScoringConfig
        th = self.theta_vector()
        mean = float(th.mean())
        return ScoringConfig(channel_weight={c: float(v / mean) for c, v in zip(CHANNELS, th)},
                             change_weight=self.theta_change / mean,
                             isolation_weight=self.theta_isolation / mean, version="oracle")


def true_cohort(n: int, seed: int) -> Cohort:
    return make_cohort(n, seed=seed, unknown_rate=0.0)


def report(truth: Cohort, w: World, seed: int) -> Cohort:
    """What the survey would capture from these students."""
    rng = np.random.default_rng(seed + 10_000)
    r = truth.subset(np.arange(truth.n))
    hi = (N_LEVELS - 1)[None, :]
    beh = truth.behaviour.astype(np.int16)
    ideal = (rng.random(beh.shape) < w.idealise) & INTENSITY[None, :] & (beh > 0)
    beh = beh - ideal
    err = rng.random(beh.shape) < w.noise
    beh = np.clip(beh + err * rng.choice([-1, 1], beh.shape), 0, hi)
    pref = truth.pref.astype(np.int16)
    perr = (rng.random(pref.shape) < w.noise) & INTENSITY[None, :]
    pref = np.clip(pref + perr * rng.choice([-1, 1], pref.shape), 0, hi)
    acc = np.maximum(truth.acc, pref)
    flex = np.minimum(truth.flex.astype(np.int16), beh)
    over = (rng.random(flex.shape) < w.overclaim) & INTENSITY[None, :] & (flex > 0)
    flex = flex - over
    unk = rng.random(beh.shape) < w.unknown
    r.behaviour = np.where(unk, UNKNOWN, beh).astype(np.int8)
    r.flex = np.where(unk, UNKNOWN, flex).astype(np.int8)
    r.pref = pref.astype(np.int8)
    r.acc = acc.astype(np.int8)
    r.validate()
    return r


@dataclass
class Realised:
    rows: np.ndarray        # student rows
    room: np.ndarray        # room index per student
    p: np.ndarray           # true probability of recurring disruption
    y: np.ndarray           # drawn outcome
    responded: np.ndarray   # follow-up answered
    firm_crossed: np.ndarray


def realise(truth: Cohort, reported_scorer, groups, w: World, seed: int) -> Realised:
    """Move-in: rooms live by the norms agreed from *reported* answers; true behaviour,
    broken commitments and true tolerances decide what each student experiences."""
    rng = np.random.default_rng(seed)
    rows, room, P, Y, R, F = [], [], [], [], [], []
    room_id = 0
    for size in (2, 3):
        gl = [g for g in groups if len(g) == size]
        if not gl:
            continue
        idx = np.array(gl, dtype=np.int64)
        gs = reported_scorer.score(idx)
        m = len(idx)
        tol = np.zeros((m, size, T), np.float32)
        changed = np.zeros((m, size), np.float32)
        firm = np.zeros((m, size), bool)
        for t in range(T):
            n = gs.norms[:, t].astype(np.int16)[:, None]
            bt = truth.behaviour[idx, t].astype(np.int16)
            pt = truth.pref[idx, t].astype(np.int16)
            at = truth.acc[idx, t].astype(np.int16)
            wt = truth.weight[idx, t].astype(np.float32)
            if INTENSITY[t]:
                over_n = bt > n
                promised = gs.change[:, :, t] > 0
                within = truth.flex[idx, t] <= n
                kp = np.where(within, w.keep, w.keep_overclaim)
                kept = promised & (rng.random(bt.shape) < kp)
                # Students who under-reported never promised anything; they just do b*.
                actual = np.where(over_n & kept, n, bt)
                changed += np.maximum(bt - actual, 0)
                if _SUM[t] and size == 3:
                    e = _others_sum_level(actual, _PER_MONTH[t])
                else:
                    e = _others_max(actual)
                tol[:, :, t] = wt * np.maximum(e - pt, 0)
                firm |= e > at
            else:
                dev = np.abs(n - bt)
                tol[:, :, t] = wt * dev
                firm |= dev > at
        cc = channel_costs(tol, 0.5)
        iso = _isolation(truth, idx) if size == 3 else np.zeros((m, size), np.float32)
        logit = (w.alpha + (cc * w.theta_vector()[None, None, :]).sum(2) + w.theta_change * changed
                 + w.theta_firm * firm + w.theta_isolation * iso)
        p = 1 / (1 + np.exp(-logit))
        y = rng.random(p.shape) < p
        resp = rng.random(p.shape) < np.where(y, w.respond_bad, w.respond_ok)
        rows.append(idx.ravel()); P.append(p.ravel()); Y.append(y.ravel()); R.append(resp.ravel())
        F.append(firm.ravel())
        room.append(np.repeat(np.arange(room_id, room_id + m), size))
        room_id += m
    return Realised(np.concatenate(rows), np.concatenate(room), np.concatenate(P), np.concatenate(Y),
                    np.concatenate(R), np.concatenate(F))


def expected_outcomes(truth, reported_scorer, groups, w: World, draws: int = 16, seed: int = 0) -> dict:
    """Average true disruption over commitment-keeping draws (no outcome noise)."""
    stud, roomr, firm = [], [], []
    for d in range(draws):
        r = realise(truth, reported_scorer, groups, w, seed * 1000 + d)
        stud.append(r.p.mean())
        q = np.ones(r.room.max() + 1)
        np.multiply.at(q, r.room, 1 - r.p)
        roomr.append((1 - q).mean())
        firm.append(r.firm_crossed.mean())
    return {"student_disruption": float(np.mean(stud)), "room_disruption": float(np.mean(roomr)),
            "students_past_true_firm_limit": float(np.mean(firm))}


def random_groups(n: int, rooms, seed: int, rows: np.ndarray | None = None):
    """Uninformed placement (status-quo proxy)."""
    rng = np.random.default_rng(seed)
    pool = rng.permutation(np.arange(n) if rows is None else rows)
    out, p = [], 0
    for sz in (3, 2):
        for r in rooms:
            if r.capacity == sz and p + sz <= len(pool):
                out.append(tuple(sorted(pool[p:p + sz].tolist())))
                p += sz
    return out


def week2_profiles(truth: Cohort, reported: Cohort, groups, w: World, seed: int,
                   pulse_rate: float = 0.7) -> tuple[Cohort, np.ndarray]:
    """Week-2 pulse: responders correct their own answers after living them, and report
    what their roommates actually do (roommate-reported behaviour corrects idealisation)."""
    rng = np.random.default_rng(seed + 20_000)
    resp = rng.random(truth.n) < pulse_rate
    upd = reported.subset(np.arange(reported.n))
    self_fix = resp
    seen = np.zeros(truth.n, bool)
    for g in groups:
        for s in g:
            if any(resp[o] for o in g if o != s):
                seen[s] = True
    upd.pref = np.where(self_fix[:, None], truth.pref, upd.pref).astype(np.int8)
    upd.acc = np.where(self_fix[:, None], truth.acc, upd.acc).astype(np.int8)
    upd.weight = np.where(self_fix[:, None], truth.weight, upd.weight).astype(np.int8)
    fix_b = (self_fix | seen)[:, None]
    upd.behaviour = np.where(fix_b, truth.behaviour, upd.behaviour).astype(np.int8)
    upd.flex = np.where(fix_b, np.minimum(truth.flex, truth.behaviour), upd.flex).astype(np.int8)
    upd.acc = np.maximum(upd.acc, upd.pref).astype(np.int8)
    upd.validate()
    return upd, resp


def post_move_in(truth: Cohort, reported: Cohort, groups, w: World, seed: int, cfg=None,
                 pulse_rate: float = 0.7, request_rate: float = 0.6, volunteer_rate: float = 0.08,
                 swaps: bool = True) -> dict:
    """Week 2: pulse -> renegotiate house rules with corrected info -> swap exchange.
    Returns expected week-6 outcomes and what happened."""
    from ..ops import apply_exchanges, swap_exchange
    from ..scoring import Scorer
    upd, resp = week2_profiles(truth, reported, groups, w, seed, pulse_rate)
    sc_upd = Scorer(upd, cfg)
    wk2 = realise(truth, Scorer(reported, cfg), groups, w, seed + 1)
    rng = np.random.default_rng(seed + 30_000)
    disrupted = np.zeros(truth.n, bool)
    disrupted[wk2.rows] = wk2.y
    req = np.flatnonzero(disrupted & resp & (rng.random(truth.n) < request_rate))
    vol = np.flatnonzero(~disrupted & resp & (rng.random(truth.n) < volunteer_rate))
    ex = swap_exchange(sc_upd, groups, req.tolist(), vol.tolist(), max_cycle=3) if swaps and len(req) else []
    new = apply_exchanges(groups, ex)
    out = expected_outcomes(truth, sc_upd, new, w, seed=seed)
    out.update({"requests": int(len(req)), "exchanges": len(ex),
                "students_moved": int(sum(len(e.movers) for e in ex)),
                "requesters_helped": int(sum(1 for e in ex for s in e.movers if s in set(req.tolist())))})
    return out
