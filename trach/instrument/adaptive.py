"""Deterministic survey session: which screen comes next, and what the answers mean.

Order (design §4.5): one day in the hostel, topic by topic (``items.STORY``)

    morning:   early_alarm
    afternoon: clutter, borrowing, food
    evening:   guests, in_room_audio
    night:     late_activity, fan_ac
        each topic: behaviour -> tolerance -> flexibility (only where it matters)
    [firm-limit resolution, after the last topic]
    bedtime:   best-worst screens (6, + up to 2 tie-breaks) -> sociability
               -> conflict style -> interests

with gentle confirm screens inserted right after the answer that triggers them.
The firm-limit resolution waits until every topic has been seen: resolving as soon as
a fourth limit appears would make the student give one up before meeting the topics
later in the day, so topics early in the story would keep their limits more often.

Editing: ``reopen(item_id)`` shows an earlier item again once the session is complete
(the completion summary); ``undo()`` takes back the last answer (a "back" button).
Both keep the session deterministic: undo replays the log.

Adaptive rules
  * Flexibility for topic t is asked only if the student's behaviour exceeds a
    *typical tolerance* ``tau_t``: by default the 30th percentile of the
    cohort's "fine up to" answers (``CohortPriors``). Below that, at least ~70%
    of possible roommates are fine with the student as they are, so a
    commitment to change is rarely used by the room negotiation. Measured on the
    synthetic cohort (bench/instrument_bench.py): ~3.6 flexibility items per
    student; asking whenever behaviour > 0 adds ~2.2 items (~20 s) and lowers
    the true mean burden of the resulting placement by ~7%. ``TAU_QUANTILE`` /
    ``CohortPriors`` make this a policy choice.
  * The fan / AC tolerance is skipped when the student has no preferred
    setting (the scorer treats them as fitting any setting).
  * Best-worst tie-break screens are shown only when a tier boundary is still
    undetermined (see ``bws``).

Honesty rules (§4.4)
  * Firm-limit budget: at most ``FIRM_BUDGET`` topics may have a "not OK for me"
    zone. With more, a resolution screen asks which ones matter most; the others
    become "I'd rather not, but OK" (``acc`` = last level, ``pref`` unchanged).
  * Consistency checks never penalise; they ask once (twice if the student
    edits and the answers are still inconsistent) and "Yes, that's right" is
    always an equal option:
      - ``sleep``: lights-off vs first alarm implies < 4 hours of sleep.
      - ``own_vs_tol:<topic>``: the student marks as "not OK" a level they
        themselves usually exceed or meet (acc < own behaviour).

Answer values (``Session.answer(item_id, value)``)
    behaviour      int level, or None = "Not sure" (-> UNKNOWN)
    tolerance      (fine_up_to, ok_up_to) for intensity topics; int distance 1..3 for
                   fan / AC; None = "Not sure" (-> typical preference, no firm limit)
    firm_resolve   iterable of topic keys to keep firm (at most FIRM_BUDGET)
    bws            (most_key, least_key)
    flex           int level <= behaviour (== behaviour: cannot change); None = no commitment
    confirm        "keep" or "edit:<item_id>"
    sociability    int 0..4; conflict_style int 0..2 or None; interests iterable of keys
Answering an earlier item again (an *edit*, e.g. from the completion screen) is
allowed for behaviour, tolerance, flexibility and the profile items; checks re-run.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

import numpy as np

from ..model import INTENSITY, N_LEVELS, T, TOPIC_INDEX, TOPICS, UNKNOWN, firm_mask
from . import bws
from .items import (CONTENT, FIXED_SECONDS, INSTRUMENT_VERSION, INTERESTS, NOT_SURE, REVIEW_SECONDS, SECONDS,
                    STORY, STORY_ORDER, Item, behaviour_item, bws_item, confirm_item, conflict_item,
                    firm_resolve_item, flex_item, interests_item, sociability_item, tolerance_item)

FIRM_BUDGET = 3
TAU_QUANTILE = 0.0   # was 0.3: gating saved ~20 s but cost ~7% true burden (bench/instrument_bench)
SLEEP_MIN_HOURS = 4.0
MAX_PROMPTS_PER_CHECK = 2
# Typical clock hour per level (24+ = after midnight), used only by the sleep check.
LIGHTS_OFF_HOUR = (22.0, 23.0, 24.0, 25.0, 26.0)
ALARM_HOUR = (8.5, 7.5, 6.5, 5.5, 4.5)
EDITABLE = ("behaviour", "tolerance", "flex", "sociability", "conflict_style", "interests")
KEYS = tuple(t.key for t in TOPICS)
# Expected share of intensity topics that get a flexibility screen (measured ~0.7 with
# TAU_QUANTILE = 0). The time estimate charges this expectation for every topic not yet
# finished, so answering a quieter habit never makes "time left" drop on the spot.
EXPECTED_FLEX_RATE = 0.7
EXPECTED_TIEBREAK = 1
_CHAPTER_OF = {k: i for i, (_, ks) in enumerate(STORY) for k in ks}
_LATE, _ALARM = TOPIC_INDEX["late_activity"], TOPIC_INDEX["early_alarm"]


# ---------------------------------------------------------------- cohort priors

@dataclass(frozen=True)
class CohortPriors:
    """What the session knows about the cohort before this student answers.

    tau          (T,) typical tolerance: flexibility is asked iff behaviour > tau
    pref_typical (T,) median "fine up to" level: stand-in for a "not sure" tolerance
    """

    tau: np.ndarray
    pref_typical: np.ndarray
    n: int = 0
    source: str = "design prior"

    @classmethod
    def from_prefs(cls, pref: np.ndarray, q: float = TAU_QUANTILE, source: str = "cohort") -> "CohortPriors":
        """``pref``: (m,T) "fine up to" answers, UNKNOWN where the student was not sure."""
        pref = np.asarray(pref)
        tau = DEFAULT_PRIORS.tau.copy()
        typ = DEFAULT_PRIORS.pref_typical.copy()
        for t in range(T):
            if not INTENSITY[t]:
                continue
            col = pref[:, t][pref[:, t] != UNKNOWN]
            if col.size:
                tau[t] = int(np.quantile(col, q, method="lower"))
                typ[t] = int(np.quantile(col, 0.5, method="lower"))
        return cls(tau, typ, int(len(pref)), source)

    @classmethod
    def from_cohort(cls, c, q: float = TAU_QUANTILE) -> "CohortPriors":
        return cls.from_prefs(c.pref, q, "supplied cohort")


# Before any answers: lean towards asking (level 1 = "a little" on every intensity topic).
DEFAULT_PRIORS = CohortPriors(
    tau=np.array([0 if INTENSITY[t] else N_LEVELS[t] - 1 for t in range(T)], np.int8),
    pref_typical=np.array([2 if INTENSITY[t] else 0 for t in range(T)], np.int8),
)


class RunningPriors:
    """Priors estimated from the answers so far in this intake (``DEFAULT_PRIORS`` until
    ``min_n`` students have finished)."""

    def __init__(self, prior: CohortPriors = DEFAULT_PRIORS, min_n: int = 30, q: float = TAU_QUANTILE):
        self.prior, self.min_n, self.q = prior, min_n, q
        self._rows: list[np.ndarray] = []

    def add(self, r: "Responses") -> None:
        self._rows.append(np.where(r.pref_answered, r.pref, UNKNOWN).astype(np.int8))

    def current(self) -> CohortPriors:
        if len(self._rows) < self.min_n:
            return self.prior
        return CohortPriors.from_prefs(np.stack(self._rows), self.q, "answers so far")


# ---------------------------------------------------------------- results

@dataclass
class Responses:
    """One completed session, in engine units (one row of a ``Cohort``)."""

    behaviour: np.ndarray       # (T,) int8, UNKNOWN allowed
    flex: np.ndarray            # (T,) int8
    pref: np.ndarray            # (T,) int8
    acc: np.ndarray             # (T,) int8
    weight: np.ndarray          # (T,) int8 in {1,2,4}
    flex_asked: np.ndarray      # (T,) bool
    pref_answered: np.ndarray   # (T,) bool - tolerance actually answered (not "not sure"/skipped)
    sociability: int
    interests: int
    conflict_style: int
    bws_order: np.ndarray       # topic indices, most important first
    flags: tuple[str, ...]
    n_items: int
    seconds: float
    taps: int
    version: str = INSTRUMENT_VERSION

    @property
    def minutes(self) -> float:
        return (self.seconds + FIXED_SECONDS) / 60.0


def sleep_hours(late: int, alarm: int) -> float:
    return ALARM_HOUR[alarm] + 24.0 - LIGHTS_OFF_HOUR[late]


def _clock(h: float) -> str:
    h = h % 24
    return f"{int(h):02d}:{int(round((h % 1) * 60)):02d}"


# ---------------------------------------------------------------- session

class Session:
    """One student's pass through the instrument. Deterministic given (priors, seed, answers)."""

    def __init__(self, priors: CohortPriors | None = None, *, seed: int | None = None,
                 design: bws.Design = bws.DEFAULT_DESIGN, firm_budget: int = FIRM_BUDGET,
                 max_tiebreak: int = bws.MAX_TIEBREAK, tier_quota: tuple[int, int] = bws.TIER_QUOTA):
        self._init = dict(priors=priors, seed=seed, design=design, firm_budget=firm_budget,
                          max_tiebreak=max_tiebreak, tier_quota=tier_quota)
        self.priors = priors or DEFAULT_PRIORS
        self.firm_budget = firm_budget
        self.max_tiebreak = max_tiebreak
        self.tier_quota = tier_quota
        self.design: bws.Design = bws.relabel(design, seed, T)
        self.beh: dict[str, int] = {}
        self.tol: dict[str, tuple[int, int] | None] = {}
        self.flex: dict[str, int | None] = {}
        self.bws_core: list[bws.Choice | None] = [None] * len(self.design)
        self.bws_extra: list[tuple[bws.Block, bws.Choice]] = []
        self.bws_done = False
        self.sociability: int | None = None
        self.conflict: int | None = None
        self.conflict_answered = False
        self.interests: int | None = None
        self.pending: list[Item] = []
        self.asked: dict[str, Item] = {}
        self.log: list[tuple[str, object]] = []
        self.flags: list[str] = []
        self.prompted: Counter = Counter()
        self.kept: set[tuple[str, tuple]] = set()
        self.n_items = 0
        self.seconds = 0.0
        self.taps = 0
        self._current: Item | None = None
        self._reopened = False
        self.in_review = False        # has reached the end once (later screens are edits)

    # ------------------------------------------------------------ flow

    def next_item(self) -> Item | None:
        """The screen to show now (the same one until it is answered); None when done."""
        if self._current is None:
            self._current = self._compute_next()
            if self._current is not None:
                self.asked[self._current.id] = self._current
            else:
                self.in_review = True
        return self._current

    @property
    def reopened(self) -> bool:
        """True while an earlier item is shown again for editing."""
        return self._reopened

    def reopen(self, item_id: str | None) -> Item | None:
        """Show an earlier, editable item again (e.g. tapped on the completion summary).
        ``None`` cancels. Only once the session is complete; answering it with ``answer``
        re-runs the checks and may queue new screens (a re-asked promise, a confirm)."""
        if item_id is None:
            if self._reopened:
                self._reopened, self._current = False, None
            return self.next_item()
        if not self._reopened and not self.complete:
            raise RuntimeError("finish the open screens before reopening an earlier one")
        it = self.asked.get(item_id)
        if it is None or it.kind not in EDITABLE:
            raise KeyError(f"{item_id!r} is not an earlier editable item")
        if it.kind == "flex" and not (self.flex_relevant(TOPIC_INDEX[it.topic]) and it.topic in self.flex):
            raise KeyError(f"{item_id!r} no longer applies")
        if it.kind == "tolerance" and not INTENSITY[TOPIC_INDEX[it.topic]] and self.beh.get(it.topic) == UNKNOWN:
            raise KeyError(f"{item_id!r} no longer applies")
        self._current, self._reopened = it, True
        return it

    def undo(self) -> Item | None:
        """Take back the last answer (a "back" button): replay the log without it."""
        if not self.log:
            raise IndexError("nothing to undo")
        fresh = Session(**self._init)
        for iid, v in self.log[:-1]:
            fresh.next_item()
            fresh.answer(iid, v)
        self.__dict__.update(fresh.__dict__)
        return self.next_item()

    def topic_finished(self, key: str) -> bool:
        t = TOPIC_INDEX[key]
        if key not in self.beh:
            return False
        if key not in self.tol and not (not INTENSITY[t] and self.beh[key] == UNKNOWN):
            return False
        return not (self.flex_relevant(t) and key not in self.flex)

    def chapter(self) -> tuple[int, float]:
        """(chapter index into ``items.CHAPTERS``, share of it done). Progress only: which
        topic the student is on, never what they answered. Index len(STORY) is bedtime,
        len(STORY) + 1 means complete."""
        for i, (_, ks) in enumerate(STORY):
            if not all(self.topic_finished(k) for k in ks):
                done = 0.0
                for k in ks:
                    if self.topic_finished(k):
                        done += 1
                    else:
                        exp = 2 + (EXPECTED_FLEX_RATE if INTENSITY[TOPIC_INDEX[k]] else 0)
                        done += min(0.9, ((k in self.beh) + (k in self.tol) + (k in self.flex)) / exp)
                return i, round(done / len(ks), 3)
        if len(self.firm_topics()) > self.firm_budget:
            return len(STORY) - 1, 0.95
        if self.complete and not self._reopened:
            return len(STORY) + 1, 1.0
        done = sum(c is not None for c in self.bws_core) + len(self.bws_extra) \
            + (self.sociability is not None) + self.conflict_answered + (self.interests is not None)
        total = len(self.bws_core) + EXPECTED_TIEBREAK + 3
        return len(STORY), round(min(done / total, 0.95), 3)

    def remaining_seconds(self, review: bool = True) -> float:
        """Honest estimate of the time left, from the per-screen estimates in ``items.SECONDS``
        (plus the summary review). A topic is charged its expected screens until it is
        finished, so a quieter answer is never rewarded with a shorter estimate on the spot."""
        S = SECONDS
        rem = REVIEW_SECONDS if review else 0.0
        for k in STORY_ORDER:
            if self.topic_finished(k):
                continue
            t = TOPIC_INDEX[k]
            rem += 0 if k in self.beh else S["behaviour"]
            if k not in self.tol:
                rem += S["tolerance"] if INTENSITY[t] else S["tolerance_shared"]
            if INTENSITY[t] and k not in self.flex:
                rem += EXPECTED_FLEX_RATE * S["flex"]
        if len(self.firm_topics()) > self.firm_budget:
            rem += S["firm_resolve"]
        rem += sum(c is None for c in self.bws_core) * S["bws"]
        if not self.bws_done:
            rem += min(EXPECTED_TIEBREAK, self.max_tiebreak - len(self.bws_extra)) * S["bws"]
        rem += (self.sociability is None) * S["sociability"]
        rem += (not self.conflict_answered) * S["conflict_style"]
        rem += (self.interests is None) * S["interests"]
        cur = self.next_item()
        rem += sum(p.kind == "confirm" for p in self.pending) * S["confirm"]
        if cur is not None and cur.kind == "confirm":
            rem += S["confirm"]
        return float(rem)

    @property
    def complete(self) -> bool:
        return self.next_item() is None

    def _compute_next(self) -> Item | None:
        while self.pending:
            it = self.pending.pop(0)
            if it.kind != "confirm" or self._check_open(it.meta["check"]):
                return it
        for k in STORY_ORDER:                     # the day, one topic at a time
            t = TOPIC_INDEX[k]
            if k not in self.beh:
                return behaviour_item(k)
            if k not in self.tol and not (not INTENSITY[t] and self.beh[k] == UNKNOWN):
                return tolerance_item(k)
            if self.flex_relevant(t) and k not in self.flex:
                # Propose the nearest stricter rule (one step below their own level), not the
                # strictest one: "no food in the room" reads as loaded and doesn't match the
                # in-between answers on offer.
                return flex_item(k, self.beh[k], max(int(self.priors.tau[t]), self.beh[k] - 1))
        firm = self.firm_topics()
        if len(firm) > self.firm_budget:
            return firm_resolve_item(firm, self.firm_budget)
        for s, ch in enumerate(self.bws_core):
            if ch is None:
                return bws_item(f"bws:{s}", tuple(KEYS[i] for i in self.design[s]))
        if not self.bws_done:
            if len(self.bws_extra) < self.max_tiebreak:
                block = bws.tiebreak_block(self._bws_rank(), self._firm_mask(), self.tier_quota)
                if block is not None:
                    return bws_item(f"bws_tb:{len(self.bws_extra)}", tuple(KEYS[i] for i in block), True)
            self.bws_done = True
        if self.sociability is None:
            return sociability_item()
        if not self.conflict_answered:
            return conflict_item()
        if self.interests is None:
            return interests_item()
        return None

    def flex_relevant(self, t: int) -> bool:
        b = self.beh.get(KEYS[t], UNKNOWN)
        return bool(INTENSITY[t]) and b != UNKNOWN and b > int(self.priors.tau[t])

    def firm_topics(self) -> tuple[str, ...]:
        out = []
        for t, k in enumerate(KEYS):
            v = self.tol.get(k)
            if v is None:
                continue
            if is_firm(t, self.beh.get(k, UNKNOWN), v[1]):
                out.append(k)
        return tuple(out)

    def _firm_mask(self) -> np.ndarray:
        firm = set(self.firm_topics())
        return np.array([k in firm for k in KEYS])

    def _hint(self) -> np.ndarray:
        """Tolerance strictness, used only to order topics BWS answers cannot separate."""
        h = np.zeros(T)
        for t, k in enumerate(KEYS):
            v = self.tol.get(k)
            if INTENSITY[t] and v is not None:
                h[t] = 1.0 - v[0] / (N_LEVELS[t] - 1)
        return h

    def _bws_rank(self) -> bws.BWSResult:
        return bws.rank(self.design, self.bws_core, [b for b, _ in self.bws_extra],
                        [c for _, c in self.bws_extra], self._hint(), T)

    # ------------------------------------------------------------ answers

    def answer(self, item_id: str, value) -> None:
        cur = self._current
        if cur is not None and cur.id == item_id:
            item = cur
        elif item_id in self.asked and self.asked[item_id].kind in EDITABLE:
            item = self.asked[item_id]
        else:
            raise KeyError(f"{item_id!r} is not the current item and not an editable earlier one")
        getattr(self, f"_on_{item.kind}")(item, value)
        self.log.append((item_id, value))
        self.n_items += 1
        self.seconds += item.seconds
        self.taps += _taps(item, value)
        self._current = None          # recompute: an edit may change what comes next
        self._reopened = False

    def _on_behaviour(self, item: Item, value) -> None:
        t = TOPIC_INDEX[item.topic]
        if value is not NOT_SURE and not (isinstance(value, (int, np.integer)) and 0 <= value < N_LEVELS[t]):
            raise ValueError(f"behaviour level out of range: {value!r}")
        new = UNKNOWN if value is NOT_SURE else int(value)
        old = self.beh.get(item.topic)
        self.beh[item.topic] = new
        # A promise is relative to the behaviour it was made from ("I'd stay at 23:30" means
        # something else once behaviour is 01:30), so a changed behaviour re-asks it.
        if old is not None and old != new and item.topic in self.flex:
            del self.flex[item.topic]
        self._run_checks(item.topic)

    def _on_tolerance(self, item: Item, value) -> None:
        t = TOPIC_INDEX[item.topic]
        L = N_LEVELS[t] - 1
        if value is NOT_SURE:
            self.tol[item.topic] = None
        elif INTENSITY[t]:
            p, a = (int(v) for v in value)
            if not 0 <= p <= a <= L:
                raise ValueError(f"need 0 <= fine_up_to <= ok_up_to <= {L}: {value!r}")
            self.tol[item.topic] = (p, a)
        else:
            if int(value) not in (1, 2, 3):
                raise ValueError(f"shared-topic tolerance is a distance 1..3: {value!r}")
            # "Anything - three or more steps is fine" means no limit at all.
            self.tol[item.topic] = (0, L if int(value) >= 3 else int(value))
        self._run_checks(item.topic)

    def _on_firm_resolve(self, item: Item, value) -> None:
        keep = tuple(value)
        firm = item.meta["firm"]
        if len(keep) > self.firm_budget or not set(keep) <= set(firm):
            raise ValueError(f"choose at most {self.firm_budget} of {firm}")
        for k in firm:
            if k not in keep:
                p, _ = self.tol[k]
                self.tol[k] = (p, int(N_LEVELS[TOPIC_INDEX[k]] - 1))
                self.flags.append(f"firm_downgraded:{k}")

    def _on_bws(self, item: Item, value) -> None:
        most, least = value
        block = item.meta["block"]
        if most not in block or least not in block or most == least:
            raise ValueError(f"most/least must be two different topics of {block}")
        choice = (TOPIC_INDEX[most], TOPIC_INDEX[least])
        kind, s = item.id.split(":")
        if kind == "bws":
            self.bws_core[int(s)] = choice
        else:
            self.bws_extra.append((tuple(TOPIC_INDEX[k] for k in block), choice))

    def _on_flex(self, item: Item, value) -> None:
        b = self.beh[item.topic]
        if value is not NOT_SURE and not (isinstance(value, (int, np.integer)) and 0 <= value <= b):
            raise ValueError(f"flexibility must be a level between 0 and own behaviour {b}: {value!r}")
        self.flex[item.topic] = None if value is NOT_SURE else int(value)

    def _on_confirm(self, item: Item, value) -> None:
        check = item.meta["check"]
        if value == "keep":
            self.kept.add((check, self._signature(check)))
            self.flags.append(f"confirmed:{check}")
            return
        if not (isinstance(value, str) and value.startswith("edit:") and value[5:] in item.meta["edits"]):
            raise ValueError(f"confirm answer must be 'keep' or one of {item.meta['edits']}: {value!r}")
        iid = value[5:]
        kind, key = iid.split(":")
        self.pending.insert(0, behaviour_item(key) if kind == "beh" else tolerance_item(key))

    def _on_sociability(self, item: Item, value) -> None:
        if not 0 <= int(value) <= 4:
            raise ValueError("sociability is 0..4")
        self.sociability = int(value)

    def _on_conflict_style(self, item: Item, value) -> None:
        if value is not NOT_SURE and int(value) not in (0, 1, 2):
            raise ValueError("conflict style is 0..2 or None")
        self.conflict = None if value is NOT_SURE else int(value)
        self.conflict_answered = True

    def _on_interests(self, item: Item, value) -> None:
        if isinstance(value, (int, np.integer)):
            mask = int(value)
        else:
            unknown = set(value) - set(INTERESTS)
            if unknown:
                raise ValueError(f"unknown interests {unknown}")
            mask = sum(1 << INTERESTS.index(k) for k in set(value))
        if not 0 <= mask < (1 << len(INTERESTS)):
            raise ValueError("interest mask out of range")
        self.interests = mask

    # ------------------------------------------------------------ consistency checks

    def _signature(self, check: str) -> tuple:
        if check == "sleep":
            return (self.beh.get("late_activity"), self.beh.get("early_alarm"))
        key = check.split(":")[1]
        return (self.beh.get(key), self.tol.get(key))

    def _inconsistent(self, check: str) -> bool:
        if check == "sleep":
            late, alarm = self.beh.get("late_activity", UNKNOWN), self.beh.get("early_alarm", UNKNOWN)
            return late != UNKNOWN and alarm != UNKNOWN and sleep_hours(late, alarm) < SLEEP_MIN_HOURS
        key = check.split(":")[1]
        b, v = self.beh.get(key, UNKNOWN), self.tol.get(key)
        return b != UNKNOWN and v is not None and v[1] < b

    def _check_open(self, check: str) -> bool:
        return self._inconsistent(check) and (check, self._signature(check)) not in self.kept

    def _run_checks(self, key: str) -> None:
        checks = []
        if key in ("late_activity", "early_alarm"):
            checks.append("sleep")
        if INTENSITY[TOPIC_INDEX[key]]:
            checks.append(f"own_vs_tol:{key}")
        for check in checks:
            if (self._check_open(check) and self.prompted[check] < MAX_PROMPTS_PER_CHECK
                    and not any(p.id == f"confirm:{check}" for p in self.pending)):
                self.prompted[check] += 1
                self.pending.insert(0, self._confirm(check))

    def _confirm(self, check: str) -> Item:
        if check == "sleep":
            late, alarm = self.beh["late_activity"], self.beh["early_alarm"]
            text = (f"Just checking: lights off around {_clock(LIGHTS_OFF_HOUR[late])} and a first alarm "
                    f"around {_clock(ALARM_HOUR[alarm])} leave about {sleep_hours(late, alarm):.1f} hours of "
                    "sleep on a normal weekday. Is that right?")
            return confirm_item(check, text, (("beh:late_activity", "Change my lights-off time"),
                                              ("beh:early_alarm", "Change my alarm time")))
        key = check.split(":")[1]
        c = CONTENT[key]
        b, (_, a) = self.beh[key], self.tol[key]
        text = (f"You said you usually: '{c.behaviour_opts[b]}'. You also said a roommate at "
                f"'{c.ruler[a + 1]}' or beyond would be not OK for you. That's allowed - plenty of people "
                "want a calmer room than they keep themselves. Just checking it's what you meant.")
        return confirm_item(check, text, ((f"tol:{key}", "Change what I'm OK with"),
                                          (f"beh:{key}", "Change what I usually do")))

    # ------------------------------------------------------------ result

    def responses(self) -> Responses:
        """Engine-ready answers. Requires a complete session."""
        if not self.complete:
            raise RuntimeError(f"session not complete (next: {self.next_item().id})")
        beh = np.array([self.beh[k] for k in KEYS], np.int8)
        pref = np.zeros(T, np.int8)
        acc = np.zeros(T, np.int8)
        flex = beh.copy()
        flex_asked = np.zeros(T, bool)
        answered = np.zeros(T, bool)
        flags = list(self.flags)
        for t, k in enumerate(KEYS):
            L = N_LEVELS[t] - 1
            v = self.tol.get(k)
            answered[t] = v is not None
            if not INTENSITY[t]:
                pref[t], acc[t] = 0, (v[1] if v is not None else L)   # not sure -> no limit
                continue
            if v is None:
                pref[t] = min(L, max(int(self.priors.pref_typical[t]), max(int(beh[t]), 0)))
                acc[t] = L
                flags.append(f"tolerance_not_sure:{k}")
            else:
                pref[t], acc[t] = v
            if beh[t] != UNKNOWN and k in self.flex:
                flex_asked[t] = True
                f = self.flex[k]
                flex[t] = beh[t] if f is None else min(f, beh[t])
        firm = firm_mask(beh, acc)
        res = self._bws_rank()
        weight = bws.tiers(res.order, firm, self.tier_quota)
        if self.conflict is None:
            flags.append("conflict_style_not_sure")
        return Responses(beh, flex.astype(np.int8), pref, acc, weight, flex_asked, answered,
                         self.sociability, self.interests,
                         1 if self.conflict is None else self.conflict,
                         res.order, tuple(flags), self.n_items, self.seconds, self.taps)


def _taps(item: Item, value) -> int:
    """Taps to answer a screen (auto-advance on single choice; 'Next' counted where needed)."""
    if item.kind == "bws":
        return 2
    if item.kind == "tolerance" and value is not NOT_SURE and item.meta.get("input") == "two_handle_ruler":
        L = len(item.options) - 2
        return 2 + (value[1] < L)          # fine handle, [OK handle], Next
    if item.kind in ("firm_resolve", "interests"):
        n = bin(int(value)).count("1") if isinstance(value, (int, np.integer)) else len(tuple(value))
        return n + 1
    return 1


def is_firm(t: int, b, acc: int) -> bool:
    """Scalar form of ``trach.model.firm_mask`` for one topic (topic index, own behaviour,
    acceptable cap): does this answer spend one of the firm limits?"""
    if INTENSITY[t]:
        return acc < N_LEVELS[t] - 1
    if b is None or b == UNKNOWN:
        return False
    top = N_LEVELS[t] - 1
    return acc < max(b, top - b)


_is_firm = is_firm      # old private name, kept for callers
