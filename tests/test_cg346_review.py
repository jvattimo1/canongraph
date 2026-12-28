"""cg346 - independent review of the project map (cg344). A link is a permission: these try to
break who may link, what the map writes, and how the card files are written."""
from __future__ import annotations

import json
import os
import stat
import threading
import time

import pytest
from starlette.testclient import TestClient

from canongraph import cards as C, projectmap as PM
from canongraph import profile as P

NAMES = ("Larch", "Alder", "Sorrel", "Birch", "Linden")


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_SUPPORT_DIR", str(tmp_path / "support"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CANONGRAPH_LOCK_MEMORIES"):
        monkeypatch.delenv(v, raising=False)
    C._CACHE.clear()
    for n in NAMES:
        P.create_profile(n, topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("Larch")
    import canongraph.server as Srv
    Srv._reset_backend()
    yield tmp_path
    Srv._reset_backend()
    C._CACHE.clear()


def _linked(n):
    return (C.load(n) or {}).get("linked") or []


def _http(monkeypatch, tokens):
    import canongraph.server as Srv
    monkeypatch.setenv("CG_TOKENS", tokens)
    return TestClient(Srv.build_http_app())


# ── 1. who may link ─────────────────────────────────────────────────────────────────────────────

def test_a_writer_token_cannot_link_two_projects_it_could_not_link_before(home, monkeypatch):
    """Before cg344 a writer token could link only the OPEN project (switching needs admin). `from`
    must not let it link or unlink two other projects."""
    c = _http(monkeypatch, "bob:tokB:writer,alice:tokA:admin")
    w, a = {"Authorization": "Bearer tokB"}, {"Authorization": "Bearer tokA"}
    r = c.post("/api/v1/reading/card", headers=w, json={"from": "Alder", "link": "Birch", "linked": True})
    assert r.status_code == 403 and _linked("Alder") == [] and _linked("Birch") == []
    C.link("Alder", "Birch")
    r = c.post("/api/v1/reading/card", headers=w, json={"from": "Alder", "link": "Birch", "linked": False})
    assert r.status_code == 403 and _linked("Alder") == ["Birch"]
    # unchanged: the writer may still link the open project, as before this diff
    assert c.post("/api/v1/reading/card", headers=w, json={"link": "Sorrel"}).status_code == 200
    assert _linked("Larch") == ["Sorrel"]
    # `from` naming the open project is the same as no `from`
    assert c.post("/api/v1/reading/card", headers=w, json={"from": "Larch", "link": "Linden"}).status_code == 200
    # an admin (the desktop's own token is admin) may
    r = c.post("/api/v1/reading/card", headers=a, json={"from": "Alder", "link": "Birch", "linked": False})
    assert r.status_code == 200 and _linked("Alder") == []


def test_the_memory_lock_also_refuses_a_link_between_two_other_projects(home, monkeypatch):
    c = _http(monkeypatch, "alice:tokA:admin")
    monkeypatch.setenv("CANONGRAPH_LOCK_MEMORIES", "1")
    r = c.post("/api/v1/reading/card", headers={"Authorization": "Bearer tokA"},
               json={"from": "Alder", "link": "Birch"})
    assert r.status_code == 403 and _linked("Alder") == []


def test_a_reader_token_and_read_only_mode_cannot_link_at_all(home, monkeypatch):
    c = _http(monkeypatch, "carol:tokC:reader")
    r = c.post("/api/v1/reading/card", headers={"Authorization": "Bearer tokC"},
               json={"from": "Alder", "link": "Birch"})
    assert r.status_code == 403
    monkeypatch.delenv("CG_TOKENS")
    monkeypatch.setenv("CG_READ_ONLY", "1")
    import canongraph.server as Srv
    r = TestClient(Srv.build_rest_app()).post("/v1/reading/card", json={"from": "Alder", "link": "Birch"})
    assert r.status_code == 403 and _linked("Alder") == []


@pytest.mark.parametrize("bad", ["../Alder", "/etc", "Alder/../Birch", "alder", "ALDER", "Alder ",
                                 "x" * 5000, "Alder\x00", ["Alder"], {"n": "Alder"}, 7])
def test_from_must_be_an_existing_project_by_its_exact_name(home, bad):
    import canongraph.server as Srv
    before = sorted(p.name for p in (home / "home").iterdir() if p.is_dir())
    r = TestClient(Srv.build_rest_app()).post("/v1/reading/card", json={"from": bad, "link": "Birch"})
    assert r.status_code == 400
    assert all(_linked(n) == [] for n in NAMES)
    assert sorted(p.name for p in (home / "home").iterdir() if p.is_dir()) == before        # no folder made


def test_no_mcp_tool_and_no_manage_action_can_link():
    import inspect
    import canongraph.server as Srv
    src = inspect.getsource(Srv)
    # the one engine caller of cards.link in server.py is the New project form's details (REST create,
    # admin-gated), which was there before this diff
    assert src.count("cards.link(") == 1 and "def apply_project_details" in src


def test_a_failed_second_write_leaves_no_half_link(home, monkeypatch):
    """related() treats a link on EITHER card as a link, so a half link is a whole permission."""
    real = C.save
    calls = []

    def flaky(name, card):
        calls.append(name)
        if len(calls) == 2:
            raise OSError("disk full")
        real(name, card)

    monkeypatch.setattr(C, "save", flaky)
    with pytest.raises(OSError):
        C.link("Alder", "Birch")
    monkeypatch.setattr(C, "save", real)
    assert _linked("Alder") == [] and _linked("Birch") == []
    # and an unlink that fails half way leaves the link whole (and says so), not half
    C.link("Alder", "Birch")
    calls.clear()
    monkeypatch.setattr(C, "save", flaky)
    with pytest.raises(OSError):
        C.link("Alder", "Birch", on=False)
    monkeypatch.setattr(C, "save", real)
    assert _linked("Alder") == ["Birch"] and _linked("Birch") == ["Alder"]


# ── 2. the map never touches a link or sharing ──────────────────────────────────────────────────

def test_smuggled_link_and_share_keys_in_the_map_write_change_nothing(home):
    import canongraph.server as Srv
    C.link("Larch", "Alder")
    C.set_share("Sorrel", "off")
    before = {n: (_linked(n), C.share_of(C.load(n))) for n in NAMES}
    c = TestClient(Srv.build_rest_app())
    r = c.post("/v1/projects/map", json={
        "link": "Birch", "from": "Sorrel", "linked": True, "share": "open",
        "projects": {"Sorrel": {"linked": ["Larch"], "share": "open", "note": "n", "memory": "Larch",
                                "by": "reading"},
                     "Birch": {"linked": ["Sorrel"], "share": "off"}},
        "groups": [{"id": "g", "name": "G", "x": 0, "y": 0, "w": 300, "h": 200,
                    "members": ["Sorrel", "Birch", "../Larch"], "linked": ["Larch"]}]})
    assert r.status_code == 200
    assert {n: (_linked(n), C.share_of(C.load(n))) for n in NAMES} == before
    assert C.load("Sorrel").get("memory", "Sorrel") == "Sorrel"
    for bad in ("../Larch", "larch", "", "Larch/..", "x" * 3000):
        assert c.post("/v1/projects/map", json={"projects": {bad: {"note": "x"}}}).status_code == 400
    assert not (home / "home" / "x").exists()


# ── 3 and 4. closed and "off" ──────────────────────────────────────────────────────────────────

def test_setting_a_linked_project_off_keeps_the_link_visible_and_removable(home):
    C.link("Larch", "Alder")
    C.set_share("Alder", "off")
    PM.write({"projects": {"Alder": {"status": "closed"}}})
    by = {p["name"]: p for p in PM.read("Larch")["projects"]}
    assert by["Larch"]["links"] == ["Alder"] and by["Alder"]["share"] == "off"
    assert not C.may_open(C.load("Larch"), C.load("Alder"), True)          # walled: not read
    C.link("Alder", "Larch", on=False)
    assert _linked("Larch") == [] and _linked("Alder") == []


def test_status_is_read_by_nothing_but_the_map_and_the_project_list():
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent / "canongraph"
    import re
    readers = sorted(str(p.relative_to(root)) for p in root.rglob("*.py")
                     if re.search(r"(?<![\w])status_of\(", p.read_text(encoding="utf-8")) and p.name != "cards.py")
    # overview/account.py only shows it: the Work tab of an account lists each linked project with
    # its open/closed label. It gates nothing there.
    assert readers == ["overview/account.py", "projectmap.py", "server.py"]


# ── 5. text and files ──────────────────────────────────────────────────────────────────────────

def test_bidi_and_invisible_characters_are_removed_from_kind_note_and_group_names(home):
    evil = "Larch‮evil⁦x⁩​‎﻿end"
    C.set_facts("Alder", kind=evil, note=evil)
    c = C.load("Alder")
    bad = set("‪‫‬‭‮⁦⁧⁨⁩​‌‍‎‏﻿")
    assert not (set(c["kind"]) & bad) and not (set(c["note"]) & bad)
    PM.write({"groups": [{"id": "g", "name": evil, "x": 0, "y": 0, "w": 300, "h": 200, "members": []}],
              "kinds": {"add": evil}})
    lay = PM.load()
    assert not (set(lay["groups"][0]["name"]) & bad) and not any(set(k) & bad for k in lay["custom_kinds"])


def test_a_huge_note_is_cut_quickly(home):
    t = time.time()
    C.set_facts("Alder", note="Sorrel " * 1_500_000)                      # ~10 MB
    assert len(C.load("Alder")["note"]) <= C.NOTE_CHARS_MAX and time.time() - t < 5


def test_a_hostile_layout_file_with_many_kinds_reads_quickly_and_bounded(home):
    PM.path().parent.mkdir(parents=True, exist_ok=True)
    PM.path().write_text(json.dumps({"custom_kinds": [f"Kind {i}" for i in range(100_000)],
                                     "groups": [{"id": str(i), "x": 0, "y": 0, "w": 200, "h": 200,
                                                 "members": ["Larch"] * 1000} for i in range(5000)]}))
    t = time.time()
    lay = PM.load()
    assert time.time() - t < 3
    assert len(lay["custom_kinds"]) == PM.MAX_CUSTOM_KINDS and len(lay["groups"]) == PM.MAX_GROUPS


def test_a_card_is_written_owner_only_and_leaves_no_temp_file(home):
    C.set_facts("Alder", note="Hold")
    C.link("Alder", "Birch")
    for n in ("Alder", "Birch"):
        p = C.path_for(n)
        assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
        assert [f.name for f in p.parent.iterdir() if f.name.endswith(".tmp")] == []


def test_a_note_saved_while_an_unlink_runs_does_not_bring_the_link_back(home, monkeypatch):
    """Read-modify-write on the card: set_facts must not write back a `linked` list it read before
    a concurrent unlink finished (a link that comes back is a permission nobody gave)."""
    C.link("Alder", "Birch")
    unlinked = threading.Event()
    real_load = C.load
    slow = {"armed": True}

    def load(name):
        card = real_load(name)
        card = dict(card) if card else card          # as another process would see it: its own copy
        if slow["armed"] and threading.current_thread().name == "facts" and name == "Alder":
            slow["armed"] = False
            unlinked.wait(1.0)                                            # the unlink runs here
        return card

    monkeypatch.setattr(C, "load", load)
    t = threading.Thread(target=lambda: C.set_facts("Alder", note="Parked"), name="facts")
    t.start()
    time.sleep(0.1)
    C.link("Alder", "Birch", on=False)
    unlinked.set()
    t.join()
    monkeypatch.setattr(C, "load", real_load)
    C._CACHE.clear()
    assert _linked("Alder") == [] and _linked("Birch") == []
    assert C.load("Alder")["note"] == "Parked"


def test_concurrent_card_writes_never_leave_a_broken_card(home):
    errors = []

    def work(i):
        try:
            for j in range(30):
                C.set_facts("Alder", note=f"note {i} {j} " + "y" * (i * 50))
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=work, args=(i,)) for i in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert errors == []
    json.loads(C.path_for("Alder").read_text())


# ── 6. a read writes nothing ───────────────────────────────────────────────────────────────────

def test_the_map_read_creates_no_card_and_no_folder(home):
    import canongraph.server as Srv
    before = sorted(str(p) for p in (home / "home").rglob("*"))
    PM.read("Larch")
    TestClient(Srv.build_rest_app()).get("/v1/projects/map")
    Srv.memory_status()
    after = sorted(str(p) for p in (home / "home").rglob("*") if "engine.lock" not in str(p))
    assert [p for p in after if p not in before and "card" in p] == []
    assert not (home / "support" / PM.FILE_NAME).exists()


# ── 7. the route matches the card route ────────────────────────────────────────────────────────

def test_the_map_route_has_the_card_routes_methods_and_allow_list_marks():
    from pathlib import Path
    lst = (Path(__file__).resolve().parent.parent / "desktop" / "src-tauri" / "allowed_routes.txt").read_text().splitlines()
    assert {"GET /api/v1/projects/map", "POST /api/v1/projects/map"} <= set(lst)
    assert {"GET /api/v1/reading/card", "POST /api/v1/reading/card"} <= set(lst)
    import canongraph.server as Srv
    c = TestClient(Srv.build_rest_app())
    assert c.put("/v1/projects/map", json={}).status_code == c.put("/v1/reading/card", json={}).status_code == 405
    assert c.delete("/v1/projects/map").status_code == 405
