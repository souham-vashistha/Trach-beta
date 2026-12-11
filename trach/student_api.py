"""Student survey API: a small JSON-over-HTTP server that runs the survey engine (prototype).

Standard library only (``http.server`` + ``json``), like the warden console
(``trach.api``). Sessions live in memory, keyed by an opaque random token; nothing
is persisted. The only identifier a student may give is a (fictional) roll number,
and even that is optional. No names, phone numbers or e-mail addresses (§13.2).

This module is a thin adapter around ``trach.instrument.adaptive.Session``. It adds
what a real screen needs and the engine does not own:

  * consent, the under-18 guardian step (a stub) and the non-survey route (§13.1);
  * a JSON rendering of every item, with the scene line and an honest time estimate;
  * input validation with human messages (the engine raises developer messages);
  * "back" (undo the last answer by deterministic replay) and "edit from summary"
    (re-open an earlier item; the engine re-runs its checks when it is answered);
  * a progress-only "chapter" (the day-in-the-hostel frame). Chapters depend only on
    how far the student is, never on what they answered.

    python -m trach.student_api --port 8766            # then open http://localhost:8766/

Endpoints (JSON)::

    POST /api/session                  {roll_number?}  -> token + intro + consent step
    POST /api/session/<t>/consent      {agree: bool, adult: bool}
    GET  /api/session/<t>/next         the screen to show now (or {done: true})
    POST /api/session/<t>/answer       {item_id, value}  -> the next screen
    POST /api/session/<t>/back         undo the last answer -> that screen again
    GET  /api/session/<t>/summary      "here's what we understood", each line editable
    POST /api/session/<t>/edit         {field_id} re-opens that line's item | {cancel: true}
    POST /api/session/<t>/submit       final responses -> confirmation with dates

Answer values (JSON)::

    behaviour        level index (int) or null for "Not sure"
    tolerance        [fine_up_to, ok_up_to] (ruler) or 1..3 (fan / AC) or null
    firm_resolve     list of topic keys to keep as firm limits (at most the budget)
    bws              [most_key, least_key]
    flex             level index (int) or null
    confirm          "keep" or "edit:<item_id>"
    sociability      int; conflict_style int or null; interests list of keys
"""
from __future__ import annotations

import argparse
import json
import math
import mimetypes
import random
import re
import secrets
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

import numpy as np

from .instrument.adaptive import (FIRM_BUDGET, KEYS, CohortPriors, Responses, RunningPriors, Session,
                                  _is_firm)
from .instrument.items import (CONTENT, INSTRUMENT_VERSION, INTERESTS, INTRO, NOT_SURE, SECONDS, Item,
                               flex_item)
from .instrument.profile import summary_fields
from .model import INTENSITY, N_LEVELS, TOPIC_INDEX, TOPICS, UNKNOWN

STATIC_DIR = Path(__file__).resolve().parent.parent / "web" / "student"
COLLEGE_NAME = "Godavari Hostel, Block B"     # fictional, same hostel as the warden console
ROLL_RE = re.compile(r"^[A-Za-z0-9-]{3,20}$")
TOKEN_RE = r"[A-Za-z0-9_-]{16,64}"

# Flexibility screens per student before behaviour is known: the measured mean on
# simulated respondents (~4.9 with TAU_QUANTILE = 0). Used as a fixed expectation while
# the student is still answering behaviour items, so the time estimate does not drop
# the moment someone reports a quieter habit (that would reward under-reporting).
EXPECTED_FLEX = 5
EXPECTED_TIEBREAK = 1
SUMMARY_SECONDS = 30.0

# Progress-only chapters (the "day in the hostel"). Index = engine phase.
CHAPTERS = (
    {"id": "morning", "title": "Your usual week", "unlock": "bed"},
    {"id": "afternoon", "title": "What you can live with", "unlock": "desk"},
    {"id": "evening", "title": "What bothers you most", "unlock": "shelf"},
    {"id": "night", "title": "Promises, and a bit about you", "unlock": "key"},
)

CONSENT = {
    "how_used": [
        "Your answers are used for one thing: suggesting who shares a room, so that the "
        "room can agree on house rules everyone can live with.",
        "The warden sees your answers and makes the final decision. A computer only drafts.",
        "After you're placed, your roommates see the room agreement. That includes any "
        "change you say you could make (for example, lights off earlier).",
        "You never get a score or a personality type, and nobody else does either.",
        "We don't ask your name, religion, caste, region or health. If you have a medical "
        "or other need, the hostel office handles it separately.",
        "Your answers are deleted three months after the first semester ends.",
    ],
    "honesty": INTRO,
    "agree_label": "I've read this and I'm happy for my answers to be used this way",
    "age_question": "Are you 18 or older?",
    "guardian_note": ("Because you're under 18, a parent or guardian also needs to agree. The "
                      "hostel office will contact them using the details the college already has. "
                      "You can fill in the survey now; your answers are only used for matching "
                      "once they've agreed."),
    "guardian_stub": "STUB: guardian consent is recorded as pending; no message is sent.",
    "opt_out": ("Prefer not to do the survey? That's fine. The hostel will place you the usual "
                "way, and nothing counts against you."),
}


class ApiError(Exception):
    def __init__(self, status: int, message: str, **extra):
        super().__init__(message)
        self.status, self.message, self.extra = status, message, extra


@dataclass(frozen=True)
class IntakeCalendar:
    """What happens after the survey (fictional dates; a real college supplies them)."""

    survey_closes: date
    rooms_published: date
    move_in: date
    check_in: date

    @classmethod
    def starting(cls, today: date) -> "IntakeCalendar":
        move_in = today + timedelta(days=21)
        return cls(today + timedelta(days=7), today + timedelta(days=14), move_in,
                   move_in + timedelta(days=14))

    def steps(self) -> list[dict]:
        f = lambda d: {"iso": d.isoformat(), "label": f"{d.day} {d:%b}"}  # noqa: E731
        return [
            {"date": f(self.survey_closes), "title": "Survey closes",
             "text": "Everyone's answers are in. Until then, the hostel office can reopen yours if "
                     "something changes."},
            {"date": f(self.rooms_published), "title": "Rooms announced",
             "text": "The warden checks every room the computer drafts, then publishes the list. "
                     "You'll see your room number and your roommates' first names."},
            {"date": f(self.move_in), "title": "Move-in",
             "text": "Your room gets a draft agreement built from everyone's answers. You sit "
                     "down together and change it until it works for all of you."},
            {"date": f(self.check_in), "title": "Two-week check-in",
             "text": "A short private check-in about how the room is going. If something isn't "
                     "working, the room can re-agree its rules, or you can ask for a swap."},
        ]


@dataclass
class StudentSession:
    token: str
    seed: int
    priors: CohortPriors
    roll_number: str | None
    created: str
    session: Session
    consent: dict | None = None
    opted_out: bool = False
    reopened: str | None = None                 # item id re-opened from the summary
    followup: str | None = None                 # flex item to re-ask after a behaviour change
    last_values: dict = field(default_factory=dict)   # item id -> last JSON value given
    submitted: dict | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _tidy(text: str) -> str:
    """Display typography only: the engine writes ' - ' where print would use a dash."""
    return text.replace(" - ", " – ")


# ---------------------------------------------------------------- engine <-> JSON

def phase(s: Session) -> int:
    """0..3 = chapter in progress, 4 = done. Depends on progress only, never on answer values."""
    if any(k not in s.beh for k in KEYS):
        return 0
    if any(k not in s.tol and not (not INTENSITY[t] and s.beh[k] == UNKNOWN) for t, k in enumerate(KEYS)):
        return 1
    if len(s.firm_topics()) > s.firm_budget:
        return 1
    if not s.bws_done:
        return 2
    return 3 if not s.complete else 4


def chapter_fraction(s: Session, ph: int) -> float:
    """How far through the current chapter (for the day track). Progress only."""
    if ph == 0:
        done, total = len(s.beh), len(KEYS)
    elif ph == 1:
        need = [k for t, k in enumerate(KEYS) if INTENSITY[t] or s.beh[k] != UNKNOWN]
        done, total = sum(k in s.tol for k in need), len(need) + 1
    elif ph == 2:
        done = sum(c is not None for c in s.bws_core) + len(s.bws_extra)
        total = len(s.bws_core) + EXPECTED_TIEBREAK
    elif ph == 3:
        rel = [k for t, k in enumerate(KEYS) if s.flex_relevant(t)]
        done = sum(k in s.flex for k in rel) + (s.sociability is not None) + s.conflict_answered \
            + (s.interests is not None)
        total = len(rel) + 3
    else:
        return 1.0
    return round(min(done / total, 0.95), 3) if total else 0.0


def remaining_seconds(s: Session) -> float:
    """Estimated seconds left, from the engine's own per-screen estimates (items.SECONDS)."""
    rem = SUMMARY_SECONDS
    beh_missing = [k for k in KEYS if k not in s.beh]
    rem += len(beh_missing) * SECONDS["behaviour"]
    for t, k in enumerate(KEYS):
        if k in s.tol:
            continue
        if INTENSITY[t]:
            rem += SECONDS["tolerance"]
        elif s.beh.get(k, 0) != UNKNOWN:
            rem += SECONDS["tolerance_shared"]
    if len(s.firm_topics()) > s.firm_budget:
        rem += SECONDS["firm_resolve"]
    rem += sum(c is None for c in s.bws_core) * SECONDS["bws"]
    if not s.bws_done:
        rem += min(EXPECTED_TIEBREAK, s.max_tiebreak - len(s.bws_extra)) * SECONDS["bws"]
    if beh_missing:
        rem += EXPECTED_FLEX * SECONDS["flex"]
    else:
        rem += sum(s.flex_relevant(t) and k not in s.flex for t, k in enumerate(KEYS)) * SECONDS["flex"]
    rem += (s.sociability is None) * SECONDS["sociability"]
    rem += (not s.conflict_answered) * SECONDS["conflict_style"]
    rem += (s.interests is None) * SECONDS["interests"]
    cur = s.next_item()
    rem += sum(p.kind == "confirm" for p in s.pending) * SECONDS["confirm"]
    if cur is not None and cur.kind == "confirm":
        rem += SECONDS["confirm"]
    return rem


def progress(s: Session) -> dict:
    left = remaining_seconds(s)
    done = s.seconds
    frac = done / (done + left) if done + left else 1.0
    return {"fraction": round(frac, 3), "seconds_left": round(left),
            "minutes_left": max(1, math.ceil(left / 60)), "screens_answered": s.n_items}


def _topic_label(key: str) -> str:
    return TOPICS[TOPIC_INDEX[key]].label


def render_item(item: Item, s: Session, prev=None, has_prev: bool = False, editing: bool = False) -> dict:
    """JSON for one screen. Every value a client needs to answer is in here."""
    out = {"id": item.id, "kind": item.kind, "prompt": _tidy(item.prompt), "topic": item.topic,
           "topic_label": _topic_label(item.topic) if item.topic else None,
           "scene": _tidy(CONTENT[item.topic].scene) if item.topic else "",
           "not_sure": None, "options": [], "editing": editing,
           "previous": prev if has_prev else None, "has_previous": has_prev}
    opts = [o for o in item.options if o.value is not NOT_SURE]
    ns = [o for o in item.options if o.value is NOT_SURE]
    if ns:
        out["not_sure"] = {"value": None, "label": ns[0].label}
    k = item.kind
    if k == "tolerance" and item.meta.get("input") == "two_handle_ruler":
        L = len(opts) - 1
        out.update(input="ruler", levels=[o.label for o in opts], handles=list(item.meta["handles"]),
                   bands=list(item.meta["bands"]), start=[None, L], no_limit=L, firm_budget=s.firm_budget,
                   firm_elsewhere=[_topic_label(x) for x in s.firm_topics() if x != item.topic])
    elif k == "bws":
        out.update(input="bws", options=[{"value": o.value, "label": o.label} for o in opts])
    elif k == "firm_resolve":
        out.update(input="pick_up_to", budget=item.meta["budget"],
                   options=[{"value": o.value, "label": o.label} for o in opts])
    elif k == "interests":
        out.update(input="multi", options=[{"value": o.value, "label": o.label} for o in opts])
    else:
        out["input"] = "single"
        rendered = []
        for o in opts:
            r = {"value": o.value, "label": _tidy(o.label)}
            if k == "tolerance":   # fan / AC: say which choices spend a firm limit
                t = TOPIC_INDEX[item.topic]
                L = int(N_LEVELS[t] - 1)
                acc = L if o.value >= 3 else int(o.value)
                r["firm"] = bool(_is_firm(t, s.beh.get(item.topic, UNKNOWN), acc))
            rendered.append(r)
        out["options"] = rendered
        if k == "flex":
            out.update(own_level=item.meta["behaviour"], norm_level=item.meta["norm"])
        if k == "confirm":
            out["check"] = item.meta["check"]
    if k == "tolerance" and item.meta.get("input") != "two_handle_ruler":
        out["firm_budget"] = s.firm_budget
    return out


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def parse_value(item: Item, value):
    """JSON value -> engine value, or ApiError(400) with a message a student can act on."""
    k = item.kind
    allowed = {o.value for o in item.options}
    not_sure_ok = NOT_SURE in allowed
    if value is None:
        if not_sure_ok:
            return NOT_SURE
        raise ApiError(400, "Please choose one of the options to carry on.")
    if k == "tolerance" and item.meta.get("input") == "two_handle_ruler":
        L = len(item.options) - 2
        if not (isinstance(value, list) and len(value) == 2 and all(_is_int(v) for v in value)):
            raise ApiError(400, "Tap the last level that's fine for you, then tap Next.")
        p, a = value
        if not (0 <= p <= L and 0 <= a <= L):
            raise ApiError(400, "That's off the end of the scale. Move the handles and try again.")
        if p > a:
            raise ApiError(400, "'Fine up to' has to be at or before 'OK up to'. Move a handle and try again.")
        return (p, a)
    if k == "bws":
        if isinstance(value, dict):
            value = [value.get("most"), value.get("least")]
        block = item.meta["block"]
        if not (isinstance(value, list) and len(value) == 2):
            raise ApiError(400, "Pick one card that would bother you most and one that would bother you least.")
        most, least = value
        if most not in block or least not in block:
            raise ApiError(400, "Pick from the four cards on this screen.")
        if most == least:
            raise ApiError(400, "'Most' and 'least' need to be two different cards.")
        return (most, least)
    if k == "firm_resolve":
        firm, budget = item.meta["firm"], item.meta["budget"]
        if not (isinstance(value, list) and all(isinstance(v, str) for v in value)):
            raise ApiError(400, f"Choose up to {budget} topics to keep as firm limits.")
        if len(set(value)) != len(value) or not set(value) <= set(firm):
            raise ApiError(400, "Choose from the topics listed on this screen.")
        if len(value) > budget:
            raise ApiError(400, f"You can keep up to {budget}. Untick one to carry on.")
        return tuple(value)
    if k == "interests":
        if not (isinstance(value, list) and all(isinstance(v, str) for v in value)):
            raise ApiError(400, "Pick any topics you like, or none.")
        bad = set(value) - set(INTERESTS)
        if bad or len(set(value)) != len(value):
            raise ApiError(400, "Pick from the topics listed on this screen.")
        return tuple(value)
    # single choice: behaviour, fan/AC tolerance, flex, confirm, sociability, conflict style
    if not isinstance(value, (int, str)) or isinstance(value, bool) or value not in allowed:
        raise ApiError(400, "Please choose one of the options to carry on.")
    return value


def _jsonable(v):
    if isinstance(v, tuple):
        return [_jsonable(x) for x in v]
    if isinstance(v, (np.integer,)):
        return int(v)
    return v


def responses_json(r: Responses) -> dict:
    """Engine responses as JSON, per topic (the record the placement job reads)."""
    topics = {}
    for t, k in enumerate(KEYS):
        topics[k] = {"behaviour": int(r.behaviour[t]), "flex": int(r.flex[t]), "pref": int(r.pref[t]),
                     "acc": int(r.acc[t]), "weight": int(r.weight[t]), "flex_asked": bool(r.flex_asked[t]),
                     "pref_answered": bool(r.pref_answered[t])}
    return {"topics": topics, "sociability": int(r.sociability), "conflict_style": int(r.conflict_style),
            "interests": [x for i, x in enumerate(INTERESTS) if int(r.interests) >> i & 1],
            "interests_mask": int(r.interests), "bws_order": [KEYS[int(t)] for t in r.bws_order],
            "flags": list(r.flags), "n_items": int(r.n_items), "seconds": float(r.seconds),
            "taps": int(r.taps), "instrument_version": r.version}


# ---------------------------------------------------------------- service

class SurveyService:
    """All student sessions of one intake, in memory."""

    def __init__(self, seed: int = 7, calendar: IntakeCalendar | None = None,
                 priors: RunningPriors | None = None, college: str = COLLEGE_NAME):
        self.lock = threading.RLock()
        self.sessions: dict[str, StudentSession] = {}
        self.submitted: dict[str, dict] = {}
        self.priors = priors or RunningPriors()
        self.calendar = calendar or IntakeCalendar.starting(date.today())
        self.college = college
        self._seeds = random.Random(seed)      # per-session BWS relabelling seeds, reproducible

    # ------------------------------------------------------------ helpers

    def _get(self, token: str) -> StudentSession:
        st = self.sessions.get(token)
        if st is None:
            raise ApiError(404, "This survey link isn't valid any more. Open the link from your "
                                "college again to start.")
        return st

    def _require_consent(self, st: StudentSession) -> None:
        if st.opted_out:
            raise ApiError(409, "You chose the usual placement instead of the survey, so there's "
                                "nothing to answer.")
        if not st.consent:
            raise ApiError(409, "Please read how your answers are used and agree before starting.")

    def _require_open(self, st: StudentSession) -> None:
        self._require_consent(st)
        if st.submitted:
            raise ApiError(409, "Your answers are already sent. To change something, ask the "
                                "hostel office to reopen your survey.")

    def _item(self, st: StudentSession, item_id: str) -> Item:
        """An earlier item to show again. Flexibility options depend on the behaviour level, so
        that item is rebuilt from the current answers (the engine keeps the one first shown)."""
        s = st.session
        if item_id.startswith("flex:"):
            k = item_id[5:]
            return flex_item(k, s.beh[k], int(s.priors.tau[TOPIC_INDEX[k]]))
        return s.asked[item_id]

    def _current(self, st: StudentSession) -> Item | None:
        if st.reopened:
            return self._item(st, st.reopened)
        nxt = st.session.next_item()
        if st.followup and (nxt is None or nxt.kind != "confirm"):
            return self._item(st, st.followup)
        return nxt

    def _editing(self, st: StudentSession, item: Item | None) -> bool:
        return item is not None and item.id in (st.reopened, st.followup)

    def _screen(self, st: StudentSession) -> dict:
        s = st.session
        item = self._current(st)
        editing = self._editing(st, item)
        ph = 4 if editing else phase(s)
        out = {"token": st.token, "chapter": ph, "chapters": CHAPTERS, "progress": progress(s),
               "submitted": bool(st.submitted)}
        out["progress"]["chapter_fraction"] = chapter_fraction(s, ph)
        if editing:
            out["progress"]["fraction"] = 1.0
        if item is None:
            out.update(done=True, item=None, can_go_back=False)
            return out
        prev = st.last_values.get(item.id)
        has = item.id in st.last_values
        if item.kind == "flex" and has and prev is not None and prev > item.meta["behaviour"]:
            prev, has = None, False          # an old promise above the new level: ask afresh
        out.update(done=False, item=render_item(item, s, prev, has, editing=editing))
        out["can_go_back"] = bool(s.log) and not st.reopened
        return out

    # ------------------------------------------------------------ endpoints

    def start(self, roll_number=None) -> dict:
        if roll_number in ("", None):
            roll_number = None
        elif not (isinstance(roll_number, str) and ROLL_RE.match(roll_number)):
            raise ApiError(400, "A roll number is 3 to 20 letters, digits or dashes (for example "
                                "24ME0117). You can also leave it out.")
        with self.lock:
            token = secrets.token_urlsafe(18)
            seed = self._seeds.randrange(2**31)
            priors = self.priors.current()
            st = StudentSession(token, seed, priors, roll_number, _now(), Session(priors, seed=seed))
            self.sessions[token] = st
            minutes = math.ceil((remaining_seconds(st.session) + 20) / 60)
            return {"token": token, "college": self.college, "minutes": minutes,
                    "consent": CONSENT, "roll_number": roll_number,
                    "instrument_version": INSTRUMENT_VERSION, "chapters": CHAPTERS}

    def give_consent(self, token: str, agree, adult) -> dict:
        with self.lock:
            st = self._get(token)
            if st.submitted:
                raise ApiError(409, "Your answers are already sent.")
            if agree is False:
                st.opted_out, st.consent = True, None
                return {"opted_out": True, "message": CONSENT["opt_out"]}
            if agree is not True:
                raise ApiError(400, "Tick the box to agree, or choose the usual placement instead.")
            if not isinstance(adult, bool):
                raise ApiError(400, "Please tell us whether you're 18 or older.")
            st.opted_out = False
            st.consent = {"given_at": _now(), "adult": adult,
                          "guardian_consent": "not_needed" if adult else "pending",
                          "guardian_stub": None if adult else CONSENT["guardian_stub"]}
            out = {"consent": st.consent, **self._screen(st)}
            if not adult:
                out["guardian_note"] = CONSENT["guardian_note"]
            return out

    def next(self, token: str) -> dict:
        with self.lock:
            st = self._get(token)
            self._require_consent(st)
            return self._screen(st)

    def answer(self, token: str, item_id, value) -> dict:
        with self.lock:
            st = self._get(token)
            self._require_open(st)
            item = self._current(st)
            if item is None:
                raise ApiError(409, "You've answered everything. Check your summary and send it.")
            if item_id != item.id:
                raise ApiError(409, "That question isn't open any more. Here's where you are now.",
                               screen=self._screen(st))
            v = parse_value(item, value)
            s = st.session
            old, had_flex = s.beh.get(item.topic), item.topic in s.flex
            try:
                s.answer(item.id, v)
            except (ValueError, KeyError, TypeError) as e:     # engine guard; parse_value should catch first
                raise ApiError(400, "That answer didn't work. Please choose again.", detail=str(e)) from None
            st.last_values[item.id] = _jsonable(v) if v is not NOT_SURE else None
            if item.id == st.followup:
                st.followup = None
            st.reopened = None
            # The engine keeps an earlier promise when behaviour is changed upwards, so "I can't
            # change (23:30)" would silently become "I can move from 01:30 to 23:30". Ask again.
            if (item.kind == "behaviour" and had_flex and s.beh[item.topic] != old
                    and s.flex_relevant(TOPIC_INDEX[item.topic])):
                st.followup = f"flex:{item.topic}"
                st.last_values.pop(st.followup, None)     # its meaning changed with the level
            return self._screen(st)

    def back(self, token: str) -> dict:
        """Undo the last answer by replaying the rest (the engine is deterministic)."""
        with self.lock:
            st = self._get(token)
            self._require_open(st)
            if st.reopened:
                st.reopened = None
                return self._screen(st)
            st.followup = None
            log = st.session.log
            if not log:
                raise ApiError(400, "This is the first question, so there's nothing to go back to.")
            s = Session(st.priors, seed=st.seed)
            for iid, v in log[:-1]:
                s.next_item()
                s.answer(iid, v)
            st.session = s
            return self._screen(st)

    def summary(self, token: str) -> dict:
        with self.lock:
            st = self._get(token)
            self._require_consent(st)
            s = st.session
            if not s.complete or st.followup:
                raise ApiError(409, "There are a few questions left before your summary.")
            seen: dict[str, int] = {}
            fields = []
            for f in summary_fields(s):
                key = f.item_id or "none"
                n = seen[key] = seen.get(key, -1) + 1
                topic = f.item_id.split(":")[1] if f.item_id and ":" in f.item_id else None
                fields.append({"field_id": f"{key}#{n}", "item_id": f.item_id, "editable": f.item_id is not None,
                               "text": _tidy(f.text.strip()), "sub": f.text.startswith("  "),
                               "topic": topic, "topic_label": _topic_label(topic) if topic else None})
            return {"fields": fields, "submitted": bool(st.submitted), "roll_number": st.roll_number,
                    "consent": st.consent, "chapters": CHAPTERS, "chapter": 4}

    def edit(self, token: str, field_id=None, cancel: bool = False) -> dict:
        with self.lock:
            st = self._get(token)
            self._require_open(st)
            if cancel:
                st.reopened = None
                return self._screen(st)
            if not st.session.complete or st.followup:
                raise ApiError(409, "Finish the remaining questions first; then you can change any answer.")
            fields = {f["field_id"]: f for f in self.summary(token)["fields"]}
            f = fields.get(field_id)
            if f is None:
                raise ApiError(400, "That line isn't in your summary any more. Here's the latest version.")
            if not f["editable"]:
                raise ApiError(400, "This line comes from your 'bothers me most' choices, so it can't be "
                                    "changed on its own.")
            st.reopened = f["item_id"]
            return self._screen(st)

    def submit(self, token: str) -> dict:
        with self.lock:
            st = self._get(token)
            self._require_consent(st)
            if st.submitted:
                return self._confirmation(st)
            if st.reopened or st.followup:
                raise ApiError(409, "Finish changing that answer (or go back) before sending.")
            if not st.session.complete:
                raise ApiError(409, "There are a few questions left before you can send your answers.")
            r = st.session.responses()
            record = {"token": st.token, "roll_number": st.roll_number, "submitted_at": _now(),
                      "consent": dict(st.consent), "responses": responses_json(r), "seed": st.seed,
                      "usable_for_matching": st.consent["guardian_consent"] != "pending"}
            st.submitted = record
            self.submitted[st.token] = {**record, "engine": r}
            self.priors.add(r)
            return self._confirmation(st)

    def _confirmation(self, st: StudentSession) -> dict:
        rec = st.submitted
        out = {"submitted": True, "submitted_at": rec["submitted_at"], "roll_number": st.roll_number,
               "steps": self.calendar.steps(), "responses": rec["responses"],
               "guardian_consent": rec["consent"]["guardian_consent"]}
        if rec["consent"]["guardian_consent"] == "pending":
            out["guardian_note"] = ("Your answers are saved. They'll be used once your parent or guardian "
                                    "has agreed. The hostel office will contact them.")
        return out


# ---------------------------------------------------------------- HTTP

def make_handler(svc: SurveyService, static_dir: Path = STATIC_DIR):
    static_dir = static_dir.resolve()
    route = re.compile(rf"^/api/session/({TOKEN_RE})/(next|answer|back|summary|edit|submit|consent)$")

    class Handler(BaseHTTPRequestHandler):
        server_version = "TrachSurvey/0.1"

        def log_message(self, fmt, *args):
            pass

        def _send(self, status: int, body: bytes, ctype: str, cache: str = "no-store"):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, obj):
            self._send(status, json.dumps(obj).encode(), "application/json; charset=utf-8")

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 64_000:
                raise ApiError(413, "That request is too large.")
            if not n:
                return {}
            try:
                data = json.loads(self.rfile.read(n))
            except (json.JSONDecodeError, UnicodeDecodeError):
                raise ApiError(400, "Something went wrong sending your answer. Please try again.") from None
            if not isinstance(data, dict):
                raise ApiError(400, "Something went wrong sending your answer. Please try again.")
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
                self._json(500, {"error": "Something went wrong on our side. Your answers so far are "
                                          "saved; please try again.", "detail": f"{type(e).__name__}: {e}"})

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

        def _api(self, method: str, path: str):
            if path == "/api/session":
                if method != "POST":
                    raise ApiError(405, "method not allowed")
                return self._json(200, svc.start(self._body().get("roll_number")))
            m = route.match(path)
            if not m:
                raise ApiError(404, f"no such endpoint: {method} {path}")
            token, action = m.groups()
            if action in ("next", "summary"):
                if method != "GET":
                    raise ApiError(405, "method not allowed")
                return self._json(200, getattr(svc, action)(token))
            if method != "POST":
                raise ApiError(405, "method not allowed")
            b = self._body()
            if action == "answer":
                if "item_id" not in b or "value" not in b:
                    raise ApiError(400, "Please choose an answer first.")
                return self._json(200, svc.answer(token, b["item_id"], b["value"]))
            if action == "consent":
                return self._json(200, svc.give_consent(token, b.get("agree"), b.get("adult")))
            if action == "edit":
                return self._json(200, svc.edit(token, b.get("field_id"), bool(b.get("cancel"))))
            return self._json(200, getattr(svc, action)(token))     # back, submit

        def _static(self, path: str):
            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            f = (static_dir / rel).resolve()
            if static_dir not in f.parents or not f.is_file() or "screenshots" in f.parts:
                raise ApiError(404, "not found")
            ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype.endswith("javascript"):
                ctype += "; charset=utf-8"
            self._send(200, f.read_bytes(), ctype, "no-cache")

    return Handler


def serve(svc: SurveyService, host: str = "127.0.0.1", port: int = 8766) -> ThreadingHTTPServer:
    """Create (not start) the server; ``port=0`` picks a free port."""
    srv = ThreadingHTTPServer((host, port), make_handler(svc))
    srv.daemon_threads = True
    return srv


def main(argv=None):
    ap = argparse.ArgumentParser(description="Trach student survey (prototype, in-memory)")
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args(argv)
    svc = SurveyService(args.seed)
    srv = serve(svc, args.host, args.port)
    print(f"Trach student survey: http://{args.host}:{srv.server_address[1]}/")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
