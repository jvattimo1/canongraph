"""cg332: what re-reading learns about a document starts to count once it has earned it (by the app's own checks),
and stops counting the moment the person says it is not right. Pure checks first, then scripted passes (a fake
provider, no model, no network). Invented data only (ferns, mosses, reeds)."""
import json

import pytest

from canongraph import rereading as RR, rereading_trust as RT, reading
from canongraph.overview import keydocs as K
from tests._calm_memory import calm_memory  # noqa: F401
from tests.test_cg297_rereading import AT, Fake, S, _clock, _on, find, run, fake  # noqa: F401


# -- the checks, pure ---------------------------------------------------------------------------------------------

def _meta(n, value="template", field="status", run="r1", quote="Status: template", name="Fern bed.md"):
    return {f"d{i}": {field: {"value": value, "quote": quote, "run": run, "name": name}} for i in range(n)}


def _none(doc, field):
    return None


def _earned(ev, doc="d0", field="status"):
    return ev["values"][doc][field]


def test_a_value_needs_a_quote_two_passes_and_a_good_record():
    meta = _meta(5)
    trust = {}
    for i in range(5):
        RT.see(trust, f"d{i}", "status", "template", "r1")
        RT.see(trust, f"d{i}", "status", "template", "r2")
    ev = RT.evaluate(meta, trust.get("trust"), _none, at=80)
    r = _earned(ev)
    assert r["earned"] and r["seen_in_passes"] == 2 and r["missing"] == []
    assert any("quote" in w for w in r["why"]) and any("2 passes" in w for w in r["why"])
    meta["d0"]["status"]["quote"] = ""                       # alone: no quote kept
    r = _earned(RT.evaluate(meta, trust.get("trust"), _none, at=80))
    assert not r["earned"] and any("quote" in m for m in r["missing"])


def test_one_pass_is_not_enough_unless_the_file_name_agrees():
    meta = _meta(5, name="Fern bed.md")
    trust = {}
    for i in range(5):
        RT.see(trust, f"d{i}", "status", "template", "r1")
    ev = RT.evaluate(meta, trust.get("trust"), _none, at=80)
    assert not _earned(ev)["earned"] and "only 1 pass" in _earned(ev)["missing"][0]
    meta = _meta(5, name="Fern bed template.md")
    ev = RT.evaluate(meta, trust.get("trust"), _none, at=80)
    assert _earned(ev)["earned"] and any("file's name" in w for w in _earned(ev)["why"])


def test_the_batches_of_one_run_are_one_pass():
    u = {}
    RT.see(u, "d0", "status", "template", "r0abc123b1")
    RT.see(u, "d0", "status", "template", "r0abc123b2")
    assert len(u["trust"]["seen"]["d0|status"]["runs"]) == 1


def test_a_value_that_flips_starts_again():
    u = {}
    RT.see(u, "d0", "status", "template", "r1")
    RT.see(u, "d0", "status", "final", "r2")
    RT.see(u, "d0", "status", "template", "r3")
    assert u["trust"]["seen"]["d0|status"] == {"value": "template", "runs": ["r3"]}
    ev = RT.evaluate(_meta(5, run="r3"), u["trust"], _none, at=80)
    assert not _earned(ev)["earned"] and _earned(ev)["seen_in_passes"] == 1


def test_undoing_or_not_right_stops_it_and_counts_against_the_field():
    meta = _meta(5)
    trust = {}
    for i in range(5):
        RT.see(trust, f"d{i}", "status", "template", "r1")
        RT.see(trust, f"d{i}", "status", "template", "r2")
    assert _earned(RT.evaluate(meta, trust.get("trust"), _none, at=80))["earned"]
    RT.wrong(trust, "d0", "status", "template")
    ev = RT.evaluate(meta, trust.get("trust"), _none, at=80)
    r = _earned(ev)
    assert not r["earned"] and "you said it is not right" in r["missing"]
    assert ev["records"]["status"]["wrong"] == 1 and ev["records"]["status"]["judged"] == 1


def test_a_person_or_a_rule_that_decided_the_field_wins():
    meta = _meta(7)
    trust = {}
    for i in range(7):
        RT.see(trust, f"d{i}", "status", "template", "r1")
        RT.see(trust, f"d{i}", "status", "template", "r2")
    ev = RT.evaluate(meta, trust.get("trust"), lambda d, f: "person" if d == "d0" else ("rule" if d == "d1" else None), at=80)
    assert "you have already decided this field" in _earned(ev, "d0")["missing"]
    assert "a rule has already decided this field" in _earned(ev, "d1")["missing"]
    assert _earned(ev, "d2")["earned"]


@pytest.mark.parametrize("stood,wrong,candidates,good", [
    (0, 0, 4, False),        # nothing judged and fewer than five candidates
    (0, 0, 5, True),         # nothing judged, five candidates
    (2, 1, 5, True),         # cg334: fewer than five judged: one "Not right" does not close the field
    (1, 2, 5, False),        # cg334: fewer than five judged: two "Not right" close it
    (4, 0, 4, False),        # fewer than five judged, fewer than five candidates
    (4, 1, 0, True),         # five judged, 80%
    (3, 2, 9, False),        # five judged, 60%
    (8, 2, 0, True),         # ten judged, 80%
    (7, 3, 0, False),        # ten judged, 70%
])
def test_the_fields_record_decides_with_fewer_and_more_than_five_judgments(stood, wrong, candidates, good):
    t = RT.empty()
    t["judged"]["status"] = {"stood": stood, "wrong": wrong}
    rec = RT._record(t, "status", candidates, 80)
    assert rec["good"] is good and rec["judged"] == stood + wrong


def test_the_percentage_is_one_setting(monkeypatch):
    assert RT.earn_at() == 80
    monkeypatch.setenv("CG_REREAD_EARN_AT", "60")
    assert RT.earn_at() == 60
    monkeypatch.setenv("CG_REREAD_EARN_AT", "nonsense")
    assert RT.earn_at() == 80
    t = RT.empty()
    t["judged"]["status"] = {"stood": 3, "wrong": 2}
    assert RT._record(t, "status", 0, RT.earn_at())["good"] is False
    monkeypatch.setenv("CG_REREAD_EARN_AT", "60")
    assert RT._record(t, "status", 0, RT.earn_at())["good"] is True


def test_a_value_the_person_confirms_earns_without_passes_or_a_record():
    meta = _meta(1)
    trust = {}
    RT.see(trust, "d0", "status", "template", "r1")
    assert not _earned(RT.evaluate(meta, trust.get("trust"), _none, at=80))["earned"]
    assert RT.right(trust, "d0", "status", "template") and not RT.right(trust, "d0", "status", "template")
    r = _earned(RT.evaluate(meta, trust.get("trust"), _none, at=80))
    assert r["earned"] and r["confirmed"]
    assert RT.evaluate(meta, trust.get("trust"), _none, at=80)["records"]["status"]["stood"] == 1
    # ... but never against a decision of the person's or a rule's
    assert not _earned(RT.evaluate(meta, trust.get("trust"), lambda d, f: "rule", at=80))["earned"]


def test_forgetting_a_document_removes_what_names_it():
    u = {}
    RT.see(u, "d0", "status", "template", "r1")
    RT.wrong(u, "d0", "kind", "deal_note")
    RT.right(u, "d0", "about", "Moss")
    assert RT.forget(u, "d0") == 3            # a count of passes, a "not right" and a "right"
    assert not any(k.startswith("d0|") for part in ("seen", "wrong", "right") for k in u["trust"][part])


def test_the_file_name_check_by_field():
    assert RT.name_agrees("Fern bed template.md", "status", "template")
    assert not RT.name_agrees("Fern bed.md", "status", "template")
    assert not RT.name_agrees("Moss Holdings plan.md", "about", "Moss Holdings Group")     # cg334: never by the name
    assert RT.name_agrees("Reed budget 2025.xlsx", "period", "FY2025")
    assert not RT.name_agrees("Reed budget.xlsx", "purpose", "budget")


# -- scripted passes ---------------------------------------------------------------------------------------------

def _beds(S, n=6, extra=""):
    names = []
    for i in range(n):
        nm = f"Fern bed {i}.md"
        S.ingest_document(nm, f"# Fern bed {i}\n\nThe fern bed {i} has {10 + i} plants. Status: template number {i}, a draft kept by Fern Gardens.{extra}\n",
                          source=nm)
        AT[nm] = float(i + 1)
        names.append(nm)
    return names


def _status_reply(pr, value="template", n=6, field="status"):
    return {"meta": [{"doc": find(pr, f"bed {i} has", "d"), "field": field, "value": value,
                      "quote": f"template number {i}, a draft kept by Fern Gardens"} for i in range(n)]}


def _two_passes(S, fake, **kw):
    names = _beds(S)
    _on(S)
    fake.reply = lambda pr: _status_reply(pr, **kw)
    run(S)
    _beds(S, extra=" Revised once.")
    run(S)
    return names


def test_two_passes_that_read_the_documents_earn_a_status(S, fake):
    names = _two_passes(S, fake)
    snap = RT.snapshot(S)
    assert sorted(snap["status"]) == sorted(names) and set(snap["status"].values()) == {"template"}
    n = RT.details(S, names[0])
    assert n[0]["earned"] and n[0]["seen_in_passes"] == 2 and "seen in 2 passes" in n[0]["because"]
    assert "not chosen as a key document" in n[0]["effect"]


def test_one_pass_alone_earns_nothing_and_changes_nothing(S, fake):
    names = _beds(S)
    _on(S)
    fake.reply = lambda pr: _status_reply(pr)
    run(S)
    assert RR.load(S)["meta"][names[0]]["status"]["value"] == "template"        # still shown as an annotation
    assert RT.snapshot(S)["status"] == {} and RT.earned_status(S) == {}


def test_a_value_that_flips_between_passes_never_earns(S, fake):
    _beds(S)
    _on(S)
    fake.reply = lambda pr: _status_reply(pr, value="template")
    run(S)
    _beds(S, extra=" Revised once.")
    fake.reply = lambda pr: _status_reply(pr, value="final")
    run(S)
    _beds(S, extra=" Revised twice.")
    fake.reply = lambda pr: _status_reply(pr, value="template")
    run(S)
    assert RT.snapshot(S)["status"] == {}


def test_undo_stops_the_effect_at_once_and_is_not_made_again_without_new_evidence(S, fake):
    names = _two_passes(S, fake)
    assert len(RT.earned_status(S)) == 6
    # "Not right" on one of them
    assert RR.judge_meta(S, names[0], "status", "not-right")
    snap = RT.snapshot(S)
    assert names[0] not in snap["status"]
    assert snap["records"]["status"]["wrong"] == 1 and snap["records"]["status"]["percent"] == 0
    assert set(snap["status"]) == set(names[1:])                 # cg334: one "Not right" alone does not close the field
    assert names[0] not in RR.load(S)["meta"]
    # the same evidence: not made again
    fake.reply = lambda pr: _status_reply(pr)
    RR.run(S, click=True)
    assert names[0] not in RR.load(S)["meta"] and names[0] not in RT.earned_status(S)
    # four values the person confirms bring the record to 4 of 5 (80%): the others earn again, the undone one does not
    for d in names[1:5]:
        assert RR.judge_meta(S, d, "status", "right")
    snap = RT.snapshot(S)
    assert snap["records"]["status"]["percent"] == 80 and snap["records"]["status"]["good"]
    assert set(snap["status"]) == set(names[1:])


def test_the_run_undo_counts_as_the_persons_judgment(S, fake):
    names = _two_passes(S, fake)
    first = RR.runs(S)[-1]                                       # the run that made the notes
    assert RR.undo_run(S, first["id"]) == 6
    assert RR.load(S)["trust"]["judged"]["status"]["wrong"] == 6
    assert RR.load(S)["meta"] == {} and RT.earned_status(S) == {}


def test_a_field_with_a_bad_record_earns_nothing_more(S, fake):
    names = _two_passes(S, fake)
    for d in names[:3]:                                          # 3 wrong of 3 judged: 0%
        RR.judge_meta(S, d, "status", "not-right")
    snap = RT.snapshot(S)
    assert snap["records"]["status"]["good"] is False and snap["status"] == {}
    assert any("record" in m for m in snap["values"][names[3]]["status"]["missing"])


def test_right_earns_one_value_and_counts_for_the_record(S, fake):
    names = _beds(S, n=2)
    _on(S)
    fake.reply = lambda pr: _status_reply(pr, n=2)
    run(S)
    assert RT.earned_status(S) == {}
    assert RR.judge_meta(S, names[0], "status", "right")
    snap = RT.snapshot(S)
    assert list(snap["status"]) == [names[0]] and snap["records"]["status"]["stood"] == 1


def test_the_switch_makes_everything_an_annotation_at_once(S, fake):
    names = _two_passes(S, fake)
    assert RT.switch(S) and len(RT.earned_status(S)) == 6 and RT.affected(S)["count"] == 6
    RR.save_settings(S, act=False)
    assert RR.settings(S)["act"] is False
    assert RT.earned_status(S) == {} and RT.affected(S)["count"] == 0
    assert RT.search_weights(S, names) == {} and RT.notes_for_apps(S) == "" and RT.note_for_document(S, names[0]) == ""
    assert RR.load(S)["meta"][names[0]]["status"]["value"] == "template"           # still shown
    RR.save_settings(S, act=True)
    assert len(RT.earned_status(S)) == 6
    with pytest.raises(ValueError):
        RR.save_settings(S, act="yes")


def test_the_effects_are_listed_per_document_and_the_apps_are_told(S, fake):
    names = _two_passes(S, fake)
    line = RT.notes_for_apps(S, cap=400)
    assert line.startswith("Re-reading found") and "Fern bed 0.md is a template" in line and len(line) <= 400
    assert len(RT.notes_for_apps(S, cap=90)) <= 90
    assert RT.note_for_document(S, names[0]).startswith("re-reading found this is a template")
    assert RT.search_weights(S, names + ["other"]) == {d: RT.SEARCH_FACTOR for d in names}


def test_an_earned_draft_does_not_lower_search_only_a_template_does(S, fake):
    names = _two_passes(S, fake, value="draft")
    assert len(RT.earned_status(S)) == 6 and set(RT.earned_status(S).values()) == {"draft"}
    assert RT.search_weights(S, names) == {}


def test_forgetting_a_document_removes_the_value_and_its_effects(S, fake):
    names = _two_passes(S, fake)
    dd = S._resolved().data_dir
    assert RR.forget_document(dd, names[0]) >= 1
    u = RR.load(S)
    assert names[0] not in u["meta"] and not any(k.startswith(names[0] + "|") for p in ("seen", "wrong", "right") for k in u["trust"][p])
    assert names[0] not in RT.earned_status(S)
    assert names[0] not in json.dumps(u)


def test_the_archive_and_the_export_carry_the_understanding_with_its_trust(S, fake, tmp_path, monkeypatch):
    import zipfile
    from canongraph import portable as PT, profile as P, project_archive as PA
    _two_passes(S, fake)
    root = P.profile_dir("larch")
    assert RR._dir(S).parent == __import__("pathlib").Path(root)
    files, _dirs = PA._scan(str(root))
    assert "rereading/understanding.json" in {f["path"] for f in files}          # an archive packs the whole folder
    monkeypatch.setenv("CANONGRAPH_EXPORT_DIR", str(tmp_path / "out"))
    out = PT.export_archive("larch")
    with zipfile.ZipFile(out["path"]) as z:
        assert "rereading/understanding.json" in z.namelist() and "rereading/understanding.json" in out["manifest"]["files"]
        u = json.loads(z.read("rereading/understanding.json"))
    assert u["trust"]["seen"]["Fern bed 0.md|status"]["runs"] and u["meta"]["Fern bed 0.md"]["status"]["value"] == "template"
    assert PT._safe_member("rereading/understanding.json") and not PT._safe_member("rereading/runs.json")


# -- the effects ---------------------------------------------------------------------------------------------------

def test_a_template_yields_to_the_final_it_stands_beside_and_stays_searchable():
    reg = [{"doc_id": "a", "name": "Fern plan template.md", "role": None},
           {"doc_id": "b", "name": "Fern plan final.md", "role": None},
           {"doc_id": "c", "name": "Moss budget draft.md", "role": None}]
    assert K.covered_apart(reg, {"a": "template", "c": "draft"}) == {"a"}           # the draft stands alone: kept
    reg[2]["role"] = reg[0]["role"] = "cim"
    reg.append({"doc_id": "d", "name": "Other.md", "role": "cim"})
    assert K.covered_apart(reg, {"a": "template", "c": "draft"}) == {"a", "c"}      # another covers the same role


def test_an_earned_template_is_not_chosen_while_a_final_covers_the_same_ground(S):
    S.ingest_document("Fern plan final.md", "# Fern plan\n\n" + "The fern collection has many beds and each bed is tended "
                      "by the garden team through the year. " * 8, source="Fern plan final.md")
    S.ingest_document("Fern plan template.md", "# Plan template\n\n" + "Replace this line with the reeds you will plant, "
                      "their number, and the pond where they grow. " * 8, source="Fern plan template.md")
    store = S._store()
    before = {d["doc_id"] for d in K.choose(store)["key"]}
    after = {d["doc_id"] for d in K.choose(store, apart={"Fern plan template.md": "template"})["key"]}
    assert "Fern plan template.md" in before and "Fern plan template.md" not in after and "Fern plan final.md" in after
    assert len(store.query("SELECT doc_id FROM document WHERE doc_id = ?", ("Fern plan template.md",))) == 1    # still there


def test_an_earned_about_sets_the_document_aside_like_the_persons_word_but_theirs_wins(S, monkeypatch, fake):
    from canongraph.overview import build as BD, subject as SJ
    S.ingest_document("Fern plan.md", "# Fern plan\n\nThe fern plan covers Fern Gardens.\n", source="Fern plan.md")
    S.ingest_document("Moss plan.md", "# Moss plan\n\nThe moss plan covers Moss Holdings.\n", source="Moss plan.md")
    _on(S)
    calls = fake.calls
    monkeypatch.setattr(RT, "earned_other", lambda S_, names: {
        "Moss plan.md": {"about": "other", "company": "Moss Holdings", "by": "re-reading"},
        "Fern plan.md": {"about": "other", "company": "Moss Holdings", "by": "re-reading"}})
    from canongraph.overview import personal as PS
    PS.set_doc_about(S, "Fern plan.md", "subject")                    # the person's word wins
    sel = BD.select(S, S._store())
    about = sel["ctx"].about
    assert about["Moss plan.md"]["by"] == "re-reading" and about["Moss plan.md"]["company"] == "Moss Holdings"
    assert about["Fern plan.md"]["about"] == "subject" and about["Fern plan.md"]["by"] == "you"
    aside = SJ.other_companies(sel["ctx"], {"Moss plan.md": "Moss plan.md"})
    assert aside[0]["documents"][0]["why"] == "set aside: re-reading found it is about Moss Holdings"
    assert fake.calls == calls                                        # no model call, no build started


def test_earned_other_keeps_only_another_company(S, fake):
    names = _two_passes(S, fake, value="Fern Gardens", field="about")
    got = RT.earned_other(S, ["Moss Holdings"])
    assert set(got) == set(names) and got[names[0]]["by"] == "re-reading" and got[names[0]]["company"] == "Fern Gardens"
    assert RT.earned_other(S, ["Fern Gardens"]) == {}                 # that is the project's own company
    assert RT.earned_other(S, None) == {}                             # no subject known: nothing is set aside
    RR.save_settings(S, act=False)
    assert RT.earned_other(S, ["Moss Holdings"]) == {}


def test_an_earned_kind_fills_the_type_where_no_rule_found_one(S, fake):
    from canongraph.doctypes import fold
    names = _two_passes(S, fake, value="deal_note", field="kind")
    t = fold.types(S._store())
    assert {t[d]["basis"] for d in names} == {"re-reading"} and {t[d]["type"] for d in names} == {"deal_note"}
    assert fold.type_of(S._store(), names[0])["type"] == "deal_note"
    RR.save_settings(S, act=False)
    assert fold.types(S._store())[names[0]]["type"] == "other"


def test_a_kind_a_rule_found_is_never_replaced(S, fake):
    from canongraph.doctypes import fold
    S.ingest_document("Fern lease agreement.md", "# Lease agreement\n\nThis lease agreement is made between the parties. " * 4,
                      source="Fern lease agreement.md")
    ruled = fold.types(S._store())["Fern lease agreement.md"]
    assert ruled["basis"] != "default"
    S._store().__dict__["_earned_kinds"] = {"Fern lease agreement.md": "deal_note"}
    assert fold.types(S._store())["Fern lease agreement.md"]["type"] == ruled["type"]


def test_no_extra_model_call_from_earning_or_its_effects(S, fake):
    _two_passes(S, fake)
    n = fake.calls
    RT.snapshot(S), RT.affected(S), RT.earned_status(S), RT.earned_other(S, ["x"]), RT.notes_for_apps(S)
    RR.judge_meta(S, "Fern bed 0.md", "status", "right")
    assert fake.calls == n


def test_the_notes_endpoint_lists_a_documents_notes_with_why(S, fake):
    names = _two_passes(S, fake)
    notes = RT.details(S, names[1])
    assert [n["field"] for n in notes] == ["status"] and notes[0]["earned"] and notes[0]["why"]
    assert RT.details(S, "nothing here") == []


def test_an_earned_template_waits_behind_the_final_in_search_but_is_never_removed(S, fake, monkeypatch):
    monkeypatch.setattr(RT, "SEARCH_FACTOR", 0.1)      # the real factor (0.8) moves a passage down by a quarter of its place; make it plain here
    body = "Fern beds need water every week in the dry months, and the ferns like shade.\n"
    S.ingest_document("A fern guide.md", "# Fern guide\n\n" + body, source="A fern guide.md")
    S.ingest_document("Z fern guide.md", "# Fern guide\n\n" + body, source="Z fern guide.md")
    _on(S)
    fake.reply = lambda pr: {"meta": [{"doc": find(pr, "Fern beds need water", "d"), "field": "status", "value": "template",
                                       "quote": "Fern beds need water every week"}]}
    # the reply names one handle; the first document that holds the words is the one the note is about
    run(S)
    noted = [d for d, f in RR.load(S)["meta"].items() if "status" in f]
    assert len(noted) == 1
    ids = lambda: [p["doc_id"] for p in S.search("fern beds water every week", top_k=5, rerank=False)["passages"]]
    RR.save_settings(S, act=False)
    off = ids()
    RR.judge_meta(S, noted[0], "status", "right")                       # the person's word: it counts at once
    RR.save_settings(S, act=True)
    on = ids()
    assert set(on) == set(off) == {"A fern guide.md", "Z fern guide.md"}      # never removed
    assert on[-1] == noted[0]                                           # the factor is small: it moves a passage a few places only here made large
    RR.save_settings(S, act=False)
    assert S.search("fern beds water every week", top_k=5, rerank=False)["passages"][0]["doc_id"] in off


def test_an_ai_app_is_told_in_read_and_in_the_overview_text_within_the_budget(S, fake, monkeypatch):
    from canongraph import slim
    from canongraph.overview import build as BD, text as TX, view as VW
    names = _two_passes(S, fake)
    reply, _meta_ = slim._read(names[0], None, 0, None)
    assert "note: re-reading found this is a template (seen in 2 passes)" in reply
    body = {}
    monkeypatch.setattr(VW, "saved", lambda S_: {"state": "ready"})
    monkeypatch.setattr(BD, "present", lambda S_, base: {"header": {"project": "ferns"}, "as_of": "2026-12-09"})
    monkeypatch.setattr(VW, "write_text", lambda S_, s, t: body.setdefault("t", t))
    VW.refresh_text(S)
    assert "Re-reading found" in body["t"] and "Fern bed 0.md is a template" in body["t"] and len(body["t"]) <= TX.CAP
    RR.save_settings(S, act=False)
    body.clear()
    VW.refresh_text(S)
    assert "Re-reading found" not in body["t"]
    slim_off, _m = slim._read(names[0], None, 0, None)
    assert "re-reading found" not in slim_off


def test_a_word_the_person_gave_about_a_document_wins_over_an_earned_value(S, fake):
    from canongraph.overview import personal as PS
    names = _two_passes(S, fake, value="Fern Gardens", field="about")
    assert set(RT.snapshot(S)["about"]) == set(names)
    PS.set_doc_about(S, names[0], "subject")
    snap = RT.snapshot(S)
    assert names[0] not in snap["about"] and "you have already decided this field" in snap["values"][names[0]]["about"]["missing"]
    assert len(snap["about"]) == 5


def test_a_kind_the_person_set_wins_over_an_earned_one(S, fake):
    from canongraph.doctypes import fold
    names = _two_passes(S, fake, value="deal_note", field="kind")
    assert set(RT.snapshot(S)["kind"]) == set(names)
    S.set_document_type(names[0], "contract")                              # the person's word
    snap = RT.snapshot(S)
    assert names[0] not in snap["kind"] and "you have already decided this field" in snap["values"][names[0]]["kind"]["missing"]
    t = fold.types(S._store())
    assert t[names[0]]["type"] == "contract" and t[names[0]]["basis"] == "user"
    assert t[names[1]]["type"] == "deal_note" and t[names[1]]["basis"] == "re-reading"


def test_an_earned_period_dates_a_document_that_has_no_date_of_its_own_and_only_that(S, fake):
    from canongraph.docdates import fold as DF, service as DS
    names = _beds(S, n=1)
    S.ingest_document("Fern budget 2024-05-10.md", "# Fern budget\n\nThe fern budget is 500. Status: template number 9.\n",
                      source="Fern budget 2024-05-10.md")
    AT["Fern budget 2024-05-10.md"] = 9.0
    assert DF.dates(S._store())[names[0]] is None and DF.dates(S._store())["Fern budget 2024-05-10.md"]
    dated_before = DF.dates(S._store())["Fern budget 2024-05-10.md"]
    _two_passes_for_period(S, fake)
    for doc in (names[0], "Fern budget 2024-05-10.md"):                  # the person confirms both (a field with no record yet)
        assert RR.judge_meta(S, doc, "period", "right")
    d = DF.dates(S._store())
    assert d[names[0]]["basis"] == "re-reading" and "2025" in d[names[0]]["display"]
    assert d["Fern budget 2024-05-10.md"] == dated_before                 # its own date stands
    assert DS.lite(d[names[0]])["basis"] == "re-reading"
    assert DF.sort_key(d[names[0]]) > DF.sort_key(dated_before)            # ordered by it among versions
    RR.save_settings(S, act=False)
    assert DF.dates(S._store())[names[0]] is None
    RR.save_settings(S, act=True)
    assert RT.details(S, names[0])[0]["effect"].startswith("its period is used to order it")


def _two_passes_for_period(S, fake):
    _on(S)
    fake.reply = lambda pr: {"meta": [{"doc": find(pr, f"bed {i} has", "d"), "field": "period", "value": "March 2025",
                                       "quote": f"template number {i}"} for i in range(1)]
                             + [{"doc": find(pr, "fern budget is 500", "d"), "field": "period", "value": "March 2025",
                                 "quote": "template number 9"}]}
    run(S)
    run_again = _beds(S, n=1, extra=" Revised once.")
    S.ingest_document("Fern budget 2024-05-10.md", "# Fern budget\n\nThe fern budget is 500. Status: template number 9. Revised.\n",
                      source="Fern budget 2024-05-10.md")
    run(S)
    return run_again
