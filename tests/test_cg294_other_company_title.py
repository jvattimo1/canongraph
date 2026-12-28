"""cg294 item 4 - a deck titled with another company's name is set aside under that company, with the reason, even
when Reading gave no company name for it and the name is written only a few times. A document that names the subject
(a contract between both, a comparison, a statement of work) is not set aside. Invented data."""
from canongraph.overview import plan as PL, subject as SJ

SUBJ = "Hawthorn Enrollment Systems LLC (HES)"
IM = "Hawthorn Enrollment Systems information memorandum.docx"
LINDEN = "Linden Benefits Product Technology Staffing Strategy.pptx"
LINDEN_HEAD = ("Linden Benefits Product Technology Staffing Strategy\nOur staffing plan.\n"
               "Linden Benefits plans to hire twelve engineers. The product roadmap covers two releases.\n")


def _reg(name, head):
    return {"doc_id": name, "name": name, "head": head}


def _ctx(docs, recs=None, project="Project Fern"):
    reg = [_reg(IM, f"{SUBJ} information memorandum\n{SUBJ} makes enrollment software.\n" * 3)] + docs
    return SJ.analyse(reg, recs or {}, {"name": SUBJ}, {}, project), reg


def test_a_deck_titled_with_another_companys_name_is_listed_under_it_with_the_reason():
    ctx, reg = _ctx([_reg(LINDEN, LINDEN_HEAD)])
    assert ctx.about[LINDEN]["about"] == "other" and ctx.about[LINDEN]["company"] == "Linden Benefits"
    groups = SJ.other_companies(ctx, {d["doc_id"]: d["name"] for d in reg})
    assert [g["name"] for g in groups] == ["Linden Benefits"]
    assert groups[0]["documents"][0]["why"] == "about another company (Linden Benefits)"
    plan = PL.build(None, ctx, docs=[{"doc_id": d["doc_id"], "name": d["name"], "head": d["head"], "chars": 9000, "call": False}
                                     for d in reg], types={}, templates={})
    rec = plan.records[LINDEN]
    assert rec["kind"] == "other_company" and rec["how"] == "about another company (Linden Benefits)"
    assert LINDEN in plan.excluded("systems")


def test_a_document_that_names_the_subject_is_not_set_aside():
    for name, head in (("Linden Benefits and HES Master Agreement.docx", LINDEN_HEAD + "Hawthorn Enrollment Systems LLC (HES) agrees.\n"),
                       ("Linden Benefits Statement of Work.docx", LINDEN_HEAD + "for HES.\n"),
                       ("Linden Benefits Comparison.pptx", LINDEN_HEAD + "Compared with Hawthorn Enrollment Systems.\n"),
                       ("Linden Benefits Product Technology Strategy.pptx", LINDEN_HEAD.replace("Our staffing plan.", "Prepared for HES."))):
        ctx, _ = _ctx([_reg(name, head)])
        assert ctx.about.get(name, {}).get("about") != "other", name


def test_the_adviser_the_code_name_and_the_subjects_short_forms_are_not_another_company():
    recs = {IM: {"answers": [{"id": "company_name", "value": SUBJ}, {"id": "advisers", "value": "Quillwort Advisory"}]}}
    docs = [_reg("Quillwort Advisory Technology Diligence Approach.pptx",
                 "Quillwort Advisory Technology Diligence Approach\nQuillwort Advisory approach.\n"),
            _reg("Project Fern Technology Diligence Plan.pptx", "Project Fern Technology Diligence Plan\nProject Fern plan.\n"),
            _reg("Hawthorn Technology Overview.pptx", "Hawthorn Technology Overview\nHawthorn runs things. Hawthorn grows.\n"),
            _reg("HES Technology Overview.pptx", "HES Technology Overview\nHES runs things. HES grows.\n")]
    ctx, _ = _ctx(docs, recs)
    for d in docs:
        assert ctx.about.get(d["doc_id"], {}).get("about") != "other", d["doc_id"]


def test_a_title_that_is_no_company_is_never_set_aside():
    docs = [_reg("Fiscal Year Budget.xlsx", "Fiscal Year Budget\nLines by quarter.\n"),
            _reg("Linden Benefits Product Staffing.pptx", "Linden Benefits Product Staffing\nOnly named once.\n")]
    ctx, _ = _ctx(docs)
    assert ctx.about.get("Fiscal Year Budget.xlsx", {}).get("about") != "other"
    assert ctx.about.get("Linden Benefits Product Staffing.pptx", {}).get("about") != "other"      # once is a title, not a company
