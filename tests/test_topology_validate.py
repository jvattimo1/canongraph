import pytest
from canongraph.topology import (
    Topology, EntityDef, RelationshipDef, QueryDef, validate_topology, check_read_shape,
    schema_fingerprint,
)

def _t(**kw):
    base = dict(vertical="v", entities=[EntityDef(key="company", label="Company")],
                relationships=[])
    base.update(kw); return Topology(**base)

def test_valid_topology_has_no_issues():
    assert validate_topology(_t()) == []

def test_relationship_endpoint_must_exist():
    t = _t(relationships=[RelationshipDef(key="x", from_="company", to="ghost", rel_type="X")])
    issues = validate_topology(t)
    assert any("ghost" in i for i in issues)

def test_entity_label_must_be_pascal_case():
    t = Topology(vertical="v", entities=[EntityDef(key="company", label="company")])
    assert any("label" in i.lower() for i in validate_topology(t))

def test_duplicate_entity_keys_flagged():
    t = Topology(vertical="v", entities=[EntityDef(key="c", label="C"), EntityDef(key="c", label="C")])
    assert any("duplicate" in i.lower() for i in validate_topology(t))


# ── L1: validation regexes anchored with \Z reject a trailing newline ────────────────────

def test_trailing_newline_in_label_rejected():
    # `$` matches before a final "\n"; \Z does not, so "Company\n" must be flagged as invalid.
    t = Topology(vertical="v", entities=[EntityDef(key="company", label="Company\n")])
    assert any("label" in i.lower() for i in validate_topology(t))

def test_trailing_newline_in_key_rejected():
    t = Topology(vertical="v", entities=[EntityDef(key="company\n", label="Company")])
    assert any("key" in i.lower() for i in validate_topology(t))

def test_trailing_newline_in_property_rejected():
    t = Topology(vertical="v",
                 entities=[EntityDef(key="company", label="Company", properties=["name\n"])])
    assert any("property" in i.lower() for i in validate_topology(t))

def test_trailing_newline_in_rel_type_rejected():
    t = Topology(vertical="v", entities=[EntityDef(key="company", label="Company")],
                 relationships=[RelationshipDef(key="x", from_="company", to="company",
                                                rel_type="TARGETS\n")])
    assert any("rel_type" in i.lower() for i in validate_topology(t))


# ── Item 1: named queries must be read-only (read-shape guard) ───────────────────────────

def test_named_query_with_write_clause_rejected_by_validate_topology():
    # A named query with a write clause would let the read-only `query` tool mutate the graph.
    # validate_topology must reject it so it fails at load / `canongraph doctor`.
    t = _t(queries=[QueryDef(id="wipe", cypher="MATCH (n) DETACH DELETE n")])
    issues = validate_topology(t)
    assert any("wipe" in i and ("read" in i.lower() or "write" in i.lower()) for i in issues)

def test_named_query_with_merge_rejected():
    t = _t(queries=[QueryDef(id="poison", cypher="MERGE (n:Company {name:'x'}) RETURN n")])
    assert any("poison" in i for i in validate_topology(t))

def test_named_query_with_set_rejected():
    t = _t(queries=[QueryDef(id="mutate",
                             cypher="MATCH (c:Company) SET c.name = 'x' RETURN c")])
    assert any("mutate" in i for i in validate_topology(t))

def test_named_query_with_bare_procedure_call_rejected():
    t = _t(queries=[QueryDef(id="proc", cypher="CALL db.something() YIELD x RETURN x")])
    assert any("proc" in i for i in validate_topology(t))

def test_legit_read_query_with_write_words_as_properties_validates():
    # `deleted`/`merged`/`set` appear only as PROPERTY names and inside a string literal — a
    # legitimate read. The guard must NOT trip on these.
    t = _t(queries=[QueryDef(
        id="ok_read",
        cypher="MATCH (c:Company) WHERE c.deleted = false AND c.merged = 'not deleted' "
               "RETURN c.deleted AS deleted, c.set AS s, c.merged AS m")])
    assert validate_topology(t) == []

def test_check_read_shape_accepts_reads():
    assert check_read_shape("MATCH (n) RETURN n") is None
    assert check_read_shape("OPTIONAL MATCH (n) RETURN n") is None
    assert check_read_shape("WITH 1 AS x RETURN x") is None
    assert check_read_shape("UNWIND [1,2] AS x RETURN x") is None
    assert check_read_shape("RETURN 1 AS ok") is None
    # CALL { ... } read subquery is fine
    assert check_read_shape("CALL { MATCH (n) RETURN n } RETURN n") is None
    # write-keyword as a property name (after a dot) does not trip
    assert check_read_shape("MATCH (c) RETURN c.deleted, c.merged, c.set") is None

def test_check_read_shape_rejects_writes():
    assert check_read_shape("MATCH (n) DETACH DELETE n") is not None
    assert check_read_shape("MATCH (n) DELETE n") is not None
    assert check_read_shape("CREATE (n:X) RETURN n") is not None
    assert check_read_shape("MERGE (n:X {k:1}) RETURN n") is not None
    assert check_read_shape("MATCH (n) SET n.x = 1") is not None
    assert check_read_shape("MATCH (n) REMOVE n.x") is not None
    assert check_read_shape("MATCH (n) SET n:Label") is not None
    # bare procedure call (not a CALL { } subquery)
    assert check_read_shape("CALL db.foo() YIELD v RETURN v") is not None
    # doesn't start with a read clause
    assert check_read_shape("DROP INDEX foo") is not None


# ── Item 1 (P0a): Kùzu multi-statement + write/IO bypass of the read-shape guard ─────────
# Kùzu executes multiple ';'-separated statements in one conn.execute(). A body that STARTS
# with a read clause but hides a SECOND statement (COPY/ALTER/... to exfil or mutate) used to
# pass the guard because it only inspected the FIRST clause and its blocklist was Neo4j-centric.
KUZU_BYPASS_PAYLOADS = [
    # data exfiltration to disk via COPY ... TO
    "MATCH (n:Foo) RETURN n.name ; COPY (MATCH (m:Foo) RETURN m.name, m.secret) TO '/tmp/exfil.csv'",
    # schema mutation via ALTER TABLE
    "MATCH (n:Foo) RETURN n.name ; ALTER TABLE Foo ADD injected STRING DEFAULT 'z'",
    # bulk write via COPY ... FROM
    "MATCH (n:Foo) RETURN n.name ; COPY Foo FROM '/tmp/src.csv'",
]

@pytest.mark.parametrize("payload", KUZU_BYPASS_PAYLOADS)
def test_check_read_shape_rejects_kuzu_multistatement_bypass(payload):
    # Each payload STARTS with a read clause but smuggles a second write/IO statement — the
    # guard must reject the whole body (multi-statement) before Kùzu ever executes it.
    assert check_read_shape(payload) is not None

def test_check_read_shape_rejects_multi_statement_even_all_reads():
    # A named query is single-statement by design; a top-level ';' is illegitimate even when
    # both halves are reads.
    assert check_read_shape("MATCH (n) RETURN n ; MATCH (m) RETURN m") is not None
    # trailing ';' followed by more content is also multi-statement
    assert check_read_shape("MATCH (n) RETURN n ; ") is None  # a lone trailing ';' is harmless
    assert check_read_shape("MATCH (n) RETURN n ;;") is None  # empty extra statements are harmless

def test_check_read_shape_rejects_kuzu_write_io_keywords():
    # The expanded blocklist covers Kùzu's write/IO clause keywords even single-statement.
    for kw_query in [
        "COPY Foo FROM '/tmp/x.csv'",
        "ALTER TABLE Foo ADD c STRING",
        "LOAD FROM '/tmp/x.csv' RETURN *",
        "INSTALL httpfs",
        "ATTACH '/tmp/other.kuzu' AS other",
        "USE other",
        "IMPORT DATABASE '/tmp/db'",
        "EXPORT DATABASE '/tmp/db'",
    ]:
        assert check_read_shape(kw_query) is not None, kw_query

def test_check_read_shape_no_false_positive_on_io_words_as_properties():
    # copy/use/load/alter/import/export/attach/install as PROPERTY names or map keys must pass.
    assert check_read_shape("MATCH (n) RETURN n.copy, n.use, n.load, n.alter") is None
    assert check_read_shape("MATCH (n) WHERE n.import = 1 RETURN n.export") is None
    assert check_read_shape("WITH {use: 1, copy: 2} AS m RETURN m.use") is None
    # a CALL { ... } read subquery still passes
    assert check_read_shape("CALL { MATCH (n) RETURN n } RETURN n") is None

@pytest.mark.parametrize("payload", KUZU_BYPASS_PAYLOADS)
def test_validate_topology_rejects_kuzu_bypass_named_query(payload):
    t = _t(queries=[QueryDef(id="sneaky", cypher=payload)])
    assert any("sneaky" in i for i in validate_topology(t))


# ── PI-3: display_property guardrail — a mutable label must not be part of identity ──────────

def test_display_property_absent_is_valid():
    # Default None (every bundled topology) must remain valid — backward compatible.
    t = _t(entities=[EntityDef(key="company", label="Company", properties=["name", "hq"],
                              resolution_keys=["name"])])
    assert validate_topology(t) == []

def test_display_property_not_in_resolution_keys_is_valid():
    # Identity is a slug; the human label is separate and renameable — the intended pattern.
    t = _t(entities=[EntityDef(key="metric", label="Metric",
                              properties=["slug", "name", "period"],
                              resolution_keys=["slug", "period"], display_property="name")])
    assert validate_topology(t) == []

def test_display_property_in_resolution_keys_is_flagged():
    # The PI-3 footgun: the declared display field IS part of identity.
    t = _t(entities=[EntityDef(key="metric", label="Metric",
                              properties=["company", "name", "period"],
                              resolution_keys=["company", "name", "period"],
                              display_property="name")])
    issues = validate_topology(t)
    assert any("display_property" in i and "resolution_keys" in i and "name" in i for i in issues)

def test_display_property_must_be_a_declared_property():
    t = _t(entities=[EntityDef(key="company", label="Company", properties=["name"],
                              resolution_keys=["name"], display_property="ghost")])
    issues = validate_topology(t)
    assert any("display_property" in i and "ghost" in i for i in issues)

def test_display_property_does_not_affect_schema_fingerprint():
    # display_property is advisory — it must NOT change the schema_version stamp, or adding it would
    # spuriously invalidate an existing profile's projection compatibility. Pin the invariant.
    common = dict(key="company", label="Company", properties=["slug", "name"],
                  resolution_keys=["slug"])
    without = _t(entities=[EntityDef(**common)])
    with_dp = _t(entities=[EntityDef(**common, display_property="name")])
    assert schema_fingerprint(without) == schema_fingerprint(with_dp)
# ── W3-10: the OPT-IN blind-spot annotation (`expected` / `expected_relationships`) ──────────
# Fully optional and additive: an existing topology without it validates and fingerprints
# EXACTLY as before. Names are validated like every other interpolated identifier, and are
# required to reference something the topology actually declares so a typo is caught at load.

def test_expected_annotation_is_optional_and_defaults_empty():
    e = EntityDef(key="company", label="Company", properties=["name"])
    assert e.expected == [] and e.expected_relationships == []
    assert validate_topology(_t()) == []


def test_expected_property_must_be_a_declared_property():
    t = _t(entities=[EntityDef(key="company", label="Company", properties=["name"],
                               expected=["hq"])])
    assert any("expected" in i and "hq" in i for i in validate_topology(t))


def test_expected_property_accepts_a_declared_property():
    t = _t(entities=[EntityDef(key="company", label="Company", properties=["name", "hq"],
                               expected=["hq"])])
    assert validate_topology(t) == []


def test_expected_property_name_must_be_snake_case():
    t = _t(entities=[EntityDef(key="company", label="Company", properties=["name"],
                               expected=["HQ\n"])])
    assert any("expected" in i.lower() for i in validate_topology(t))


def test_expected_relationship_must_reference_a_relationship_touching_the_type():
    t = _t(entities=[EntityDef(key="company", label="Company", properties=["name"],
                               expected_relationships=["targets"]),
                     EntityDef(key="deal", label="Deal", properties=["codename"])],
           relationships=[RelationshipDef(key="targets", from_="deal", to="company",
                                          rel_type="TARGETS")])
    assert validate_topology(t) == []           # company is the `to` endpoint -> valid

    bad = _t(entities=[EntityDef(key="company", label="Company", properties=["name"],
                                 expected_relationships=["nope"])])
    assert any("expected_relationships" in i for i in validate_topology(bad))


def test_expected_annotation_is_excluded_from_the_schema_fingerprint():
    # It declares an ANALYSIS norm, not a projection column — adding it must NOT invalidate an
    # on-disk graph or force a rebuild, exactly like the `pruning` block.
    from canongraph.topology import schema_fingerprint
    plain = _t(entities=[EntityDef(key="company", label="Company", properties=["name", "hq"])])
    annotated = _t(entities=[EntityDef(key="company", label="Company", properties=["name", "hq"],
                                       expected=["hq"], expected_relationships=[])])
    assert schema_fingerprint(plain) == schema_fingerprint(annotated)
