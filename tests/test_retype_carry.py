"""Graph 2.0 A3b — a retype demotion carries the twin's provenance to the surviving product.

Every name here is invented."""
import json

import pytest

from canongraph import products as PR
from tests.test_packs import mem  # noqa: F401 - the fixture (kept for its monkeypatch plumbing)


@pytest.fixture
def twin_memory(monkeypatch, tmp_path):
    """a.md files `Kestrel API` as an organization; the product type arrives; b.md files the same
    name as a product; the admission pass sets the organization twin aside."""
    from tests import autonomy_fixtures as F
    gen = F.mem.__wrapped__(tmp_path, monkeypatch)
    S = next(gen)
    monkeypatch.setattr(F, "ORGS", F.ORGS + ["Kestrel API", "Tern Labs"])
    S.ingest_document("a.md", "Tern Labs and the Kestrel API were reviewed.", source="a.md")
    out = S._schema_apply_sync(PR.add_type, S._resolved(), S._topo(), {"names": 3, "documents": 2})
    assert not out.get("error"), out
    S._reset_backend()
    S.ingest_document("b.md", "Tern Labs extended the Kestrel API contract.", source="b.md")
    S._admission_pass()
    try:
        yield S
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


def _ids(S):
    out = {}
    for r in S._store().query("SELECT entity_id, entity_type, properties, demoted FROM entity"):
        out[(r["entity_type"], json.loads(r["properties"])["name"])] = (r["entity_id"],
                                                                         bool(r["demoted"]))
    return out


def _docs_of(S, eid, source=None):
    q = "SELECT DISTINCT d.source AS s FROM mention m JOIN document d ON d.doc_id = m.doc_id " \
        "WHERE m.entity_id = %s"
    args = (eid,)
    if source:
        q += " AND m.source = %s"
        args = (eid, source)
    return sorted(r["s"] for r in S._store().query(q, args))


def test_demotion_moves_the_twins_mentions_to_the_product(twin_memory):
    S = twin_memory
    ids = _ids(S)
    org, prod = ids[("organization", "Kestrel API")], ids[("product", "Kestrel API")]
    assert org[1] is True and prod[1] is False
    assert "a.md" in _docs_of(S, org[0])              # the twin keeps its own rows (the log is truth)
    assert "a.md" in _docs_of(S, prod[0], "retyped")  # and the product now carries the document
    assert set(_docs_of(S, prod[0])) >= {"a.md", "b.md"}


def test_the_products_dossier_lists_the_document_and_its_citations(twin_memory):
    S = twin_memory
    d = S._describe_entity_impl(S._store(), "Kestrel API", None)  # may resolve either node
    prod_id = _ids(S)[("product", "Kestrel API")][0]
    d = S._describe_entity_impl(S._store(), prod_id, None)
    assert d["entity_type"] == "product"
    sources = [x["source"] for x in d["documents"]]
    assert "a.md" in sources and len(sources) == len(set(sources))


def test_nothing_is_duplicated(twin_memory):
    S = twin_memory
    prod = _ids(S)[("product", "Kestrel API")][0]
    rows = S._store().query("SELECT chunk_id, source FROM mention WHERE entity_id = %s", (prod,))
    keys = [(r["chunk_id"], r["source"]) for r in rows]
    assert len(keys) == len(set(keys))
    # a chunk the product already mentions is not mentioned a second time under another source
    chunks = [r["chunk_id"] for r in rows]
    assert len(chunks) == len(set(chunks))
    before = sorted(keys)
    S._admission_pass()                                  # idempotent: a second pass changes nothing
    again = S._store().query("SELECT chunk_id, source FROM mention WHERE entity_id = %s", (prod,))
    assert sorted((r["chunk_id"], r["source"]) for r in again) == before


def test_undoing_the_demotion_restores_the_mentions(twin_memory):
    S = twin_memory
    from canongraph.autonomy import activity
    prod = _ids(S)[("product", "Kestrel API")][0]
    assert _docs_of(S, prod, "retyped")
    e = next(x for x in activity.feed(S)["entries"] if x["kind"] == "admission")
    activity.undo(S, e["group_id"], "tester")
    ids = _ids(S)
    assert ids[("organization", "Kestrel API")][1] is False
    assert _docs_of(S, ids[("product", "Kestrel API")][0], "retyped") == []
    assert "a.md" in _docs_of(S, ids[("organization", "Kestrel API")][0])
    d = S._describe_entity_impl(S._store(), ids[("product", "Kestrel API")][0], None)
    assert "a.md" not in [x["source"] for x in d["documents"]]


def test_a_rebuild_from_the_log_reproduces_the_carried_rows(twin_memory):
    S = twin_memory
    prod = _ids(S)[("product", "Kestrel API")][0]
    before = _docs_of(S, prod, "retyped")
    assert before
    S._projector().rebuild_from_log()
    prod = _ids(S)[("product", "Kestrel API")][0]
    assert _docs_of(S, prod, "retyped") == before


def test_the_marker_names_its_survivor(twin_memory):
    S = twin_memory
    from canongraph import admission as adm
    mk = [e for e in adm._marker_events(S._store()) if e["kind"] == "demotion"
          and (e["payload"] or {}).get("reason") == adm.WHY_RETYPED]
    assert mk and mk[0]["payload"]["carry_to"]["entity_type"] == "product"




# ── FIX ROUND 1: ambiguity and cost ─────────────────────────────────────────────────────────

def _insert_entity(S, eid, etype, nk, props):
    S._store()._conn.execute(
        "INSERT INTO entity (entity_id, entity_type, natural_key, properties) VALUES (?, ?, ?, ?)",
        (eid, etype, nk, json.dumps(props)))


def _add_product_row(S, name, nk):
    """A second LIVE product with the same name (as a memory built before the product key was
    name-only can hold), written straight into the projection."""
    _insert_entity(S, f"dup-{nk}", "product", nk, {"name": name, "owner": nk})


def _carry_count(S):
    from canongraph import retype_carry
    return retype_carry.carry_map(S._store())


@pytest.fixture
def ambiguous_memory(monkeypatch, tmp_path):
    from tests import autonomy_fixtures as F
    gen = F.mem.__wrapped__(tmp_path, monkeypatch)
    S = next(gen)
    monkeypatch.setattr(F, "ORGS", F.ORGS + ["Kestrel API", "Tern Labs"])
    S.ingest_document("a.md", "Tern Labs and the Kestrel API were reviewed.", source="a.md")
    out = S._schema_apply_sync(PR.add_type, S._resolved(), S._topo(), {"names": 3, "documents": 2})
    assert not out.get("error"), out
    S._reset_backend()
    S.ingest_document("b.md", "Tern Labs extended the Kestrel API contract.", source="b.md")
    _add_product_row(S, "Kestrel API", "Kestrel API|other-owner")   # two live products, one name
    S._admission_pass()
    try:
        yield S
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


def test_two_live_products_with_one_name_carry_nothing(ambiguous_memory):
    S = ambiguous_memory
    from canongraph import admission as adm
    ids = _ids(S)
    assert ids[("organization", "Kestrel API")][1] is True        # still demoted as a retype...
    mk = [e for e in adm._marker_events(S._store()) if e["kind"] == "demotion"
          and (e["payload"] or {}).get("reason") == adm.WHY_RETYPED]
    assert mk and not mk[0]["payload"].get("carry_to")            # ...but names no survivor
    assert _carry_count(S) == {}                                   # and the fallback refuses too
    rows = S._store().query("SELECT 1 FROM mention WHERE source = 'retyped'")
    assert rows == []                                              # mentions stay on the twin


def test_exactly_one_live_product_still_carries_new_and_legacy_markers(twin_memory, monkeypatch):
    S = twin_memory
    from canongraph import admission as adm
    assert len(_carry_count(S)) == 1                               # new marker: carry_to
    real = adm._marker_events

    def legacy(store):                                             # a marker from before carry_to
        evs = real(store)
        for e in evs:
            (e.get("payload") or {}).pop("carry_to", None)
        return evs
    monkeypatch.setattr(adm, "_marker_events", legacy)
    assert len(_carry_count(S)) == 1                               # fallback: the one product
    _add_product_row(S, "Kestrel API", "Kestrel API|other-owner")
    assert _carry_count(S) == {}                                   # now ambiguous: no carry


def _rows_touched(S, fn):
    store = S._store()
    real = store.query
    seen = {"queries": 0, "rows": 0}

    def counting(sql, params=()):
        out = real(sql, params)
        seen["queries"] += 1
        seen["rows"] += len(out)
        return out
    store.query = counting
    try:
        fn()
    finally:
        del store.query
    return seen


def test_refresh_work_follows_affected_documents_not_entity_count(twin_memory):
    S = twin_memory
    from canongraph import retype_carry
    store = S._store()
    docs = [r["doc_id"] for r in store.query("SELECT doc_id FROM document WHERE source = 'b.md'")]
    assert docs
    small = _rows_touched(S, lambda: retype_carry.mention_rows(store, docs))
    for i in range(1000):                                          # 1,000 unrelated entities
        _insert_entity(S, f"noise-{i}", "organization", f"Noise {i}", {"name": f"Noise {i}"})
    big = _rows_touched(S, lambda: retype_carry.mention_rows(store, docs))
    assert big["queries"] == small["queries"]
    assert big["rows"] <= small["rows"] + 2                       # no entity scan: rows unchanged
    # and a refresh of one document reads only that document's rows of the carried twin
    other = [r["doc_id"] for r in store.query("SELECT doc_id FROM document WHERE source = 'a.md'")]
    only_other = _rows_touched(S, lambda: retype_carry.mention_rows(store, other))
    allrows = _rows_touched(S, lambda: retype_carry.mention_rows(store, None))
    assert only_other["rows"] <= allrows["rows"]

