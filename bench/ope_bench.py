"""Does logged randomisation let us evaluate a new ruleset without deploying it?

    python -m bench.ope_bench --seeds 3

In the simulated world (trach/sim/world.py) the true value of every policy is known, so we
can check each off-policy estimator against it. Logging policy: rules v1, one of K=5
near-optimal drafts at random. Candidate policies: (a) a *local* change (fairness gamma
0.125 -> 0.25), (b) a *global* change (robust scoring). Both are represented as K drafts.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np

from trach.candidates import pair_candidates, score_all_pairs, shortlist, triple_candidates
from trach.learn.calibrate import calibrate, features
from trach.learn.ope import evaluate, room_shares
from trach.scoring import Scorer, ScoringConfig
from trach.sim.world import World, expected_outcomes, realise, report, true_cohort
from trach.solver import build_candidates, solve
from trach.synth import make_rooms

OUT = Path(__file__).with_name("ope_results.json")
N, K, EPS = 400, 5, 0.02
W = World(alpha=-3.1)


def drafts(rep, rooms, cfg):
    sc = Scorer(rep, cfg)
    pt = score_all_pairs(sc)
    L = shortlist(pt, 32)
    cand = build_candidates(rep, pair_candidates(sc, L), triple_candidates(sc, pt, L, 24))
    rbs = dict(Counter(r.capacity for r in rooms))
    base = solve(rep.n, cand, rbs, time_limit=60)
    sols = [base]
    for _ in range(K - 1):
        sols.append(solve(rep.n, cand, rbs, time_limit=60, max_cost=int(base.cost * (1 + EPS)),
                          forbid=[set(s.chosen.tolist()) for s in sols]))
    return [s.groups for s in sols]


def run(seeds, draws=4):
    targets = {"local change: fairness gamma 0.25": ScoringConfig(gamma=0.25),
               "global change: robust scoring": ScoringConfig(robust_samples=8)}
    rows = {k: [] for k in targets}
    for seed in seeds:
        tr = true_cohort(N, seed)
        rep = report(tr, W, seed)
        rooms = make_rooms(N)
        log_drafts = drafts(rep, rooms, None)
        pi0 = room_shares(log_drafts)
        sc = Scorer(rep)
        tgt = {}
        for name, cfg in targets.items():
            d = drafts(rep, rooms, cfg)
            truth = float(np.mean([expected_outcomes(tr, sc, g, W, draws=8, seed=seed)["student_disruption"]
                                   for g in d]))
            tgt[name] = (room_shares(d), d, truth)
        rng = np.random.default_rng(seed)
        for draw in range(draws):
            logged = log_drafts[rng.integers(K)]
            r = realise(tr, sc, logged, W, seed * 100 + draw)
            X, rows_, room = features(sc, logged)
            cal = calibrate(X, r.y, room, r.responded, boot=1, seed=seed)
            coef = np.array([cal.coef[k] for k in cal.coef])
            q = lambda X_: 1 / (1 + np.exp(-(cal.intercept + X_ @ coef)))  # noqa: E731
            q_logged = dict(zip(rows_.tolist(), q(X)))
            y = dict(zip(r.rows.tolist(), r.y))
            resp = dict(zip(r.rows.tolist(), r.responded))
            for name, (pi1, d1, truth) in tgt.items():
                dm = float(np.mean([q(features(sc, g)[0]).mean() for g in d1]))
                res = evaluate(logged, y, resp, pi0, pi1, q_logged, dm)
                rows[name].append({**res.as_dict(), "truth": truth})
        print("ope", seed, {k: v[-1] for k, v in rows.items()}, flush=True)
    summary = {}
    for name, rs in rows.items():
        truth = np.array([r["truth"] for r in rs])
        s = {"truth_mean": float(truth.mean()), "overlap_mean": float(np.mean([r["overlap"] for r in rs])),
             "ess_mean": float(np.mean([r["ess"] for r in rs])), "n_mean": float(np.mean([r["n"] for r in rs]))}
        for est in ("dm", "ips", "snips", "dr"):
            e = np.array([r[est] for r in rs])
            ok = np.isfinite(e)
            s[f"{est}_bias"] = float((e[ok] - truth[ok]).mean()) if ok.any() else float("nan")
            s[f"{est}_rmse"] = float(np.sqrt(((e[ok] - truth[ok]) ** 2).mean())) if ok.any() else float("nan")
        summary[name] = s
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=3)
    a = ap.parse_args()
    res = {"n_students": N, "K": K, "epsilon": EPS, "summary": run(list(range(1, a.seeds + 1)))}
    OUT.write_text(json.dumps(res, indent=2))
    print("wrote", OUT)


if __name__ == "__main__":
    main()
