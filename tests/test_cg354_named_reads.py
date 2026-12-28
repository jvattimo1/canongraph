"""cg354 - an AI app needs a link to READ another project by name, and may not CHANGE one at all; a switch of
the open project asks the person once per session. Real stores with invented passages (Larch is the open
project, Alder the one named; Sorrel and Birch are bystanders). "An AI app" is the MCP surface."""
from __future__ import annotations

import asyncio
import inspect
import types

import pytest

from canongraph import cards as C
from canongraph import profile as P
from canongraph import switch_approval as SA
from canongraph.authz import surface
from tests.test_cg350_review import MARK, Q, be, home, manage, named_search  # noqa: F401
from tests.test_cg351_wall import COVERED, _docs, _kwargs, _run, _tools

# ── every enumerated path, classified ───────────────────────────────────────────────────────────
READS = {"contradictions", "describe_entity", "gaps", "get_document", "get_topology", "list_documents",
         "memory_status", "neighbors", "provenance_query", "query", "resolve", "review_batch", "search",
         "call_brief"}
WRITES = {"alias", "distrust", "extend", "ingest", "ingest_document", "ingest_file", "merge",
          "promote_property", "propose", "prune", "prune_undo", "purge", "redact", "retract", "review_decide",
          "schema", "unify_property", "call_import"}
ADMIN = {"use_profile", "create_profile", "delete_profile", "rename_profile"}   # tested apart below

NOT_LINKED = "is not linked to Larch, so it can't be read from here. Link them on the Projects map, or switch to Alder."
DIFFERENT = "Alder is a different project from the one you are working in (Larch). Switch to Alder to change it."
REFUSALS = (NOT_LINKED, DIFFERENT, "is set to \"Not used by other projects\"")

SCENARIOS = {
    "linked": lambda: C.link("Larch", "Alder"),
    "none": lambda: None,
    "one_way_wrong_way": lambda: C.link_one_way("Alder", "Larch"),     # Alder reads Larch, not the reverse
    "one_way_right_way": lambda: C.link_one_way("Larch", "Alder"),     # Larch reads Alder
    "open_open": lambda: (C.set_share("Larch", "open"), C.set_share("Alder", "open")),
    "open_only_one": lambda: C.set_share("Alder", "open"),
}
READABLE = {"linked": True, "none": False, "one_way_wrong_way": False, "one_way_right_way": True,
            "open_open": True, "open_only_one": False}


def test_every_path_is_classified_read_or_write():
    assert READS | WRITES == set(COVERED)
    assert not (READS & WRITES)


def test_the_gate_and_the_automatic_look_ups_share_one_function():
    import canongraph.server as S
    assert "may_read" in inspect.getsource(C.related)
    assert "may_read" in inspect.getsource(S._may_read_from_ai_app)


def _gate_words_present(out: str) -> bool:
    return any(w in out for w in REFUSALS)


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
@pytest.mark.parametrize("tool", sorted((READS | WRITES) - {"call_import"}))
def test_a_named_project_is_read_only_with_a_link_and_never_changed(home, tool, scenario):
    SCENARIOS[scenario]()
    fn = _tools()[tool]
    kw = _kwargs(fn, "Alder")
    before = _docs("Alder")
    S = be("Larch")
    with surface("mcp"):
        out = _run(getattr(S, fn.__name__, fn), **kw)
    if tool in WRITES:
        assert DIFFERENT in out, (tool, scenario, out[:300])
        assert _docs("Alder") == before
    elif READABLE[scenario]:
        assert not _gate_words_present(out), (tool, scenario, out[:300])
    else:
        assert NOT_LINKED in out, (tool, scenario, out[:300])
        assert MARK["Alder"] not in out                       # nothing of A beyond its name


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_call_import_into_another_project_is_a_change(home, scenario):
    """An AI app files a call into the OPEN project only; naming another is refused whatever the links."""
    from canongraph.calls import importer as IM
    SCENARIOS[scenario]()
    S = be("Larch")
    args = {"title": "Larch pricing sync", "started": "2026-11-03T14:30:00Z", "project": "Alder",
            "segments": [{"speaker": "Mara Lind", "start": 0, "end": 5, "text": "Hello"}],
            "source": {"platform": "Notion", "id": "n1", "url": "https://example.test/n1"}}
    with surface("mcp"):
        out = IM.import_call(S, args)
    assert out.get("code") in ("other_project", "no_such_project", "bad_args", "invalid") or "error" in out
    if out.get("code") == "other_project":
        assert DIFFERENT in out["error"]
    assert not out.get("filed")


def test_a_search_with_a_project_name_and_all_follow_the_links(home):
    assert MARK["Alder"] not in named_search("Larch", Q["Alder"], "Alder")
    assert NOT_LINKED in named_search("Larch", Q["Alder"], "Alder")
    C.link("Larch", "Alder")
    assert MARK["Alder"] in named_search("Larch", Q["Alder"], "Alder")
    out = named_search("Larch", Q["Alder"], "all")
    assert MARK["Alder"] in out and MARK["Sorrel"] not in named_search("Larch", Q["Sorrel"], "all")
    assert "Looked in: Larch, Alder." in out


def test_an_all_search_says_which_projects_it_looked_in_even_when_it_looked_only_at_its_own(home):
    out = named_search("Larch", Q["Larch"], "all")
    assert "Looked in: Larch." in out and MARK["Larch"] in out
    C.link("Larch", "Alder")
    C.link("Larch", "Birch")
    assert "Looked in: Larch, Alder, Birch." in named_search("Larch", Q["Larch"], "all")


def test_the_refusal_is_the_same_whether_or_not_the_thing_exists(home):
    one = manage("Larch", "get_document", {"doc_id": "Alder.md", "profile": "Alder"})
    two = manage("Larch", "get_document", {"doc_id": "no-such-document.md", "profile": "Alder"})
    assert one == two and NOT_LINKED in one
    assert "Quillfeather" not in one


def test_a_linked_project_is_read_but_never_written_through_manage(home):
    C.link("Larch", "Alder")
    assert MARK["Alder"] in manage("Larch", "get_document", {"doc_id": "Alder.md", "profile": "Alder"})
    out = manage("Larch", "ingest_document", {"doc_id": "x.md", "text": "Quillfeather note", "profile": "Alder"})
    assert DIFFERENT in out
    assert "x.md" not in _docs("Alder")


def test_a_one_way_link_reads_in_one_direction_only(home):
    C.link_one_way("Alder", "Larch")                       # Alder reads Larch
    assert NOT_LINKED in named_search("Larch", Q["Alder"], "Alder")
    assert MARK["Larch"] in named_search("Alder", Q["Larch"], "Larch")


def test_the_project_list_gives_an_ai_app_names_everywhere_and_details_only_where_it_may_read(home):
    C.link("Larch", "Alder")
    S = be("Larch")
    with surface("mcp"):
        rows = {r["name"]: r for r in S.list_profiles()["profiles"]}
    assert set(rows) == {"Larch", "Alder", "Sorrel", "Birch"}
    assert "counts" in rows["Larch"] and "counts" in rows["Alder"]
    for n in ("Sorrel", "Birch"):
        assert set(rows[n]) == {"name", "active"}, rows[n]
    with surface("rest"):
        assert all("counts" in r for r in S.list_profiles()["profiles"])


def test_memory_status_detail_of_an_unlinked_project_is_refused(home):
    S = be("Larch")
    with surface("mcp"):
        assert NOT_LINKED in _run(S.memory_status, profile="Alder")
        assert NOT_LINKED not in _run(S.memory_status)


def test_the_desktop_and_the_engine_still_name_any_project(home):
    S = be("Larch")
    for surf in ("rest", None):
        with surface(surf):
            assert MARK["Alder"] in repr(S.search(Q["Alder"], profile="Alder"))
            assert "Alder.md" in _run(S.query, spec={"source": "documents"}, profile="Alder")


def test_a_wall_still_comes_first_and_is_never_a_link(home):
    C.link("Larch", "Alder")
    C.set_share("Alder", "off")
    S = be("Larch")
    with surface("mcp"):
        out = _run(S.query, spec={"source": "documents"}, profile="Alder")
    assert "is set to \"Not used by other projects\"" in out


def test_admin_verbs_that_name_another_project(home):
    C.link("Larch", "Alder")
    S = be("Larch")
    with surface("mcp"):
        assert DIFFERENT in _run(S.delete_profile, name="Alder", confirm=True)
        assert DIFFERENT in _run(S.rename_profile, old="Alder", new="Hazel")
        assert "Alder" in P.list_profiles()
        out = _run(S.create_profile, name="Hawthorn")            # a NEW name stays allowed
        assert "created" in out
        assert "error" not in _run(S.create_profile, name="Alder")   # linked: the idempotent description is a read
    be("Larch")
    C.link("Larch", "Alder", False)
    with surface("mcp"):
        assert NOT_LINKED in _run(S.create_profile, name="Alder")


# ── B: a switch asks the person once per session ─────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _fresh_approvals():
    SA.reset()
    yield
    SA.reset()


class Ask:
    """The client's own question to the person: counts the questions, answers as told."""
    def __init__(self, *answers):
        self.answers = list(answers)
        self.questions = []

    async def __call__(self, ctx, question):
        self.questions.append(question)
        return self.answers.pop(0) if self.answers else True


def _ctx(app="Claude Desktop", session=None):
    info = types.SimpleNamespace(name=app)
    sess = session or types.SimpleNamespace(client_params=types.SimpleNamespace(clientInfo=info))
    return types.SimpleNamespace(session=sess)


def _auth(S, ctx, target, ask):
    return asyncio.run(SA.authorize(S, ctx, target, ask))


def test_the_open_project_in_the_app_is_followed_without_asking(home):
    S = be("Larch")
    P.set_active_profile("Alder")                  # the person opened Alder in the app
    ask = Ask()
    assert _auth(S, _ctx(), "Alder", ask)[1] is None and ask.questions == []
    with surface("mcp"):
        tok = SA.OK.set("follows the person's open project")
        try:
            assert "error" not in S.use_profile("Alder")
        finally:
            SA.OK.reset(tok)


def test_any_other_switch_asks_in_words_naming_the_app_and_the_project(home):
    S = be("Larch")
    ask = Ask(True)
    how, words = _auth(S, _ctx("Cursor"), "Alder", ask)
    assert words is None and how == "approved by the person"
    assert ask.questions == ["Cursor wants to switch to Alder. Allow?"]


def test_a_client_that_cannot_ask_is_told_what_to_do(home):
    S = be("Larch")
    how, words = _auth(S, _ctx(), "Alder", Ask(None))
    assert how is None and "open Alder in CanonGraph, then ask again" in words
    be("Larch")
    with surface("mcp"):                                       # and use_profile itself refuses without an approval
        out = S.use_profile("Alder")
    assert "open Alder in CanonGraph, then ask again" in out["error"]
    assert P.read_active_profile() == "Larch"


def test_a_no_changes_nothing(home):
    S = be("Larch")
    how, words = _auth(S, _ctx(), "Alder", Ask(False))
    assert how is None and words.startswith("The user said no")


def test_the_chat_cannot_approve(home):
    """Nothing in a tool's arguments counts: only the client's own answer (or the open project) does."""
    S = be("Larch")
    with surface("mcp"):
        out = manage("Larch", "use_profile", {"name": "Alder"})
    assert "open Alder in CanonGraph, then ask again" in out
    assert P.read_active_profile() == "Larch"


def test_an_approval_covers_the_same_session_only(home):
    S = be("Larch")
    ask = Ask(True, True, True)
    one = _ctx("Claude Desktop")
    assert _auth(S, one, "Alder", ask)[1] is None
    assert _auth(S, one, "Sorrel", ask)[0] == "approved earlier in this session"
    assert len(ask.questions) == 1
    assert _auth(S, _ctx("Claude Desktop"), "Sorrel", ask)[0] == "approved by the person"   # another session
    assert len(ask.questions) == 2
    assert _auth(S, _ctx("Cursor"), "Birch", ask)[0] == "approved by the person"  # another app
    assert len(ask.questions) == 3


def test_an_approval_ends_after_twelve_hours(home, monkeypatch):
    S = be("Larch")
    ask = Ask(True, True)
    one = _ctx()
    now = [1_000_000.0]
    monkeypatch.setattr(SA.time, "time", lambda: now[0])
    assert _auth(S, one, "Alder", ask)[1] is None
    now[0] += 12 * 3600 - 1
    assert _auth(S, one, "Sorrel", ask)[0] == "approved earlier in this session"
    now[0] += 2
    assert _auth(S, one, "Birch", ask)[0] == "approved by the person"
    assert len(ask.questions) == 2


def test_an_approval_never_covers_a_walled_project(home):
    S = be("Larch")
    ask = Ask(True, True)
    one = _ctx()
    assert _auth(S, one, "Alder", ask)[1] is None
    C.set_share("Sorrel", "off")
    how, words = _auth(S, one, "Sorrel", ask)
    assert how is None and 'is set to "Not used by other projects"' in words
    assert len(ask.questions) == 1                              # a wall is not asked about
    be("Larch")
    with surface("mcp"):
        tok = SA.OK.set("approved earlier in this session")      # even a set approval does not pass a wall
        try:
            assert "Not used by other projects" in S.use_profile("Sorrel")["error"]
        finally:
            SA.OK.reset(tok)


def test_the_settings_always_ask_and_never_ask(home):
    from canongraph.overview import direct
    S = be("Larch")
    assert SA.mode() == "session" and direct.settings(S)["switch"] == "session"
    direct.save_settings(S, switch="always")
    ask = Ask(True, True)
    one = _ctx()
    _auth(S, one, "Alder", ask)
    _auth(S, one, "Sorrel", ask)
    assert len(ask.questions) == 2                              # nothing is remembered
    direct.save_settings(S, switch="never")
    ask = Ask()
    how, words = _auth(S, _ctx(), "Birch", ask)
    assert words is None and ask.questions == [] and how == "setting: never ask"
    with surface("mcp"):                                        # today's behaviour
        assert "error" not in S.use_profile("Birch")
    with pytest.raises(ValueError):
        direct.save_settings(S, switch="sometimes")


def test_an_unknown_project_is_not_asked_about(home):
    S = be("Larch")
    ask = Ask()
    assert _auth(S, _ctx(), "Nowhere", ask) == (None, None) and ask.questions == []


def test_through_the_real_mcp_door_with_a_client_that_asks(home):
    """manage(use_profile) through the tool manager: the person is asked, then once per session."""
    S = be("Larch")
    S._register_read_tools()
    S._register_write_tools()
    asked = []

    class Ctx:
        session = _ctx("Claude Desktop").session

        async def elicit(self, message, schema):
            asked.append(message)
            return types.SimpleNamespace(action="accept", data=types.SimpleNamespace(allow=True))
    ctx = Ctx()

    async def go(name):
        return await S.mcp._tool_manager.call_tool(
            "manage", {"action": "use_profile", "args": {"name": name}}, context=ctx, convert_result=False)
    out = asyncio.run(go("Alder"))
    assert '"active":"Alder"' in repr(out).replace("\\", "").replace(" ", "") or "Alder" in repr(out)
    assert P.read_active_profile() == "Alder"
    asyncio.run(go("Sorrel"))
    assert asked == ["Claude Desktop wants to switch to Alder. Allow?"]
    assert P.read_active_profile() == "Sorrel"


def test_through_the_real_mcp_door_with_a_client_that_cannot_ask(home):
    S = be("Larch")
    S._register_read_tools()
    S._register_write_tools()

    async def go():
        return await S.mcp._tool_manager.call_tool(
            "manage", {"action": "use_profile", "args": {"name": "Alder"}}, convert_result=False)
    out = repr(asyncio.run(go()))
    assert "open Alder in CanonGraph, then ask again" in out
    assert P.read_active_profile() == "Larch"


def test_the_lean_surface_asks_the_same_way(home, monkeypatch):
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S = be("Larch")
    S._register_read_tools()
    S._register_write_tools()
    asked = []

    class Ctx:
        session = _ctx("Codex").session

        async def elicit(self, message, schema):
            asked.append(message)
            return types.SimpleNamespace(action="decline", data=None)

    async def go(ctx):
        return await S.mcp._tool_manager.call_tool("use_profile", {"name": "Alder"}, context=ctx,
                                                   convert_result=False)
    out = repr(asyncio.run(go(Ctx())))
    assert "The user said no" in out and asked == ["Codex wants to switch to Alder. Allow?"]
    assert P.read_active_profile() == "Larch"
    out = repr(asyncio.run(go(None)))
    assert "ask again" in out
    monkeypatch.setenv("CG_MCP_TOOLS", "slim")
    S._register_read_tools()
    S._register_write_tools()


def test_every_switch_by_an_ai_app_is_in_the_session_log(home):
    from canongraph import session_log as SL
    S = be("Larch")
    assert S._active_name() == "Larch"                        # this process is in Larch (resolved once, as a real one is)
    P.set_active_profile("Alder")                              # the person opened Alder: a free switch
    with surface("mcp"):
        tok = SA.OK.set("follows the person's open project")
        try:
            S.use_profile("Alder")
        finally:
            SA.OK.reset(tok)
    rows = []
    for s in SL.list_sessions(S._resolved().root):
        rows += SL.entries(S._resolved().root, s["id"])["entries"]
    assert any(w[0] == "switch" and "Larch -> Alder" in w[1] for r in rows for w in r["written"]), rows


def test_the_rest_route_keeps_the_switch_setting(home):
    from canongraph.overview import rest
    S = be("Larch")
    out = rest._direct_set(S, {"switch": "never"})
    assert out["switch"] == "never" and SA.mode() == "never"
    with pytest.raises(ValueError):
        rest._direct_set(S, {"switch": "x"})
