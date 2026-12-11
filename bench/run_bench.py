"""Benchmark + validation suite. Writes bench/results.json; every number in
docs/MATCHING_DESIGN.md §12 comes from this file.

    python -m bench.run_bench            # full suite (~10-15 min on 4 cores)
    python -m bench.run_bench --quick    # smaller cohorts
"""
from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from pathlib import Path

import numpy as np

from trach import audit
from trach.candidates import (exhaustive, pair_candidates, score_all_pairs, shortlist,
                              triple_candidates)
from trach.model import Room
from trach.pipeline import run_job
from trach.scoring import GroupScores, Scorer, ScoringConfig
from trach.solver import build_candidates, solve
from trach.synth import make_cohort, make_rooms

OUT = Path(__file__).with_name("results.json")


def _rbs(rooms):
    return dict(Counter(r.capacity for r in rooms if r.eligible))


def scale(ns, seeds):
    rows = []
    for n in ns:
        for seed in seeds:
            c = make_cohort(n, seed=seed)
            rooms = make_rooms(n)
            r = run_job(c, rooms, time_limit=120)
            s = audit.summary(r.scorer, r.solve.groups, n)
            rows.append({"n": n, "seed": seed, **{k: round(v, 2) for k, v in r.timings.items()},
                         **r.candidates, "solver_status": r.solve.status,
                         "gap_pct": round(100 * (r.solve.cost - r.solve.bound) / max(r.solve.cost, 1), 3),
                         "stage_times": {k: round(v, 2) for k, v in r.solve.stage_times.items()},
                         "beds": sum(x.capacity for x in rooms), **s,
                         "unplaced_reasons": Counter(r.unplaced.values())})
            print("scale", rows[-1], flush=True)
    return rows


def shortlist_loss(n=48, seeds=(1, 2, 3), ks=((4, 3), (8, 6), (16, 12), (32, 24))):
    """Objective of shortlisted search vs. exhaustive search over every pair and triple."""
    rows = []
    for seed in seeds:
        c = make_cohort(n, seed=seed)
        rooms = make_rooms(n)
        sc = Scorer(c)
        full = exhaustive(sc)
        cand = build_candidates(c, *full)
        ex = solve(n, cand, _rbs(rooms), time_limit=300)
        row = {"n": n, "seed": seed, "exhaustive_groups": len(cand["members"]),
               "exhaustive_placed": ex.placed, "exhaustive_cost": ex.cost}
        pt = score_all_pairs(sc)
        for kp, kt in ks:
            L = shortlist(pt, kp)
            cnd = build_candidates(c, pair_candidates(sc, L), triple_candidates(sc, pt, L, kt))
            r = solve(n, cnd, _rbs(rooms), time_limit=120)
            row[f"K{kp}/{kt}"] = {"groups": len(cnd["members"]), "placed": r.placed, "cost": r.cost,
                                  "loss_pct": round(100 * (r.cost - ex.cost) / ex.cost, 2)}
        rows.append(row)
        print("shortlist", row, flush=True)
    return rows


def doubles_exact(n=500, seed=4):
    """Doubles-only hostel: every feasible pair as a candidate vs. K=32 shortlist."""
    c = make_cohort(n, seed=seed)
    sc = Scorer(c)
    pt = score_all_pairs(sc)
    rooms = {2: n // 2}
    iu, ju = np.nonzero(np.triu(np.isfinite(pt.cost), 1))
    allp = sc.score_chunked(np.stack([iu, ju], 1))
    t0 = time.perf_counter()
    ex = solve(n, build_candidates(c, allp), rooms, time_limit=300)
    t_ex = time.perf_counter() - t0
    L = shortlist(pt, 32)
    t0 = time.perf_counter()
    sh = solve(n, build_candidates(c, pair_candidates(sc, L)), rooms, time_limit=120)
    t_sh = time.perf_counter() - t0
    out = {"n": n, "all_feasible_pairs": len(iu), "exact_cost": ex.cost, "exact_placed": ex.placed,
           "exact_status": ex.status, "exact_seconds": round(t_ex, 1), "shortlist_pairs": None,
           "shortlist_cost": sh.cost, "shortlist_placed": sh.placed, "shortlist_seconds": round(t_sh, 1),
           "loss_pct": round(100 * (sh.cost - ex.cost) / ex.cost, 3)}
    print("doubles_exact", out, flush=True)
    return out


def joint_vs_pairwise(n=1000, seed=1, sample=200_000):
    """(a) How often is a triple infeasible although all three pairs are feasible?
    (b) What happens if triples are scored as the sum of their pairs (the naive model)?"""
    c = make_cohort(n, seed=seed)
    rooms = make_rooms(n)
    sc = Scorer(c)
    pt = score_all_pairs(sc)
    rng = np.random.default_rng(0)
    tri = rng.integers(0, n, (sample * 4, 3))
    tri = tri[(tri[:, 0] != tri[:, 1]) & (tri[:, 0] != tri[:, 2]) & (tri[:, 1] != tri[:, 2])]
    pf = (np.isfinite(pt.cost[tri[:, 0], tri[:, 1]]) & np.isfinite(pt.cost[tri[:, 0], tri[:, 2]])
          & np.isfinite(pt.cost[tri[:, 1], tri[:, 2]]))
    tri = tri[pf][:sample]
    joint = sc.score_chunked(tri)
    frac_joint_infeasible = float((~joint.feasible).mean())

    # Naive model: triple cost = sum of its three pair costs; feasible iff pairs feasible.
    L = shortlist(pt, 32)
    pairs = pair_candidates(sc, L)
    trips_true = triple_candidates(sc, pt, L, 24)
    # same triple *generation* but naive costs, and include pairwise-feasible-only triples
    combos = []
    for i, nb in enumerate(L):
        a, b = np.triu_indices(nb.size, 1)
        j, k = nb[a], nb[b]
        ok = np.isfinite(pt.cost[j, k])
        combos.append(np.stack([np.full(ok.sum(), i), j[ok], k[ok]], 1))
    combos = np.unique(np.sort(np.concatenate(combos), 1), axis=0)
    naive_cost = (pt.cost[combos[:, 0], combos[:, 1]] + pt.cost[combos[:, 0], combos[:, 2]]
                  + pt.cost[combos[:, 1], combos[:, 2]])
    order = np.argsort(naive_cost)[: len(trips_true.idx) * 2]
    combos = combos[order]
    fake = GroupScores(combos, np.ones(len(combos), bool), np.zeros(len(combos), bool),
                       naive_cost[order].astype(np.int64), np.zeros((len(combos), 3)),
                       np.zeros((len(combos), 8), np.int8), np.zeros((len(combos), 3, 8), np.int8),
                       np.zeros((len(combos), 3, 8)), np.zeros(len(combos), int))
    naive = solve(n, build_candidates(c, pairs, fake), _rbs(rooms), time_limit=120)
    naive_trip = [g for g in naive.groups if len(g) == 3]
    truth = sc.score(np.array(naive_trip))
    smart = run_job(c, rooms, time_limit=120)
    smart_trip = [g for g in smart.solve.groups if len(g) == 3]
    out = {"sampled_pairwise_feasible_triples": int(len(tri)),
           "jointly_infeasible_pct": round(100 * frac_joint_infeasible, 2),
           "naive_triples_placed": len(naive_trip),
           "naive_triples_actually_infeasible": int((~truth.feasible).sum()),
           "naive_students_in_infeasible_triples": int(3 * (~truth.feasible).sum()),
           "naive_true_mean_burden_feasible_triples": round(float(truth.burden[truth.feasible].mean()), 2),
           "joint_triples_placed": len(smart_trip),
           "joint_true_mean_burden_triples": round(float(sc.score(np.array(smart_trip)).burden.mean()), 2)}
    print("joint_vs_pairwise", out, flush=True)
    return out


def baselines(n=1000, seed=1):
    """Engine vs. random vs. 'feasible random' vs. greedy, all scored by the same rules."""
    c = make_cohort(n, seed=seed)
    rooms = make_rooms(n)
    rbs = _rbs(rooms)
    sc = Scorer(c)
    rng = np.random.default_rng(7)

    def evaluate(groups, name):
        out = {"method": name, "rooms": len(groups)}
        bad = 0; b = []
        for sz in (2, 3):
            gs = [g for g in groups if len(g) == sz]
            if gs:
                r = sc.score(np.array(gs))
                bad += int((~r.feasible).sum())
                b.append(r.burden[r.feasible].ravel())
        b = np.concatenate(b)
        out.update({"rooms_crossing_firm_limit_pct": round(100 * bad / len(groups), 1),
                    "students_placed": sum(len(g) for g in groups),
                    "mean_burden_in_feasible_rooms": round(float(b.mean()), 2),
                    "p90_burden": float(np.quantile(b, .9)), "max_burden": float(b.max()),
                    "zero_burden_pct": round(100 * float((b == 0).mean()), 1)})
        return out

    perm = rng.permutation(n)
    groups, p = [], 0
    for sz in (3, 2):
        for _ in range(rbs.get(sz, 0)):
            if p + sz <= n:
                groups.append(tuple(perm[p:p + sz])); p += sz
    res = [evaluate(groups, "random (status quo proxy)")]

    pt = score_all_pairs(sc)
    L = shortlist(pt, 32)
    pairs = pair_candidates(sc, L)
    trips = triple_candidates(sc, pt, L, 24)
    cand = build_candidates(c, pairs, trips)
    rand_cand = dict(cand); rand_cand["cost"] = rng.integers(0, 1000, len(cand["cost"]))
    rf = solve(n, rand_cand, rbs, time_limit=120)
    res.append(evaluate(rf.groups, "random among firm-limit-feasible rooms"))
    from trach.solver import _greedy
    x = _greedy(cand, n, rbs, np.zeros(len(cand["members"])))
    res.append(evaluate([cand["members"][g] for g in np.flatnonzero(x)], "greedy cheapest-first"))
    opt = solve(n, cand, rbs, time_limit=120)
    res.append(evaluate(opt.groups, "Trach engine (optimised)"))
    for r in res:
        print("baseline", r, flush=True)
    return res


def fairness(n=1000, seed=1):
    c = make_cohort(n, seed=seed)
    rooms = make_rooms(n)
    rows = []
    for label, gamma, mode in (("utilitarian (gamma=0)", 0.0, "convex"),
                               ("convex (gamma=0.125, default)", 0.125, "convex"),
                               ("strongly convex (gamma=0.5)", 0.5, "convex"),
                               ("minimax first, then total", 0.125, "minimax")):
        r = run_job(c, rooms, ScoringConfig(gamma=gamma), fairness=mode, time_limit=120)
        ref = Scorer(c, ScoringConfig(gamma=0.125))
        s = audit.summary(ref, r.solve.groups, n)
        rows.append({"policy": label, **{k: (round(v, 3) if isinstance(v, float) else v) for k, v in s.items()},
                     "solve_seconds": round(sum(r.solve.stage_times.values()), 1)})
        print("fairness", rows[-1], flush=True)
    return rows


def robustness_and_stability(n=1000, seed=1):
    """Place on *reported* answers, judge the chosen rooms on the *true* ones.

    (An earlier version perturbed answers after placement, symmetrically, leaving limits and
    flexibility untouched. That understated the risk ~10-20x, because the optimiser packs
    students right up to their *reported* limits.)"""
    from dataclasses import replace
    from trach.sim.world import World, report, true_cohort
    truth = true_cohort(n, seed)
    rooms = make_rooms(n)
    zero = World(idealise=0.0, noise=0.0, overclaim=0.0, unknown=0.0)
    settings = {
        "exact answers": zero,
        "10% of answers off by one level (random)": replace(zero, noise=0.10),
        "20% report one level tidier/quieter (idealisation)": replace(zero, idealise=0.20),
        "realistic mix (idealise 20%, slips 10%, overclaim 15%, unknown 3%)": World(),
    }
    rows = []
    for label, w in settings.items():
        rep = report(truth, w, seed)
        for policy, cfg in (("rules v1", None), ("robust scoring", ScoringConfig(robust_samples=8))):
            groups = run_job(rep, rooms, cfg, time_limit=120).solve.groups
            sc = Scorer(truth)
            bad, burden = 0, []
            for sz in (2, 3):
                gl = [g for g in groups if len(g) == sz]
                if gl:
                    r = sc.score(np.array(gl))
                    bad += int((~r.feasible).sum())
                    burden.append(r.burden[r.feasible].ravel())
            rows.append({"answers": label, "policy": policy,
                         "rooms_crossing_true_firm_limit_pct": round(100 * bad / len(groups), 1),
                         "true_mean_burden_feasible": round(float(np.concatenate(burden).mean()), 2)})
            print("robustness", rows[-1], flush=True)
    c = make_cohort(n, seed=seed)
    r = run_job(c, rooms, time_limit=120)
    ex = audit.exchange_blocking(r.scorer, r.solve.groups, sample=40_000)
    print("exchange", ex, flush=True)
    return {"misreporting": rows, "exchange_stability": ex}


def exploration(n=1000, seed=1, k=5, eps=0.02):
    """Diverse near-optimal assignments for logged randomisation (§9.3)."""
    c = make_cohort(n, seed=seed)
    rooms = make_rooms(n)
    sc = Scorer(c)
    pt = score_all_pairs(sc)
    L = shortlist(pt, 32)
    cand = build_candidates(c, pair_candidates(sc, L), triple_candidates(sc, pt, L, 24))
    rbs = _rbs(rooms)
    base = solve(n, cand, rbs, time_limit=120)
    sols = [base]
    for _ in range(k - 1):
        sols.append(solve(n, cand, rbs, time_limit=120, max_cost=int(base.cost * (1 + eps)),
                          forbid=[set(s.chosen.tolist()) for s in sols]))
    sets = [set(map(tuple, map(sorted, s.groups))) for s in sols]
    overlap = [len(sets[0] & s) / len(sets[0]) for s in sets[1:]]
    pair_freq = Counter(g for s in sets for g in s)
    out = {"k": k, "epsilon": eps, "costs": [s.cost for s in sols],
           "room_overlap_with_optimum": [round(o, 3) for o in overlap],
           "rooms_in_every_solution_pct": round(100 * sum(v == k for v in pair_freq.values()) / len(sets[0]), 1),
           "placed": [s.placed for s in sols]}
    print("exploration", out, flush=True)
    return out


def solver_comparison(ns=(200, 1000), seed=1, limit=30.0):
    """Same candidate set, same objective: HiGHS (LP-based MIP) vs CP-SAT, equal time limit."""
    rows = []
    for n in ns:
        c = make_cohort(n, seed=seed)
        rooms = make_rooms(n)
        sc = Scorer(c)
        pt = score_all_pairs(sc)
        L = shortlist(pt, 32)
        cand = build_candidates(c, pair_candidates(sc, L), triple_candidates(sc, pt, L, 24))
        row = {"n": n, "candidates": len(cand["members"])}
        for backend in ("highs", "cpsat"):
            t0 = time.perf_counter()
            r = solve(n, cand, _rbs(rooms), time_limit=limit, backend=backend)
            row[backend] = {"seconds": round(time.perf_counter() - t0, 1), "placed": r.placed,
                            "objective": r.cost, "status": r.status}
        best = min(row["highs"]["objective"], row["cpsat"]["objective"])
        for b in ("highs", "cpsat"):
            row[b]["vs_best_pct"] = round(100 * (row[b]["objective"] - best) / best, 1)
        rows.append(row)
        print("solver_comparison", row, flush=True)
    return rows


def power(p0=0.30, p1=0.22, alpha=0.05, beta=0.2, icc=0.02, cluster=60):
    from scipy.stats import norm
    za, zb = norm.ppf(1 - alpha / 2), norm.ppf(1 - beta)
    pb = (p0 + p1) / 2
    nr = ((za * np.sqrt(2 * pb * (1 - pb)) + zb * np.sqrt(p0 * (1 - p0) + p1 * (1 - p1))) ** 2) / (p0 - p1) ** 2
    deff = 1 + (cluster - 1) * icc
    return {"baseline_rate": p0, "target_rate": p1, "rooms_per_arm_individual": int(np.ceil(nr)),
            "design_effect_if_randomising_hostel_wings": round(deff, 2),
            "rooms_per_arm_clustered": int(np.ceil(nr * deff)), "assumed_icc": icc, "rooms_per_wing": cluster}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--only", nargs="*", help="run only these sections and merge into results.json")
    a = ap.parse_args()
    if a.only:
        res = json.loads(OUT.read_text()) if OUT.exists() else {"machine": {"cpus": __import__("os").cpu_count()}}
        fns = {"scale": lambda: scale([1000, 2000], [1, 2]), "solver_comparison": solver_comparison,
               "shortlist_loss": shortlist_loss, "doubles_exact": doubles_exact,
               "joint_vs_pairwise": joint_vs_pairwise, "baselines": baselines, "fairness": fairness,
               "robustness": robustness_and_stability, "exploration": exploration, "power": power}
        for k in a.only:
            res[k] = fns[k]()
        OUT.write_text(json.dumps(res, indent=2, default=lambda o: o if not isinstance(o, np.generic) else o.item()))
        print("merged", a.only)
        return
    res = {"machine": {"cpus": __import__("os").cpu_count()}}
    t0 = time.perf_counter()
    if a.quick:
        res["scale"] = scale([300], [1])
        res["shortlist_loss"] = shortlist_loss(n=30, seeds=(1,))
    else:
        res["scale"] = scale([1000, 2000], [1, 2])
        res["solver_comparison"] = solver_comparison()
        res["shortlist_loss"] = shortlist_loss()
        res["doubles_exact"] = doubles_exact()
        res["joint_vs_pairwise"] = joint_vs_pairwise()
        res["baselines"] = baselines()
        res["fairness"] = fairness()
        res["robustness"] = robustness_and_stability()
        res["exploration"] = exploration()
    res["power"] = power()
    res["wall_seconds"] = round(time.perf_counter() - t0, 1)
    out = OUT.with_name("results_quick.json") if a.quick else OUT   # never overwrite published numbers
    out.write_text(json.dumps(res, indent=2, default=lambda o: o if not isinstance(o, np.generic) else o.item()))
    print("wrote", out)


if __name__ == "__main__":
    main()
