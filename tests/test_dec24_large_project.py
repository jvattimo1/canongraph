"""24 Dec 2026 - a 1,500-document project spent hours rebuilding itself, in 10 GB of memory.

Three causes, each pinned here on small invented memories:
  * the automatic name pass ran a full rebuild for every merge it made (after every batch, after
    every saved note) instead of folding it in place;
  * a full replay read the whole event log into memory at once (4 GB of table events);
  * the glossary tried its four "renamed" patterns from every capital letter of every document.
"""
import random
import sqlite3

import pytest

from canongraph import glossary as G
from canongraph.backends.sqlite_log_store import SqliteLogStore
from tests.test_cg38_merge_incremental import _tables
from tests.test_cg80_selfresolve import O, _ents, _names
from tests.test_packs import mem  # noqa: F401 - the fixture


def _pairs(S):
    _ents(S, ["QVL", "Quorvane Valve Logistics", "Brisolt Analytics Ltd",
              "Brisolt Analytics Limited", "Brisolt", "Brisolt Holdings"])
    S.ingest_document("a.md", "QVL shipped. Brisolt Analytics Ltd invoiced Brisolt Holdings. "
                              "Brisolt signed.", source="a.md")
    S.ingest_document("b.md", "Quorvane Valve Logistics (QVL) operates two depots. Brisolt Analytics "
                              "Limited is registered.", source="b.md")
    S.propose(origin="duplicate", change={"kind": "merge", "entity_type": O,
                                          "winner_key": "Brisolt Holdings", "loser_key": "Brisolt"})


def test_the_name_pass_folds_its_merges_in_place_and_equals_a_full_rebuild(mem, monkeypatch):  # noqa: F811
    S = mem
    _pairs(S)
    ran = []
    real = SqliteLogStore.replay
    monkeypatch.setattr(SqliteLogStore, "replay",
                        lambda self, *a, **k: (ran.append(1), real(self, *a, **k))[1])
    rep = S._names_pass()
    assert rep["merged"] == 2 and rep["set_aside"] == 1, rep      # merges AND a question set aside
    assert ran == [], "the name pass rebuilt the whole project"
    assert "QVL" not in _names(S)
    s = S._store()
    assert s.projected_watermark() == s.head_event_id()
    in_place = _tables(s)
    with s.write_lock():
        S._projector().rebuild_from_log(floor=S._demote_floor())
    assert ran == [1]
    rebuilt = _tables(s)
    assert in_place.keys() == rebuilt.keys()
    for t in rebuilt:
        assert in_place[t] == rebuilt[t], t


@pytest.mark.parametrize("rows,size", [(1, 1 << 30), (3, 1 << 30), (2000, 1)])
def test_a_replay_in_small_pages_gives_the_same_state(mem, monkeypatch, rows, size):  # noqa: F811
    S = mem
    _pairs(S)
    S._names_pass()
    s = S._store()
    s.replay(floor=S._demote_floor())
    whole = _tables(s)
    monkeypatch.setattr(SqliteLogStore, "REPLAY_PAGE_ROWS", rows)
    monkeypatch.setattr(SqliteLogStore, "REPLAY_PAGE_BYTES", size)
    assert s.replay(floor=S._demote_floor()) == s.head_event_id()
    assert _tables(s) == whole


def test_a_replay_holds_a_bounded_part_of_the_log(mem, monkeypatch):  # noqa: F811
    S = mem
    S.ingest_document("a.md", "Brisolt signed.", source="a.md")
    s = S._store()
    big = "x" * 100_000
    s.append_events([{"kind": "entity", "entity_type": O, "entity_key": f"Velquist {i}",
                      "payload": {"properties": {"name": f"Velquist {i}", "description": big}}}
                     for i in range(40)])
    monkeypatch.setattr(SqliteLogStore, "REPLAY_PAGE_BYTES", 300_000)
    held, most = [], 0
    for ev in s._log_in_pages():
        held.append(ev["event_id"])
    assert held == [r["event_id"] for r in s.query("SELECT event_id FROM event_log ORDER BY event_id")]
    it = s._log_in_pages()
    for _ in it:
        page = it.gi_frame.f_locals["page"]
        most = max(most, sum(len(e["payload"] or "") for e in page))
    assert most <= 300_000 + 2 * len(big)


def test_a_page_leaves_no_select_open_so_a_table_can_be_dropped():
    st = SqliteLogStore(":memory:")
    st.init_schema()
    st.append_events([{"kind": "entity", "entity_type": O, "entity_key": f"N{i}",
                       "payload": {"properties": {"name": f"N{i}"}}} for i in range(5)])
    st._conn.execute("CREATE TABLE xt_probe (a)")
    it = st._log_in_pages()
    next(it)
    try:
        st._conn.execute("DROP TABLE xt_probe")          # "database table is locked" if one is open
    except sqlite3.OperationalError as exc:  # pragma: no cover
        pytest.fail(str(exc))


def _whole(text):
    return [[m.span() for m in rx.finditer(text)] for rx in G._RENAMED]


def _quick(text):
    return [[m.span() for m in G._near(rx, w, text)] for rx, w in zip(G._RENAMED, G._RENAMED_WORDS)]


def test_the_rename_search_finds_exactly_what_the_patterns_find():
    r = random.Random(7)
    words = ["Acme", "Ltd", "of", "the", "Bolt Co.", "3", ",", "(", ")", ".", "\n", "\n\n", " \n ", "\t",
             "aka", "formerly", "known as", "known\nas", "also called", "now", "was", "has\nbeen",
             "renamed", "rebranded", "as", "to", "changed its name to", "changed\nits\nname\nto",
             "“", "fooBar", "dba"]
    found = 0
    for _ in range(4000):
        text = "".join(r.choice(words) + r.choice([" ", " ", "\n", ""]) for _ in range(r.randint(3, 40)))
        want = _whole(text)
        found += sum(map(len, want))
        assert _quick(text) == want, repr(text)
    assert found > 200


def test_the_rename_search_tries_only_the_lines_near_its_words():
    """The cost, counted instead of timed: the patterns see a few lines of a long document."""
    text = "Brisolt Item 12 Depot North East\n" * 20_000 + "Ondrava Ltd, formerly Peltrix Ltd.\n" + \
        "Brisolt Item 12 Depot North East\n" * 20_000
    seen = []

    class Counting:
        def finditer(self, t, a, b):
            seen.append(b - a)
            return G._RENAMED[0].finditer(t, a, b)
    got = [m.group("a") for m in G._near(Counting(), G._RENAMED_WORDS[0], text)]
    assert got == ["Ondrava Ltd"]
    assert sum(seen) < 1000
