"""cg350 - an independent review of cg348 (one-way links, "A reads B"). Real stores, each holding an
invented passage with words only it has. Names: Alder reads Larch; Sorrel is another project (and in
some tests another reader of Larch); Birch is unrelated. Every leak test asks for the OTHER project's
marker from the project that must not see it."""
from __future__ import annotations

import threading

import pytest

from canongraph import cards as C
from canongraph import profile as P

TEXT = {
    "Larch": "The Larch playbook says the vendor exit checklist has twelve steps and starts with a "
             "data inventory. " * 3,
    "Alder": "Alder Quillfeather engagement: the Quillfeather invoices are due in March and the "
             "Quillfeather budget is large. " * 3,
    "Sorrel": "Sorrel Tamsin engagement: the Tamsin warehouse lease ends in June and the Tamsin "
              "landlord wants a deposit. " * 3,
    "Birch": "Birch Mossgate engagement: the Mossgate plant closure costs a lot of money. " * 3,
}
NAMES = tuple(TEXT)
MARK = {"Larch": "twelve steps", "Alder": "due in March", "Sorrel": "lease ends in June",
        "Birch": "plant closure costs"}
Q = {"Larch": "vendor exit checklist", "Alder": "Quillfeather invoices", "Sorrel": "Tamsin warehouse lease",
     "Birch": "Mossgate plant closure"}


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_SUPPORT_DIR", str(tmp_path / "support"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    monkeypatch.setenv("CG_MCP_TOOLS", "slim")
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_MIRROR", "CANONGRAPH_LOCK_MEMORIES",
              "CG_ANSWER_CACHE"):
        monkeypatch.delenv(v, raising=False)
    C._CACHE.clear()
    import canongraph.server as Srv
    for n in NAMES:
        P.create_profile(n, topology_src="canongraph/topologies/universal.yaml")
        P.set_active_profile(n)
        Srv._reset_backend()
        Srv.ingest_document(f"{n}.md", TEXT[n], source=f"{n}.md")
        C.save(n, {"memory": n, "kind": "other", "names": [[n]], "linked": [], "by": "reading",
                   "summary": f"{n} holds {MARK[n]} material.", "figures": []})
    P.set_active_profile("Larch")
    Srv._reset_backend()
    yield tmp_path
    Srv._reset_backend()
    C._CACHE.clear()


def be(project: str):
    import canongraph.server as Srv
    P.set_active_profile(project)
    Srv._reset_backend()
    C._CACHE.clear()
    return Srv


def ask(project: str, q: str) -> str:
    from canongraph import slim
    be(project)
    return slim.search(q, fresh=True)


def named_search(project: str, q: str, target) -> str:
    """An AI app in `project` (the MCP surface, cg354) searches `target` by name."""
    from canongraph.authz import surface
    S = be(project)
    with surface("mcp"):
        return repr(S.search(q, profile=target))


def manage(project: str, action: str, args) -> str:
    from canongraph import slim
    from canongraph.authz import surface
    be(project)
    with surface("mcp"):
        return slim.manage(action, args)


# ── item 2: a named or "all" search, with no link at all ────────────────────────────────────────

def test_no_link_named_search_reads_nothing_of_another_project(home):
    assert MARK["Alder"] not in named_search("Larch", Q["Alder"], "Alder")


def test_no_link_named_and_all_search_and_get_document_read_nothing_of_the_other_project(home):
    """cg354 (was the pinned F1 baseline): with no link an AI app in Larch reads nothing of Alder by naming it."""
    assert MARK["Alder"] not in named_search("Larch", Q["Alder"], "Alder")
    assert MARK["Alder"] not in named_search("Larch", Q["Alder"], "all")
    assert MARK["Alder"] not in manage("Larch", "get_document", {"doc_id": "Alder.md", "profile": "Alder"})


@pytest.mark.parametrize("walled", ["Alder", "Larch"])
def test_a_wall_blocks_a_named_search(home, walled):
    C.set_share(walled, "off")
    assert MARK["Alder"] not in named_search("Larch", Q["Alder"], "Alder")
    assert MARK["Alder"] not in named_search("Larch", Q["Alder"], ["Alder"])


@pytest.mark.parametrize("walled", ["Alder", "Larch"])
def test_a_wall_blocks_an_all_search(home, walled):
    C.set_share(walled, "off")
    out = named_search("Larch", Q["Alder"], "all")
    assert MARK["Alder"] not in out
    if walled == "Alder":                       # the others still answer an "all" search
        C.link("Larch", "Sorrel")                # cg354: "all" is the open project plus the ones it may read
        assert MARK["Sorrel"] in named_search("Larch", Q["Sorrel"], "all")


@pytest.mark.parametrize("walled", ["Alder", "Larch"])
def test_a_wall_blocks_named_reads_through_manage(home, walled):
    C.set_share(walled, "off")
    for action, args in (("get_document", {"doc_id": "Alder.md", "profile": "Alder"}),
                         ("describe_entity", {"id_or_name": "Quillfeather", "profile": "Alder"})):
        assert MARK["Alder"] not in manage("Larch", action, args), action


def test_a_wall_still_lets_the_project_read_itself(home):
    C.set_share("Alder", "off")
    assert MARK["Alder"] in named_search("Alder", Q["Alder"], "Alder")      # its own name: the home path
    assert MARK["Alder"] in named_search("Alder", Q["Alder"], "all")


def test_a_wall_blocks_a_named_query(home):
    """cg351: closed. An AI app's call (the MCP surface) is refused; see tests/test_cg351_wall.py."""
    from canongraph.authz import surface
    C.set_share("Alder", "off")
    srv = be("Larch")
    with surface("mcp"):
        try:
            out = repr(srv.query(spec={"source": "documents"}, profile="Alder"))
        except Exception as e:  # noqa: BLE001
            out = str(e)
    assert "Alder.md" not in out and "Not used by other projects" in out


# ── item 1/6: with Alder reads Larch, nothing of Alder reaches Larch or Sorrel ──────────────────

def test_one_way_nothing_of_the_reader_reaches_the_source_or_a_sideways_project(home):
    from canongraph.calls import calllist
    C.link_one_way("Alder", "Larch")
    C.link_one_way("Sorrel", "Larch")
    assert MARK["Larch"] in ask("Alder", Q["Larch"])
    for me in ("Larch", "Sorrel", "Birch"):
        for q in (Q["Alder"], Q["Larch"] + " " + Q["Alder"], "engagement invoices due"):
            out = ask(me, q)
            assert MARK["Alder"] not in out and "Alder" not in out, (me, q)
        assert "Alder" not in calllist.projects_for_ai(be(me))
    assert MARK["Sorrel"] not in ask("Alder", Q["Sorrel"] + " " + Q["Larch"])


def test_one_way_cached_answer_in_the_reader_is_never_served_elsewhere(home):
    from canongraph import answer_cache as AC
    C.link_one_way("Alder", "Larch")
    be("Alder")
    assert AC.save_agent("what does the vendor exit checklist say", f"It has {MARK['Larch']}.", ["Alder.md"])
    for me in ("Larch", "Sorrel"):
        out = ask(me, "what does the vendor exit checklist say")
        assert "Answered before" not in out
        be(me)
        assert AC.lookup("what does the vendor exit checklist say") is None


def test_a_cached_answer_does_not_outlive_the_removal_of_the_link(home):
    from canongraph import answer_cache as AC
    C.link_one_way("Alder", "Larch")
    be("Alder")
    assert AC.save_agent("what does the vendor exit checklist say", f"It has {MARK['Larch']}.", ["Alder.md"])
    assert AC.lookup("what does the vendor exit checklist say") is not None   # while the link stands
    C.link_one_way("Alder", "Larch", on=False)
    be("Alder")
    assert AC.lookup("what does the vendor exit checklist say") is None
    assert MARK["Larch"] not in ask("Alder", "what does the vendor exit checklist say")


def test_a_cached_answer_does_not_outlive_a_wall(home):
    from canongraph import answer_cache as AC
    C.link("Alder", "Larch")
    be("Alder")
    assert AC.save_agent("what does the vendor exit checklist say", f"It has {MARK['Larch']}.", ["Alder.md"])
    C.set_share("Larch", "off")
    be("Alder")
    assert AC.lookup("what does the vendor exit checklist say") is None


# ── item 3: state machine ───────────────────────────────────────────────────────────────────────

def _state(a, b):
    ca, cb = C.load(a) or {}, C.load(b) or {}
    two = b in (ca.get("linked") or []) or a in (cb.get("linked") or [])
    return (two, C.reads_in_force(a, ca, b, cb), C.reads_in_force(b, cb, a, ca))


def _grants(state):
    two, ab, ba = state
    return {"a<-b": two or ab, "b<-a": two or ba}


@pytest.mark.parametrize("start", ["none", "two", "ab", "ba"])
@pytest.mark.parametrize("op", ["two", "ab", "ba", "unlink_two", "unread_ab", "unread_ba"])
@pytest.mark.parametrize("fail_at", [1, 2])
def test_every_transition_failing_at_either_write_grants_nothing_new(home, monkeypatch, start, op, fail_at):
    a, b = "Alder", "Larch"
    {"none": lambda: None, "two": lambda: C.link(a, b), "ab": lambda: C.link_one_way(a, b),
     "ba": lambda: C.link_one_way(b, a)}[start]()
    before = _state(a, b)
    real, n = C.save, []

    def flaky(name, card):
        n.append(name)
        if len(n) == fail_at:
            raise OSError("disk full")
        real(name, card)
    monkeypatch.setattr(C, "save", flaky)
    run = {"two": lambda: C.link(a, b), "ab": lambda: C.link_one_way(a, b), "ba": lambda: C.link_one_way(b, a),
           "unlink_two": lambda: C.link(a, b, False), "unread_ab": lambda: C.link_one_way(a, b, False),
           "unread_ba": lambda: C.link_one_way(b, a, False)}[op]
    try:
        run()
    except (OSError, ValueError):
        pass
    monkeypatch.setattr(C, "save", real)
    C._CACHE.clear()
    after = _state(a, b)
    assert not (after[1] and after[2])
    if n and len(n) >= fail_at:                 # a save failed: old state, or one granting nothing new
        g0, g1 = _grants(before), _grants(after)
        assert after == before or all(g0[k] or not g1[k] for k in g0), (before, after)


def test_concurrent_opposite_one_way_links_never_make_both(home):
    errs = []

    def go(r, s):
        try:
            C.link_one_way(r, s)
        except ValueError as e:
            errs.append(e)
    for _ in range(5):
        C.link_one_way("Alder", "Larch", False)
        C.link_one_way("Larch", "Alder", False)
        ts = [threading.Thread(target=go, args=x) for x in (("Alder", "Larch"), ("Larch", "Alder"))]
        [t.start() for t in ts]
        [t.join() for t in ts]
        two, ab, ba = _state("Alder", "Larch")
        assert (ab, ba) in ((True, False), (False, True)) and not two


def test_concurrent_two_way_and_one_way_end_in_one_clean_state(home):
    for _ in range(5):
        C.link("Alder", "Larch", False)
        C.link_one_way("Alder", "Larch", False)
        ts = [threading.Thread(target=C.link, args=("Alder", "Larch")),
              threading.Thread(target=C.link_one_way, args=("Alder", "Larch"))]
        [t.start() for t in ts]
        [t.join() for t in ts]
        two, ab, ba = _state("Alder", "Larch")
        assert two != ab and not ba
        ca, cb = C.load("Alder"), C.load("Larch")
        if two:
            assert "reads" not in ca and "read_by" not in cb
        else:
            assert not ca.get("linked") and not cb.get("linked")


def test_a_new_project_given_a_name_left_in_an_old_card_inherits_nothing(home):
    """Cards written before cg348 still hold the names of projects deleted then (delete never cleaned
    `linked` before cg348). A project created now under such a name must not inherit the link."""
    c = dict(C.load("Larch")); c["linked"] = ["Hawthorn"]; c["read_by"] = ["Hawthorn"]; C.save("Larch", c)
    c = dict(C.load("Sorrel")); c["reads"] = ["Hawthorn"]; C.save("Sorrel", c)
    import canongraph.server as Srv
    P.create_profile("Hawthorn", topology_src="canongraph/topologies/universal.yaml")
    be("Hawthorn")
    Srv.ingest_document("Hawthorn.md", "Hawthorn Ostrander engagement: the Ostrander mill sale closes "
                        "in May. " * 3, source="Hawthorn.md")
    C.save("Hawthorn", {"memory": "Hawthorn", "kind": "other", "names": [["Hawthorn"]], "linked": [],
                        "by": "reading", "summary": "Hawthorn.", "figures": []})
    assert "Hawthorn" not in (C.load("Larch").get("linked") or [])
    assert "closes in May" not in ask("Larch", "Ostrander mill sale")
    assert MARK["Larch"] not in ask("Hawthorn", Q["Larch"])
    assert "Hawthorn" not in (C.load("Sorrel").get("reads") or [])


def test_creating_an_existing_project_again_keeps_its_links(home):
    C.link("Alder", "Larch")
    C.link_one_way("Sorrel", "Larch")
    P.create_profile("Larch", topology_src="canongraph/topologies/universal.yaml")    # idempotent
    assert C.load("Alder")["linked"] == ["Larch"] and C.load("Sorrel")["reads"] == ["Larch"]


def _archive_and_restore(name, monkeypatch):
    import time
    import canongraph.server as Srv
    from canongraph import project_archive as A
    monkeypatch.setattr(A, "_fault", lambda p: None)
    monkeypatch.setattr(A, "_JOB", None)
    Srv._reset_backend()

    def S():
        return Srv

    def wait():
        t0 = time.time()
        while time.time() - t0 < 60:
            st = A.status()
            if st and st.get("state") != "running":
                return st
            time.sleep(0.02)
        raise AssertionError("job did not finish")

    A.start_archive(S(), name)
    st = wait()
    assert st["state"] == "done", (st.get("error"), st.get("reason"))
    aid = next(x["id"] for x in A.list_archived() if x.get("name") == name)
    A.start_restore(S(), aid)
    st = wait()
    assert st["state"] == "done", (st.get("error"), st.get("reason"))
    return st["result"]["as"]


def test_a_restored_archive_does_not_bring_back_a_two_way_link(home, monkeypatch):
    be("Birch")
    P.create_profile("Rowan", topology_src="canongraph/topologies/universal.yaml")   # quiet: no store open
    C.save("Rowan", {"memory": "Rowan", "kind": "other", "names": [["Rowan"]], "linked": [], "by": "reading"})
    C.link("Rowan", "Larch")
    C.link_one_way("Sorrel", "Rowan")
    as_ = _archive_and_restore("Rowan", monkeypatch)
    assert as_ == "Rowan"
    C._CACHE.clear()
    assert _state("Rowan", "Larch") == (False, False, False)
    assert _state("Rowan", "Sorrel") == (False, False, False)
    from canongraph.calls import calllist
    assert "Larch" not in calllist.projects_for_ai(be("Rowan"))
    assert "Rowan" not in calllist.projects_for_ai(be("Larch"))


# ── item 5: the route ───────────────────────────────────────────────────────────────────────────

def test_the_route_refuses_any_direction_but_both_and_reads(home):
    import canongraph.server as Srv
    from starlette.testclient import TestClient
    c = TestClient(Srv.build_rest_app())
    for d in ("read_by", "READS", "", None, "both ", ["reads"], 1):
        r = c.post("/v1/reading/card", json={"from": "Alder", "link": "Larch", "direction": d})
        assert r.status_code == 400, d
    assert not C.load("Alder").get("linked") and "reads" not in C.load("Alder")
