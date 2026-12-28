"""The glossary reaches the tools: search says which names are one thing, lookup follows them."""
import pytest

pytest.importorskip("quickjs")

from tests import slim_fixture  # noqa: E402


@pytest.fixture()
def S(tmp_path, monkeypatch):
    S = slim_fixture.build(tmp_path, monkeypatch)
    note = tmp_path / "site_key.txt"
    note.write_text("Site codes: ASG = Ashgate, DUN = Dunholm (Site 2). Dunholm ran at 91% in July.\n")
    S.ingest_file(str(note))
    yield S
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()


def test_search_says_two_names_are_one_thing(S):
    from canongraph import slim
    assert "Same thing: " in slim.search("How did DUN run in July?")


def test_search_stays_quiet_when_no_name_has_another(S):
    from canongraph import slim
    assert "Same thing: " not in slim.search("How did the plant run in July?")


def test_the_glossary_can_be_turned_off(S, monkeypatch):
    from canongraph import slim
    monkeypatch.setenv("CG_GLOSSARY", "off")
    assert "Same thing: " not in slim.search("How did DUN run in July?")


def test_a_decorating_read_takes_the_saved_view_while_the_worker_writes(S, monkeypatch):
    from canongraph import derived, glossary
    s = S._store()
    first = glossary.get(s)
    monkeypatch.setattr(glossary, "_sig", lambda _s: (10 ** 9, 10 ** 9))
    monkeypatch.setattr(derived, "stale_reads_ok", lambda: True)
    monkeypatch.setattr(glossary, "build_from", lambda *a: pytest.fail("rebuilt on a read"))
    assert glossary.get(s, stale_ok=True) is first
