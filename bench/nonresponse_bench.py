"""Does week-2-pulse weighting remove outcome-dependent non-response bias?

    python -m bench.nonresponse_bench

Simulated world: week-2 and week-6 outcomes are separate draws from each student's true
disruption probability; the pulse is answered by 70% (independently of outcome); week-6
response is 80% if fine, 62% if disrupted. Compares the naive responder mean, the
pulse-weighted estimate and worst-case bounds against the true week-6 rate, and checks
whether the *difference* between two arms (Trach vs. random) is biased.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from trach.learn.nonresponse import bounds, ipw_weights, weighted_rate
from trach.pipeline import run_job
from trach.scoring import Scorer
from trach.sim.world import World, random_groups, realise, report, true_cohort
from trach.synth import make_rooms

OUT = Path(__file__).with_name("nonresponse_results.json")
W = World(alpha=-3.1)
N = 600


def arm(tr, rep, groups, seed):
    sc = Scorer(rep)
    r2 = realise(tr, sc, groups, W, seed)            # week 2 (same rooms, fresh draws)
    r6 = realise(tr, sc, groups, W, seed + 1)        # week 6
    assert (r2.rows == r6.rows).all()
    pulse = np.random.default_rng(seed + 5).random(len(r2.rows)) < 0.7
    status = np.where(pulse, r2.y.astype(int), -1)
    w = ipw_weights(status, r6.responded)
    lo, hi = bounds(r6.y, r6.responded)
    return {"truth": float(r6.p.mean()), "realised": float(r6.y.mean()),
            "naive": float(r6.y[r6.responded].mean()), "pulse_weighted": weighted_rate(r6.y, w),
            "bound_lo": lo, "bound_hi": hi, "response_rate": float(r6.responded.mean())}


def main(seeds=range(1, 9)):
    rows = []
    for seed in seeds:
        tr = true_cohort(N, seed)
        rep = report(tr, W, seed)
        rooms = make_rooms(N)
        a = arm(tr, rep, run_job(rep, rooms, time_limit=60).solve.groups, seed * 10)
        b = arm(tr, rep, random_groups(N, rooms, seed), seed * 10 + 3)
        rows.append({"trach": a, "random": b})
        print("nonresponse", seed, {k: round(a[k], 3) for k in a}, flush=True)
    out = {}
    for est in ("naive", "pulse_weighted"):
        lvl = [r[a][est] - r[a]["realised"] for r in rows for a in ("trach", "random")]
        diff = [(r["random"][est] - r["trach"][est]) - (r["random"]["realised"] - r["trach"]["realised"])
                for r in rows]
        out[est] = {"level_bias_pts": 100 * float(np.mean(lvl)), "level_rmse_pts": 100 * float(np.sqrt(np.mean(np.square(lvl)))),
                    "effect_bias_pts": 100 * float(np.mean(diff)), "effect_rmse_pts": 100 * float(np.sqrt(np.mean(np.square(diff))))}
    out["true_effect_pts"] = 100 * float(np.mean([r["random"]["realised"] - r["trach"]["realised"] for r in rows]))
    out["bounds_width_pts"] = 100 * float(np.mean([r[a]["bound_hi"] - r[a]["bound_lo"] for r in rows for a in ("trach", "random")]))
    print(json.dumps(out, indent=1))
    OUT.write_text(json.dumps({"summary": out, "runs": rows}, indent=2))


if __name__ == "__main__":
    main()
