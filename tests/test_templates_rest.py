"""cg70: the REST surface behind the app's Templates tab - library list / add / samples / remove /
structure, the outputs list with staleness, open / reveal, the write guards and path confinement,
and the stale outputs in the what-changed digest. Fictional data only."""
import json

import pytest

pytest.importorskip("quickjs")
pytest.importorskip("pptx")

from starlette.testclient import TestClient  # noqa: E402

from tests import slim_fixture  # noqa: E402
from tests.test_templates_surface import SPEC  # noqa: E402


@pytest.fixture()
def env(tmp_path, monkeypatch):
    S = slim_fixture.build(tmp_path, monkeypatch)
    from canongraph.templates import service as SV
    SV.use_ctx(None)
    c = TestClient(S.build_rest_app())
    yield S, c, tmp_path
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()


def test_library_starts_empty_then_samples_install_and_list(env):
    S, c, _ = env
    r = c.get("/v1/doc-templates").json()
    assert r["templates"] == [] and ".pptx" in r["accepts"] and ".potx" in r["accepts"]
    assert r["samples"]["installed"] == [] and len(r["samples"]["names"]) == 3
    assert len(c.post("/v1/doc-templates/samples", json={}).json()["installed"]) == 3
    r = c.get("/v1/doc-templates").json()
    assert {t["name"] for t in r["templates"]} == set(r["samples"]["names"]) == set(r["samples"]["installed"])
    deck = next(t for t in r["templates"] if t["name"] == "project-update-deck")
    assert deck["kind"] == "pptx" and deck["sample"] is True and deck["description"]


def test_structure_is_shaped_for_display(env):
    _, c, _ = env
    c.post("/v1/doc-templates/samples", json={})
    d = c.get("/v1/doc-templates/project-update-deck").json()
    assert d["kind"] == "pptx" and "status_summary" in d["fields"]
    titles = {g["title"] for g in d["groups"]}
    assert "Layouts and placeholders" in titles
    assert any(f["label"] == "Slide size" for f in d["facts"])
    x = c.get("/v1/doc-templates/savings-summary-model").json()
    assert {"Sheets"} <= {g["title"] for g in x["groups"]}
    m = c.get("/v1/doc-templates/memo-two-page").json()
    assert m["kind"] == "docx"
    assert c.get("/v1/doc-templates/nope").status_code == 404


def test_add_a_file_by_path_and_remove_it(env):
    S, c, tmp = env
    f = tmp / "house-style.md"
    f.write_text("# Summary\n\n{{headline}}\n")
    r = c.post("/v1/doc-templates", json={"path": str(f), "description": "House style"})
    assert r.status_code == 200 and r.json()["added"]["name"] == "house-style"
    assert "headline" in r.json()["fields"]
    again = c.post("/v1/doc-templates", json={"path": str(f)})
    assert again.status_code == 400 and "already exists" in again.json()["error"]
    assert c.post("/v1/doc-templates", json={"path": str(f), "replace": True}).status_code == 200
    gone = c.post("/v1/doc-templates/remove", json={"name": "house-style"})
    assert gone.json() == {"removed": "house-style"}
    assert c.post("/v1/doc-templates/remove", json={"name": "house-style"}).status_code == 404


def test_add_refuses_other_types_hidden_and_outside_paths(env):
    S, c, tmp = env
    pdf = tmp / "a.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    assert c.post("/v1/doc-templates", json={"path": str(pdf)}).status_code == 400
    hidden = tmp / ".secret" / "t.md"
    hidden.parent.mkdir()
    hidden.write_text("x")
    r = c.post("/v1/doc-templates", json={"path": str(hidden)})
    assert r.status_code == 400 and r.json()["reason"] == "hidden_path"
    r = c.post("/v1/doc-templates", json={"path": "/etc/hosts"})
    assert r.status_code == 400 and r.json()["reason"] == "outside_ingest_roots"
    assert c.post("/v1/doc-templates", json={}).status_code == 400


def test_writes_are_blocked_in_read_only_mode(env, monkeypatch):
    _, c, tmp = env
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert c.post("/v1/doc-templates/samples", json={}).status_code == 403
    assert c.post("/v1/doc-templates/remove", json={"name": "x"}).status_code == 403
    assert c.post("/v1/doc-templates", json={"path": str(tmp / "x.md")}).status_code == 403
    assert c.get("/v1/doc-templates").status_code == 200


def _build(S):
    from canongraph.templates import service as SV
    SV.template_samples()
    res = SV.template_fill("project-update-deck", SPEC, name="orvana-q3")
    assert res["validation"]["ok"], res
    return res


def test_outputs_list_carries_template_sources_and_staleness(env):
    S, c, tmp = env
    assert c.get("/v1/outputs").json()["outputs"] == []
    res = _build(S)
    r = c.get("/v1/outputs").json()
    assert r["count"] == 1 and r["stale"] == 0
    o = r["outputs"][0]
    assert o["file"] == res["file"] and o["template"] == "project-update-deck" and o["exists"] is True
    assert {s["name"] for s in o["sources"]} == {"call.vtt", "deck.pptx", "fees.xlsx"}
    assert o["stale"] is False and o["built_at"] and str(tmp) not in json.dumps(r)
    import openpyxl
    p = tmp / "fees.xlsx"
    wb = openpyxl.load_workbook(p)
    wb["Fees"]["C3"] = 99000
    wb.save(p)
    assert S.ingest_file(str(p)).get("extracted")
    r = c.get("/v1/outputs").json()
    o = r["outputs"][0]
    assert o["stale"] is True and r["stale"] == 1
    assert [s["name"] for s in o["sources"] if s["changed"]] == ["fees.xlsx"]


def test_stale_outputs_ride_along_with_what_changed(env):
    S, c, tmp = env
    _build(S)
    assert c.get("/v1/what-changed").json()["stale_outputs"] == []
    import openpyxl
    p = tmp / "fees.xlsx"
    wb = openpyxl.load_workbook(p)
    wb["Fees"]["C3"] = 1
    wb.save(p)
    S.ingest_file(str(p))
    j = c.get("/v1/what-changed?since=0").json()
    assert [o["file"].split("-")[0] for o in j["stale_outputs"]] == ["orvana"] and j["stale_outputs"][0]["changed"] == 1


def test_open_and_reveal_run_the_system_opener_for_a_recorded_file_only(env, monkeypatch):
    S, c, tmp = env
    res = _build(S)
    calls = []
    import canongraph.templates.rest as R
    monkeypatch.setattr(R.subprocess, "run", lambda cmd, **k: calls.append(cmd))
    monkeypatch.setattr(R.sys, "platform", "darwin")
    ok = c.post("/v1/outputs/open", json={"file": res["file"]})
    assert ok.status_code == 200 and calls[-1] == ["/usr/bin/open", res["output"]]
    c.post("/v1/outputs/open", json={"file": res["file"], "reveal": True})
    assert calls[-1] == ["/usr/bin/open", "-R", res["output"]]
    n = len(calls)
    for bad in ("../../etc/hosts", "/etc/hosts", "deck.pptx", "nope.pptx"):
        assert c.post("/v1/outputs/open", json={"file": bad}).status_code == 400, bad
    assert len(calls) == n
    import os
    os.unlink(res["output"])
    gone = c.post("/v1/outputs/open", json={"file": res["file"]})
    assert gone.status_code == 404 and gone.json()["reason"] == "missing_file"
    assert c.get("/v1/outputs").json()["outputs"][0]["exists"] is False
