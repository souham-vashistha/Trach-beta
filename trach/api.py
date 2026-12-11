"""Warden console API: a small JSON-over-HTTP server for one hostel (prototype).

Standard library only (``http.server`` + ``json``). State lives in memory for one
hostel of fictional students (``synth.make_cohort``); nothing is persisted.

The API speaks in the warden's identifiers: student ids (``S03-00017``) and room
numbers (``D-014``). The engine works on student rows and room indices; this module
is the translation layer between the two, plus the parts of the workflow the engine
does not own (locks, room numbering across reruns, override reasons, the audit log,
approval). See docs/MATCHING_DESIGN.md §7.4-7.5, §8 and §11.

    python -m trach.api --port 8765            # then open http://localhost:8765/

Endpoints (all JSON unless noted)::

    GET  /api/state              hostel summary, draft rooms, exception queue, approval
    POST /api/run                {mode: "automatic"|"manual"}    fresh placement job
    GET  /api/room/<room_id>     fit card + agreement draft + burden for one room
    POST /api/validate           {edit: ["swap", a, b] | ["move", a, room_id]}
    POST /api/apply              {edit, reason_code, note?, version?}
    POST /api/lock               {room_id, locked}
    POST /api/rerun              minimal-disruption rerun around locked rooms
    POST /api/assign             {room_id, room_number}          manual mode only
    POST /api/swaps              {requesters: [...], volunteers: [...]}
    POST /api/swaps/apply        {indices: [...]}
    POST /api/approve            final checks, then freeze
    GET  /api/export.csv         room_id,student_id (text/csv)
    GET  /api/events             audit log
"""
from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

import numpy as np

from .explain import agreement_draft, fit_card
from .model import N_LEVELS, T, TOPIC_INDEX, TOPICS, UNKNOWN, Cohort, Room
from .ops import _blockers, swap_exchange, validate_edit
from .pipeline import run_job
from .scoring import Scorer, ScoringConfig, _isolation, _negotiate
from .synth import make_cohort, make_rooms

STATIC_DIR = Path(__file__).resolve().parent.parent / "web" / "warden"

# Every override carries one of these (§8.2). The override rate by reason is a product metric.
REASON_CODES = {
    "personal_knowledge": "Personal knowledge of the students",
    "accommodation": "Accommodation (health, disability, safety)",
    "student_request": "Student request",
    "disagree": "Disagree with the suggestion",
    "other": "Other",
}

# The one primary reason per unplaced student (§7.5), in priority order, with the
# warden action each one calls for.
EXCEPTION_REASONS = {
    "firm incompatibility": {
        "label": "Firm incompatibility",
        "explanation": "No one in this hostel is compatible with this student's firm limits.",
        "action": "Start the accommodation path: talk to the student, consider a single "
                  "room or another hostel.",
    },
    "missing information": {
        "label": "Missing information",
        "explanation": "Only compatible with others if their unanswered questions turn out benign.",
        "action": "Chase the student to finish the survey, then rerun.",
    },
    "room shortage": {
        "label": "Room shortage",
        "explanation": "Beds ran out before a complete room could be formed.",
        "action": "Change the inventory: open a spare room or convert a double to a triple.",
    },
    "packing": {
        "label": "Packing limit",
        "explanation": "Compatible partners exist but are better used in other rooms.",
        "action": "Place manually: move the student into a room with a free bed.",
    },
}

HIGH_BURDEN = 6.0        # compromise units for one person; above this a room needs a look
FRAGILE_SHARE = 0.4      # infeasible in >= this share of plausible "true answer" samples
NOISE_SAMPLES = 16
SURVEY_RESPONSE_RATE = 0.96   # fictional: the cohort is the 96% who submitted the survey

HOSTEL_NAME = "Godavari Hostel, Block B"   # fictional


class ApiError(Exception):
    def __init__(self, status: int, message: str, **extra):
        super().__init__(message)
        self.status, self.message, self.extra = status, message, extra


@dataclass
class Entry:
    """One occupied room in the draft.

    ``key`` is the room number in automatic mode; in manual mode it is a provisional
    group label (``G2-07``) until the warden assigns ``room_number``.
    """
    key: str
    room_number: str | None
    capacity: int
    group: tuple[int, ...]
    locked: bool = False
    edited: bool = False


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def with_demo_cases(c: Cohort) -> Cohort:
    """Append two constructed fictional students so every queue path is visible.

    Synthetic cohorts are friendly: almost everyone has many compatible partners, so
    the exception queue would only ever show room shortage. One added student has firm
    limits no one meets (firm incompatibility); the other left most of the survey blank
    and has strict limits, so they only fit if the blanks turn out benign.
    """
    top = (N_LEVELS - 1).astype(np.int8)
    ti = TOPIC_INDEX

    def blank():
        return {"behaviour": np.ones(T, np.int8), "flex": np.ones(T, np.int8),
                "pref": np.minimum(2, top).astype(np.int8), "acc": top.copy(),
                "weight": np.full(T, 4, np.int8)}

    owl = blank()
    for k in ("late_activity", "in_room_audio", "guests"):
        owl["behaviour"][ti[k]] = owl["flex"][ti[k]] = owl["pref"][ti[k]] = 4
    for k in ("early_alarm", "clutter", "food"):
        owl["pref"][ti[k]] = owl["acc"][ti[k]] = 0
    owl["behaviour"][ti["fan_ac"]] = owl["flex"][ti["fan_ac"]] = 4
    owl["pref"][ti["fan_ac"]] = owl["acc"][ti["fan_ac"]] = 0

    blanks = blank()
    blanks["behaviour"][:] = blanks["flex"][:] = UNKNOWN
    blanks["behaviour"][ti["fan_ac"]] = blanks["flex"][ti["fan_ac"]] = 2
    for k in ("late_activity", "early_alarm", "clutter", "in_room_audio", "guests", "borrowing"):
        blanks["pref"][ti[k]], blanks["acc"][ti[k]] = 0, 1

    rows = [owl, blanks]
    seed = int(c.meta.get("seed", 0))
    ids = [f"S{seed:02d}-{c.n + i:05d}" for i in range(len(rows))]

    def cat(name, values):
        arr = getattr(c, name)
        return np.concatenate([arr, np.array(values, arr.dtype)])

    out = Cohort(np.concatenate([c.ids, ids]),
                 *(cat(f, [r[f] for r in rows]) for f in ("behaviour", "flex", "pref", "acc", "weight")),
                 cat("sociability", [2, 2]), cat("interests", [0, 0]), cat("conflict_style", [0, 2]),
                 dict(c.meta, demo_cases=ids))
    out.validate()
    return out


# --------------------------------------------------------------------------- hostel state

class Hostel:
    """In-memory state for one hostel: cohort, inventory, current draft, audit log.

    All public methods take and return plain JSON-able values and raise ``ApiError``
    for anything the warden should see as a message. One lock serialises them.
    """

    def __init__(self, n: int = 200, seed: int = 3, name: str = HOSTEL_NAME,
                 demo_cases: bool = True, room_slack: float = -0.01, time_limit: float = 20.0):
        c = make_cohort(n, seed)
        self.cohort = with_demo_cases(c) if demo_cases else c
        self.rooms = make_rooms(self.cohort.n, slack=room_slack)
        self.room_by_id = {r.room_id: r for r in self.rooms}
        self.name = name
        self.time_limit = time_limit
        self.scorer = Scorer(self.cohort)
        # A second scorer only to draw plausible "what they really meant" answers (§5.6):
        # a room that fails under many of them is fragile.
        self._noise = Scorer(self.cohort, ScoringConfig(robust_samples=NOISE_SAMPLES))
        self.row = {sid: i for i, sid in enumerate(self.cohort.ids.tolist())}
        self.lock = threading.RLock()
        self.entries: dict[str, Entry] = {}
        self.mode: str | None = None
        self.reasons: dict[int, str] = {}
        self.version = 0
        self.approval: dict | None = None
        self.proposals: tuple[int, list] | None = None
        self.events: list[dict] = []
        self.last_job: dict | None = None
        self.baseline: dict[str, float] = {}     # burden per student as the last job left it
        self._score_cache: dict[tuple, dict] = {}

    # ----------------------------------------------------------------- helpers

    def _event(self, action: str, payload: dict) -> dict:
        ev = {"id": len(self.events) + 1, "ts": _now(), "actor": "warden",
              "action": action, "payload": payload}
        self.events.append(ev)
        return ev

    def _sid(self, row: int) -> str:
        return str(self.cohort.ids[row])

    def _student(self, sid) -> int:
        if sid not in self.row:
            raise ApiError(404, f"unknown student '{sid}'")
        return self.row[sid]

    def _entry(self, key) -> Entry:
        if key not in self.entries:
            raise ApiError(404, f"no room '{key}' in the current draft")
        return self.entries[key]

    def _require_draft(self, editable: bool = True):
        if not self.entries:
            raise ApiError(409, "there is no draft yet: run a placement job first")
        if editable and self.approval:
            raise ApiError(409, "the draft is approved and frozen")

    def _keys(self) -> list[str]:
        return list(self.entries)

    def _groups(self) -> list[tuple[int, ...]]:
        return [e.group for e in self.entries.values()]

    def _where(self) -> dict[int, str]:
        return {s: k for k, e in self.entries.items() for s in e.group}

    def _room_scores(self, group: tuple[int, ...]) -> dict:
        """Burden, feasibility and risk flags for one group (cached; answers don't change)."""
        g = tuple(sorted(group))
        if g not in self._score_cache:
            self._prime([g])
        return self._score_cache[g]

    def _prime(self, groups) -> None:
        """Score every uncached group in one batch per room size."""
        todo = sorted({tuple(sorted(g)) for g in groups} - set(self._score_cache))
        for size in sorted({len(g) for g in todo}):
            gl = [g for g in todo if len(g) == size]
            idx = np.array(gl)
            gs = self.scorer.score(idx)
            fails = np.zeros(len(gl))
            for beh_s, flex_s, pref_s in self._noise.samples:
                ok, *_ = _negotiate(self.cohort, idx, beh_s, flex_s, self._noise.unk, pref_s)
                fails += ~ok
            iso = _isolation(self.cohort, idx).max(1) > 0 if size == 3 else np.zeros(len(gl), bool)
            for i, g in enumerate(gl):
                burden = gs.burden[i]
                self._score_cache[g] = {
                    "feasible": bool(gs.feasible[i]),
                    "review": bool(gs.review[i]),
                    "unknowns": int(gs.unknowns[i]),
                    "burden": {self._sid(s): round(float(b), 1) for s, b in zip(g, burden)},
                    "max_burden": round(float(burden.max()), 1) if gs.feasible[i] else None,
                    "fragility": round(float(fails[i]) / max(1, len(self._noise.samples)), 2),
                    "two_against_one": bool(iso[i]),
                    "conflict_avoiders": int(sum(int(self.cohort.conflict_style[s]) == 2 for s in g)),
                }

    def _flags(self, e: Entry) -> dict:
        sc = self._room_scores(e.group)
        high = sc["max_burden"] is not None and sc["max_burden"] >= HIGH_BURDEN
        needs_review = sc["review"] or high or sc["two_against_one"] or not sc["feasible"]
        fragile = sc["fragility"] >= FRAGILE_SHARE
        status = "review" if needs_review else ("fragile" if fragile else "clear")
        return {
            "status": status,
            "needs_review": needs_review,
            "unknown_answers": sc["unknowns"],
            "review": sc["review"],
            "high_burden": high,
            "two_against_one": sc["two_against_one"],
            "fragile": fragile,
            "fragility": sc["fragility"],
            "conflict_avoiders": sc["conflict_avoiders"],
            "locked": e.locked,
            "edited": e.edited,
        }

    def _room_json(self, e: Entry) -> dict:
        sc = self._room_scores(e.group)
        return {
            "room_id": e.key,
            "room_number": e.room_number,
            "capacity": e.capacity,
            "size": "triple" if e.capacity == 3 else "double",
            "members": [{"id": sid, "burden": sc["burden"][sid],
                         "since_run": round(sc["burden"][sid] - self.baseline.get(sid, sc["burden"][sid]), 1),
                         "raises_issues": int(self.cohort.conflict_style[s])}
                        for s, sid in ((s, self._sid(s)) for s in e.group)],
            "free_beds": e.capacity - len(e.group),
            "max_burden": sc["max_burden"],
            "flags": self._flags(e),
        }

    def _bump(self):
        self.version += 1
        self.proposals = None

    # ----------------------------------------------------------------- room numbering

    def _number(self, groups, previous: dict[tuple, Entry], mode: str) -> dict[str, Entry]:
        """Give every group a room, keeping the room of any group that survived a rerun.

        ``attach_rooms`` numbers rooms afresh on every job, so a rerun that keeps 95% of
        groups could still move most students to a different door. Here kept groups
        keep their room; only new groups take the rooms that were freed.
        """
        out: dict[str, Entry] = {}
        fresh = []
        for g in sorted(tuple(sorted(g)) for g in groups):
            if g in previous:
                p = previous[g]
                out[p.key] = Entry(p.key, p.room_number, p.capacity, g, p.locked, p.edited)
            else:
                fresh.append(g)
        if mode == "manual":
            n_by_size: dict[int, int] = {}
            for g in fresh:
                while True:
                    n_by_size[len(g)] = n_by_size.get(len(g), 0) + 1
                    key = f"G{len(g)}-{n_by_size[len(g)]:02d}"
                    if key not in out:
                        break
                out[key] = Entry(key, None, len(g), g)
            return out
        used = {e.room_number for e in out.values() if e.room_number}
        free = sorted((r for r in self.rooms if r.eligible and r.room_id not in used),
                      key=lambda r: (r.capacity, r.room_id))
        for g in fresh:
            room = next((r for r in free if r.capacity == len(g)), None) or \
                next((r for r in free if r.capacity > len(g)), None)
            if room is None:
                raise ApiError(500, f"no free room for a group of {len(g)}")
            free.remove(room)
            out[room.room_id] = Entry(room.room_id, room.room_id, room.capacity, g)
        return dict(sorted(out.items()))

    def _adopt(self, job, mode: str, previous: dict[tuple, Entry]) -> None:
        self.entries = self._number(job.solve.groups, previous, mode)
        self.mode = mode
        placed = {s for g in job.solve.groups for s in g}
        self.reasons = {s: r for s, r in job.unplaced.items() if s not in placed}
        self._prime(job.solve.groups)
        self.baseline = {k: v for g in job.solve.groups for k, v in self._room_scores(g)["burden"].items()}
        self.last_job = {"seconds": round(job.timings.get("total", 0.0), 2),
                         "status": job.solve.status, "placed": job.solve.placed,
                         "gap_bound": job.solve.bound, "rounds": job.rounds}
        self._bump()

    # ----------------------------------------------------------------- endpoints

    def state(self) -> dict:
        with self.lock:
            c = self.cohort
            beds = {}
            for r in self.rooms:
                if r.eligible:
                    beds[r.capacity] = beds.get(r.capacity, 0) + 1
            where = self._where()
            unplaced = [s for s in range(c.n) if s not in where]
            queue: dict[str, list] = {}
            for s in unplaced:
                text = self.reasons.get(s, "packing: left out by a manual change")
                code = text.split(":")[0].strip()
                queue.setdefault(code, []).append({"id": self._sid(s), "reason": text})
            exceptions = [dict(EXCEPTION_REASONS.get(code, {"label": code, "action": "Review",
                                                            "explanation": ""}),
                               code=code, students=queue[code])
                          for code in list(EXCEPTION_REASONS) + sorted(set(queue) - set(EXCEPTION_REASONS))
                          if code in queue]
            self._prime(e.group for e in self.entries.values())
            rooms = [self._room_json(e) for e in self.entries.values()]
            overrides = [e for e in self.events if e["action"] == "apply_edit"]
            by_reason = {k: 0 for k in REASON_CODES}
            for ev in overrides:
                by_reason[ev["payload"]["reason_code"]] += 1
            with_unknown = int((c.behaviour == UNKNOWN).any(1).sum())
            return {
                "hostel": {
                    "name": self.name,
                    "students": c.n,
                    "beds": sum(sz * k for sz, k in beds.items()),
                    "rooms_by_size": {str(k): v for k, v in sorted(beds.items())},
                    "survey": {"invited": round(c.n / SURVEY_RESPONSE_RATE), "submitted": c.n,
                               "completion": SURVEY_RESPONSE_RATE,
                               "with_unknown_answers": with_unknown,
                               "note": "fictional cohort"},
                },
                "mode": self.mode,
                "version": self.version,
                "placed": len(where),
                "rooms": rooms,
                "exceptions": exceptions,
                "exception_count": len(unplaced),
                "counts": {
                    "rooms": len(rooms),
                    "needs_review": sum(r["flags"]["needs_review"] for r in rooms),
                    "fragile": sum(r["flags"]["fragile"] for r in rooms),
                    "triples": sum(r["capacity"] == 3 for r in rooms),
                    "locked": sum(r["flags"]["locked"] for r in rooms),
                },
                "overrides": {"total": len(overrides), "by_reason": by_reason},
                "reason_codes": REASON_CODES,
                "free_rooms": [{"room_id": r.room_id, "capacity": r.capacity}
                               for r in sorted(self.rooms, key=lambda r: r.room_id)
                               if r.eligible and r.room_id not in {e.room_number for e in self.entries.values()}],
                "approval": self.approval,
                "last_job": self.last_job,
            }

    def run(self, mode: str = "automatic") -> dict:
        if mode not in ("automatic", "manual"):
            raise ApiError(400, "mode must be 'automatic' or 'manual'")
        with self.lock:
            if self.approval:
                raise ApiError(409, "the draft is approved and frozen")
            job = run_job(self.cohort, self.rooms, mode=mode, time_limit=self.time_limit, workers=1)
            self._adopt(job, mode, {})
            out = {"version": self.version, "rooms": len(self.entries),
                   "placed": job.solve.placed, "unplaced": len(self.reasons),
                   "seconds": self.last_job["seconds"], "mode": mode}
            self._event("run", out)
            return out

    def room(self, key: str) -> dict:
        with self.lock:
            self._require_draft(editable=False)
            e = self._entry(key)
            card = fit_card(self.scorer, e.group)
            return dict(self._room_json(e), card=card,
                        agreement=agreement_draft(self.scorer, e.group))

    def _deltas(self, touched: list[str], changes) -> dict[int, float]:
        """Burden change per affected student, each against the room they were in.

        ``validate_edit`` measures each student in a changed room against that room's old
        members, so a student who moved in is compared with 0 and shows their whole new
        burden as the change. Recomputed here from both rooms.
        """
        old = {}
        for k in touched:
            old.update(self._room_scores(self.entries[k].group)["burden"])
        out = {}
        for _, g in changes:
            for sid, b in self._room_scores(g)["burden"].items():
                out[self.row[sid]] = round(b - old.get(sid, 0.0), 1)
        return out

    def _proposed(self, op: tuple, where: dict[int, str]) -> dict[str, tuple[int, ...]]:
        """The groups an engine-level edit would create, keyed by room."""
        kind, a, x = op
        if kind == "swap":
            ka, kb = where[a], where[x]
            return {ka: tuple(sorted(x if s == a else s for s in self.entries[ka].group)),
                    kb: tuple(sorted(a if s == x else s for s in self.entries[kb].group))}
        target = self._keys()[x]
        out = {target: tuple(sorted(self.entries[target].group + (a,)))}
        if a in where:
            out[where[a]] = tuple(s for s in self.entries[where[a]].group if s != a)
        return out

    def _attribute(self, reasons: list[str], group: tuple[int, ...]) -> list[str]:
        """Name whose firm limit blocks a room ("S-12's firm limit on late lights ...").

        The engine's blocker text names the topic and the room's students but not who
        holds the limit. Re-derive it the way the negotiation does: the lowest room rule
        anyone can hold to is the highest committed minimum in the room; at that rule,
        each student experiences the others' levels (the loudest one, or the sum for
        additive topics in triples) and is blocked if that is past their firm limit.
        For a shared setting (fan/AC) two students are blocked if their tolerated ranges
        don't overlap. Anything not explained this way keeps the engine's sentence.
        """
        c, sc = self.cohort, self.scorer
        sid = self._sid
        out = []
        for text in reasons:
            topic = next((tp for tp in TOPICS if text.startswith(f"'{tp.label}'")), None)
            found = []
            if topic is not None:
                t = TOPICS.index(topic)
                lv = topic.levels
                missing = lambda j: " (answer missing; assumed)" if sc.unk[j, t] else ""  # noqa: E731
                if topic.kind == "shared":
                    for i, j in ((i, j) for i in group for j in group if i < j):
                        bi, bj = int(sc.beh_cons[i, t]), int(sc.beh_cons[j, t])
                        if abs(bi - bj) > c.acc[i, t] + c.acc[j, t]:
                            found.append(f"'{topic.label}': {sid(i)} needs about '{lv[bi]}'{missing(i)} and "
                                         f"{sid(j)} about '{lv[bj]}'{missing(j)}; no setting suits both")
                else:
                    floor = max(int(sc.flex_cons[k, t]) for k in group)
                    setter = max(group, key=lambda k: sc.flex_cons[k, t])
                    adopted = {k: min(int(sc.beh_cons[k, t]), floor) for k in group}
                    for i in group:
                        others = [j for j in group if j != i]
                        limit = f"{sid(i)}'s firm limit on '{topic.label}' is '{lv[c.acc[i, t]]}'"
                        if topic.aggregate == "sum" and len(group) == 3:
                            pm = np.array(topic.per_month, float)
                            level = min(int(np.searchsorted(pm, sum(pm[adopted[j]] for j in others))), len(pm) - 1)
                            if level > c.acc[i, t]:
                                found.append(f"{limit}; together {' and '.join(map(sid, others))} come to "
                                             f"at least '{lv[level]}'")
                            continue
                        for j in others:
                            if adopted[j] > c.acc[i, t]:
                                why = (f"can go no lower than '{lv[adopted[j]]}'{missing(j)}" if j == setter
                                       or adopted[j] == sc.flex_cons[j, t] else
                                       f"would stay at '{lv[adopted[j]]}' because {sid(setter)} can go no "
                                       f"lower than '{lv[floor]}'")
                                found.append(f"{limit}; {sid(j)} {why}")
            out += found or [text]
        return out

    def _check(self, edit) -> tuple[dict, list[tuple[str, tuple]]]:
        """Validate an edit given in warden ids. Returns (result, changes) where
        ``changes`` = [(room key, new group)] to apply if allowed."""
        if not isinstance(edit, (list, tuple)) or len(edit) != 3 or edit[0] not in ("swap", "move"):
            raise ApiError(400, "edit must be ['swap', a, b] or ['move', a, room_id]")
        self._require_draft()
        keys = self._keys()
        where = self._where()
        kind, a_id = edit[0], edit[1]
        a = self._student(a_id)

        def result(allowed, reasons, delta=None, changes=()):
            # validate_edit fills deltas room by room and stops at the first infeasible
            # room, so a blocked edit carries partial deltas: don't show them.
            delta = delta if allowed else {}
            return ({"allowed": allowed, "reasons": reasons,
                     "burden_delta": {self._sid(s): d for s, d in delta.items()},
                     "edit": list(edit)}, list(changes))

        if kind == "swap":
            b = self._student(edit[2])
            if a not in where or b not in where:
                missing = a_id if a not in where else edit[2]
                return result(False, [f"{missing} is not placed; use a move into a room with a free bed"])
            touched = [where[a], where[b]]
            op = ("swap", a, b)
        else:
            target = self._entry(edit[2])
            if a in where and where[a] == target.key:
                return result(False, [f"{a_id} is already in {target.key}"])
            if len(target.group) >= target.capacity:
                return result(False, [f"{target.key} is full ({len(target.group)} of "
                                      f"{target.capacity} beds); swap with someone instead"])
            touched = [target.key] + ([where[a]] if a in where else [])
            op = ("move", a, keys.index(target.key))
        locked = [k for k in touched if self.entries[k].locked]
        if locked:
            return result(False, [f"{k} is locked; unlock it first" for k in locked])

        if a in where:
            chk = validate_edit(self.scorer, self._groups(), op)
            # The engine names rooms by their position in the list; translate to room numbers.
            reasons = [re.sub(r"\broom (\d+)\b", lambda m: keys[int(m.group(1))], r) for r in chk.reasons]
            if not chk.allowed:
                # Re-explain infeasible rooms with names attached, keyed by room number.
                reasons = [r for r in reasons if not r.startswith("'")]
                for key, g in self._proposed(op, where).items():
                    if len(g) in (2, 3) and not self.scorer.score(np.array([g])).feasible[0]:
                        reasons += [f"{key}: {r}" for r in self._attribute(_blockers(self.scorer, g), g)]
            changes = [(k, chk.new_groups[keys.index(k)]) for k in touched] if chk.allowed else []
            delta = self._deltas(touched, changes)
            if chk.allowed:
                worse = [self._sid(x) for x, d in delta.items() if d > 0]
                reasons = [r for r in reasons if not r.startswith("OK")] + \
                    ["OK" + (f"; adds burden for {', '.join(worse)}" if worse else "")]
            return result(chk.allowed, reasons, delta, changes)

        # Placing a student from the exception queue: the engine's validate_edit only
        # handles students who are already in a room, so score the new room directly.
        target = self.entries[touched[0]]
        g_new = tuple(sorted(target.group + (a,)))
        s_new = self.scorer.score(np.array([g_new]))
        if not s_new.feasible[0]:
            return result(False, [f"{target.key}: {r}" for r in
                                  self._attribute(_blockers(self.scorer, g_new), g_new)])
        old = self._room_scores(target.group)["burden"]
        delta = {s: round(float(b - old.get(self._sid(s), 0.0)), 1) for s, b in zip(g_new, s_new.burden[0])}
        reasons = [f"{target.key}: only works if unknown answers are benign — needs follow-up"] \
            if s_new.review[0] else []
        worse = [self._sid(s) for s, d in delta.items() if d > 0 and s != a]
        reasons.append("OK" + (f"; adds burden for {', '.join(worse)}" if worse else ""))
        return result(True, reasons, delta, [(target.key, g_new)])

    def validate(self, edit) -> dict:
        with self.lock:
            t0 = time.perf_counter()
            out, _ = self._check(edit)
            out["ms"] = round(1000 * (time.perf_counter() - t0), 1)
            return out

    def apply(self, edit, reason_code: str, note: str = "", version: int | None = None) -> dict:
        if reason_code not in REASON_CODES:
            raise ApiError(400, f"reason_code must be one of {', '.join(REASON_CODES)}")
        with self.lock:
            if version is not None and version != self.version:
                raise ApiError(409, "the draft changed since this edit was checked; check it again",
                               version=self.version)
            out, changes = self._check(edit)
            if not out["allowed"]:
                raise ApiError(409, "edit is blocked: " + "; ".join(out["reasons"]), check=out)
            for key, g in changes:
                e = self.entries[key]
                e.group, e.edited = tuple(g), True
            for key in [k for k, e in self.entries.items() if not e.group]:
                del self.entries[key]
            self._bump()
            self._event("apply_edit", {"edit": list(edit), "reason_code": reason_code, "note": note,
                                       "burden_delta": out["burden_delta"], "rooms": [k for k, _ in changes],
                                       "version": self.version})
            return dict(out, version=self.version)

    def set_lock(self, key: str, locked: bool) -> dict:
        with self.lock:
            self._require_draft()
            e = self._entry(key)
            e.locked = bool(locked)
            self._event("lock" if locked else "unlock", {"room_id": key, "members":
                                                          [self._sid(s) for s in e.group]})
            return {"room_id": key, "locked": e.locked}

    def assign(self, key: str, room_number: str) -> dict:
        """Manual mode: put a provisional group into a real room."""
        with self.lock:
            self._require_draft()
            e = self._entry(key)
            room = self.room_by_id.get(room_number)
            if room is None or not room.eligible:
                raise ApiError(400, f"unknown or ineligible room '{room_number}'")
            if any(x.room_number == room_number for x in self.entries.values() if x is not e):
                raise ApiError(409, f"{room_number} is already assigned")
            if room.capacity < len(e.group):
                raise ApiError(409, f"{room_number} has {room.capacity} beds; this group needs {len(e.group)}")
            e.room_number, e.capacity = room_number, room.capacity
            self._bump()
            self._event("assign_room", {"room_id": key, "room_number": room_number})
            return {"room_id": key, "room_number": room_number, "version": self.version}

    def rerun(self) -> dict:
        """Rerun with locked rooms fixed and the current draft as ``previous`` (§7.4)."""
        with self.lock:
            self._require_draft()
            locked = [e for e in self.entries.values() if e.locked]
            # A locked room may hold fewer students than beds after a manual move; the
            # solver counts rooms by size, so present it with its occupied size.
            held = {e.room_number for e in locked if e.room_number}
            rooms = [Room(e.room_number, len(e.group)) for e in locked if e.room_number]
            rooms += [r for r in self.rooms if r.room_id not in held]
            before = {e.group: e for e in self.entries.values()}
            t0 = time.perf_counter()
            job = run_job(self.cohort, rooms, mode=self.mode, locked=[e.group for e in locked],
                          previous=list(before), time_limit=self.time_limit, workers=1)
            self._adopt(job, self.mode, before)
            after = set(e.group for e in self.entries.values())
            changed = sorted(k for k, e in self.entries.items() if e.group not in before)
            old_where = {s: e.key for e in before.values() for s in e.group}
            moved = sorted(self._sid(s) for k, e in self.entries.items() for s in e.group
                           if old_where.get(s) != k)
            out = {"version": self.version, "rooms_changed": len(changed), "changed_rooms": changed,
                   "rooms_kept": len(after & set(before)), "students_moved": moved,
                   "locked_kept": all(e.group in after for e in locked),
                   "seconds": round(time.perf_counter() - t0, 2), "unplaced": len(self.reasons)}
            self._event("rerun", out)
            return out

    def swaps(self, requesters, volunteers=()) -> dict:
        with self.lock:
            self._require_draft()
            where = self._where()
            req = [self._student(s) for s in requesters]
            vol = [self._student(s) for s in volunteers]
            skipped = sorted(self._sid(s) for s in req + vol
                             if s not in where or self.entries[where[s]].locked)
            # Locked rooms are off limits: keep their members out of the pool.
            req = [s for s in req if s in where and not self.entries[where[s]].locked]
            vol = [s for s in vol if s in where and not self.entries[where[s]].locked]
            keys = self._keys()
            exchanges = swap_exchange(self.scorer, self._groups(), req, vol) if req else []
            self.proposals = (self.version, exchanges)
            reqset = set(req)
            out = []
            for i, ex in enumerate(exchanges):
                L = len(ex.movers)
                steps = [{"student": self._sid(s), "from_room": keys[ex.rooms[k]],
                          "to_room": keys[ex.rooms[(k + 1) % L]], "requested": s in reqset}
                         for k, s in enumerate(ex.movers)]
                out.append({"index": i, "cycle": steps,
                            "gains": {self._sid(s): round(g, 1) for s, g in ex.gain.items()},
                            "total_gain": round(sum(ex.gain.values()), 1),
                            "requesters_helped": sum(s in reqset for s in ex.movers),
                            "new_rooms": {k: [self._sid(s) for s in g]
                                          for k, g in self._cycle_groups(ex.movers).items()}})
            self._event("propose_swaps", {"requesters": list(requesters), "volunteers": list(volunteers),
                                          "proposed": len(out)})
            return {"version": self.version, "proposals": out, "skipped": skipped}

    def apply_swaps(self, indices) -> dict:
        with self.lock:
            self._require_draft()
            if not self.proposals or self.proposals[0] != self.version:
                raise ApiError(409, "no current swap proposals: find swaps again")
            exchanges = self.proposals[1]
            try:
                chosen = [exchanges[int(i)] for i in indices]
            except (IndexError, ValueError, TypeError):
                raise ApiError(400, "indices must refer to proposed swaps") from None
            keys = self._keys()
            changes = [self._cycle_groups(ex.movers) for ex in chosen]
            for change in changes:
                for k, g in change.items():
                    self.entries[k].group, self.entries[k].edited = g, True
            self._bump()
            for ex in chosen:
                self._event("apply_swap", {"movers": [self._sid(s) for s in ex.movers],
                                           "rooms": [keys[r] for r in ex.rooms],
                                           "reason_code": "student_request", "version": self.version})
            return {"applied": len(chosen), "version": self.version}

    def _cycle_groups(self, movers) -> dict[str, tuple[int, ...]]:
        """New groups for a swap cycle: student k takes the bed of student k+1.

        Built here rather than with ``ops.apply_exchanges``, which pairs
        ``Exchange.new_rooms[k]`` (the room of ``movers[k+1]``) with ``rooms[k]``: the
        groups come out right but on the wrong doors, so the roommates who stay would be
        the ones asked to move.
        """
        where = self._where()
        out = {}
        for k, s in enumerate(movers):
            target = movers[(k + 1) % len(movers)]
            key = where[target]
            out[key] = tuple(sorted(s if x == target else x for x in self.entries[key].group))
        return out

    def _rows(self) -> list[tuple[str, str]]:
        return sorted((e.room_number or e.key, self._sid(s))
                      for e in self.entries.values() for s in e.group)

    def approve(self) -> dict:
        with self.lock:
            self._require_draft()
            ents = list(self.entries.values())
            placed = [s for e in ents for s in e.group]
            numbers = [e.room_number for e in ents]
            infeasible = [e.key for e in ents if not self._room_scores(e.group)["feasible"]]
            checks = [
                {"check": "Every room within capacity",
                 "ok": all(len(e.group) <= e.capacity for e in ents),
                 "detail": [e.key for e in ents if len(e.group) > e.capacity]},
                {"check": "No room with a single student",
                 "ok": all(len(e.group) >= 2 for e in ents),
                 "detail": [e.key for e in ents if len(e.group) < 2]},
                {"check": "No student placed twice", "ok": len(placed) == len(set(placed)), "detail": []},
                {"check": "Every group has its own room number",
                 "ok": all(numbers) and len(set(numbers)) == len(numbers)
                 and all(n in self.room_by_id for n in numbers),
                 "detail": [e.key for e in ents if not e.room_number]},
                {"check": "Every room feasible (no firm limit crossed)", "ok": not infeasible,
                 "detail": infeasible},
            ]
            ok = all(ch["ok"] for ch in checks)
            out = {"approved": ok, "checks": checks,
                   "open_exceptions": self.cohort.n - len(set(placed))}
            if ok:
                csv_text = self.export_csv()
                self.approval = {"ts": _now(), "by": "warden", "version": self.version,
                                 "placed": len(placed), "rooms": len(ents),
                                 "sha256": hashlib.sha256(csv_text.encode()).hexdigest()}
                out["approval"] = self.approval
            self._event("approve" if ok else "approve_failed",
                        {"checks": [{k: ch[k] for k in ("check", "ok")} for ch in checks],
                         "version": self.version})
            return out

    def export_csv(self) -> str:
        with self.lock:
            return "room_id,student_id\n" + "".join(f"{r},{s}\n" for r, s in self._rows())


# --------------------------------------------------------------------------- HTTP

def make_handler(hostel: Hostel, static_dir: Path = STATIC_DIR):
    static_dir = static_dir.resolve()

    class Handler(BaseHTTPRequestHandler):
        server_version = "TrachWarden/0.1"

        def log_message(self, fmt, *args):   # keep test and console output quiet
            pass

        def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, obj):
            self._send(status, json.dumps(obj).encode(), "application/json; charset=utf-8")

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if not n:
                return {}
            try:
                data = json.loads(self.rfile.read(n))
            except json.JSONDecodeError:
                raise ApiError(400, "request body is not valid JSON") from None
            if not isinstance(data, dict):
                raise ApiError(400, "request body must be a JSON object")
            return data

        def _dispatch(self, method: str):
            path = unquote(urlparse(self.path).path)
            try:
                if path.startswith("/api/"):
                    return self._api(method, path)
                if method != "GET":
                    raise ApiError(405, "method not allowed")
                return self._static(path)
            except ApiError as e:
                self._json(e.status, {"error": e.message, **e.extra})
            except Exception as e:  # noqa: BLE001 - surface as JSON, never a dropped socket
                self._json(500, {"error": f"{type(e).__name__}: {e}"})

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

        def _api(self, method: str, path: str):
            h = hostel
            if method == "GET":
                if path == "/api/state":
                    return self._json(200, h.state())
                if path.startswith("/api/room/"):
                    return self._json(200, h.room(path[len("/api/room/"):]))
                if path == "/api/events":
                    with h.lock:
                        return self._json(200, {"events": list(h.events)})
                if path == "/api/export.csv":
                    h._require_draft(editable=False)
                    approved = "yes" if h.approval else "no"
                    return self._send(200, h.export_csv().encode(), "text/csv; charset=utf-8",
                                      {"Content-Disposition": 'attachment; filename="rooms.csv"',
                                       "X-Trach-Approved": approved})
                raise ApiError(404, f"no such endpoint: GET {path}")
            body = self._body()
            routes = {
                "/api/run": lambda: h.run(body.get("mode", "automatic")),
                "/api/validate": lambda: h.validate(body.get("edit")),
                "/api/apply": lambda: h.apply(body.get("edit"), body.get("reason_code"),
                                              body.get("note", ""), body.get("version")),
                "/api/lock": lambda: h.set_lock(body.get("room_id"), body.get("locked", True)),
                "/api/rerun": h.rerun,
                "/api/assign": lambda: h.assign(body.get("room_id"), body.get("room_number")),
                "/api/swaps": lambda: h.swaps(body.get("requesters", []), body.get("volunteers", [])),
                "/api/swaps/apply": lambda: h.apply_swaps(body.get("indices", [])),
                "/api/approve": h.approve,
            }
            if path not in routes:
                raise ApiError(404, f"no such endpoint: POST {path}")
            return self._json(200, routes[path]())

        def _static(self, path: str):
            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            f = (static_dir / rel).resolve()
            if static_dir not in f.parents or not f.is_file():
                raise ApiError(404, "not found")
            ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype.endswith("javascript"):
                ctype += "; charset=utf-8"
            self._send(200, f.read_bytes(), ctype)

    return Handler


def serve(hostel: Hostel, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    """Create (not start) the server; ``port=0`` picks a free port."""
    srv = ThreadingHTTPServer((host, port), make_handler(hostel))
    srv.daemon_threads = True
    return srv


def main(argv=None):
    ap = argparse.ArgumentParser(description="Trach warden console (prototype, fictional students)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--students", type=int, default=200)
    ap.add_argument("--seed", type=int, default=3)
    ap.add_argument("--no-demo-cases", action="store_true",
                    help="do not append the two constructed edge-case students")
    ap.add_argument("--run", action="store_true", help="run a placement job at start-up")
    args = ap.parse_args(argv)
    hostel = Hostel(args.students, args.seed, demo_cases=not args.no_demo_cases)
    if args.run:
        hostel.run("automatic")
    srv = serve(hostel, args.host, args.port)
    print(f"Trach warden console: http://{args.host}:{srv.server_address[1]}/  "
          f"({hostel.cohort.n} fictional students)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
