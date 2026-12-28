"""s5: writes an AI app could make without the person now ask like a removal does."""
import asyncio

import pytest

from tests import slim_fixture


@pytest.fixture()
def S(tmp_path, monkeypatch):
    S = slim_fixture.build(tmp_path, monkeypatch)
    monkeypatch.delenv("CG_AGENT_REMOVALS", raising=False)
    yield S
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()


class _Ctx:
    def __init__(self, allow=True):
        self.allow, self.asked = allow, []

    async def elicit(self, message, schema):
        self.asked.append(message)
        return type("R", (), {"action": "accept", "data": schema(allow=self.allow)})()


ASKS = [
    ("distrust", {"actor": "invented-bot"}),
    ("alias", {"entity_type": "organization", "canonical_key": "Invented Co", "alias_key": "Other Co"}),
    ("prune", {}),
    ("prune", {"mode": "apply"}),
    ("schema", {"op": "add_type", "params": {"type": "Gadget"}, "confirm": True}),
    ("extend", {"topology": "{}"}),
    ("create_profile", {"name": "invented-new"}),
    ("setup_apply", {"action": "note", "args": {"text": "x"}}),
    ("review_decide", {"decisions": [{"id": "e:1", "decision": "accept", "reason": "r"}]}),
    ("ingest_file", {"path": "/invented-folder/other/report.txt"}),
    ("promote_property", {"entity_type": "person", "property": "role", "to": "role", "rel": "has"}),
    ("unify_property", {"entity_type": "person", "canonical": "role", "aliases": ["title"]}),
    ("review_decide", {"decisions": [{"id": "node:1", "decision": "connect", "reason": "r"}]}),
    ("review_decide", {"decisions": [{"id": "cf:1", "decision": "resolve", "resolution": "pick",
                                      "pick": 0, "reason": "r"}]}),
]
PASSES = [
    ("prune", {"mode": "preview"}),
    ("prune", {"mode": "status"}),
    ("schema", {"op": "view"}),
    ("schema", {"op": "history"}),
    ("schema", {"op": "add_type", "params": {"type": "Gadget"}}),      # a dry run
    ("extend", {"topology": "{}", "dry_run": True}),
    ("review_decide", {"decisions": [{"id": "e:1", "decision": "reject", "reason": "r"}]}),
    ("promote_property", {"entity_type": "person", "property": "role", "to": "role", "rel": "has",
                          "dry_run": True}),
    ("unify_property", {"entity_type": "person", "canonical": "role", "aliases": ["title"],
                        "dry_run": True}),
]


@pytest.mark.parametrize("act,args", ASKS)
def test_these_need_the_person(S, act, args):
    from canongraph import slim
    assert slim.needs_person(act, args) is True
    out = slim.manage(act, args)
    assert "needs the user's own yes" in out and "Nothing was changed" in out


@pytest.mark.parametrize("act,args", PASSES)
def test_these_still_go_through(S, act, args):
    from canongraph import slim
    assert slim.needs_person(act, args) is False


def test_the_person_is_asked_and_a_no_stops_it(S):
    from canongraph import slim
    ctx = _Ctx(allow=False)
    out = asyncio.run(slim.manage_tool("create_profile", {"name": "invented-new"}, None, ctx))
    assert len(ctx.asked) == 1 and "invented-new" in ctx.asked[0]
    assert "The user said no" in out


def test_the_owners_standing_permission_applies_as_for_removals(S, monkeypatch):
    from canongraph import slim
    monkeypatch.setenv("CG_AGENT_REMOVALS", "allow")
    ctx = _Ctx()
    asyncio.run(slim.manage_tool("distrust", {"actor": "invented-bot"}, None, ctx))
    assert ctx.asked == []


def test_ingest_inside_a_folder_the_project_takes_files_from_goes_through(S, tmp_path):
    from canongraph import slim, sources
    folder = tmp_path / "invented-watched"
    (folder / "sub").mkdir(parents=True)
    known = folder / "a.txt"
    known.write_text("one")
    new = folder / "sub" / "b.txt"
    new.write_text("two")
    elsewhere = tmp_path / "invented-elsewhere" / "c.txt"
    elsewhere.parent.mkdir()
    elsewhere.write_text("three")
    assert slim.needs_person("ingest_file", {"path": str(new)}) is True      # nothing recorded yet
    doc = next(iter(S._store().current_documents()))["doc_id"]
    sources.record(S, doc, str(known), "present", root=str(folder))
    assert slim.needs_person("ingest_file", {"path": str(new)}) is False
    assert slim.needs_person("ingest_file", {"path": str(folder / "a.txt")}) is False
    assert slim.needs_person("ingest_file", {"path": str(elsewhere)}) is True
    assert slim.needs_person("ingest_file", {"path": str(folder / ".." / "invented-elsewhere"
                                                        / "c.txt")}) is True


def test_ingest_inside_the_projects_own_data_folder_goes_through(S):
    import os
    from canongraph import slim
    own = S._resolved().data_dir
    got = slim._ingest_needs_person({"path": os.path.join(own, "staging", "x.txt")})
    assert got is False, (own, slim._S()._resolved().data_dir)


def test_the_question_shows_where_the_file_is(S):
    import os
    from canongraph import slim
    q = slim.removal_question("ingest_file", {"path": os.path.expanduser("~/Documents/invented-co/report.pdf")})
    assert "~/Documents/invented-co/report.pdf" in q


def test_a_curation_run_is_never_asked(S):
    from canongraph import slim
    from canongraph.curator import tokens
    accept = {"decisions": [{"id": "e:1", "decision": "accept", "reason": "r"}]}
    assert slim.needs_person("review_decide", accept) is True
    tok = tokens.CURRENT.set(tokens.Grant("curator", "writer", "curator", None, None, 9e12, "r1"))
    try:
        assert slim.needs_person("review_decide", accept) is False
        assert slim.needs_person("distrust", {"actor": "x"}) is True      # only review_decide is exempt
    finally:
        tokens.CURRENT.reset(tok)
    assert slim.needs_person("review_decide", accept) is True


def test_the_alias_question_names_both_names(S):
    from canongraph import slim
    q = slim.removal_question("alias", {"entity_type": "organization", "canonical_key": "Invented Co",
                                        "alias_key": "Other Co"})
    assert '"Other Co"' in q and '"Invented Co"' in q and "Allow it?" in q
