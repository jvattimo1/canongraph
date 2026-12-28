"""cg295 - review of cg294 item 1 (a template feeds nothing). Cases that broke the rule, invented data only
(plant and tree names): a REAL document classed as a template and its facts dropped, a template that escaped, and
the person's word (a pin, "about the company") losing to the rule in the pages' plan."""
from canongraph.overview import personal as PS, plan as PL, template as TP
from tests.test_cg167_overview import S, _on  # noqa: F401
from tests.test_cg294_template import IM, IM_TEXT, SHELL, V1, _shell

PARA = ("Hawthorn Enrollment Systems runs its enrollment platform on Quillwort, hosted in two server rooms. "
        "Revenue grew 14% in FY2024 to $41.2m and the team of 120 engineers maintains 34 applications. ")
APPENDIX = ("\nAppendix C - Interview form\nInterviewee: [Name]\nDate: [Date]\nCompany: [Company]\nRole: TBD\n"
            "Rating (H / M / L): ____\nInsert notes here\nBudget: $X\nShare: X%\n" + "." * 1200) * 6


# ── a real document is never a template ─────────────────────────────────────────────────────

def test_a_real_report_whose_appendix_holds_blank_forms_is_no_template():
    # every placeholder sits in the last pages: six of 32 pages, though six forms and 51 placeholders
    assert not TP.is_template("Hawthorn Technology Diligence Report.pdf", PARA * 200 + "\nStatus: TBD\n" * 3 + APPENDIX)
    assert not TP.is_template("Hawthorn Technology Diligence Report.pdf", PARA * 50 + APPENDIX)


def test_a_request_list_with_a_priority_legend_is_no_template():
    # "Not Started" and "TBD" are a tracker's status cells: one form, not two
    rows = "".join(f"{i}. Please provide the {w} documentation | Owner: Hawthorn IT | Not Started | Priority H / M / L | TBD\n"
                   for i, w in enumerate(["network", "security", "hosting", "backup", "licence"] * 60))
    assert not TP.is_template("HES IT Request List.xlsx", rows + "\nCompany: [Company]\n")


def test_a_draft_agreement_named_draft_v0_keeps_the_full_bar():
    ct = ("This Master Services Agreement is between [Company] and Hawthorn Enrollment Systems LLC. "
          "[Company] shall pay the fees set out in Schedule [X] within XX days. The Fee is $[*]. "
          "Commencement Date: [Date]. Term: TBD. Notices to [Name] at [Address]. " + PARA * 3 + "\n") * 15
    assert not TP.is_template("HES Master Services Agreement draft v0.docx", ct)
    # a deck of the same placeholders with the same name mark is still one (the mark lowers the bar)
    thin = "\n\n".join(f"Slide {i}\n[Target] plan X% / $X\n" + "Prose. " * 150 for i in range(6))
    assert TP.is_template("deck draft v0.pptx", thin)


def test_a_deck_grown_out_of_the_template_and_mostly_filled_is_no_template():
    slides = []
    for i in range(100):
        if i % 5 == 0:
            slides.append(f"Slide {i}\n[Target] spends X% of revenue on IT; cost $X; risk H / M / L; Not Started\n" + "x " * 250)
        else:
            slides.append(f"Slide {i}\n" + PARA * 3)
    assert not TP.is_template("Project Fern Technology Diligence (v3).pptx", "\n".join(slides))


# ── a template that escaped ─────────────────────────────────────────────────────────────────

def test_a_short_template_and_a_template_in_another_language_are_templates():
    few = "\n".join(f"Slide {i}\n[Target] X% $X H / M / L TBD\n" + "y " * 200 for i in range(3))
    assert TP.is_template("Fern Tech DD.pptx", few)                 # one page of text only: every page holds them
    de = "\n".join(f"Folie {i}\n[Zielunternehmen] plant X % Wachstum, X EUR Ausgaben; Produkt A | Produkt B; H / M / N; "
                   "Nicht begonnen; Hier einfügen\n" + "z " * 300 for i in range(60))
    assert TP.is_template("Fern TDD Vorlage.pptx", de)


# ── the person's word wins, in every plan ───────────────────────────────────────────────────

def _project(S):  # noqa: F811
    _on(S)
    S.ingest_document(IM, IM_TEXT, source=IM)
    S.ingest_document(SHELL, _shell(), source=SHELL)
    S.ingest_document(V1, _shell("Hawthorn Enrollment Systems"), source=V1)


def test_a_pinned_document_or_one_the_person_says_is_the_companys_is_never_a_template(S):  # noqa: F811
    _project(S)
    store = S._store()
    assert PL.build(store, None).kind(V1) == "template"
    PS.pin(S, V1, True)
    PS.set_doc_about(S, SHELL, "subject")
    plan = PL.build(store, None)                      # the pages' plan, built with no context
    assert plan.kind(V1) != "template" and plan.kind(SHELL) != "template"
    assert V1 not in plan.excluded("systems") and SHELL not in plan.excluded("systems")
