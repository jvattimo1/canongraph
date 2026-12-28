"""CG 2.4 — tables -> graph (canongraph/tabular/mapper.py). Synthetic tables only.

DELIBERATE-BREAK checks (each applied, seen to fail, reverted):
  * `_summary_reason` returning None always -> test_a_pivot_stays_a_table fails (the pivot's
    period headings become attributes of nothing and its row labels become organizations).
  * dropping the `col["distinct"] < 0.9 * col["filled"]` identifier check ->
    test_a_repeated_column_is_not_the_identifier fails.
  * `primary_attrs = True` unconditionally -> test_attributes_need_a_unique_primary fails.
  * `mask` replacing newlines too -> test_mask_keeps_offsets fails.
  * `_pick_rel` returning None -> test_rows_become_connected_nodes fails.
"""
import csv
import io

import pytest

from canongraph.tabular import mapper as M
from canongraph.topology import load_topology
from canongraph import packs


def _topo(*pack_names):
    from canongraph.topology import Topology
    t = load_topology("topologies/universal.yaml")
    for p in pack_names:
        spec, _a, _b = packs.enabled_spec(t, p)
        t = Topology(**spec)
    return t


def _csv_table(text_rows, name="t"):
    """Render rows like the CSV extractor (`Header: value | …`) and return (text, table) in the
    mapper's input shape, cells keyed by the inferred SQL column names."""
    from canongraph.tabular.model import infer_columns
    rows = list(csv.reader(io.StringIO("\n".join(text_rows))))
    header, body = rows[0], rows[1:]
    cols, typed_rows = infer_columns(header, [[v or None for v in r] for r in body])
    names = [c["name"] for c in cols]
    parts = [" | ".join(header)]
    pos = len(parts[0])
    cells = {}
    for i, r in enumerate(body):
        parts.append("\n")
        pos += 1
        first = True
        for j, v in enumerate(r):
            if v == "":
                continue
            piece = ("" if first else " | ") + f"{header[j]}: "
            parts.append(piece)
            pos += len(piece)
            cells[(i + 1, names[j])] = (pos, pos + len(v))
            parts.append(v)
            pos += len(v)
            first = False
    return "".join(parts), {"sql_name": f"xt_{name}", "title": name, "columns": cols,
                            "rows": typed_rows, "cells": cells}


def _chunks(text):
    return [{"chunk_id": "c0", "char_start": 0, "char_end": len(text), "text": text}]


PIPE = ["Segment,Account,Opportunity Name,Stage,ARR ($),Close Date,Owner",
        "Enterprise,Harborline Freight,Harborline renewal 2026,Proposal,120000,2026-09-30,Dana Reyes",
        "Mid-market,Bluewater Labs,Bluewater expansion,Qualified,45000,2026-11-15,Marcus Hale",
        "Enterprise,Harborline Freight,Harborline new site,Negotiation,80000,2026-12-01,Dana Reyes"]


def test_rows_become_connected_nodes():
    text, t = _csv_table(PIPE, "pipe")
    plan = M.plan_tables("d1", text, _chunks(text), [t], _topo("sales"))
    rep = plan["tables"][0]
    assert rep["mode"] == "rows" and rep["row_type"] == "opportunity"
    ents = {(e["change"]["entity_type"], e["change"]["entity_key"]): e for e in plan["entities"]}
    opp = ents[("opportunity", "Harborline renewal 2026")]
    props = opp["change"]["properties"]
    assert props["stage"] == "Proposal" and props["arr"] == "120000"
    assert props["close_date"] == "2026-09-30" and props["segment"] == "Enterprise"
    # the citation is the row: it contains the name and every property value
    ev = opp["evidence"][0]
    quote = text[ev["char_start"]:ev["char_end"]]
    assert all(v in quote for v in props.values())
    assert ("organization", "Harborline Freight") in ents and ("person", "Dana Reyes") in ents
    rels = {(r["change"]["rel_key"], r["change"]["from_key"], r["change"]["to_key"])
            for r in plan["relations"]}
    assert ("for_account", "Harborline renewal 2026", "Harborline Freight") in rels
    assert ("owned_by", "Bluewater expansion", "Marcus Hale") in rels
    for r in plan["relations"]:
        q = text[r["evidence"][0]["char_start"]:r["evidence"][0]["char_end"]]
        assert r["change"]["from_key"] in q and r["change"]["to_key"] in q
        assert r["_extractor"] == "table" and r["_table"]["table"] == "xt_pipe"


def test_a_missing_row_type_names_the_pack_that_has_it():
    text, t = _csv_table(PIPE, "pipe")
    plan = M.plan_tables("d1", text, _chunks(text), [t], _topo())
    assert plan["missing_row_types"] == {"opportunity": "sales"}
    # without the row type the Owner and Account columns are NOT related to each other
    assert not any(r["change"]["rel_key"] == "works_at" for r in plan["relations"])


def test_a_pivot_stays_a_table():
    text, t = _csv_table(["Segment,Q1 FY26,Q2 FY26,Q3 FY26,Total",
                          "Enterprise,10,12,14,36", "Stalled Renewal deals,1,2,3,6"], "pivot")
    plan = M.plan_tables("d1", text, _chunks(text), [t], _topo("sales"))
    assert plan["tables"][0]["mode"] == "skipped"
    assert "pivot" in plan["tables"][0]["reason"]
    assert not plan["entities"] and not plan["relations"]
    # ...and its rows are still OWNED, so the prose extractor never reads them either
    assert plan["owned"]


def test_a_time_series_and_total_rows_stay_out():
    text, t = _csv_table(["Quarter,Opps,Total ARR", "Q1,10,100", "Q2,12,140"], "ts")
    plan = M.plan_tables("d1", text, _chunks(text), [t], _topo("sales"))
    assert plan["tables"][0]["mode"] == "skipped"
    text, t = _csv_table(["Company,Country", "Harborline Freight,Norway", "Total,Norway"], "tot")
    plan = M.plan_tables("d1", text, _chunks(text), [t], _topo())
    names = {e["change"]["entity_key"] for e in plan["entities"]}
    assert "Total" not in names and "Harborline Freight" in names


def test_a_repeated_column_is_not_the_identifier():
    text, t = _csv_table(["Project,Owner,Status", "Atlas,Dana Reyes,active",
                          "Atlas,Marcus Hale,active", "Atlas,Priya Natarajan,blocked"], "rep")
    plan = M.plan_tables("d1", text, _chunks(text), [t], _topo())
    assert plan["tables"][0].get("row_type") is None
    assert not any(e["change"]["entity_type"] == "project"
                   and len(e["change"]["properties"]) > 1 for e in plan["entities"])


def test_pairs_need_a_heading_that_names_the_relationship():
    text, t = _csv_table(["Name,Company,Country", "Dana Reyes,Northwind Analytics,Germany",
                          "Omar Farouk,Bluewater Labs,Norway"], "contacts")
    plan = M.plan_tables("d1", text, _chunks(text), [t], _topo())
    rels = {(r["change"]["rel_key"], r["change"]["from_key"], r["change"]["to_key"])
            for r in plan["relations"]}
    assert ("works_at", "Dana Reyes", "Northwind Analytics") in rels
    assert ("located_in", "Bluewater Labs", "Norway") in rels
    # an Owner column is never read as an employee of the Account column
    text, t = _csv_table(["Account,Owner", "Northwind Analytics,Dana Reyes",
                          "Bluewater Labs,Omar Farouk"], "owners")
    plan = M.plan_tables("d1", text, _chunks(text), [t], _topo())
    assert not plan["relations"]


def test_attributes_need_a_unique_primary():
    text, t = _csv_table(["Customer,Segment,ARR", "Harborline Freight,Enterprise,1200",
                          "Bluewater Labs,SMB,90"], "cust")
    plan = M.plan_tables("d1", text, _chunks(text), [t], _topo())
    e = next(x for x in plan["entities"] if x["change"]["entity_key"] == "Harborline Freight")
    assert e["change"]["properties"]["segment"] == "Enterprise"
    text, t = _csv_table(["Customer,Segment,ARR", "Harborline Freight,Enterprise,1200",
                          "Harborline Freight,SMB,90"], "dup")
    plan = M.plan_tables("d1", text, _chunks(text), [t], _topo())
    assert all(set(x["change"]["properties"]) == {"name"} for x in plan["entities"])


def test_row_cap_is_reported(monkeypatch):
    monkeypatch.setenv("CG_TABLE_GRAPH_MAX_ROWS", "1")
    text, t = _csv_table(PIPE, "pipe")
    plan = M.plan_tables("d1", text, _chunks(text), [t], _topo("sales"))
    rep = plan["tables"][0]
    assert rep["rows_mapped"] == 1 and rep["rows_capped"] == 2 and rep["cap"] == 1


def test_mask_keeps_offsets():
    # a row whose cell holds a line break: the owned span crosses a newline, which must survive
    text = "Intro line\nAccount: Acme | Notes: two\nlines | Owner: Dana\nOutro line"
    a = text.index("Account")
    b = text.index("Dana") + 4
    masked, n = M.mask(text, 0, [(a, b)])
    assert len(masked) == len(text) and masked.count("\n") == text.count("\n")
    assert "Acme" not in masked and "Intro line" in masked and "Outro line" in masked
    assert n == sum(1 for c in text[a:b] if c not in " \n")
    # a chunk that starts later in the document is masked at the right place
    masked2, _ = M.mask(text[5:], 5, [(a, b)])
    assert masked2 == masked[5:]


def test_entity_values_are_names_not_values():
    assert M.entity_value_ok("Harborline Freight", "organization")
    for bad in ("Total", "N/A", "12,000", "2026-09-30", "other", "tbd", "-"):
        assert not M.entity_value_ok(bad, "organization"), bad
    assert not M.entity_value_ok("jane@example.com", "person")
    assert not M.entity_value_ok("dana", "person")
