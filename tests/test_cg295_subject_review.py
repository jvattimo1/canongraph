"""cg295 - review of cg293 (the subject's short forms). Invented names only (plants and trees).

Initials worked out from the name that spell a business acronym or an ordinary word ("Cedar Resource Management" ->
"CRM", "Nettle Elm Timber" -> "NET") made every document that writes "CRM" or "net" a mention of the subject: a
second company's deck was read as the subject's. A bracket that names the acquirer in another language
("filiale de Linden") became a name of the subject."""
from canongraph.overview import subject as SJ


def _subj(name):
    return {"name": name, "by": "documents", "names": SJ._forms(name, [])}


def test_initials_that_are_an_acronym_or_a_word_are_no_name_of_the_subject():
    assert "CRM" not in SJ._forms("Cedar Resource Management LLC", [])
    assert "NET" not in SJ._forms("Nettle Elm Timber Inc", [])
    assert "ASP" not in SJ._forms("Alder Systems Holding And Partners", [])
    assert "LES" in SJ._forms("Larch Enrollment Solutions LLC", [])            # cg293's own case stays
    assert "CRM" in SJ._forms("Cedar Resource Management LLC (CRM)", [])         # the document's own word stays


def test_a_second_companys_deck_that_writes_the_acronym_is_not_the_subjects():
    s = _subj("Cedar Resource Management LLC")
    rx = SJ.matcher(s["names"])
    doc = {"doc_id": "x", "name": "Linden Benefits Sales Strategy.pptx",
           "head": "Linden Benefits Sales Strategy\nLinden Benefits will replace its CRM next year.\n"}
    assert SJ.cheap(doc, rx, {}) == ("unknown", None)
    assert SJ.count(SJ.fold("Net revenue grew; the net margin fell."), SJ.matcher(_subj("Nettle Elm Timber Inc")["names"])) == 0


def test_a_bracket_naming_the_acquirer_in_another_language_gives_no_name():
    for n in ("Larch Co (filiale de Linden)", "Larch Co (Tochter der Linden Gruppe)", "Larch Co (owned by Linden)",
              "Larch Co (part of Linden)", "Larch Co (Linden division)", "Larch Co (grupo Linden)"):
        forms = SJ._forms(n, [])
        assert forms[1:] == ["Larch Co"], (n, forms)
        assert not SJ.same_company("Linden", forms) and not SJ.family("Linden", {"names": forms})
    # a former name is still the company
    assert "Linden Labs" in SJ._forms("Sorrel Willow Birch (formerly Linden Labs)", [])


def test_the_short_name_with_a_region_is_the_subjects_group_company_not_another():
    s = _subj("Larch Enrollment Solutions LLC (LES)")
    for n in ("LES North", "LES UK Ltd", "LES Europe GmbH"):
        assert SJ.family(n, s), n
    assert not SJ.family("LES Logistics", s) and not SJ.family("LES Consulting", s)
    reg = [{"doc_id": "im", "name": "Larch Enrollment Solutions information memorandum.docx",
            "head": "Larch Enrollment Solutions LLC (LES) information memorandum\n" * 3},
           {"doc_id": "n", "name": "LES North regional review.docx", "head": "LES North regional review\nLES North grew.\n"}]
    recs = {"im": {"answers": [{"id": "company_name", "value": "Larch Enrollment Solutions LLC (LES)"}]},
            "n": {"answers": [{"id": "company_name", "value": "LES North"}]}}
    ctx = SJ.analyse(reg, recs, None, {}, "Project Fern")
    assert ctx.about.get("n", {}).get("about") != "other"


def test_a_product_tool_adviser_or_working_file_at_the_start_of_a_title_is_no_other_company():
    from tests.test_cg294_other_company_title import LINDEN, LINDEN_HEAD, _ctx, _reg
    docs = [_reg("Cloudberry Cloud Cost Report.xlsx", "Cloudberry Cloud Cost Report\nService | Month | Cost\n"
                 "Cloudberry Cloud Storage | Jan | 1,200\nCloudberry Cloud Cost total 4,600\n"),
            _reg("Sorrel Chat Meeting Notes.docx", "Sorrel Chat Meeting Notes\nRecorded in Sorrel Chat.\nSorrel Chat transcript follows.\n"),
            _reg("Bramble Sheets Model.xlsx", "Bramble Sheets Model\nRevenue 41.2 45.3\nBramble Sheets export v2\n"),
            _reg("Hornbeam Partners Legal Due Diligence Findings.pdf", "Hornbeam Partners Legal Due Diligence Findings\n"
                 "Hornbeam Partners LLP\nHornbeam Partners reviewed 40 contracts.\n")]
    ctx, _ = _ctx(docs + [_reg(LINDEN, LINDEN_HEAD)])
    for d in docs:
        assert ctx.about.get(d["doc_id"], {}).get("about") != "other", d["doc_id"]
    assert ctx.about[LINDEN]["company"] == "Linden Benefits"           # cg294's own case stays set aside
