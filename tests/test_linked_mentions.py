"""Linked mentions (Phase 3a, deliverable 1): every chunk knows which known entities its words name.

Measured on a real memory before this: agent-written facts carry no evidence and uploaded files no
links, so every `search` passage came back with `mentions: []`. The linker (canongraph/linker.py)
closes that deterministically — no model — and these tests drive it through the real server path:
ingest, write facts the way an agent does, search, rebuild, compare.
"""
import pytest

from canongraph import linker


# ── the pure linker ──────────────────────────────────────────────────────────────────────────

def _dict(*entries):
    return linker.build_dictionary(entries)


def test_longest_match_wins_and_consumes_its_tokens():
    d = _dict(("o:1", "organization", "Ridgeline"), ("o:2", "organization", "Ridgeline Analytics"),
              ("t:1", "topic", "Analytics"))
    ms = linker.link_chunk("Ridgeline Analytics owns it; analytics is a topic.", d)
    assert [(m.surface, m.entity_ids) for m in ms] == [
        ("Ridgeline Analytics", ("o:2",)), ("analytics", ("t:1",))]


def test_word_boundaries_case_and_unicode_are_folded():
    d = _dict(("p:1", "project", "Aspen"), ("o:1", "organization", "Café Noir"))
    assert linker.link_chunk("Aspendale is not a match.", d) == []
    ms = linker.link_chunk("ASPEN met CAFÉ NOIR? no — Café Noir.", d)
    assert [m.surface for m in ms] == ["ASPEN", "Café Noir"]
    # offsets are into the ORIGINAL text
    text = "  the aspen  project"
    (m,) = linker.link_chunk(text, d)
    assert text[m.start:m.end] == "aspen"


@pytest.mark.parametrize("form", ["AI", "HR", "2024", "4471", "The Company", "it", "", None, 7])
def test_unlinkable_forms_are_never_surface_forms(form):
    """DELIBERATE-BREAK (applied, failed, restored): dropping the stopword rule — "The Company"
    became a form and linked every sentence containing "the company"."""
    d = _dict(("x:1", "organization", form))
    assert len(d) == 0


def test_an_ambiguous_form_links_nothing_but_still_consumes_its_span():
    """The decision (linker module docstring): a stored mention is a seed the graph arm expands
    from, so an ambiguous name is skipped rather than guessed. It must still consume its span so a
    shorter unambiguous form inside it cannot link by accident.

    DELIBERATE-BREAK (applied, failed, restored): link_chunk keeping ambiguous matches — "Aspen"
    linked both the project and the organization."""
    d = _dict(("p:1", "project", "Aspen"), ("o:1", "organization", "Aspen"),
              ("x:1", "organization", "Aspen Labs"), ("x:2", "project", "Aspen Labs"),
              ("t:1", "topic", "Labs"))
    assert linker.link_chunk("Aspen shipped. Aspen Labs too.", d) == []
    q = linker.link_query("Aspen", d)
    assert q and q[0].entity_ids == ("o:1", "p:1")


# ── through the engine ───────────────────────────────────────────────────────────────────────

@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES", "CG_GRAPH_PRIOR_W", "CG_GRAPH_ARM"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as srv
    from canongraph import profile as P
    P.create_profile("linked", topology_src="canongraph/default_topology.yaml")
    P.set_active_profile("linked")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def _ent(etype, name, **props):
    return {"kind": "entity", "entity_type": etype, "entity_key": name,
            "payload": {"properties": {"name": name, **props}}}


def _linked(S):
    return sorted(tuple(r.values()) for r in S._store().query(
        "SELECT chunk_id, entity_id, doc_id, char_start, char_end FROM mention "
        "WHERE source='linked' ORDER BY chunk_id, entity_id"))


def _eid(S, etype, name):
    return S._store().find_endpoint_id(etype, name)


def test_agent_written_facts_light_up_uploaded_passages(S, tmp_path):
    """THE bug: a fact with no evidence and a file with no links — the passage used to report
    `mentions: []`. Now the passage names the entity, with the span and the source.

    DELIBERATE-BREAK (applied, failed, restored): Projector._refresh_linked made a no-op —
    mentions were [] again, exactly the measured symptom."""
    S.ingest([_ent("person", "Dana Reyes"), _ent("project", "Project Bluefin")])
    p = tmp_path / "kickoff.md"
    p.write_text("Kickoff. Dana Reyes leads Project Bluefin from the Denver office.")
    S.ingest_file(str(p))
    (hit,) = S.search("who leads Bluefin", top_k=1)["passages"]
    names = {m["name"]: m for m in hit["mentions"]}
    assert set(names) == {"Dana Reyes", "Project Bluefin"}
    assert names["Dana Reyes"]["source"] == "linked"
    body = S.get_document(hit["doc_id"])["text"]
    row = S._store().query("SELECT char_start, char_end FROM mention WHERE source='linked' "
                           "AND entity_id=%s", (_eid(S, "person", "Dana Reyes"),))[0]
    assert body[row["char_start"]:row["char_end"]] == "Dana Reyes"


def test_an_entity_asserted_after_the_document_links_it_incrementally(S, tmp_path):
    """Maintenance follows ENTITY changes too, not only document changes: the document is not
    touched when the entity arrives, yet its chunk must now name it.

    DELIBERATE-BREAK (applied, failed, restored): Projector._refresh_linked ignoring entity_ids —
    the late entity never linked until a full rebuild."""
    S.ingest_document("memo", "Northwind Labs signed the lease in Oslo.", source="memo")
    assert _linked(S) == []
    S.ingest([_ent("organization", "Northwind Labs")])
    assert [r[1] for r in _linked(S)] == [_eid(S, "organization", "Northwind Labs")]


def test_an_alias_is_a_surface_form(S):
    """Identifiers are stored as "<key>=<value>"; the alias's VALUE must be the form, or an alias
    never links ("Northwind signed" for Northwind Labs).

    DELIBERATE-BREAK (applied, failed, restored): link_surface_forms emitting the raw source_id
    ("name=northwind") — no linked row."""
    S.ingest([_ent("organization", "Northwind Labs")])
    S.alias("organization", "Northwind Labs", "Northwind")
    S.ingest_document("memo", "Northwind signed the lease in Oslo.", source="memo")
    assert [r[1] for r in _linked(S)] == [_eid(S, "organization", "Northwind Labs")]
    assert "name=northwind" not in {f for _e, _t, f in S._store().link_surface_forms()}


def test_a_second_entity_with_the_same_name_makes_it_ambiguous_and_unlinked(S):
    S.ingest([_ent("project", "Aspen")])
    S.ingest_document("n1", "Aspen shipped on time. Cedar did not.", source="n1")
    assert [r[1] for r in _linked(S)] == [_eid(S, "project", "Aspen")]
    # a second entity claiming the same surface form makes it ambiguous -> no stored link
    S.ingest([_ent("organization", "Aspen")])
    assert _linked(S) == []


def test_incremental_linking_equals_a_rebuild_from_the_log(S, tmp_path):
    """Replay determinism: the rows the incremental path wrote, batch by batch, are exactly what a
    rebuild from the log derives in one pass.

    DELIBERATE-BREAK (applied, failed, restored): linked_docs_for_entities returning only documents
    that already had rows — the late-arriving entity's link existed after the rebuild but not
    live, and this comparison failed."""
    S.ingest_document("a", "Priya Raghavan reviewed Project Bluefin for Northwind Labs.", source="a")
    S.ingest([_ent("person", "Priya Raghavan")])
    S.ingest_document("b", "Northwind Labs owns Project Cedar. Priya Raghavan agreed.", source="b")
    S.ingest([_ent("organization", "Northwind Labs"), _ent("project", "Project Cedar")])
    S.ingest([_ent("project", "Project Bluefin")])
    live = _linked(S)
    assert len(live) == 6
    store = S._store()
    with store.write_lock():
        S._projector().rebuild_from_log(floor=S._demote_floor())
    assert _linked(S) == live


def test_an_existing_memory_gains_linked_mentions_on_first_open(S, tmp_path):
    """v17 zeroes the projection watermark, so the existing catch-up path rebuilds on open.
    Simulated here by deleting the linked rows and re-running exactly that migration step."""
    S.ingest([_ent("organization", "Ridgeline Analytics")])
    S.ingest_document("hq", "Ridgeline Analytics is headquartered in Denver.", source="hq")
    before = _linked(S)
    assert before
    store = S._store()
    store._replace_mentions(None, [], source="linked")
    store.query("SELECT 1")
    with store._transaction():
        store._conn.execute("UPDATE projection_state SET last_projected_event_id = 0 WHERE id = 1")
    S._reset_backend()
    S._backend()                                  # open -> _catch_up_projection
    assert _linked(S) == before


def test_the_log_alone_reproduces_every_chunk_level_mention(S, tmp_path):
    """Replay determinism against an EMPTY database: carry only the event log to a fresh store,
    replay, derive — the evidence AND linked mention rows equal the live ones byte for byte. (The
    'link' rows are the graph store's; they are covered by the rebuild test in test_mentions.py.)"""
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    from canongraph.topology import load_topology
    S.ingest([_ent("person", "Dana Reyes"), _ent("organization", "Ridgeline Analytics")])
    S.ingest_document("a", "Dana Reyes joined Ridgeline Analytics. Aspen shipped.", source="a")
    p = S.search("Dana Reyes joined", top_k=1)["passages"][0]
    r = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "project",
                          "properties": {"name": "Aspen"}},
                  evidence=[{"chunk_id": p["chunk_id"], "doc_id": "a",
                             "char_start": p["char_start"] + p["text"].index("Aspen"),
                             "char_end": p["char_start"] + p["text"].index("Aspen") + 5}])
    S.accept_proposal(r["proposal_id"], actor="joe")
    live = S._store()
    want = sorted(tuple(x.values()) for x in live.query(
        "SELECT chunk_id, entity_id, doc_id, char_start, char_end, source FROM mention "
        "WHERE source IN ('evidence', 'linked')"))
    assert {w[-1] for w in want} == {"evidence", "linked"}
    t = load_topology("canongraph/default_topology.yaml")
    fresh = SqliteLogStore(str(tmp_path / "fresh.sqlite"), resolution=t.resolution_map(),
                           entity_types=[e.key for e in t.entities],
                           relationships={r.key: (r.from_, r.to) for r in t.relationships},
                           personal_names=t.personal_name_map())
    fresh.init_schema()
    rows = live._conn.execute(
        "SELECT event_id, ts, kind, entity_type, entity_key, payload, source, confidence, "
        "verified, idem_key FROM event_log ORDER BY event_id").fetchall()
    with fresh._transaction():
        fresh._conn.executemany(
            "INSERT INTO event_log (event_id, ts, kind, entity_type, entity_key, payload, source, "
            "confidence, verified, idem_key) VALUES (?,?,?,?,?,?,?,?,?,?)",
            [tuple(x) for x in rows])
    fresh.replay()
    got = sorted(fresh.mention_rows(None) + fresh.linked_mention_rows(None))
    fresh.close()
    assert got == want
