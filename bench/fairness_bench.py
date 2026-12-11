"""Segregation audit benchmark (docs §13.3).

    python -m bench.fairness_bench            # ~10 min
    python -m bench.fairness_bench --seeds 1

For fictional students with a diet-correlated group label: how much more same-group rooming
does lifestyle matching produce than random placement, which topic carries it, and what do
the candidate product responses (softening the proxy topic) cost in friction?
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from trach.fairness import limits_only, neutralise, segregation, soften_firm, synthetic_groups
from trach.model import TOPICS
from trach.pipeline import run_job
from trach.scoring import Scorer
from trach.sim.world import random_groups
from trach.synth import make_cohort, make_rooms

OUT = Path(__file__).with_name("fairness_results.json")
N = 600


def judge(c, groups):
    """Friction and firm-limit crossings judged on the *full* original answers."""
    sc = Scorer(c)
    bad, b = 0, []
    for sz in (2, 3):
        gl = [g for g in groups if len(g) == sz]
        if gl:
            r = sc.score(np.array(gl))
            bad += int((~r.feasible).sum())
            b.append(r.burden[r.feasible].ravel())
    return {"rooms_crossing_firm_limit_pct": round(100 * bad / len(groups), 1),
            "mean_burden": round(float(np.concatenate(b).mean()), 3)}


def run(seeds):
    rows = {}
    for seed in seeds:
        c = make_cohort(N, seed=seed)
        rooms = make_rooms(N)
        lab = synthetic_groups(c, seed)
        # Random placement varies a lot from one shuffle to the next: average 20 shuffles.
        rand = [random_groups(N, rooms, seed * 1000 + d) for d in range(20)]
        rows.setdefault("random placement (mean of 20 shuffles)", []).append(
            {**{k: float(np.mean([segregation(g, lab).as_dict()[k] for g in rand]))
                for k in segregation(rand[0], lab).as_dict()},
             **{k: float(np.mean([judge(c, g)[k] for g in rand])) for k in judge(c, rand[0])}})
        policies = {"Trach (all topics)": run_job(c, rooms, time_limit=60).solve.groups}
        for t in TOPICS:
            policies[f"Trach, '{t.label}' switched off"] = run_job(neutralise(c, t.key), rooms,
                                                                   time_limit=60).solve.groups
        policies["Trach, food kept as preference but no firm-limit option"] = run_job(
            soften_firm(c, "food"), rooms, time_limit=60).solve.groups
        policies["Trach, food firm limits kept but no preference pull"] = run_job(
            limits_only(c, "food"), rooms, time_limit=60).solve.groups
        for name, g in policies.items():
            rows.setdefault(name, []).append({**segregation(g, lab).as_dict(), **judge(c, g)})
        print("fairness", seed, {k: v[-1]["isolation_index"] for k, v in rows.items()}, flush=True)
    return {k: {m: float(np.mean([d[m] for d in v])) for m in v[0]} for k, v in rows.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=2)
    a = ap.parse_args()
    res = {"n_students": N, "seeds": list(range(1, a.seeds + 1)),
           "group_model": "binary label, P(group 1 | vegetarian) = 0.7, overall share ~35%"}
    res["policies"] = run(res["seeds"])
    OUT.write_text(json.dumps(res, indent=2))
    print("wrote", OUT)


if __name__ == "__main__":
    main()
