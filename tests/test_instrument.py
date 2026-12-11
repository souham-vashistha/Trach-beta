"""Tests for the survey instrument engine (run: python -m pytest -q tests/test_instrument.py)."""
from __future__ import annotations

import numpy as np
import pytest

from trach.instrument import bws
from trach.instrument.adaptive import (DEFAULT_PRIORS, FIRM_BUDGET, KEYS, CohortPriors, RunningPriors,
                                       Session)
from trach.instrument.items import INSTRUMENT_VERSION, NOT_SURE, check_content
from trach.instrument.profile import build_cohort, summary_fields, summary_text
from trach.instrument.respondent import (NO_NOISE, REALISTIC, SimulatedRespondent, oracle_tiers,
                                         run_session)
from trach.model import INTENSITY, N_LEVELS, T, TOPIC_INDEX as TI, UNKNOWN
from trach.pipeline import run_job
from trach.synth import make_cohort, make_rooms

FLAT = CohortPriors(np.array([1, 1, 1, 1, 1, 1, 1, 4], np.int8), DEFAULT_PRIORS.pref_typical)


def drive(s: Session, answers: dict | None = None, max_items: int = 200) -> Session:
    """Scripted student: ``answers[item_id]`` (a value, or a callable of the item), else a
    neutral default (level 0, fine with everything, first/last in BWS, keep on confirms)."""
    answers = answers or {}
    for _ in range(max_items):
        it = s.next_item()
        if it is None:
            return s
        if it.id in answers:
            v = answers[it.id]
            v = v(it) if callable(v) else v
        elif it.kind == "behaviour":
            v = 0
        elif it.kind == "tolerance":
            L = int(N_LEVELS[TI[it.topic]] - 1)
            v = (L, L) if INTENSITY[TI[it.topic]] else 3   # 3 = "anything is fine"
        elif it.kind == "bws":
            v = (it.meta["block"][0], it.meta["block"][-1])
        elif it.kind == "flex":
            v = it.meta["behaviour"]
        elif it.kind == "firm_resolve":
            v = it.meta["firm"][:it.meta["budget"]]
        elif it.kind == "confirm":
            v = "keep"
        elif it.kind == "interests":
            v = ()
        else:
            v = 1
        s.answer(it.id, v)
    raise AssertionError("session did not finish")


def ids_of(s: Session) -> list[str]:
    return [iid for iid, _ in s.log]


# ---------------------------------------------------------------- content and design

def test_content_matches_topic_levels():
    check_content()
    assert INSTRUMENT_VERSION


def test_default_design_is_balanced_and_reproducible():
    st = bws.design_stats(bws.DEFAULT_DESIGN, n_orders=300)
    assert st.n_screens == 6 and st.block_size == 4
    assert set(st.appearances) == {3}                    # every topic equally often
    assert st.pairs_never == 0                           # every pair compared directly
    assert st.sumsq == 54                                # optimum (exhaustive enumeration)
    assert all(len(set(b)) == 4 for b in bws.DEFAULT_DESIGN)
    assert bws.search_design() == bws.DEFAULT_DESIGN


def test_relabelled_design_keeps_balance():
    for seed in range(5):
        d = bws.relabel(bws.DEFAULT_DESIGN, seed)
        st = bws.design_stats(d, n_orders=1)
        assert set(st.appearances) == {3} and st.sumsq == 54 and st.pairs_never == 0


# ---------------------------------------------------------------- best-worst scaling

def test_bws_noiseless_recovers_tiers_exactly_with_tiebreaks():
    rng = np.random.default_rng(0)
    firm = np.zeros(T, bool)
    extra_used = []
    for _ in range(400):
        u = rng.normal(size=T)
        ch = bws.simulate_choices(bws.DEFAULT_DESIGN, u, None, 0.0)
        ex, exc = [], []
        res = bws.rank(bws.DEFAULT_DESIGN, ch)
        assert res.order[0] == np.argmax(u)              # top topic always identified
        while len(ex) < bws.MAX_TIEBREAK and (b := bws.tiebreak_block(res, firm)) is not None:
            ex.append(b)
            exc += bws.simulate_choices([b], u, None, 0.0)
            res = bws.rank(bws.DEFAULT_DESIGN, ch, ex, exc)
        extra_used.append(len(ex))
        assert (bws.tiers(res.order, firm) == bws.tiers(np.argsort(-u), firm)).all()
    assert np.mean(extra_used) < 1.5


def test_bws_noiseless_sessions_match_oracle_tiers():
    truth = make_cohort(80, seed=4)
    priors = CohortPriors.from_cohort(truth)
    for i in range(truth.n):
        resp = SimulatedRespondent(truth, i, NO_NOISE, seed=1)
        r = run_session(resp, priors, seed=i).responses()
        assert (r.weight == oracle_tiers(truth, i, resp.utility)).all()


def test_bws_tiers_force_firm_topics_to_top():
    order = np.arange(T)
    firm = np.zeros(T, bool)
    firm[[5, 6, 7]] = True
    w = bws.tiers(order, firm)
    assert (w[[5, 6, 7]] == 4).all() and (w[:3] == 2).all() and (w[3:5] == 1).all()
    w = bws.tiers(order, np.zeros(T, bool))
    assert w.tolist() == [4, 4, 2, 2, 2, 1, 1, 1]


def test_bws_noisy_recovery_beats_chance():
    rng = np.random.default_rng(1)
    agree = []
    for _ in range(300):
        u = rng.normal(size=T)
        ch = bws.simulate_choices(bws.DEFAULT_DESIGN, u, rng, 0.5)
        res = bws.rank(bws.DEFAULT_DESIGN, ch)
        agree.append((bws.tiers(res.order, np.zeros(T, bool)) == bws.tiers(np.argsort(-u), np.zeros(T, bool))).mean())
    assert np.mean(agree) > 0.6                          # chance is (4+9+9)/64 = 0.34


# ---------------------------------------------------------------- adaptive rules

def test_firm_limit_budget_forces_resolution():
    s = Session(FLAT)
    strict = {f"tol:{k}": (0, 0) for t, k in enumerate(KEYS) if INTENSITY[t]}   # 7 firm limits
    seen = []

    def resolve(it):
        seen.append(it.meta["firm"])
        with pytest.raises(ValueError):
            s.answer(it.id, it.meta["firm"][:4])           # over budget is refused
        return ("food", "clutter", "guests")

    drive(s, {**strict, "firm_resolve": resolve})
    assert len(seen) == 1 and len(seen[0]) == 7
    r = s.responses()
    firm = [k for t, k in enumerate(KEYS) if INTENSITY[t] and r.acc[t] < N_LEVELS[t] - 1]
    assert sorted(firm) == ["clutter", "food", "guests"]
    for k in ("late_activity", "early_alarm", "in_room_audio", "borrowing"):
        t = TI[k]
        assert r.pref[t] == 0 and r.acc[t] == N_LEVELS[t] - 1   # "rather not, but OK"
        assert f"firm_downgraded:{k}" in r.flags
    assert (r.weight[[TI["food"], TI["clutter"], TI["guests"]]] == 4).all()


def test_no_resolution_within_budget():
    strict = {f"tol:{k}": (0, 0) for k in ("food", "clutter", "guests")}
    s = drive(Session(FLAT), strict)
    assert "firm_resolve" not in ids_of(s)
    assert FIRM_BUDGET == 3


def test_flexibility_asked_only_when_behaviour_exceeds_typical_tolerance():
    beh = {"late_activity": 3, "early_alarm": 1, "in_room_audio": 2, "guests": NOT_SURE,
           "clutter": 0, "food": 3, "borrowing": 1, "fan_ac": 4}
    s = drive(Session(FLAT), {f"beh:{k}": v for k, v in beh.items()})
    asked = sorted(i.split(":")[1] for i in ids_of(s) if i.startswith("flex:"))
    assert asked == ["food", "in_room_audio", "late_activity"]      # b > tau = 1, known, intensity
    r = s.responses()
    assert r.flex_asked.sum() == 3 and r.behaviour[TI["guests"]] == UNKNOWN
    assert r.flex[TI["guests"]] == UNKNOWN
    # a stricter cohort (lower typical tolerance) makes more flexibility questions relevant
    strict = CohortPriors(np.zeros(T, np.int8), DEFAULT_PRIORS.pref_typical)
    s2 = drive(Session(strict), {f"beh:{k}": v for k, v in beh.items()})
    assert sum(i.startswith("flex:") for i in ids_of(s2)) == 5


def test_flex_answer_is_stored_as_committed_floor():
    s = drive(Session(FLAT), {"beh:late_activity": 3, "flex:late_activity": 1})
    r = s.responses()
    t = TI["late_activity"]
    assert r.behaviour[t] == 3 and r.flex[t] == 1
    with pytest.raises(KeyError):
        s.answer("flex:clutter", 0)                       # never asked


def test_sleep_consistency_prompt_fires_and_can_be_kept_or_edited():
    s = drive(Session(FLAT), {"beh:late_activity": 4, "beh:early_alarm": 4})
    log = ids_of(s)
    # morning comes first now, so the check fires right after the (night) lights-off answer
    assert log.index("confirm:sleep") == log.index("beh:late_activity") + 1
    assert "confirmed:sleep" in s.responses().flags
    # edit path, but the student re-enters the same answer: asked once more, then never again
    s = drive(Session(FLAT), {"beh:late_activity": 4, "beh:early_alarm": 4,
                              "confirm:sleep": "edit:beh:late_activity"})
    log = ids_of(s)
    assert log.count("confirm:sleep") == 2 and log.count("beh:late_activity") == 3
    # edit path where the student corrects lights-off: no second prompt
    s = Session(FLAT)
    answers = {"beh:early_alarm": 4, "confirm:sleep": "edit:beh:late_activity"}
    late = iter([4, 1])
    answers["beh:late_activity"] = lambda it: next(late)
    drive(s, answers)
    assert s.responses().behaviour[TI["late_activity"]] == 1
    assert ids_of(s).count("confirm:sleep") == 1


def test_no_sleep_prompt_for_plausible_schedule():
    s = drive(Session(FLAT), {"beh:late_activity": 3, "beh:early_alarm": 3})
    assert not any(i.startswith("confirm:") for i in ids_of(s))


def test_rejecting_own_behaviour_gets_confirm_not_penalty():
    s = drive(Session(FLAT), {"beh:clutter": 3, "tol:clutter": (1, 2)})
    log = ids_of(s)
    assert log.index("confirm:own_vs_tol:clutter") == log.index("tol:clutter") + 1
    r = s.responses()
    t = TI["clutter"]
    assert r.pref[t] == 1 and r.acc[t] == 2 and r.behaviour[t] == 3   # stored as given
    # rather-not (pref) below own behaviour is normal and is not questioned
    s = drive(Session(FLAT), {"beh:clutter": 3, "tol:clutter": (1, 4)})
    assert not any(i.startswith("confirm:") for i in ids_of(s))


def test_not_sure_answers():
    s = drive(Session(FLAT), {"beh:fan_ac": NOT_SURE, "beh:late_activity": NOT_SURE,
                              "tol:clutter": NOT_SURE})
    log = ids_of(s)
    assert "tol:fan_ac" not in log and "flex:late_activity" not in log
    r = s.responses()
    assert r.behaviour[TI["late_activity"]] == UNKNOWN and r.flex[TI["late_activity"]] == UNKNOWN
    assert r.acc[TI["clutter"]] == N_LEVELS[TI["clutter"]] - 1     # not sure is never a firm limit
    assert "tolerance_not_sure:clutter" in r.flags


def test_invalid_answers_are_refused():
    s = Session(FLAT)
    it = s.next_item()
    with pytest.raises(ValueError):
        s.answer(it.id, 9)
    with pytest.raises(KeyError):
        s.answer("bws:0", ("food", "clutter"))
    s = drive(Session(FLAT), {"beh:clutter": 2})
    with pytest.raises(ValueError):
        s.answer("tol:clutter", (3, 1))


def test_edit_after_completion_reopens_what_it_affects():
    s = drive(Session(FLAT))
    assert s.complete and not any(i.startswith("flex:") for i in ids_of(s))
    s.answer("beh:guests", 3)                             # edit from the summary screen
    it = s.next_item()
    assert it is not None and it.id == "flex:guests"
    s.answer(it.id, 1)
    r = s.responses()
    assert r.behaviour[TI["guests"]] == 3 and r.flex[TI["guests"]] == 1


def test_time_and_item_tracking():
    s = drive(Session(FLAT))
    r = s.responses()
    assert r.n_items == len(s.log) >= 8 + 8 + 6 + 3 - 1   # fan tolerance may be skipped
    assert r.seconds > 0 and 2 < r.minutes < 10 and r.taps >= r.n_items


def test_running_priors_switch_from_default_to_cohort():
    rp = RunningPriors(min_n=5)
    truth = make_cohort(10, seed=2)
    assert rp.current() is DEFAULT_PRIORS
    for i in range(10):
        rp.add(run_session(SimulatedRespondent(truth, i), rp.current(), seed=i).responses())
    cur = rp.current()
    assert cur.n == 10 and cur.source == "answers so far"


# ---------------------------------------------------------------- profile and end to end

def test_summary_text_reads_back_limits_and_commitments():
    s = drive(Session(FLAT), {"beh:late_activity": 3, "flex:late_activity": 1,
                              "tol:food": (1, 2)})
    text = summary_text(s)
    assert text.startswith("Here's what we understood:")
    assert "firm limit \u2013 the loosest rule you can accept: vegetarian food only" in text
    assert "be done by 23:30" in text
    editable = {f.item_id for f in summary_fields(s) if f.item_id}
    assert {"beh:late_activity", "tol:food", "flex:late_activity"} <= editable


def test_profile_builder_feeds_the_matching_pipeline():
    truth = make_cohort(40, seed=5)
    rp = RunningPriors(prior=CohortPriors.from_cohort(make_cohort(200, seed=6)))
    sessions = []
    for i in range(truth.n):
        s = run_session(SimulatedRespondent(truth, i, REALISTIC, seed=9), rp.current(), seed=i)
        rp.add(s.responses())
        sessions.append(s)
    c = build_cohort(sessions, truth.ids)
    c.validate()
    assert c.n == 40 and c.meta["instrument_version"] == INSTRUMENT_VERSION
    res = run_job(c, make_rooms(40), time_limit=20)
    placed = {s for g in res.solve.groups for s in g}
    assert len(placed) >= 30
    assert set(range(40)) == placed | set(res.unplaced)


def test_sessions_are_deterministic():
    truth = make_cohort(25, seed=8)
    priors = CohortPriors.from_cohort(truth)

    def once():
        out = []
        for i in range(truth.n):
            s = run_session(SimulatedRespondent(truth, i, REALISTIC, seed=3), priors, seed=i)
            out.append((s.log, s.responses()))
        return out

    a, b = once(), once()
    for (la, ra), (lb, rb) in zip(a, b):
        assert la == lb
        for f in ("behaviour", "flex", "pref", "acc", "weight"):
            assert (getattr(ra, f) == getattr(rb, f)).all()
    ca, cb = build_cohort([r for _, r in a]), build_cohort([r for _, r in b])
    assert (ca.weight == cb.weight).all() and (ca.interests == cb.interests).all()


def test_changing_a_behaviour_re_asks_its_promise():
    """Regression: a promise is relative to the behaviour it was made from."""
    s = drive(Session(FLAT), {"beh:late_activity": 2, "flex:late_activity": 2})   # "I'd stay at 2"
    assert s.flex["late_activity"] == 2
    s.answer("beh:late_activity", 4)                       # edits behaviour from the summary
    assert "late_activity" not in s.flex
    assert s.next_item().id == "flex:late_activity"
    assert s.next_item().meta["norm"] == 3                 # nearest stricter rule, not the strictest
