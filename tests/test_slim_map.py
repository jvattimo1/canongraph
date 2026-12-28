"""cg60 `map`: one line per tie, every tie with a document locator, never a figure as a fact."""
import re

import pytest

pytest.importorskip("quickjs")

from tests import slim_fixture  # noqa: E402


@pytest.fixture()
def S(tmp_path, monkeypatch):
    S = slim_fixture.build(tmp_path, monkeypatch)
    yield S
    S._reset_backend()


def tie_lines(out):
    return [ln for ln in out.splitlines() if "—" in ln and "→" in ln]


def test_each_tie_is_one_line_with_a_document_locator(S):
    from canongraph import slim
    out = slim.map_("Project Aspen")
    ties = tie_lines(out)
    assert len(ties) == 2
    docs = {"fees.xlsx", "deck.pptx", "register.pdf", "call.vtt", "note-a.md", "note-b.md"}
    for ln in ties:
        assert re.match(r"^Project Aspen —owned by→ .+ \[organization\] — .+$", ln), ln
        tail = ln.split(" — ", 1)[1]
        assert any(d in tail for d in docs), ln


def test_map_between_two_things_and_via_a_path(S):
    from canongraph import slim
    direct = slim.map_("Project Aspen", "Orvana Shared Services")
    assert "1 direct tie" in direct and "note-a.md" in direct
    via = slim.map_("Orvana Shared Services", "Dovecrest Systems")      # Aspen owns both: 2 hops
    assert "2 hop" in via and via.count("owned by") == 2
    none = slim.map_("Keltrin Partners", "Dovecrest Systems")
    assert "no tie" in none


def test_map_states_no_figures(S):
    """A figure on an entity, in an observation or in a document is never printed by map."""
    from canongraph import slim

    def ent(t, n, **p):
        return {"kind": "entity", "entity_type": t, "entity_key": n, "payload": {"properties": {"name": n, **p}}}
    S.ingest([ent("project", "Project Aspen", description="Revenue 4,242,424 and margin 31.7%")])
    out = slim.map_("Project Aspen") + slim.map_("Project Aspen", "Dovecrest Systems") \
        + slim.map_("Dovecrest Systems")
    assert "4,242,424" not in out and "31.7" not in out and "9,876,543" not in out
    assert "not what is true" in out


def test_ties_without_a_source_document_are_left_out_not_invented(S):
    from canongraph import slim

    def ent(t, n):
        return {"kind": "entity", "entity_type": t, "entity_key": n, "payload": {"properties": {"name": n}}}
    S.ingest([ent("organization", "Zephyr Holdings"), ent("project", "Project Lumen"),
              {"kind": "relationship", "payload": {"rel_key": "owned_by", "from_type": "project",
                                                   "from_key": "Project Lumen", "to_type": "organization",
                                                   "to_key": "Zephyr Holdings"}}])
    out = slim.map_("Project Lumen")
    assert "0 tie(s)" in out and "1 tie(s) with no source document left out" in out
    assert "Zephyr" not in "".join(tie_lines(out))


def test_unknown_names_get_a_hint_not_a_guess(S):
    from canongraph import slim
    out = slim.map_("Keltrin")
    assert "Keltrin Partners [organization]" in out                 # a unique partial name resolves
    assert slim.map_("Nonexistent Corp").startswith('no entity "Nonexistent Corp"')
    assert "Did you mean" in slim.map_("Dovecrest") or "Dovecrest Systems" in slim.map_("Dovecrest")


def test_map_output_is_capped(S, monkeypatch):
    from canongraph import slim

    def ent(t, n):
        return {"kind": "entity", "entity_type": t, "entity_key": n, "payload": {"properties": {"name": n}}}
    evs = [ent("organization", f"Supplier {i:03d} Holdings") for i in range(60)]
    evs += [{"kind": "relationship", "payload": {"rel_key": "owned_by", "from_type": "project",
                                                 "from_key": "Project Aspen", "to_type": "organization",
                                                 "to_key": f"Supplier {i:03d} Holdings"}} for i in range(60)]
    S.ingest(evs)
    S.ingest_document("suppliers.md", "\n".join(f"Project Aspen buys from Supplier {i:03d} Holdings."
                                                for i in range(60)), source="suppliers.md")
    monkeypatch.setenv("CG_SLIM_MAP_CHARS", "1500")
    out = slim.map_("Project Aspen")
    assert len(out) <= 1500 and re.search(r"\+\d+ more ties", out)
    assert 5 <= len(tie_lines(out)) < 60
    assert len(slim.map_("Project Aspen", limit=5).splitlines()) <= 10
