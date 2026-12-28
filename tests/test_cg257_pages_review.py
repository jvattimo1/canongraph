"""cg257 review of cg255 (subject pages): the defects an independent review found, each pinned by a test
that fails without its fix. Invented data only (plant and tree names)."""
import os

from canongraph import derived
from canongraph.pages import build as PB, serve as PSV, store as PST
from tests.test_cg186_overview_sites import _put
from tests.test_cg255_subject_pages import ACME, _as, mem, room, run  # noqa: F401 - fixtures and helpers

REG = [["Vendor", "What it supplies", "Annual cost (EUR k)", "Renewal date"],
       ["Larch", "Seed stock", 111, "2027-01-31"],
       ["Larch Services Ltd", "Field services", 222, "2027-02-28"],
       ["Larch Timber GmbH", "Sawn timber", 333, "2027-03-31"],
       ["Rowan Freight", "Haulage", 444, "2027-04-30"],
       ["Hazel Print", "Printing", 555, "2027-05-31"]]

FRAMEWORK = """# Framework supply agreement

This framework is made between Willow Holdings and its approved suppliers Rowan Freight and Hazel Print.

## 1. Fees

Rowan Freight charges EUR 444,000 a year; Hazel Print charges EUR 555,000 a year.

## 2. Term

This framework runs for three years.
"""

GENERIC = """# Contract

This contract is made between Willow Holdings and Rowan Freight.

## 1. Term

It runs for two years from signature.
"""


def _room(S, tmp_path, monkeypatch, *docs):
    monkeypatch.setattr(PST, "background", lambda S: None)
    _put(S, tmp_path, "vendor register.xlsx", {"Vendors": REG})
    for name, text in docs:
        S.ingest_document(name, text, source=name)
    return PST.rebuild(S)


def _page(S, pid):
    return PST.get(S, pid)


def _values(p):
    return {f["value"] for f in p["facts"]}


# ── check 1: a short name that is the leading word of two different vendors joins neither ────────────

def test_two_vendors_sharing_a_leading_word_never_share_a_page(mem, tmp_path, monkeypatch):  # noqa: F811
    _room(mem, tmp_path, monkeypatch)
    pages = PB.build(mem)
    for p in pages.values():
        if p["kind"] != "vendor":
            continue
        v = _values(p)
        assert not ({"222", "333"} <= v), f"{p['id']} holds Larch Services' AND Larch Timber's facts: {sorted(v)}"


# ── check 3: a document naming two vendors in its opening is not given to the first one named ────────

def test_a_master_agreement_naming_two_suppliers_lands_on_neither(mem, tmp_path, monkeypatch):  # noqa: F811
    _room(mem, tmp_path, monkeypatch, ("Framework supply agreement.docx", FRAMEWORK))
    pages = PB.build(mem)
    for p in pages.values():
        for q in p["quotes"]:
            assert "Hazel Print charges" not in q["text"] or p["id"] != "vendor:rowan-freight", \
                "Hazel Print's fee landed on Rowan Freight's page"
    assert not [p for p in pages.values() if p["kind"] == "contract" and p["document"] == "Framework supply agreement.docx"]


# ── check 4: a build that was running when a document was forgotten writes nothing old back ──────────

def test_a_build_running_across_a_forget_leaves_nothing_old_readable(mem, tmp_path, monkeypatch):  # noqa: F811
    _room(mem, tmp_path, monkeypatch)
    real = PB.build
    once = []

    def slow(S):
        pages = real(S)                       # read before the forget
        if not once:
            once.append(1)
            S._redact_document("vendor register.xlsx")
        return pages

    monkeypatch.setattr(PB, "build", slow)
    got = PST.rebuild(mem)                    # e.g. the background build, finishing after the forget
    assert not any("rowan" in r["id"] for r in got["pages"])
    monkeypatch.setattr(PB, "build", real)
    store = mem._store()
    old = derived.load_any(store, PST.NAME)
    assert not (old and old[1].get("pages")), "the old index (with forgotten vendors) is readable again"
    assert PST.start_line(store) is None
    assert PSV.search_line(mem, "What does Rowan Freight charge?") is None
    d = PST._dir(store)
    left = os.listdir(d) if d and os.path.isdir(d) else []
    blob = "".join(open(os.path.join(d, f), encoding="utf-8").read() for f in left)
    assert "Rowan" not in blob and "444" not in blob


# ── check 6: the search line is never added for a common word that is a contract's whole title ──────

def test_a_contract_titled_with_a_common_word_adds_no_line_to_an_ordinary_question(mem, tmp_path, monkeypatch):  # noqa: F811
    _room(mem, tmp_path, monkeypatch, ("Contract.docx", GENERIC))
    assert any(r["kind"] == "contract" for r in PST.index(mem)["pages"])
    assert PSV.search_line(mem, "Which contract has the longest notice period?") is None
    line = PSV.search_line(mem, "What does Rowan Freight charge?")
    assert line and "Rowan Freight" in line


# ── check 8: the side panel keys its lists; a repeated key throws in Svelte (production too) ─────────

def test_the_same_question_twice_in_one_session_is_asked_once(room, monkeypatch):  # noqa: F811
    _as(monkeypatch, "claude-code")
    for _ in range(2):
        run(room, "search", query="When does the Acme Software licence renew?")
    asked = PSV.one(room, ACME, person=True)["asked"]
    keys = [a["session"] + a["when"] + a["question"] for a in asked]       # the panel's each-key
    assert len(keys) == len(set(keys)) == 1


def test_facts_of_cells_without_a_cell_name_keep_distinct_ids():
    row = {"doc_id": "r.csv", "document": "r.csv", "fid": "ct_1", "roles": {"name": "a", "amount": "b"},
           "detail": [{"column": "a", "label": "Vendor", "value": "Rowan Freight", "cell": None, "quote": "Rowan Freight"},
                      {"column": "b", "label": "Annual cost", "value": "444", "cell": None, "quote": "444"}]}
    facts, _ = PB._facts("vendor:rowan-freight", [row, {**row, "fid": "ct_2"}])
    ids = [f["id"] for f in facts]
    assert len(ids) == len(set(ids)) == 4


# ── check 2: one contract's page holds its own register row, and two contracts do not "differ" ───────

TWO = [["Vendor", "What it supplies", "Annual cost (EUR k)", "Renewal date"],
       ["Rowan Freight", "Haulage", 444, "2027-04-30"],
       ["Rowan Freight", "Warehousing", 120, "2028-01-31"]]


def _agreement(kind, fee):
    return (f"Rowan Freight {kind} agreement.docx",
            f"# {kind.title()} agreement\n\nBetween Willow Holdings and Rowan Freight.\n\n## Fees\n\nThe {kind} fee is EUR {fee} a year.\n")


def test_two_contracts_of_one_vendor_neither_differ_nor_share_a_contract_page(mem, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(PST, "background", lambda S: None)
    _put(mem, tmp_path, "freight register.xlsx", {"Vendors": TWO})
    for name, text in (_agreement("haulage", "444,000"), _agreement("warehousing", "120,000")):
        mem.ingest_document(name, text, source=name)
    pages = PB.build(mem)
    v = pages["vendor:rowan-freight"]
    assert not any(f.get("differs") for f in v["facts"]) and not v["differences"]
    haul = next(p for p in pages.values() if p["kind"] == "contract" and "haulage" in p["document"])
    assert "444" in _values(haul) and "120" not in _values(haul) and "2028-01-31" not in _values(haul)


# ── check 7: an old index served to the search line is rebuilt behind it ─────────────────────────────

def test_an_old_index_read_by_the_search_line_asks_for_a_build(mem, tmp_path, monkeypatch):  # noqa: F811
    _room(mem, tmp_path, monkeypatch)
    asked = []
    monkeypatch.setattr(PST, "background", lambda S: asked.append(1))
    _put(mem, tmp_path, "more vendors.xlsx", {"Vendors": [REG[0], ["Quince Mills", "Flour", 77, "2027-08-31"]]})
    assert PSV.search_line(mem, "What does Quince Mills supply?") is None       # not yet: the index is old
    assert asked, "the old index is never rebuilt by the search line"
    PST.rebuild(mem)
    assert "Quince Mills" in (PSV.search_line(mem, "What does Quince Mills supply?") or "")


# ── check 1: a company that is both supplier and customer: its sale is not on its vendor page ────────

BOTH = [["Counterparty", "Contract type", "What", "End of term", "Annual cost (EUR k)"],
        ["Sorrel Pumps", "Supplier agreement", "Pump spares", "2027-06-30", 300],
        ["Sorrel Pumps", "Customer framework agreement", "Hydraulic valves", "2028-12-31", 900]]
SALE = ("Sorrel Pumps customer framework agreement.docx",
        "# Customer framework agreement\n\nWillow Holdings sells hydraulic valves to Sorrel Pumps, the Customer.\n\n"
        "## Fees\n\nThe Customer pays EUR 900,000 a year.\n")


def test_a_customers_contract_and_the_register_are_not_vendor_contract_pages(mem, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(PST, "background", lambda S: None)
    _put(mem, tmp_path, "contract register.xlsx", {"Register": BOTH})
    mem.ingest_document(SALE[0], SALE[1], source=SALE[0])
    pages = PB.build(mem)
    v = pages["vendor:sorrel-pumps"]
    assert "300" in _values(v) and "900" not in _values(v)
    assert not any("Customer pays" in q["text"] for p in pages.values() for q in p["quotes"])
    assert not [p for p in pages.values() if p["kind"] == "contract"]
