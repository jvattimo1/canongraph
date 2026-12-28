"""Conflicts widening (2.3): measures derived from the memory (metric entities, table headers,
recurring "<measure> of/was/is <number>" phrases) and claim subjects found through the linker's
aliases and coreference, not only graph names."""
import pytest

from canongraph.conflicts import service
from canongraph.conflicts import measures as M
from canongraph.conflicts.claims import Corpus, all_claims


class _Fake:
    """Just enough of a Corpus for Measures: names, types, docs (no store -> no tables)."""
    s = None

    def __init__(self, docs, names=None, types=None):
        self.docs = {k: {"text": v} for k, v in docs.items()}
        self.names = names or {}
        self.types = types or {}


def test_a_recurring_phrase_becomes_a_measure_only_across_two_documents():
    """DELIBERATE-BREAK (applied, failed, restored): MIN_DOCS = 1 — the one-off "pipeline cover"
    phrase became a measure and the absence assert failed."""
    # (cg49: "order backlog" is now the measure dictionary's `backlog`; a phrase it does not know)
    m = M.Measures(_Fake({"a": "Voltra Cells has an kiln throughput of 840t. Pipeline cover is 3 times.",
                          "b": "The kiln throughput was 610t at year end."}))
    keys = {d["key"]: d for d in m.describe()}
    assert keys["kiln_throughput"]["sources"] == ["pattern"]
    assert "pipeline_cover" not in keys
    assert m.aspect_in("Kiln throughput stood at 700t")[0] == "kiln_throughput"


def test_dates_and_time_words_never_become_measures():
    """DELIBERATE-BREAK (applied, failed, restored): dropping the time words from _STOP — "end"
    (from "at the end of 2025", twice) became a measure."""
    m = M.Measures(_Fake({"a": "Cash was tight at the end of 2025 for the group.",
                          "b": "Hiring slowed at the end of 2025 and the end of 2024."}))
    assert "end" not in {d["key"] for d in m.describe()}


def test_scope_modifiers_fold_into_one_measure():
    """"annual production capacity" and "planned production capacity" are ONE measure (the scope
    keeps planned/annual). DELIBERATE-BREAK (applied, failed, restored): no _MODIFIERS strip in
    normalize_key — two keys, the equality failed."""
    assert M.normalize_key("annual production capacity") == M.normalize_key(
        "planned production capacity") == "production_capacity"


def test_kind_is_inferred_from_context_words():
    assert M.infer_kind(["Deliveries were 40 units per quarter."]) == "flow"
    assert M.infer_kind(["Deliveries were 40 units in FY2025.", "as of June: 12"]) == "stock" \
        or M.infer_kind(["Deliveries were 40 units in FY2025."]) == "flow"
    assert M.infer_kind(["The backlog stood at $5M as of March."]) == "stock"
    assert M.infer_kind([]) == "stock"


def test_metric_entities_are_measures_and_thing_names_are_not():
    """DELIBERATE-BREAK (applied, failed, restored): excluding ALL entity names from surfaces —
    the metric "Restaurant count" was dropped."""
    m = M.Measures(_Fake({}, names={"m": "Restaurant count", "o": "Order Desk"},
                         types={"m": "metric", "o": "organization"}))
    keys = {d["key"]: d for d in m.describe()}
    assert keys["restaurant_count"]["sources"] == ["metric"]
    m.add("Order Desk", "pattern", [])
    assert "order_desk" not in {d["key"] for d in m.describe()}


def test_known_surfaces_map_to_the_lexicon_key():
    m = M.Measures(_Fake({}))
    m.add("ARR ($m)", "table")
    assert m.aspect_in("Our ARR rose")[0] == "arr"


# ── end to end ─────────────────────────────────────────────────────────────────────────────────

@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("m", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("m")
    Srv._reset_backend()
    Srv.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": n,
                 "payload": {"properties": {"name": n}}} for n in ("Voltra Cells", "Globex")]
               + [{"kind": "entity", "entity_type": "metric", "entity_key": "Order backlog",
                   "payload": {"properties": {"name": "Order backlog"}}}])
    yield Srv
    Srv._reset_backend()


def test_a_derived_measure_is_compared_and_an_alias_names_the_subject(S):
    """"kiln throughput" is in no lexicon; the memory's metric entity makes it a measure, the alias
    "Voltra" names the company, and the metric's own name is never the subject.

    DELIBERATE-BREAK (applied, failed, restored): mine_text on the static lexicon only
    (aspects_in instead of corpus.measures.aspects_in) — no kiln_throughput conflict."""
    S.alias("organization", "Voltra Cells", "Voltra")
    S.ingest_document("a.md", "# Globex and Voltra, 2026\n\nGlobex sells software. Voltra's "
                      "kiln throughput was $840M.", source="a.md")
    S.ingest_document("b.md", "# Lender memo, 2026\n\nGlobex is a customer. Voltra has an "
                      "kiln throughput of $610M.", source="b.md")
    got = [c for c in service.index(S)["conflicts"] if c["aspect"] == "kiln_throughput"]
    assert got and got[0]["verdict"] == "conflict", got
    assert got[0]["entity"] == "Voltra Cells", got


def test_a_spreadsheet_is_read_as_cells_not_prose(S, tmp_path):
    """DELIBERATE-BREAK (applied, failed, restored): no TABULAR_EXT skip in mine_text — the CSV's
    flattened row became a unitless text claim."""
    (tmp_path / "b.csv").write_text("company,Order backlog ($m)\nVoltra Cells,840\n")
    S.ingest_file(str(tmp_path / "b.csv"))
    co = Corpus(S)
    assert not [c for c in all_claims(S, co) if c["source_kind"] == "text"]
