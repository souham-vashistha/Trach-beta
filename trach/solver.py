"""Inventory-aware room assignment with OR-Tools CP-SAT.

Set packing over candidate groups, solved lexicographically:

  stage 1  maximise students placed in complete rooms
  stage 2  (optional, fairness="minimax") minimise the worst individual burden
  stage 3  minimise sum of phi(burden) + risk/review penalties, minus a tiny
           shared-interest tiebreak

Each stage fixes the previous optimum. Locked (warden-confirmed) groups are
forced in. The best bound reported by CP-SAT gives a certified optimality gap
*relative to the candidate set*; ``bench/`` measures the gap to the full space.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from ortools.sat.python import cp_model

from .scoring import GroupScores


@dataclass
class SolveResult:
    groups: list[tuple[int, ...]]        # chosen groups (student rows)
    chosen: np.ndarray                   # indices into the candidate arrays
    placed: int
    cost: int
    bound: float
    status: str
    stage_times: dict = field(default_factory=dict)
    max_burden: float = 0.0


def _popcount(x: np.ndarray) -> np.ndarray:
    x = x.astype(np.uint32)
    c = np.zeros_like(x)
    while x.any():
        c += x & 1
        x >>= 1
    return c


def build_candidates(c, *gs_list: GroupScores | None):
    """Flatten pair/triple candidate sets into solver arrays."""
    members, cost, maxb, size, review, interest = [], [], [], [], [], []
    for gs in gs_list:
        if gs is None or len(gs.idx) == 0:
            continue
        g = gs.idx.shape[1]
        members.extend(map(tuple, gs.idx.tolist()))
        cost.append(gs.cost)
        maxb.append(gs.burden.max(1))
        size.append(np.full(len(gs.idx), g))
        review.append(gs.review)
        bits = c.interests[gs.idx]
        shared = np.bitwise_and.reduce(bits, axis=1) if g == 2 else (
            _popcount(bits[:, 0] & bits[:, 1]) + _popcount(bits[:, 0] & bits[:, 2]) + _popcount(bits[:, 1] & bits[:, 2]))
        if g == 2:
            shared = _popcount(shared)
        interest.append(shared)
    out = dict(cost=np.concatenate(cost), maxb=np.concatenate(maxb), size=np.concatenate(size),
               review=np.concatenate(review), interest=np.concatenate(interest))
    # A group may arrive twice (e.g. a locked room that is also a shortlist candidate).
    seen, keep = set(), []
    for g, mem in enumerate(members):
        key = tuple(sorted(mem))
        if key not in seen:
            seen.add(key)
            keep.append(g)
    keep = np.array(keep, dtype=np.int64)
    out = {k: v[keep] for k, v in out.items()}
    out["members"] = [tuple(sorted(members[g])) for g in keep]
    return out


def solve(n: int, cand: dict, rooms_by_size: dict[int, int], locked: list[tuple[int, ...]] = (),
          fairness: str = "convex", time_limit: float = 30.0, workers: int = 4,
          forbid: list[set[int]] = (), max_cost: int | None = None, seed: int = 0,
          hint: np.ndarray | None = None, backend: str = "highs") -> SolveResult:
    if backend == "highs":
        return _solve_highs(n, cand, rooms_by_size, locked, fairness, time_limit, forbid, max_cost)
    return _solve_cpsat(n, cand, rooms_by_size, locked, fairness, time_limit, workers, forbid,
                        max_cost, seed, hint)


def _greedy(cand, n, rooms_by_size, lb):
    """Cheapest-per-bed greedy packing: a feasible warm start for the MIP."""
    members, size = cand["members"], cand["size"]
    order = np.lexsort((cand["cost"] / size, -size))  # fill big rooms first, cheapest first
    used = np.zeros(n, bool)
    left = dict(rooms_by_size)
    x = np.zeros(len(members))
    for g in np.flatnonzero(lb):
        x[g] = 1; used[list(members[g])] = True; left[size[g]] -= 1
    for g in order:
        if x[g] or left.get(size[g], 0) <= 0:
            continue
        mem = list(members[g])
        if used[mem].any():
            continue
        x[g] = 1; used[mem] = True; left[size[g]] -= 1
    return x


def _solve_highs(n, cand, rooms_by_size, locked, fairness, time_limit, forbid, max_cost,
                 rel_gap: float = 1e-3, single_stage: bool = True) -> SolveResult:
    """LP-based branch-and-bound (HiGHS), warm-started from a greedy packing and then
    from each previous stage. Set packing has a tight LP relaxation, so the dual bound
    certifies how far the answer can be from optimal (for this candidate set)."""
    import time
    import highspy
    from scipy.sparse import csc_matrix

    members, size = cand["members"], cand["size"]
    cost = cand["cost"].astype(float)
    m = len(members)
    rows, cols = [], []
    for g, mem in enumerate(members):
        rows.extend(mem); cols.extend([g] * len(mem))
    sizes = sorted(rooms_by_size)
    for k, sz in enumerate(sizes):
        g_sz = np.flatnonzero(size == sz)
        rows.extend([n + k] * len(g_sz)); cols.extend(g_sz.tolist())
    n_rows = n + len(sizes)
    A = csc_matrix((np.ones(len(rows)), (rows, cols)), shape=(n_rows, m))
    lb = np.zeros(m)
    lock_set = {tuple(sorted(l)) for l in locked}
    for g, mem in enumerate(members):
        if tuple(sorted(mem)) in lock_set:
            lb[g] = 1

    h = highspy.Highs()
    h.setOptionValue("output_flag", False)
    h.setOptionValue("time_limit", float(time_limit))
    h.setOptionValue("mip_rel_gap", float(rel_gap))
    lp = highspy.HighsLp()
    lp.num_col_, lp.num_row_ = m, n_rows
    lp.col_cost_ = (-size).astype(float)
    lp.col_lower_, lp.col_upper_ = lb, np.ones(m)
    lp.row_lower_ = np.full(n_rows, -highspy.kHighsInf)
    lp.row_upper_ = np.r_[np.ones(n), [rooms_by_size[sz] for sz in sizes]].astype(float)
    lp.a_matrix_.format_ = highspy.MatrixFormat.kColwise
    lp.a_matrix_.start_, lp.a_matrix_.index_, lp.a_matrix_.value_ = A.indptr, A.indices, A.data
    lp.a_matrix_.num_col_, lp.a_matrix_.num_row_ = m, n_rows
    lp.integrality_ = [highspy.HighsVarType.kInteger] * m
    h.passModel(lp)
    all_idx = np.arange(m, dtype=np.int32)
    for prev in forbid:
        idx = np.array(sorted(prev), dtype=np.int32)
        h.addRow(-highspy.kHighsInf, max(0, len(prev) - max(1, len(prev) // 20)), len(idx), idx, np.ones(len(idx)))
    if max_cost is not None:
        h.addRow(-highspy.kHighsInf, max_cost, m, all_idx, cost)
    times = {}

    def run(warm):
        sol = highspy.HighsSolution()
        sol.col_value = list(map(float, warm))
        h.setSolution(sol)
        t0 = time.perf_counter()
        h.run()
        dt = time.perf_counter() - t0
        x = np.array(h.getSolution().col_value)
        st = h.getModelStatus()
        if st == highspy.HighsModelStatus.kInfeasible:
            raise RuntimeError("HiGHS: infeasible - check locked rooms against inventory and each other")
        if x.size != m or not h.getInfo().primal_solution_status:
            raise RuntimeError(f"HiGHS: {h.modelStatusToString(h.getModelStatus())}")
        return np.round(x), dt

    warm = _greedy(cand, n, rooms_by_size, lb)
    # Trivial upper bound on coverage: every student, or every bed. If greedy reaches it,
    # coverage is proven optimal and the stage-1 MIP is skipped.
    upper = min(n, sum(sz * cap for sz, cap in rooms_by_size.items()))
    plain = not forbid and max_cost is None and fairness != "minimax"
    obj = cost * 64 - np.minimum(cand["interest"], 63)
    if plain and single_stage:
        # One solve instead of two: friction minus a per-bed reward larger than any room's
        # cost per bed. If the answer fills every bed it can (the trivial upper bound), it is
        # exactly the lexicographic optimum (coverage is maximal, and among full-coverage
        # solutions the objective differs by friction only). Otherwise fall back to stages.
        P = float(np.ceil((obj / size).max())) + 64.0
        h.changeColsCost(m, all_idx, obj - P * size)
        h.setOptionValue("mip_rel_gap", 0.0)
        h.setOptionValue("mip_abs_gap", float(rel_gap * max(1.0, obj @ warm)))
        x0, t0 = run(warm)
        h.setOptionValue("mip_rel_gap", float(rel_gap))
        h.setOptionValue("mip_abs_gap", 1e-6)
        if int(size @ x0) >= upper:
            info = h.getInfo()
            chosen = np.flatnonzero(x0 > 0.5)
            times["single_stage"] = t0
            bound = (info.mip_dual_bound + P * upper) / 64.0
            return SolveResult([members[g] for g in chosen], chosen, int(size @ x0),
                               int(cand["cost"][chosen].sum()), bound,
                               h.modelStatusToString(h.getModelStatus()), times,
                               float(cand["maxb"][chosen].max()) if chosen.size else 0.0)
        h.changeColsCost(m, all_idx, (-size).astype(float))
        times["single_stage_fallback"] = t0
        warm = x0
    if int(size @ warm) >= upper and plain:
        x1, times["coverage"] = warm, 0.0
    else:
        x1, times["coverage"] = run(warm)
    placed = int(size @ x1)
    h.addRow(placed, highspy.kHighsInf, m, all_idx, size.astype(float))

    if fairness == "minimax":
        t0 = time.perf_counter()
        levels = np.unique(cand["maxb"][x1 > 0.5])
        levels = np.unique(cand["maxb"][cand["maxb"] <= levels.max()])
        best_x = x1
        lo, hi = 0, len(levels) - 1
        h.changeColsCost(m, all_idx, np.zeros(m))
        while lo < hi:
            mid = (lo + hi) // 2
            ub = np.maximum(np.where(cand["maxb"] <= levels[mid], 1.0, 0.0), lb)
            h.changeColsBounds(m, all_idx, lb, ub)
            h.run()
            ok = h.getModelStatus() == highspy.HighsModelStatus.kOptimal
            if ok:
                hi = mid; best_x = np.round(np.array(h.getSolution().col_value))
            else:
                lo = mid + 1
        ub = np.maximum(np.where(cand["maxb"] <= levels[lo], 1.0, 0.0), lb)
        h.changeColsBounds(m, all_idx, lb, ub)
        x1 = best_x
        times["minimax"] = time.perf_counter() - t0

    h.changeColsCost(m, all_idx, obj)
    x3, times["friction"] = run(x1)
    info = h.getInfo()
    chosen = np.flatnonzero(x3 > 0.5)
    total = int(cand["cost"][chosen].sum())
    status = h.modelStatusToString(h.getModelStatus())
    return SolveResult([members[g] for g in chosen], chosen, placed, total,
                       info.mip_dual_bound / 64.0, status, times,
                       float(cand["maxb"][chosen].max()) if chosen.size else 0.0)


def _solve_cpsat(n, cand, rooms_by_size, locked, fairness, time_limit, workers, forbid,
                 max_cost, seed, hint) -> SolveResult:
    import time
    members, cost, size = cand["members"], cand["cost"], cand["size"]
    m = len(members)
    model = cp_model.CpModel()
    x = [model.NewBoolVar(f"x{g}") for g in range(m)]
    by_student: list[list[int]] = [[] for _ in range(n)]
    for g, mem in enumerate(members):
        for s in mem:
            by_student[s].append(g)
    for s in range(n):
        if len(by_student[s]) > 1:
            model.AddAtMostOne(x[g] for g in by_student[s])
    for sz, cap in rooms_by_size.items():
        model.Add(cp_model.LinearExpr.Sum([x[g] for g in range(m) if size[g] == sz]) <= cap)
    lock_set = {tuple(sorted(l)) for l in locked}
    for g, mem in enumerate(members):
        if tuple(sorted(mem)) in lock_set:
            model.Add(x[g] == 1)
    for prev in forbid:  # exploration: differ from earlier solutions
        model.Add(cp_model.LinearExpr.Sum([x[g] for g in prev]) <= max(0, len(prev) - max(1, len(prev) // 20)))
    if hint is not None:
        for g in range(m):
            model.AddHint(x[g], int(hint[g]))

    def run(objective, sense):
        (model.Maximize if sense == "max" else model.Minimize)(objective)
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = time_limit
        solver.parameters.num_workers = workers
        solver.parameters.random_seed = seed
        t0 = time.perf_counter()
        st = solver.Solve(model)
        dt = time.perf_counter() - t0
        if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            raise RuntimeError(f"solver status {solver.StatusName(st)}")
        vals = np.array([solver.BooleanValue(v) for v in x])
        model.ClearHints()
        for g in range(m):
            model.AddHint(x[g], int(vals[g]))
        return solver, vals, dt, solver.StatusName(st)

    times = {}
    placed_expr = cp_model.LinearExpr.WeightedSum(x, [int(v) for v in size])
    s1, v1, times["coverage"], _ = run(placed_expr, "max")
    placed = int(round(s1.ObjectiveValue()))
    model.Add(placed_expr >= placed)

    if fairness == "minimax":
        maxb2 = np.rint(cand["maxb"] * 2).astype(int)
        M = model.NewIntVar(0, int(maxb2.max()) if m else 0, "maxburden")
        for g in range(m):
            model.Add(M >= int(maxb2[g])).OnlyEnforceIf(x[g])
        s2, v2, times["minimax"], _ = run(M, "min")
        model.Add(M <= int(round(s2.ObjectiveValue())))

    if max_cost is not None:
        model.Add(cp_model.LinearExpr.WeightedSum(x, [int(v) for v in cost]) <= max_cost)
    obj = cp_model.LinearExpr.WeightedSum(x, [int(cost[g] * 64 - min(cand["interest"][g], 63)) for g in range(m)])
    s3, v3, times["friction"], status = run(obj, "min")
    chosen = np.flatnonzero(v3)
    total = int(cost[chosen].sum())
    return SolveResult([members[g] for g in chosen], chosen, placed, total,
                       s3.BestObjectiveBound() / 64.0, status, times,
                       float(cand["maxb"][chosen].max()) if chosen.size else 0.0)


def attach_rooms(groups: list[tuple[int, ...]], rooms, mode: str = "automatic",
                 previous: dict | None = None):
    """Automatic: deterministic room numbers. Manual: groups by size only.

    previous: the last {room_id: group}. Groups that survive a rerun keep their room, so a
    rerun that keeps 95% of groups doesn't send 95% of students to a different door."""
    by_size: dict[int, list] = {}
    for g in sorted(tuple(sorted(x)) for x in groups):
        by_size.setdefault(len(g), []).append(g)
    if mode == "manual":
        return {sz: gs for sz, gs in by_size.items()}
    eligible = {r.room_id: r for r in rooms if r.eligible}
    out = {}
    if previous:
        keep = {tuple(sorted(g)): rid for rid, g in previous.items()
                if rid in eligible and eligible[rid].capacity == len(g)}
        for sz in by_size:
            rest = []
            for g in by_size[sz]:
                if g in keep and keep[g] not in out:
                    out[keep[g]] = g
                else:
                    rest.append(g)
            by_size[sz] = rest
    free = {sz: sorted([r for r in eligible.values() if r.capacity == sz and r.room_id not in out],
                       key=lambda r: r.room_id) for sz in by_size}
    for sz, gs in by_size.items():
        if len(gs) > len(free[sz]):
            raise ValueError(f"not enough rooms of size {sz}")
        for g, r in zip(gs, free[sz]):
            out[r.room_id] = g
    return out
