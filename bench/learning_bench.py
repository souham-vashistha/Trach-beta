"""Learning-loop experiments in the simulated world (trach/sim/world.py).

    python -m bench.learning_bench            # ~10-15 min on 4 cores
    python -m bench.learning_bench --seeds 1  # quick

Three questions, each answered with several seeds:

  A. Policy ladder: how much does each product lever buy, from random placement up to
     the honest-answers bound?
  B. Value of information: which kind of misreporting costs the most?  (Tells you where
     to invest in the survey and the agreement.)
  C. Learning data: which data regime lets stage-1 calibration recover the true
     severities - deterministic placement, randomisation among near-optimal drafts, or
     the trial's pool split (half placed at random)?

Everything here is synthetic. It tests whether the *method* works when the truth is
known; it is not evidence about real students.
"""
from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from dataclasses import replace
from pathlib import Path

import numpy as np
from scipy.stats import spearmanr

from trach.candidates import pair_candidates, score_all_pairs, shortlist, triple_candidates
from trach.learn.calibrate import calibrate, features
from trach.model import CHANNELS
from trach.pipeline import run_job
from trach.scoring import Scorer, ScoringConfig
from trach.sim.world import (World, expected_outcomes, post_move_in, random_groups, realise, report,
                             true_cohort)
from trach.solver import build_candidates, solve
from trach.synth import make_rooms

OUT = Path(__file__).with_name("learning_results.json")
N = 600
BASE = World(alpha=-3.1)
ROBUST = ScoringConfig(robust_samples=8, robust_weight=0.5, fragile_penalty=15.0)


def _fmt(d):
    return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in d.items()}


def place(rep, rooms, cfg=None):
    return run_job(rep, rooms, cfg, time_limit=60).solve.groups


def pool_split(rep, rooms_n, seed, cfg=None):
    """Trial design: random half placed by the engine, other half at random."""
    rng = np.random.default_rng(seed + 50_000)
    perm = rng.permutation(rep.n)
    a, b = np.sort(perm[: rep.n // 2]), np.sort(perm[rep.n // 2:])
    sub = rep.subset(a)
    ga = run_job(sub, make_rooms(len(a)), cfg, time_limit=60).solve.groups
    ga = [tuple(sorted(int(a[s]) for s in g)) for g in ga]
    gb = random_groups(rep.n, make_rooms(len(b)), seed, rows=b)
    return ga, gb


def near_optimal_random(rep, rooms, seed, k=5, eps=0.02):
    sc = Scorer(rep)
    pt = score_all_pairs(sc)
    L = shortlist(pt, 32)
    cand = build_candidates(rep, pair_candidates(sc, L), triple_candidates(sc, pt, L, 24))
    rbs = dict(Counter(r.capacity for r in rooms))
    base = solve(rep.n, cand, rbs, time_limit=60)
    sols = [base]
    for _ in range(k - 1):
        sols.append(solve(rep.n, cand, rbs, time_limit=60, max_cost=int(base.cost * (1 + eps)),
                          forbid=[set(s.chosen.tolist()) for s in sols]))
    return sols[np.random.default_rng(seed).integers(k)].groups


def train(truth, rep, groups, w, seed, boot=100):
    sc = Scorer(rep)
    r = realise(truth, sc, groups, w, seed)
    X, rows, room = features(sc, groups)
    assert (rows == r.rows).all()
    return X, r.y, room, r.responded


def recovery(cal, w):
    th = w.theta_vector()
    true = th / th.mean()
    est = np.array([cal.normalised_channels()[c] for c in CHANNELS])
    return {"l1_error": float(np.abs(est - true).mean()), "spearman": float(spearmanr(est, true).statistic)}


# ---------------------------------------------------------------------------- A. ladder

def ladder(seeds):
    rows = []
    for seed in seeds:
        w = BASE
        tr, rooms = true_cohort(N, seed), make_rooms(N)
        rep = report(tr, w, seed)
        # Learn from the *previous* intake run as a pool-split trial (seed + 100).
        tr0 = true_cohort(N, seed + 100)
        rep0 = report(tr0, w, seed + 100)
        ga, gb = pool_split(rep0, N, seed + 100)
        X, y, room, resp = train(tr0, rep0, ga + gb, w, seed + 100)
        cal = calibrate(X, y, room, resp, boot=50, seed=seed)
        r = {"seed": seed}
        ev = lambda sc, g: expected_outcomes(tr, sc, g, w, seed=seed)  # noqa: E731
        r["random placement"] = ev(Scorer(rep), random_groups(N, rooms, seed))
        g = place(rep, rooms)
        r["rules v1 (equal severities)"] = ev(Scorer(rep), g)
        r["rules + oracle severities"] = ev(Scorer(rep), place(rep, rooms, w.oracle_config()))
        r["rules + calibrated severities (1 prior intake)"] = ev(Scorer(rep), place(rep, rooms, cal.config()))
        rob_cfg = replace(ROBUST)
        gr = place(rep, rooms, rob_cfg)
        r["robust scoring"] = ev(Scorer(rep, rob_cfg), gr)
        r["robust + week-2 re-agreement"] = post_move_in(tr, rep, gr, w, seed, rob_cfg, swaps=False)
        r["robust + re-agreement + swap exchange"] = post_move_in(tr, rep, gr, w, seed, rob_cfg)
        r["bound: honest answers, oracle severities"] = ev(Scorer(tr), place(tr, rooms, w.oracle_config()))
        r["calibrated_channels"] = cal.normalised_channels()
        rows.append(r)
        print("ladder", seed, {k: (_fmt(v) if isinstance(v, dict) else v) for k, v in r.items()}, flush=True)
    return rows


# ---------------------------------------------------------------------------- B. value of information

def value_of_information(seeds):
    variants = {
        "baseline world": {},
        "no idealisation": {"idealise": 0.0},
        "no random answer error": {"noise": 0.0},
        "no over-claimed flexibility": {"overclaim": 0.0},
        "commitments always kept": {"keep": 1.0, "keep_overclaim": 1.0},
        "no unknown answers": {"unknown": 0.0},
        "lever: better instrument (idealise & error halved)": {"idealise": 0.10, "noise": 0.05},
        "lever: agreement raises keeping to 90%": {"keep": 0.90, "keep_overclaim": 0.45},
        "all reporting errors removed": {"idealise": 0.0, "noise": 0.0, "overclaim": 0.0, "unknown": 0.0,
                                         "keep": 1.0, "keep_overclaim": 1.0},
    }
    out = {k: [] for k in variants}
    for seed in seeds:
        tr, rooms = true_cohort(N, seed), make_rooms(N)
        for name, kw in variants.items():
            w = replace(BASE, **kw)
            rep = report(tr, w, seed)
            g = place(rep, rooms)
            out[name].append(expected_outcomes(tr, Scorer(rep), g, w, seed=seed))
        print("voi", seed, {k: round(v[-1]["student_disruption"], 4) for k, v in out.items()}, flush=True)
    return {k: {m: float(np.mean([d[m] for d in v])) for m in v[0]} for k, v in out.items()}


# ---------------------------------------------------------------------------- C. learning data

def learning_data(seeds):
    res = {k: [] for k in ("deterministic optimum", "random among near-optimal drafts (K=5, eps=2%)",
                           "pool split: half engine, half random (the trial)",
                           "pool split, two intakes pooled")}
    for seed in seeds:
        w = BASE
        tr, rooms = true_cohort(N, seed), make_rooms(N)
        rep = report(tr, w, seed)
        evt, evr = true_cohort(N, seed + 200), None
        evr = report(evt, w, seed + 200)
        ev_rooms = make_rooms(N)

        def score(X, y, room, resp, label):
            cal = calibrate(X, y, room, resp, boot=50, seed=seed)
            g = place(evr, ev_rooms, cal.config())
            o = expected_outcomes(evt, Scorer(evr), g, w, seed=seed)
            res[label].append({**recovery(cal, w), "next_intake_disruption": o["student_disruption"],
                               "n_obs": cal.n_obs})

        score(*train(tr, rep, place(rep, rooms), w, seed), "deterministic optimum")
        score(*train(tr, rep, near_optimal_random(rep, rooms, seed), w, seed),
              "random among near-optimal drafts (K=5, eps=2%)")
        ga, gb = pool_split(rep, N, seed)
        d1 = train(tr, rep, ga + gb, w, seed)
        score(*d1, "pool split: half engine, half random (the trial)")
        tr2 = true_cohort(N, seed + 300)
        rep2 = report(tr2, w, seed + 300)
        ga2, gb2 = pool_split(rep2, N, seed + 300)
        d2 = train(tr2, rep2, ga2 + gb2, w, seed + 300)
        off = d1[2].max() + 1
        score(np.vstack([d1[0], d2[0]]), np.r_[d1[1], d2[1]], np.r_[d1[2], d2[2] + off], np.r_[d1[3], d2[3]],
              "pool split, two intakes pooled")
        print("learning", seed, {k: _fmt(v[-1]) for k, v in res.items()}, flush=True)
    return {k: {m: float(np.mean([d[m] for d in v])) for m in v[0]} for k, v in res.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=3)
    a = ap.parse_args()
    seeds = list(range(1, a.seeds + 1))
    t0 = time.perf_counter()
    res = {"world": {k: v for k, v in BASE.__dict__.items()}, "n_students": N, "seeds": seeds}
    res["ladder"] = ladder(seeds)
    res["value_of_information"] = value_of_information(seeds)
    res["learning_data"] = learning_data(seeds)
    res["wall_seconds"] = round(time.perf_counter() - t0, 1)
    OUT.write_text(json.dumps(res, indent=2, default=float))
    print("wrote", OUT)


if __name__ == "__main__":
    main()
