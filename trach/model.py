"""Data model for the Trach matching engine.

Every room topic is represented with three answers per student, kept separate on
purpose (see docs/MATCHING_DESIGN.md §4):

  * behaviour  - what the student usually does (ordinal level, -1 = unknown)
  * flex       - the lowest level they have *committed* they can hold to if the
                 room agrees on it (== behaviour when they cannot change)
  * pref / acc - the highest level of a roommate's behaviour they *prefer* /
                 can *accept*. Anything above ``acc`` is a firm limit.
  * weight     - personal importance tier (1, 2 or 4), elicited by best-worst
                 scaling in the real survey, not by self-rated sliders.

Two topic kinds exist:

  * ``intensity`` - higher level = more disruptive to others (late lights, noise,
                    guests...). The room agrees a cap ("norm"); anyone above the
                    cap must commit to change or the room is infeasible.
  * ``shared``    - one setting the whole room lives with (fan / AC). ``behaviour``
                    is the student's ideal setting and ``acc`` is how far from it
                    they can tolerate.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

UNKNOWN = -1


@dataclass(frozen=True)
class Topic:
    key: str
    label: str
    kind: str  # "intensity" | "shared"
    channel: str  # disruption channel used for de-duplication
    levels: tuple[str, ...]
    # "max": a roommate experiences the worst single roommate (schedules, lights).
    # "sum": load accumulates across roommates (guest visits, audio evenings) -
    #        only matters in triples, and is why a triple can fail when every pair works.
    aggregate: str = "max"
    per_month: tuple[float, ...] = ()

    @property
    def n_levels(self) -> int:
        return len(self.levels)


TOPICS: tuple[Topic, ...] = (
    Topic("late_activity", "Lights and activity late at night", "intensity", "sleep",
          ("done by 22:30", "until 23:30", "until 00:30", "until 01:30", "after 01:30")),
    Topic("early_alarm", "Early alarms and getting ready", "intensity", "sleep",
          ("after 08:00", "07:00-08:00", "06:00-07:00", "05:00-06:00", "before 05:00")),
    Topic("in_room_audio", "Calls, music or videos out loud in the room", "intensity", "focus",
          ("never", "rarely", "some evenings", "most evenings", "much of the day"),
          "sum", (0, 2, 8, 16, 30)),
    Topic("guests", "Friends dropping by the room", "intensity", "space",
          ("never", "monthly", "weekly", "several times a week", "daily"),
          "sum", (0, 1, 4, 12, 30)),
    Topic("clutter", "Clutter in shared space", "intensity", "space",
          ("cleared same day", "cleared daily", "cleared weekly", "occasionally", "rarely")),
    Topic("food", "Food kept or eaten in the room", "intensity", "space",
          ("none", "packaged snacks", "home-cooked veg", "non-veg or eggs")),
    Topic("borrowing", "Using each other's things", "intensity", "privacy",
          ("never", "always ask first", "ask for big things only", "share freely")),
    Topic("fan_ac", "Fan / AC setting", "shared", "comfort",
          ("off", "low", "medium", "high", "max")),
)
T = len(TOPICS)
TOPIC_INDEX = {t.key: i for i, t in enumerate(TOPICS)}
CHANNELS = tuple(sorted({t.channel for t in TOPICS}))
INTENSITY = np.array([t.kind == "intensity" for t in TOPICS])
N_LEVELS = np.array([t.n_levels for t in TOPICS])


def firm_mask(behaviour: np.ndarray, acc: np.ndarray) -> np.ndarray:
    """True where a student has a firm limit (it counts against the budget of 3).

    intensity topic: some roommate level is "not OK" (acc below the top level).
    shared setting : some setting is out of reach from the student's ideal, i.e.
                     the tolerated distance doesn't cover the whole scale.
    """
    beh = np.asarray(behaviour)
    acc = np.asarray(acc)
    top = (N_LEVELS - 1)[None, :] if acc.ndim == 2 else (N_LEVELS - 1)
    inten = INTENSITY[None, :] if acc.ndim == 2 else INTENSITY
    reach = np.maximum(beh, top - beh)
    shared_firm = (beh != UNKNOWN) & (acc < reach)
    return np.where(inten, acc < top, shared_firm)


@dataclass
class Cohort:
    """Column-oriented cohort: one row per student, one column per topic."""

    ids: np.ndarray            # (n,) external student ids (strings)
    behaviour: np.ndarray      # (n,T) int8, UNKNOWN allowed
    flex: np.ndarray           # (n,T) int8, <= behaviour
    pref: np.ndarray           # (n,T) int8
    acc: np.ndarray            # (n,T) int8, >= pref (for shared topics: tolerated distance)
    weight: np.ndarray         # (n,T) int8 in {1,2,4}
    sociability: np.ndarray    # (n,) int8 0..4 - used only for triple isolation risk
    interests: np.ndarray      # (n,) uint16 bitmask - final tiebreak only
    conflict_style: np.ndarray  # (n,) int8 0=raises directly 1=hints 2=avoids - agreements/check-ins only
    meta: dict = field(default_factory=dict)

    @property
    def n(self) -> int:
        return len(self.ids)

    def subset(self, rows: np.ndarray) -> "Cohort":
        return Cohort(self.ids[rows], self.behaviour[rows], self.flex[rows], self.pref[rows],
                      self.acc[rows], self.weight[rows], self.sociability[rows],
                      self.interests[rows], self.conflict_style[rows], dict(self.meta))

    def validate(self) -> None:
        n = self.n
        for name in ("behaviour", "flex", "pref", "acc", "weight"):
            arr = getattr(self, name)
            assert arr.shape == (n, T), (name, arr.shape)
        known = self.behaviour != UNKNOWN
        assert np.all(self.flex[known] <= self.behaviour[known]), "flex must not exceed behaviour"
        assert np.all((self.pref <= self.acc)[:, INTENSITY]), "pref must not exceed acc"
        assert np.all(self.behaviour < N_LEVELS[None, :]), "behaviour level out of range"
        assert np.isin(self.weight, (1, 2, 4)).all(), "weights must be tiers 1/2/4"


@dataclass(frozen=True)
class Room:
    room_id: str
    capacity: int  # 2 or 3
    eligible: bool = True
