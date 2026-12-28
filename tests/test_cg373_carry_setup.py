"""cg373 - a new project starts set up like the last one of its kind: the person's OWN Overview arrangement
(tab order, hidden tabs and blocks, widths, hidden standard key measures), once, visibly, undoably, with no project name crossing. Real stores and invented names only."""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import threading
import time

import pytest
from starlette.testclient import TestClient

from canongraph import cards as C
from canongraph import profile as P
from canongraph import sample
from canongraph.conflicts import authority as AU
from canongraph.overview import carry, factsheet as F, kpi, personal as PS

NAMES = ("Larch", "Alder", "Sorrel", "Birch", "Linden", "Juniper")
ORDER = ["contract", "audited_accounts", "email"]
EBITDA = "km:" + kpi._id_of(kpi.key_of("EBITDA"))
SITE_ROW = "km:m0123456789ab"            # a hash of some document's own label: not a standard line


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_SUPPORT_DIR", str(tmp_path / "support"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setattr(carry, "SYNC", True)             # deterministic: the carry runs on the caller's thread
    monkeypatch.setattr(carry, "_BEFORE_WRITE", None)
    monkeypatch.setattr(carry, "RETRY_S", 0.01)
    carry._TRIES.clear()
    carry._DUE.clear()
    C._CACHE.clear()
    for n in NAMES:
        P.create_profile(n, topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("Larch")
    import canongraph.server as Srv
    Srv._reset_backend()
    yield Srv
    carry.wait()
    Srv._reset_backend()
    C._CACHE.clear()


def open_(S, name):
    P.set_active_profile(name)
    S._reset_backend()


GOOD_OPS = [
    {"op": "tab_hide", "tab": "financials", "hidden": True},
    {"op": "tab_move", "tab": "people", "to": 0},
    {"op": "block_width", "block": "b:tiles", "width": "half"},
    {"op": "block_hide", "block": "b:keydates", "hidden": True},
    {"op": "block_move", "block": "b:people", "before": "b:headcount"},
]


def arrange(S, name, kind, ops=GOOD_OPS, measures=(EBITDA,), order=ORDER):
    """The person arranges `name`. Its kind is set first, while nothing is arranged anywhere yet."""
    open_(S, name)
    C.set_facts(name, kind=kind)
    time.sleep(0.02)
    if ops:
        PS.add_op(S, *ops)
    for m in measures:
        PS.measure_hide(S, m, "", [], True)
    if order:
        AU.apply_setting(S, order, None, "user")
    time.sleep(0.02)


def carried_events(S):
    s = S._store()
    out = [p for p in F.payloads(s) if p.get("carried")]
    return out


def authority_events(S):
    return AU._events(S._store())


def markers(S):
    return F.payloads(S._store(), "carried")


def marker_count(S):
    return len(markers(S))


def client(S):
    return TestClient(S.build_rest_app())


def ops_in_force(S):
    return [o for p in PS.layout_events(S._store()) for o in p["ops"]]


def everything(S):
    return json.dumps([e["payload"] for e in S._store().read_events()], default=str)


# ── what carries ────────────────────────────────────────────────────────────────────────────────

def test_the_safe_settings_carry_and_the_page_says_it_without_a_name(home):
    S = home
    arrange(S, "Larch", "carveout")
    open_(S, "Alder")
    C.set_facts("Alder", kind="Carve-out / separation")
    assert ops_in_force(S) == GOOD_OPS
    assert set(PS.measures_hidden(S._store())) == {EBITDA}
    assert AU.setting(S._store())["basis"] == "default" and not authority_events(S)    # the trust order never goes
    got = client(S).get("/v1/overview").json()["carried"]
    assert got["items"] == {"tabs": 2, "blocks": 3, "measures": 1}
    assert set(got) == {"at", "items", "undo"} and got["undo"] is True
    assert marker_count(S) == 1 and "Larch" not in json.dumps(got)


def test_nothing_of_the_persons_words_or_a_projects_content_carries_and_renames_never_do(home):
    S = home
    open_(S, "Larch")
    C.set_facts("Larch", kind="carveout")
    time.sleep(0.02)
    PS.add_op(S, {"op": "tab_hide", "tab": "locations", "hidden": True},                              # carries
              {"op": "tab_add", "tab": {"id": "t:1", "title": "Birch plan"}},
              {"op": "block_add", "tab": "glance", "block": {"id": "n:1", "kind": "note", "text": "Sorrel secret words"}},
              {"op": "block_add", "tab": "glance", "block": {"id": "q:1", "kind": "question", "question": "Is Linden cheap?"}},
              {"op": "block_add", "tab": "glance", "block": {"id": "p:1", "kind": "panel", "panel": "juniper-renewals"}},
              {"op": "block_edit", "block": "b:tiles", "title": "Juniper tiles"},
              {"op": "block_move", "block": "n:1", "before": "b:tiles"},
              {"op": "block_move", "block": "b:tiles", "before": "n:1"},                              # names a note: dropped whole
              {"op": "block_hide", "block": "b:panel:juniper-renewals", "hidden": True},
              {"op": "tab_rename", "tab": "customers", "title": "Our customers"},                    # renames never carry
              {"op": "tab_rename", "tab": "vendors", "title": "Suppliers"},
              {"op": "tab_remove", "tab": "t:1"})
    PS.pin(S, "doc-1", True)
    PS.set_subject(S, "Juniper Holdings", ["Juniper"])
    PS.set_pnl_source(S, None)
    PS.measure_hide(S, SITE_ROW, "Plant 7", [], True)
    PS._write(S, {"action": "finding_mark", "fid": "f1", "state": "done", "doc_ids": []})
    PS._write(S, {"action": "date_add", "id": "d1", "label": "Birch signing", "date": "2026-03-01", "doc_ids": []})
    AU.apply_setting(S, ORDER, 0.2, "user")
    time.sleep(0.02)
    open_(S, "Alder")
    C.set_facts("Alder", kind="carveout")
    assert ops_in_force(S) == [{"op": "tab_hide", "tab": "locations", "hidden": True}]
    assert PS.measures_hidden(S._store()) == {}                       # a non-standard measure id did not go
    assert AU.setting(S._store())["basis"] == "default" and not authority_events(S)   # neither order nor gap
    text = everything(S)
    for word in ("Sorrel secret", "Linden", "juniper", "Juniper", "Birch", "t:1", "n:1", "doc-1", "Plant 7",
                 "finding_mark", "date_add", "subject_set", "pnl_source", SITE_ROW, "Our customers", "Suppliers",
                 "tab_rename", "Larch"):
        assert word not in text, word
    kinds = {p.get("action") for p in F.payloads(S._store())}
    assert kinds <= {"layout", "measure_hide", "carried"} and "pin" not in kinds


def test_the_marker_names_no_project(home):
    S = home
    arrange(S, "Larch", "carveout")
    open_(S, "Alder")
    C.set_facts("Alder", kind="carveout")
    (m,) = markers(S)
    assert set(m) - {"_prov"} == {"action", "cid", "family", "items", "reason", "at", "doc_ids"}   # _prov: the store's own
    assert "Larch" not in json.dumps(m)
    assert m["reason"] == "applied" and m["family"] == "carveout"


def test_the_default_block_ids_are_the_fixed_list():
    import canongraph.overview.page as PG
    src = open(PG.__file__, encoding="utf-8").read()
    keys = set(re.findall(r'_blk\("(\w+)"', src))
    assert keys and keys <= set(carry.BLOCK_KEYS)


def test_a_restore_to_default_starts_the_sources_arrangement_over(home):
    S = home
    open_(S, "Larch")
    C.set_facts("Larch", kind="carveout")
    PS.add_op(S, {"op": "tab_hide", "tab": "locations", "hidden": True})
    PS.restore_default(S)
    time.sleep(0.02)
    PS.add_op(S, {"op": "tab_hide", "tab": "vendors", "hidden": True})
    open_(S, "Alder")
    C.set_facts("Alder", kind="carveout")
    assert ops_in_force(S) == [{"op": "tab_hide", "tab": "vendors", "hidden": True}]


# ── which projects ──────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("src_kind,dst_kind", [("carveout", "Carve-out / separation"),
                                               ("Carve-out / separation", "carveout"),
                                               ("acquisition diligence", "Technology due diligence")])
def test_the_same_family_across_both_kind_lists_carries(home, src_kind, dst_kind):
    S = home
    arrange(S, "Larch", src_kind)
    open_(S, "Alder")
    C.set_facts("Alder", kind=dst_kind)
    assert ops_in_force(S) == GOOD_OPS and carry.carried(S._store()) is not None


def _target(S, kind="carveout"):
    open_(S, "Alder")
    C.set_facts("Alder", kind=kind)
    return S


def _nothing(S, reason=None):
    s = S._store()
    assert carry.carried(s) is None and not carried_events(S) and PS.layout_events(s) == []
    assert [m["reason"] for m in markers(S)] == ([reason] if reason else [])
    assert all(m["items"] == {} for m in markers(S))


def test_a_different_kind_is_a_no_op(home):
    arrange(home, "Larch", "carveout")
    _nothing(_target(home, "Merger integration"), "no_source")


@pytest.mark.parametrize("kind", [None, "", "other", "Other"])
def test_no_kind_or_other_is_a_no_op_and_waits_for_a_real_kind(home, kind):
    S = home
    arrange(S, "Larch", "carveout")
    _nothing(_target(S, kind))
    assert marker_count(S) == 0                                    # nothing was decided: the kind is not known
    C.set_facts("Alder", kind="carveout")                          # now it is
    assert carry.carried(S._store()) is not None


def test_a_walled_source_is_never_used_and_its_name_never_appears(home):
    S = home
    arrange(S, "Larch", "carveout")
    C.set_share("Larch", "off")
    _nothing(_target(S), "no_source")
    assert "Larch" not in everything(S)


def test_a_walled_target_writes_the_marker_and_nothing_else(home):
    S = home
    arrange(S, "Larch", "carveout")
    open_(S, "Alder")
    C.set_share("Alder", "off")
    C.set_facts("Alder", kind="carveout")
    _nothing(S, "walled")


def test_the_sample_is_never_a_source_and_never_a_target(home):
    S = home
    arrange(S, "Larch", "carveout")
    open(os.path.join(P.profile_dir("Larch"), sample.MARK), "w").write("{}")      # Larch is now "the sample"
    _nothing(_target(S), "no_source")
    arrange(S, "Sorrel", "carveout")
    open(os.path.join(P.profile_dir("Birch"), sample.MARK), "w").write("{}")      # the target is the sample
    open_(S, "Birch")
    C.set_facts("Birch", kind="carveout")
    _nothing(S, "sample")


def test_an_archived_source_is_not_used(home):
    S = home
    arrange(S, "Larch", "carveout")
    S._reset_backend()
    arch = os.path.join(P.canongraph_home(), "_archive")
    os.makedirs(arch)
    shutil.move(P.profile_dir("Larch"), os.path.join(arch, "Larch"))
    assert "Larch" not in P.list_profiles()
    _nothing(_target(S), "no_source")


def test_a_project_never_learns_from_itself(home):
    S = home
    arrange(S, "Larch", "carveout")                              # its own settings, then its kind becomes known again
    C.set_facts("Larch", kind="other")
    C.set_facts("Larch", kind="carveout")
    assert carry.carried(S._store()) is None and not carried_events(S)


def test_a_source_the_person_never_arranged_is_not_one(home):
    S = home
    arrange(S, "Larch", "carveout", ops=[], measures=(), order=None)
    open_(S, "Larch")
    PS.add_op(S, {"op": "block_add", "tab": "glance", "block": {"id": "n:1", "kind": "note", "text": "words"}})
    S2 = _target(S)
    assert carry.carried(S2._store()) is None and [m["reason"] for m in markers(S2)] == ["no_source"]


def test_the_most_recently_changed_source_wins(home):
    S = home
    for n in ("Larch", "Birch"):
        open_(S, n)
        C.set_facts(n, kind="carveout")
    open_(S, "Larch")
    PS.add_op(S, {"op": "tab_hide", "tab": "locations", "hidden": True})
    time.sleep(0.02)
    open_(S, "Birch")
    PS.add_op(S, {"op": "tab_hide", "tab": "vendors", "hidden": True})
    time.sleep(0.02)
    open_(S, "Alder")
    C.set_facts("Alder", kind="carveout")
    assert [o["tab"] for o in ops_in_force(S)] == ["vendors"]
    open_(S, "Larch")                                            # Larch changes again: now the newest
    PS.add_op(S, {"op": "tab_hide", "tab": "people", "hidden": True})
    time.sleep(0.02)
    open_(S, "Linden")
    C.set_facts("Linden", kind="carveout")
    assert {o["tab"] for o in ops_in_force(S)} == {"locations", "people"}


# ── a carried arrangement is the source's arrangement (item 6) ───────────────────────────────────

def test_a_carried_arrangement_that_was_not_undone_passes_on_whole(home):
    S = home
    arrange(S, "Larch", "carveout")
    _target(S)                                                   # Alder is set up like Larch
    PS.add_op(S, {"op": "tab_hide", "tab": "vendors", "hidden": True})        # and tweaks it
    C.set_share("Larch", "off")                                  # the original source goes away
    time.sleep(0.02)
    open_(S, "Linden")
    C.set_facts("Linden", kind="carveout")
    assert ops_in_force(S) == GOOD_OPS + [{"op": "tab_hide", "tab": "vendors", "hidden": True}]
    assert set(PS.measures_hidden(S._store())) == {EBITDA}


def test_a_carried_arrangement_that_was_undone_does_not_pass_on(home):
    S = home
    arrange(S, "Larch", "carveout")
    _target(S)
    assert client(S).post("/v1/overview/carried/undo", json={}).json() == {"undone": True}
    C.set_share("Larch", "off")
    open_(S, "Linden")
    C.set_facts("Linden", kind="carveout")
    assert carry.carried(S._store()) is None and not carried_events(S)


# ── when ────────────────────────────────────────────────────────────────────────────────────────

def test_applied_once_only(home):
    S = home
    arrange(S, "Larch", "carveout")
    _target(S)
    arrange(S, "Birch", "carveout", ops=[{"op": "tab_hide", "tab": "people", "hidden": True}])   # newer source
    open_(S, "Alder")
    C.set_facts("Alder", kind="other")
    C.set_facts("Alder", kind="carveout")                        # the kind "becomes known" again
    assert carry.apply_if_new(S, "Alder")["queued"] is False
    assert marker_count(S) == 1 and ops_in_force(S) == GOOD_OPS


def test_nothing_to_carry_is_looked_at_once_too(home):
    S = home
    _target(S)                                                   # no other project: decided, the marker says so
    assert carry.carried(S._store()) is None and [m["reason"] for m in markers(S)] == ["no_source"]
    arrange(S, "Larch", "carveout")
    open_(S, "Alder")
    C.set_facts("Alder", kind="other")
    C.set_facts("Alder", kind="carveout")
    assert carry.carried(S._store()) is None and marker_count(S) == 1


def test_never_over_the_persons_own_edits_and_the_marker_says_so(home):
    S = home
    arrange(S, "Larch", "carveout")
    open_(S, "Alder")
    PS.add_op(S, {"op": "block_width", "block": "b:tiles", "width": "full"})
    C.set_facts("Alder", kind="carveout")
    assert ops_in_force(S) == [{"op": "block_width", "block": "b:tiles", "width": "full"}]
    assert carry.carried(S._store()) is None and not carried_events(S)
    assert [m["reason"] for m in markers(S)] == ["own"]
    open_(S, "Linden")
    AU.apply_setting(S, ["email"], None, "user")                 # an own trust order does not stop a carry
    C.set_facts("Linden", kind="carveout")
    assert carry.carried(S._store()) is not None and ops_in_force(S) != []
    assert AU.setting(S._store())["order"] == ["email"] and len(authority_events(S)) == 1


def test_a_marker_on_every_terminal_exit_so_a_cleared_and_reset_kind_never_sets_up_late(home):
    S = home
    open_(S, "Alder")
    C.set_share("Alder", "off")
    C.set_facts("Alder", kind="carveout")                        # walled: marker, nothing carried
    assert [m["reason"] for m in markers(S)] == ["walled"]
    arrange(S, "Larch", "carveout")                              # a source appears afterwards
    open_(S, "Alder")
    C.set_share("Alder", "linked")
    C.set_facts("Alder", kind=None)                              # kind cleared...
    C.set_facts("Alder", kind="carveout")                        # ...and set again
    assert carry.carried(S._store()) is None and not carried_events(S) and marker_count(S) == 1


def test_a_project_set_while_not_open_is_set_up_when_it_is_opened(home):
    S = home
    arrange(S, "Larch", "carveout")
    open_(S, "Birch")
    C.set_facts("Alder", kind="carveout")                        # the project map, another project open
    assert C.load("Alder").get("carry_pending") is True
    open_(S, "Alder")
    assert client(S).get("/v1/overview").json()["carried"] is not None
    assert "carry_pending" not in C.load("Alder") and ops_in_force(S) == GOOD_OPS


def test_reading_that_writes_the_kind_for_the_first_time_counts(home):
    S = home
    arrange(S, "Larch", "carveout")
    open_(S, "Alder")
    card = {"memory": "Alder", "kind": "carveout", "kind_by": "reading", "by": "reading", "names": [], "linked": []}
    p = C.own_path(S)
    p.parent.mkdir(parents=True, exist_ok=True)
    # the same steps `cards.refresh` takes after the model call
    with C.writing(p):
        now = C._load(p)
        card = C._keep_person(now, card)
        C._kind_became_known(now, card)
        C._save(p, card)
    C._carry_after("Alder", card)
    assert carry.carried(S._store()) is not None


# ── the checks are made again under the write lock (item 3) ──────────────────────────────────────

def test_an_edit_made_in_the_gap_wins_and_nothing_is_carried(home, monkeypatch):
    S = home
    arrange(S, "Larch", "carveout")
    open_(S, "Alder")
    mine = {"op": "block_width", "block": "b:tiles", "width": "full"}
    monkeypatch.setattr(carry, "_BEFORE_WRITE", lambda: PS.add_op(S, mine))     # between choosing and writing
    C.set_facts("Alder", kind="carveout")
    assert ops_in_force(S) == [mine] and not carried_events(S) and carry.carried(S._store()) is None
    assert PS.measures_hidden(S._store()) == {} and AU.setting(S._store())["basis"] == "default"
    assert [m["reason"] for m in markers(S)] == ["own"]


def test_another_process_that_applied_first_is_not_applied_over(home, monkeypatch):
    S = home
    arrange(S, "Larch", "carveout")
    open_(S, "Alder")
    other = {"action": "carried", "cid": "other1", "family": "carveout", "items": {"tabs": 1}, "reason": "applied",
             "doc_ids": []}
    monkeypatch.setattr(carry, "_BEFORE_WRITE", lambda: PS._write(S, dict(other)))   # lands in the gap
    C.set_facts("Alder", kind="carveout")
    assert marker_count(S) == 1 and not carried_events(S) and ops_in_force(S) == []


# ── not inline, and bounded (item 5) ────────────────────────────────────────────────────────────

def test_the_trigger_and_the_read_hand_over_and_never_wait_for_the_worker(home, monkeypatch):
    S = home
    arrange(S, "Larch", "carveout")
    open_(S, "Alder")
    monkeypatch.setattr(carry, "SYNC", False)
    gate, entered = threading.Event(), threading.Event()
    monkeypatch.setattr(carry, "_BEFORE_WRITE", lambda: (entered.set(), gate.wait(15)))
    try:
        card = C.set_facts("Alder", kind="carveout")             # returns while the worker is held before its write
        assert card["kind"] == "carveout" and entered.wait(15)
        assert ops_in_force(S) == []
        r = client(S).get("/v1/overview")                         # a read does not wait for it either
        assert r.status_code == 200 and r.json()["carried"] is None
        assert carry._THREAD is not None and carry._THREAD.daemon
    finally:
        gate.set()
    assert carry.wait()
    assert ops_in_force(S) == GOOD_OPS and carry.carried(S._store()) is not None


def test_a_busy_store_is_retried_a_few_times_per_run_and_not_on_every_read(home, monkeypatch):
    S = home
    arrange(S, "Larch", "carveout")
    open_(S, "Alder")
    monkeypatch.setattr(carry, "SYNC", False)
    calls = []

    def busy(t):
        calls.append(1)
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(carry, "_decide", busy)
    C.set_facts("Alder", kind="carveout")
    assert carry.wait()
    assert len(calls) == 1 + carry.MAX_TRIES
    for _ in range(3):
        client(S).get("/v1/overview")                            # reads do not start it again
    assert carry.wait() and len(calls) == 1 + carry.MAX_TRIES
    assert C.load("Alder").get("carry_pending") is True          # still due: nothing was decided


def test_the_scan_opens_other_projects_read_only_with_no_schema_step(home, monkeypatch):
    S = home
    arrange(S, "Larch", "carveout")
    open_(S, "Alder")
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    S._store()                                                   # the target itself is open before the patch

    def boom(*a, **k):
        raise AssertionError("a store was opened with a schema step")
    monkeypatch.setattr(SqliteLogStore, "init_schema", boom)
    monkeypatch.setattr(S, "_read_profile_store", boom)
    seen = []
    real = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: (seen.append(str(a[0])), real(*a, **k))[1])
    C.set_facts("Alder", kind="carveout")
    assert ops_in_force(S) == GOOD_OPS
    of_larch = [s for s in seen if "Larch" in s]
    assert of_larch and all("mode=ro" in s for s in of_larch)


def test_the_pending_flag_is_cleared_under_the_lock_of_the_engines_own_home(home, monkeypatch):
    S = home
    arrange(S, "Larch", "carveout")
    open_(S, "Alder")
    near = []
    real = C.writing
    monkeypatch.setattr(C, "writing", lambda n=None: (near.append(n), real(n))[1])
    C.set_facts("Alder", kind="carveout")
    assert C.own_path(S) in near


# ── seen and undone ─────────────────────────────────────────────────────────────────────────────

def test_undo_removes_exactly_what_was_carried_and_it_is_not_applied_again(home):
    S = home
    arrange(S, "Larch", "carveout")
    _target(S)
    PS.add_op(S, {"op": "block_width", "block": "b:tiles", "width": "full"})         # the person's, after
    PS.measure_hide(S, SITE_ROW, "", [], True)
    c = client(S)
    assert c.post("/v1/overview/carried/undo", json={}).json() == {"undone": True}
    assert ops_in_force(S) == [{"op": "block_width", "block": "b:tiles", "width": "full"}]
    assert set(PS.measures_hidden(S._store())) == {SITE_ROW}
    st = AU.setting(S._store())
    assert st["basis"] == "default" and st["order"] != ORDER
    assert c.get("/v1/overview").json()["carried"] is None
    assert c.post("/v1/overview/carried/undo", json={}).json() == {"undone": False}
    n = len(S._store().read_events())
    C.set_facts("Alder", kind="other")
    C.set_facts("Alder", kind="carveout")
    carry.apply_if_new(S, "Alder")
    assert len(S._store().read_events()) == n and marker_count(S) == 1


def test_read_only_mode_refuses_the_undo(home, monkeypatch):
    S = home
    arrange(S, "Larch", "carveout")
    _target(S)
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert client(S).post("/v1/overview/carried/undo", json={}).status_code == 403
    assert client(S).get("/v1/overview").json()["carried"]["undo"] is False
    monkeypatch.delenv("CG_READ_ONLY")
    assert carry.carried(S._store()) is not None and ops_in_force(S) == GOOD_OPS


def test_a_reader_role_is_not_offered_the_undo(home, monkeypatch):
    S = home
    arrange(S, "Larch", "carveout")
    _target(S)
    assert client(S).get("/v1/overview").json()["carried"]["undo"] is True
    monkeypatch.setattr(S, "_role_allows", lambda role: False)
    got = client(S).get("/v1/overview").json()["carried"]
    assert got is not None and got["undo"] is False


def test_read_only_mode_never_writes_a_carry_on_a_read(home, monkeypatch):
    S = home
    arrange(S, "Larch", "carveout")
    open_(S, "Birch")
    C.set_facts("Alder", kind="carveout")
    open_(S, "Alder")
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert client(S).get("/v1/overview").json()["carried"] is None
    assert marker_count(S) == 0


# ── never breaks what the person was doing ───────────────────────────────────────────────────────

def test_a_failure_inside_never_breaks_set_facts_or_reading(home, monkeypatch):
    S = home
    arrange(S, "Larch", "carveout")
    open_(S, "Alder")

    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(carry, "_decide", boom)
    card = C.set_facts("Alder", kind="carveout")
    assert card["kind"] == "carveout" and "carry_pending" not in card
    assert client(S).get("/v1/overview").status_code == 200


def test_a_failure_choosing_the_source_never_breaks_the_page(home, monkeypatch):
    S = home
    arrange(S, "Larch", "carveout")
    open_(S, "Alder")

    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(carry, "pick_source", boom)
    assert C.set_facts("Alder", kind="carveout")["kind"] == "carveout"
    assert client(S).get("/v1/overview").status_code == 200 and carry.carried(S._store()) is None


def test_a_failure_reading_the_marker_never_breaks_the_page(home, monkeypatch):
    S = home
    monkeypatch.setattr(carry, "_markers", lambda s: (_ for _ in ()).throw(RuntimeError("boom")))
    assert client(S).get("/v1/overview").json()["carried"] is None


def test_no_log_line_names_a_project(home, caplog):
    S = home
    arrange(S, "Larch", "carveout")
    with caplog.at_level("DEBUG"):
        _target(S)
    assert "Larch" not in caplog.text and "Alder" not in caplog.text


# ── round 2 ─────────────────────────────────────────────────────────────────────────────────────

def _fresh_base(s):
    """A built Conflicts base, as the cache holds it (the sentinel stands for what was built)."""
    from canongraph.conflicts import service as CS
    s._conflicts_index = (CS._sig(s), {"tables": True})


def _stale(s):
    from canongraph.conflicts import service as CS
    hit = getattr(s, "_conflicts_index", None)
    return hit is None or hit[0] != CS._sig(s)


def test_the_carry_and_its_undo_write_no_authority_event_and_keep_the_cached_base(home):
    S = home
    arrange(S, "Larch", "carveout")                    # Larch has a trust order of its own
    open_(S, "Alder")
    s = S._store()
    _fresh_base(s)
    before = len(authority_events(S))
    C.set_facts("Alder", kind="carveout")
    assert ops_in_force(S) == GOOD_OPS and len(authority_events(S)) == before == 0
    assert AU.setting(s)["basis"] == "default" and not _stale(s)
    assert client(S).post("/v1/overview/carried/undo", json={}).json() == {"undone": True}
    assert not authority_events(S) and not _stale(s)


def test_a_source_with_only_a_trust_order_of_its_own_is_not_an_arranged_source(home):
    S = home
    arrange(S, "Larch", "carveout", ops=[], measures=(), order=ORDER)
    assert AU.setting(S._store())["order"] == ORDER
    S2 = _target(S)
    assert carry.carried(S2._store()) is None and [m["reason"] for m in markers(S2)] == ["no_source"]
    assert not authority_events(S2)


def test_a_target_with_a_trust_order_of_its_own_still_gets_the_carry(home):
    S = home
    arrange(S, "Larch", "carveout", order=None)
    open_(S, "Alder")
    AU.apply_setting(S, ["email"], None, "user")
    C.set_facts("Alder", kind="carveout")
    assert ops_in_force(S) == GOOD_OPS and carry.carried(S._store()) is not None
    assert AU.setting(S._store())["order"] == ["email"] and len(authority_events(S)) == 1


def test_after_the_write_only_the_project_written_to_is_touched(home, monkeypatch):
    S = home
    arrange(S, "Larch", "carveout")
    open_(S, "Alder")
    from canongraph.overview import view
    calls = []
    monkeypatch.setattr(view, "refresh_text", lambda S_: calls.append("text"))
    C.set_facts("Alder", kind="carveout")
    assert calls == ["text"]                           # control: the same project is still open
    calls.clear()
    open_(S, "Sorrel")
    C.set_facts("Sorrel", kind="other")
    real = F.write

    def switching(*a, **k):
        ok = real(*a, **k)
        open_(S, "Birch")                              # the person moves on between the write and what follows
        return ok
    monkeypatch.setattr(F, "write", switching)
    open_(S, "Linden")
    C.set_facts("Linden", kind="carveout")
    assert calls == [] and S._active_name() == "Birch"


def test_a_switch_while_the_request_is_taken_leaves_it_pending(home, monkeypatch):
    S = home
    arrange(S, "Larch", "carveout")
    open_(S, "Alder")
    real = F.store_of
    monkeypatch.setattr(F, "store_of", lambda S_: (real(S_), open_(S, "Birch"))[0])
    C.set_facts("Alder", kind="carveout")
    monkeypatch.setattr(F, "store_of", real)
    assert C.load("Alder").get("carry_pending") is True
    assert marker_count(S) == 0 and not carried_events(S)       # Birch is the open one now: nothing written to it
    open_(S, "Alder")
    assert marker_count(S) == 0 and ops_in_force(S) == []


def test_a_failing_carry_is_bounded_like_a_busy_one(home, monkeypatch):
    S = home
    arrange(S, "Larch", "carveout")
    open_(S, "Alder")
    monkeypatch.setattr(carry, "SYNC", False)
    calls = []

    def boom(t):
        calls.append(1)
        raise RuntimeError("boom")
    monkeypatch.setattr(carry, "_decide", boom)
    C.set_facts("Alder", kind="carveout")
    assert carry.wait() and len(calls) == 1 + carry.MAX_TRIES
    for _ in range(3):
        client(S).get("/v1/overview")
    assert carry.wait() and len(calls) == 1 + carry.MAX_TRIES


def test_failures_on_the_callers_thread_stop_after_the_cap_too(home, monkeypatch):
    S = home
    arrange(S, "Larch", "carveout")
    open_(S, "Alder")
    calls = []

    def boom(t):
        calls.append(1)
        raise RuntimeError("boom")
    monkeypatch.setattr(carry, "_decide", boom)
    C.set_facts("Alder", kind="carveout")
    for _ in range(carry.MAX_TRIES + 3):
        client(S).get("/v1/overview")
    assert len(calls) == carry.MAX_TRIES


def test_a_retry_after_a_switch_stays_pending_and_burns_no_try(home, monkeypatch):
    S = home
    arrange(S, "Larch", "carveout")
    open_(S, "Alder")
    real_request = carry._request
    monkeypatch.setattr(carry, "_request", lambda *a, **k: {"queued": False})     # leave it due: the card says pending
    C.set_facts("Alder", kind="carveout")
    monkeypatch.setattr(carry, "_request", real_request)
    t, _why = carry._task(S, "Alder")
    assert t is not None
    open_(S, "Birch")                                  # the person moves on before the retry runs
    carry._DUE.add("Alder")
    carry._again(t)                                    # a retry resolves afresh: nothing is queued for the old store
    assert carry._Q.empty() and "Alder" not in carry._DUE and carry._TRIES.get("Alder", 0) == 0
    assert carry._run(t) == "pending" and carry._TRIES.get("Alder", 0) == 0     # and a run checks first
    assert marker_count(S) == 0 and not carried_events(S)
    assert C.load("Alder").get("carry_pending") is True


def test_a_failure_after_the_project_switched_is_pending_not_an_error(home, monkeypatch):
    S = home
    arrange(S, "Larch", "carveout")
    open_(S, "Alder")

    def switch_and_fail():
        open_(S, "Birch")
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(carry, "_BEFORE_WRITE", switch_and_fail)
    C.set_facts("Alder", kind="carveout")
    assert carry._TRIES.get("Alder", 0) == 0 and C.load("Alder").get("carry_pending") is True


def test_the_wait_for_the_write_lock_is_bounded_and_counts_as_busy(home, monkeypatch):
    S = home
    arrange(S, "Larch", "carveout")
    open_(S, "Alder")
    s = S._store()
    monkeypatch.setattr(carry, "LOCK_WAIT_S", 0.05)
    held, release = threading.Event(), threading.Event()

    def holder():
        with s.write_lock():
            held.set()
            release.wait(30)
    th = threading.Thread(target=holder, daemon=True)

    def long_import_takes_the_lock():                      # just before the carry's write
        th.start()
        assert held.wait(10)
    monkeypatch.setattr(carry, "_BEFORE_WRITE", long_import_takes_the_lock)
    outs = []
    real_run = carry._run
    monkeypatch.setattr(carry, "_run", lambda t: (outs.append(real_run(t)), outs[-1])[1])
    try:
        C.set_facts("Alder", kind="carveout")                  # waits at most LOCK_WAIT_S, then: busy
        assert (outs, carry._TRIES.get("Alder")) == (["busy"], 1)
        assert ops_in_force(S) == [] and marker_count(S) == 0
        assert C.load("Alder").get("carry_pending") is True
    finally:
        release.set()
        th.join(10)
    carry._TRIES.clear()
    monkeypatch.setattr(carry, "_BEFORE_WRITE", None)
    assert carry.apply_if_new(S, "Alder")["queued"] is True and ops_in_force(S) == GOOD_OPS


def test_the_worker_is_a_background_thread_that_never_opens_a_project(home, monkeypatch):
    S = home
    arrange(S, "Larch", "carveout")
    open_(S, "Alder")
    from canongraph import bgpriority
    monkeypatch.setattr(carry, "SYNC", False)
    flags = []
    monkeypatch.setattr(carry, "_BEFORE_WRITE", lambda: flags.append((bgpriority.is_background(), bgpriority.creation_forbidden())))
    C.set_facts("Alder", kind="carveout")
    assert carry.wait() and flags == [(True, True)]
    assert ops_in_force(S) == GOOD_OPS


def test_the_retry_timer_thread_may_never_open_or_create_a_project(home, monkeypatch):
    # review 4 L1: the retry ran on a timer thread that could create "default" after the last project went
    import threading
    from canongraph import bgpriority
    seen = {}
    monkeypatch.setattr(carry, "_again", lambda t: seen.update(bg=bgpriority.is_background(),
                                                                no_create=bgpriority.creation_forbidden()))
    th = threading.Thread(target=carry._again_timer, args=({"S": home, "name": "Alder"},))
    th.start()
    th.join(10)
    assert seen == {"bg": True, "no_create": True}
    assert not bgpriority.creation_forbidden()             # and the caller's own thread is untouched
