"""Robust scoring with a reporting-error prior learned from week-2 roommate reports.

    python -m bench.reporting_prior_bench

World: idealisation differs by topic (tidiness and noise most, fan/AC least; mean ~0.2).
Intake A is placed, week-2 roommate reports estimate per-topic idealisation; intake B is
then placed with (a) rules v1, (b) robust scoring with the generic 0.2 prior, (c) robust
scoring with the learned per-topic prior, (d) robust scoring with the true per-topic rates.
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import numpy as np

from trach.learn.reporting import estimate_idealisation, roommate_observations
from trach.model import TOPICS
from trach.pipeline import run_job
from trach.scoring import Scorer, ScoringConfig
from trach.sim.world import World, expected_outcomes, report, true_cohort
from trach.synth import make_rooms

OUT = Path(__file__).with_name("reporting_prior_results.json")
N = 600
Q = np.array([0.25, 0.05, 0.30, 0.25, 0.45, 0.10, 0.20, 0.0])   # TOPICS order
W = World(alpha=-3.1, idealise=Q)


def main(seeds=(1, 2, 3)):
    rows, est = [], []
    for seed in seeds:
        # Intake A: learn.
        trA = true_cohort(N, seed + 100)
        repA = report(trA, W, seed + 100)
        gA = run_job(repA, make_rooms(N), ScoringConfig(robust_samples=8), time_limit=60).solve.groups
        pulse = np.random.default_rng(seed).random(N) < 0.7
        obs = roommate_observations(trA.behaviour, gA, pulse, seed)
        q_hat = estimate_idealisation(repA.behaviour, obs)
        est.append(q_hat)
        # Intake B: deploy.
        tr = true_cohort(N, seed)
        rep = report(tr, W, seed)
        rooms = make_rooms(N)
        cfgs = {"rules v1": None,
                "robust, generic prior (0.2 everywhere)": ScoringConfig(robust_samples=8),
                "robust, prior learned from roommate reports": ScoringConfig(robust_samples=8, prior_idealise=q_hat),
                "robust, true per-topic rates": ScoringConfig(robust_samples=8, prior_idealise=Q)}
        r = {}
        for name, cfg in cfgs.items():
            g = run_job(rep, rooms, cfg, time_limit=60).solve.groups
            r[name] = expected_outcomes(tr, Scorer(rep), g, W, seed=seed)
        rows.append(r)
        print("prior", seed, np.round(q_hat, 2).tolist(), {k: round(v["students_past_true_firm_limit"], 4) for k, v in r.items()}, flush=True)
    names = list(rows[0])
    summary = {k: {m: float(np.mean([r[k][m] for r in rows])) for m in rows[0][k]} for k in names}
    q_mean = np.mean(est, 0)
    res = {"true_rates": dict(zip([t.key for t in TOPICS], Q.tolist())),
           "estimated_rates": dict(zip([t.key for t in TOPICS], np.round(q_mean, 3).tolist())),
           "estimate_mae": float(np.abs(q_mean - Q).mean()), "policies": summary}
    OUT.write_text(json.dumps(res, indent=2))
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
