"""cg188 — the timeline is the person's; dates found in the documents are only suggestions.
Invented data only (Larch, Alder)."""
import json
import os
from datetime import date

import pytest

from canongraph.overview import build as BD, dates as DT, text as TX, view as V
from canongraph.overview import personal as PS  # noqa: F401
from tests.test_cg167_overview import Fake, S, _deal, _on  # noqa: F401

IM = "Larch Fasteners information memorandum.md"


def _built(S):
    _on(S)
    _deal(S)
    assert V.build_now(S, Fake())
    return S._store()


def _client(S):
    from starlette.testclient import TestClient
    return TestClient(S.build_rest_app())


def _post(c, **body):
    return c.post("/v1/overview/dates", json=body)


def _doc_id(S, name="Larch information memorandum.md"):
    return next(r["doc_id"] for r in S._store().query("SELECT doc_id FROM document")
                if name in r["doc_id"] or name in str(r))


def _ov(S, today=None):
    return BD.present(S, V.saved(S) or BD.pending_base(S, "building"), today=today)


# ── add / edit / remove, precisions, order ───────────────────────────────────────────────

def test_add_edit_remove_are_served_at_once_without_a_rebuild(S):
    _built(S)
    did = DT.add(S, "2027-03-31", "Closing", "Signing the day before")
    ov = _ov(S)
    assert [(d["id"], d["date"], d["label"], d["note"], d["by"]) for d in ov["key_dates"]] == \
        [(did, "2027-03-31", "Closing", "Signing the day before", "you")]
    assert ov["at_a_glance"]["key_dates"] == ov["key_dates"]
    DT.edit(S, did, {"label": "Closing of Larch", "note": None, "date": "2027-04-02"})
    d = _ov(S)["key_dates"][0]
    assert (d["id"], d["date"], d["label"], d["note"]) == (did, "2027-04-02", "Closing of Larch", "")
    DT.remove(S, did)
    assert _ov(S)["key_dates"] == []


def test_the_three_precisions_and_their_order(S):
    _built(S)
    a = DT.add(S, "2027", "Year end plan")
    b = DT.add(S, "2027-03", "March board")
    c = DT.add(S, "2027-03-15", "Mid March")
    d = DT.add(S, "2026-12-31", "Last of the year")
    e = DT.add(S, "2027-01-01", "New year")
    rows = _ov(S)["key_dates"]
    # a year sorts at 1 January (after the earlier-added one on the same day), a month at its first day
    assert [r["id"] for r in rows] == [d, a, e, b, c]
    assert {r["id"]: r["precision"] for r in rows} == {a: "year", b: "month", c: "day", d: "day", e: "day"}
    assert {r["id"]: r["date"] for r in rows}[b] == "2027-03" and {r["id"]: r["date"] for r in rows}[a] == "2027"


@pytest.mark.parametrize("bad", ["Q1 2027", "next spring", "2027-13", "2027-02-30", "31/03/2027", "", None, 2027, "27"])
def test_a_bad_date_is_refused_with_a_sentence(S, bad):
    _built(S)
    with pytest.raises(ValueError) as e:
        DT.add(S, bad, "Closing")
    assert "day (2027-03-31), a month (2027-03) or a year (2027)" in str(e.value)


def test_label_note_and_unknown_ids_are_refused(S):
    _built(S)
    for lab in ("", "   ", None):
        with pytest.raises(ValueError, match="needs a label"):
            DT.add(S, "2027", lab)
    with pytest.raises(ValueError, match="at most 120 characters; this one has 121"):
        DT.add(S, "2027", "x" * 121)
    DT.add(S, "2027", "x" * 120)
    with pytest.raises(ValueError, match="at most 500 characters; this one has 501"):
        DT.add(S, "2027", "ok", "y" * 501)
    for fn in (lambda: DT.edit(S, "nope", {"label": "x"}), lambda: DT.remove(S, "nope")):
        with pytest.raises(DT.UnknownId, match="no such date"):
            fn()
    did = DT.add(S, "2027", "ok")
    with pytest.raises(ValueError, match="Nothing to change"):
        DT.edit(S, did, {})
    with pytest.raises(ValueError, match="needs a label"):
        DT.edit(S, did, {"label": ""})


def test_a_source_must_be_a_current_document_of_the_project(S):
    _built(S)
    for bad in ({"doc_id": "Larch secret.pdf"}, {"doc_id": 5}, "free text", {"where": "p.1"}):
        with pytest.raises(ValueError):
            DT.add(S, "2027", "Closing", None, bad)
    with pytest.raises(ValueError, match="not one of this project's documents"):
        DT.add(S, "2027", "Closing", None, {"doc_id": "Larch secret.pdf"})
    did_doc = _doc_id(S)
    did = DT.add(S, "2027", "Closing", None, {"doc_id": did_doc, "where": "Transaction"})
    s = _ov(S)["key_dates"][0]["source"]
    assert s["doc_id"] == did_doc and s["where"] == "Transaction" and s["quote"] == ""
    DT.edit(S, did, {"source": None})
    assert "source" not in _ov(S)["key_dates"][0]


# ── today ────────────────────────────────────────────────────────────────────────────────

def test_state_and_in_days_against_an_injected_today(S):
    _built(S)
    ids = {k: DT.add(S, v, k) for k, v in {"past": "2027-03-30", "today": "2027-03-31", "soon": "2027-04-10",
                                           "thismonth": "2027-03", "thisyear": "2027", "lastyear": "2026",
                                           "nextmonth": "2027-04"}.items()}
    rows = {r["label"]: r for r in _ov(S, today=date(2027, 3, 31))["key_dates"]}
    assert rows["past"]["state"] == "past" and "in_days" not in rows["past"]
    assert rows["today"]["state"] == "today" and "in_days" not in rows["today"]
    assert (rows["soon"]["state"], rows["soon"]["in_days"]) == ("upcoming", 10)
    assert rows["lastyear"]["state"] == "past"
    assert rows["thismonth"]["state"] == "upcoming" and rows["thisyear"]["state"] == "upcoming"   # not over yet
    assert (rows["nextmonth"]["state"], rows["nextmonth"]["in_days"]) == ("upcoming", 1)
    assert set(ids) == set(rows)


# ── suggestions ──────────────────────────────────────────────────────────────────────────

def test_a_suggestion_is_not_a_key_date_until_accepted(S):
    _built(S)
    ov = _ov(S)
    assert ov["key_dates"] == []
    assert [(x["date"], x["label"]) for x in ov["date_suggestions"]] == [("2026-03-14", "Indicative offers due")]
    sg = ov["date_suggestions"][0]
    assert sg["source"]["document"] and sg["sid"].startswith("f_")
    assert "Indicative offers" not in json.dumps(ov["key_dates"])
    assert "Indicative offers" not in json.dumps(ov["at_a_glance"]["key_dates"])
    # the old shape of the base (built before this change) shows its dates as suggestions too
    base = V.saved(S)
    old = json.loads(json.dumps(base))
    for it in old["timeline"]:
        it.pop("fid", None)
    old["sec"]["key_dates"] = [{"id": "d0", "label": "x", "date": "2026-03-14", "source": {}}]
    ov = BD.present(S, old)
    assert ov["key_dates"] == [] and len(ov["date_suggestions"]) == 1 and ov["date_suggestions"][0]["sid"].startswith("s_")


def test_accept_keeps_the_source_and_the_person_can_edit_it(S):
    s = _built(S)
    base = V.saved(S)
    sg = _ov(S)["date_suggestions"][0]
    did = DT.accept(S, base, sg["sid"])
    ov = _ov(S)
    assert ov["date_suggestions"] == []
    d = ov["key_dates"][0]
    assert (d["id"], d["date"], d["label"], d["by"]) == (did, "2026-03-14", "Indicative offers due", "accepted")
    assert d["source"]["doc_id"] == sg["source"]["doc_id"]
    assert DT.accept(S, base, sg["sid"]) == did                      # twice: the same date, not two
    DT.edit(S, did, {"label": "Offers in", "date": "2026-03"})
    d = _ov(S)["key_dates"][0]
    assert (d["label"], d["date"], d["by"]) == ("Offers in", "2026-03", "accepted") and d["source"]
    assert len(s.query("SELECT 1 FROM event_log WHERE payload LIKE '%date_accept%'")) == 1


def test_dismiss_hides_it_for_good_and_both_survive_a_rebuild(S):
    _built(S)
    base = V.saved(S)
    sid = _ov(S)["date_suggestions"][0]["sid"]
    DT.dismiss(S, base, sid)
    DT.dismiss(S, base, sid)                                         # again: nothing more written
    assert _ov(S)["date_suggestions"] == [] and _ov(S)["key_dates"] == []
    assert V.build_now(S, Fake())
    ov = _ov(S)
    assert ov["date_suggestions"] == [] and ov["key_dates"] == []
    did = DT.add(S, "2027", "Mine")
    assert V.build_now(S, Fake())
    assert [d["id"] for d in _ov(S)["key_dates"]] == [did]


def test_an_unknown_suggestion_is_refused(S):
    _built(S)
    base = V.saved(S)
    for fn in (lambda: DT.accept(S, base, "f_nope"), lambda: DT.dismiss(S, base, "f_nope")):
        with pytest.raises(DT.UnknownId):
            fn()


def test_accepting_a_date_the_documents_give_in_words_needs_the_person_to_write_it(S):
    _built(S)
    base = json.loads(json.dumps(V.saved(S)))
    base["timeline"].append({"date": "Q3 2026", "what": "Board", "doc_id": None, "document": None,
                             "where": None, "quote": None, "fid": "f_q3"})
    with pytest.raises(ValueError, match="cannot hold"):
        DT.accept(S, base, "f_q3")
    did = DT.accept(S, base, "f_q3", date="2026-09")
    assert any(d["id"] == did and d["date"] == "2026-09" for d in _ov(S)["key_dates"])


# ── Reading ──────────────────────────────────────────────────────────────────────────────

def test_reading_off_shows_the_persons_dates_and_hides_the_suggestions(S):
    from canongraph import reading
    _built(S)
    DT.add(S, "2027-03-31", "Closing")
    assert _ov(S)["date_suggestions"]
    reading.change_settings(S, engine="off")
    ov = _ov(S)
    assert [d["label"] for d in ov["key_dates"]] == ["Closing"] and ov["date_suggestions"] == []
    blk = next(b for t in ov["page"]["tabs"] for b in t["blocks"] if b.get("key") == "keydates")
    assert blk["title"] == "Timeline" and blk["data"] == ov["key_dates"]


def test_the_timeline_block_is_there_with_no_dates(S):
    _built(S)
    ov = _ov(S)
    blk = next(b for t in ov["page"]["tabs"] for b in t["blocks"] if b.get("key") == "keydates")
    assert blk["data"] == [] and blk["title"] == "Timeline"


# ── a redaction ──────────────────────────────────────────────────────────────────────────

def _walk(dd, needle):
    out = []
    for root, _d, fs in os.walk(dd):
        for f in fs:
            try:
                with open(os.path.join(root, f), "rb") as fh:
                    if needle.encode() in fh.read():
                        out.append(f)
            except OSError:
                pass
    return out


def test_redacting_the_source_keeps_the_date_and_label_and_drops_the_pointer(S):
    s = _built(S)
    dd = os.path.dirname(os.path.abspath(s.db_path))
    doc = _doc_id(S)
    base = V.saved(S)
    sg = _ov(S)["date_suggestions"][0]
    mine = DT.add(S, "2027-03-31", "Closing of Larch", "Check with counsel", {"doc_id": doc, "where": "Transaction"})
    took = DT.accept(S, base, sg["sid"])
    DT.edit(S, took, {"label": "Offers due"})
    assert all(d.get("source") for d in _ov(S)["key_dates"])
    S.redact(doc)
    rows = {d["id"]: d for d in _ov(S)["key_dates"]}
    assert rows[mine]["label"] == "Closing of Larch" and rows[mine]["note"] == "Check with counsel"
    assert rows[took]["label"] == "Offers due"
    assert all("source" not in d for d in rows.values())
    ev = json.dumps([e["payload"] for e in s.read_events() if e["kind"] == "overview_fact"])
    assert doc not in ev and "Indicative offers are due" not in ev
    for needle in ("Indicative offers are due on 14 March", "Indicative offers are due"):
        assert _walk(dd, needle) == [], needle
    assert _ov(S)["date_suggestions"] == []        # the document is gone


def test_redacting_a_replaced_sources_successor_does_not_bring_the_old_one_back(S):
    _built(S)
    S.ingest_document("Larch board minutes.md", "# Minutes\n\nBoard meets.", source="Larch board minutes.md")
    a, b = _doc_id(S), _doc_id(S, "board minutes")
    assert a != b
    did = DT.add(S, "2027", "Board", None, {"doc_id": a})
    DT.edit(S, did, {"source": {"doc_id": b}})
    assert _ov(S)["key_dates"][0]["source"]["doc_id"] == b
    S.redact(b)
    assert "source" not in _ov(S)["key_dates"][0]


# ── what AI apps are told ────────────────────────────────────────────────────────────────

def test_the_ai_app_text_lists_the_persons_dates_only(S):
    _built(S)
    assert "Timeline (set by the user)" not in TX.session_text(_ov(S))
    assert "Indicative offers" not in TX.session_text(_ov(S))
    DT.add(S, "2020-01-01", "Old thing")
    for i in range(1, 10):
        DT.add(S, f"2027-0{i}-15", f"Step {i}")
    t = TX.session_text(_ov(S, today=date(2026, 6, 1)))
    line = next(x for x in t.split("\n") if x.startswith("Timeline (set by the user): "))
    items = line.split(": ", 1)[1].split("; ")
    assert len(items) == 8 and items[0] == "2027-01-15 Step 1" and items[7] == "2027-08-15 Step 8"
    assert "Old thing" not in line and "Indicative" not in t
    ov = _ov(S, today=date(2027, 12, 1))
    line = TX.timeline_line(ov["key_dates"])
    assert line.split(": ", 1)[1].split("; ")[0] == "2027-09-15 Step 9"      # past ones, newest first
    assert "Key dates" not in t


# ── the route ────────────────────────────────────────────────────────────────────────────

def test_the_route_adds_edits_removes_accepts_and_dismisses(S):
    _built(S)
    c = _client(S)
    r = _post(c, action="add", date="2027-03", label="Closing", note="n")
    assert r.status_code == 200
    did = r.json()["id"]
    assert r.json()["key_dates"][0]["precision"] == "month" and r.json()["date_suggestions"]
    sid = r.json()["date_suggestions"][0]["sid"]
    assert _post(c, action="edit", id=did, label="Closing day").json()["key_dates"][0]["label"] == "Closing day"
    r = _post(c, action="accept", sid=sid)
    assert r.status_code == 200 and r.json()["date_suggestions"] == [] and len(r.json()["key_dates"]) == 2
    assert _post(c, action="remove", id=did).status_code == 200
    assert _post(c, action="date_dismiss", sid=sid).status_code == 200      # already taken: nothing more written
    assert V.read(S)["key_dates"][0]["by"] == "accepted"
    assert "Timeline (set by the user)" in V.read_text(os.path.dirname(os.path.abspath(S._store().db_path)))


def test_the_route_guards(S, monkeypatch):
    _built(S)
    c = _client(S)
    bad = _post(c, action="add", date="Q1 2027", label="x")
    assert bad.status_code == 400 and "day (2027-03-31)" in bad.text
    assert _post(c, action="add", date="2027", label="").status_code == 400
    assert _post(c, action="add", date="2027", label="x", source={"doc_id": "Larch nope.pdf"}).status_code == 400
    assert _post(c, action="nonsense").status_code == 400
    for body in ({"action": "edit", "id": "zz", "label": "x"}, {"action": "remove", "id": "zz"},
                 {"action": "accept", "sid": "zz"}, {"action": "dismiss", "sid": "zz"}):
        assert _post(c, **body).status_code == 409, body
    assert c.post("/v1/overview/dates", content=b"[1]", headers={"content-type": "application/json"}).status_code == 400
    assert c.post("/v1/overview/dates", content=b"x" * (300 * 1024)).status_code == 413
    rows = S._store().query("SELECT payload FROM event_log WHERE kind = 'overview_fact'")
    assert not any('"date_add"' in r["payload"] for r in rows)
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert _post(c, action="add", date="2027", label="x").status_code == 403


def test_the_served_page_keeps_to_the_contract_schema(S):
    import jsonschema
    schema = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures", "overview.schema.json")))
    _built(S)
    DT.add(S, "2027", "Year plan", None, {"doc_id": _doc_id(S), "where": "p.1"})
    DT.add(S, "2027-03-31", "Closing")
    jsonschema.validate(_ov(S, today=date(2027, 3, 1)), schema)


def test_the_written_out_overview_lists_the_persons_timeline_not_the_documents_dates(S):
    """The Markdown / text export (`build.lines`) wrote the dates found in documents as the
    project's timeline. It writes the person's dates; a suggestion is not in it."""
    _built(S)
    DT.add(S, "2027-03-31", "Closing", "Signing the day before")
    text = "\n".join(BD.lines(_ov(S), markdown=True))
    assert "2027-03-31: Closing (Signing the day before) — set by the user" in text
    assert "Indicative offers due" not in text.split("Timeline and next steps", 1)[1].split("\n\n", 1)[0]


# ── cg195 review ─────────────────────────────────────────────────────────────────────────

def _old_shape(base):
    old = json.loads(json.dumps(base))
    for it in old["timeline"]:
        it.pop("fid", None)
    return old


def test_cg195_a_choice_made_on_a_base_built_before_cg188_holds_after_the_next_build(S):
    # a base built before cg188 has no fact id on its timeline: its suggestions get a stable id from
    # the item. The next build gives the same dates their fact id: what the person dismissed or
    # accepted on the old base must not come back as a suggestion
    _built(S)
    new = V.saved(S)
    old = _old_shape(new)
    sid_old = BD.present(S, old)["date_suggestions"][0]["sid"]
    assert sid_old.startswith("s_")
    DT.dismiss(S, old, sid_old)
    assert BD.present(S, old)["date_suggestions"] == []
    assert BD.present(S, new)["date_suggestions"] == []


def test_cg195_an_accepted_date_from_an_old_base_is_not_offered_again(S):
    _built(S)
    new = V.saved(S)
    old = _old_shape(new)
    sid_old = BD.present(S, old)["date_suggestions"][0]["sid"]
    did = DT.accept(S, old, sid_old)
    ov = BD.present(S, new)
    assert ov["date_suggestions"] == [] and [d["id"] for d in ov["key_dates"]] == [did]
    assert DT.accept(S, new, DT._candidates(new)[0]["sid"]) == did          # not a second date


def test_cg195_reading_off_serves_no_date_the_documents_state(S):
    # the base's `timeline` is the same model-made list as the suggestions, with its quotes: with
    # Reading off it is hidden like them (the person's own dates stay)
    from canongraph import reading
    _built(S)
    DT.add(S, "2027-03-31", "Closing")
    assert _ov(S)["timeline"]
    reading.change_settings(S, engine="off")
    ov = _ov(S)
    assert ov["timeline"] == [] and ov["date_suggestions"] == []
    assert "Indicative offers" not in json.dumps(ov)
    assert [d["label"] for d in ov["key_dates"]] == ["Closing"]


def test_cg195_a_text_saved_before_cg188_does_not_tell_an_ai_app_the_documents_dates(S, tmp_path):
    # the saved text of a project built before cg188 listed the documents' dates as "Key dates";
    # it is kept until the next build, which a settled project may not have for a long time
    d = tmp_path / "derived"
    d.mkdir()
    (d / (V.TEXT_NAME + ".txt")).write_text(
        "Overview of the project 'Larch' (from its documents, as of 2026-11-01):\n"
        "Key documents: Larch IM.md\n"
        "Key dates: 2026-03-14 Indicative offers due; 2026-05-01 Exclusivity\n")
    body = (d / (V.TEXT_NAME + ".txt")).read_text()
    # cg286: a text with no base-version mark (saved before the mark existed) is not served at all
    assert V.read_text(str(tmp_path)) == ""
    # with the current mark, the text is served without its old "Key dates" line
    (d / (V.TEXT_NAME + ".txt")).write_text(f"{V.TEXT_MARK}{V.B.BASE_VERSION}\n{body}")
    out = V.read_text(str(tmp_path))
    assert "Indicative offers" not in out and "Key dates" not in out
    assert "Key documents: Larch IM.md" in out
