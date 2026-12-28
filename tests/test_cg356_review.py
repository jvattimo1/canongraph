"""cg356 - independent review of cg354 ("a named read needs a link", "a switch asks the person"). Real stores
with invented passages (Larch is the open project, Alder the one named; Sorrel and Birch are bystanders; Fern
and Hazel are made in the test). "An AI app" is the MCP surface."""
from __future__ import annotations

import asyncio
import gc
import json
import types

import pytest

from canongraph import cards as C
from canongraph import profile as P
from canongraph import switch_approval as SA
from canongraph.authz import surface
from tests.test_cg350_review import MARK, Q, be, home, manage, named_search  # noqa: F401
from tests.test_cg354_named_reads import NOT_LINKED, Ask, _auth, _ctx


@pytest.fixture(autouse=True)
def _fresh_approvals():
    SA.reset()
    yield
    SA.reset()


def _switch_as_ai_app(S, name, how="approved by the person"):
    with surface("mcp"):
        tok = SA.OK.set(how)
        try:
            return S.use_profile(name)
        finally:
            SA.OK.reset(tok)


# ── F1: a project the AI app just made, and that holds nothing, is switched to without asking ──────

def test_the_setup_wizard_run_by_an_ai_app_creates_and_opens_a_new_project(home):
    """skills/setup: `setup_apply create_simple {name}` creates the memory AND switches to it. Since cg354 the
    switch inside the wizard was refused ("needs the person's yes") after the project was already made."""
    S = be("Larch")
    with surface("mcp"):
        out = S.setup_apply("create_simple", {"name": "Fern"})
    assert "error" not in out and out.get("ok") is not False, out
    assert P.read_active_profile() == "Fern" and S._active_name() == "Fern"


def test_create_then_switch_needs_no_question_for_a_new_empty_project(home):
    """skills/context-init and manage-memory: create_profile, then use_profile. A client that cannot ask
    must still be able to open the empty project it just made."""
    be("Larch")
    out = manage("Larch", "create_profile", {"name": "Fern"})
    assert "error" not in out.lower()[:40], out
    from canongraph import slim
    with surface("mcp"):                         # the same process: no be(), which would reset the open project
        out = slim.manage("use_profile", {"name": "Fern"})
    assert "Fern" in out and "ask again" not in out, out
    assert P.read_active_profile() == "Fern"
    ask = Ask()
    S = be("Larch")
    SA.reset()
    S2 = be("Larch")
    with surface("mcp"):
        S2.create_profile("Hazel")
    assert _auth(S, _ctx(), "Hazel", ask)[1] is None and ask.questions == []


def test_an_existing_project_named_in_create_is_not_new(home):
    C.link("Larch", "Alder")                    # so that "create" of the existing Alder is a permitted read
    S = be("Larch")
    with surface("mcp"):
        S.create_profile("Alder")                # idempotent: Alder exists, holds documents
        out = S.use_profile("Alder")
    assert "ask again" in out["error"]
    assert P.read_active_profile() == "Larch"


def test_a_new_project_that_already_holds_documents_asks(home):
    S = be("Larch")
    with surface("mcp"):
        S.create_profile("Fern")
    with S._bind_profile("Fern"):               # the engine's own work (an import) fills it
        S.ingest_document("Fern.md", "Fern Wrenfield engagement: the Wrenfield audit closes in May. " * 3,
                          source="Fern.md")
    with surface("mcp"):
        out = S.use_profile("Fern")
    assert "ask again" in out["error"]


def test_a_project_made_by_the_person_is_not_new_to_the_ai_app(home):
    P.create_profile("Hazel", topology_src="canongraph/topologies/universal.yaml")   # the person, in the app
    S = be("Larch")
    with surface("mcp"):
        out = S.use_profile("Hazel")
    assert "ask again" in out["error"]


# ── F2: an AI app's own switch is not "the project the person has open" for anyone else ─────────────

def test_an_approval_does_not_pass_to_another_app_through_the_on_disk_pointer(home):
    S = be("Larch")
    one = _ctx("Claude Desktop")
    assert _auth(S, one, "Alder", Ask(True))[1] is None
    assert "error" not in _switch_as_ai_app(S, "Alder")      # Claude Desktop is now in Alder: pointer = Alder
    S = be("Larch")                                          # another AI app's process, still in Larch
    assert S._active_name() == "Larch"                       # resolved once, as a real process is
    P.set_active_profile("Alder", by_ai_app=True)            # (be() rewrote the pointer; put back what the switch wrote)
    ask = Ask(False)
    how, words = _auth(S, _ctx("Cursor"), "Alder", ask)
    assert ask.questions == ["Cursor wants to switch to Alder. Allow?"], (how, words)
    with surface("mcp"):
        out = S.use_profile("Alder")                         # and the backstop agrees
    assert "ask again" in out["error"]


def test_the_person_opening_the_project_again_is_followed(home):
    S = be("Larch")
    assert S._active_name() == "Larch"
    P.set_active_profile("Alder", by_ai_app=True)
    P.set_active_profile("Alder")                            # the person opened Alder in the app (REST, CLI)
    ask = Ask()
    assert _auth(S, _ctx("Cursor"), "Alder", ask)[0] == "follows the person's open project"
    assert ask.questions == []


def test_an_ai_app_switch_through_the_real_door_marks_the_pointer_as_its_own(home):
    S = be("Larch")
    assert "error" not in _switch_as_ai_app(S, "Alder")
    assert P.read_active_profile() == "Alder" and not P.active_set_by_person()
    S = be("Larch")
    with surface("rest"):                                   # the desktop page switches: the person's choice
        S.use_profile("Alder")
    assert P.active_set_by_person()


def test_a_walled_project_is_not_entered_by_following_an_ai_apps_pointer(home):
    S = be("Larch")
    assert S._active_name() == "Larch"
    P.set_active_profile("Alder", by_ai_app=True)
    C.set_share("Alder", "off")
    with surface("mcp"):
        out = S.use_profile("Alder")
    assert "Not used by other projects" in out["error"]


# ── F3: a session is the MCP session object, not a reusable address ─────────────────────────────────

def test_a_new_session_at_the_address_of_an_ended_one_is_not_covered(home):
    """CPython reuses the address (`id`) of a freed object: a session keyed by `id(session)` hands an ended
    session's approval to the next connection that lands at the same address (HTTP transport: many
    sessions in one process). Simulated deterministically: every object at one address."""
    S = be("Larch")
    one = _ctx("Claude Desktop")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(SA, "id", lambda o: 4242, raising=False)
        assert _auth(S, one, "Alder", Ask(True))[1] is None
        del one
        gc.collect()
        two = _ctx("Claude Desktop")
        ask = Ask(False)
        _auth(S, two, "Sorrel", ask)
    assert ask.questions == ["Claude Desktop wants to switch to Sorrel. Allow?"]


# ── F4: refused and declined switches are recorded for the person ──────────────────────────────────

def _log_rows(S):
    from canongraph import session_log as SL
    rows = []
    for s in SL.list_sessions(S._resolved().root):
        rows += SL.entries(S._resolved().root, s["id"])["entries"]
    return rows


@pytest.mark.parametrize("answer,word", [(False, "declined"), (None, "could not ask")])
def test_a_refused_or_declined_switch_is_in_the_session_log(home, answer, word):
    S = be("Larch")
    _auth(S, _ctx("Cursor"), "Alder", Ask(answer))
    rows = _log_rows(S)
    assert any(r["tool"] == "use_profile" and "Alder" in str(r["ok"]) and word in str(r["ok"]) for r in rows), rows


def test_a_switch_refused_at_a_wall_is_in_the_session_log(home):
    S = be("Larch")
    C.set_share("Alder", "off")
    _auth(S, _ctx("Cursor"), "Alder", Ask())
    assert any(r["tool"] == "use_profile" and "Alder" in str(r["ok"]) for r in _log_rows(S))


# ── F5: memory_status gives an unlinked project's counts ───────────────────────────────────────────

def test_memory_status_lists_an_unlinked_project_by_name_only(home):
    S = be("Larch")
    with surface("mcp"):
        mem = {m["name"]: m for m in S.memory_status()["memories"]}
    assert set(mem["Alder"]) <= {"name", "default_write_target"}, mem["Alder"]
    assert "documents" in mem["Larch"]
    C.link("Larch", "Alder")
    with surface("mcp"):
        mem = {m["name"]: m for m in be("Larch").memory_status()["memories"]}
    assert "documents" in mem["Alder"]
    mem = {m["name"]: m for m in be("Larch").memory_status()["memories"]}      # the desktop page: unchanged
    assert "documents" in mem["Sorrel"]


# ── F6: the call list and the answer cache use the same rule as the gate (a damaged card) ──────────

def test_the_call_list_scope_uses_the_one_rule(home):
    from canongraph.calls import calllist
    S = be("Larch")
    C.link("Larch", "Alder")
    assert "Alder" in calllist.projects_for_ai(S)
    C.path_for("Alder").write_text("{not json", encoding="utf-8")          # a damaged card counts as walled
    C._CACHE.clear()
    assert not S._may_read_from_ai_app("Alder")
    assert "Alder" not in calllist.projects_for_ai(S)


# ── F7: schema view/history of a linked project is a read ──────────────────────────────────────────

def test_schema_view_of_a_linked_project_is_a_read_and_changes_stay_refused(home):
    S = be("Larch")
    with surface("mcp"):
        assert NOT_LINKED in repr(S.schema("view", profile="Alder"))
    C.link("Larch", "Alder")
    with surface("mcp"):
        out = S.schema("view", profile="Alder")
        assert "error" not in out, out
        hist = S.schema("history", profile="Alder")
        assert "history" in hist, hist
        out = S.schema("add_property", {"entity_type": "organization", "name": "x"}, profile="Alder")
    assert "Switch to Alder to change it" in out["error"]


# ── F8: stale words ────────────────────────────────────────────────────────────────────────────────

def test_create_profile_no_longer_tells_an_ai_app_to_write_with_profile(home):
    import canongraph.server as S
    doc = " ".join((S.create_profile.__doc__ or "").split())
    assert "profile=` on a write to file into it" not in doc


# ── checks that hold (pinned) ──────────────────────────────────────────────────────────────────────

def test_after_an_approved_switch_the_gate_follows_the_new_open_project(home):
    C.link("Larch", "Sorrel")
    S = be("Larch")
    assert MARK["Sorrel"] in named_search("Larch", Q["Sorrel"], "Sorrel")
    S = be("Larch")
    assert "error" not in _switch_as_ai_app(S, "Alder")
    with surface("mcp"):
        out = repr(S.search(Q["Sorrel"], profile="Sorrel"))     # Alder is not linked to Sorrel
        assert MARK["Sorrel"] not in out and "is not linked to Alder" in out
        out = repr(S.search(Q["Larch"], profile="Larch"))       # nor to Larch, the project it came from
        assert MARK["Larch"] not in out and "is not linked to Alder" in out


def test_a_link_removed_mid_session_is_refused_at_the_next_call(home):
    C.link("Larch", "Alder")
    S = be("Larch")
    with surface("mcp"):
        assert MARK["Alder"] in repr(S.search(Q["Alder"], profile="Alder"))
        C.link("Larch", "Alder", on=False)
        out = repr(S.search(Q["Alder"], profile="Alder"))
    assert MARK["Alder"] not in out and NOT_LINKED in out


def test_links_are_not_transitive(home):
    C.link("Larch", "Alder")
    C.link("Alder", "Sorrel")
    out = named_search("Larch", Q["Sorrel"], "Sorrel")
    assert MARK["Sorrel"] not in out and "is not linked to Larch" in out
    assert MARK["Sorrel"] not in named_search("Larch", Q["Sorrel"], "all")


@pytest.mark.parametrize("content", ["{not json", json.dumps({"switch": "NEVER"}), json.dumps(["never"])])
def test_a_missing_or_damaged_setting_means_ask(home, content):
    from canongraph.overview import direct
    assert SA.mode() == "session"
    direct._app_file().parent.mkdir(parents=True, exist_ok=True)
    direct._app_file().write_text(content, encoding="utf-8")
    assert SA.mode() == "session"


def test_never_ask_restores_the_switch_only(home):
    from canongraph.overview import direct
    S = be("Larch")
    direct.save_settings(S, switch="never")
    with surface("mcp"):
        assert NOT_LINKED in repr(S.search(Q["Alder"], profile="Alder"))
        try:
            out = repr(S.ingest_document("x.md", "x", source="x.md", profile="Alder"))
        except Exception as e:  # noqa: BLE001
            out = str(e)
    assert "Switch to Alder to change it" in out


def test_no_tool_an_ai_app_holds_changes_the_switch_setting():
    import canongraph.server as S
    from canongraph import slim
    from tests.test_cg351_wall import _tools
    for name, fn in _tools().items():
        assert "switch" not in __import__("inspect").signature(__import__("inspect").unwrap(fn)).parameters, name
    assert "save_settings" not in __import__("inspect").getsource(slim)
    assert all("save_settings(" not in __import__("inspect").getsource(f)
               for f in (S.use_profile, S.create_profile, S.setup_apply))
