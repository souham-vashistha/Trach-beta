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

from ..model import INTENSITY, N_LEVELS, T, TOPICS, UNKNOWN, Cohort
from .adaptive import KEYS, Responses, Session
from .items import CONFLICT_OPTS, CONTENT, INSTRUMENT_VERSION, INTERESTS, SOCIABILITY_OPTS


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
    item_id: str | None     # item to re-open when tapped (None = not editable here)
    text: str


def summary_fields(x: Session | Responses) -> list[SummaryField]:
    r = _responses(x)
    out: list[SummaryField] = []
    for t, k in enumerate(KEYS):
        c, topic = CONTENT[k], TOPICS[t]
        b, p, a = int(r.behaviour[t]), int(r.pref[t]), int(r.acc[t])
        L = N_LEVELS[t] - 1
        if b == UNKNOWN:
            out.append(SummaryField(f"beh:{k}", f"{topic.label}: you weren't sure - that's fine"))
        else:
            out.append(SummaryField(f"beh:{k}", f"{topic.label}: {c.self_phrase[b]}"))
        if not INTENSITY[t]:
            if b != UNKNOWN:
                text = ("  you can live with any setting" if a >= 3 else
                        f"  you can live with up to {a} step{'s' * (a > 1)} from your setting")
                out.append(SummaryField(f"tol:{k}", text))
            continue
        # Phrased as room rules, so "visitors several times a week" can't be misread as a
        # wish for visitors.
        if p < L:
            out.append(SummaryField(f"tol:{k}", f"  your ideal room rule: {c.norm_phrase[p]}"))
        if a < L:
            out.append(SummaryField(f"tol:{k}", f"  firm limit - the loosest rule you can accept: {c.norm_phrase[a]}"))
        if r.flex_asked[t] and b != UNKNOWN:
            f = int(r.flex[t])
            text = (f"  your promise if the room agrees: \"I could reliably {c.flex_opts[f]}\"" if f < b
                    else "  you'd rather not change this")
            out.append(SummaryField(f"flex:{k}", text))
    top = [TOPICS[t].label.lower() for t in r.bws_order if r.weight[t] == 4]
    if top:
        out.append(SummaryField(None, "Matters most to you: " + "; ".join(top)))
    out.append(SummaryField("sociability", f"Free time: {SOCIABILITY_OPTS[r.sociability].lower()}"))
    out.append(SummaryField("conflict_style", f"If something bothers you: {CONFLICT_OPTS[r.conflict_style].lower()}"
                            + (" (you weren't sure)" if "conflict_style_not_sure" in r.flags else "")))
    picked = [k for i, k in enumerate(INTERESTS) if r.interests >> i & 1]
    out.append(SummaryField("interests", "Happy to talk about: " + (", ".join(picked) if picked else "-")))
    return out


def summary_text(x: Session | Responses) -> str:
    lines = ["Here's what we understood:"]
    lines += [f"- {f.text.strip()}" if not f.text.startswith("  ") else f"    {f.text.strip()}"
              for f in summary_fields(x)]
    lines.append("These become the starting point for your room's agreement. Tap any line to change it.")
    return "\n".join(lines)
