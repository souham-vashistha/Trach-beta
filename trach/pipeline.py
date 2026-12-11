"""End-to-end placement job: score -> shortlist -> triples -> solve -> widen -> explain."""
from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass, field

import numpy as np

from .candidates import pair_candidates, score_all_pairs, shortlist, triple_candidates
from .model import Cohort, Room
from .scoring import Scorer, ScoringConfig
from .solver import SolveResult, attach_rooms, build_candidates, solve

WIDEN = ((32, 24), (64, 48), (128, 96))


@dataclass
class JobResult:
    solve: SolveResult
    assignment: dict
    unplaced: dict[int, str]
    timings: dict = field(default_factory=dict)
    candidates: dict = field(default_factory=dict)
    rounds: int = 1
    scorer: Scorer | None = None
    cand: dict | None = None


def run_job(c: Cohort, rooms: list[Room], cfg: ScoringConfig | None = None,
            locked: list[tuple[int, ...]] = (), mode: str = "automatic",
            fairness: str = "convex", time_limit: float = 30.0, widen=WIDEN,
            workers: int = 4, seed: int = 0, previous: list[tuple[int, ...]] | None = None,
            stability: float = 40.0, previous_assignment: dict | None = None) -> JobResult:
    """``previous``: the last draft. Rooms kept from it get a discount of ``stability``
    (objective units; 8 = one compromise unit at low burden), so a rerun after a warden's
    edit changes only what the edit forces, not hundreds of unrelated rooms."""
    t = {}
    t0 = time.perf_counter()
    scorer = Scorer(c, cfg)
    pt = score_all_pairs(scorer)
    t["pair_scoring"] = time.perf_counter() - t0

    eligible = [r for r in rooms if r.eligible]
    rooms_by_size = Counter(r.capacity for r in eligible)
    locked_students = {s for g in locked for s in g}
    k_pair = np.full(c.n, widen[0][0])
    k_trip = np.full(c.n, widen[0][1])
    result = None
    rounds = 0
    for rnd in range(len(widen)):
        rounds += 1
        t1 = time.perf_counter()
        lists = shortlist(pt, k_pair)
        pairs = pair_candidates(scorer, lists) if rooms_by_size.get(2) else None
        trips = triple_candidates(scorer, pt, lists, k_trip) if rooms_by_size.get(3) else None
        # Locked groups must exist as candidates.
        extra = [scorer.score(np.array([g])) for g in list(locked) + list(previous or [])
                 if len(g) in (2, 3)]
        extra = [e for e in extra if e.feasible[0]]
        cand = build_candidates(c, pairs, trips, *extra)
        t[f"candidates_r{rnd}"] = time.perf_counter() - t1
        t2 = time.perf_counter()
        true_cost = cand["cost"].copy()
        if previous:
            prev = {tuple(sorted(g)) for g in previous}
            keep = np.array([m in prev for m in cand["members"]])
            cand["cost"] = np.where(keep, cand["cost"] - stability, cand["cost"])
        result = solve(c.n, cand, dict(rooms_by_size), locked, fairness, time_limit, workers, seed=seed)
        result.cost = int(true_cost[result.chosen].sum())
        cand["cost"] = true_cost
        t[f"solve_r{rnd}"] = time.perf_counter() - t2
        placed = {s for g in result.groups for s in g}
        unplaced = [s for s in range(c.n) if s not in placed]
        beds_left = sum(rooms_by_size.values()) and (
            sum(cap * sz for sz, cap in rooms_by_size.items()) - result.placed)
        widenable = [s for s in unplaced if pt.n_feasible[s] > k_pair[s]]
        if not unplaced or beds_left <= 1 or not widenable or rnd + 1 == len(widen):
            break
        # Widen only for the students left behind and their feasible neighbours.
        nxt = widen[rnd + 1]
        focus = set(widenable)
        for s in widenable:
            focus.update(np.flatnonzero(np.isfinite(pt.cost[s])).tolist())
        focus = np.array(sorted(focus))
        k_pair[focus] = nxt[0]
        k_trip[focus] = nxt[1]
    t["total"] = time.perf_counter() - t0

    placed = {s for g in result.groups for s in g}
    total_beds = sum(cap * sz for sz, cap in rooms_by_size.items())
    reasons = {}
    for s in range(c.n):
        if s in placed:
            continue
        if pt.n_feasible[s] == 0:
            reasons[s] = "firm incompatibility: no feasible roommate in this hostel"
        elif pt.review[s][np.isfinite(pt.cost[s])].all():
            reasons[s] = "missing information: only feasible if unknown answers are benign"
        elif result.placed >= total_beds - 1:
            reasons[s] = "room shortage: no complete room left"
        else:
            reasons[s] = "packing: feasible partners are better used elsewhere / search limit"
    assignment = attach_rooms(result.groups, eligible, mode, previous_assignment)
    return JobResult(result, assignment, reasons, t,
                     {"pairs": 0 if pairs is None else len(pairs.idx),
                      "triples": 0 if trips is None else len(trips.idx)}, rounds, scorer, cand)
