"""Graph 2.0 A6 — the document layer in the spine: a node per document (type, as-of, period covered,
family + version rank, series, pages / sheets, what it cites), `supersedes` and `covers` edges, the
register filters and the dossier, and the search hook. Every name is invented. Each guard records the
mutation that was applied, seen to fail, and reverted (DELIBERATE-BREAK)."""
import json

import pytest

from canongraph.doclayer import fold as DLF, period as PER, rank as DLR, service as DLS


# ── the period a document covers (pure) ─────────────────────────────────────────────────────

def _date(label, a, b, precision, basis, day=None):
    return {"label": label, "display": label, "from_month": a, "to_month": b,
            "precision": precision, "basis": basis, **({"day": day} if day else {})}


Y25, Y26 = 2025 * 12, 2026 * 12            # January of the year, as a month ordinal


def test_a_stated_span_is_the_period_and_a_day_is_the_as_of_month():
    q = _date("FY26-Q4", Y26, Y26 + 2, "quarter", "title")
    got = PER.derive(q, "Board pack.pdf", "", 4)
    assert (got["basis"], got["kind"], got["from"], got["to"]) == ("stated", "quarter", "2026-01",
                                                                   "2026-03")
    d = _date("2026-05-19", Y26 + 4, Y26 + 4, "day", "title", "2026-05-19")
    got = PER.derive(d, "Strategy deck.pdf", "Strategy deck", 1)
    assert (got["basis"], got["kind"], got["from"]) == ("as_of", "day", "2026-05")


def test_a_period_in_the_name_beats_the_meeting_date_the_cover_states():
    """DELIBERATE-BREAK (applied, failed, restored): `from_text` returning None - a board pack dated
    19 May 2026 and named for Q4 2025-26 covered May 2026."""
    d = _date("2026-05-19", Y26 + 4, Y26 + 4, "day", "title", "2026-05-19")
    got = PER.derive(d, "1.2.1.1_POLE BOARD MEETING - Q4 2025-26 - FINAL.pdf", "", 4)
    assert (got["basis"], got["label"], got["from"], got["to"]) == ("name", "FY26-Q4", "2026-01",
                                                                    "2026-03")
    m = _date("2026-03", Y26 + 2, Y26 + 2, "month", "title")      # "dated March 2026", for Q3
    got = PER.derive(m, "BOARD MEETING - Q3 2025-26 - FINAL.pdf", "", 4)
    assert (got["basis"], got["from"], got["to"]) == ("name", "2025-10", "2025-12")
    # the outline prefix is not part of a year range
    assert PER.from_text("1.5.2.1_2024-25 MANAGEMENT ACCOUNTS - 260624.xlsx", "", 4)["label"] == "FY25"


def test_file_metadata_alone_says_nothing_about_what_a_document_covers():
    d = _date("2025-10-07", Y25 + 9, Y25 + 9, "day", "metadata_created", "2025-10-07")
    assert PER.derive(d, "Notes.pdf", "Notes", 1) is None
    # a year deep in the body is not the document's period either
    assert PER.from_text("Notes.pdf", "Long opening paragraph about how 2019 went and then more "
                                      "words to pass the title-line bound " * 3, 1) is None


@pytest.mark.parametrize("text,want", [("Feb 2021", ("2021-02", "2021-02")),
                                       ("2025-26", ("2025-04", "2026-03")),
                                       ("2021-02-15", ("2021-02", "2021-02"))])
def test_a_persons_date_is_the_period_at_the_precision_they_gave(text, want):
    from canongraph.docdates import parse as DP
    d = {**DP.public(DP.parse_one(text)), "basis": "user"}
    got = PER.derive(d, "x.pdf", "", 1)
    assert got["basis"] == "user" and (got["from"], got["to"]) == want


# ── the layer over a real memory ────────────────────────────────────────────────────────────

V1 = "# Harbor growth map\n\nAs at March 2026\n\nHarbor Analytics ARR is $38.4M.\n"
V2 = "# Harbor growth map\n\nAs at March 2026\n\nHarbor Analytics ARR is $41.0M.\n"


@pytest.fixture()
def conf(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_FAMILIES", "CG_DOCLAYER",
              "CG_DOCLAYER_RANK"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("c", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("c")
    Srv._reset_backend()
    Srv.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Harbor Analytics",
                 "payload": {"properties": {"name": "Harbor Analytics"}}}])
    yield Srv
    Srv._reset_backend()


def _layer(S):
    return DLF.layer(S._store())


def _edges(S, kind):
    return [(e["from"], e["to"]) for e in _layer(S)["edges"] if e["kind"] == kind]


def test_every_document_is_a_node_with_its_type_date_and_period(conf):
    S = conf
    S.ingest_document("Harbor Growth Map 3.14.26.md", V1, source="Harbor Growth Map 3.14.26.md")
    S.ingest_document("Harbor Org chart - Q3 2025-26.md", "# Org\n\nAs at 2 Nov 2025\n\nChart.\n",
                      source="Harbor Org chart - Q3 2025-26.md")
    lay = _layer(S)
    assert set(lay["nodes"]) == {"Harbor Growth Map 3.14.26.md", "Harbor Org chart - Q3 2025-26.md"}
    n = lay["nodes"]["Harbor Growth Map 3.14.26.md"]
    assert n["type"] and n["as_of"]["month"] == "2026-03"
    assert n["period"]["basis"] in ("stated", "as_of", "name")
    assert n["family_id"] is None and n["latest"] is True and n["version_count"] == 1
    st = lay["stats"]
    assert st["documents"] == 2 and st["dated"] == 2 and st["with_period"] >= 1


def test_a_newer_version_supersedes_the_older_one_and_not_the_other_way(conf):
    """DELIBERATE-BREAK (applied, failed, restored): `edges.append({"kind": "supersedes", "from":
    m[i - 1], "to": m[i]...` - the edge ran old -> new."""
    S = conf
    S.ingest_document("Harbor Growth Map 3.14.26.md", V1, source="Harbor Growth Map 3.14.26.md")
    S.ingest_document("Harbor Growth Map 8.31.26.md", V2, source="Harbor Growth Map 8.31.26.md")
    lay = _layer(S)
    assert _edges(S, "supersedes") == [("Harbor Growth Map 8.31.26.md", "Harbor Growth Map 3.14.26.md")]
    new, old = (lay["nodes"]["Harbor Growth Map 8.31.26.md"], lay["nodes"]["Harbor Growth Map 3.14.26.md"])
    assert new["latest"] and not old["latest"]
    assert (old["version_rank"], new["version_rank"], new["version_count"]) == (0, 1, 2)
    assert new["supersedes"] == [old["doc_id"]] and old["superseded_by"] == new["doc_id"]
    assert lay["stats"]["supersedes"] == 1


def test_an_explicit_version_outranks_a_later_date_in_the_chain(conf):
    """A2's rule: when every member carries a version, the version leads - v3 (dated earlier)
    supersedes v2."""
    S = conf
    S.ingest_document("Harbor Plan v2.md", "# Plan\n\nAs at June 2026\n\nTwo.", source="Harbor Plan v2.md")
    S.ingest_document("Harbor Plan v3.md", "# Plan\n\nAs at January 2026\n\nThree.", source="Harbor Plan v3.md")
    assert _edges(S, "supersedes") == [("Harbor Plan v3.md", "Harbor Plan v2.md")]


def test_copies_are_one_document_not_a_replacement(conf):
    S = conf
    S.ingest_document("Harbor Brief.md", "# Brief\n\nSame words here.", source="Harbor Brief.md")
    S.ingest_document("Harbor Brief - Copy.md", "# Brief\n\nSame words here.",
                      source="Harbor Brief - Copy.md")
    lay = _layer(S)
    assert not _edges(S, "supersedes")
    assert {n["family_kind"] for n in lay["nodes"].values()} <= {"copies", None}


def test_a_splitting_override_removes_the_edge_and_undo_restores_it(conf):
    S = conf
    S.ingest_document("Harbor Growth Map 3.14.26.md", V1, source="Harbor Growth Map 3.14.26.md")
    S.ingest_document("Harbor Growth Map 8.31.26.md", V2, source="Harbor Growth Map 8.31.26.md")
    out = S.set_document_family("split", ["Harbor Growth Map 3.14.26.md", "Harbor Growth Map 8.31.26.md"])
    assert not _edges(S, "supersedes")
    S.set_document_family("undo", undo_of=out["event_id"])
    assert len(_edges(S, "supersedes")) == 1


def test_a_persons_date_correction_moves_the_period_and_a_revert_restores_it(conf):
    """DELIBERATE-BREAK (applied, failed, restored): `from_date` ignoring basis `user` - the period
    stayed the stated one after the correction."""
    S = conf
    S.ingest_document("Harbor Note.md", "# Note\n\nAs at March 2026\n\nWords.", source="Harbor Note.md")
    before = _layer(S)["nodes"]["Harbor Note.md"]["period"]
    assert before["from"] == "2026-03"
    S.set_document_date("Harbor Note.md", "Feb 2021")
    after = _layer(S)["nodes"]["Harbor Note.md"]
    assert after["period"]["basis"] == "user" and after["period"]["from"] == "2021-02"
    assert after["as_of"]["month"] == "2021-02"
    S.set_document_date("Harbor Note.md", revert=True)
    assert _layer(S)["nodes"]["Harbor Note.md"]["period"]["from"] == "2026-03"


def test_a_persons_type_correction_moves_the_node(conf):
    S = conf
    S.ingest_document("Harbor Note.md", "# Note\n\nWords.", source="Harbor Note.md")
    S.set_document_type("Harbor Note.md", "deck")
    n = _layer(S)["nodes"]["Harbor Note.md"]
    assert (n["type"], n["type_basis"]) == ("deck", "user")


def test_redaction_removes_the_node_and_its_edges(conf):
    S = conf
    S.ingest_document("Harbor Growth Map 3.14.26.md", V1, source="Harbor Growth Map 3.14.26.md")
    S.ingest_document("Harbor Growth Map 8.31.26.md", V2, source="Harbor Growth Map 8.31.26.md")
    assert len(_layer(S)["nodes"]) == 2
    S.redact("Harbor Growth Map 3.14.26.md")
    lay = _layer(S)
    assert set(lay["nodes"]) == {"Harbor Growth Map 8.31.26.md"}
    assert not [e for e in lay["edges"] if e["kind"] == "supersedes"]
    assert lay["nodes"]["Harbor Growth Map 8.31.26.md"]["supersedes"] == []


def _shape(lay):
    return json.dumps({"nodes": lay["nodes"], "edges": lay["edges"], "series": lay["series"]},
                      sort_keys=True, default=str)


def test_a_full_rebuild_gives_the_layer_an_incremental_apply_gave(conf):
    """replay == incremental."""
    S = conf
    S.ingest_document("Harbor Growth Map 3.14.26.md", V1, source="Harbor Growth Map 3.14.26.md")
    S.ingest_document("Harbor Growth Map 8.31.26.md", V2, source="Harbor Growth Map 8.31.26.md")
    S.ingest_document("Harbor Org chart - Q3 2025-26.md", "# Org\n\nAs at 2 Nov 2025\n\nChart.\n",
                      source="Harbor Org chart - Q3 2025-26.md")
    S.set_document_date("Harbor Org chart - Q3 2025-26.md", "Q2 2025-26")
    inc = _shape(_layer(S))
    S._store().replay()
    assert _shape(DLF.fresh(S._store())) == inc


def test_the_layer_off_returns_nothing(conf, monkeypatch):
    S = conf
    S.ingest_document("Harbor Note.md", "# Note\n\nWords.", source="Harbor Note.md")
    monkeypatch.setenv("CG_DOCLAYER", "off")
    S._store()._doclayer_cache = None
    assert _layer(S)["nodes"] == {} and not DLR.enabled()


# ── covers, cites, series, filters, the dossier ─────────────────────────────────────────────

from canongraph.backends.sqlite_log_store import SqliteLogStore
from canongraph.observations import service as OS


@pytest.fixture()
def raw(tmp_path):
    s = SqliteLogStore(str(tmp_path / "log.sqlite"),
                       resolution={"organization": ["name"], "product": ["name"]},
                       entity_types=["organization", "product"])
    s.init_schema()
    yield s
    s.close()


def _doc(s, did, text="Words.", source=None, chunks=4):
    s.append_event("document", {"doc_id": did, "text": text, "source": source or did, "links": []})
    s.apply_incremental()
    vid = f"{did}@v1"
    s._conn.execute("INSERT INTO document_version (document_version_id, doc_id, ordinal, "
                    "content_sha256, source) VALUES (?,?,?,?,?)", (vid, did, 1, vid, did))
    for i in range(chunks):
        s._conn.execute("INSERT INTO document_chunk (chunk_id, document_version_id, doc_id, "
                        "chunk_index, text) VALUES (?,?,?,?,?)", (f"{did}#{i}", vid, did, i, "t"))
    s._conn.commit()


def _ent(s, etype, name):
    s.append_event("entity", {"properties": {"name": name}}, entity_type=etype, entity_key=name)
    s.apply_incremental()
    return s.query("SELECT entity_id FROM entity WHERE entity_type=? AND "
                   "json_extract(properties,'$.name')=?", (etype, name))[0]["entity_id"]


def _mention(s, did, eid, chunk, start=None, source="linked"):
    s._conn.execute("INSERT OR IGNORE INTO mention (chunk_id, entity_id, doc_id, char_start, "
                    "char_end, source) VALUES (?,?,?,?,?,?)",
                    (f"{did}#{chunk}", eid, did, start, None if start is None else start + 5, source))
    s._conn.commit()


def _covers(s):
    return {(e["from"], e["to"]): e["basis"] for e in DLF.layer(s)["edges"]
            if e["kind"] == "covers"}


def test_a_document_covers_what_its_title_names_what_it_is_mostly_about_and_what_a_caller_linked(raw):
    """DELIBERATE-BREAK (applied, failed, restored): dropping the `title` test (`c.chunk_index = 0
    AND char_start < 400`) - a name in the first lines was no longer a title cover."""
    s = raw
    kestrelon, atrium, late, linked = (_ent(s, "product", n)
                                     for n in ("Kestrelon", "Atrium", "Lantern", "Beacon"))
    for d in ("notes", "guide", "memo"):
        _doc(s, d)
    _mention(s, "notes", kestrelon, 0, 3)                       # in the opening lines: title
    _mention(s, "notes", late, 3, 10)                         # one late passage: nothing
    for c in (1, 2, 3):                                       # 3 of 4 passages: dominant
        _mention(s, "guide", atrium, c, 50)
    _mention(s, "guide", late, 2, 50)                         # 1 of 4: nothing
    _mention(s, "memo", linked, 0, None, "link")              # the caller said so
    got = _covers(s)
    assert got == {("notes", kestrelon): "title", ("guide", atrium): "dominant",
                   ("memo", linked): "link"}


def test_a_word_that_covers_a_tenth_of_the_room_is_not_a_topic(raw):
    """DELIBERATE-BREAK (applied, failed, restored): no `generic` filter - 'Vessel' covered every
    document."""
    s = raw
    word, real = _ent(s, "product", "Vessel"), _ent(s, "product", "Atrium")
    for i in range(20):
        _doc(s, f"d{i}")
        _mention(s, f"d{i}", word, 0, 2)
    _mention(s, "d0", real, 0, 30)
    got = _covers(s)
    assert got == {("d0", real): "title"}


def test_figures_make_the_table_subject_a_cover_and_the_document_cites_them(raw):
    s = raw
    unit, other = _ent(s, "product", "Kestrelon"), _ent(s, "product", "Atrium")
    _doc(s, "cube.xlsx", source="cube.xlsx")
    for i, (sid, per) in enumerate([(unit, "FY24"), (unit, "FY25"), (unit, "FY26"), (other, "FY25")]):
        OS.record_observation(s, sid, "ARR", per, "actual", 1.0 + i,
                              source={"doc_id": "cube.xlsx", "quote": f"q{i}", "char_start": 0,
                                      "char_end": 2})
    lay = DLF.layer(s)
    assert _covers(s) == {("cube.xlsx", unit): "figures"}      # 3 of 4 figures; the other has 1
    assert lay["nodes"]["cube.xlsx"]["cites"] == {"observations": 4, "subjects": 2, "records": 0}
    top = DLS.cited_subjects(s, "cube.xlsx")
    assert [(t["name"], t["figures"]) for t in top] == [("Kestrelon", 3), ("Atrium", 1)]
    # a superseded reading no longer counts
    OS.record_observation(s, unit, "ARR", "FY26", "actual", 9.0,
                          source={"doc_id": "cube.xlsx", "quote": "q", "char_start": 0, "char_end": 2})
    assert DLF.layer(s)["nodes"]["cube.xlsx"]["cites"]["observations"] == 4


def test_a_series_is_ordered_by_issue_then_period_and_family_members_stand_behind_their_latest(raw):
    s = raw
    for src in ("1.2_Release Notes May_Issue 13.docx", "1.3_Release Notes March_Issue 11.docx",
                "1.4_Release Notes April_Issue 12.docx"):
        _doc(s, src)                                           # no usable date: the issue orders
    for q in ("Q2 2024-25", "Q4 2024-25", "Q3 2024-25"):
        _doc(s, f"HARBOR BOARD PACK - {q}.pdf")
    lay = DLF.layer(s)
    by = {x["core"]: x["members"] for x in lay["series"]}
    assert by["release notes"] == ["1.3_Release Notes March_Issue 11.docx",
                                   "1.4_Release Notes April_Issue 12.docx",
                                   "1.2_Release Notes May_Issue 13.docx"]
    assert by["harbor board pack"] == ["HARBOR BOARD PACK - Q2 2024-25.pdf", "HARBOR BOARD PACK - Q3 2024-25.pdf",
                                "HARBOR BOARD PACK - Q4 2024-25.pdf"]
    nodes = lay["nodes"]
    assert nodes["HARBOR BOARD PACK - Q4 2024-25.pdf"]["series_latest"] is True
    assert nodes["HARBOR BOARD PACK - Q2 2024-25.pdf"]["series_latest"] is False
    assert nodes["HARBOR BOARD PACK - Q3 2024-25.pdf"]["series_rank"] == 1


def test_the_register_filters_keep_latest_covering_and_period(raw):
    """DELIBERATE-BREAK (applied, failed, restored): `select` ignoring `period` - every document
    stayed."""
    s = raw
    kestrelon = _ent(s, "product", "Kestrelon")
    for q in ("Q3 2024-25", "Q4 2024-25"):
        _doc(s, f"HARBOR BOARD PACK - {q}.pdf")
    _doc(s, "Plan v1.md", source="Plan v1.md")
    _doc(s, "Plan v2.md", source="Plan v2.md")
    _mention(s, "Plan v2.md", kestrelon, 0, 2)
    _mention(s, "HARBOR BOARD PACK - Q4 2024-25.pdf", kestrelon, 0, 2)
    allv = DLS.select(s, False, None, None)
    assert allv is None
    assert DLS.select(s, latest_only=True) == {"HARBOR BOARD PACK - Q3 2024-25.pdf",
                                               "HARBOR BOARD PACK - Q4 2024-25.pdf", "Plan v2.md"}
    assert DLS.select(s, covering="Kestrelon") == {"Plan v2.md", "HARBOR BOARD PACK - Q4 2024-25.pdf"}
    assert DLS.select(s, covering=kestrelon, latest_only=True) == {"Plan v2.md", "HARBOR BOARD PACK - Q4 2024-25.pdf"}
    assert DLS.select(s, period="Q4 2024-25") == {"HARBOR BOARD PACK - Q4 2024-25.pdf"}
    assert DLS.select(s, period="Q4 2024-25", covering="Kestrelon") == {"HARBOR BOARD PACK - Q4 2024-25.pdf"}
    assert DLS.select(s, covering="Nonesuch") == set()          # never silently widens
    assert DLS.select(s, period="gibberish") == set()


def test_the_dossier_shows_type_as_of_period_and_the_versions_either_side(raw):
    s = raw
    for v in (1, 2, 3):
        _doc(s, f"Harbor Plan v{v}.md", text=f"# Plan\n\nAs at March 2026\n\nv{v}", source=f"Harbor Plan v{v}.md")
    d = DLS.dossier(s, "Harbor Plan v2.md")
    assert d["family"]["latest"] == "Harbor Plan v3.md"
    assert [m["doc_id"] for m in d["family"]["newer"]] == ["Harbor Plan v3.md"]
    assert [m["doc_id"] for m in d["family"]["older"]] == ["Harbor Plan v1.md"]
    assert d["supersedes"] == ["Harbor Plan v1.md"] and d["superseded_by"] == "Harbor Plan v3.md"
    assert d["latest"] is False and (d["version_rank"], d["version_count"]) == (1, 3)
    assert d["as_of"] and d["period"]["from"] == "2026-03" and d["type"]
    assert DLS.dossier(s, "nope") is None


def test_the_graph_view_gives_documents_their_layer_edges(raw):
    """A version with a `supersedes` edge and a covering document are not lone nodes."""
    from canongraph import viewer
    s = raw
    kestrelon = _ent(s, "product", "Kestrelon")
    _doc(s, "Plan v1.md")
    _doc(s, "Plan v2.md")
    _mention(s, "Plan v2.md", kestrelon, 0, 2)
    base = viewer.graph_base(s)
    nodes, edges = base["nodes"], base["edges"]
    assert any(e["kind"] == "supersedes" and e["from"] == "doc::Plan v2.md"
               and e["to"] == "doc::Plan v1.md" for e in edges)
    assert any(e["from"] == "doc::Plan v2.md" and e["to"] == kestrelon and e.get("covers") == "title"
               for e in edges)
    assert nodes["doc::Plan v2.md"]["degree"] >= 2 and nodes["doc::Plan v1.md"]["degree"] >= 1
    assert nodes["doc::Plan v2.md"]["props"]["version"] == "2 of 2"
    assert base["counts"]["supersedes"] == 1 and base["counts"]["covers"] == 1
    # a rendered view of a lone document still counts as isolated: layer edges are what connect it
    _doc(s, "Alone.md")
    assert viewer.graph_base(s)["nodes"]["doc::Alone.md"]["degree"] == 0


# ── the search hook ─────────────────────────────────────────────────────────────────────────

def _cmp(lead, score, reranked):
    return (lead - score) <= 1.0


def _p(doc, score):
    return {"doc_id": doc, "score": score}


def _nodes():
    q = lambda a, b, basis="name": {"start": a, "end": b, "basis": basis}
    return {
        "old": {"family_kind": "versions", "latest": False, "period": None, "series_latest": None},
        "new": {"family_kind": "versions", "latest": True, "period": None, "series_latest": None},
        "q3": {"family_kind": None, "latest": True, "period": q(Y25 + 9, Y25 + 11),
               "series_latest": False},
        "q4": {"family_kind": None, "latest": True, "period": q(Y26, Y26 + 2), "series_latest": True},
    }


def _order(ranked, query, fy=4):
    n = _nodes()
    out, moved = DLR.prefer(ranked, lambda p: n.get(p["doc_id"]), query, fy, True, _cmp)
    return [p["doc_id"] for p in out], moved


def test_the_latest_version_comes_first_among_equally_relevant_passages_only():
    """DELIBERATE-BREAK (applied, failed, restored): `lt -= 1` removed - the older version stayed
    ahead."""
    assert _order([_p("old", 5.0), _p("new", 4.6)], "what is the latest plan")[0] == ["new", "old"]
    # a clearly better older passage (2 logits ahead) is not moved
    assert _order([_p("old", 7.0), _p("new", 4.6)], "what is the latest plan") == (["old", "new"], 0)


def test_a_question_that_looks_back_leaves_versions_alone():
    assert _order([_p("old", 5.0), _p("new", 4.9)], "what did the plan originally say")[0] == [
        "old", "new"]


def test_the_period_the_question_names_promotes_its_document_and_demotes_another_stated_one():
    got, moved = _order([_p("q3", 5.0), _p("q4", 4.9)], "ARR in the Q4 2025-26 board pack")
    assert got == ["q4", "q3"] and moved == 2


def test_when_the_question_asks_for_the_latest_a_period_only_promotes():
    """'the most recent pack ... for March 2027' names a topic of the answer, not of the document."""
    got, _ = _order([_p("q3", 5.0), _p("q4", 4.9)], "forecast for March 2027 in the most recent pack")
    assert got == ["q4", "q3"]                      # by series: q4 is the latest
    got, _ = _order([_p("q4", 5.0), _p("q3", 4.9)], "forecast for March 2027 in the most recent pack")
    assert got == ["q4", "q3"]                      # q4 not demoted for missing March 2027


def test_the_series_latest_only_leads_on_a_latest_cue():
    assert _order([_p("q3", 5.0), _p("q4", 4.9)], "board pack ARR")[0] == ["q3", "q4"]
    assert _order([_p("q3", 5.0), _p("q4", 4.9)], "latest board pack ARR")[0] == ["q4", "q3"]


def test_unknown_documents_and_no_signal_change_nothing():
    assert _order([_p("x", 5.0), _p("y", 4.9)], "anything") == (["x", "y"], 0)


def test_search_puts_the_latest_version_first_and_the_flag_restores_the_old_order(conf, monkeypatch):
    S = conf
    S.ingest_document("Harbor Growth Map 3.14.26.md", V1, source="Harbor Growth Map 3.14.26.md")
    S.ingest_document("Harbor Growth Map 8.31.26.md", V2, source="Harbor Growth Map 8.31.26.md")
    q = "what is the latest Harbor Analytics ARR"
    on = [p["source"] for p in S.search(q, 5)["passages"]]
    assert on[0].endswith("8.31.26.md")
    # a question with no period / version / recency cue is left exactly as the ranker had it
    plain_on = [p["chunk_id"] for p in S.search("Harbor Analytics ARR", 5)["passages"]]
    assert "doclayer_rank" not in S.search("Harbor Analytics ARR", 5)
    monkeypatch.setenv("CG_DOCLAYER_RANK", "off")
    off = S.search(q, 5)
    assert "doclayer_rank" not in off
    assert [p["chunk_id"] for p in S.search("Harbor Analytics ARR", 5)["passages"]] == plain_on


def test_the_register_takes_the_new_filters_and_rows_carry_the_layer(conf):
    S = conf
    S.ingest_document("Harbor Plan v1.md", "# Plan\n\nAs at March 2025\n\nOne.", source="Harbor Plan v1.md")
    S.ingest_document("Harbor Plan v2.md", "# Plan\n\nAs at March 2026\n\nTwo.", source="Harbor Plan v2.md")
    allr = {d["doc_id"]: d for d in S.list_documents(include_layer=True)["documents"]}
    assert allr["Harbor Plan v2.md"]["layer"]["latest"] is True
    assert allr["Harbor Plan v1.md"]["layer"]["superseded_by"] == "Harbor Plan v2.md"
    assert [d["doc_id"] for d in S.list_documents(latest_only=True)["documents"]] == ["Harbor Plan v2.md"]
    got = S.list_documents(period="March 2025")
    assert [d["doc_id"] for d in got["documents"]] == ["Harbor Plan v1.md"] and got["total"] == 1
    assert S.list_documents(covering="Nobody")["documents"] == []
    doc = S.get_document("Harbor Plan v1.md")
    assert doc["layer"]["family"]["newer"][0]["doc_id"] == "Harbor Plan v2.md"


# ── FIX ROUND 1: the layer is incremental, single-flight, and off the request path ─────────────

import threading
import time


def _bulk(s, n, prefix="Doc"):
    """n invented documents in one go (events + version + chunk rows)."""
    for i in range(n):
        s.append_event("document", {"doc_id": f"{prefix} {i:04d}.md", "text": f"# {prefix} {i}\n\nWords.",
                                    "source": f"{prefix} {i:04d}.md", "links": []})
    s.apply_incremental()
    s._conn.executemany("INSERT INTO document_version (document_version_id, doc_id, ordinal, "
                        "content_sha256, source) VALUES (?,?,?,?,?)",
                        [(f"{prefix} {i:04d}.md@v1", f"{prefix} {i:04d}.md", 1, f"{prefix}{i}",
                          f"{prefix} {i:04d}.md") for i in range(n)])
    s._conn.executemany("INSERT INTO document_chunk (chunk_id, document_version_id, doc_id, "
                        "chunk_index, text) VALUES (?,?,?,?,?)",
                        [(f"{prefix} {i:04d}.md#0", f"{prefix} {i:04d}.md@v1", f"{prefix} {i:04d}.md",
                          0, "t") for i in range(n)])
    s._conn.commit()


def test_a_change_to_one_document_recomputes_about_one_document(raw):
    """DELIBERATE-BREAK: `_build` treating every change as full - docs_built stayed at 1,000."""
    s = raw
    _bulk(s, 1000)
    DLF.layer(s)
    assert DLF.WORK["docs_built"] >= 1000
    DLF.WORK.clear()
    _doc(s, "Doc 0007 extra.md")
    lay = DLF.layer(s)
    assert "Doc 0007 extra.md" in lay["nodes"] and len(lay["nodes"]) == 1001
    assert DLF.WORK["docs_built"] <= 3 and DLF.WORK["docs_read"] <= 3, dict(DLF.WORK)
    assert DLF.WORK["full"] == 0
    # a mention row for one document: one document
    DLF.WORK.clear()
    ent = _ent(s, "product", "Kestrelon")
    _mention(s, "Doc 0042.md", ent, 0, 2)
    DLF.layer(s)
    assert DLF.WORK["docs_built"] <= 3 and DLF.WORK["covers_docs"] <= 3, dict(DLF.WORK)
    assert DLF.WORK["full"] == 0
    # the incremental layer is the layer a full build gives
    inc = _shape(DLF.layer(s))
    assert _shape(DLF.fresh(s)) == inc


def test_a_date_correction_and_a_new_version_touch_only_their_documents(raw):
    s = raw
    _bulk(s, 500)
    DLF.layer(s)
    DLF.WORK.clear()
    _doc(s, "Doc 0003 v2.md")                     # joins the family of Doc 0003 (a version pair)
    lay = DLF.layer(s)
    assert DLF.WORK["docs_built"] <= 6, dict(DLF.WORK)      # the pair (and its family) only
    assert DLF.WORK["full"] == 0
    assert _shape(DLF.fresh(s)) == _shape(lay)


def test_concurrent_callers_wait_for_one_computation(raw, monkeypatch):
    s = raw
    _bulk(s, 20)
    real = DLF._build
    calls = []

    def slow(*a, **k):
        calls.append(1)
        time.sleep(0.3)
        return real(*a, **k)
    monkeypatch.setattr(DLF, "_build", slow)
    out = []
    ts = [threading.Thread(target=lambda: out.append(DLF.layer(s))) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(calls) == 1 and len(out) == 6 and all(o is out[0] for o in out)


def test_search_reads_the_cached_layer_and_never_recomputes_on_the_request_path(raw, monkeypatch):
    """DELIBERATE-BREAK: `cached` calling `layer` - a stale cache was rebuilt in the caller."""
    s = raw
    _bulk(s, 30)
    first = DLF.layer(s)
    spawned = []
    monkeypatch.setattr(DLF, "_spawn", lambda store: spawned.append(store))
    DLF.WORK.clear()
    _doc(s, "Doc 0001 newer.md")
    got = DLF.cached(s)
    assert got is first and "Doc 0001 newer.md" not in got["nodes"]      # stale, served as is
    assert DLF.WORK["runs"] == 0 and len(spawned) == 1                   # a refresh was requested
    # the refresh is what brings it up to date
    monkeypatch.undo()
    DLF.layer(s)
    assert "Doc 0001 newer.md" in DLF.cached(s)["nodes"]


def test_a_cold_cache_on_the_request_path_starts_a_build_and_does_not_block_forever(raw, monkeypatch):
    s = raw
    _bulk(s, 10)
    monkeypatch.setenv("CG_DOCLAYER_COLD_WAIT", "0")
    spawned = []
    monkeypatch.setattr(DLF, "_spawn", lambda store: spawned.append(store))
    DLF.WORK.clear()
    got = DLF.cached(s)
    assert got["nodes"] == {} and len(spawned) == 1 and DLF.WORK["runs"] == 0


def test_the_graph_view_reuses_the_stores_cached_layer(raw, tmp_path):
    """DELIBERATE-BREAK: `overlay(log)` instead of `overlay(annotate_store or log)` - a second
    store with no cache recomputed the layer for every graph build."""
    from canongraph import viewer
    s = raw
    _bulk(s, 20)
    DLF.layer(s)
    DLF.WORK.clear()
    log = SqliteLogStore(str(tmp_path / "log.sqlite"),
                         resolution={"organization": ["name"], "product": ["name"]},
                         entity_types=["organization", "product"])      # the viewer's own, uncached
    try:
        viewer.graph_base(log, annotate_store=s)
    finally:
        log.close()
    assert DLF.WORK["runs"] == 0


# ── FIX ROUND 1: the hook only moves what the question asks it to move ──────────────────────

@pytest.mark.parametrize("name", ["Strategy 2030.pdf", "Project 2024 plan.docx",
                                  "2025 Annual Report.pdf", "Blueprint 2030 v2.md"])
def test_a_bare_year_in_a_name_is_not_a_stated_period(name):
    """DELIBERATE-BREAK: the cue check removed - 'Strategy 2030' covered 2030 and every question
    naming another year demoted it."""
    assert PER.from_text(name, "", 1) is None
    d = _date("2030", 2030 * 12, 2030 * 12 + 11, "year", "filename")
    assert PER.derive(d, name, "", 1) is None


@pytest.mark.parametrize("name,label", [("FY25 accounts.xlsx", "FY25"),
                                        ("Board pack - Q3 2025-26.pdf", "FY26-Q3"),
                                        ("March 2026 review.pdf", None),
                                        ("Annual report year ended 31 March 2025.pdf", "FY25"),
                                        ("Position as at 2025.pdf", None),
                                        ("H1 2026 summary.pdf", None),
                                        ("1.5_2024-25 MANAGEMENT ACCOUNTS.xlsx", "FY25")])
def test_an_explicit_period_cue_in_a_name_is_a_stated_period(name, label):
    got = PER.from_text(name, "", 4)
    assert got is not None and got["basis"] == "name"
    if label:
        assert got["label"] == label


def test_an_old_version_is_not_demoted_when_the_question_has_no_cue():
    """DELIBERATE-BREAK: the cue gate removed - 'what is the plan' put the new version first."""
    assert _order([_p("old", 5.0), _p("new", 4.9)], "what is the plan") == (["old", "new"], 0)
    assert _order([_p("old", 5.0), _p("new", 4.9)], "what does the document say about hiring") == (
        ["old", "new"], 0)
    # a version / recency cue does it
    assert _order([_p("old", 5.0), _p("new", 4.9)], "what does the latest plan say")[0] == ["new", "old"]
    assert _order([_p("old", 5.0), _p("new", 4.9)], "which version of the plan is in force")[0] == [
        "new", "old"]


@pytest.mark.parametrize("q", ["what is the current ratio", "current assets at year end",
                               "show current liabilities", "the current account balance"])
def test_current_ratio_and_current_assets_are_not_a_latest_cue(q):
    """DELIBERATE-BREAK: `_RECENT` back to bare 'current'."""
    assert not DLR.wants_latest(q)
    assert _order([_p("old", 5.0), _p("new", 4.9)], q) == (["old", "new"], 0)


@pytest.mark.parametrize("q", ["what is the current version", "who currently owns this",
                               "the current edition of the handbook", "latest board pack",
                               "most recent report"])
def test_real_recency_cues_still_count(q):
    assert DLR.wants_latest(q)


def test_the_only_relevant_passage_in_an_older_version_is_still_returned():
    """Only the old version holds the answer: a one-passage set is untouched, and a cue that moves
    the newer version ahead widens the cut by the number pushed past it."""
    only = [_p("old", 5.0)]
    assert DLR.prefer(only, lambda p: _nodes().get(p["doc_id"]), "latest plan", 4, True, _cmp) == (
        only, 0)
    ranked = [_p("old", 5.0), _p("new", 4.9)]
    out, moved, extra = DLR.prefer_k(ranked, lambda p: _nodes().get(p["doc_id"]), "latest plan",
                                     4, True, _cmp, top_k=1)
    assert [p["doc_id"] for p in out] == ["new", "old"] and moved == 2
    assert extra == 1            # the cut becomes top_k + 1: the old passage is not pushed out
    assert sorted(p["doc_id"] for p in out) == ["new", "old"]         # a permutation, nothing added


def test_a_band_across_the_cut_never_loses_a_passage_the_ranker_returned():
    ranked = [_p("x", 9.0), _p("old", 5.0), _p("q3", 4.9), _p("new", 4.8)]
    out, _m, extra = DLR.prefer_k(ranked, lambda p: _nodes().get(p["doc_id"]), "latest plan", 4,
                                  True, _cmp, top_k=2)
    keep = {p["doc_id"] for p in ranked[:2]}
    assert keep <= {p["doc_id"] for p in out[:2 + extra]}
    # no cue: nothing moved, nothing widened
    out, moved, extra = DLR.prefer_k(ranked, lambda p: _nodes().get(p["doc_id"]), "plan", 4, True,
                                     _cmp, top_k=2)
    assert (moved, extra) == (0, 0) and out == ranked


# ── FIX ROUND 1: the cheap minors ───────────────────────────────────────────────────────────

def test_a_generic_word_is_dropped_on_a_small_memory_too(raw):
    """DELIBERATE-BREAK: SPREAD_MIN_DOCS back to 8 - a 'product' named in 6 of 30 titles kept its
    covers edge on a small memory."""
    s = raw
    junk = _ent(s, "product", "Platform")
    real = _ent(s, "product", "Kestrelon")
    for i in range(30):
        _doc(s, f"Note {i:02d}.md")
    for i in range(6):
        _mention(s, f"Note {i:02d}.md", junk, 0, 2)
    for i in range(10, 13):
        _mention(s, f"Note {i:02d}.md", real, 0, 2)
    got = _covers(s)
    assert not any(ent == junk for (_d, ent) in got)
    assert sum(1 for (_d, ent) in got if ent == real) == 3


def test_list_documents_carries_the_layer_only_when_asked(conf):
    S = conf
    S.ingest_document("Harbor Plan v1.md", "# Plan\n\nAs at March 2025\n\nOne.", source="Harbor Plan v1.md")
    S.ingest_document("Harbor Plan v2.md", "# Plan\n\nAs at March 2026\n\nTwo.", source="Harbor Plan v2.md")
    assert all("layer" not in d for d in S.list_documents()["documents"])
    assert all(d["layer"] for d in S.list_documents(include_layer=True)["documents"])
    # a layer filter carries it too: the caller is already asking about the layer
    assert all(d["layer"] for d in S.list_documents(latest_only=True)["documents"])


def test_the_covering_filter_reads_the_covered_entities_not_the_whole_entity_table(raw):
    """DELIBERATE-BREAK: resolve over `SELECT ... FROM entity` - a full scan per filter call."""
    from canongraph.doclayer import service as DLS
    s = raw
    for i in range(40):
        _ent(s, "product", f"Unrelated {i}")
    ent = _ent(s, "product", "Kestrelon")
    _doc(s, "Plan.md")
    _mention(s, "Plan.md", ent, 0, 2)
    DLF.layer(s)
    seen = []
    real = s.query

    def spy(sql, params=()):
        seen.append(sql)
        return real(sql, params)
    s.query = spy
    try:
        keep = DLS.select(s, covering="Kestrelon")
    finally:
        s.query = real
    assert keep == {"Plan.md"}
    scans = [q for q in seen if "FROM entity" in q and "WHERE" not in q.upper()]
    assert not scans, scans


def test_a_patched_snapshot_refreshes_document_props_and_layer_edges(raw):
    """DELIBERATE-BREAK: the doc-layer refresh removed from `_view_apply_changes` - a person's
    split kept its supersedes edge and a new cover never appeared until the full rebuild."""
    from canongraph import viewer
    import canongraph.server as Srv
    s = raw
    ent = _ent(s, "product", "Kestrelon")
    _doc(s, "Plan v1.md")
    _doc(s, "Plan v2.md")
    base = viewer.graph_base(s, annotate_store=s)
    vb = {"graph_base": base, "head": 0}
    assert any(e["kind"] == "supersedes" for e in base["edges"])
    assert not any(e.get("covers") for e in base["edges"])
    s.append_event("family_override", {"actor": "person", "op": "split",
                                       "doc_ids": ["Plan v1.md", "Plan v2.md"]})
    s.apply_incremental()
    _mention(s, "Plan v2.md", ent, 0, 2)
    out = Srv._view_apply_changes(vb, s, {"entity_ids": []}, head=99)
    g = out["graph_base"]
    assert not any(e["kind"] == "supersedes" for e in g["edges"])
    assert any(e["from"] == "doc::Plan v2.md" and e["to"] == ent and e.get("covers") for e in g["edges"])
    assert "version" not in g["nodes"]["doc::Plan v2.md"]["props"]
    assert g["nodes"]["doc::Plan v2.md"]["degree"] >= 1 and g["nodes"]["doc::Plan v1.md"]["degree"] == 0
    assert g["counts"]["supersedes"] == 0 and g["counts"]["covers"] == 1
    # the base the patch started from is untouched (it is shared with other readers)
    assert any(e["kind"] == "supersedes" for e in base["edges"])
