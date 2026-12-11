"""Render bench/results.json into docs/MATCHING_DESIGN.md §12 (between BENCH markers)."""
from __future__ import annotations

import json

import numpy as np
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RES = json.loads((ROOT / "bench" / "results.json").read_text())
DOC = ROOT / "docs" / "MATCHING_DESIGN.md"
START, END = "<!-- BENCH -->", "<!-- /BENCH -->"


def table(headers, rows):
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def learning_sections():
    p = ROOT / "bench" / "learning_results.json"
    if not p.exists():
        return []
    L = json.loads(p.read_text())
    md = []
    lad = L["ladder"]
    policies = [k for k, v in lad[0].items() if isinstance(v, dict) and "student_disruption" in v]
    mean = lambda k, m: float(np.mean([r[k][m] for r in lad]))  # noqa: E731
    md.append(f"### 12.9 The learning loop in a simulated world ({len(lad)} seeds × {L['n_students']} students)\n")
    md.append("Students misreport (idealise 20%, slip 10%, over-claim flexibility 15%), keep 75% of "
              "commitments, and have true channel severities the engine does not know (sleep ≫ privacy). "
              "Outcome = probability a student reports recurring disruption at week 6 (`trach/sim/world.py`).\n")
    md.append(table(["Policy", "Students with recurring disruption", "Students past a *true* firm limit"],
                    [[k, f"{100 * mean(k, 'student_disruption'):.1f}%",
                      f"{100 * mean(k, 'students_past_true_firm_limit'):.1f}%"] for k in policies]))
    voi = L["value_of_information"]
    base = voi["baseline world"]["student_disruption"]
    md.append("\n**Value of information:** which reporting problem costs the most (rules v1, same students):\n")
    md.append(table(["World", "Disruption", "vs. baseline"],
                    [[k, f"{100 * v['student_disruption']:.1f}%",
                      "—" if k == "baseline world" else f"{100 * (v['student_disruption'] - base):+.1f} pts"]
                     for k, v in voi.items()]))
    ld = L.get("learning_data")
    if ld:
        md.append("\n**Which data teaches the system?** Stage-1 calibration trained on one intake, "
                  "evaluated on the next:\n")
        md.append(table(["Training data", "Severity error (mean abs., normalised)", "Rank correlation with truth",
                         "Next-intake disruption"],
                        [[k, f"{v['l1_error']:.2f}", f"{v['spearman']:.2f}", f"{100 * v['next_intake_disruption']:.1f}%"]
                         for k, v in ld.items()]))
    md.append("")
    return md


def instrument_sections():
    p = ROOT / "bench" / "instrument_results.json"
    if not p.exists():
        return []
    R = json.loads(p.read_text())
    return [f"### 12.10 Survey instrument ({R['n']} simulated respondents, `bench/instrument_bench.py`)\n",
            "Columns are noise scenarios: *realistic* = idealise 20%, slips 10%, not sure 3%, noisy "
            "best-worst answers; the others switch on one source at a time. *flex_always* asks "
            "flexibility whenever behaviour could affect a roommate (now the default).\n",
            R["markdown"], ""]


def scarcity_sections():
    p = ROOT / "bench" / "scarcity_results.json"
    if not p.exists():
        return []
    S = json.loads(p.read_text())
    rows = []
    for k, v in S.items():
        f = v["past_firm_limit"]
        rows.append([k, f"{100 * v['rules_v1']:.1f}%", f"{100 * v['oracle_severities']:.1f}%",
                     f"{100 * v['robust_scoring']:.1f}%", f"{100 * f['rules_v1']:.1f}%",
                     f"{100 * f['oracle_severities']:.1f}%", f"{100 * f['robust_scoring']:.1f}%"])
    return ["### 12.13 Scarce pools: severities vs. robust scoring (4 seeds, simulated world)\n",
            table(["Pool", "Disruption: rules v1", "…true severities", "…robust scoring",
                   "Past true firm limit: rules v1", "…true severities", "…robust scoring"], rows),
            "\nPlugging even the *true* outcome severities into the scoring weights makes tight pools "
            "worse: the optimiser trades comfort in one channel for rooms closer to someone's real "
            "dealbreaker in another. Robust scoring helps in every pool.\n"]


def fairness_sections():
    p = ROOT / "bench" / "fairness_results.json"
    if not p.exists():
        return []
    F = json.loads(p.read_text())
    pol = F["policies"]
    md = [f"### 12.11 Segregation audit ({len(F['seeds'])} seeds × {F['n_students']} students)\n",
          f"Fictional opt-in group label correlated with diet ({F['group_model']}). Isolation index: 0 = "
          "as mixed as random placement, 1 = fully separated. Friction and firm-limit crossings are judged "
          "on everyone's full original answers, so switching a topic off shows its true cost.\n",
          table(["Placement", "Isolation index", "Homogeneous rooms", "Mean burden", "Rooms crossing a firm limit"],
                [[k, f"{v['isolation_index']:.3f}", f"{100 * v['homogeneous_rooms']:.1f}%", f"{v['mean_burden']:.2f}",
                  f"{v['rooms_crossing_firm_limit_pct']:.1f}%"] for k, v in pol.items()]), ""]
    return md


def ope_sections():
    p = ROOT / "bench" / "ope_results.json"
    if not p.exists():
        return []
    O = json.loads(p.read_text())
    md = [f"### 12.12 Off-policy evaluation against known truth ({O['n_students']} students, K = {O['K']} drafts)\n",
          "Logged: rules v1, one near-optimal draft at random. Each estimator predicts a candidate ruleset's "
          "true disruption rate without deploying it.\n"]
    rows = []
    for name, s in O["summary"].items():
        for est, label in (("dm", "Direct model"), ("ips", "IPS"), ("snips", "Self-normalised IPS"), ("dr", "Doubly robust")):
            rows.append([name, label, f"{100 * s['truth_mean']:.1f}%", f"{100 * s[est + '_bias']:+.1f} pts",
                         f"{100 * s[est + '_rmse']:.1f} pts"])
    md.append(table(["Candidate ruleset", "Estimator", "True disruption", "Bias", "RMSE"], rows))
    md.append("\n" + " ".join(f"*{k}*: overlap {100 * v['overlap_mean']:.0f}% of logged students, effective "
                               f"sample {v['ess_mean']:.0f} of {v['n_mean']:.0f}." for k, v in O["summary"].items()) + "\n")
    return md


def main():
    md = []
    sc = RES.get("scale", [])
    if sc:
        md.append("### 12.1 Scale: the complete job, end to end\n")
        md.append(table(
            ["Students", "Seed", "Pair scoring (s)", "Candidates (s)", "Solve (s)", "**Total (s)**",
             "Candidate pairs", "Candidate triples", "Placed / beds", "Certified gap"],
            [[r["n"], r["seed"], r["pair_scoring"], r["candidates_r0"], r["solve_r0"], f"**{r['total']}**",
              f"{r['pairs']:,}", f"{r['triples']:,}", f"{r['placed']} / {r['beds']}", f"{r['gap_pct']}%"]
             for r in sc]))
        md.append("\nPair scoring is exhaustive (every pair, full negotiation over all norms). "
                  "*Certified gap* is the solver's proven distance from the best assignment over the "
                  "candidate set; §12.2–12.3 measure what the candidate set itself costs.\n")
    sv = RES.get("solver_comparison")
    if sv:
        md.append("#### Solver comparison (same candidates, same objective, 30 s limit each)\n")
        md.append(table(["Students", "Candidate rooms", "HiGHS (s)", "HiGHS objective", "CP-SAT (s)",
                         "CP-SAT objective", "CP-SAT vs best"],
                        [[r["n"], f"{r['candidates']:,}", r["highs"]["seconds"], r["highs"]["objective"],
                          r["cpsat"]["seconds"], r["cpsat"]["objective"], f"+{r['cpsat']['vs_best_pct']}%"]
                         for r in sv]))
        md.append("")
    sl = RES.get("shortlist_loss", [])
    if sl:
        md.append("### 12.2 Shortlist loss vs. exhaustive search (doubles + triples)\n")
        keys = [k for k in sl[0] if k.startswith("K")]
        rows = []
        for r in sl:
            rows.append([r["n"], r["seed"], f"{r['exhaustive_groups']:,}", r["exhaustive_cost"]]
                        + [f"{r[k]['loss_pct']}%" + ("" if r[k]["placed"] == r["exhaustive_placed"] else " ⚠ fewer placed")
                           for k in keys])
        md.append(table(["Students", "Seed", "All feasible groups", "Exhaustive objective"]
                        + [f"Loss @ {k} (pair/triple)" for k in keys], rows))
        md.append("\nLoss = extra objective (convex friction) from searching only shortlisted rooms. "
                  "Exhaustive search enumerates every pair and every triple.\n")
    de = RES.get("doubles_exact")
    if de:
        md.append("### 12.3 Doubles-only hostel: exact over every feasible pair\n")
        md.append(table(["Students", "All feasible pairs", "Exact objective", "Exact solve (s)",
                         "K=32 objective", "K=32 solve (s)", "Shortlist loss"],
                        [[de["n"], f"{de['all_feasible_pairs']:,}", de["exact_cost"], de["exact_seconds"],
                          de["shortlist_cost"], de["shortlist_seconds"], f"{de['loss_pct']}%"]]))
        md.append("")
    jp = RES.get("joint_vs_pairwise")
    if jp:
        md.append("### 12.4 Triples: joint scoring vs. sum of pairs\n")
        md.append(table(["Measure", "Value"], [
            ["Random triples whose three pairs are all feasible (sampled)", f"{jp['sampled_pairwise_feasible_triples']:,}"],
            ["…of which the room as a whole is infeasible (additive load)", f"{jp['jointly_infeasible_pct']}%"],
            ["Naive model (triple = sum of pairs): triples placed", jp["naive_triples_placed"]],
            ["…that actually break a firm limit when scored as rooms", f"{jp['naive_triples_actually_infeasible']} rooms / {jp['naive_students_in_infeasible_triples']} students"],
            ["…true mean burden in its feasible triples", jp["naive_true_mean_burden_feasible_triples"]],
            ["Joint (negotiation) model: mean burden in triples", jp["joint_true_mean_burden_triples"]],
        ]))
        md.append("")
    bl = RES.get("baselines")
    if bl:
        md.append("### 12.5a Against baselines (n = 1,000, same rules used to score every method)\n")
        md.append(table(["Method", "Rooms crossing a firm limit", "Mean burden (feasible rooms)",
                         "p90", "Max", "Students with zero burden"],
                        [[r["method"], f"{r['rooms_crossing_firm_limit_pct']}%", r["mean_burden_in_feasible_rooms"],
                          r["p90_burden"], r["max_burden"], f"{r['zero_burden_pct']}%"] for r in bl]))
        md.append("\nThe *random* row is a proxy for an uninformed status quo; real colleges already "
                  "use some questions, so the real-world gap will be smaller. That is what §10 measures.\n")
    fa = RES.get("fairness")
    if fa:
        md.append("### 12.5b The fairness knob (n = 1,000; all policies scored by the same burden rules)\n")
        md.append(table(["Policy", "Total burden", "Mean", "p90", "Worst-off", "Zero-burden share", "Gini"],
                        [[r["policy"], r["total_burden"], round(r["mean"], 2), r["p90"], r["max"],
                          f"{100 * r['share_zero']:.1f}%", r["gini"]] for r in fa]))
        md.append("")
    rb = RES.get("robustness")
    if rb and "misreporting" in rb:
        md.append("### 12.6 Misreporting: placed on reported answers, judged on true answers (n = 1,000)\n")
        md.append(table(["Reported answers", "Policy", "Rooms crossing a *true* firm limit", "True mean burden (feasible rooms)"],
                        [[r["answers"], r["policy"], f"{r['rooms_crossing_true_firm_limit_pct']}%",
                          r["true_mean_burden_feasible"]] for r in rb["misreporting"]]))
        ex = rb["exchange_stability"]
        md.append(f"\nThe optimiser packs students right up to their *reported* limits, so small reporting "
                  f"errors turn into real dealbreaker crossings. This, not solver quality, is the dominant "
                  f"risk; §4 and §11 are the main defences.\n\nExchange stability: of {ex['checked']:,} sampled "
                  f"cross-room swaps, **{ex['blocking_swaps']}** ({100 * ex['rate']:.2f}%) would make both swapping "
                  f"students strictly better off without breaking any firm limit.\n")
    eo = RES.get("exploration")
    if eo:
        md.append("### 12.7 Exploration: diverse near-optimal drafts\n")
        md.append(table(["Draft", "Objective", "vs. optimum", "Rooms shared with optimum"],
                        [[i + 1, c, f"{100 * (c - eo['costs'][0]) / eo['costs'][0]:+.2f}%",
                          "—" if i == 0 else f"{100 * eo['room_overlap_with_optimum'][i - 1]:.1f}%"]
                         for i, c in enumerate(eo["costs"])]))
        md.append(f"\nAll drafts are within ε = {int(100 * eo['epsilon'])}% of the first (negative = slightly better: "
                  f"the solver stops within 0.1% of optimal). Only "
                  f"**{eo['rooms_in_every_solution_pct']}%** of rooms appear in all {eo['k']} drafts. "
                  "The rest carry known propensities < 1, which is what makes unbiased learning possible.\n")
    pw = RES.get("power")
    if pw:
        md.append("### 12.8 Power for the confirmatory trial\n")
        md.append(table(["Baseline rate", "Target rate", "Rooms per arm (individual randomisation)",
                         f"Design effect (wings of {pw['rooms_per_wing']}, ICC {pw['assumed_icc']})", "Rooms per arm (clustered)"],
                        [[f"{int(100 * pw['baseline_rate'])}%", f"{int(100 * pw['target_rate'])}%",
                          pw["rooms_per_arm_individual"], pw["design_effect_if_randomising_hostel_wings"],
                          pw["rooms_per_arm_clustered"]]]))
        md.append("\nBaseline and ICC are assumptions to replace with pilot data.\n")
    md.append(f"*Benchmark wall time: {RES.get('wall_seconds', '?')} s on {RES['machine']['cpus']} cores.*")
    md += learning_sections() + instrument_sections() + fairness_sections() + ope_sections() + scarcity_sections()

    body = "\n".join(md)
    doc = DOC.read_text()
    if END in doc:
        pre = doc.split(START)[0]
        post = doc.split(END)[1]
    else:
        pre, post = doc.split(START)
    DOC.write_text(pre + START + "\n\n" + body + "\n\n" + END + post)
    print("updated", DOC)


if __name__ == "__main__":
    main()
