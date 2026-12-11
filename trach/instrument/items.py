"""Instrument content as data (design §4.1, §4.5): what the student actually reads.

One story scene per room topic, each ending in three anchored items:

  * behaviour   - "what do you usually do", options anchored to clock times or
                  frequencies, plus "Not sure" (stored as UNKNOWN).
  * tolerance   - "if a roommate did ___, that's fine / I'd rather not but OK /
                  not OK for me".
  * flexibility - "if your room agreed on X, could you reliably do that?",
                  asked only when it matters (see ``adaptive``).

Tolerance item format: a two-handle "traffic-light ruler"
    The levels of the topic are shown once, left (least disruptive) to right.
    The student drags/taps two handles: "fine up to here" (green) and "OK up to
    here" (amber); everything right of the second handle turns red ("not OK for
    me"). The second handle starts at the far right ("nothing is not OK"), so a
    student with no firm limit answers with one tap plus Next.
    Why not a 3-way choice per level (the literal wording of §4.1)?
      - 4-5 rows x 3 options is 4-5 taps per topic (~40 taps for the block)
        against 2-3 here; the ~35-tap budget of §4.5 cannot absorb it.
      - The answers the engine needs are monotone thresholds (pref, acc). A
        per-level grid allows non-monotone answers ("fine at 01:30, not OK at
        00:30") that would have to be silently repaired; the ruler makes them
        impossible to enter and the student sees exactly what will be stored.
      - The coloured ruler still *shows* the three categories for every level,
        so the meaning of §4.1 is preserved (and is what cognitive interviews
        should test, §4.6).
    The value is ``(fine_up_to, ok_up_to)``; ``ok_up_to == n_levels - 1`` means
    no firm limit. Firm limits are capped at three (``adaptive.FIRM_BUDGET``).

Fan / AC is a shared setting, so its tolerance item is a single choice: how far
from your own ideal setting you could still sleep fine (1, 2, 3+ steps).

No item uses anchoring vignettes (§4.5): every behaviour option is anchored to
a time or a frequency, so there is no subjective scale left to calibrate. If a
"how tidy are you" style item is ever added, it needs vignettes.

Option wording is plain and non-judgemental, and the options of an item are of
equal visual weight; "Not sure" is always the last option and never a default.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..model import TOPICS, TOPIC_INDEX

INSTRUMENT_VERSION = "1.1.0"   # 1.1: story order (one day, topic by topic), dashes, wording
NOT_SURE = None                     # answer value for "Not sure" / "No preference"
NOT_SURE_LABEL = "Not sure"

INTRO = ("There are no right answers here. Your answers become the starting point for your "
         "room's house rules. If you describe a tidier or quieter version of yourself, you'll be "
         "matched with someone who expects that person – so describe a normal week, not a good one.")

# Estimated seconds per screen (reading + answering on a low-end phone). Tuned to be
# conservative; replace with measured medians after the first cognitive interviews.
SECONDS = {
    "behaviour": 10.0, "tolerance": 11.0, "tolerance_shared": 7.0, "firm_resolve": 15.0,
    "bws": 12.0, "flex": 9.0, "confirm": 8.0, "sociability": 6.0, "conflict_style": 8.0,
    "interests": 10.0,
}
INTRO_SECONDS, REVIEW_SECONDS = 20.0, 30.0
FIXED_SECONDS = INTRO_SECONDS + REVIEW_SECONDS      # intro screen + completion summary review

# The survey walks through one day, topic by topic (behaviour -> tolerance -> promise per
# topic); each scene line belongs to that time of day. A final "bedtime" chapter holds the
# best-worst screens and the profile items. Chapters mark progress only.
STORY: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("morning", ("early_alarm",)),
    ("afternoon", ("clutter", "borrowing", "food")),
    ("evening", ("guests", "in_room_audio")),
    ("night", ("late_activity", "fan_ac")),
)
STORY_ORDER = tuple(k for _, ks in STORY for k in ks)
CHAPTERS = tuple(c for c, _ in STORY) + ("bedtime",)


@dataclass(frozen=True)
class Option:
    value: object
    label: str


@dataclass(frozen=True)
class Item:
    """One screen. ``meta`` carries what a renderer (or a simulated respondent) needs."""

    id: str
    kind: str
    prompt: str
    options: tuple[Option, ...] = ()
    topic: str | None = None
    scene: str = ""
    seconds: float = 0.0
    meta: dict = field(default_factory=dict, compare=False, hash=False)


@dataclass(frozen=True)
class TopicContent:
    key: str
    scene: str                          # story framing line
    behaviour_q: str
    behaviour_opts: tuple[str, ...]     # one per level
    tolerance_q: str
    ruler: tuple[str, ...]              # short per-level labels for the tolerance ruler
    flex_q: str = ""                    # "{norm}" -> norm_phrase of the proposed norm
    flex_opts: tuple[str, ...] = ()     # per level: what they could hold to
    norm_phrase: tuple[str, ...] = ()   # per level: the room rule, as a phrase
    self_phrase: tuple[str, ...] = ()   # per level: summary of own behaviour
    shared_tol_opts: tuple[str, ...] = ()  # shared topics: distance 1, 2, 3+


CONTENT: dict[str, TopicContent] = {c.key: c for c in (
    TopicContent(
        "late_activity",
        "It's a normal weekday night. The corridor is getting quieter and you're wrapping up.",
        "On a normal weekday, your lights and screen are usually off by...",
        ("22:30 or earlier", "Between 22:30 and 23:30", "Between 23:30 and 00:30",
         "Between 00:30 and 01:30", "After 01:30"),
        "If a roommate's light or screen is on until...",
        ("22:30", "23:30", "00:30", "01:30", "after 01:30"),
        "If your room agreed on {norm}, could you reliably do that?",
        ("be done by 22:30", "be done by 23:30", "be done by 00:30", "be done by 01:30", "stay up past 01:30"),
        ("lights-off by 22:30", "lights-off by 23:30", "lights-off by 00:30", "lights-off by 01:30",
         "no lights-off time"),
        ("lights off by about 22:30", "lights off around 23:00", "lights off around 00:00",
         "lights off around 01:00", "lights off after 01:30"),
    ),
    TopicContent(
        "early_alarm",
        "Morning. Someone's alarm is about to go off.",
        "On a normal weekday, your first alarm goes off...",
        ("After 08:00", "Between 07:00 and 08:00", "Between 06:00 and 07:00",
         "Between 05:00 and 06:00", "Before 05:00"),
        "If a roommate's alarm goes off and they get ready from...",
        ("after 08:00", "07:00", "06:00", "05:00", "before 05:00"),
        "If your room agreed on {norm}, could you reliably do that?",
        ("keep my alarm after 08:00", "keep my alarm at 07:00 or later", "keep my alarm at 06:00 or later",
         "keep my alarm at 05:00 or later", "set my alarm before 05:00"),
        ("no alarms before 08:00", "no alarms before 07:00", "no alarms before 06:00",
         "no alarms before 05:00", "no alarm rule"),
        ("first alarm after 08:00", "first alarm around 07:30", "first alarm around 06:30",
         "first alarm around 05:30", "first alarm before 05:00"),
    ),
    TopicContent(
        "in_room_audio",
        "Evening in the room: a call from home, a match on, a playlist.",
        "Calls, music or videos out loud in the room (not on earphones) – how often?",
        ("Never – always earphones", "Rarely – a couple of times a month", "Some evenings – about twice a week",
         "Most evenings", "Much of the day"),
        "If your roommates (together) have calls, music or videos out loud...",
        ("never", "twice a month", "twice a week", "most evenings", "much of the day"),
        "If your room agreed on {norm}, could you reliably do that?",
        ("use earphones always", "go out loud only rarely", "go out loud at most twice a week",
         "go out loud most evenings", "go out loud much of the day"),
        ("earphones always", "out-loud audio only rarely", "out-loud audio at most twice a week",
         "out-loud audio most evenings", "no audio rule"),
        ("always on earphones", "rarely out loud", "out loud some evenings", "out loud most evenings",
         "out loud much of the day"),
    ),
    TopicContent(
        "guests",
        "A friend from another block messages: 'Coming over?'",
        "How often would friends drop by your room?",
        ("Never – I'd meet them elsewhere", "About once a month", "About once a week",
         "Several times a week", "Most days"),
        "If your roommates' friends (together) drop by...",
        ("never", "monthly", "weekly", "several a week", "daily"),
        "If your room agreed on {norm}, could you reliably do that?",
        ("meet friends elsewhere", "have friends over about monthly", "have friends over about weekly",
         "have friends over several times a week", "have friends over daily"),
        ("friends meet elsewhere", "visitors about once a month", "visitors about once a week",
         "visitors several times a week", "no visitor rule"),
        ("friends drop by rarely or never", "friends over about monthly", "friends over about weekly",
         "friends over several times a week", "friends over most days"),
    ),
    TopicContent(
        "clutter",
        "Laundry day. Clothes, books and bags are finding their way onto every surface.",
        "Your things in shared space (chair, floor, shared table) usually get cleared...",
        ("Right away, the same day", "By the next day", "About once a week", "Every couple of weeks",
         "Rarely"),
        "If a roommate's things in shared space get cleared...",
        ("same day", "next day", "weekly", "fortnightly", "rarely"),
        "If your room agreed on {norm}, could you reliably do that?",
        ("clear the same day", "clear by the next day", "clear once a week", "clear every couple of weeks",
         "clear rarely"),
        ("shared space cleared the same day", "shared space cleared by the next day",
         "shared space cleared weekly", "shared space cleared fortnightly", "no clutter rule"),
        ("clear things the same day", "clear things by the next day", "clear things weekly",
         "clear things every couple of weeks", "clear things rarely"),
    ),
    TopicContent(
        "food",
        "Your parcel from home just arrived.",
        "What food do you usually keep or eat in your room?",
        ("None – I eat in the mess or outside", "Packaged snacks only", "Home-cooked vegetarian food too",
         "Non-veg or eggs too"),
        "If a roommate keeps or eats in the room...",
        ("no food", "packaged snacks", "veg food", "non-veg or eggs"),
        "If your room agreed on {norm}, could you reliably do that?",
        ("keep no food in the room", "keep only packaged snacks", "keep only vegetarian food",
         "keep non-veg or eggs"),
        ("no food in the room", "packaged snacks only", "vegetarian food only", "no food rule"),
        ("no food in the room", "packaged snacks in the room", "vegetarian food in the room",
         "non-veg or eggs in the room"),
    ),
    TopicContent(
        "borrowing",
        "Your phone is at 3% and your charger is in your bag in class.",
        "When you need something small (charger, bucket, pen) and your roommate has one, you usually...",
        ("Use my own – I wouldn't use theirs", "Always ask first", "Ask first only for bigger things",
         "Just use it – we share freely"),
        "If a roommate uses your things and...",
        ("never uses them", "always asks", "asks for big things", "just uses them"),
        "If your room agreed on {norm}, could you reliably do that?",
        ("not use others' things", "always ask first", "ask first for bigger things", "share freely"),
        ("no using each other's things", "always ask first", "ask first for bigger things",
         "no borrowing rule"),
        ("use only your own things", "always ask before borrowing", "ask before borrowing bigger things",
         "share things freely"),
    ),
    TopicContent(
        "fan_ac",
        "It's a hot night and there is one fan (or AC) for the whole room.",
        "At night, your ideal fan / AC setting is...",
        ("Off", "Low", "Medium", "High", "Max"),
        "If the room settles on a setting that isn't yours, you could still sleep fine with...",
        ("off", "low", "medium", "high", "max"),
        self_phrase=("fan/AC off", "fan/AC on low", "fan/AC on medium", "fan/AC on high", "fan/AC on max"),
        shared_tol_opts=("One step from my setting", "Up to two steps away", "Anything – three or more steps is fine"),
    ),
)}

BWS_PROMPT = "If it went badly with a roommate, which of these would bother you most? And which least?"
BWS_TIEBREAK_PROMPT = "One more: of these, which would bother you most? And which least?"
BWS_LABELS = {
    "late_activity": "Lights and screens on late at night",
    "early_alarm": "Early alarms and getting ready",
    "in_room_audio": "Calls, music or videos out loud",
    "guests": "Friends dropping by",
    "clutter": "Clutter in shared space",
    "food": "Food kept or eaten in the room",
    "borrowing": "Using each other's things",
    "fan_ac": "Fan / AC setting",
}

SOCIABILITY_Q = "In your free time in the hostel, you'd mostly like to..."
SOCIABILITY_OPTS = ("Have time to myself", "Be with one or two close friends", "A mix of both",
                    "Be around people most of the time", "Be out with a group whenever I can")
CONFLICT_Q = "If something your roommate did bothered you, you'd most likely..."
CONFLICT_OPTS = ("Bring it up with them directly", "Drop a hint", "Let it go")
INTERESTS_Q = "Anything you'd enjoy talking about with a roommate? (pick any, or skip)"
INTERESTS = ("anime", "cricket", "football", "gaming", "books", "music", "movies & series",
             "fitness", "art & design", "coding & tech")


def check_content() -> None:
    """Every option list matches its topic's levels (run in the tests)."""
    assert set(CONTENT) == {t.key for t in TOPICS}
    assert sorted(STORY_ORDER) == sorted(CONTENT), "every topic appears once in the story"
    for t in TOPICS:
        c = CONTENT[t.key]
        L = t.n_levels
        assert len(c.behaviour_opts) == L and len(c.ruler) == L and len(c.self_phrase) == L, t.key
        if t.kind == "intensity":
            assert len(c.flex_opts) == L and len(c.norm_phrase) == L, t.key
        else:
            assert len(c.shared_tol_opts) == 3, t.key
    assert len(INTERESTS) <= 16 and len(SOCIABILITY_OPTS) == 5 and len(CONFLICT_OPTS) == 3


# ---------------------------------------------------------------- item builders

def behaviour_item(key: str) -> Item:
    c = CONTENT[key]
    opts = tuple(Option(i, s) for i, s in enumerate(c.behaviour_opts))
    if TOPICS[TOPIC_INDEX[key]].kind == "shared":
        opts += (Option(NOT_SURE, "No preference / not sure"),)
    else:
        opts += (Option(NOT_SURE, NOT_SURE_LABEL),)
    return Item(f"beh:{key}", "behaviour", c.behaviour_q, opts, key, c.scene, SECONDS["behaviour"])


def tolerance_item(key: str) -> Item:
    c = CONTENT[key]
    t = TOPICS[TOPIC_INDEX[key]]
    if t.kind == "shared":
        opts = tuple(Option(d + 1, s) for d, s in enumerate(c.shared_tol_opts))
        return Item(f"tol:{key}", "tolerance", c.tolerance_q, opts + (Option(NOT_SURE, NOT_SURE_LABEL),),
                    key, "", SECONDS["tolerance_shared"], {"input": "single"})
    return Item(f"tol:{key}", "tolerance", c.tolerance_q,
                tuple(Option(i, s) for i, s in enumerate(c.ruler)) + (Option(NOT_SURE, NOT_SURE_LABEL),),
                key, "", SECONDS["tolerance"],
                {"input": "two_handle_ruler", "handles": ("Fine up to", "OK up to"),
                 "bands": ("fine", "I'd rather not, but OK", "not OK for me"),
                 "value": "(fine_up_to, ok_up_to); ok_up_to = last level means no firm limit"})


def flex_item(key: str, behaviour: int, norm: int) -> Item:
    """Options: every level from the student's own down to 0; the own level reads
    'not reliably', so 'I can't change this' is one equal-weight option among others."""
    c = CONTENT[key]
    opts = tuple(Option(lv, f"Yes – I could reliably {c.flex_opts[lv]}") for lv in range(behaviour - 1, -1, -1))
    opts = (Option(behaviour, f"Not reliably – I'd stay at '{c.behaviour_opts[behaviour]}'"),) + opts
    return Item(f"flex:{key}", "flex", c.flex_q.format(norm=c.norm_phrase[norm]),
                opts + (Option(NOT_SURE, NOT_SURE_LABEL),), key, "", SECONDS["flex"],
                {"behaviour": behaviour, "norm": norm})


def bws_item(item_id: str, block: tuple[str, ...], tiebreak: bool = False) -> Item:
    return Item(item_id, "bws", BWS_TIEBREAK_PROMPT if tiebreak else BWS_PROMPT,
                tuple(Option(k, BWS_LABELS[k]) for k in block), None, "", SECONDS["bws"],
                {"block": block, "value": "(most_key, least_key)"})


def firm_resolve_item(firm: tuple[str, ...], budget: int) -> Item:
    prompt = (f"You've marked something as 'not OK for me' in {len(firm)} topics. To keep good matches "
              f"possible, pick the {budget} that matter most. For the others we'll record "
              "'I'd rather not, but OK' – they still count, just not as a hard limit.")
    return Item("firm_resolve", "firm_resolve", prompt,
                tuple(Option(k, TOPICS[TOPIC_INDEX[k]].label) for k in firm), None, "",
                SECONDS["firm_resolve"], {"firm": firm, "budget": budget})


def confirm_item(check: str, text: str, edits: tuple[tuple[str, str], ...]) -> Item:
    """Gentle confirm screen: 'that's right' or go back and change one of the answers."""
    opts = (Option("keep", "Yes, that's right"),) + tuple(Option(f"edit:{iid}", lab) for iid, lab in edits)
    return Item(f"confirm:{check}", "confirm", text, opts, None, "", SECONDS["confirm"],
                {"check": check, "edits": tuple(iid for iid, _ in edits)})


def sociability_item() -> Item:
    return Item("sociability", "sociability", SOCIABILITY_Q,
                tuple(Option(i, s) for i, s in enumerate(SOCIABILITY_OPTS)), seconds=SECONDS["sociability"])


def conflict_item() -> Item:
    return Item("conflict_style", "conflict_style", CONFLICT_Q,
                tuple(Option(i, s) for i, s in enumerate(CONFLICT_OPTS)) + (Option(NOT_SURE, NOT_SURE_LABEL),),
                seconds=SECONDS["conflict_style"])


def interests_item() -> Item:
    return Item("interests", "interests", INTERESTS_Q, tuple(Option(k, k) for k in INTERESTS),
                seconds=SECONDS["interests"], meta={"input": "multi", "value": "iterable of keys"})
