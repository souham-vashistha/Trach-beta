"""From completed sessions to engine input, and back to words for the student.

``build_cohort`` stacks finished sessions into a ``Cohort`` (UNKNOWN behaviour and
flexibility are kept as UNKNOWN; "not sure" tolerances already carry a neutral
stand-in, see ``adaptive.Session.responses``).

``summary_fields`` / ``summary_text`` are the completion screen of design §18.1:
"Here's what we understood: lights off ~00:30; firm limit: no non-veg in room;
you can move lights-off earlier by an hour". Every line names the item it came
from, so tapping it re-opens that item (``Session.answer`` accepts edits).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

import numpy as np

from ..model import INTENSITY, N_LEVELS, T, TOPIC_INDEX, TOPICS, UNKNOWN, Cohort
from .adaptive import KEYS, Responses, Session
from .items import CONFLICT_OPTS, CONTENT, INSTRUMENT_VERSION, INTERESTS, SOCIABILITY_OPTS, STORY_ORDER


def _responses(x: Session | Responses) -> Responses:
    return x.responses() if isinstance(x, Session) else x


def build_cohort(sessions: Iterable[Session | Responses], ids: Iterable[str] | None = None) -> Cohort:
    rs = [_responses(s) for s in sessions]
    n = len(rs)
    ids = np.array(list(ids) if ids is not None else [f"R{i:05d}" for i in range(n)])
    if len(ids) != n:
        raise ValueError("one id per session")
    stack = lambda f, dt: (np.stack([getattr(r, f) for r in rs]).astype(dt) if n  # noqa: E731
                           else np.zeros((0, T), dt))
    c = Cohort(ids, stack("behaviour", np.int8), stack("flex", np.int8), stack("pref", np.int8),
               stack("acc", np.int8), stack("weight", np.int8),
               np.array([r.sociability for r in rs], np.int8),
               np.array([r.interests for r in rs], np.uint16),
               np.array([r.conflict_style for r in rs], np.int8),
               {"instrument_version": INSTRUMENT_VERSION,
                "flags": {str(i): r.flags for i, r in zip(ids, rs) if r.flags},
                "flex_asked": stack("flex_asked", bool)})
    c.validate()
    return c


@dataclass(frozen=True)
class SummaryField:
    """One line of the completion summary.

    role   self | ideal | firm | promise | shared   (topic lines)
           importance | profile                     (the rest)
    topic  topic key for topic lines; label is the topic's label (or the profile line's name)
    """
    item_id: str | None     # item to re-open when tapped (None = not editable here)
    text: str               # the line itself, without the label
    role: str = "self"
    topic: str | None = None
    label: str = ""


def summary_fields(x: Session | Responses) -> list[SummaryField]:
    r = _responses(x)
    out: list[SummaryField] = []
    for k in STORY_ORDER:                       # the same order as the day the student just went through
        t = TOPIC_INDEX[k]
        c, topic = CONTENT[k], TOPICS[t]
        b, p, a = int(r.behaviour[t]), int(r.pref[t]), int(r.acc[t])
        L = N_LEVELS[t] - 1
        line = lambda iid, text, role: SummaryField(iid, text, role, k, topic.label)  # noqa: E731
        out.append(line(f"beh:{k}", "you weren't sure \u2013 that's fine" if b == UNKNOWN else c.self_phrase[b],
                        "self"))
        if not INTENSITY[t]:
            if b != UNKNOWN:
                out.append(line(f"tol:{k}", "you can live with any setting" if a >= 3 else
                                f"you can live with up to {a} step{'s' * (a > 1)} from your setting", "shared"))
            continue
        # Phrased as room rules, so "visitors several times a week" can't be misread as a
        # wish for visitors.
        if p < L:
            out.append(line(f"tol:{k}", f"your ideal room rule: {c.norm_phrase[p]}", "ideal"))
        if a < L:
            out.append(line(f"tol:{k}", f"firm limit \u2013 the loosest rule you can accept: {c.norm_phrase[a]}",
                            "firm"))
        if r.flex_asked[t] and b != UNKNOWN:
            f = int(r.flex[t])
            out.append(line(f"flex:{k}", f"your promise if the room agrees: \"I could reliably {c.flex_opts[f]}\""
                            if f < b else "you'd rather not change this", "promise"))
    top = [TOPICS[t].label.lower() for t in r.bws_order if r.weight[t] == 4]
    if top:
        out.append(SummaryField(None, "; ".join(top), "importance", None, "Matters most to you"))
    out.append(SummaryField("sociability", SOCIABILITY_OPTS[r.sociability].lower(), "profile", None, "Free time"))
    out.append(SummaryField("conflict_style", CONFLICT_OPTS[r.conflict_style].lower()
                            + (" (you weren't sure)" if "conflict_style_not_sure" in r.flags else ""),
                            "profile", None, "If something bothers you"))
    picked = [k for i, k in enumerate(INTERESTS) if r.interests >> i & 1]
    out.append(SummaryField("interests", ", ".join(picked) if picked else "\u2013", "profile", None,
                            "Happy to talk about"))
    return out


SUB_ROLES = ("ideal", "firm", "promise", "shared")


def summary_text(x: Session | Responses) -> str:
    lines = ["Here's what we understood:"]
    for f in summary_fields(x):
        lines.append(f"    {f.text}" if f.role in SUB_ROLES else f"- {f.label}: {f.text}")
    lines.append("These become the starting point for your room's agreement. Tap any line to change it.")
    return "\n".join(lines)
