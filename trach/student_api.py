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

from .instrument.adaptive import KEYS, CohortPriors, Responses, RunningPriors, Session, is_firm
from .instrument.items import CHAPTERS as STORY_CHAPTERS
from .instrument.items import INSTRUMENT_VERSION, INTERESTS, INTRO, INTRO_SECONDS, NOT_SURE, Item
from .instrument.profile import SUB_ROLES, summary_fields
from .model import N_LEVELS, TOPIC_INDEX, TOPICS, UNKNOWN

STATIC_DIR = Path(__file__).resolve().parent.parent / "web" / "student"
COLLEGE_NAME = "Godavari Hostel, Block B"     # fictional, same hostel as the warden console
ROLL_RE = re.compile(r"^[A-Za-z0-9-]{3,20}$")
TOKEN_RE = r"[A-Za-z0-9_-]{16,64}"

# Progress-only chapters: the day in the hostel (items.STORY), then bedtime. Each finished
# chapter adds one thing to the student's room. Index = Session.chapter()[0].
UNLOCKS = {"morning": "bed", "afternoon": "desk", "evening": "shelf", "night": "fan", "bedtime": "key"}
CHAPTERS = tuple({"id": c, "unlock": UNLOCKS[c]} for c in STORY_CHAPTERS)
DONE = len(CHAPTERS)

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
    last_values: dict = field(default_factory=dict)   # item id -> last JSON value given
    submitted: dict | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def progress(s: Session) -> dict:
    left = s.remaining_seconds()
    done = s.seconds
    frac = done / (done + left) if done + left else 1.0
    return {"fraction": round(frac, 3), "seconds_left": round(left),
            "minutes_left": max(1, math.ceil(left / 60)), "screens_answered": s.n_items}


def _topic_label(key: str) -> str:
    return TOPICS[TOPIC_INDEX[key]].label


def render_item(item: Item, s: Session, prev=None, has_prev: bool = False, editing: bool = False) -> dict:
    """JSON for one screen. Every value a client needs to answer is in here."""
    out = {"id": item.id, "kind": item.kind, "prompt": item.prompt, "topic": item.topic,
           "topic_label": _topic_label(item.topic) if item.topic else None,
           "scene": item.scene,                   # only on a topic's first screen (behaviour)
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
            r = {"value": o.value, "label": o.label}
            if k == "tolerance":   # fan / AC: say which choices spend a firm limit
                t = TOPIC_INDEX[item.topic]
                L = int(N_LEVELS[t] - 1)
                acc = L if o.value >= 3 else int(o.value)
                r["firm"] = bool(is_firm(t, s.beh.get(item.topic, UNKNOWN), acc))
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

    def _screen(self, st: StudentSession) -> dict:
        s = st.session
        item = s.next_item()
        editing = item is not None and (s.reopened or s.in_review)
        ch, frac = s.chapter()
        out = {"token": st.token, "chapter": DONE if editing else ch, "chapters": CHAPTERS,
               "progress": progress(s), "submitted": bool(st.submitted)}
        out["progress"]["chapter_fraction"] = 1.0 if editing else frac
        if editing:
            out["progress"]["fraction"] = 1.0
        if item is None:
            out.update(done=True, item=None, can_go_back=False)
            return out
        prev = st.last_values.get(item.id)
        has = item.id in st.last_values
        out.update(done=False, item=render_item(item, s, prev, has, editing=editing))
        out["can_go_back"] = bool(s.log) and not s.reopened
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
            minutes = math.ceil((st.session.remaining_seconds() + INTRO_SECONDS) / 60)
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
            s = st.session
            item = s.next_item()
            if item is None:
                raise ApiError(409, "You've answered everything. Check your summary and send it.")
            if item_id != item.id:
                raise ApiError(409, "That question isn't open any more. Here's where you are now.",
                               screen=self._screen(st))
            v = parse_value(item, value)
            old = s.beh.get(item.topic)
            try:
                s.answer(item.id, v)
            except (ValueError, KeyError, TypeError) as e:     # engine guard; parse_value should catch first
                raise ApiError(400, "That answer didn't work. Please choose again.", detail=str(e)) from None
            st.last_values[item.id] = _jsonable(v) if v is not NOT_SURE else None
            if item.kind == "behaviour" and s.beh[item.topic] != old:
                # the engine re-asks the promise for a changed habit; its old answer meant
                # something else, so don't pre-select it
                st.last_values.pop(f"flex:{item.topic}", None)
            return self._screen(st)

    def back(self, token: str) -> dict:
        """Undo the last answer by replaying the rest (the engine is deterministic)."""
        with self.lock:
            st = self._get(token)
            self._require_open(st)
            s = st.session
            if s.reopened:
                s.reopen(None)
                return self._screen(st)
            if not s.log:
                raise ApiError(400, "This is the first question, so there's nothing to go back to.")
            s.undo()
            return self._screen(st)

    def summary(self, token: str) -> dict:
        with self.lock:
            st = self._get(token)
            self._require_consent(st)
            s = st.session
            if not s.complete:
                raise ApiError(409, "There are a few questions left before your summary.")
            seen: dict[str, int] = {}
            fields = []
            for f in summary_fields(s):
                key = f.item_id or "none"
                n = seen[key] = seen.get(key, -1) + 1
                fields.append({"field_id": f"{key}#{n}", "item_id": f.item_id, "editable": f.item_id is not None,
                               "text": f.text, "role": f.role, "sub": f.role in SUB_ROLES,
                               "topic": f.topic, "label": f.label})
            return {"fields": fields, "submitted": bool(st.submitted), "roll_number": st.roll_number,
                    "consent": st.consent, "chapters": CHAPTERS, "chapter": DONE}

    def edit(self, token: str, field_id=None, cancel: bool = False) -> dict:
        with self.lock:
            st = self._get(token)
            self._require_open(st)
            s = st.session
            if cancel:
                s.reopen(None)
                return self._screen(st)
            if not s.complete and not s.reopened:
                raise ApiError(409, "Finish the remaining questions first; then you can change any answer.")
            fields = {f["field_id"]: f for f in self.summary(token)["fields"]} if s.complete else {}
            if s.reopened:          # switching from one reopened line to another
                s.reopen(None)
                fields = {f["field_id"]: f for f in self.summary(token)["fields"]}
            f = fields.get(field_id)
            if f is None:
                raise ApiError(400, "That line isn't in your summary any more. Here's the latest version.")
            if not f["editable"]:
                raise ApiError(400, "This line comes from your 'bothers me most' choices, so it can't be "
                                    "changed on its own.")
            try:
                s.reopen(f["item_id"])
            except KeyError:
                raise ApiError(400, "That line can't be changed right now. Here's the latest version.") from None
            return self._screen(st)

    def submit(self, token: str) -> dict:
        with self.lock:
            st = self._get(token)
            self._require_consent(st)
            if st.submitted:
                return self._confirmation(st)
            if st.session.reopened:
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
