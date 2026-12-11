"""Warden console API, end to end over HTTP (stdlib server on a free port, fictional students)."""
from __future__ import annotations

import csv
import io
import json
import threading
import time
import urllib.error
import urllib.request

import pytest

from trach.api import Hostel, serve

N = 60


@pytest.fixture(scope="module")
def base():
    hostel = Hostel(N, seed=3, time_limit=10)
    srv = serve(hostel, port=0)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def call(base, path, body=None):
    """GET (body None) or POST JSON. Returns (status, parsed JSON or text, headers)."""
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, method="GET" if body is None else "POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw, status, headers = r.read().decode(), r.status, r.headers
    except urllib.error.HTTPError as e:
        raw, status, headers = e.read().decode(), e.code, e.headers
    is_json = headers.get("Content-Type", "").startswith("application/json")
    return status, json.loads(raw) if is_json else raw, headers


def ok(base, path, body=None):
    status, out, _ = call(base, path, body)
    assert status == 200, out
    return out


def room_of(state, sid):
    return next(r for r in state["rooms"] if any(m["id"] == sid for m in r["members"]))


def find_edits(base, state, want=lambda v: True):
    """Search the draft for one swap the engine blocks on a firm limit and one it allows
    (and that satisfies ``want``)."""
    rooms = [r for r in state["rooms"] if not r["flags"]["locked"]]
    blocked = allowed = None
    for i, ra in enumerate(rooms):
        for rb in rooms[i + 1:]:
            a, b = ra["members"][0]["id"], rb["members"][0]["id"]
            t0 = time.perf_counter()
            v = ok(base, "/api/validate", {"edit": ["swap", a, b]})
            assert time.perf_counter() - t0 < 0.2, "live validation must stay under 200 ms"
            if not v["allowed"] and blocked is None and any("firm limit" in r for r in v["reasons"]):
                blocked = v
            if v["allowed"] and allowed is None and want(v):
                allowed = v
            if blocked and allowed:
                return blocked, allowed
    raise AssertionError("no blocked/allowed pair found")


def hurts_everyone(v):
    """An override that leaves nobody better off and one mover clearly worse: the kind
    of change a student later asks to undo through the swap exchange."""
    _, a, b = v["edit"]
    d = v["burden_delta"]
    return min(d.values()) >= 0 and max(d[a], d[b]) >= 0.5


def test_warden_flow_end_to_end(base):
    # --- state before any job
    s = ok(base, "/api/state")
    assert s["hostel"]["students"] == N + 2          # two constructed edge cases appended
    assert 0 < s["hostel"]["survey"]["completion"] <= 1
    assert s["rooms"] == [] and s["version"] == 0

    # --- run
    run = ok(base, "/api/run", {"mode": "automatic"})
    assert run["placed"] > 0.9 * N
    s = ok(base, "/api/state")
    assert s["version"] == run["version"] and len(s["rooms"]) == run["rooms"]
    placed = [m["id"] for r in s["rooms"] for m in r["members"]]
    assert len(placed) == len(set(placed)) == s["placed"]
    assert all(2 <= len(r["members"]) <= r["capacity"] for r in s["rooms"])
    queue = {g["code"]: g for g in s["exceptions"]}
    assert f"S03-{N:05d}" in [x["id"] for x in queue["firm incompatibility"]["students"]]
    assert all(g["action"] for g in s["exceptions"])
    assert s["exception_count"] == s["hostel"]["students"] - s["placed"]

    # --- room card
    r0 = s["rooms"][0]
    card = ok(base, f"/api/room/{r0['room_id']}")
    for key in ("aligned", "commitments", "adaptations", "talk_about_first",
                "burden_per_student", "how_they_raise_issues"):
        assert key in card["card"]
    assert "not a prediction" in card["card"]["note"]
    assert card["agreement"] and card["agreement"][-1].startswith("If something isn't working")
    assert {m["id"] for m in card["members"]} == set(card["card"]["burden_per_student"])

    # --- validate: one blocked (names whose firm limit), one allowed (with burden deltas)
    blocked, allowed = find_edits(base, s, hurts_everyone)
    assert blocked["burden_delta"] == {}
    assert any("'s firm limit on '" in r for r in blocked["reasons"])
    assert allowed["burden_delta"] and allowed["reasons"][-1].startswith("OK")

    # --- apply: blocked refused, bad reason refused, allowed applied and logged
    status, out, _ = call(base, "/api/apply", {"edit": blocked["edit"], "reason_code": "other"})
    assert status == 409
    status, out, _ = call(base, "/api/apply", {"edit": allowed["edit"], "reason_code": "because"})
    assert status == 400
    burden = lambda st: {m["id"]: m["burden"] for r in st["rooms"] for m in r["members"]}  # noqa: E731
    before = burden(s)
    applied = ok(base, "/api/apply", {"edit": allowed["edit"], "reason_code": "personal_knowledge",
                                      "note": "know them from orientation", "version": s["version"]})
    assert applied["version"] == s["version"] + 1
    status, out, _ = call(base, "/api/apply", {"edit": allowed["edit"], "reason_code": "other",
                                               "version": s["version"]})
    assert status == 409, "a stale version must be refused"
    _, a, b = allowed["edit"]
    s = ok(base, "/api/state")
    ra, rb = room_of(s, a), room_of(s, b)
    assert ra["flags"]["edited"] and rb["flags"]["edited"]
    assert s["overrides"]["by_reason"]["personal_knowledge"] == 1
    # Burden deltas shown before applying are each student's real change, movers included.
    after = burden(s)
    assert {k: round(after[k] - before[k], 1) for k in allowed["burden_delta"]} == allowed["burden_delta"]
    worse = [m for r in s["rooms"] for m in r["members"] if m["since_run"] >= 0.5]
    assert a in {m["id"] for m in worse} or b in {m["id"] for m in worse}

    # --- swap exchange: the students the override made worse off ask to move. A fresh
    # draft is exchange-stable, so the swap found is the one that undoes the override.
    req = [m["id"] for m in worse if m["id"] in (a, b)]
    vol = [x for x in (a, b) if x not in req]
    sw = ok(base, "/api/swaps", {"requesters": req, "volunteers": vol})
    assert sw["proposals"], "expected the swap that undoes the override"
    for p in sw["proposals"]:
        assert all(p["gains"][c["student"]] >= 0.5 for c in p["cycle"] if c["requested"])
        assert all(g >= 0 for g in p["gains"].values()), "nobody may lose in a swap"
    undo = next(p for p in sw["proposals"] if {c["student"] for c in p["cycle"]} == {a, b})
    v = s["version"]
    applied = ok(base, "/api/swaps/apply", {"indices": [undo["index"]]})
    assert applied["applied"] == 1 and applied["version"] == v + 1
    status, _, _ = call(base, "/api/swaps/apply", {"indices": [0]})
    assert status == 409, "proposals go stale once the draft changes"
    s = ok(base, "/api/state")
    assert room_of(s, a)["room_id"] == rb["room_id"] and room_of(s, b)["room_id"] == ra["room_id"]
    assert all(m["since_run"] <= 0 for r in s["rooms"] for m in r["members"] if m["id"] in (a, b))

    # --- another override, lock its rooms, rerun: locked rooms kept, few rooms change
    _, allowed = find_edits(base, s)
    ok(base, "/api/apply", {"edit": allowed["edit"], "reason_code": "accommodation"})
    s = ok(base, "/api/state")
    ra, rb = room_of(s, allowed["edit"][1]), room_of(s, allowed["edit"][2])
    for r in (ra, rb):
        assert ok(base, "/api/lock", {"room_id": r["room_id"], "locked": True})["locked"]
    before = {r["room_id"]: sorted(m["id"] for m in r["members"]) for r in s["rooms"]}
    rerun = ok(base, "/api/rerun", {})
    assert rerun["locked_kept"]
    s = ok(base, "/api/state")
    after = {r["room_id"]: sorted(m["id"] for m in r["members"]) for r in s["rooms"]}
    for r in (ra, rb):
        assert after[r["room_id"]] == before[r["room_id"]]
        assert next(x for x in s["rooms"] if x["room_id"] == r["room_id"])["flags"]["locked"]
    # Kept groups keep their room number, so "changed" is visible door by door.
    assert rerun["rooms_changed"] == sum(after[k] != before.get(k) for k in after)
    assert rerun["rooms_changed"] <= max(4, len(after) // 5)

    # --- approve, then the draft is frozen
    s = ok(base, "/api/state")
    appr = ok(base, "/api/approve", {})
    assert appr["approved"], appr["checks"]
    assert all(c["ok"] for c in appr["checks"])
    assert appr["approval"]["version"] == s["version"] and len(appr["approval"]["sha256"]) == 64
    status, out, _ = call(base, "/api/apply", {"edit": allowed["edit"], "reason_code": "other"})
    assert status == 409 and "frozen" in out["error"]

    # --- export: every placed student exactly once, in their room
    status, text, headers = call(base, "/api/export.csv")
    assert status == 200 and headers["X-Trach-Approved"] == "yes"
    rows = list(csv.DictReader(io.StringIO(text)))
    assert list(rows[0]) == ["room_id", "student_id"]
    ids = [r["student_id"] for r in rows]
    assert len(ids) == len(set(ids)) == s["placed"]
    want = {(r["room_id"], m["id"]) for r in s["rooms"] for m in r["members"]}
    assert {(r["room_id"], r["student_id"]) for r in rows} == want

    # --- audit log
    events = ok(base, "/api/events")["events"]
    actions = [e["action"] for e in events]
    for a in ("run", "apply_edit", "lock", "rerun", "propose_swaps", "apply_swap", "approve"):
        assert a in actions, a
    assert all(e["actor"] == "warden" and e["ts"] for e in events)
    edit_ev = next(e for e in events if e["action"] == "apply_edit")
    assert edit_ev["payload"]["reason_code"] == "personal_knowledge"
    assert edit_ev["payload"]["note"] == "know them from orientation"


def test_static_console_and_errors(base):
    status, html, headers = call(base, "/")
    assert status == 200 and "warden console" in html.lower()
    assert call(base, "/app.js")[0] == 200
    assert call(base, "/../trach/api.py")[0] == 404
    assert call(base, "/api/nope")[0] == 404
    assert call(base, "/api/room/X-999")[0] in (404, 409)
    assert call(base, "/api/validate", {"edit": ["teleport", "a", "b"]})[0] in (400, 409)


def test_manual_mode_needs_room_numbers_before_approval():
    h = Hostel(N, seed=4, time_limit=10)
    h.run("manual")
    assert all(e.room_number is None for e in h.entries.values())
    res = h.approve()
    assert not res["approved"]
    assert not next(c for c in res["checks"] if "room number" in c["check"])["ok"]
    free = {}
    for r in h.rooms:
        free.setdefault(r.capacity, []).append(r.room_id)
    for key, e in list(h.entries.items()):
        h.assign(key, free[len(e.group)].pop(0))
    assert h.approve()["approved"]


def test_placing_an_exception_student_needs_a_free_bed_and_a_feasible_room():
    h = Hostel(N, seed=3, time_limit=10)
    h.run()
    unplaced = f"S03-{N:05d}"          # constructed: firm limits no one meets
    full = next(iter(h.entries))
    assert "full" in h.validate(["move", unplaced, full])["reasons"][0]
    # Open a bed by hand, as if a student in a triple had withdrawn.
    key, e = next((k, e) for k, e in h.entries.items() if e.capacity == 3)
    e.group = e.group[:2]
    res = h.validate(["move", unplaced, key])
    assert not res["allowed"] and any("firm limit" in r or "no setting" in r for r in res["reasons"])
