"""cg270: the independent review of the system and person pages (cg268). Each test fails without its fix.
Invented names only (plants and trees)."""
import types

import pytest

from canongraph.pages import serve as PSV, store as PST
from tests.test_cg186_overview_sites import _put
from tests.test_cg255_subject_pages import mem  # noqa: F401


@pytest.fixture
def room(mem, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(PST, "background", lambda S: None)
    return mem, tmp_path


def _systems(S):
    return {r["id"]: PST.get(S, r["id"]) for r in PST.index(S)["pages"] if r["kind"] == "system"}


def test_a_platform_column_before_the_application_column_is_never_a_system(room):
    """A register headed Platform | Application | Vendor: the platform ("Spruce Cloud", "On-premises") is where an
    application runs. It was taken for the name column: one page "Spruce Cloud" carried the facts of two systems."""
    S, tmp = room
    _put(S, tmp, "Spruce Hosting Map.xlsx", {"Map": [["Platform", "Application", "Vendor", "Annual cost"],
                                                     ["Spruce Cloud", "Alderline Ledger", "Alderline", 100],
                                                     ["Spruce Cloud", "Birchwood Desk", "Birchwood", 200],
                                                     ["On-premises", "Cedarline Payroll", "Cedarline", 300]]})
    PST.rebuild(S)
    pages = _systems(S)
    assert set(pages) == {"system:alderline-ledger", "system:birchwood-desk", "system:cedarline-payroll"}
    ald = pages["system:alderline-ledger"]
    assert {(f["label"], f["value"]) for f in ald["facts"]} == {("Platform", "Spruce Cloud"), ("Vendor", "Alderline"),
                                                                ("Annual cost", "100")}
    assert all(f["source"]["where"].endswith("2") for f in ald["facts"])


def test_a_vendors_proposal_lists_offered_products_not_systems_in_use(room):
    """The Overview's rule (`factsheet.vendor_document`): what a vendor's proposal lists is offered, not run. A
    page said "in use" for a product only a proposal named; the company's own register still wins."""
    S, tmp = room
    _put(S, tmp, "Rowan Proposal.xlsx", {"Offer": [["Application", "Licence"], ["Rowan Planner", "Named user"],
                                                   ["Rowan Ledger", "Site"]]})
    _put(S, tmp, "Hazel Application List.xlsx", {"Apps": [["Application", "Owner"], ["Rowan Ledger", "Finance"]]})
    PST.rebuild(S)
    pages = _systems(S)
    st = pages["system:rowan-planner"]["state"]
    assert st["value"] == "offered" and "Rowan Proposal.xlsx" in st["text"] and st["source"]["where"] == "Offer!A2"
    assert pages["system:rowan-ledger"]["state"]["value"] == "in use"
    assert {r["id"]: r.get("state") for r in PSV.listing(S)["pages"]}["system:rowan-planner"] == "offered"


def _rows(kind, n, docs):
    return [{"id": f"{kind}:{kind}-{i:04d}", "kind": kind, "title": f"{kind} {i:04d}", "facts": 1, "documents": docs,
             "quotes": 0, "match": {"keys": [], "docs": []}} for i in range(n)]


def test_no_kind_is_crowded_out_of_the_bounded_list_and_the_reply_says_how_to_narrow(monkeypatch):
    """1,200 pages of four kinds: vendors and systems cite many documents, contracts and people one. The 50 most
    cited were all vendors and systems: an AI app never saw that person or contract pages exist in the list."""
    rows = _rows("vendor", 300, 9) + _rows("contract", 300, 1) + _rows("system", 400, 6) + _rows("person", 200, 1)
    monkeypatch.setattr(PSV.ST, "index", lambda S, stale_ok=False: {"pages": rows})
    monkeypatch.setattr(PSV, "_asking", lambda root: [])
    S = types.SimpleNamespace(_resolved=lambda: types.SimpleNamespace(root=None))
    got = PSV.listing(S)
    kinds = [r["kind"] for r in got["pages"]]
    assert len(kinds) == 50 and got["more"] == 1150
    assert {k: kinds.count(k) for k in set(kinds)}["person"] >= 5 and kinds.count("contract") >= 5
    assert got["counts"] == {"vendor": 300, "contract": 300, "system": 400, "person": 200}
    assert 'manage("pages", {"kind"' in got["narrow"]
    one = PSV.listing(S, kind="person")
    assert len(one["pages"]) == 50 and {r["kind"] for r in one["pages"]} == {"person"} and "narrow" not in one
    small = PSV.listing(S, limit=5000)
    assert len(small["pages"]) == 1200 and "more" not in small and "narrow" not in small


def test_a_decommissioned_or_retired_column_makes_the_system_retired_at_the_top(room):
    """A register with no Status column but "Decommissioned" (a date that has come) or "Retired" (Yes): the page
    said "in use" at the top and an AI app reported a retired system as running. A date to come, a "No", or a
    planned decommissioning is still in use."""
    S, tmp = room
    _put(S, tmp, "Elm Register.xlsx", {"Reg": [["Application", "Owner", "Annual cost", "Decommissioned", "Retired"],
                                               ["Elmfield Wiki", "IT", 12, "2023-06-30", None],
                                               ["Hollyfield Desk", "IT", 30, None, "Yes"],
                                               ["Gorsefield Mail", "Ops", 40, "2099-06-30", "No"],
                                               ["Larchfield Portal", "Ops", 50, None, None]]})
    PST.rebuild(S)
    pages = _systems(S)
    st = {pid: p["state"]["value"] for pid, p in pages.items()}
    assert st == {"system:elmfield-wiki": "retired", "system:hollyfield-desk": "retired",
                  "system:gorsefield-mail": "in use", "system:larchfield-portal": "in use"}
    elm = pages["system:elmfield-wiki"]["state"]
    assert elm["text"] == "Decommissioned: 2023-06-30" and elm["source"]["where"] == "Reg!D2"
    assert "state: retired" in PSV.render(pages["system:elmfield-wiki"], 4000)


def test_a_common_word_short_name_opening_a_sentence_is_not_the_system_nor_its_quote():
    """"Reports" is the short name of the Hazelmark Reports Suite. "Reports were migrated to the cloud last year."
    opens with an ordinary capitalised word: it was counted as a place and quoted on the suite's page (a
    migration of something else). Mid-sentence, an acronym or an inner capital still names the system."""
    from canongraph.pages import systems as SYS
    m = SYS.Matcher([{"host": "Hazelmark Reports Suite", "names": ["Hazelmark Reports Suite", "Reports"]},
                     {"host": "Elmway Resource Planner", "names": ["Elmway Resource Planner", "ERP"]},
                     {"host": "Pine Ledger Cloud", "names": ["Pine Ledger Cloud", "PineLedger"]}])
    assert m.find("Reports were migrated to the cloud last year.") == []
    assert m.find("Finance closed.\n- Reports are hosted on premises.") == []
    assert m.find("# Reports") == [(2, 9, 0)] and m.find("Reports | Hazelmark | cloud") == [(0, 7, 0)]
    assert m.find("The Reports module is hosted in the cloud.") == [(4, 11, 0)]
    assert m.find("ERP was migrated in 2024.") == [(0, 3, 1)]
    assert m.find("PineLedger is hosted in Graz.") == [(0, 10, 2)]

    class Store:
        def query(self, sql, params=()):
            return [{"text": "Reports were migrated to the cloud last year.\nThe Reports module is hosted in the cloud."}]
    places, cands, _r = SYS.scan(Store(), ["dd"], {"dd"}, m, {})
    assert places == {0: {"dd": 1}}
    assert [c["text"] for c in cands[0]] == ["The Reports module is hosted in the cloud."]
