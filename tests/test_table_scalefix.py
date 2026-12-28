"""cg43 scalefix: a column's OWN header scale marker beats the sheet / caption scale in the mapping
gate, the marker vocabulary is shared by the gate and the deterministic spec, and a TSA-schedule-like
table maps under the carve_out topology. Synthetic tables only.

DELIBERATE-BREAK checks: see .superpowers/sdd/scalefix-report.md.
"""
import pytest

from canongraph.tabular import expand as X
from canongraph.tabular import mapspec as MS
from canongraph.tabular import profile as P
from canongraph.topology import load_topology
from tests.test_table_expand import _tables

MARKERS = [("(k$)", 1000), ("k$", 1000), ("($k)", 1000), ("$k", 1000), ("($000)", 1000),
           ("$000s", 1000), ("'000", 1000), ("(000s)", 1000), ("€k", 1000), ("£k", 1000),
           ("($m)", 1_000_000), ("$m", 1_000_000), ("$mm", 1_000_000), ("(m)", 1_000_000),
           ("£m", 1_000_000), ("€m", 1_000_000), ("(m$)", 1_000_000), ("bn", 1_000_000_000),
           ("($bn)", 1_000_000_000), ("", 1), ("($)", 1)]


@pytest.fixture(scope="module")
def topo():
    return load_topology("topologies/diligence.yaml")


@pytest.fixture(scope="module")
def co():
    return load_topology("topologies/carve_out.yaml")


@pytest.mark.parametrize("marker,want", MARKERS)
def test_stated_scale_reads_header_markers(marker, want):
    assert X.stated_scale(f"Monthly Fee {marker}".strip()) == want
    assert MS._scale_of(f"Monthly Fee {marker}".strip()) == want


def test_bare_numbers_are_not_markers():
    for s in ("Top 1000 accounts", "FY2000", "Room 5 (m2)", "Team (Mumbai)"):
        assert X.stated_scale(s) == 1 and MS._scale_of(s) == 1


def _rows(head, vals):
    return [head] + [[f"Item {chr(65 + i)} Holdings", *[v + i for v in vals]] for i in range(8)]


def _probe(topo, sheet, rows, fix):
    (t,) = _tables({sheet: rows})
    prof = P.profile_table(t)
    det = MS.build_spec(prof, t["rows"], topo)
    good = dict(det, source="model", measures=[fix(dict(m)) for m in det["measures"]])
    return X.verify_spec(good, t, prof, det=det), det


@pytest.mark.parametrize("marker,want", [m for m in MARKERS if m[1] > 1])
def test_model_scale_matching_the_column_marker_is_accepted_under_a_x1_sheet(topo, marker, want):
    head = ["Vendor", f"Cost {marker}", "Headcount"]
    rows = _rows(head, [10, 50])

    def fix(m):
        if m["column"].startswith("Cost"):
            m.update(scale=want, unit="USD")
        return m
    probs, det = _probe(topo, "Schedule", rows, fix)
    assert not any("scale" in p for p in probs), probs
    cost = next(m for m in det["measures"] if m["column"].startswith("Cost"))
    assert cost["scale"] == want                       # the deterministic spec reads it too


def test_wrong_scale_against_the_column_marker_is_still_refused(topo):
    rows = _rows(["Vendor", "Cost (k$)"], [10])
    for bad in (1, 1_000_000):
        probs, _ = _probe(topo, "Schedule", rows, lambda m, b=bad: dict(m, scale=b, unit="USD"))
        assert any("scale" in p for p in probs)


def test_own_marker_beats_the_sheet_scale_and_sheet_scale_fills_unmarked_money(topo):
    rows = _rows(["Vendor", "Cost (k$)", "Revenue", "Headcount"], [10, 20, 5])

    def fix(m):
        scale = {"Cost (k$)": 1000, "Revenue": 1_000_000}.get(m["column"], 1)
        return dict(m, scale=scale, unit=None if m["column"] == "Headcount" else "USD")
    probs, _ = _probe(topo, "Plan ($m)", rows, fix)
    assert not any("scale" in p for p in probs), probs
    # counts never scaled by the sheet
    probs, _ = _probe(topo, "Plan ($m)", rows,
                      lambda m: dict(fix(m), scale=1_000_000) if m["column"] == "Headcount" else fix(m))
    assert any("scale" in p for p in probs)
    # an unmarked money column must carry the sheet scale
    probs, _ = _probe(topo, "Plan ($m)", rows,
                      lambda m: dict(fix(m), scale=1) if m["column"] == "Revenue" else fix(m))
    assert any("scale" in p for p in probs)


def test_original_probe_still_refused(topo):
    rows = _rows(["Vendor", "ARR ($)"], [100])
    probs, _ = _probe(topo, "Pipeline", rows, lambda m: dict(m, scale=1e6, unit="EUR", measure="ebitda"))
    assert any("scale" in p for p in probs) and any("currency" in p for p in probs)


TSA_HEAD = ["Service ID", "Service Name", "Function", "Provider", "Duration (months)",
            "Monthly Fee (k$)", "One-time (k$)"]
FUNCS = ["Finance", "HR", "IT", "Procurement"]


def _tsa():
    return [TSA_HEAD] + [[f"TSA-{i:03d}", f"Managed {FUNCS[i % 4]} service {i}", FUNCS[i % 4],
                          "Parent Group", 6 + i % 12, 10.5 + i, 25 + i] for i in range(1, 30)]


def test_tsa_schedule_maps_to_tsa_service_with_fee_and_duration_measures(co):
    (t,) = _tables({"TSA Schedule": _tsa()})
    prof = P.profile_table(t)
    det = MS.build_spec(prof, t["rows"], co)
    ent = det.get("entity_columns") or {}
    assert any(e.get("type") == "tsa_service" for e in ent.values()), (ent, det.get("record_column"))
    assert list(ent) == ["Service Name", "Provider"], ent      # the ID is a code, not a second entity
    by = {m["column"]: m for m in det["measures"]}
    assert by["Monthly Fee (k$)"]["scale"] == 1000 and by["One-time (k$)"]["scale"] == 1000
    assert by["Monthly Fee (k$)"]["measure"] == "tsa_monthly_fee"
    assert by["Duration (months)"]["measure"] == "tsa_duration_months"
    assert by["One-time (k$)"]["measure"] == "one_time_separation_cost"
    assert by["Duration (months)"]["scale"] == 1
    assert X.verify_spec(dict(det, source="model"), t, prof, det=det) == []
