"""cg351 - finish the wall, and three link inconsistencies. Real stores, each with an invented passage of its
own (Larch, Alder, Sorrel, Birch). An AI app (the MCP surface) in project B that names another project A
is refused when EITHER is walled ("Not used by other projects"); the desktop page and the engine's own
work are not an AI app's calls and keep working. Then: rename keeps one-way links (F6), removing "both"
removes any link (F7), cross-project search honours the curation-run pin (F8)."""
from __future__ import annotations

import asyncio
import inspect
import json
import os
from pathlib import Path

import pytest

from canongraph import cards as C
from canongraph import profile as P
from canongraph.authz import surface
from tests.test_cg350_review import (MARK, NAMES, Q, TEXT, be, home, named_search)  # noqa: F401

PROJECT_PARAMS = ("profile", "project", "projects", "memory")
# admin verbs that take a project NAME (not a `profile=`): gated by hand, listed here so that a new one
# is a visible decision
NAME_VERBS = {"use_profile": "name", "create_profile": "name", "delete_profile": "name",
              "rename_profile": "old"}

# Every tool or manage action that takes a project, and how it is gated. ALL go through
# server._is_cross_profile (-> _refuse_wall_from_ai_app) unless the note says otherwise.
COVERED = {
    "alias": "bind", "contradictions": "store", "describe_entity": "store", "distrust": "bind",
    "extend": "bind", "gaps": "store", "get_document": "store", "get_topology": "store",
    "ingest": "bind", "ingest_document": "bind", "ingest_file": "bind", "list_documents": "store",
    "memory_status": "bind", "merge": "bind", "neighbors": "store", "promote_property": "bind",
    "propose": "bind", "provenance_query": "bind", "prune": "bind", "prune_undo": "bind",
    "purge": "bind", "query": "bind", "redact": "bind", "resolve": "store", "retract": "bind",
    "review_batch": "bind", "review_decide": "bind", "schema": "bind", "search": "search",
    "unify_property": "bind",
    "call_brief": "bind (project)", "call_import": "importer (project)",
}


def _tools():
    import canongraph.server as S
    from canongraph import slim
    from canongraph.codemode import registry as R
    out = {}
    for fn, _ann in S._WRITE_TOOLS:
        out[fn.__name__] = fn
    for name, t in R.REGISTRY.items():
        out.setdefault(name, t.fn)
    for name, (fn, _k, _r) in slim._manage_table().items():
        out.setdefault(name, getattr(fn, "__wrapped__", fn))
    return out


def _params(fn):
    return [p for p in inspect.signature(inspect.unwrap(fn)).parameters if p in PROJECT_PARAMS]


def test_every_tool_or_action_that_takes_a_project_is_covered(home):
    """A new tool or manage action with a `profile`/`project` argument fails here until it is gated and listed."""
    import canongraph.server as S
    from canongraph import slim
    found = {n for n, f in _tools().items() if _params(f)}
    assert found == set(COVERED), (found ^ set(COVERED))
    # the slim tools take no project at all
    for n in ("search", "read", "what_changed", "map_", "remember"):
        assert not _params(getattr(slim, n)), n
    # the admin verbs that name a project each carry the gate (read from their source)
    for verb in NAME_VERBS:
        assert "_refuse_wall_from_ai_app" in inspect.getsource(getattr(S, verb)), verb
    assert "_refuse_wall_from_ai_app" in inspect.getsource(S._is_cross_profile)
    assert "_refuse_wall_from_ai_app" in inspect.getsource(__import__("canongraph.calls.importer",
                                                                      fromlist=["x"]).import_call)


# ── a generic call of every tool, naming the other project ─────────────────────────────────────

_BY_NAME = {"doc_id": "Alder.md", "id_or_name": "Quillfeather", "name": "Quillfeather",
            "entity_type": "organization", "spec": {"source": "documents"}, "query": "Quillfeather",
            "events": [], "text": "x", "title": "x", "content": "x", "path": "Alder.md", "people": "Mara Lind",
            "topology": "{}", "proposal_id": "p1", "decision": "accept", "origin": "Alder.md",
            "loser_key": "a", "winner_key": "b", "key": "a", "entity_key": "a", "rel_key": "a",
            "target": "entity", "item": "proposals", "a": "a", "b": "b", "ids": ["p1"]}


def _kwargs(fn, project):
    kw = {}
    # optional arguments that make the call valid on its own, so only the wall can refuse it
    for pname, val in (("source_doc_id", "Alder.md"), ("origin", "Alder.md"), ("change", {"kind": "x"})):
        if pname in inspect.signature(inspect.unwrap(fn)).parameters:
            kw[pname] = val
    for pname, prm in inspect.signature(inspect.unwrap(fn)).parameters.items():
        if pname == "people":
            kw[pname] = "Mara Lind"
        elif pname in PROJECT_PARAMS:
            kw[pname] = project
        elif prm.default is inspect.Parameter.empty and prm.kind in (prm.POSITIONAL_OR_KEYWORD, prm.KEYWORD_ONLY):
            kw[pname] = _BY_NAME.get(pname, "x")
    return kw


def _run(fn, **kw):
    """Call `fn` as an AI app does; the reply, or the words of the refusal it raised."""
    try:
        return repr(fn(**kw))
    except Exception as e:  # noqa: BLE001
        return f"{type(e).__name__}: {e}"


def _scan_for(root: Path, needle: bytes):
    hits = []
    for dp, _dn, fs in os.walk(root):
        for f in fs:
            p = Path(dp) / f
            try:
                if needle in p.read_bytes():
                    hits.append(str(p))
            except OSError:
                pass
    return hits


def _docs(project):
    return repr(be(project).list_documents())


def _words(a, b):
    return ('is set to "Not used by other projects"', f"Open {a} to work in it")


@pytest.mark.parametrize("walled", ["Alder", "Larch"])
@pytest.mark.parametrize("tool", sorted(set(COVERED) - {"call_import"}))   # call_import: test_call_filing_*
def test_an_ai_app_naming_another_project_is_refused_when_either_is_walled(home, tool, walled):
    """B = Larch is open; A = Alder is named. Walled A, then walled B."""
    C.set_share(walled, "off")
    fn = _tools()[tool]
    kw = _kwargs(fn, "Alder")
    before = _docs("Alder")
    S = be("Larch")
    with surface("mcp"):
        out = _run(getattr(S, fn.__name__, fn), **kw) if tool != "call_import" else _run(fn, **kw)
    assert all(w in out for w in _words("Alder", "Larch")), (tool, out[:300])
    assert MARK["Alder"] not in out and "twelve steps" not in out
    assert _docs("Alder") == before                                   # nothing of A was changed
    be("Larch")
    assert _scan_for(Path(P.canongraph_home()) / "Larch", b"Quillfeather") == []   # nothing of A written to B


@pytest.mark.parametrize("tool", ["query", "review_batch", "get_topology", "ingest_document", "memory_status"])
def test_the_same_calls_from_the_desktop_and_the_engine_still_work_on_a_walled_project(home, tool):
    C.set_share("Alder", "off")
    fn = _tools()[tool]
    for surf in ("rest", None):
        be("Larch")
        kw = _kwargs(fn, "Alder")
        if tool == "ingest_document":
            kw.update(doc_id=f"Alder-{surf}.md", text="A line that belongs to Alder only.", title="n", source="n.md")
            kw = {k: v for k, v in kw.items() if k in inspect.signature(inspect.unwrap(fn)).parameters}
        if tool == "query":
            kw = {"spec": {"source": "documents"}, "profile": "Alder"}
        with surface(surf):
            out = _run(getattr(be("Larch"), tool), **kw)
        assert "Not used by other projects" not in out, (tool, surf, out[:300])


def test_the_engine_binds_a_walled_project_by_name_for_its_own_work(home):
    C.set_share("Alder", "off")
    S = be("Larch")
    for surf in ("rest", None):
        with surface(surf), S._bind_profile("Alder"):
            assert S._active_name() == "Alder"
    with surface("mcp"):
        with pytest.raises(Exception, match="Not used by other projects"):
            with S._bind_profile("Alder"):
                pass


def test_a_walled_project_is_still_its_own_open_project_for_an_ai_app(home):
    C.set_share("Alder", "off")
    S = be("Alder")
    with surface("mcp"):
        assert "Not used by other projects" not in _run(S.query, spec={"source": "documents"}, profile="Alder")
        assert "Not used by other projects" not in _run(S.get_topology)


def test_the_real_mcp_door_marks_a_call_as_an_ai_apps(home):
    """Through the MCP tool manager (stdio or HTTP, no REST route): manage -> a walled named read is refused."""
    C.set_share("Alder", "off")
    S = be("Larch")
    S._register_read_tools()                      # other tests change the surface mode: set it from the env
    S._register_write_tools()

    async def go():
        return await S.mcp._tool_manager.call_tool(
            "manage", {"action": "review_batch", "args": {"profile": "Alder"}}, convert_result=False)
    out = repr(asyncio.run(go()))
    assert 'is set to \\"Not used by other projects\\"' in out or 'is set to "Not used by other projects"' in out
    assert MARK["Alder"] not in out


def test_unwalled_behaviour_follows_the_link_rule(home):
    """cg354: neither project walled: an AI app naming the other reads it only when the two are linked."""
    S = be("Larch")
    with surface("mcp"):
        assert "is not linked to Larch" in _run(S.query, spec={"source": "documents"}, profile="Alder")
    assert MARK["Alder"] not in named_search("Larch", Q["Alder"], "Alder")
    C.link("Larch", "Alder")
    S = be("Larch")
    with surface("mcp"):
        assert "Alder.md" in _run(S.query, spec={"source": "documents"}, profile="Alder")
    assert MARK["Alder"] in named_search("Larch", Q["Alder"], "Alder")


# ── call filing ───────────────────────────────────────────────────────────────────────────────

from tests.test_cg154_calls_to_sort import S  # noqa: E402,F401
from tests.test_cg208_calls_import import SEGS, SRC  # noqa: E402


def _call(**kw):
    args = {"title": "Larch pricing sync", "started": "2026-11-03T14:30:00Z", "segments": SEGS,
            "source": dict(SRC)}
    args.update(kw)
    return args


def test_call_filing_into_a_walled_project(S):
    from canongraph.calls import importer as IM
    C.set_share("tidewater", "off")
    with surface("mcp"):                                       # an AI app files into walled tidewater: refused
        out = IM.import_call(S, _call(project="tidewater"))
    assert out.get("code") == "walled" and 'Not used by other projects' in out["error"]
    with surface(None):                                        # the engine's own filing: works
        out = IM.import_call(S, _call(project="tidewater", title="Larch pricing sync two",
                                      started="2026-11-04T14:30:00Z"))
    assert out.get("filed") is True and out.get("project") == "tidewater"
    C.set_share("tidewater", "open")
    C.set_share("copperline", "off")                           # walled caller (open project)
    with surface("mcp"):
        out = IM.import_call(S, _call(project="tidewater", title="Larch sync three", started="2026-11-05T14:30:00Z"))
    assert out.get("code") == "walled"
    with surface("rest"):
        out = IM.import_call(S, _call(project="tidewater", title="Larch sync four", started="2026-11-06T14:30:00Z"))
    assert out.get("filed") is True


# ── the admin verbs that name a project ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("walled", ["Alder", "Larch"])
def test_admin_verbs_naming_another_project_are_refused_from_an_ai_app(home, walled):
    C.set_share(walled, "off")
    S = be("Larch")
    with surface("mcp"):
        for verb, kw in (("use_profile", {"name": "Alder"}), ("create_profile", {"name": "Alder"}),
                         ("delete_profile", {"name": "Alder", "confirm": True}),
                         ("rename_profile", {"old": "Alder", "new": "Hazel"})):
            out = _run(getattr(S, verb), **kw)
            assert 'Not used by other projects' in out, (verb, out)
    assert "Alder" in P.list_profiles() and P.read_active_profile() == "Larch"
    with surface("rest"):                                      # the desktop switches freely
        assert "error" not in S.use_profile("Alder")


# ── item 2 (F6): a rename keeps one-way links as it keeps two-way ones ──────────────────────────────

def test_renaming_keeps_a_two_way_link_on_both_cards(home):
    C.link("Alder", "Larch")
    be("Birch")
    P.rename_profile("Alder", "Hazel")
    assert C.load("Larch")["linked"] == ["Hazel"] and C.load("Hazel")["linked"] == ["Larch"]


def test_renaming_keeps_a_one_way_link_in_force_in_both_directions(home):
    C.link_one_way("Alder", "Larch")               # Alder reads Larch
    C.link_one_way("Sorrel", "Alder")              # Sorrel reads Alder
    be("Birch")
    P.rename_profile("Alder", "Hazel")
    A, L, So = C.load("Hazel"), C.load("Larch"), C.load("Sorrel")
    assert C.reads_in_force("Hazel", A, "Larch", L) and not C.reads_in_force("Larch", L, "Hazel", A)
    assert C.reads_in_force("Sorrel", So, "Hazel", A) and not C.reads_in_force("Hazel", A, "Sorrel", So)
    assert "Alder" not in json.dumps([{k: c.get(k) for k in ("linked", "reads", "read_by")} for c in (L, So, A)])


def test_a_rename_clears_a_stale_new_name_on_other_cards_first(home):
    """Sorrel's card still names an earlier project called Hazel (two-way and one-way); Alder is renamed to Hazel."""
    s = dict(C.load("Sorrel"))
    s.update(linked=["Hazel"], reads=["Hazel"], read_by=["Hazel"])
    C.save("Sorrel", s)
    b = dict(C.load("Birch"))
    b.update(linked=["Hazel"])
    C.save("Birch", b)
    C.link_one_way("Alder", "Larch")
    be("Birch")
    P.rename_profile("Alder", "Hazel")
    So, Bi = C.load("Sorrel"), C.load("Birch")
    assert "Hazel" not in json.dumps(So) and "Hazel" not in json.dumps(Bi)      # inherits nothing from the old Hazel
    assert C.reads_in_force("Hazel", C.load("Hazel"), "Larch", C.load("Larch"))   # what Alder had it keeps


def test_a_rename_puts_the_cards_back_when_a_write_fails_and_grants_nothing_new(home, monkeypatch):
    C.link_one_way("Alder", "Larch")
    C.link("Alder", "Sorrel")
    be("Birch")
    real, calls = C._save, {"n": 0}

    def flaky(p, card):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("disk")
        return real(p, card)
    monkeypatch.setattr(C, "_save", flaky)
    with pytest.raises(OSError):
        C.rename_project("Alder", "Hazel")
    monkeypatch.setattr(C, "_save", real)
    C._CACHE.clear()
    assert "Hazel" not in json.dumps([C.load("Larch"), C.load("Sorrel")])       # first write put back


def test_the_profile_rename_falls_back_to_dropping_the_old_name_when_the_card_update_fails(home, monkeypatch):
    C.link_one_way("Alder", "Larch")
    be("Birch")

    def boom(old, new):
        raise OSError("disk")
    monkeypatch.setattr(C, "rename_project", boom)
    P.rename_profile("Alder", "Hazel")
    assert "Alder" not in json.dumps(C.load("Larch")) and not C.load("Larch").get("read_by")


# ── item 3 (F7): removing "both" removes any link ──────────────────────────────────────────────────

@pytest.mark.parametrize("reader,source", [("Alder", "Larch"), ("Larch", "Alder")])
def test_removing_both_removes_a_one_way_link_either_way_round(home, reader, source):
    C.link_one_way(reader, source)
    C.link("Alder", "Larch", False)
    for n in ("Alder", "Larch"):
        card = C.load(n)
        assert not card.get("reads") and not card.get("read_by") and not card.get("linked")
    assert not C.reads_in_force(reader, C.load(reader), source, C.load(source))


def test_adding_both_is_unchanged_and_removing_a_two_way_link_still_works(home):
    C.link("Alder", "Larch")
    assert C.load("Alder")["linked"] == ["Larch"] and "reads" not in C.load("Alder")
    C.link("Alder", "Larch", False)
    assert C.load("Alder")["linked"] == [] and C.load("Larch")["linked"] == []


def test_removing_both_leaves_a_link_to_a_third_project_alone(home):
    C.link_one_way("Alder", "Larch")
    C.link_one_way("Alder", "Sorrel")
    C.link("Alder", "Larch", False)
    assert C.load("Alder")["reads"] == ["Sorrel"] and C.load("Sorrel")["read_by"] == ["Alder"]


# ── item 4 (F8): a curation run's pin covers cross-project search ──────────────────────────────────

@pytest.mark.parametrize("target", ["Alder", ["Alder"], "all"])
def test_a_curation_run_cannot_search_another_project(home, target):
    from canongraph.curator import tokens as ct
    S = be("Larch")
    tok = ct.CURRENT.set(object())
    try:
        with pytest.raises(PermissionError, match="curation run"):
            S._search_targets(target)
    finally:
        ct.CURRENT.reset(tok)
    assert S._search_targets("Larch") is None                      # its own project: the hybrid path


def test_without_a_curation_run_the_named_search_is_unchanged(home):
    C.link("Larch", "Alder")                                  # cg354: a named read needs a link
    assert MARK["Alder"] in named_search("Larch", Q["Alder"], "Alder")
