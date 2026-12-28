"""cg240: the owner's decision of 4 Dec: due diligence reports outrank the financial model as key
documents, "but both are important". A deal's financial model is therefore always among the key
documents, however many due diligence reports there are (invented names)."""
from canongraph.overview import keydocs as K
from tests.test_cg213_accuracy import _Stub, _doc

BIG = "y " * 4000            # every report is far larger than the model

REPORTS = ["Larch Technology Due Diligence Report.pdf", "Larch Financial Due Diligence Report.pdf",
           "Larch Commercial Due Diligence Report.pdf", "Larch Legal Due Diligence Report.pdf",
           "Larch Tax Due Diligence Report.pdf", "Larch ESG Due Diligence Report.pdf",
           "Larch Vendor Due Diligence Report.pdf"]


def _deal(extra=()):
    docs = [_doc("Larch Information Memorandum.pdf", BIG), _doc("Larch Management Presentation.pptx", BIG)]
    docs += [_doc(n, BIG) for n in REPORTS]
    docs += [_doc("Larch Financial Model v4.xlsx")]
    docs += [_doc(n, BIG) for n in extra]
    return K.choose(_Stub(docs))["key"]


def test_the_financial_model_is_a_key_document_beside_every_kind_of_report(monkeypatch):
    monkeypatch.setattr(K, "older_documents", lambda store: [])
    key = _deal()
    roles = [k["role"] for k in key]
    assert "financial_model" in roles
    assert sum(1 for r in roles if r.endswith("_dd") or r == "dd_report") >= 6
    # the reports come first: where both answer one question, the report's answer leads
    model = next(k for k in key if k["role"] == "financial_model")
    assert all(k["priority"] <= model["priority"] for k in key if k["role"].endswith("_dd") or k["role"] == "dd_report")


def test_more_documents_with_later_roles_do_not_push_the_model_out(monkeypatch):
    monkeypatch.setattr(K, "older_documents", lambda store: [])
    key = _deal(extra=["Larch Process Letter.pdf", "Larch Engagement Letter.docx", "Larch Request List.xlsx",
                       "Larch Project Plan.xlsx", "Larch Status Report.pptx"])
    assert "financial_model" in [k["role"] for k in key]
    assert len(key) <= K.MAX_KEY_DEAL


def test_the_roles_ahead_of_the_model_fit_under_the_cap():
    # the guarantee is structural: one document per role, and the roles ranked before the model
    # leave it a place under the deal's cap; a new role ranked ahead of it must raise the cap too
    ahead = [r for r, v in K.ROLES.items() if v["priority"] < K.ROLES["financial_model"]["priority"]]
    assert len(ahead) < K.MAX_KEY_DEAL
