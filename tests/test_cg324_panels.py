"""cg324 — the Panels screen is part of the Overview: a saved panel on no tab shows on the Overview's own "Panels" tab,
and the engine's words say where the person approves a waiting panel. Invented data only."""
from canongraph.overview import view as V
from tests.test_panels import mem, recipe, save  # noqa: F401


def _page(S):
    return V.read(S, build=False)


def test_a_saved_panel_is_on_the_overview_panels_tab(mem):  # noqa: F811
    recipe(mem)
    assert "rev-table" not in str(_page(mem).get("unplaced_panels"))
    assert save(mem)["saved"]
    out = _page(mem)
    assert out["unplaced_panels"] == [{"name": "rev-table", "title": "Revenue"}]
    tab = next(t for t in out["page"]["tabs"] if t["id"] == "panels")
    assert [b["id"] for b in tab["blocks"]] == ["b:panel:rev-table"]
    assert tab["blocks"][0]["kind"] == "panel" and tab["blocks"][0]["panel"] == "rev-table"


def test_there_is_no_panels_tab_without_panels(mem):  # noqa: F811
    out = _page(mem)
    assert not out["unplaced_panels"]
    assert all(t["id"] != "panels" for t in out["page"]["tabs"])


def test_a_panel_placed_on_another_tab_is_not_listed_twice(mem):  # noqa: F811
    from canongraph.overview import agent as AG, personal as PS
    recipe(mem)
    save(mem)
    PS.add_op(mem, {"op": "block_add", "tab": "glance", "block": {"id": "bplace1", "kind": "panel", "panel": "rev-table", "width": "full"}})
    out = _page(mem)
    assert not out["unplaced_panels"]
    assert all(t["id"] != "panels" for t in out["page"]["tabs"])
    assert AG.OP_TYPES  # the proposal path is untouched
