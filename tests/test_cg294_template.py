"""cg294 item 1 - the adviser's own report template feeds nothing. Invented room: Hawthorn Enrollment Systems LLC (HES),
its memorandum, the adviser's template deck "Project Fern Technology Diligence (vSHELL)" with example text left over
from other engagements, a later version of the deck with the project's name filled in, and a real report that grew
out of the template. Plant names only."""
import json

from canongraph.overview import build as BD, plan as PL, template as TP
from tests.test_cg167_overview import S, Fake, _ans, _on  # noqa: F401
from tests.test_cg170_overview_tables import _row

IM = "Hawthorn Enrollment Systems information memorandum.md"
SHELL = "Project Fern Technology Due Diligence Report (vSHELL).md"
V1 = "Project Fern Technology Due Diligence Report (v1).md"
REAL = "Hawthorn Technology Due Diligence Report.md"

IM_TEXT = """# Hawthorn Enrollment Systems information memorandum

Hawthorn Enrollment Systems LLC (HES) runs benefits enrollment software for employers.
Revenue was USD 41.0m in FY2025.
HES runs Sedge Ledger (ERP) in a public cloud.
""" + "HES operations are reviewed quarterly by management. " * 20

SLIDE = ["[Target] Technology Overview", "Revenue growth X% / $X in FY XX", "Product A | Product B | Product C",
         "Risk rating H / M / L", "Status: Not Started", "Notes", "TBD", "Insert chart here"]
EXAMPLE = ("Target plans to adopt Quillwort for quoting. Reedmace is the payment portal and syncs invoices with the ledger. "
           "Customers: Not Started, Notes. Lorem ipsum dolor sit amet.")


def _shell(client="[Target]", slides=30):
    out = []
    for i in range(slides):
        out.append(f"Slide {i + 1}\n" + "\n".join(x.replace("[Target]", client) for x in SLIDE) + "\n" + (EXAMPLE if i % 6 == 0 else ""))
    return "\n\n".join(out)


def _real_report():
    body = []
    for i in range(30):
        body.append(f"Section {i + 1}. HES hosts its enrollment platform in a public cloud and reviews access each quarter. "
                    "Revenue grew 12% to $41.0m and the team reports no open findings.")
    body[3] += " One item is TBD pending the vendor's answer."
    return "# Hawthorn Technology Diligence Report\n\n" + "\n\n".join(body)


def test_dense_placeholders_make_a_template_one_tbd_does_not():
    assert TP.is_template("deck.pptx", _shell())
    assert not TP.is_template("report.pdf", _real_report())
    assert not TP.is_template("memo.pdf", "The plan is TBD. " + "Normal prose about the business. " * 400)


def test_a_file_name_alone_is_not_enough_and_it_lowers_the_bar():
    assert not TP.is_template("Shell.pptx", _real_report())
    thin = "\n\n".join(f"Slide {i}\n[Target] plan X% / $X\n" + "Prose. " * 150 for i in range(6))
    assert not TP.is_template("deck.pptx", thin)
    assert TP.is_template("deck (vSHELL).pptx", thin)


def test_a_report_that_grew_out_of_the_template_is_not_one():
    grown = _shell("Hawthorn").split("\n\n")
    text = "\n\n".join(s for s in grown[:3]) + "\n\n" + _real_report() * 3
    assert not TP.is_template("Hawthorn Technology Diligence (v2).pptx", text)


class _Store:
    def __init__(self, docs):
        self.docs = docs

    def query(self, sql, params=()):
        did = params[-1]
        return [{"t": self.docs[did]}] if did in self.docs else []


def test_a_later_version_of_the_template_is_a_template_too():
    texts = {"a": _shell(), "b": _shell("Hawthorn Enrollment Systems").replace("X%", "7%", 4), "c": _real_report(), "d": IM_TEXT}
    names = {"a": SHELL, "b": V1, "c": REAL, "d": IM}
    docs = [{"doc_id": k, "name": names[k], "head": v[:4000], "chars": len(v), "call": False} for k, v in texts.items()]
    got = TP.find(_Store(texts), docs)
    assert set(got) == {"a", "b"}
    plan = PL.build(_Store(texts), None, docs=docs, types={})
    assert plan.kind("a") == plan.kind("b") == "template" and plan.kind("c") != "template"
    assert plan.excluded("systems") == {"a", "b"} and plan.excluded("customers") == {"a", "b"}
    PL.fill_coverage(plan, {}, {}, [])
    assert plan.records["a"]["coverage"]["skipped"] == "template"


# ── the whole page ───────────────────────────────────────────────────────────────────────────

SCRIPT = {
    IM: [_ans("company_name", "Hawthorn Enrollment Systems LLC", "Hawthorn Enrollment Systems LLC (HES) runs benefits"),
         _ans("revenue", "USD 41.0m", "Revenue was USD 41.0m in FY2025", period="FY2025", basis="actual", scope="company"),
         _row("t_systems", "HES runs Sedge Ledger (ERP) in a public cloud", category="erp", name="Sedge Ledger")],
    SHELL: [_row("t_systems", "Target plans to adopt Quillwort for quoting", category="crm", name="Quillwort"),
            _row("t_systems", "Reedmace is the payment portal", category="finance", name="Reedmace"),
            _row("t_customers", "Customers: Not Started", name="Not Started"),
            _row("t_customers", "Customers: Notes", name="Notes")],
    V1: [_row("t_systems", "Target plans to adopt Quillwort for quoting", category="crm", name="Quillwort")],
}


def _project(S):  # noqa: F811
    _on(S)
    S.ingest_document(IM, IM_TEXT, source=IM)
    S.ingest_document(SHELL, _shell(), source=SHELL)
    S.ingest_document(V1, _shell("Hawthorn Enrollment Systems"), source=V1)
    S.ingest_document(REAL, _real_report(), source=REAL)


def test_the_page_takes_nothing_from_the_template(S):  # noqa: F811
    _project(S)
    ov = BD.build(S, caller=Fake(script=SCRIPT))
    dump = json.dumps({k: ov.get(k) for k in ("technology", "customers", "vendors", "headcount", "products")})
    for w in ("Quillwort", "Reedmace", "Not Started", "Notes"):
        assert w not in dump
    assert "Sedge Ledger" in dump
    keys = {k["doc_id"] for k in ov["key_documents"]}
    assert SHELL not in keys and V1 not in keys
    rows = {r["name"]: r for r in ov["read_for_page"]["rows"]}
    for n in (SHELL, V1):
        assert rows[n]["kind"] == "template" and rows[n]["kind_label"] == "Template"
        assert rows[n]["reason"] == "template" and rows[n]["why"] == "a template (placeholders, not facts)"
        assert rows[n]["n_facts"] == 0
    assert rows[REAL]["kind"] != "template"


def test_the_pages_plan_knows_the_template_too(S):  # noqa: F811
    from canongraph.pages import build as PB
    _project(S)
    store = S._store()
    plan = PL.build(store, None)                       # the pages build one with no context
    assert plan.kind(SHELL) == plan.kind(V1) == "template" and plan.kind(IM) != "template"
    assert {SHELL, V1} <= PB._excluded(S, store, plan) | plan.excluded("vendors")
