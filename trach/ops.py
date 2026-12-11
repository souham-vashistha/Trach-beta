"""Warden operations: live edit validation, and the post-move-in swap exchange.

Both work on a *draft* (list of room groups) and a Scorer. Neither mutates anything;
they return proposals that a warden approves.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations, permutations

import numpy as np

from .model import TOPICS
from .scoring import Scorer


# --------------------------------------------------------------------------- edit validation

@dataclass
class EditCheck:
    allowed: bool
    reasons: list[str]
    burden_delta: dict            # student row -> change in burden (+ = worse)
    new_groups: list[tuple[int, ...]] = field(default_factory=list)


def _room_of(groups):
    return {s: r for r, g in enumerate(groups) for s in g}


def _blockers(scorer: Scorer, group: tuple[int, ...]) -> list[str]:
    """Explain why a room is infeasible: which topic, whose firm limit (see explain.py)."""
    from .explain import explain_infeasible
    return explain_infeasible(scorer, group)


def _only_topic(c, t):
    from .model import N_LEVELS
    d = c.subset(np.arange(c.n))
    for k in range(len(TOPICS)):
        if k != t:
            d.behaviour[:, k] = 0
            d.flex[:, k] = 0
            d.pref[:, k] = 0
            d.acc[:, k] = N_LEVELS[k] - 1
    return d


def _only_topic_arrays(scorer, t):
    beh = scorer.beh_cons.copy()
    flex = scorer.flex_cons.copy()
    mask = np.ones(beh.shape[1], bool)
    mask[t] = False
    beh[:, mask] = 0
    flex[:, mask] = 0
    unk = scorer.unk.copy()
    unk[:, mask] = False
    return beh, flex, unk


def validate_edit(scorer: Scorer, groups, edit: tuple, capacities=None, locked=(),
                  room_names=None) -> EditCheck:
    """edit = ("swap", a, b) | ("move", a, room_index) — a, b are student rows.

    capacities: optional per-room bed counts (a move into a full room is refused);
    locked: room indices a warden has confirmed (edits touching them are refused);
    room_names: optional labels for messages (default "room <index>").
    """
    groups = [tuple(g) for g in groups]
    where = _room_of(groups)
    name = (lambda r: room_names[r]) if room_names else (lambda r: f"room {r}")  # noqa: E731
    if edit[0] == "move" and edit[1] not in where:      # placing an unplaced student
        where = dict(where)
    new = list(groups)
    if edit[0] == "swap":
        _, a, b = edit
        ra, rb = where[a], where[b]
        if ra == rb:
            return EditCheck(False, ["both students are already in the same room"], {})
        new[ra] = tuple(sorted(b if s == a else s for s in groups[ra]))
        new[rb] = tuple(sorted(a if s == b else s for s in groups[rb]))
        touched = [ra, rb]
    elif edit[0] == "move":
        _, a, r = edit
        if capacities is not None and len(groups[r]) >= capacities[r]:
            return EditCheck(False, [f"{name(r)} is full ({capacities[r]} beds)"], {})
        ra = where.get(a)
        if ra is not None:
            new[ra] = tuple(s for s in groups[ra] if s != a)
        new[r] = tuple(sorted(groups[r] + (a,)))
        touched = [x for x in (ra, r) if x is not None]
    else:
        raise ValueError(edit)
    hit = [r for r in touched if r in set(locked)]
    if hit:
        return EditCheck(False, [f"{name(r)} is locked; unlock it first" for r in hit], {})
    reasons, delta, ok = [], {}, True
    before = {}
    for r in touched:
        g_old = groups[r]
        if len(g_old) in (2, 3):
            before.update(zip(g_old, map(float, scorer.score(np.array([g_old])).burden[0])))
    for r in touched:
        g_old, g_new = groups[r], new[r]
        if len(g_new) not in (2, 3):
            ok = False
            reasons.append(f"{name(r)} would have {len(g_new)} students; rooms must be complete (2 or 3)")
            continue
        s_new = scorer.score(np.array([g_new]))
        if not s_new.feasible[0]:
            ok = False
            reasons += _blockers(scorer, g_new)
            continue
        if s_new.review[0]:
            reasons.append(f"{name(r)}: only works if unknown answers are benign — needs follow-up")
        for s, b in zip(g_new, s_new.burden[0]):
            delta[s] = round(float(b - before.get(s, 0.0)), 1)
    if ok and not reasons:
        worse = {s: d for s, d in delta.items() if d > 0}
        reasons.append("OK" + (f"; adds burden for {', '.join(scorer.c.ids[s] for s in worse)}" if worse else ""))
    return EditCheck(ok, reasons, delta, new if ok else [])


# --------------------------------------------------------------------------- swap exchange

@dataclass
class Exchange:
    movers: tuple[int, ...]               # students who move, in cycle order
    rooms: tuple[int, ...]                # their current rooms
    new_rooms: list[tuple[int, ...]]      # replacement groups for `rooms`
    gain: dict                            # student -> burden reduction (+ = better)


def swap_exchange(scorer: Scorer, groups, requesters, volunteers=(), max_cycle: int = 3,
                  stayer_slack: float = 0.0, min_gain: float = 0.5, time_limit: float = 30.0,
                  locked_rooms=()):
    """Find disjoint swap cycles (length 2..max_cycle) among students willing to move.

    Rules: every requester who moves must gain >= min_gain burden; volunteers who move
    must not lose; students who stay put (the roommates) may not lose more than
    `stayer_slack`; every resulting room must be feasible (no firm limit crossed). Each
    room takes part in at most one exchange (gains were computed with its other members
    fixed). Selection maximises requesters helped, then total gain (MIP).
    """
    from scipy.optimize import Bounds, LinearConstraint, milp

    groups = [tuple(g) for g in groups]
    where = _room_of(groups)
    req = set(requesters)
    pool = sorted(set(requesters) | set(volunteers))
    locked_rooms = set(locked_rooms)
    pool = [s for s in pool if s in where and where[s] not in locked_rooms]
    base_b = {}
    for size in (2, 3):
        gl = [(r, g) for r, g in enumerate(groups) if len(g) == size]
        if gl:
            sc = scorer.score(np.array([g for _, g in gl]))
            for (r, g), bs in zip(gl, sc.burden):
                for s, b in zip(g, bs):
                    base_b[s] = float(b)

    # Build all candidate cycles: student k takes the bed of cycle[k+1].
    cands = []
    for L in range(2, max_cycle + 1):
        for combo in combinations(pool, L):
            rooms = [where[s] for s in combo]
            if len(set(rooms)) < L or not any(s in req for s in combo):
                continue
            orders = [combo] if L == 2 else [(combo[0],) + p for p in permutations(combo[1:])]
            for cyc in orders:
                cands.append(cyc)
    if not cands:
        return []

    # Score all affected rooms, batched by size.
    new_groups_all = []
    for cyc in cands:
        L = len(cyc)
        ng = []
        for k, s in enumerate(cyc):
            target = cyc[(k + 1) % L]          # s moves into target's bed
            r = where[target]
            ng.append((r, tuple(sorted(s if x == target else x for x in groups[r]))))
        new_groups_all.append(ng)
    flat = [g for ng in new_groups_all for _, g in ng]
    res = {}
    for size in (2, 3):
        gl = sorted({g for g in flat if len(g) == size})
        if gl:
            sc = scorer.score(np.array(gl))
            for g, f, bs in zip(gl, sc.feasible, sc.burden):
                res[g] = (bool(f), dict(zip(g, map(float, bs))))

    valid = []
    for cyc, ng in zip(cands, new_groups_all):
        ok, gain = True, {}
        for r, g in ng:
            f, bmap = res[g]
            if not f:
                ok = False
                break
            for s, b in bmap.items():
                d = base_b[s] - b
                if s in cyc:
                    need = min_gain if s in req else 0.0
                    if d < need:
                        ok = False
                else:
                    if d < -stayer_slack:
                        ok = False
                gain[s] = gain.get(s, 0.0) + d
            if not ok:
                break
        if ok:
            # rooms[k] is mover k's current room and new_rooms[k] the group that room will
            # hold (ng is keyed by the room each mover moves *into*), so apply_exchanges puts
            # each new group behind the right door.
            by_room = dict(ng)
            rooms_k = tuple(where[s] for s in cyc)
            valid.append(Exchange(cyc, rooms_k, [by_room[r] for r in rooms_k], gain))
    if not valid:
        return []

    # Disjoint selection: each student and each room at most once.
    m = len(valid)
    keys = {}
    rows, cols = [], []
    for j, ex in enumerate(valid):
        for key in [("s", s) for s in ex.movers] + [("r", r) for r in ex.rooms]:
            i = keys.setdefault(key, len(keys))
            rows.append(i); cols.append(j)
    A = np.zeros((len(keys), m))
    A[rows, cols] = 1
    helped = np.array([sum(1 for s in ex.movers if s in req) for ex in valid], float)
    total = np.array([sum(ex.gain.values()) for ex in valid])
    obj = -(helped * 1000 + np.clip(total, -999, 999))
    r = milp(obj, integrality=np.ones(m), bounds=Bounds(0, 1),
             constraints=[LinearConstraint(A, -np.inf, 1)], options={"time_limit": time_limit})
    return [valid[j] for j in np.flatnonzero(r.x > 0.5)]


def apply_exchanges(groups, exchanges):
    out = [tuple(g) for g in groups]
    for ex in exchanges:
        for r, g in zip(ex.rooms, ex.new_rooms):
            out[r] = g
    return out
