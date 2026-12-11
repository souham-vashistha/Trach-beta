"""Fictional-student generator.

Profiles are drawn from a small latent model (chronotype, sociability, tidiness,
diet) so answers are correlated the way real ones are; independent uniform
answers make matching look far easier than it is. Every student gets a budget of
at most ``max_firm`` firm limits - the same rule the survey enforces (§4.3).
"""
from __future__ import annotations

import numpy as np

from .model import N_LEVELS, T, TOPIC_INDEX, UNKNOWN, Cohort, firm_mask

TI = TOPIC_INDEX


def _clip(x, hi):
    return np.clip(np.rint(x), 0, hi).astype(np.int8)


def make_cohort(n: int, seed: int = 0, unknown_rate: float = 0.03, max_firm: int = 3,
                firm_rate: float = 0.55, flex_rate: float = 0.45) -> Cohort:
    rng = np.random.default_rng(seed)
    chrono = rng.normal(0, 1, n)          # + = night owl
    social = rng.normal(0, 1, n)
    tidy = rng.normal(0, 1, n)
    veg = rng.random(n) < 0.35           # keeps a vegetarian room (behaviour + tolerance)

    beh = np.zeros((n, T), np.int8)
    beh[:, TI["late_activity"]] = _clip(1.6 + 1.0 * chrono + rng.normal(0, .6, n), 4)
    beh[:, TI["early_alarm"]] = _clip(1.6 - 0.9 * chrono + rng.normal(0, .7, n), 4)
    beh[:, TI["in_room_audio"]] = _clip(1.5 + 0.6 * social + 0.3 * chrono + rng.normal(0, .8, n), 4)
    beh[:, TI["guests"]] = _clip(1.6 + 0.9 * social + rng.normal(0, .6, n), 4)
    beh[:, TI["clutter"]] = _clip(1.6 - 1.0 * tidy + rng.normal(0, .6, n), 4)
    beh[:, TI["food"]] = np.where(veg, _clip(1 + rng.normal(0, .7, n), 2), _clip(2 + rng.normal(0, .9, n), 3))
    beh[:, TI["borrowing"]] = _clip(1.4 + 0.5 * social - 0.3 * tidy + rng.normal(0, .7, n), 3)
    beh[:, TI["fan_ac"]] = _clip(2.2 + rng.normal(0, 1.1, n), 4)

    # Tolerance: people prefer roughly what they do themselves, plus slack.
    pref = np.zeros_like(beh)
    acc = np.zeros_like(beh)
    for t in range(T):
        L = N_LEVELS[t] - 1
        if t == TI["fan_ac"]:
            pref[:, t] = 0
            acc[:, t] = 4          # no limit unless spent from the firm-limit budget below
            continue
        if t == TI["early_alarm"]:   # early risers tolerate early alarms; owls hate them
            base = beh[:, t] + rng.normal(0.3, .6, n)
        elif t == TI["late_activity"]:
            base = beh[:, t] + rng.normal(0.2, .6, n)
        else:
            base = beh[:, t] + rng.normal(0.4, .7, n)
        pref[:, t] = _clip(base, L)
        acc[:, t] = L  # no firm limit by default
    pref[veg, TI["food"]] = np.minimum(pref[veg, TI["food"]], 2)

    # Firm limits: a capped budget, spent on the topics where the student's
    # preference is furthest below the maximum (that is where limits bite).
    for i in range(n):
        k = rng.binomial(max_firm, firm_rate)
        cands = [t for t in range(T) if t != TI["fan_ac"] and pref[i, t] < N_LEVELS[t] - 1]
        cands.append(TI["fan_ac"])   # a strict fan/AC answer costs a firm limit too
        if veg[i] and TI["food"] in cands and rng.random() < 0.8:
            acc[i, TI["food"]] = 2           # "no non-veg in my room" - a common real limit
            k -= 1
            cands.remove(TI["food"])
        if k <= 0 or not cands:
            continue
        gap = np.array([N_LEVELS[t] - 1 - pref[i, t] if t != TI["fan_ac"] else 1.5 for t in cands], float)
        pick = rng.choice(cands, size=min(k, len(cands)), replace=False, p=gap / gap.sum())
        for t in pick:
            if t == TI["fan_ac"]:
                acc[i, t] = rng.choice([1, 2], p=[.45, .55])
            else:
                acc[i, t] = min(N_LEVELS[t] - 1, pref[i, t] + rng.choice([0, 1], p=[.4, .6]))

    # Confirmed flexibility: how far down the student commits they can move.
    flex = beh.copy()
    can = rng.random((n, T)) < flex_rate
    shift = rng.choice([1, 2], (n, T), p=[.7, .3])
    flex = np.where(can, np.maximum(0, beh - shift), beh).astype(np.int8)
    flex[:, TI["fan_ac"]] = beh[:, TI["fan_ac"]]

    # Importance tiers - firm topics are almost always top tier.
    weight = rng.choice(np.array([1, 2, 4], np.int8), (n, T), p=[.45, .35, .2])
    weight = np.where(firm_mask(beh, acc), 4, weight).astype(np.int8)

    unk = rng.random((n, T)) < unknown_rate
    beh = np.where(unk, UNKNOWN, beh).astype(np.int8)
    flex = np.where(unk, UNKNOWN, flex).astype(np.int8)

    soc = _clip(2 + 1.1 * social, 4)
    interests = rng.integers(0, 1 << 10, n, dtype=np.uint16) & rng.integers(0, 1 << 10, n, dtype=np.uint16)
    style = rng.choice(np.array([0, 1, 2], np.int8), n, p=[.4, .35, .25])
    ids = np.array([f"S{seed:02d}-{i:05d}" for i in range(n)])
    c = Cohort(ids, beh, flex, pref, acc, weight, soc, interests, style, {"seed": seed})
    c.validate()
    return c


def make_rooms(n_students: int, triple_share: float = 0.25, slack: float = 0.0):
    """Room inventory sized to the cohort; ``triple_share`` = share of beds in triples."""
    from .model import Room
    beds = int(round(n_students * (1 + slack)))
    triples = int(round(beds * triple_share / 3))
    doubles = (beds - 3 * triples) // 2
    rooms = [Room(f"T-{i + 1:03d}", 3) for i in range(triples)]
    rooms += [Room(f"D-{i + 1:03d}", 2) for i in range(doubles)]
    return rooms
