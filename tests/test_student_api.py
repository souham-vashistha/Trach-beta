"""Student survey API, end to end over HTTP (stdlib server on a free port, simulated respondents).

Run: python -m pytest -q tests/test_student_api.py
"""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import numpy as np
import pytest

from trach.instrument.adaptive import FIRM_BUDGET, KEYS
from trach.instrument.items import Item, Option
from trach.instrument.respondent import NO_NOISE, REALISTIC, SimulatedRespondent, run_session
from trach.model import INTENSITY, N_LEVELS, TOPIC_INDEX as TI
from trach.student_api import DONE, SurveyService, responses_json, serve
from trach.synth import make_cohort


@pytest.fixture(scope="module")
def server():
    svc = SurveyService(seed=11)
    srv = serve(svc, port=0)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield svc, f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def svc(server):
    return server[0]


@pytest.fixture
def base(server):
    return server[1]


def call(base, path, body=None, raw: bytes | None = None):
    data = raw if raw is not None else (None if body is None else json.dumps(body).encode())
    req = urllib.request.Request(base + path, data=data, method="GET" if data is None else "POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def ok(base, path, body=None):
    status, out = call(base, path, body)
    assert status == 200, out
    return out


def start(base, adult=True, roll="24ME0117"):
    tok = ok(base, "/api/session", {"roll_number": roll})["token"]
    screen = ok(base, f"/api/session/{tok}/consent", {"agree": True, "adult": adult})
    return tok, screen


def item_from_json(j: dict) -> Item:
    """Rebuild the engine Item a simulated respondent needs, from the JSON screen alone."""
    meta, opts = {}, tuple(Option(o["value"], o["label"]) for o in j["options"])
    if j["kind"] == "bws":
        meta["block"] = tuple(o["value"] for o in j["options"])
    elif j["kind"] == "firm_resolve":
        meta.update(firm=tuple(o["value"] for o in j["options"]), budget=j["budget"])
    elif j["kind"] == "flex":
        meta.update(behaviour=j["own_level"], norm=j["norm_level"])
    elif j["kind"] == "confirm":
        meta["edits"] = tuple(o["value"][5:] for o in j["options"] if o["value"].startswith("edit:"))
    elif j["kind"] == "tolerance":
        meta["input"] = "two_handle_ruler" if j["input"] == "ruler" else "single"
    return Item(j["id"], j["kind"], j["prompt"], opts, j["topic"], j["scene"], 0.0, meta)


def to_json(v):
    if isinstance(v, (tuple, list)):
        return [to_json(x) for x in v]
    if isinstance(v, np.integer):
        return int(v)
    return v


def drive_http(base, tok, screen, answer_fn, steps=None):
    """Answer screens until done (or exactly ``steps`` screens). ``answer_fn(item_json) -> value``."""
    for _ in range(steps or 200):
        if screen["done"]:
            return screen
        it = screen["item"]
        screen = ok(base, f"/api/session/{tok}/answer", {"item_id": it["id"], "value": answer_fn(it)})
    if steps:
        return screen
    raise AssertionError("session did not finish")


def neutral(answers=None):
    """Scripted student: answers[item_id] if given, else level 0 / no limits / first-last / keep."""
    answers = answers or {}

    def fn(it):
        if it["id"] in answers:
            return answers[it["id"]]
        k = it["kind"]
        if k == "tolerance":
            return [it["no_limit"], it["no_limit"]] if it["input"] == "ruler" else 3
        if k == "bws":
            return [it["options"][0]["value"], it["options"][-1]["value"]]
        if k == "flex":
            return it["own_level"]
        if k == "confirm":
            return "keep"
        if k in ("firm_resolve", "interests"):
            return []
        return it["options"][0]["value"]
    return fn


# ---------------------------------------------------------------- end to end

@pytest.mark.parametrize("row,seed,noise", [(0, 1, REALISTIC), (3, 2, REALISTIC), (7, 3, REALISTIC),
                                            (12, 4, REALISTIC), (21, 5, NO_NOISE), (30, 6, REALISTIC)])
def test_http_session_matches_engine_session_for_simulated_respondent(svc, base, row, seed, noise):
    truth = make_cohort(40, seed=13)
    resp = SimulatedRespondent(truth, row, noise, seed=seed)
    tok, screen = start(base)
    kinds = set()
    for _ in range(200):
        assert 0.0 <= screen["progress"]["fraction"] <= 1.0
        if screen["done"]:
            break
        it = screen["item"]
        kinds.add(it["kind"])
        assert it["kind"] != "behaviour" or it["scene"], "every behaviour screen carries its scene line"
        value = to_json(resp.respond(item_from_json(it)))
        screen = ok(base, f"/api/session/{tok}/answer", {"item_id": it["id"], "value": value})
    assert screen["done"] and screen["chapter"] == DONE
    assert {"behaviour", "tolerance", "bws"} <= kinds
    summary = ok(base, f"/api/session/{tok}/summary")
    assert summary["fields"] and all(f["text"] for f in summary["fields"])
    conf = ok(base, f"/api/session/{tok}/submit", {})

    st = svc.sessions[tok]
    direct = run_session(SimulatedRespondent(truth, row, noise, seed=seed), st.priors, seed=st.seed).responses()
    assert conf["responses"] == responses_json(direct)
    stored = svc.submitted[tok]["engine"]
    for f in ("behaviour", "flex", "pref", "acc", "weight", "flex_asked", "pref_answered", "bws_order"):
        assert np.array_equal(getattr(stored, f), getattr(direct, f)), f
    assert (stored.sociability, stored.interests, stored.conflict_style, stored.flags) == \
        (direct.sociability, direct.interests, direct.conflict_style, direct.flags)
    assert [s["title"] for s in conf["steps"]] == ["Survey closes", "Rooms announced", "Move-in",
                                                   "Two-week check-in"]
    assert all(s["date"]["iso"] for s in conf["steps"])
    # no score, label or example roommate anywhere in what the student receives
    text = json.dumps([summary, conf]).lower()
    assert "score" not in text and "compatib" not in text and "personality" not in text


def test_progress_estimate_is_honest_and_does_not_reward_quiet_answers(base):
    tok, s0 = start(base)
    left0 = s0["progress"]["seconds_left"]
    assert 5 * 60 <= left0 <= 8 * 60
    a = ok(base, f"/api/session/{tok}/answer", {"item_id": "beh:early_alarm", "value": 0})
    ok(base, f"/api/session/{tok}/back", {})
    b = ok(base, f"/api/session/{tok}/answer", {"item_id": "beh:early_alarm", "value": 4})
    # until the topic is finished, a quieter answer does not shorten the estimate
    assert a["progress"]["seconds_left"] == b["progress"]["seconds_left"] < left0


def test_back_undoes_last_answer_and_prefills_it(base):
    tok, s = start(base)
    s = ok(base, f"/api/session/{tok}/answer", {"item_id": "beh:early_alarm", "value": 2})
    assert s["item"]["id"] == "tol:early_alarm" and s["can_go_back"]
    s = ok(base, f"/api/session/{tok}/back", {})
    assert s["item"]["id"] == "beh:early_alarm"
    assert s["item"]["has_previous"] and s["item"]["previous"] == 2
    assert not s["can_go_back"]
    status, err = call(base, f"/api/session/{tok}/back", {})
    assert status == 400 and "first question" in err["error"]


def test_back_works_on_best_worst_screens(base):
    tok, s = start(base)
    fn = neutral()
    while s["item"]["kind"] != "bws":
        s = ok(base, f"/api/session/{tok}/answer", {"item_id": s["item"]["id"], "value": fn(s["item"])})
    first = s["item"]["id"]
    s = ok(base, f"/api/session/{tok}/answer", {"item_id": first, "value": fn(s["item"])})
    s = ok(base, f"/api/session/{tok}/back", {})
    assert s["item"]["id"] == first and s["item"]["previous"] == fn(s["item"])


# ---------------------------------------------------------------- summary edits

def test_edit_from_summary_reopens_item_and_reruns_sleep_check(base):
    tok, s = start(base)
    s = drive_http(base, tok, s, neutral({"beh:late_activity": 1, "beh:early_alarm": 4}))
    fields = ok(base, f"/api/session/{tok}/summary")["fields"]
    f = next(x for x in fields if x["item_id"] == "beh:late_activity")
    assert f["editable"] and "23:00" in f["text"]
    s = ok(base, f"/api/session/{tok}/edit", {"field_id": f["field_id"]})
    assert s["item"]["id"] == "beh:late_activity" and s["item"]["editing"]
    assert s["item"]["previous"] == 1
    # lights off after 01:30 with an alarm before 05:00: the sleep check fires again
    s = ok(base, f"/api/session/{tok}/answer", {"item_id": "beh:late_activity", "value": 4})
    assert s["item"]["kind"] == "confirm" and s["item"]["check"] == "sleep"
    assert s["item"]["options"][0] == {"value": "keep", "label": "Yes, that's right"}
    # behaviour now above the typical tolerance: the engine asks the promise question too
    s = ok(base, f"/api/session/{tok}/answer", {"item_id": s["item"]["id"], "value": "keep"})
    # the earlier promise ("not reliably - I'd stay at 23:30") no longer fits: asked again,
    # with options rebuilt for the new level and no stale pre-selection
    it = s["item"]
    assert it["id"] == "flex:late_activity" and it["editing"] and it["own_level"] == 4
    assert it["options"][0]["value"] == 4 and not it["has_previous"]
    s = ok(base, f"/api/session/{tok}/answer", {"item_id": it["id"], "value": 4})
    assert s["done"]
    texts = [x["text"] for x in ok(base, f"/api/session/{tok}/summary")["fields"]]
    assert any("after 01:30" in t for t in texts)
    assert any("rather not change" in t for t in texts)
    conf = ok(base, f"/api/session/{tok}/submit", {})
    assert conf["responses"]["topics"]["late_activity"]["flex"] == 4


def test_edit_tolerance_from_summary_reruns_own_vs_tolerance_check(base):
    tok2, s2 = start(base)
    s2 = drive_http(base, tok2, s2, neutral({"beh:clutter": 3, "tol:clutter": [1, 4]}))
    tol = next(x for x in ok(base, f"/api/session/{tok2}/summary")["fields"] if x["item_id"] == "tol:clutter")
    s2 = ok(base, f"/api/session/{tok2}/edit", {"field_id": tol["field_id"]})
    assert s2["item"]["id"] == "tol:clutter" and s2["item"]["previous"] == [1, 4]
    s2 = ok(base, f"/api/session/{tok2}/answer", {"item_id": "tol:clutter", "value": [1, 2]})
    assert s2["item"]["id"] == "confirm:own_vs_tol:clutter"
    assert {"value": "edit:tol:clutter", "label": "Change what I'm OK with"} in s2["item"]["options"]


def test_edit_cancel_and_bad_fields(base):
    tok, s = start(base)
    s = drive_http(base, tok, s, neutral())
    status, err = call(base, f"/api/session/{tok}/edit", {"field_id": "beh:nope#0"})
    assert status == 400 and "summary" in err["error"]
    fields = ok(base, f"/api/session/{tok}/summary")["fields"]
    locked = [x for x in fields if not x["editable"]]
    for x in locked:
        status, err = call(base, f"/api/session/{tok}/edit", {"field_id": x["field_id"]})
        assert status == 400
    s = ok(base, f"/api/session/{tok}/edit", {"field_id": fields[0]["field_id"]})
    assert s["item"]["editing"]
    status, err = call(base, f"/api/session/{tok}/submit", {})
    assert status == 409
    s = ok(base, f"/api/session/{tok}/edit", {"cancel": True})
    assert s["done"]


# ---------------------------------------------------------------- firm limits

def test_firm_limit_budget_resolution_path(base):
    tok, s = start(base)
    strict = {f"tol:{k}": [0, 1] for k in ("late_activity", "early_alarm", "in_room_audio", "guests", "clutter")}
    strict_keys = [k[4:] for k in strict]
    fn = neutral(strict)
    for _ in range(100):
        it = s["item"]
        if it["kind"] == "tolerance" and it["input"] == "ruler":
            assert it["start"] == [None, it["no_limit"]], "OK-up-to handle starts at 'no limit'"
        if it["kind"] == "firm_resolve":
            break
        s = ok(base, f"/api/session/{tok}/answer", {"item_id": it["id"], "value": fn(it)})
    it = s["item"]
    assert it["kind"] == "firm_resolve" and it["budget"] == FIRM_BUDGET == 3
    assert [o["value"] for o in it["options"]] == strict_keys
    assert it["prompt"].startswith("You've marked something as 'not OK for me' in 5 topics")
    for bad, msg in (([*strict_keys[:4]], "up to 3"), (["food"], "listed"), (["guests", "guests"], "listed"),
                     ("guests", "Choose up to")):
        status, err = call(base, f"/api/session/{tok}/answer", {"item_id": "firm_resolve", "value": bad})
        assert status == 400 and msg in err["error"], (bad, err)
    keep = ["late_activity", "early_alarm", "guests"]
    s = ok(base, f"/api/session/{tok}/answer", {"item_id": "firm_resolve", "value": keep})
    assert s["item"]["kind"] == "bws"
    s = drive_http(base, tok, s, neutral())
    conf = ok(base, f"/api/session/{tok}/submit", {})
    topics = conf["responses"]["topics"]
    for k in strict_keys:
        L = int(N_LEVELS[TI[k]] - 1)
        assert (topics[k]["acc"] < L) == (k in keep), k
        assert topics[k]["pref"] == 0
    assert {f"firm_downgraded:{k}" for k in ("in_room_audio", "clutter")} <= set(conf["responses"]["flags"])


def test_ruler_tells_student_about_firm_limits_elsewhere_and_fan_choices_say_if_firm(base):
    tok, s = start(base)
    s = drive_http(base, tok, s, neutral({"beh:fan_ac": 0}), steps=8)   # 8 behaviour screens
    seen_fan = False
    for _ in range(20):
        it = s["item"]
        if it["id"] == "tol:early_alarm":
            assert it["firm_elsewhere"] == ["Lights and activity late at night"]
        if it["id"] == "tol:fan_ac":
            seen_fan = True
            firm = {o["value"]: o["firm"] for o in it["options"]}
            assert firm == {1: True, 2: True, 3: False}     # ideal "off": 1-2 steps is a limit
            assert it["not_sure"] is not None
            break
        v = [0, 1] if it["id"] == "tol:late_activity" else neutral()(it)
        s = ok(base, f"/api/session/{tok}/answer", {"item_id": it["id"], "value": v})
    assert seen_fan


# ---------------------------------------------------------------- consent and validation

def test_under_18_records_pending_guardian_consent(svc, base):
    tok, s = start(base, adult=False)
    st = svc.sessions[tok]
    assert st.consent["guardian_consent"] == "pending" and "STUB" in st.consent["guardian_stub"]
    s = drive_http(base, tok, s, neutral())
    conf = ok(base, f"/api/session/{tok}/submit", {})
    assert conf["guardian_consent"] == "pending" and "guardian" in conf["guardian_note"]
    assert svc.submitted[tok]["usable_for_matching"] is False
    tok2, _ = start(base, adult=True)
    assert svc.sessions[tok2].consent["guardian_consent"] == "not_needed"


def test_consent_is_required_and_opting_out_is_allowed(base):
    out = ok(base, "/api/session", {})
    tok = out["token"]
    assert out["consent"]["how_used"] and "normal week" in out["consent"]["honesty"]
    assert 5 <= out["minutes"] <= 8
    status, err = call(base, f"/api/session/{tok}/next")
    assert status == 409 and "agree" in err["error"]
    status, err = call(base, f"/api/session/{tok}/consent", {"agree": True})
    assert status == 400 and "18" in err["error"]
    status, err = call(base, f"/api/session/{tok}/consent", {"agree": "yes", "adult": True})
    assert status == 400
    out = ok(base, f"/api/session/{tok}/consent", {"agree": False})
    assert out["opted_out"] and "usual way" in out["message"]
    status, err = call(base, f"/api/session/{tok}/next")
    assert status == 409 and "usual placement" in err["error"]


def test_validation_errors_return_400_with_human_message(base):
    tok, s = start(base)
    p = f"/api/session/{tok}/answer"
    cases = [
        ({"item_id": "beh:early_alarm", "value": 9}, 400),
        ({"item_id": "beh:early_alarm", "value": True}, 400),
        ({"item_id": "beh:early_alarm", "value": 1.0}, 400),
        ({"item_id": "beh:early_alarm", "value": "2"}, 400),
        ({"item_id": "beh:early_alarm"}, 400),
        ({"item_id": "beh:guests", "value": 1}, 409),          # not the open question
    ]
    for body, code in cases:
        status, err = call(base, p, body)
        assert status == code, (body, err)
        assert err["error"][0].isupper() and len(err["error"]) > 15
    status, err = call(base, p, raw=b"{not json")
    assert status == 400 and "try again" in err["error"]
    status, err = call(base, p, raw=b"[1, 2]")
    assert status == 400
    status, err = call(base, "/api/session/" + "x" * 24 + "/next")
    assert status == 404 and "link" in err["error"]
    status, err = call(base, "/api/session", {"roll_number": "<script>"})
    assert status == 400 and "roll number" in err["error"]
    status, err = call(base, f"/api/session/{tok}/summary")
    assert status == 409
    status, err = call(base, f"/api/session/{tok}/submit", {})
    assert status == 409 and "questions left" in err["error"]
    # ruler and best-worst
    s = drive_http(base, tok, s, neutral(), steps=1)          # the day starts with the alarm
    assert s["item"]["id"] == "tol:early_alarm"
    for v, msg in (([3, 1], "at or before"), ([0, 5], "off the end"), ([0], "Tap"), (["0", 4], "Tap"),
                   (None, None)):
        status, err = call(base, p, {"item_id": "tol:early_alarm", "value": v})
        if v is None:      # "Not sure" is allowed on the ruler
            assert status == 200
            ok(base, f"/api/session/{tok}/back", {})
        else:
            assert status == 400 and msg in err["error"], (v, err)
    fn = neutral()
    while s["item"]["kind"] != "bws":
        s = ok(base, p, {"item_id": s["item"]["id"], "value": fn(s["item"])})
    it = s["item"]
    a, b = it["options"][0]["value"], it["options"][1]["value"]
    outside = next(k for k in KEYS if k not in {o["value"] for o in it["options"]})
    for v, msg in (([a, a], "different"), ([a, outside], "four cards"), ([a], "Pick one")):
        status, err = call(base, p, {"item_id": it["id"], "value": v})
        assert status == 400 and msg in err["error"], (v, err)
    status, s = call(base, p, {"item_id": it["id"], "value": {"most": a, "least": b}})
    assert status == 200
    # sociability has no "not sure" in the engine
    while s["item"]["kind"] != "sociability":
        s = ok(base, p, {"item_id": s["item"]["id"], "value": fn(s["item"])})
    assert s["item"]["not_sure"] is None
    status, err = call(base, p, {"item_id": "sociability", "value": None})
    assert status == 400


def test_submitted_answers_are_locked(base):
    tok, s = start(base)
    drive_http(base, tok, s, neutral())
    first = ok(base, f"/api/session/{tok}/submit", {})
    again = ok(base, f"/api/session/{tok}/submit", {})
    assert again["submitted_at"] == first["submitted_at"]
    fields = ok(base, f"/api/session/{tok}/summary")["fields"]
    status, err = call(base, f"/api/session/{tok}/edit", {"field_id": fields[0]["field_id"]})
    assert status == 409 and "hostel office" in err["error"]


def test_chapters_follow_progress_only(base):
    """The chapter (time of day) a student is in depends on which topic they are on, never
    on what they answered: a quiet and a loud student see the same chapter on every topic's
    first screen, following the story order, and both end in the same final chapter.
    (Their screen counts can differ: louder habits get promise questions.)"""
    from trach.instrument.items import STORY
    expected = {k: i for i, (_, ks) in enumerate(STORY) for k in ks}
    seen = []
    for level in (0, 4):
        tok, s = start(base)
        firsts = {}
        fn = neutral({f"beh:{k}": min(level, int(N_LEVELS[TI[k]] - 1)) for k in KEYS if INTENSITY[TI[k]]})
        for _ in range(200):
            if s["done"]:
                break
            it = s["item"]
            if it["kind"] == "behaviour":
                firsts[it["topic"]] = s["chapter"]
                assert it["scene"], "each topic's first screen carries its scene line"
            elif it["kind"] in ("tolerance", "flex"):
                assert not it["scene"], "the scene line is shown once per topic"
            s = ok(base, f"/api/session/{tok}/answer", {"item_id": it["id"], "value": fn(it)})
        assert s["done"] and s["chapter"] == DONE
        assert firsts == expected
        seen.append(firsts)
    assert seen[0] == seen[1]


def test_static_app_is_served_and_small(base):
    with urllib.request.urlopen(base + "/", timeout=10) as r:
        html = r.read().decode()
    assert "<html" in html and "app.js" in html
    total = 0
    for f in ("index.html", "app.js", "styles.css"):
        with urllib.request.urlopen(f"{base}/{f}", timeout=10) as r:
            body = r.read()
            total += len(body)
            assert b"http://" not in body.replace(b"http://www.w3.org", b"") and b"https://" not in body
    assert total < 100_000
