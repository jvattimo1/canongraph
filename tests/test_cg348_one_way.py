"""cg348 - one-way links: "A reads B" (B feeds A). A question in A also looks in B, exactly as if the
two were linked; a question in B, or in another reader C of B, never gets anything of A. Real stores
holding invented passages on each side. Names: Larch (a playbook), Alder and Sorrel (engagements
that read it), Birch (an unrelated project), Linden (reads Alder)."""
from __future__ import annotations

import inspect
import json
import re
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from canongraph import cards as C, projectmap as PM
from canongraph import profile as P

TEXT = {
    "Larch": "The Larch playbook says the vendor exit checklist has twelve steps and starts with a "
             "data inventory. " * 3,
    "Alder": "Alder Quillfeather engagement: the Quillfeather invoices are due in March and the "
             "Quillfeather budget is large. " * 3,
    "Sorrel": "Sorrel Tamsin engagement: the Tamsin warehouse lease ends in June and the Tamsin "
              "landlord wants a deposit. " * 3,
    "Birch": "Birch Mossgate engagement: the Mossgate plant closure costs a lot of money. " * 3,
    "Linden": "Linden Vesper engagement: the Vesper board meets quarterly about the Vesper roadmap. " * 3,
}
NAMES = tuple(TEXT)
QUESTION = {"Larch": "What does the vendor exit checklist say?",
            "Alder": "Who handles the Quillfeather invoices?",
            "Sorrel": "When does the Tamsin warehouse lease end?"}
MARK = {"Larch": "twelve steps", "Alder": "due in March", "Sorrel": "lease ends in June",
        "Birch": "plant closure costs", "Linden": "board meets quarterly"}   # words only a passage holds
EVERYTHING = "Quillfeather Tamsin Mossgate Vesper Alder Sorrel Birch Linden"


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_SUPPORT_DIR", str(tmp_path / "support"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    monkeypatch.setenv("CG_MCP_TOOLS", "slim")
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_MIRROR", "CANONGRAPH_LOCK_MEMORIES"):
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


def ask(project: str, q: str) -> str:
    """A question put in `project`, answered by the AI-app search tool (which adds the notes and
    passages from other projects)."""
    import canongraph.server as Srv
    from canongraph import slim
    P.set_active_profile(project)
    Srv._reset_backend()
    C._CACHE.clear()
    return slim.search(q, fresh=True)


def reads(a, b):
    return C.link_one_way(a, b)


def related_names(me, q):
    return [n for n, *_ in C.related(me, q, cards=C.all_cards(), mine=C.load(me))]


# ── the meaning ─────────────────────────────────────────────────────────────────────────────────

def test_a_question_in_the_reader_finds_the_sources_passage(home):
    reads("Alder", "Larch")
    out = ask("Alder", QUESTION["Larch"])
    assert "other memory Larch" in out and "twelve steps" in out


def test_a_question_in_the_source_never_returns_anything_of_the_reader(home):
    reads("Alder", "Larch")
    for q in (QUESTION["Alder"], "Who handles the Quillfeather invoices at Alder?", EVERYTHING):
        out = ask("Larch", q)
        assert MARK["Alder"] not in out and "other memory Alder" not in out
    assert related_names("Larch", QUESTION["Alder"]) == []
    assert related_names("Larch", EVERYTHING) == []


def test_two_readers_of_one_source_never_see_each_other(home):
    reads("Alder", "Larch")
    reads("Sorrel", "Larch")
    assert "twelve steps" in ask("Alder", QUESTION["Larch"])
    assert "twelve steps" in ask("Sorrel", QUESTION["Larch"])
    for me, other in (("Alder", "Sorrel"), ("Sorrel", "Alder")):
        out = ask(me, EVERYTHING + " vendor exit checklist")
        assert MARK[other] not in out and f"other memory {other}" not in out
        assert related_names(me, QUESTION[other]) == ["Larch"]
    assert "twelve steps" not in ask("Birch", EVERYTHING + " vendor exit checklist")


def test_no_transitivity(home):
    reads("Linden", "Alder")       # Linden reads Alder
    reads("Alder", "Larch")        # Alder reads Larch
    out = ask("Linden", "vendor exit checklist and Quillfeather invoices")
    assert MARK["Alder"] in out and "twelve steps" not in out and "other memory Larch" not in out
    assert related_names("Linden", "vendor exit checklist") == ["Alder"]
    out = ask("Alder", EVERYTHING + " vendor exit checklist")
    assert "twelve steps" in out and MARK["Linden"] not in out


def test_a_wall_on_either_side_blocks_a_one_way_link(home):
    reads("Alder", "Larch")
    C.set_share("Larch", "off")
    assert "twelve steps" not in ask("Alder", QUESTION["Larch"])
    C.set_share("Larch", "linked")
    assert "twelve steps" in ask("Alder", QUESTION["Larch"])
    C.set_share("Alder", "off")
    assert "twelve steps" not in ask("Alder", QUESTION["Larch"])
    with pytest.raises(ValueError):                    # adding a link to a walled project is refused
        C.link_one_way("Sorrel", "Alder")
    C.link_one_way("Alder", "Larch", on=False)         # removing never is


def test_a_half_write_grants_nothing_in_either_direction(home):
    from canongraph.calls import calllist
    import canongraph.server as Srv
    c = dict(C.load("Alder")); c["reads"] = ["Larch"]; C.save("Alder", c)       # the reader's card only
    assert "twelve steps" not in ask("Alder", QUESTION["Larch"])
    assert MARK["Alder"] not in ask("Larch", EVERYTHING)
    c = dict(C.load("Alder")); c.pop("reads"); C.save("Alder", c)
    c = dict(C.load("Larch")); c["read_by"] = ["Alder"]; C.save("Larch", c)     # the source's card only
    assert "twelve steps" not in ask("Alder", QUESTION["Larch"])
    assert MARK["Alder"] not in ask("Larch", EVERYTHING)
    P.set_active_profile("Alder")
    Srv._reset_backend()
    assert "Larch" not in calllist.projects_for_ai(Srv)


def test_a_failed_second_write_leaves_nothing_in_force(home, monkeypatch):
    real, calls = C.save, []

    def flaky(name, card):
        calls.append(name)
        if len(calls) == 2:
            raise OSError("disk full")
        real(name, card)
    monkeypatch.setattr(C, "save", flaky)
    with pytest.raises(OSError):
        C.link_one_way("Alder", "Larch")
    monkeypatch.setattr(C, "save", real)
    assert "reads" not in C.load("Alder") and "read_by" not in C.load("Larch")
    assert "twelve steps" not in ask("Alder", QUESTION["Larch"])


def test_the_call_list_honours_reads_in_the_readers_direction_only(home):
    from canongraph.calls import calllist
    import canongraph.server as Srv
    reads("Alder", "Larch")
    for me, expect_in, expect_out in (("Alder", {"Larch"}, set()), ("Larch", set(), {"Alder"}),
                                      ("Sorrel", set(), {"Alder", "Larch"})):
        P.set_active_profile(me)
        Srv._reset_backend()
        got = set(calllist.projects_for_ai(Srv))
        assert expect_in <= got and not (expect_out & got)


# ── a pair is two-way, one-way or not linked ────────────────────────────────────────────────────

def test_one_way_replaces_two_way_and_two_way_replaces_one_way(home):
    C.link("Alder", "Larch")
    assert C.link_one_way("Alder", "Larch")["converted"] is True
    assert C.load("Alder").get("linked", []) == [] and C.load("Larch").get("linked", []) == []
    assert C.load("Alder")["reads"] == ["Larch"] and C.load("Larch")["read_by"] == ["Alder"]
    assert MARK["Alder"] not in ask("Larch", EVERYTHING)
    C.link("Alder", "Larch")                                  # two-way again: the one-way lists go
    assert "reads" not in C.load("Alder") and "read_by" not in C.load("Larch")
    assert MARK["Alder"] in ask("Larch", QUESTION["Alder"])
    assert "twelve steps" in ask("Alder", QUESTION["Larch"])
    assert C.link_one_way("Sorrel", "Larch")["converted"] is False


def test_both_directions_one_way_is_refused_in_words(home):
    reads("Alder", "Larch")
    with pytest.raises(ValueError, match=r"Use a two-way link\."):
        C.link_one_way("Larch", "Alder")
    assert C.load("Alder")["reads"] == ["Larch"] and "reads" not in C.load("Larch")
    C.link_one_way("Alder", "Larch", on=False)                # to reverse it: remove, then add
    C.link_one_way("Larch", "Alder")
    assert MARK["Alder"] in ask("Larch", QUESTION["Alder"])
    assert "twelve steps" not in ask("Alder", QUESTION["Larch"])


def test_a_leftover_of_the_reverse_direction_neither_blocks_nor_leaks(home):
    c = dict(C.load("Larch")); c["reads"] = ["Alder"]; C.save("Larch", c)    # half of "Larch reads Alder"
    C.link_one_way("Alder", "Larch")
    assert "reads" not in C.load("Larch") and C.load("Larch")["read_by"] == ["Alder"]


def test_names_are_checked_as_link_checks_them(home):
    for a, b in (("Alder", "Alder"), ("Alder", "Nope"), ("Nope", "Alder")):
        with pytest.raises(ValueError):
            C.link_one_way(a, b)
    C.set_share("Birch", "off")
    for a, b in (("Alder", "Birch"), ("Birch", "Alder")):
        with pytest.raises(ValueError, match="Not used by other projects"):
            C.link_one_way(a, b)
    C.link_one_way("Alder", "Birch", on=False)                # removal is always allowed


def test_removal_clears_a_leftover_of_one_side(home):
    reads("Alder", "Larch")
    c = dict(C.load("Larch")); c.pop("read_by"); C.save("Larch", c)
    C.link_one_way("Alder", "Larch", on=False)
    assert "reads" not in C.load("Alder")


def test_a_persons_one_way_lists_survive_a_rewrite_of_the_card(home):
    reads("Alder", "Larch")
    assert C._keep_person(C.load("Alder"), {"memory": "Alder", "by": "reading"})["reads"] == ["Larch"]
    assert C._keep_person(C.load("Larch"), {"by": "reading"})["read_by"] == ["Alder"]


# ── delete and rename ───────────────────────────────────────────────────────────────────────────

def test_deleting_a_project_removes_its_name_from_every_link_list(home):
    C.link("Birch", "Sorrel")
    reads("Alder", "Larch")
    reads("Sorrel", "Alder")
    P.set_active_profile("Birch")
    P.delete_profile("Alder")
    assert "read_by" not in C.load("Larch") and "reads" not in C.load("Sorrel")
    P.delete_profile("Linden")
    P.delete_profile("Birch")
    assert C.load("Sorrel").get("linked", []) == []
    P.create_profile("Alder", topology_src="canongraph/topologies/universal.yaml")
    assert C.reads_in_force("Alder", C.load("Alder"), "Larch", C.load("Larch")) is False


def test_renaming_a_project_keeps_its_one_way_link_under_the_new_name_only(home):
    # cg351 (F6): a rename keeps one-way links as it keeps two-way ones; the old name is gone everywhere
    reads("Alder", "Larch")
    P.set_active_profile("Birch")
    P.rename_profile("Alder", "Hazel")
    assert C.load("Larch")["read_by"] == ["Hazel"] and C.load("Hazel")["reads"] == ["Larch"]
    assert "Alder" not in str(C.load("Larch"))


# ── the card route ──────────────────────────────────────────────────────────────────────────────

def _http(monkeypatch, tokens):
    import canongraph.server as Srv
    monkeypatch.setenv("CG_TOKENS", tokens)
    return TestClient(Srv.build_http_app())


def _rest():
    import canongraph.server as Srv
    return TestClient(Srv.build_rest_app())


def test_the_default_direction_is_the_old_two_way_call(home):
    c = _rest()
    r = c.post("/v1/reading/card", json={"link": "Alder"})
    assert r.status_code == 200 and "one_way" not in r.json()
    assert C.load("Larch")["linked"] == ["Alder"] and C.load("Alder")["linked"] == ["Larch"]
    assert "reads" not in C.load("Larch") and "read_by" not in C.load("Larch")
    r = c.post("/v1/reading/card", json={"link": "Alder", "direction": "both", "linked": False})
    assert r.status_code == 200 and C.load("Larch")["linked"] == []
    assert c.post("/v1/reading/card", json={"link": "Alder", "direction": "sideways"}).status_code == 400


def test_the_route_links_one_way_and_says_when_it_converted(home):
    c = _rest()
    c.post("/v1/reading/card", json={"link": "Alder"})
    r = c.post("/v1/reading/card", json={"from": "Alder", "link": "Larch", "direction": "reads"})
    assert r.status_code == 200
    assert r.json()["one_way"] == {"direction": "reads", "from": "Alder", "other": "Larch", "converted": True}
    assert C.load("Alder")["reads"] == ["Larch"]
    others = {o["name"]: o for o in r.json()["others"]}
    assert others["Alder"]["read_by"] is True and others["Alder"]["reads"] is False
    r = c.post("/v1/reading/card", json={"from": "Larch", "link": "Alder", "direction": "reads"})
    assert r.status_code == 400 and r.json()["error"] == "Use a two-way link."
    r = c.post("/v1/reading/card", json={"from": "Alder", "link": "Larch", "direction": "reads", "linked": False})
    assert r.status_code == 200 and "reads" not in C.load("Alder")


def test_rights_for_a_one_way_link_are_the_rights_for_a_link(home, monkeypatch):
    c = _http(monkeypatch, "bob:tokB:writer,alice:tokA:admin,carol:tokC:reader")
    w, a, rd = ({"Authorization": f"Bearer {t}"} for t in ("tokB", "tokA", "tokC"))
    body = {"from": "Alder", "link": "Sorrel", "direction": "reads"}
    assert c.post("/api/v1/reading/card", headers=w, json=body).status_code == 403
    assert c.post("/api/v1/reading/card", headers=rd, json=body).status_code == 403
    assert "reads" not in C.load("Alder")
    assert c.post("/api/v1/reading/card", headers=w,
                  json={"link": "Birch", "direction": "reads"}).status_code == 200      # the open project
    assert C.load("Larch")["reads"] == ["Birch"]
    assert c.post("/api/v1/reading/card", headers=a, json=body).status_code == 200
    assert C.load("Alder")["reads"] == ["Sorrel"]
    assert c.post("/api/v1/reading/card", headers=w, json=dict(body, linked=False)).status_code == 403
    assert C.load("Alder")["reads"] == ["Sorrel"]
    monkeypatch.setenv("CANONGRAPH_LOCK_MEMORIES", "1")
    assert c.post("/api/v1/reading/card", headers=a, json=dict(body, linked=False)).status_code == 403


def test_read_only_mode_cannot_make_a_one_way_link(home, monkeypatch):
    monkeypatch.setenv("CG_READ_ONLY", "1")
    r = _rest().post("/v1/reading/card", json={"from": "Alder", "link": "Larch", "direction": "reads"})
    assert r.status_code == 403 and "reads" not in (C.load("Alder") or {})


def test_no_mcp_tool_and_no_manage_action_can_add_or_remove_a_one_way_link():
    root = Path(inspect.getfile(C)).parent
    users = sorted(str(p.relative_to(root)) for p in root.rglob("*.py")
                   if p.name != "cards.py" and re.search(r"link_one_way|['\"]read_by['\"]|drop_project", p.read_text("utf-8")))
    # the card route, the map's read, calls (reading the rule) and the clean-up on delete/rename/archive
    assert set(users) <= {"reading.py", "projectmap.py", "profile.py", "project_archive.py"}, users
    for mod in ("server.py", "slim.py", "querytool.py", "cli.py"):
        text = (root / mod).read_text("utf-8")
        assert "link_one_way" not in text and "\"read_by\"" not in text, mod
    import canongraph.server as Srv
    assert inspect.getsource(Srv).count("cards.link(") == 1          # the New project form, as before


# ── the map ─────────────────────────────────────────────────────────────────────────────────────

def test_the_map_reports_reads_and_read_by_as_in_force_and_leftovers_as_broken(home):
    reads("Alder", "Larch")
    reads("Sorrel", "Larch")
    c = dict(C.load("Birch")); c["reads"] = ["Linden"]; C.save("Birch", c)         # one side only
    rows = {r["name"]: r for r in PM.read("Larch")["projects"]}
    assert rows["Alder"]["reads"] == ["Larch"] and rows["Alder"]["read_by"] == []
    assert rows["Larch"]["read_by"] == ["Alder", "Sorrel"] and rows["Larch"]["reads"] == []
    assert rows["Birch"]["reads"] == [] and rows["Linden"]["read_by"] == []
    assert rows["Birch"]["broken"] == [{"name": "Linden", "side": "reads"}]
    assert rows["Linden"]["broken"] == [{"name": "Birch", "side": "read_by"}]
    assert rows["Alder"]["broken"] == [] and rows["Alder"]["links"] == []
    C.link_one_way("Birch", "Linden", on=False)                                    # the page's Remove
    assert all(r["broken"] == [] for r in PM.read("Larch")["projects"])


def test_the_map_read_writes_nothing(home):
    reads("Alder", "Larch")
    before = {n: C.path_for(n).read_bytes() for n in NAMES}
    assert json.dumps(PM.read("Larch"))
    assert before == {n: C.path_for(n).read_bytes() for n in NAMES}
