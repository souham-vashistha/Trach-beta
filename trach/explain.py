"""Human-readable room fit cards (warden view) and agreement drafts (student view)."""
from __future__ import annotations

import numpy as np

from .model import TOPICS, Cohort
from .scoring import Scorer

STYLE = {0: "raises things directly", 1: "tends to hint", 2: "tends to avoid raising issues"}


def fit_card(scorer: Scorer, group: tuple[int, ...]) -> dict:
    c: Cohort = scorer.c
    gs = scorer.score(np.array([group]))
    names = [c.ids[s] for s in group]
    aligned, commitments, adapts, talk = [], [], [], []
    for t, topic in enumerate(TOPICS):
        norm = int(gs.norms[0, t])
        norm_label = topic.levels[norm] if norm >= 0 else "?"
        changes = [(names[k], int(gs.change[0, k, t])) for k in range(len(group)) if gs.change[0, k, t] > 0]
        tols = [(names[k], float(gs.tol[0, k, t])) for k in range(len(group)) if gs.tol[0, k, t] > 0]
        if not changes and not tols:
            aligned.append(topic.label)
            continue
        for who, lv in changes:
            commitments.append(f"{who} commits to '{topic.label}': {norm_label} (moves {lv} level(s))")
        for who, cost in tols:
            adapts.append(f"{who} accepts a less-preferred '{topic.label}' ({norm_label})")
        if changes and tols:
            talk.append(topic.label)
    styles = {names[k]: STYLE[int(c.conflict_style[s])] for k, s in enumerate(group)}
    avoiders = sum(int(c.conflict_style[s]) == 2 for s in group)
    return {
        "students": names,
        "status": "needs staff review (unknown answers)" if gs.review[0] else
                  ("feasible" if gs.feasible[0] else "INFEASIBLE"),
        "aligned": aligned,
        "commitments": commitments,
        "adaptations": adapts,
        "talk_about_first": talk,
        "burden_per_student": dict(zip(names, np.round(gs.burden[0], 1).tolist())),
        "unknown_answers": int(gs.unknowns[0]),
        "how_they_raise_issues": styles,
        "early_check_in": "prioritise week-2 check-in" if avoiders >= 1 and talk else "standard",
        "note": "Rule-based comparison of stated answers; not a prediction of conduct.",
    }


def agreement_draft(scorer: Scorer, group: tuple[int, ...]) -> list[str]:
    """Student-facing: the room norms the engine found, phrased as a starting agreement."""
    gs = scorer.score(np.array([group]))
    lines = []
    for t, topic in enumerate(TOPICS):
        n = int(gs.norms[0, t])
        if n >= 0:
            if topic.kind == "shared":
                lines.append(f"{topic.label}: {topic.levels[n]} by default")
            else:
                lines.append(f"{topic.label}: at most '{topic.levels[n]}'")
    lines.append("If something isn't working: say it within a week, privately, and revisit this together.")
    return lines


def explain_infeasible(scorer: Scorer, group: tuple[int, ...]) -> list[str]:
    """Why no house rule works for this room, per topic, naming whose limit is hit.

    Uses the interval structure from docs §5.4: for one topic the workable rules run from
    the highest committed floor up to the tightest firm limit that someone's roommate would
    otherwise exceed. A room fails when a roommate cannot (or will not commit to) come down
    to someone's limit, when additive load from two roommates exceeds it, or - because a
    house rule binds everyone - when a student's own floor sits above their own limit.
    """
    from .model import INTENSITY, N_LEVELS
    from .scoring import _PER_MONTH, _SUM, _negotiate, _others_sum_level
    from .ops import _only_topic, _only_topic_arrays
    c = scorer.c
    ids = [c.ids[s] for s in group]
    out = []
    for t, topic in enumerate(TOPICS):
        idx = np.array([group])
        f_ok, *_ = _negotiate(_only_topic(c, t), idx, *_only_topic_arrays(scorer, t))
        if f_ok[0]:
            continue
        lv = topic.levels
        unk = [ids[k] for k, s in enumerate(group) if scorer.unk[s, t]]
        note = (f" ({', '.join(unk)} didn't answer this; assumed a typical-to-high level)" if unk else "")
        if not INTENSITY[t]:
            ideal = scorer.beh_cons[list(group), t]
            band = c.acc[list(group), t]
            lo, hi = ideal - band, ideal + band
            j, k = int(np.argmax(lo)), int(np.argmin(hi))
            out.append(f"'{topic.label}': {ids[j]} needs at least '{lv[max(lo[j], 0)]}' and {ids[k]} at most "
                       f"'{lv[min(hi[k], N_LEVELS[t] - 1)]}' - no single setting works for both{note}")
            continue
        b = scorer.beh_cons[list(group), t].astype(int)
        f = scorer.flex_cons[list(group), t].astype(int)
        a = c.acc[list(group), t].astype(int)
        floor = int(f.max())
        found = False
        for j in range(len(group)):
            if a[j] >= N_LEVELS[t] - 1:
                continue
            others = [k for k in range(len(group)) if k != j]
            adopted = np.minimum(b, max(floor, a[j]))
            if _SUM[t] and len(group) == 3:
                e = int(_others_sum_level(adopted[None, :].astype(np.int16), _PER_MONTH[t])[0, j])
                who = " and ".join(ids[k] for k in others)
                if e > a[j]:
                    out.append(f"{ids[j]}'s firm limit on '{topic.label}' is '{lv[a[j]]}'; together {who} "
                               f"come to at least '{lv[e]}' even after their committed changes{note}")
                    found = True
            else:
                worst = max(others, key=lambda k: f[k])
                if f[worst] > a[j]:
                    can = ("can't change this" if f[worst] >= b[worst]
                           else f"has only committed to '{lv[f[worst]]}'")
                    out.append(f"{ids[j]}'s firm limit on '{topic.label}' is '{lv[a[j]]}'; {ids[worst]} "
                               f"is usually '{lv[b[worst]]}' and {can}{note}")
                    found = True
            if not found and f[j] > a[j] and any(b[k] > a[j] for k in others):
                out.append(f"'{topic.label}': house rules bind everyone - {ids[j]}'s limit for others is "
                           f"'{lv[a[j]]}' but {ids[j]} has only committed to '{lv[f[j]]}' themselves{note}")
                found = True
        if not found:
            out.append(f"'{topic.label}': no house rule works for {', '.join(ids)}{note}")
    return out
