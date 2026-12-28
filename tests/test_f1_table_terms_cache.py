"""Search re-stemmed every table's labels on every question (field test follow-up, 21 Dec).

On a project with 7,400 tables that was most of a search's time. A table's terms are now kept
until what they are made of changes.
"""
import copy

from canongraph.tabular import service as tab


def _table(**kw):
    t = {"sql_name": "t_rowan_1", "document_version_id": "v1", "source": "Rowan depots.xlsx",
         "title": "Rowan depots", "sheet": "Depots", "caption": "Depots opened by year",
         "columns": [{"name": "c_region", "label": "Region", "type": "TEXT"},
                     {"name": "c_fy31", "label": "FY31", "type": "REAL"}]}
    t.update(kw)
    return t


def test_cached_terms_equal_fresh_terms():
    tab._TERMS_CACHE.clear()
    for t in (_table(), _table(sheet="Sites"), _table(caption=None), _table(columns=[])):
        assert tab._table_terms(t) == tab._table_terms_fresh(t)
        assert tab._table_terms(copy.deepcopy(t)) == tab._table_terms_fresh(t)


def test_second_look_does_not_stem_again(monkeypatch):
    tab._TERMS_CACHE.clear()
    calls = []
    real = tab._terms
    monkeypatch.setattr(tab, "_terms", lambda text: calls.append(1) or real(text))
    first = tab._table_terms(_table())
    n = len(calls)
    assert n > 0
    assert tab._table_terms(copy.deepcopy(_table())) == first      # an equal table read again from the catalog
    assert len(calls) == n


def test_any_change_to_what_terms_are_made_of_is_seen():
    tab._TERMS_CACHE.clear()
    base = tab._table_terms(_table())
    assert "fy31" in base and base["fy31"] == 3.0
    relabelled = _table(columns=[{"name": "c_region", "label": "Region", "type": "TEXT"},
                                 {"name": "c_fy31", "label": "FY32", "type": "REAL"}])
    got = tab._table_terms(relabelled)
    assert "fy32" in got and "fy31" not in got
    for change in ({"sheet": "Alder"}, {"caption": "Larch"}, {"title": "Sorrel"}, {"source": "Birch.xlsx"}):
        word = list(change.values())[0].split(".")[0].casefold()
        assert word in tab._table_terms(_table(**change))
    # a column with no label is described by its name
    assert "plain" in tab._table_terms(_table(columns=[{"name": "c_plain", "type": "TEXT"}]))


def test_the_cache_is_bounded(monkeypatch):
    tab._TERMS_CACHE.clear()
    monkeypatch.setattr(tab, "_TERMS_CACHE_MAX", 5)
    for i in range(12):
        tab._table_terms(_table(sql_name=f"t_{i}"))
    assert len(tab._TERMS_CACHE) <= 6


def test_value_terms_cache_drops_the_oldest_not_everything(monkeypatch):
    """The cache emptied itself at 2,000 tables; a project with 7,400 emptied it several times a search."""
    tab._VALUE_CACHE.clear()
    monkeypatch.setattr(tab, "_VALUE_CACHE_MAX", 4)
    for i in range(6):
        tab._value_cache_put(("s", f"t{i}", "v"), frozenset({str(i)}))
    assert len(tab._VALUE_CACHE) == 4
    assert ("s", "t0", "v") not in tab._VALUE_CACHE and ("s", "t5", "v") in tab._VALUE_CACHE
    assert tab._value_cache_get(("s", "t2", "v")) == frozenset({"2"})        # read: now the newest
    tab._value_cache_put(("s", "t6", "v"), frozenset({"6"}))
    assert ("s", "t2", "v") in tab._VALUE_CACHE and ("s", "t3", "v") not in tab._VALUE_CACHE
