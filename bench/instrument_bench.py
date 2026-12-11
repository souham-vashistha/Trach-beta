"""Instrument benchmark: simulated respondents answer the adaptive survey.

    python -m bench.instrument_bench              # 500 respondents, make_cohort(500, seed=21)
    python -m bench.instrument_bench --match      # also: how much matching quality the noise costs
    python -m bench.instrument_bench --match --ablations   # + one-noise-source-at-a-time scenarios

For each noise scenario every fictional student answers a full ``Session`` (priors
estimated from the answers so far, as in a live intake). We report length, how often
flexibility is asked, per-topic recovery of behaviour / pref / acc and BWS tier
agreement. Writes bench/instrument_results.json.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from trach.instrument import bws
from trach.instrument.adaptive import DEFAULT_PRIORS, CohortPriors, RunningPriors
from trach.instrument.profile import build_cohort
from trach.instrument.respondent import (NO_NOISE, REALISTIC, NoiseConfig, SimulatedRespondent,
                                         oracle_tiers, run_session)
from trach.model import INTENSITY, N_LEVELS, TOPICS, UNKNOWN, Cohort
from trach.synth import make_cohort

OUT = Path(__file__).with_name("instrument_results.json")
SCENARIOS: dict[str, NoiseConfig] = {"no_noise": NO_NOISE, "realistic": REALISTIC}
# One noise source at a time; "flex_always" asks flexibility for every behaviour above level 0.
ABLATIONS: dict[str, NoiseConfig] = {
    "slips_only": NoiseConfig(error=0.1),
    "idealise_only": NoiseConfig(idealise=0.2),
    "bws_noise_only": NoiseConfig(bws_scale=1.0),
    "flex_always": NO_NOISE,
}
FLEX_ALWAYS = CohortPriors(np.where(INTENSITY, 0, N_LEVELS - 1).astype(np.int8), DEFAULT_PRIORS.pref_typical,
                           source="ask whenever behaviour > 0")


def _rate(mask: np.ndarray) -> float:
    return float(mask.mean()) if mask.size else float("nan")


def simulate(truth: Cohort, noise: NoiseConfig, seed: int, priors: CohortPriors | None = None):
    """``priors=None``: running priors from the answers so far (the live-intake setting)."""
    rp = RunningPriors()
    sessions, resps, utils = [], [], []
    for i in range(truth.n):
        r = SimulatedRespondent(truth, i, noise, seed=seed)
        s = run_session(r, priors or rp.current(), seed=i)
        out = s.responses()
        rp.add(out)
        sessions.append(s)
        resps.append(out)
        utils.append(r.utility)
    return sessions, resps, np.array(utils), priors or rp.current()


def evaluate(truth: Cohort, sessions, resps, utils) -> dict:
    m = build_cohort(resps, truth.ids)
    n = truth.n
    items = np.array([r.n_items for r in resps])
    minutes = np.array([r.minutes for r in resps])
    taps = np.array([r.taps for r in resps])
    asked = m.meta["flex_asked"]
    logs = [[iid for iid, _ in s.log] for s in sessions]
    res = {
        "items_mean": float(items.mean()), "items_p90": float(np.quantile(items, 0.9)),
        "minutes_mean": float(minutes.mean()), "minutes_p90": float(np.quantile(minutes, 0.9)),
        "taps_mean": float(taps.mean()), "taps_p90": float(np.quantile(taps, 0.9)),
        "flex_any_rate": _rate(asked.any(1)),
        "flex_items_mean": float(asked.sum(1).mean()),
        "flex_topic_rate": _rate(asked[:, INTENSITY]),
        "tiebreak_mean": float(np.mean([sum(i.startswith("bws_tb") for i in lg) for lg in logs])),
        "sleep_prompt_rate": _rate(np.array([any(i == "confirm:sleep" for i in lg) for lg in logs])),
        "own_vs_tol_prompt_rate": _rate(np.array([any(i.startswith("confirm:own") for i in lg) for lg in logs])),
        "firm_resolve_rate": _rate(np.array(["firm_resolve" in lg for lg in logs])),
        "not_sure_behaviour_rate": _rate(m.behaviour == UNKNOWN),
    }
    # Flexibility: of the truly flexible (truth flex < behaviour), how many were asked,
    # and among asked, exact recovery of the committed floor.
    tb, tf = truth.behaviour, truth.flex
    really = (tb != UNKNOWN) & (tf < tb) & INTENSITY[None, :]
    res["flex_truly_flexible_asked"] = _rate(asked[really])
    both = asked & (tb != UNKNOWN) & (m.behaviour != UNKNOWN)
    res["flex_exact_when_asked"] = _rate(m.flex[both] == tf[both])

    per_topic = {}
    for t, topic in enumerate(TOPICS):
        k = (tb[:, t] != UNKNOWN) & (m.behaviour[:, t] != UNKNOWN)
        d_b = np.abs(m.behaviour[k, t].astype(int) - tb[k, t])
        d_p = np.abs(m.pref[:, t].astype(int) - truth.pref[:, t])
        d_a = np.abs(m.acc[:, t].astype(int) - truth.acc[:, t])
        L = N_LEVELS[t] - 1
        firm_t = truth.acc[:, t] < L if INTENSITY[t] else np.zeros(n, bool)
        firm_m = m.acc[:, t] < L if INTENSITY[t] else np.zeros(n, bool)
        per_topic[topic.key] = {
            "beh_exact": _rate(d_b == 0), "beh_within1": _rate(d_b <= 1),
            "pref_exact": _rate(d_p == 0), "pref_within1": _rate(d_p <= 1),
            "acc_exact": _rate(d_a == 0), "acc_within1": _rate(d_a <= 1),
            "firm_agree": _rate(firm_t == firm_m), "tier_exact": _rate(m.weight[:, t] == truth.weight[:, t]),
        }
    res["per_topic"] = per_topic
    oracle = np.stack([oracle_tiers(truth, i, utils[i]) for i in range(n)])
    tw, mw = truth.weight, m.weight
    res["tier_exact_vs_truth"] = _rate(mw == tw)
    res["tier_exact_vs_truth_intensity"] = _rate((mw == tw)[:, INTENSITY])
    res["tier_within1_vs_truth"] = _rate(np.abs(np.log2(mw) - np.log2(tw)) <= 1)
    res["tier_exact_vs_oracle"] = _rate(mw == oracle)
    res["top_tier_recall_vs_truth"] = float(((mw == 4) & (tw == 4)).sum() / max(1, (tw == 4).sum()))
    res["top_tier_precision_vs_truth"] = float(((mw == 4) & (tw == 4)).sum() / max(1, (mw == 4).sum()))
    res["truth_tier_shares"] = {str(w): _rate(tw == w) for w in (1, 2, 4)}
    res["measured_tier_shares"] = {str(w): _rate(mw == w) for w in (1, 2, 4)}
    res["firm_limits_mean_truth"] = float((INTENSITY[None, :] & (truth.acc < N_LEVELS - 1)).sum(1).mean())
    res["firm_limits_mean_measured"] = float((INTENSITY[None, :] & (m.acc < N_LEVELS - 1)).sum(1).mean())
    return res, m


def placement_quality(truth: Cohort, c: Cohort, time_limit: float) -> dict:
    """Place students on answers ``c``, then score the chosen rooms with the *true* answers."""
    from trach.pipeline import run_job
    from trach.scoring import Scorer
    from trach.synth import make_rooms
    r = run_job(c, make_rooms(truth.n), time_limit=time_limit)
    sc = Scorer(truth)
    ok, burden = [], []
    for size in (2, 3):
        g = np.array([x for x in r.solve.groups if len(x) == size])
        if len(g):
            gs = sc.score(g)
            ok.append(gs.feasible & ~gs.review)
            burden.append(gs.burden[gs.feasible].ravel())
    ok, b = np.concatenate(ok), np.concatenate(burden)
    return {"placed": int(r.solve.placed), "rooms": int(len(ok)),
            "rooms_breaking_a_true_firm_limit": int((~ok).sum()),
            "true_mean_burden": float(b.mean()), "true_p90_burden": float(np.quantile(b, 0.9))}


def _md(results: dict) -> str:
    sc = list(results["scenarios"])
    rows = [("Items per student, mean / p90", "items_mean", "items_p90", "{:.1f} / {:.0f}"),
            ("Estimated minutes, mean / p90", "minutes_mean", "minutes_p90", "{:.1f} / {:.1f}"),
            ("Taps, mean / p90", "taps_mean", "taps_p90", "{:.1f} / {:.0f}")]
    single = [("Students asked any flexibility item", "flex_any_rate", "{:.0%}"),
              ("Flexibility items per student", "flex_items_mean", "{:.2f}"),
              ("Truly flexible topics that were asked", "flex_truly_flexible_asked", "{:.0%}"),
              ("Flex floor exact when asked", "flex_exact_when_asked", "{:.0%}"),
              ("BWS tie-break screens per student", "tiebreak_mean", "{:.2f}"),
              ("Sleep-check prompt shown", "sleep_prompt_rate", "{:.1%}"),
              ("Own-vs-tolerance prompt shown", "own_vs_tol_prompt_rate", "{:.1%}"),
              ("Firm-limit resolution shown", "firm_resolve_rate", "{:.1%}"),
              ("Firm limits per student (truth -> measured)", None, None),
              ("Tier agreement vs synthetic truth (all / intensity)", None, None),
              ("Tier agreement within one tier", "tier_within1_vs_truth", "{:.0%}"),
              ("Tier agreement vs oracle (BWS measurement only)", "tier_exact_vs_oracle", "{:.0%}"),
              ("Top-tier recall / precision vs truth", None, None)]
    out = ["| Metric | " + " | ".join(sc) + " |", "|---|" + "---|" * len(sc)]
    for label, a, b, fmt in rows:
        out.append(f"| {label} | " + " | ".join(fmt.format(results["scenarios"][s][a], results["scenarios"][s][b])
                                                for s in sc) + " |")
    for label, key, fmt in single:
        cells = []
        for s in sc:
            r = results["scenarios"][s]
            if label.startswith("Firm limits"):
                cells.append(f"{r['firm_limits_mean_truth']:.2f} -> {r['firm_limits_mean_measured']:.2f}")
            elif label.startswith("Tier agreement vs synthetic"):
                cells.append(f"{r['tier_exact_vs_truth']:.0%} / {r['tier_exact_vs_truth_intensity']:.0%}")
            elif label.startswith("Top-tier"):
                cells.append(f"{r['top_tier_recall_vs_truth']:.0%} / {r['top_tier_precision_vs_truth']:.0%}")
            else:
                cells.append(fmt.format(r[key]))
        out.append(f"| {label} | " + " | ".join(cells) + " |")
    sc = [s for s in sc if s in SCENARIOS]
    out.append("")
    out.append("Per-topic recovery, exact / within one level (" + " vs ".join(sc) + "):")
    out.append("")
    out.append("| Topic | behaviour | pref | acc | firm limit agrees | tier exact |")
    out.append("|---|---|---|---|---|---|")
    for t in TOPICS:
        cells = []
        for f in ("beh", "pref", "acc"):
            cells.append(" vs ".join(f"{results['scenarios'][s]['per_topic'][t.key][f + '_exact']:.0%}/"
                                     f"{results['scenarios'][s]['per_topic'][t.key][f + '_within1']:.0%}"
                                     for s in sc))
        for f in ("firm_agree", "tier_exact"):
            cells.append(" vs ".join(f"{results['scenarios'][s]['per_topic'][t.key][f]:.0%}" for s in sc))
        out.append(f"| {t.key} | " + " | ".join(cells) + " |")
    if "matching" in results:
        out += ["", "Matching on measured answers, rooms scored with the true answers:", "",
                "| Scenario | placed | rooms breaking a true firm limit | true mean burden | true p90 burden |",
                "|---|---|---|---|---|"]
        for name, v in results["matching"].items():
            out.append(f"| placed on {name} answers | {v['placed']} | {v['rooms_breaking_a_true_firm_limit']} / "
                       f"{v['rooms']} | {v['true_mean_burden']:.2f} | {v['true_p90_burden']:.2f} |")
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=500)
    ap.add_argument("--seed", type=int, default=21)
    ap.add_argument("--match", action="store_true", help="also run the placement job on measured answers")
    ap.add_argument("--ablations", action="store_true", help="also run one-noise-source-at-a-time scenarios")
    ap.add_argument("--time-limit", type=float, default=60.0)
    args = ap.parse_args()

    truth = make_cohort(args.n, seed=args.seed)
    st = bws.design_stats(bws.DEFAULT_DESIGN, n_orders=5000)
    results = {"n": args.n, "seed": args.seed, "design": [list(b) for b in bws.DEFAULT_DESIGN],
               "design_stats": st.as_dict(), "scenarios": {}, "noise": {}}
    print(f"BWS design: appearances {st.appearances}, pair co-occurrence {st.pair_min}-{st.pair_max} "
          f"(mean {st.pair_mean:.2f}, sd {st.pair_sd:.2f}), {st.pairs_twice_or_more} pairs >1x, "
          f"core screens alone fix all tiers in {st.certain_rate:.0%} of noiseless orders")
    measured = {}
    scenarios = dict(SCENARIOS, **(ABLATIONS if args.ablations else {}))
    for name, noise in scenarios.items():
        t0 = time.perf_counter()
        sessions, resps, utils, final_priors = simulate(
            truth, noise, args.seed, FLEX_ALWAYS if name == "flex_always" else None)
        res, m = evaluate(truth, sessions, resps, utils)
        res["seconds"] = time.perf_counter() - t0
        res["final_tau"] = final_priors.tau.tolist()
        results["scenarios"][name] = res
        results["noise"][name] = noise.__dict__
        measured[name] = m
        print(f"{name}: simulated {args.n} sessions in {res['seconds']:.1f}s")
    if args.match:
        results["matching"] = {"true": placement_quality(truth, truth, args.time_limit)}
        for name, m in measured.items():
            results["matching"][name] = placement_quality(truth, m, args.time_limit)
    md = _md(results)
    print()
    print(md)
    results["markdown"] = md
    OUT.write_text(json.dumps(results, indent=2))
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
