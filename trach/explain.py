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
