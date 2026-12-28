"""A place copied from search or read passes the citation check, endings and all; a place the document
cannot have does not. Invented data only."""
import re

import pytest

pytest.importorskip("docx")
openpyxl = pytest.importorskip("openpyxl")

from canongraph.templates.service import _Checker  # noqa: E402
from tests.test_templates_surface import S, call  # noqa: E402,F401


@pytest.fixture()
def docs(S, tmp_path):  # noqa: F811
    import docx
    d = docx.Document()
    d.add_heading("Fee schedule", 1)
    d.add_paragraph("The hosting fee is 61,000 a month.")
    d.add_heading("Term & renewal", 2)
    d.add_paragraph("It renews on 1 March 2027.")
    d.save(tmp_path / "contract.docx")
    (tmp_path / "n.md").write_text("# Alpha\n\nfirst words on 1 March 2027\n\n## Beta: costs\n\nhosting costs 61,000\n")
    wb = openpyxl.Workbook()
    wb.active.title = "Rates"
    wb.active.append(["Item", "Fee"])
    wb.active.append(["Hosting", 61000])
    wb.save(tmp_path / "rates.xlsx")
    for f in ("contract.docx", "n.md", "rates.xlsx"):
        S.ingest_file(str(tmp_path / f))
    return S


def test_every_place_search_prints_passes(docs):
    check = _Checker(docs._store())
    seen = set()
    for q in ("hosting fee", "renews", "61,000", "Agreed", "fee stays"):
        for m in re.finditer(r"(\S+\.(?:docx|md|xlsx|vtt)) · ([^\n]+)", call(docs, "search", {"query": q})):
            seen.add((m[1], m[2].strip()))
    assert seen
    bad = [(d, loc) for d, loc in sorted(seen) if check({"doc": d, "loc": loc, "quote": ""})]
    assert not bad


@pytest.mark.parametrize("doc, loc", [
    ("contract.docx", "Fee schedule, para 1 (2027-03-01)"), ("contract.docx", "table 1"),
    ("contract.docx", "paragraph 2"), ("contract.docx", "body"), ("rates.xlsx", "Rates!B2"),
    ("call.vtt", "00:05"),
])
def test_a_place_the_document_has_passes(docs, doc, loc):
    assert _Checker(docs._store())({"doc": doc, "loc": loc, "quote": ""}) is None


@pytest.mark.parametrize("doc, loc", [
    ("rates.xlsx", "Rates!Z99"), ("call.vtt", "59:59"), ("contract.docx", "page 40"),
    ("contract.docx", "Payment terms, para 2 (2027-03-01)"),
])
def test_a_place_the_document_cannot_have_does_not(docs, doc, loc):
    assert _Checker(docs._store())({"doc": doc, "loc": loc, "quote": ""})


def test_a_quote_in_curly_marks_is_found(docs):
    c = {"doc": "contract.docx", "loc": "", "quote": "\u201cThe hosting fee is 61,000 a month.\u201d"}
    assert _Checker(docs._store())(c) is None
