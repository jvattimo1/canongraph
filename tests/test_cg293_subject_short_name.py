"""cg293 - the subject's own short name is the subject. A memorandum names the company "Larch Enrollment
Solutions LLC (LES)"; every other document calls it "LES". Those documents were set aside as another company's,
and the Overview was written from the files of a second company added for a merger question.
Invented data only."""
from canongraph.overview import subject as SJ

FULL = "Larch Enrollment Solutions LLC (LES)"


def _subj(name=FULL):
    return {"name": name, "by": "documents", "names": SJ._forms(name, [])}


def test_the_short_name_in_brackets_and_the_initials_are_forms_of_the_name():
    assert SJ._forms(FULL, []) == [FULL, "Larch Enrollment Solutions LLC", "LES"]
    assert SJ._forms('Sorrel Systems Inc. ("Sorrel")', [])[-1] == "Sorrel"
    assert "JBN" in SJ._forms("Juniper Bank of the North (hereinafter JBN)", [])
    assert "LES" in SJ._forms("Larch Enrollment Solutions LLC", [])            # initials, no bracket needed


def test_a_bracket_that_names_nothing_gives_no_name():
    assert SJ._forms("Larch Parking B.V. (the Company)", []) == ["Larch Parking B.V. (the Company)", "Larch Parking B.V."]
    forms = SJ._forms("Tamarisk Corp (together with its subsidiaries, the Group)", [])
    assert forms[1] == "Tamarisk Corp" and len(forms) == 2
    assert SJ._forms("Alder Freight Holdings Ltd", []) == ["Alder Freight Holdings Ltd"]      # two words: no initials
    assert SJ._forms("Birch & Linden GmbH", []) == ["Birch & Linden GmbH"]


def test_a_document_about_the_short_name_is_about_the_subject():
    s = _subj()
    assert SJ.same_company("LES", s["names"]) and SJ.same_company("Larch Enrollment Solutions", s["names"])
    assert SJ.family("LES", s)
    assert not SJ.same_company("Linden Benefits Inc", s["names"]) and not SJ.family("Linden Benefits", s)
    assert not SJ.same_company("LEX", s["names"])
    # a few letters are the company only as the whole name, before a legal suffix or a bracket
    assert SJ.same_company("LES LLC", s["names"]) and SJ.same_company("LES (the Company)", s["names"])
    assert not SJ.same_company("LES Logistics", s["names"]) and not SJ.same_company("LES Abroad Inc", s["names"])


def test_the_persons_own_name_for_the_company_gets_its_short_forms_too():
    got = SJ.subject_of([], {"name": FULL, "aliases": ["Larch Enroll"]}, "Project Fern")
    assert got["by"] == "you" and {"LES", "Larch Enroll"} <= set(got["names"])


def test_documents_that_use_the_short_name_vote_for_the_subject():
    metas = [{"doc_id": "a", "name": "IM.pdf", "role": "information_memorandum", "priority": 1, "company": FULL},
             {"doc_id": "b", "name": "b.xlsx", "role": None, "priority": 5, "company": "LES"},
             {"doc_id": "c", "name": "c.pptx", "role": None, "priority": 5, "company": "Linden Benefits"}]
    got = SJ.subject_of(metas, None, "Project Fern")
    assert got["name"] == FULL and "LES" in got["names"]
