"""cg54 Code Mode — ONE registry: run_script bindings call the very functions the MCP read tools
run, the generated TypeScript matches their signatures, and a script reads only the active memory.

Fictional memory: a transition-services (TSA) schedule as a CSV, plus two short notes.
"""
import inspect
import json
import os
import shutil
import subprocess

import pytest

pytest.importorskip("quickjs")

TSA_CSV = ("Service,Provider,Monthly fee,Duration months,Function\n"
           "Payroll processing,Orvana Shared Services,\"$42,000\",12,Finance\n"
           "IT helpdesk,Orvana Shared Services,18000,9,IT\n"
           "Treasury operations,Keltrin Partners,9500,6,Finance\n"
           "ERP hosting,Keltrin Partners,61000,18,IT\n"
           "Benefits administration,Orvana Shared Services,7200,12,HR\n"
           "Network operations,Dovecrest Systems,23500,9,IT\n")
NOTE_A = ("Project Falcon - Banker note, March 2026\n\n"
          "Daniel Ruvo of Brindle Capital sent us Project Falcon, a logistics software company. "
          "Revenue is $14.2M in FY2025. We passed due to customer concentration.")
NOTE_B = ("Project Heron - Banker note, April 2026\n\n"
          "Priya Talvane of Brindle Capital sent us Project Heron, a dental services platform. "
          "We passed because the valuation was too high.")


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("CG_TOPOLOGY", "topologies/universal.yaml")
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_READ_ONLY", "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_MCP_TOOLS"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    S._reset_backend()
    (tmp_path / "tsa_schedule.csv").write_text(TSA_CSV)
    S.ingest_file(str(tmp_path / "tsa_schedule.csv"))
    S.ingest_document("falcon-note.md", NOTE_A, source="falcon-note.md")
    S.ingest_document("heron-note.md", NOTE_B, source="heron-note.md")
    S.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Brindle Capital",
               "payload": {"properties": {"name": "Brindle Capital"}}}])
    yield S
    S._reset_backend()


def script(S, code):
    out = S.run_script(code)
    assert "error" not in out, out
    return out


VOLATILE = ("token_savings", "generated_at", "timings", "elapsed_ms", "run_id")


def _norm(x):
    """JSON round-trip with clock/session counters removed (they differ between two calls)."""
    def strip(o):
        if isinstance(o, dict):
            return {k: strip(v) for k, v in o.items() if k not in VOLATILE}
        if isinstance(o, list):
            return [strip(v) for v in o]
        return o
    return strip(json.loads(json.dumps(x, default=str)))


# ── the registry IS the read surface ─────────────────────────────────────────────────────────

def test_every_read_tool_is_declared_once_in_the_registry():
    import canongraph.server as S
    from canongraph.codemode import registry as R
    for name, t in R.REGISTRY.items():
        assert getattr(S, "cg_help" if name == "help" else name) is t.fn, name
    # every binding is a registered read verb, and only list_profiles (other memories) is not one
    assert set(R.REGISTRY) - set(R.bindings()) == {"list_profiles"}
    assert len(R.REGISTRY) == 33    # + names (e2); + overview (cg199); the 22 of cg54 + figures sql grep recipes recipe help (cg74) + read (cg111)


@pytest.mark.parametrize("name,args", [
    ("search", {"query": "why did we pass on Project Falcon", "top_k": 3}),
    ("tables", {"op": "list"}),
    ("list_documents", {}),
    ("get_document", {"doc_id": "heron-note.md"}),
    ("resolve", {"name": "Brindle Capital", "entity_type": "organization"}),
    ("describe_entity", {"id_or_name": "Brindle Capital"}),
    ("neighbors", {"id_or_name": "Brindle Capital"}),
    ("get_topology", {}),
    ("query", {}),
    ("what_changed", {}),
    ("list_calls", {}),
    ("contradictions", {}),
    ("observations", {"subject": "Brindle Capital"}),
])
def test_a_binding_returns_exactly_what_the_tool_returns(mem, name, args):
    S = mem
    direct = getattr(S, name)(**args)
    out = script(S, f"return await cg.{name}({json.dumps(args)})")
    assert _norm(out["result"]) == _norm(direct)


def test_declared_result_keys_are_really_returned(mem):
    """The TypeScript result types promise these keys; the real outputs must carry them."""
    from canongraph.codemode import registry as R
    S = mem
    calls = {"search": {"query": "Project Falcon"}, "resolve": {"name": "Brindle Capital",
                                                                  "entity_type": "organization"},
             "what_changed": {}, "list_calls": {}, "contradictions": {}, "gaps": {},
             "list_documents": {}, "get_topology": {}, "memory_status": {},
             "describe_entity": {"id_or_name": "Brindle Capital"},
             "neighbors": {"id_or_name": "Brindle Capital"},
             "get_document": {"doc_id": "falcon-note.md"}}
    checked = 0
    for name, t in R.REGISTRY.items():
        if not t.result_keys:
            continue
        assert name in calls, f"{name} declares result_keys but this test does not call it"
        out = t.call(calls[name])
        missing = [k for k in t.result_keys if k not in out]
        assert not missing, (name, missing)
        checked += 1
    assert checked >= 10


# ── privacy: the active memory only ──────────────────────────────────────────────────────────

def test_a_script_cannot_name_another_memory(mem):
    out = mem.run_script("return await cg.search({query: 'Falcon', profile: 'other'})")
    assert "unknown option" in out["error"]["message"] and "profile" in out["error"]["message"]
    out = mem.run_script("return typeof cg.list_profiles")
    assert out["result"] == "undefined"


def test_memory_status_binding_drops_the_list_of_other_memories(mem):
    assert "memories" in mem.memory_status()
    out = script(mem, "return Object.keys(await cg.memory_status({}))")
    assert "memories" not in out["result"] and "ready" in out["result"]


def test_writes_are_not_bindings(mem):
    out = script(mem, "return Object.keys(cg)")
    from canongraph.server import _WRITE_TOOLS
    assert not ({fn.__name__ for fn, _ in _WRITE_TOOLS} & set(out["result"]))


# ── run_script end to end ────────────────────────────────────────────────────────────────────

def test_a_count_and_a_total_come_back_as_one_small_answer(mem):
    code = """
const t = (await cg.tables({op: 'list', query: 'tsa provider fee'})).tables[0];
const agg = await cg.tables({op: 'aggregate', table: t.table, group_by: ['Provider'],
                             metrics: ['sum:Monthly fee', 'count']});
const rows = agg.rows.map(r => ({provider: r.values[0], monthly: r.values[1], services: r.values[2]}));
rows.sort((a, b) => b.monthly - a.monthly);
return {top: rows[0], providers: rows.length, doc: t.doc_id};
"""
    out = script(mem, code)
    assert out["result"] == {"top": {"provider": "Keltrin Partners", "monthly": 70500,
                                     "services": 2},
                             "providers": 3, "doc": "tsa_schedule.csv"}
    assert out["citations_scope"] == "used"
    assert {"doc_id": "tsa_schedule.csv"} in [{k: v for k, v in c.items() if k == "doc_id"}
                                               for c in out["citations"]]
    assert out["calls"] == 2 and len(json.dumps(out)) < 1500


def test_a_bare_count_cites_what_was_read(mem):
    out = script(mem, "const r = await cg.search({query: 'Brindle Capital sent us', top_k: 5});"
                      "return r.passages.filter(p => p.text.includes('passed')).length")
    assert out["result"] == 2
    assert out["citations_scope"] == "read"
    assert {"falcon-note.md", "heron-note.md"} <= {c["doc_id"] for c in out["citations"]}


def test_an_error_names_the_line_and_its_source(mem):
    out = mem.run_script("const r = await cg.search({query: 'x'});\nreturn r.passages[0].nope.deeper")
    assert out["error"]["kind"] == "TypeError" and out["error"]["line"] == 2
    assert out["error"]["source_line"].startswith("return r.passages")


def test_an_oversized_result_is_truncated_with_a_note(mem, monkeypatch):
    monkeypatch.setenv("CG_CODEMODE_MAX_RESULT_CHARS", "200")
    out = mem.run_script("return {rows: Array.from({length: 400}, (_, i) => ({i, name: 'row ' + i}))}")
    assert out["truncated"] is True and out["result"] is None
    assert len(out["result_preview"]) <= 1500 and len(json.dumps(out)) < 3000
    assert out["result_shape"] == {"rows": ["400 items", {"i": "int", "name": "string"}]}


# ── the TypeScript declarations are generated from the signatures ────────────────────────────

def test_dts_declares_every_binding_and_parameter_and_never_profile():
    from canongraph.codemode import dts, registry as R
    text = dts.generate()
    for name, t in R.bindings().items():
        assert f"  {name}(" in text, name
        for p in t.binding_params():
            assert f"{p.name}?:" in text or f"{p.name}:" in text, (name, p.name)
    assert "profile" not in text.replace("profile:", "")  # memory_status' result type only
    assert "list_profiles" not in text


def test_dts_types_follow_the_python_annotations():
    from canongraph.codemode import dts, registry as R
    m = dts.method(R.REGISTRY["search"])
    assert "query: string;" in m and "top_k?: number;" in m and "rerank?: boolean;" in m
    m = dts.method(R.REGISTRY["neighbors"])
    assert "types?: string[];" in m and "id_or_name: string;" in m
    sig = inspect.signature(R.REGISTRY["tables"].fn)
    assert "metrics?: any[];" in dts.method(R.REGISTRY["tables"]) and "metrics" in sig.parameters


def _tsc():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cands = [os.path.join(here, "desktop", "app", "node_modules", ".bin", "tsc")]
    try:
        common = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=here,
                                capture_output=True, text=True, timeout=10).stdout.strip()
        if common:
            main = os.path.dirname(os.path.abspath(os.path.join(here, common)))
            cands.append(os.path.join(main, "desktop", "app", "node_modules", ".bin", "tsc"))
    except Exception:  # noqa: BLE001
        pass
    return next((c for c in cands if os.path.exists(c)), None) or shutil.which("tsc")


def test_dts_compiles_and_a_typical_script_typechecks(tmp_path):
    tsc = _tsc()
    if not tsc:
        pytest.skip("no TypeScript compiler on this machine")
    from canongraph.codemode import dts
    (tmp_path / "cg.d.ts").write_text(dts.generate())
    (tmp_path / "use.ts").write_text(
        "export async function main() {\n"
        "  const r = await cg.search({query: 'x', top_k: 3});\n"
        "  const t = await cg.tables({op: 'sql', sql: 'SELECT 1'});\n"
        "  const q = await cg.query({spec: {source: 'records'}});\n"
        "  return [r.passages[0].doc_id, t.rows.length, q.total, TODAY];\n"
        "}\n")
    r = subprocess.run([tsc, "--noEmit", "--strict", "--target", "es2020", "--lib", "es2020",
                        str(tmp_path / "cg.d.ts"), str(tmp_path / "use.ts")],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr


def test_options_are_type_checked_like_a_direct_mcp_call(mem):
    out = mem.run_script("return await cg.search({query: {x: 1}})")
    assert "wrong type" in out["error"]["message"] and "query" in out["error"]["message"]
    out = mem.run_script("return await cg.neighbors({id_or_name: 'Brindle Capital', types: [1]})")
    assert "wrong type" in out["error"]["message"]
    out = mem.run_script("return (await cg.search({query: 'Falcon', top_k: 2, rerank: false})).passages.length")
    assert out["result"] == 2


# ── table rows read by column name (cg92) ────────────────────────────────────────────────────

def test_a_table_row_is_read_by_column_name_and_still_by_position(mem):
    code = """
const t = (await cg.tables({op: 'list', query: 'tsa provider fee'})).tables[0];
const r = await cg.tables({op: 'read', table: t.table, limit: 50});
const i = r.columns.indexOf('monthly_fee');
let byName = 0, byPos = 0;
for (const row of r.rows) { byName += row.values.monthly_fee; byPos += row.values[i]; }
return {byName, byPos, isArray: Array.isArray(r.rows[0].values), first: r.rows[0].values,
        width: r.rows[0].values.length, cols: r.columns.length,
        keys: Object.keys(r.rows[0].values).length};
"""
    out = script(mem, code)
    res = out["result"]
    assert res["byName"] == res["byPos"] and res["byName"] > 0
    assert res["isArray"] and isinstance(res["first"], list)       # what comes back is unchanged
    assert res["width"] == res["cols"] == res["keys"]              # names are not extra entries


def test_reading_a_table_with_total_rows_says_so(mem):
    from canongraph.tabular import service as tab
    res = {"columns": ["_row", "item", "amount", "_kind"],
           "rows": [{"values": [1, "a", 5, None]}, {"values": [2, "Total", 5, "total"]}]}
    out = tab.note_total_rows(dict(res))
    assert "1 total or section row" in out["note"] and "aggregate" in out["note"]
    plain = {"columns": ["_row", "item"], "rows": [{"values": [1, "a"]}]}
    assert "note" not in tab.note_total_rows(dict(plain))
