"""cg344 - the project map (engine side): kind/status/note on the card, the layout file, groups that
are pictures only, links that stay today's links, and the routes."""
from __future__ import annotations

import json
import os
import stat

import pytest
from starlette.testclient import TestClient

from canongraph import cards as C, projectmap as PM
from canongraph import profile as P

NAMES = ("Larch", "Alder", "Sorrel", "Birch", "Linden", "Juniper", "Tamarisk", "Hawthorn")


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_SUPPORT_DIR", str(tmp_path / "support"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER"):
        monkeypatch.delenv(v, raising=False)
    C._CACHE.clear()
    for n in NAMES[:5]:
        P.create_profile(n, topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("Larch")
    import canongraph.server as Srv
    Srv._reset_backend()
    yield tmp_path
    Srv._reset_backend()
    C._CACHE.clear()


def _bytes(name):
    return C.path_for(name).read_bytes() if C.path_for(name).exists() else b""


def _cards_bytes():
    return {n: _bytes(n) for n in P.list_profiles()}


# ── rule 1: a line is a permission; a group is a picture ────────────────────────────────────────

def test_group_changes_never_touch_a_link_or_a_sharing_setting(home):
    C.link("Larch", "Alder")
    C.set_share("Birch", "open")
    before = _cards_bytes()
    g = {"id": "g1", "name": "Pursuits", "x": 0, "y": 0, "w": 500, "h": 300, "members": ["Larch", "Birch"]}
    PM.write({"groups": [g]})                                         # create + drop cards in
    PM.write({"groups": [dict(g, x=80, y=90, name="Renamed")]})       # move + rename
    PM.write({"groups": [dict(g, members=["Alder"])]})                # different members
    PM.write({"positions": {"Larch": {"x": 5, "y": 6}}})
    PM.write({"groups": []})                                          # delete
    assert _cards_bytes() == before                                   # not one card file changed
    assert C.load("Larch")["linked"] == ["Alder"] and C.share_of(C.load("Birch")) == "open"


def test_the_group_code_cannot_reach_the_link_functions():
    import inspect
    body = inspect.getsource(PM).split('"""', 2)[2]
    assert "cards.link(" not in body and "set_share(" not in body


def test_group_route_leaves_links_alone(home):
    C.link("Larch", "Alder")
    before = _cards_bytes()
    import canongraph.server as Srv
    c = TestClient(Srv.build_rest_app())
    r = c.post("/v1/projects/map", json={"groups": [{"id": "a", "name": "G", "x": 1, "y": 2, "w": 300, "h": 200,
                                                      "members": ["Larch", "Alder"]}]})
    assert r.status_code == 200 and r.json()["groups"][0]["members"] == ["Larch", "Alder"]
    assert _cards_bytes() == before


# ── rule 2: links are today's links ─────────────────────────────────────────────────────────────

def test_a_line_is_cards_link_and_shows_both_ways(home):
    C.link("Alder", "Birch")
    m = PM.read("Larch")
    by = {p["name"]: p for p in m["projects"]}
    assert by["Alder"]["links"] == ["Birch"] and by["Birch"]["links"] == ["Alder"] and by["Larch"]["links"] == []


def test_a_project_with_sharing_off_cannot_be_linked_and_the_engine_says_why(home):
    C.set_share("Sorrel", "off")
    with pytest.raises(ValueError, match="Not used by other projects"):
        C.link("Larch", "Sorrel")
    with pytest.raises(ValueError, match="Not used by other projects"):
        C.link("Sorrel", "Larch")
    import canongraph.server as Srv
    c = TestClient(Srv.build_rest_app())
    r = c.post("/v1/reading/card", json={"link": "Sorrel", "linked": True})
    assert r.status_code == 400 and "Not used by other projects" in r.json()["error"]
    assert not (C.load("Larch") or {}).get("linked")


def test_a_link_to_a_project_later_closed_off_can_still_be_removed(home):
    C.link("Larch", "Alder")
    C.set_share("Alder", "off")
    C.link("Larch", "Alder", on=False)
    assert C.load("Larch")["linked"] == [] and C.load("Alder")["linked"] == []


def test_the_card_route_links_two_projects_neither_open(home):
    import canongraph.server as Srv
    c = TestClient(Srv.build_rest_app())
    r = c.post("/v1/reading/card", json={"from": "Alder", "link": "Birch", "linked": True})
    assert r.status_code == 200
    assert C.load("Alder")["linked"] == ["Birch"] and C.load("Birch")["linked"] == ["Alder"]
    r = c.post("/v1/reading/card", json={"from": "Alder", "link": "Birch", "linked": False})
    assert C.load("Birch")["linked"] == []


# ── rule 3: kinds ───────────────────────────────────────────────────────────────────────────────

def test_existing_kind_values_stay_valid_and_new_ones_are_free_text(home):
    assert C.set_kind("Larch", "carveout")["kind"] == "carveout"
    assert {p["name"]: p for p in PM.read("Larch")["projects"]}["Larch"]["kind"] == "carveout"
    C.set_facts("Larch", kind="Technology due diligence")
    assert C.load("Larch")["kind"] == "Technology due diligence" and C.load("Larch")["kind_by"] == "person"
    assert len(PM.STARTER_KINDS) == 21 and PM.STARTER_KINDS[0] == "Technology due diligence"
    assert PM.STARTER_KINDS[-1] == "Other"


def test_kinds_can_be_added_renamed_and_removed_but_only_ones_a_person_added(home):
    PM.write({"kinds": {"add": "Pilot study"}})
    assert PM.read("Larch")["kinds"][-1] == "Pilot study"
    PM.write({"kinds": {"add": "pilot STUDY"}})                          # no duplicate
    assert PM.read("Larch")["kinds"].count("Pilot study") == 1 and len(PM.read("Larch")["kinds"]) == 22
    C.set_facts("Alder", kind="Pilot study")
    PM.write({"kinds": {"rename": {"from": "Pilot study", "to": "Trial run"}}})
    assert "Trial run" in PM.read("Larch")["kinds"] and C.load("Alder")["kind"] == "Trial run"
    with pytest.raises(ValueError):
        PM.write({"kinds": {"remove": "Internal"}})
    with pytest.raises(ValueError):
        PM.write({"kinds": {"rename": {"from": "Internal", "to": "Mine"}}})
    PM.write({"kinds": {"remove": "Trial run"}})
    assert "Trial run" not in PM.read("Larch")["kinds"]
    assert C.load("Alder")["kind"] == "Trial run"                       # shows the old word until changed
    assert {p["name"]: p for p in PM.read("Larch")["projects"]}["Alder"]["kind"] == "Trial run"


def test_hostile_text_is_one_clean_line_and_capped(home):
    evil = "Evil\n<script>alert(1)</script>\r\n" + "x" * 500
    C.set_facts("Larch", kind=evil, note=evil)
    c = C.load("Larch")
    assert "\n" not in c["kind"] and "\r" not in c["kind"] and len(c["kind"]) <= 60
    assert "\n" not in c["note"] and len(c["note"]) <= C.NOTE_CHARS_MAX
    assert c["kind"].startswith("Evil <script>")                         # kept as text, never run
    PM.write({"groups": [{"id": "g\n1", "name": evil, "x": 0, "y": 0, "w": 300, "h": 200, "members": []}],
              "kinds": {"add": evil}})
    lay = PM.load()
    assert "\n" not in lay["groups"][0]["name"] and len(lay["groups"][0]["name"]) <= 60
    assert "\n" not in lay["groups"][0]["id"]
    assert all("\n" not in k and len(k) <= 60 for k in lay["custom_kinds"])
    # numbers that are not numbers
    PM.write({"positions": {"Larch": {"x": "a", "y": float("nan")}, "Alder": {"x": 1e12, "y": -1e12}}})
    pos = PM.load()["positions"]
    assert "Larch" not in pos and pos["Alder"] == {"x": PM.COORD, "y": -PM.COORD}


# ── rule 4: status is a display fact ────────────────────────────────────────────────────────────

def test_closing_a_project_changes_nothing_but_the_status(home):
    C.link("Larch", "Alder")
    C.set_share("Alder", "open")
    before = C.load("Alder")
    PM.write({"projects": {"Alder": {"status": "closed"}}})
    after = C.load("Alder")
    assert after["status"] == "closed"
    for k in ("linked", "share", "kind", "names"):
        assert after.get(k) == before.get(k)
    assert C.load("Larch")["linked"] == ["Alder"]
    PM.write({"projects": {"Alder": {"status": "active"}}})
    assert C.status_of(C.load("Alder")) == "active"
    with pytest.raises(ValueError):
        PM.write({"projects": {"Alder": {"status": "archived"}}})


def test_a_closed_projects_link_still_answers(home):
    C.link("Larch", "Alder")
    cards = {"Larch": C.load("Larch"), "Alder": dict(C.load("Alder"), names=[["Corvid Rail"]])}
    here = [n for n, _c, _w in C.related("Larch", "anything at all", cards, mine=cards["Larch"])]
    PM.write({"projects": {"Alder": {"status": "closed"}}})
    cards2 = {"Larch": C.load("Larch"), "Alder": dict(C.load("Alder"), names=[["Corvid Rail"]])}
    assert cards2["Alder"]["status"] == "closed"
    now = [n for n, _c, _w in C.related("Larch", "anything at all", cards2, mine=cards2["Larch"])]
    assert here == now == ["Alder"]
    assert C.may_open(cards2["Larch"], cards2["Alder"], True)


def test_status_and_note_survive_a_rewrite_of_the_card(home):
    C.set_facts("Alder", status="closed", note="Parked until spring")
    kept = C._keep_person(C.load("Alder"), {"kind": None})
    assert kept["status"] == "closed" and kept["note"] == "Parked until spring"


def test_the_project_list_marks_closed_ones_for_the_dropdown(home):
    import canongraph.server as Srv
    C.set_facts("Birch", status="closed")
    rows = {m["name"]: m for m in Srv.memory_status()["memories"]}
    assert rows["Birch"]["status"] == "closed" and "status" not in rows["Alder"]


# ── rule 5: where it is stored ──────────────────────────────────────────────────────────────────

def test_the_layout_file_is_owner_only_whole_and_leaves_no_temp_file(home):
    PM.write({"positions": {"Larch": {"x": 10, "y": 20}}})
    p = PM.path()
    assert p.parent == home / "support" and p.name == "project-map.json"
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    assert [f.name for f in p.parent.iterdir()] == ["project-map.json"]
    json.loads(p.read_text())


@pytest.mark.parametrize("junk", ["", "{not json", "[1,2]", "null", '{"positions": 5, "groups": "x", "custom_kinds": {}}',
                                  '{"positions": {"Larch": {"x": "a"}}, "groups": [1, {"x": 1}]}', "\x00\x01"])
def test_a_damaged_layout_file_reads_as_an_empty_map(home, junk):
    PM.path().parent.mkdir(parents=True, exist_ok=True)
    PM.path().write_text(junk)
    m = PM.read("Larch")
    assert m["groups"] == [] and len(m["projects"]) == 5
    assert len(m["positions"]) == 5                                    # all placed automatically
    import canongraph.server as Srv
    assert TestClient(Srv.build_rest_app()).get("/v1/projects/map").status_code == 200
    PM.write({"positions": {"Larch": {"x": 1, "y": 1}}})              # and it can be written over
    assert PM.load()["positions"]["Larch"] == {"x": 1.0, "y": 1.0}


def test_a_vanished_project_is_dropped_and_a_new_one_is_placed_in_a_free_spot(home):
    PM.write({"positions": {n: {"x": 240.0 * i, "y": 0} for i, n in enumerate(("Larch", "Alder"))}})
    PM.write({"groups": [{"id": "g", "name": "G", "x": 480, "y": 0, "w": 300, "h": 200, "members": ["Larch", "Gone"]}]})
    lay = PM.load()
    lay["positions"]["Ghost"] = {"x": 9, "y": 9}                      # a project that no longer exists
    PM.save(lay)
    m = PM.read("Larch")
    assert "Ghost" not in m["positions"] and all(g["members"] == ["Larch"] for g in m["groups"])
    assert set(m["placed"]) == {"Sorrel", "Birch", "Linden"}           # the three nobody placed
    spots = [(p["x"], p["y"]) for p in m["positions"].values()]
    assert len(set(spots)) == len(spots)                               # no two on one spot
    for n in m["placed"]:                                              # none inside the group box
        p = m["positions"][n]
        assert not PM._hit(p["x"], p["y"], PM.CARD_W, PM.CARD_H, 480, 0, 300, 200)
    again = PM.read("Larch")
    assert again["positions"] == m["positions"]                        # stable
    assert not PM.path().read_text().count("Sorrel")                   # reading wrote nothing


# ── rule 6 and 7: routes, auth, speed ───────────────────────────────────────────────────────────

def test_get_and_post_shape(home):
    import canongraph.server as Srv
    C.link("Larch", "Alder")
    C.set_share("Sorrel", "off")
    c = TestClient(Srv.build_rest_app())
    got = c.get("/v1/projects/map").json()
    by = {p["name"]: p for p in got["projects"]}
    assert set(by) == set(NAMES[:5]) and got["active"] == "Larch" and by["Larch"]["active"] is True
    assert by["Larch"]["links"] == ["Alder"] and by["Sorrel"]["share"] == "off" and by["Larch"]["status"] == "active"
    assert {"groups", "positions", "kinds"} <= set(got)
    assert all("calls" not in p and "entities" not in p for p in got["projects"])
    r = c.post("/v1/projects/map", json={"projects": {"Alder": {"kind": "Cost take-out", "status": "closed", "note": "Hold"}}})
    a = {p["name"]: p for p in r.json()["projects"]}["Alder"]
    assert (a["kind"], a["status"], a["note"]) == ("Cost take-out", "closed", "Hold")
    assert c.post("/v1/projects/map", json={"projects": {"Nope": {"note": "x"}}}).status_code == 400
    assert c.post("/v1/projects/map", json={"projects": {"Alder": {"status": "gone"}}}).status_code == 400
    assert c.post("/v1/projects/map", json={"positions": 3}).status_code == 400


def test_the_map_read_opens_no_project_store(home, monkeypatch):
    import sqlite3
    import canongraph.server as Srv
    opened = []
    real = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: (opened.append(a), real(*a, **k))[1])
    monkeypatch.setattr(Srv, "_store", lambda *a, **k: opened.append("store") or pytest.fail("store opened"))
    monkeypatch.setattr(Srv, "_profile_counts", lambda *a, **k: opened.append("counts") or pytest.fail("counted"))
    PM.read("Larch")
    TestClient(Srv.build_rest_app()).get("/v1/projects/map")
    assert opened == []


def test_a_read_only_credential_cannot_write_but_can_read(home, monkeypatch):
    import canongraph.server as Srv
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    h = {"Authorization": "Bearer secret"}
    c = TestClient(Srv.build_http_app())
    assert c.get("/api/v1/projects/map").status_code == 401
    assert c.get("/api/v1/projects/map", headers=h).status_code == 200
    assert c.post("/api/v1/projects/map", headers=h, json={"groups": []}).status_code == 200
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert c.post("/api/v1/projects/map", headers=h, json={"groups": []}).status_code == 403
    assert c.get("/api/v1/projects/map", headers=h).status_code == 200
    monkeypatch.delenv("CG_READ_ONLY")
    monkeypatch.delenv("CG_AUTH_TOKEN")
    monkeypatch.setenv("CG_TOKENS", "carol:tokC:reader")
    c = TestClient(Srv.build_http_app())
    rh = {"Authorization": "Bearer tokC"}
    assert c.get("/api/v1/projects/map", headers=rh).status_code == 200
    assert c.post("/api/v1/projects/map", headers=rh, json={"groups": []}).status_code == 403


def test_the_route_is_on_the_proxy_allow_list():
    from pathlib import Path
    lst = (Path(__file__).resolve().parent.parent / "desktop" / "src-tauri" / "allowed_routes.txt").read_text().splitlines()
    assert "GET /api/v1/projects/map" in lst and "POST /api/v1/projects/map" in lst


def test_set_facts_refuses_a_project_that_does_not_exist(home):
    with pytest.raises(ValueError):
        C.set_facts("Nowhere", note="x")
