"""Do severities - or robust scoring - matter more in scarce pools? (docs §9.6, point 3)

    python -m bench.scarcity_bench

Compares rules v1 (equal severities) with oracle severities in the simulated world, for a
rich pool (600 students) and scarce pools (120 students; and 120 with twice the firm-limit
rate). Truth is the simulated world's outcome model.
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import numpy as np

from trach.pipeline import run_job
from trach.scoring import Scorer, ScoringConfig
from trach.sim.world import World, expected_outcomes, report
from trach.synth import make_cohort, make_rooms

OUT = Path(__file__).with_name("scarcity_results.json")
W = World(alpha=-3.1)


def main(seeds=(1, 2, 3, 4)):
    res = {}
    for label, n, firm in (("rich pool: 600 students", 600, 0.55), ("scarce pool: 120 students", 120, 0.55),
                           ("scarce pool: 120 students, firm limits x2", 120, 1.0)):
        rows = []
        for seed in seeds:
            tr = make_cohort(n, seed=seed, unknown_rate=0.0, firm_rate=firm)
            rep = report(tr, W, seed)
            rooms = make_rooms(n)
            g1 = run_job(rep, rooms, time_limit=60).solve.groups
            g2 = run_job(rep, rooms, W.oracle_config(), time_limit=60).solve.groups
            g3 = run_job(rep, rooms, ScoringConfig(robust_samples=8), time_limit=60).solve.groups
            ev = lambda g: expected_outcomes(tr, Scorer(rep), g, W, seed=seed)  # noqa: E731
            o = [ev(g) for g in (g1, g2, g3)]
            rows.append([x["student_disruption"] for x in o] + [x["students_past_true_firm_limit"] for x in o])
        r = np.array(rows)
        res[label] = {"rules_v1": float(r[:, 0].mean()), "oracle_severities": float(r[:, 1].mean()),
                      "robust_scoring": float(r[:, 2].mean()),
                      "severity_gain_pts": float(100 * (r[:, 0] - r[:, 1]).mean()),
                      "severity_gain_sd_pts": float(100 * (r[:, 0] - r[:, 1]).std(ddof=1)),
                      "robust_gain_pts": float(100 * (r[:, 0] - r[:, 2]).mean()),
                      "robust_gain_sd_pts": float(100 * (r[:, 0] - r[:, 2]).std(ddof=1)),
                      "past_firm_limit": {"rules_v1": float(r[:, 3].mean()), "oracle_severities": float(r[:, 4].mean()),
                                          "robust_scoring": float(r[:, 5].mean())}}
        print("scarcity", label, res[label], flush=True)
    OUT.write_text(json.dumps(res, indent=2))
    print("wrote", OUT)


if __name__ == "__main__":
    main()
