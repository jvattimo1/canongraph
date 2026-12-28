"""Graph 2.0 B2 — the model table mapper and its cache. Synthetic tables and a FAKE model only.

What this guards: a table layout is explained to a model ONCE (one call per header signature), the
answer is cached as a `table_mapping` event so a re-import / replay / offline machine never asks
again, a person's edit beats the model's, and with no model — or a bad answer — the deterministic
B1 spec stands and the app works.

DELIBERATE-BREAK checks (each applied, seen to fail, reverted):
  * `map_table` not consulting the cache            -> test_one_call_per_signature_and_none_on_reimport.
  * `mappings` letting a later model event win over a person's -> test_person_edit_wins_over_model.
  * `normalise_answer` skipping the column intersection -> test_model_cannot_list_a_period_or_invent_a_column.
  * `normalise_answer` skipping the type check          -> test_unknown_entity_type_falls_back.
  * `_rebase` returning the cached spec untouched       -> test_cached_mapping_follows_the_new_period_run.
  * `build_prompt` sending every body row               -> test_prompt_is_bounded_and_names_the_context.
  * `json_call_argv` adding an MCP config               -> test_headless_argv_has_no_mcp_and_no_tools.
"""
import json
import os
import stat
import subprocess

import pytest

openpyxl = pytest.importorskip("openpyxl")

from canongraph.backends.sqlite_log_store import SqliteLogStore
from canongraph.curator import agents
from canongraph.tabular import mapspec as MS
from canongraph.tabular import model_map as MM
from canongraph.tabular.graph import dataset_events
from tests.test_table_profile import _cube, _payload, _topo, _xlsx


@pytest.fixture(autouse=True)
def _reset():
    MM._FAILED.clear()
    MM.STATS.update(calls=0, cached=0, fallbacks=0, last_reason=None)
    yield
    MM._FAILED.clear()


@pytest.fixture
def lstore(tmp_path):
    s = SqliteLogStore(str(tmp_path / "log.sqlite"))
    s.init_schema()
    yield s
    s.close()


def _list_sheet(ws, rows=6, title=None):
    r0 = 1
    if title:
        ws.cell(1, 1, title)
        r0 = 3
    for j, h in enumerate(["Account", "Owner", "Segment", "ARR ($)", "Stage"], 1):
        ws.cell(r0, j, h)
    for i in range(rows):
        ws.cell(r0 + 1 + i, 1, f"Harbor Trading {i} Ltd")
        ws.cell(r0 + 1 + i, 2, f"Pat Quill {i % 3}")
        ws.cell(r0 + 1 + i, 3, ["East", "West"][i % 2])
        ws.cell(r0 + 1 + i, 4, 1000 + 10 * i)
        ws.cell(r0 + 1 + i, 5, ["Won", "Lost", "Open"][i % 3])


def _doc_payload(sheets):
    return _payload(_xlsx(sheets))


GOOD = {"kind": "record_list", "headerless": False, "basis": None,
        "columns": ["Account", "Owner", "Segment", "ARR ($)", "Stage"],
        "skip_rows": ["Total*"], "record_column": None,
        "entity_columns": {"account": {"type": "organization", "role": "customer",
                                       "rel": "customer_of", "to": "SUBJECT"},
                           "Owner": {"type": "person", "role": "owner", "rel": "works_at"}},
        "group_columns": {"Segment": "business_unit"},
        "measures": [{"column": "ARR ($)", "measure": "ARR", "unit": "USD", "scale": 1}],
        "period": {"axis": "document"}, "admission": {"all": True},
        "reasons": ["one record per row"]}


class Fake:
    """A fake model: records its prompts, answers with `answer` (a dict, text, or callable)."""

    def __init__(self, answer=GOOD):
        self.answer, self.prompts = answer, []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        a = self.answer(prompt) if callable(self.answer) else self.answer
        return a if isinstance(a, str) else json.dumps(a)


def _ensure(lstore, payload, caller, **kw):
    return MM.ensure_payload_mappings(lstore, payload, _topo(), "Example Subject Co", caller=caller,
                                      **kw)


def test_one_call_per_signature_and_none_on_reimport(lstore):
    pay = _doc_payload({"Pipeline": _list_sheet, "Pipeline 2": lambda ws: _list_sheet(ws, 4)})
    m = Fake()
    rep = _ensure(lstore, pay, m)
    # two sheets, two names -> two signatures (the sheet name is hashed): two calls
    assert rep["tables"] == 2 and rep["signatures"] == 2 and rep["calls"] == 2 and len(m.prompts) == 2
    assert len(MM.mappings(lstore)) == 2
    # re-import: same layouts -> zero calls
    m2 = Fake()
    rep2 = _ensure(lstore, pay, m2)
    assert rep2["calls"] == 0 and m2.prompts == [] and rep2["cached"] == 2
    # the same layout twice in one document is asked once
    pay2 = _doc_payload({"Pipeline": _list_sheet, "Pipeline  ": lambda ws: _list_sheet(ws, 9)})
    m3 = Fake()
    _ensure(lstore, pay2, m3)
    assert len(m3.prompts) == 0                     # both names normalise to the cached signature


def test_two_tables_one_signature_is_one_call(tmp_path):
    s = SqliteLogStore(str(tmp_path / "x.sqlite"))
    s.init_schema()

    def two(ws):
        _list_sheet(ws)
        for j, h in enumerate(["Account", "Owner", "Segment", "ARR ($)", "Stage"], 1):
            ws.cell(20, j, h)
        for i in range(5):
            ws.cell(21 + i, 1, f"Other Corp {i} Ltd")
            ws.cell(21 + i, 2, f"Sam Roe {i}")
            ws.cell(21 + i, 3, "East")
            ws.cell(21 + i, 4, 50 + i)
            ws.cell(21 + i, 5, "Won")
    pay = _doc_payload({"Pipeline": two})
    m = Fake()
    rep = _ensure(s, pay, m)
    assert rep["tables"] >= 2 and rep["signatures"] == 1 and len(m.prompts) == 1
    s.close()


def test_cached_event_is_the_truth_on_replay(lstore):
    pay = _doc_payload({"Pipeline": _list_sheet})
    _ensure(lstore, pay, Fake())
    before = MM.mappings(lstore)
    sig = next(iter(before))
    assert before[sig]["source"] == "model"
    lstore.replay()                                   # a rebuild from the log
    after = MM.mappings(lstore)
    assert after == before
    # offline after the rebuild: still mapped, no model asked
    m = Fake()
    rep = _ensure(lstore, pay, m)
    assert rep["calls"] == 0 and not m.prompts
    spec = MM.apply_cached(after, MS.spec_for_table(pay["tables"][0], _topo())["spec"])
    assert spec["source"] == "model" and "Account" in spec["entity_columns"]   # label canonicalised
    # the event holds a spec (labels), not the file's cells
    raw = [r for r in lstore._conn.execute("SELECT payload FROM event_log WHERE kind='table_mapping'")]
    assert raw and "Harbor Trading" not in raw[0][0] and "Pat Quill" not in raw[0][0]


def test_incremental_apply_accepts_the_kind(lstore):
    pay = _doc_payload({"Pipeline": _list_sheet})
    _ensure(lstore, pay, Fake())
    lstore.apply_incremental()                        # a non-materializing kind in a batch is fine
    assert len(MM.mappings(lstore)) == 1


def test_person_edit_wins_over_model(lstore):
    pay = _doc_payload({"Pipeline": _list_sheet})
    _ensure(lstore, pay, Fake())
    tab = MS.spec_for_table(pay["tables"][0], _topo())
    sig = tab["spec"]["signature"]
    edit = json.loads(json.dumps(MM.mappings(lstore)[sig]["spec"]))
    edit["kind"] = "layout"
    edit["entity_columns"] = {}
    MM.record_person_edit(lstore, sig, edit)
    assert MM.mappings(lstore)[sig]["source"] == "person"
    # a LATER model event for the same signature does not displace it
    lstore.append_event(MM.KIND, {"signature": sig, "source": "model",
                                 "spec": {**GOOD_SPEC(tab), "signature": sig}})
    got = MM.mappings(lstore)[sig]
    assert got["source"] == "person" and got["spec"]["kind"] == "layout"
    lstore.replay()
    assert MM.mappings(lstore)[sig]["spec"]["kind"] == "layout"
    # the dataset node reads the person's mapping, and an ask never overwrites it
    m = Fake()
    rep = _ensure(lstore, pay, m)
    assert rep["calls"] == 0
    spec = MM.apply_cached(MM.mappings(lstore), tab["spec"])
    assert spec["kind"] == "layout" and spec["source"] == "person"


def GOOD_SPEC(tab):
    spec = dict(tab["spec"])
    spec["source"] = "model"
    return spec


def test_no_model_keeps_the_deterministic_spec(lstore):
    pay = _doc_payload({"Pipeline": _list_sheet})
    rep = _ensure(lstore, pay, None, settings={"enabled": False})
    assert rep["calls"] == 0 and rep["fallbacks"] and MM.mappings(lstore) == {}
    ev, _ = dataset_events(_topo(), lstore, pay)
    assert ev[0]["payload"]["properties"]["columns"] == "Account, Owner, Segment, ARR ($), Stage"
    assert MM.default_caller({"enabled": False}) in (None, MM.local_text)   # off: Claude is not used


@pytest.mark.parametrize("answer", [
    "I cannot help with that",                                  # not JSON
    "[1, 2, 3]",                                                # JSON, not an object
    {"kind": "spreadsheet"},                                    # unknown kind
    {**GOOD, "record_column": "Opportunity Name"},              # a column the table does not have
    {**GOOD, "entity_columns": {"Region": {"type": "place"}}},  # ditto
    {**GOOD, "kind": "wide_time_series"},                       # periods the table does not have
])
def test_invalid_answers_fall_back_with_a_reason(lstore, answer):
    pay = _doc_payload({"Pipeline": _list_sheet})
    rep = _ensure(lstore, pay, Fake(answer))
    assert rep["calls"] == 1 and rep["mapped"] == [] and rep["fallbacks"]
    assert MM.mappings(lstore) == {}                      # nothing cached from a bad answer
    assert MM.STATS["last_reason"]
    ev, _ = dataset_events(_topo(), lstore, pay)          # the node is still the deterministic one
    assert ev[0]["payload"]["properties"]["columns"].startswith("Account")


def test_failures_are_not_retried_per_table(lstore):
    pay = _doc_payload({"Pipeline": _list_sheet})

    def boom(prompt):
        raise MM.ModelFailed("offline")
    n = {"c": 0}

    def counting(prompt):
        n["c"] += 1
        return boom(prompt)
    _ensure(lstore, pay, counting)
    _ensure(lstore, pay, counting)
    assert n["c"] == 1                                   # the second import did not hammer it


def test_a_crashing_caller_never_breaks_the_import(lstore):
    pay = _doc_payload({"Pipeline": _list_sheet})
    rep = _ensure(lstore, pay, lambda p: 1 / 0)
    assert rep["mapped"] == [] and rep["fallbacks"]


def test_model_cannot_list_a_period_or_invent_a_column():
    t = _payload(_xlsx({"Cube": lambda ws: _cube(ws)}))["tables"][0]
    tab = MS.spec_for_table(t, _topo())
    prof, det = tab["profile"], tab["spec"]
    assert det["kind"] == "wide_time_series"
    period_label = next(c["label"] for c in prof["cols"] if c["period"])    # a real (composite) label
    raw = {"kind": "wide_time_series", "columns": ["Account", "Type", period_label, "2024-01",
                                                   "Column G", "Made Up"],
           "measures": [{"columns": "periods", "measure": "arr", "unit": "USD", "scale": 1}],
           "period": {"axis": "columns"}, "admission": {"only_existing": True}}
    spec, problems = MM.normalise_answer(raw, prof, det, _topo())
    assert problems == [] and spec["columns"] == ["Account", "Type"]


def test_unknown_entity_type_falls_back():
    t = _payload(_xlsx({"Pipeline": _list_sheet}))["tables"][0]
    tab = MS.spec_for_table(t, _topo())
    raw = {**GOOD, "entity_columns": {"Account": {"type": "spaceship"}}}
    spec, problems = MM.normalise_answer(raw, tab["profile"], tab["spec"], _topo())
    assert spec is None and any("type" in p for p in problems)
    # an unknown relation is dropped (the role stays), not trusted
    raw = {**GOOD, "entity_columns": {"Account": {"type": "organization", "rel": "haunts"}}}
    spec, problems = MM.normalise_answer(raw, tab["profile"], tab["spec"], _topo())
    assert problems == [] and "rel" not in spec["entity_columns"]["Account"]


def test_output_is_schema_valid_when_cached(lstore):
    pay = _doc_payload({"Pipeline": _list_sheet})
    _ensure(lstore, pay, Fake("```json\n" + json.dumps(GOOD) + "\n```"))     # a fenced answer
    (hit,) = MM.mappings(lstore).values()
    assert MS.validate_spec(hit["spec"]) == [] and hit["spec"]["source"] == "model"
    # the log refuses an invalid mapping outright
    with pytest.raises(ValueError):
        lstore.append_event(MM.KIND, {"signature": "0" * 16, "source": "model",
                                     "spec": {"kind": "nope"}})
    with pytest.raises(ValueError):
        lstore.append_event(MM.KIND, {"signature": "xyz", "source": "model", "spec": hit["spec"]})
    with pytest.raises(ValueError):
        lstore.append_event(MM.KIND, {"signature": "0" * 16, "source": "robot", "spec": hit["spec"]})


def test_cached_mapping_follows_the_new_period_run(lstore):
    t12 = _payload(_xlsx({"Cube": lambda ws: _cube(ws, 12)}))["tables"][0]
    t18 = _payload(_xlsx({"Cube": lambda ws: _cube(ws, 18)}))["tables"][0]
    d12, d18 = (MS.spec_for_table(t, _topo())["spec"] for t in (t12, t18))
    assert d12["signature"] == d18["signature"]
    raw = {"kind": "wide_time_series", "columns": ["Account", "Type"],
           "measures": [{"columns": "periods", "measure": "arr", "unit": "USD", "scale": 1}],
           "period": {"axis": "columns"}, "admission": {"only_existing": True}}
    m = Fake(raw)
    _ensure(lstore, {"doc_id": "d", "tables": [t12]}, m)
    assert len(m.prompts) == 1
    _ensure(lstore, {"doc_id": "d2", "tables": [t18]}, m)
    assert len(m.prompts) == 1                                  # the same layout: no new call
    spec = MM.apply_cached(MM.mappings(lstore), d18)
    assert spec["period"]["count"] == d18["period"]["count"] != d12["period"]["count"]
    assert spec["period"]["last"] == d18["period"]["last"]


def test_dataset_node_uses_the_cached_header(lstore):
    pay = _doc_payload({"Pipeline": _list_sheet})
    answer = {**GOOD, "columns": ["Account", "Owner", "ARR ($)"]}
    _ensure(lstore, pay, Fake(answer))
    ev, _ = dataset_events(_topo(), lstore, pay)
    assert ev[0]["payload"]["properties"]["columns"] == "Account, Owner, ARR ($)"


def test_prompt_is_bounded_and_names_the_context():
    def big(ws):
        _list_sheet(ws, rows=60, title="Pipeline export (synthetic)")
    t = _payload(_xlsx({"Pipeline": big}))["tables"][0]
    tab = MS.spec_for_table(t, _topo())
    p = MM.build_prompt(tab["profile"], "Example Subject Co", _topo())
    assert "Example Subject Co" in p and "Sheet: Pipeline" in p
    assert "arr" in p and "customer_of" in p and "organization" in p      # dictionary + topology
    assert "Harbor Trading 9 Ltd" in p and "Harbor Trading 10 Ltd" not in p  # <= 10 body rows
    assert "row 3: Account | Owner" in p                                   # heading rows carry their source row
    assert len(p) < 12000


def test_headless_argv_has_no_mcp_and_no_tools(tmp_path):
    prog = tmp_path / "claude"
    prog.write_text("#!/bin/sh\n")
    prog.chmod(prog.stat().st_mode | stat.S_IXUSR)
    argv = agents.json_call_argv(str(prog), "PROMPT with 'quotes' && $(rm -rf /)")
    assert argv[-1] == "PROMPT with 'quotes' && $(rm -rf /)" and argv[-2] == "--"
    assert "--mcp-config" not in argv and "--allowedTools" not in argv
    assert argv[argv.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in argv and "--no-session-persistence" in argv
    assert argv[argv.index("--model") + 1] == "sonnet"                  # the curation default
    assert agents.json_call_argv(str(prog), "p", "opus")[argv.index("--model") + 1] == "opus"
    with pytest.raises(ValueError):
        agents.json_call_argv("/bin/ls", "p")                           # not the claude binary
    with pytest.raises(ValueError):
        agents.json_call_argv(str(prog), "   ")


def _fake_claude(tmp_path, script):
    prog = tmp_path / "claude"
    prog.write_text("#!/bin/sh\n" + script)
    prog.chmod(prog.stat().st_mode | stat.S_IXUSR)
    return str(prog)


def test_claude_text_parses_the_result_object(tmp_path, monkeypatch):
    out = json.dumps({"type": "result", "is_error": False, "result": json.dumps(GOOD)})
    prog = _fake_claude(tmp_path, f"cat <<'EOF'\n{out}\nEOF\n")
    monkeypatch.setattr(MM, "_claude_program", lambda: prog)
    assert MM.extract_json(MM.claude_text("hello", "sonnet"))["kind"] == "record_list"
    bad = _fake_claude(tmp_path, "echo 'not json'\n")
    monkeypatch.setattr(MM, "_claude_program", lambda: bad)
    with pytest.raises(MM.ModelFailed):
        MM.claude_text("hello")
    err = _fake_claude(tmp_path, 'echo \'{"is_error": true, "result": "x"}\'\n')
    monkeypatch.setattr(MM, "_claude_program", lambda: err)
    with pytest.raises(MM.ModelFailed):
        MM.claude_text("hello")
    slow = _fake_claude(tmp_path, "sleep 5\n")
    monkeypatch.setattr(MM, "_claude_program", lambda: slow)
    with pytest.raises(MM.ModelFailed):
        MM.claude_text("hello", timeout=0.5)
    monkeypatch.setattr(MM, "_claude_program", lambda: None)
    with pytest.raises(MM.ModelFailed):
        MM.claude_text("hello")


def test_budget_caps_calls_per_import(lstore):
    sheets = {f"S{i}": (lambda ws: _list_sheet(ws)) for i in range(4)}
    pay = _doc_payload(sheets)
    m = Fake()
    rep = _ensure(lstore, pay, m, max_calls=2)
    assert rep["calls"] == 2 and len(m.prompts) == 2 and rep["signatures"] == 4
    rep = _ensure(lstore, pay, m, max_calls=2)          # the next import asks for the rest
    assert len(m.prompts) == 4 and rep["calls"] == 2


def test_default_caller_is_off_unless_the_curator_is_on(monkeypatch):
    monkeypatch.setattr(MM, "_claude_program", lambda: "/x/claude")
    import canongraph.llm as llm
    monkeypatch.setattr(llm, "configured", lambda: False)
    assert MM.default_caller({"enabled": False, "agent": "claude-code"}) is None
    assert MM.default_caller({"enabled": True, "agent": "claude-code"}) is not None
    assert MM.default_caller({"enabled": True, "agent": "codex"}) is None
    monkeypatch.setattr(llm, "configured", lambda: True)
    assert MM.default_caller({"enabled": False}) is MM.local_text


def test_server_import_is_untouched_without_the_curator(monkeypatch):
    import canongraph.server as srv
    monkeypatch.setattr(srv, "_table_map_settings", lambda: None)
    started = []
    monkeypatch.setattr(srv.threading, "Thread", lambda *a, **k: started.append(1))
    srv._schedule_table_mapping({"doc_id": "d", "tables": [{"sql_name": "t"}]})
    assert started == []


def test_a_group_measure_or_admission_item_naming_no_column_is_dropped_not_fatal(lstore):
    """B2b: those items refine the mapping; one wrong name no longer throws the whole answer (and
    its right entity column) away. A wrong record / entity column still does (above)."""
    ans = {**GOOD, "measures": [{"column": "ARR ($)", "measure": "arr", "scale": 1},
                                {"column": "Revenue", "measure": "revenue", "scale": 1}],
           "group_columns": {"Region": "region"}, "admission": {"top_n_by": "Nope", "n": 5}}
    pay = _doc_payload({"Pipeline": _list_sheet})
    rep = _ensure(lstore, pay, Fake(ans))
    assert rep["calls"] == 1 and len(rep["mapped"]) == 1 and not rep["fallbacks"]
    spec = next(iter(MM.mappings(lstore).values()))["spec"]
    assert all(m.get("column") != "Revenue" for m in spec["measures"])
    assert "Region" not in spec["group_columns"] and spec["admission"] == {"only_existing": True}
    assert any("dropped" in r for r in spec["reasons"])


# ── B2b: month-number axes, prompt guidance, version ─────────────────────────────────────────

def _month_pivot(ws):
    ws.cell(1, 1, "Sum of Revenue")
    ws.cell(1, 2, "Column Labels")
    ws.cell(2, 1, "Row Labels")
    for k, m in enumerate((4, 5, 6, 7, 8, 9, 10, 11, 12, 1, 2, 3)):
        ws.cell(2, 2 + k, m)
    for i in range(5):
        ws.cell(3 + i, 1, f"Harbor Trading {i} Ltd")
        for k in range(12):
            ws.cell(3 + i, 2 + k, 100.5 + i + k)


def test_month_number_columns_are_a_time_axis_the_model_may_declare():
    t = _payload(_xlsx({"Pivot": _month_pivot}))["tables"][0]
    tab = MS.spec_for_table(t, _topo())
    prof, det = tab["profile"], tab["spec"]
    assert prof["month_numbers"]["count"] == 12 and not prof["periods"]
    assert "MONTH NUMBERS" in MM.build_prompt(prof, "Acme", _topo())
    raw = {"kind": "wide_time_series", "columns": ["Row Labels"], "record_column": "Row Labels",
           "entity_columns": {"Row Labels": {"type": "organization"}},
           "measures": [{"columns": "periods", "measure": "revenue", "unit": "GBP", "scale": 1}],
           "period": {"axis": "columns", "header_row": 2}, "admission": {"only_existing": True}}
    spec, problems = MM.normalise_answer(raw, prof, det, _topo())
    assert problems == [] and spec["kind"] == "wide_time_series"
    assert spec["period"]["axis"] == "columns" and spec["period"]["months"] == 12


def test_period_columns_the_table_does_not_have_are_still_refused():
    t = _payload(_xlsx({"Pipeline": _list_sheet}))["tables"][0]
    tab = MS.spec_for_table(t, _topo())
    raw = {**GOOD, "kind": "wide_time_series", "period": {"axis": "columns"},
           "measures": [{"columns": "periods", "measure": "arr", "scale": 1}]}
    spec, problems = MM.normalise_answer(raw, tab["profile"], tab["spec"], _topo())
    assert spec is None and any("period" in p for p in problems)


def test_prompt_version_was_bumped_so_cached_failures_retry():
    assert MM.PROMPT_VERSION >= 2


def test_the_prompt_carries_the_layout_guidance_it_was_tuned_on():
    t = _payload(_xlsx({"Pipeline": _list_sheet}))["tables"][0]
    prompt = MM.build_prompt(MS.spec_for_table(t, _topo())["profile"], "Acme", _topo())
    for must in ("LINE ITEMS", "counterparty column", "Rosters", "Pivot tables", "EVERY column label"):
        assert must in prompt


# ── fix round 1 ──────────────────────────────────────────────────────────────────────────────

def test_every_measure_missing_falls_back_to_the_deterministic_spec(lstore):
    ans = {**GOOD, "measures": [{"column": "Revenue", "measure": "revenue", "scale": 1}]}
    rep = _ensure(lstore, _doc_payload({"Pipeline": _list_sheet}), Fake(ans))
    assert rep["mapped"] == [] and rep["fallbacks"] and MM.mappings(lstore) == {}
    assert "measure" in MM.STATS["last_reason"]


def test_a_partial_drop_is_counted_and_the_note_survives_a_full_reasons_list(lstore):
    before = MM.STATS.get("dropped", 0)
    ans = {**GOOD, "reasons": ["a", "b", "c", "d"],
           "measures": [{"column": "ARR ($)", "measure": "arr", "scale": 1},
                        {"column": "Revenue", "measure": "revenue", "scale": 1}]}
    rep = _ensure(lstore, _doc_payload({"Pipeline": _list_sheet}), Fake(ans))
    assert len(rep["mapped"]) == 1
    spec = next(iter(MM.mappings(lstore).values()))["spec"]
    assert any("dropped" in r for r in spec["reasons"])
    assert MM.STATS["dropped"] == before + 1


def test_month_number_spec_flows_through_dataset_events(lstore):
    pay = _doc_payload({"Pivot": _month_pivot})
    raw = {"kind": "wide_time_series", "columns": ["Row Labels"], "record_column": "Row Labels",
           "entity_columns": {"Row Labels": {"type": "organization"}},
           "measures": [{"columns": "periods", "measure": "revenue", "unit": "GBP", "scale": 1}],
           "period": {"axis": "columns", "header_row": 2}, "admission": {"only_existing": True}}
    rep = _ensure(lstore, pay, Fake(raw))
    assert len(rep["mapped"]) == 1
    spec = next(iter(MM.mappings(lstore).values()))["spec"]
    assert MS.validate_spec(spec) == [] and spec["period"]["months"] == 12
    ev, _ = dataset_events(_topo(), lstore, pay)               # a B3-consumable build, no crash
    assert ev and all(isinstance(e["payload"], dict) for e in ev)
    blob = json.dumps(ev, default=str)
    assert "Grand Total" in blob or "Row Labels" in blob
    assert "None-" not in blob and "'period': ''" not in blob
