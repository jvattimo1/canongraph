"""cg255: subject pages (one per vendor and per contract), written with no model call from the contract
registers, the contract documents, the person's notes and corrections and the session log. Invented data."""
import asyncio
import json
import os

import pytest

from canongraph import session_log as SL
from canongraph.overview import personal as PS
from canongraph.pages import build as PB, clauses as CL, serve as PSV, store as PST
from tests.test_cg186_overview_sites import _put

REG1 = [["Vendor", "What it supplies", "Annual cost (EUR k)", "Renewal date", "Notice period", "Auto-renews", "Owner"],
        ["Acme Software GmbH", "ERP licences", 4200, "2027-03-31", "90 days", "yes", "IT"],
        ["Birch Cloud Ltd", "Hosting", 910, "2026-12-01", "60 days", "no", "Infrastructure"],
        ["Cobalt Telecom", "Network", 1500, "2028-06-30", "30 days", "no", "IT"]]
REG2 = [["Counterparty", "Contract type", "What", "End of term", "Notice deadline", "Annual cost (EUR k)"],
        ["Acme Software", "Software licence", "ERP licences", "2027-06-30", "2027-03-31", 4400],
        ["Volta Lifting", "Customer framework agreement", "Hydraulic valves", "2028-12-31", "2028-06-30", None]]
CONTRACT = """# Master Services Agreement

This agreement is made between Linden Hydraulics GmbH and Acme Software GmbH, hereinafter the Supplier.
WHEREAS the Supplier provides the ERP licences described below.

## 1. Term

This agreement starts on 1 April 2024 and runs for three years.

## 2. Renewal

It renews for one further year unless either party gives notice.

## 3. Fees

The annual fee is EUR 4,200,000, invoiced quarterly in advance.

## 4. Governing law

This agreement is governed by Austrian law.

## 5. Limitation of liability

Neither party is liable for indirect loss beyond twice the annual fee.

## 6. Data protection

The Supplier processes personal data only on the instructions of the customer.
"""
CONTRACT_NAME = "Acme Software GmbH Master Services Agreement.docx"


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    monkeypatch.setenv("CG_MCP_TOOLS", "slim")
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_EXTRACTION_MODE", "CG_QUESTION_LOG", "CG_AGENT_REMOVALS"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_ALLOW_ANONYMOUS", "1")
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("alpha", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("alpha")
    S._reset_backend()
    S._register_read_tools()
    SL.reset_state()
    yield S
    S._reset_backend()


def _tool(S, name):
    return S.mcp._tool_manager._tools[name].fn


def run(S, name, **kw):
    out = _tool(S, name)(**kw)
    return asyncio.run(out) if asyncio.iscoroutine(out) else out


def _room(S, tmp_path):
    _put(S, tmp_path, "register one.xlsx", {"Contracts": REG1})
    _put(S, tmp_path, "register two.xlsx", {"Register": REG2})
    S.ingest_document(CONTRACT_NAME, CONTRACT, source=CONTRACT_NAME)


def _pages(S):
    PST.forget(S)
    return PB.build(S)


ACME = "vendor:acme-software"
BIRCH = "vendor:birch-cloud"


@pytest.fixture
def room(mem, tmp_path, monkeypatch):
    monkeypatch.setattr(PST, "background", lambda S: None)       # no build behind a request in a test
    _room(mem, tmp_path)
    PST.rebuild(mem)
    return mem


def _page(S, pid):
    return PST.get(S, pid)


def _ids(S):
    return {r["id"]: r for r in PST.index(S)["pages"]}


def test_one_page_per_vendor_under_two_spellings_and_a_customers_contract_has_none(room):
    ids = _ids(room)
    assert [i for i in ids if i.startswith("vendor:")] == sorted(
        [ACME, BIRCH, "vendor:cobalt-telecom"], key=lambda i: ids[i]["title"].casefold()) or set(
        i for i in ids if i.startswith("vendor:")) == {ACME, BIRCH, "vendor:cobalt-telecom"}
    p = _page(room, ACME)
    assert set(p["names"]) == {"Acme Software", "Acme Software GmbH"}
    assert {f["source"]["doc_id"] for f in p["facts"]} == {"register one.xlsx", "register two.xlsx"}
    assert not any("volta" in i for i in ids)
    assert not any("Volta" in json.dumps(_page(room, i)) for i in ids)       # no vendor's page names the customer


def test_every_fact_is_cited_to_its_cell_and_no_fact_is_on_another_vendors_page(room):
    for pid in (ACME, BIRCH, "vendor:cobalt-telecom"):
        p = _page(room, pid)
        assert p["facts"]
        for f in p["facts"]:
            s = f["source"]
            assert s["document"] and s["doc_id"] and s["where"] and s["quote"] not in (None, "")
            assert s["char_start"] is not None
    b = _page(room, BIRCH)
    vals = {(f["label"], f["value"]) for f in b["facts"]}
    assert ("Annual cost (EUR k)", "910") in vals and ("Notice period", "60 days") in vals
    assert not any(v in json.dumps(b) for v in ("4200", "ERP licences", "Cobalt"))
    roles = {f["role"] for f in _page(room, ACME)["facts"]}
    assert {"counterparty", "purpose", "annual_cost", "renewal", "notice", "auto_renewal", "owner"} <= roles


def test_two_documents_that_differ_are_both_shown_never_merged(room):
    p = _page(room, ACME)
    renew = [f for f in p["facts"] if f["role"] == "renewal"]
    assert {f["value"] for f in renew} == {"2027-03-31", "2027-06-30"}
    assert all(f["differs"] for f in renew) and {f["source"]["doc_id"] for f in renew} == {"register one.xlsx", "register two.xlsx"}
    cost = [f for f in p["facts"] if f["role"] == "annual_cost"]
    assert {f["value"] for f in cost} == {"4200", "4400"}
    assert {d["role"] for d in p["differences"]} >= {"renewal", "annual_cost"}
    assert not any(f.get("differs") for f in _page(room, BIRCH)["facts"])
    # the notice DATE of the second register is never the renewal
    assert "2027-03-31" in {f["value"] for f in renew} and not any(f["role"] == "renewal" and f["source"]["where"].endswith("E2") for f in renew)


def test_quotes_are_verbatim_from_the_closed_clause_list(room):
    p = _page(room, ACME)
    text = room._store().get_document(CONTRACT_NAME)["text"]
    assert 1 <= len(p["quotes"]) <= 10
    assert {q["clause"] for q in p["quotes"]} <= set(CL.KINDS)
    assert {q["clause"] for q in p["quotes"]} >= {"term", "renewal", "fees", "liability", "data"}
    for q in p["quotes"]:
        s = q["source"]
        assert text[s["char_start"]:s["char_end"]] == q["text"] == s["quote"] and s["doc_id"] == CONTRACT_NAME
    assert not any("Austrian law" in q["text"] for q in p["quotes"])          # "governing law" is not on the list
    assert [d for d in p["documents"] if d["role"] == "contract"][0]["doc_id"] == CONTRACT_NAME
    assert p["contracts"] and p["contracts"][0]["id"].startswith("contract:")
    c = _page(room, p["contracts"][0]["id"])
    assert c["kind"] == "contract" and c["vendor"]["id"] == ACME and [q["text"] for q in c["quotes"]] == [q["text"] for q in p["quotes"]]


def test_clause_picker_keeps_to_ten_and_to_the_list():
    body = "\n\n".join(f"## {n}\n\nText of {n} number {i}." for i in range(3) for n in
                       ("Term", "Renewal", "Termination", "Notice", "Fees", "Liability", "Service levels", "Data protection", "Miscellaneous"))
    got = CL.pick(body)
    assert len(got) == 10 and {g["kind"] for g in got} == set(CL.KINDS)
    assert all(body[g["start"]:g["end"]] == g["text"] for g in got)
    assert CL.pick("Just some words about nothing in particular.") == []


def test_your_correction_and_your_note_are_on_the_page_not_copied_whole(room):
    PS._write(room, {"action": "correction", "slot": "t_vendors|acme software gmbh|cost", "value": "4300",
                     "note": "the renewal letter says 4,300\nsecond line", "original": {"value": "4200", "source": {
                         "document": "register one.xlsx", "doc_id": "register one.xlsx", "where": "Contracts!C2", "quote": "4200"}},
                     "doc_ids": ["register one.xlsx"]})
    run(room, "remember", text="Acme Software wants to talk about the ERP fee in May.\nA long second line that stays in the note only.", title=None)
    run(room, "remember", text="Nothing about suppliers here.", title="other")
    PST.rebuild(room)
    y = _page(room, ACME)["yours"]
    assert y["corrections"][0]["value"] == "4300" and y["corrections"][0]["was"] == "4200"
    assert y["corrections"][0]["note"] == "the renewal letter says 4,300"
    assert len(y["notes"]) == 1 and y["notes"][0]["first_line"] == "Acme Software wants to talk about the ERP fee in May."
    assert y["notes"][0]["id"].startswith("notes/") and "second line" not in json.dumps(y)
    assert "yours" not in json.dumps(_page(room, BIRCH)["yours"]) and _page(room, BIRCH)["yours"] == {}


_N = [0]


def _as(monkeypatch, app):
    _N[0] += 1
    SL.reset_state()
    monkeypatch.setattr(SL, "_PROCESS", f"q{_N[0]:03d}")
    monkeypatch.setattr(SL, "_APP", [app])


def test_asked_before_newest_first_and_an_app_sees_only_its_own(room, monkeypatch):
    _as(monkeypatch, "claude-code")
    run(room, "search", query="When does the Acme Software licence renew?")
    run(room, "search", query="Something unrelated about site closures")
    run(room, "read", doc=CONTRACT_NAME)                      # a read has no question: not an asked line
    _as(monkeypatch, "codex")
    run(room, "search", query="What does Acme Software GmbH charge?")
    mine = run(room, "manage", action="page", args={"id": ACME})
    assert "What does Acme Software GmbH charge?" in mine and "licence renew" not in mine
    _as(monkeypatch, "claude-code")
    theirs = run(room, "manage", action="page", args={"id": ACME})
    assert "licence renew" in theirs and "What does Acme" not in theirs
    person = PSV.one(room, ACME, person=True)
    assert [a["question"] for a in person["asked"]][0] == "What does Acme Software GmbH charge?"      # newest first
    assert {a["app"] for a in person["asked"]} == {"claude-code", "codex"} and len(person["asked"]) == 3      # the unrelated one drew on the contract document
    lst = {r["id"]: r["questions"] for r in PSV.listing(room, person=True)["pages"]}
    assert lst[ACME] == 3 and lst[BIRCH] == 0


def test_a_question_that_drew_on_the_contract_document_is_asked_too(room, monkeypatch):
    _as(monkeypatch, "claude-code")
    run(room, "search", query="Who processes personal data under the master services agreement?")
    p = PSV.one(room, ACME, person=True)
    assert any("personal data" in a["question"] for a in p.get("asked", []))


def test_the_wall_by_list_and_by_id(room, monkeypatch):
    from canongraph import profile as P
    lst = run(room, "manage", action="pages")
    assert ACME in json.dumps(lst)
    S = room
    P.create_profile("beta", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("beta")
    S._reset_backend()
    S._register_read_tools()
    assert json.loads(run(S, "manage", action="pages"))["pages"] == []
    by_id = run(S, "manage", action="page", args={"id": ACME})
    missing = run(S, "manage", action="page", args={"id": "vendor:no-such"})
    assert "Acme" not in by_id and "ERP" not in by_id
    assert by_id.replace(ACME, "X") == missing.replace("vendor:no-such", "X")


def test_search_gains_one_line_and_nothing_else_changes(room, monkeypatch):
    q = "What does Acme Software GmbH supply?"
    q2 = "What is the weather in Graz?"
    PST.forget(room)
    before, before2 = run(room, "search", query=q), run(room, "search", query=q2)
    assert "A page exists" not in before
    PST.rebuild(room)
    after, after2 = run(room, "search", query=q), run(room, "search", query=q2)
    first, _, rest = after.partition("\n")
    assert first == f'A page exists for Acme Software GmbH: manage("page", {{"id": "{ACME}"}})'
    assert rest == before and after2 == before2
    assert len(after) <= 6000


def test_the_slim_surface_stays_seven_tools_and_manage_knows_the_two_actions(room):
    assert sorted(room.mcp._tool_manager._tools) == ["manage", "map", "read", "remember", "run_script", "search", "what_changed"]
    h = run(room, "manage", action="help")
    assert "pages -" in h and "page -" in h
    lst = json.loads(run(room, "manage", action="pages"))
    assert {"id", "kind", "title", "facts", "documents", "questions"} <= set(lst["pages"][0])
    out = run(room, "manage", action="page", args={"id": ACME})
    assert out.startswith(f"page {ACME}") and "quotes (verbatim)" in out and len(out) <= 10000


def test_forgetting_a_register_takes_its_facts_and_a_contract_takes_its_quotes_and_page(room):
    cid = _page(room, ACME)["contracts"][0]["id"]
    room._redact_document("register one.xlsx")
    ids = _ids(room)
    assert BIRCH not in ids and "vendor:cobalt-telecom" not in ids                 # nothing left of them: gone
    p = _page(room, ACME)
    assert {f["source"]["doc_id"] for f in p["facts"]} == {"register two.xlsx"}
    blob = "".join(json.dumps(_page(room, i)) for i in ids)
    assert "register one" not in blob and "910" not in blob and "Birch" not in blob
    room._redact_document(CONTRACT_NAME)
    ids = _ids(room)
    assert cid not in ids
    blob = "".join(json.dumps(_page(room, i)) for i in ids)
    assert "Limitation of liability" not in blob and "personal data" not in blob and CONTRACT_NAME not in blob
    ai = run(room, "manage", action="page", args={"id": cid})
    assert "liability" not in ai.lower() and "no page" in ai
    d = PST._dir(room._store())
    assert all(CONTRACT_NAME not in open(os.path.join(d, f)).read() for f in os.listdir(d))


def test_forgetting_removes_the_documents_places_from_asked_but_keeps_your_words(room, monkeypatch):
    _as(monkeypatch, "claude-code")
    run(room, "search", query="Who processes personal data under the master services agreement?")
    assert PSV.one(room, ACME, person=True).get("asked")
    room._redact_document(CONTRACT_NAME)
    got = PSV.one(room, ACME, person=True)
    assert not got.get("asked")            # it matched only by the contract's places, now removed


def test_the_start_of_a_chat_has_one_line_only_when_pages_exist(mem, tmp_path, monkeypatch):
    monkeypatch.setattr(PST, "background", lambda S: None)
    assert PST.start_line(mem._store()) is None
    _room(mem, tmp_path)
    PST.rebuild(mem)
    line = PST.start_line(mem._store())
    assert line.startswith("Pages: 3 vendor and 1 contract pages") and "\n" not in line and len(line) < 200


def test_no_page_is_built_by_a_model_or_the_network(room, monkeypatch):
    import socket
    def boom(*a, **k):
        raise AssertionError("network")
    monkeypatch.setattr(socket.socket, "connect", boom)
    PST.forget(room)
    assert PST.rebuild(room)["pages"]


# ── item 6: the first invented room ────────────────────────────────────────────────────────────

def _expected_register_cells(files):
    """{(vendor name, file, 'Sheet!A1'): value} of every filled cell of every VENDOR row of the room's two contract
    registers, read from the invented workbooks themselves (the oracle does not use the engine)."""
    import io
    from openpyxl import load_workbook
    from sampleroom import make_room as MR
    out, customers = {}, set()
    for name in (MR.VEND, MR.REGISTER):
        wb = load_workbook(io.BytesIO(files[name]), data_only=True)
        for ws in wb.worksheets:
            rows = list(ws.iter_rows())
            head = [c.value for c in rows[0]]
            for row in rows[1:]:
                nm = row[0].value
                typ = str(row[1].value or "") if name == MR.REGISTER else ""
                if "customer" in typ.lower() or "sales contract" in typ.lower():
                    customers.add(nm)
                    continue
                for c in row:
                    if c.value not in (None, ""):
                        v = c.value
                        out[(nm, name, f"{ws.title}!{c.coordinate}")] = (head[c.column - 1], str(int(v)) if isinstance(v, float) and v == int(v) else str(v))
    return out, customers


@pytest.fixture
def linden(mem, tmp_path, monkeypatch):
    monkeypatch.setattr(PST, "background", lambda S: None)
    from sampleroom import make_room as MR
    key = MR.build(str(tmp_path / "room"))
    for n in sorted(key["_bytes"]):
        mem.ingest_file(str(tmp_path / "room" / n))
    PST.rebuild(mem)
    return mem, key["_bytes"]


def test_the_first_room_every_register_fact_is_on_its_vendors_page(linden):
    S, files = linden
    from canongraph.overview import contracts as CT
    want, customers = _expected_register_cells(files)
    pages = {r["id"]: PST.get(S, r["id"]) for r in PST.index(S)["pages"] if r["kind"] == "vendor"}
    names = {p["id"]: p["names"] for p in pages.values()}
    found = 0
    missing = []
    for (vendor, doc, cell), (label, val) in sorted(want.items()):
        page = next((p for p in pages.values() if any(CT.same_vendor(vendor, n) for n in p["names"])), None)
        ok = page is not None and any(f["source"]["doc_id"] == doc and f["source"]["where"] == cell and f["value"] == val
                                      and f["label"] == label for f in page["facts"])
        found += ok
        if not ok:
            missing.append((vendor, doc, cell, val))
    assert (found, len(want)) == (len(want), len(want)), missing[:10]
    print(f"ROOM {found} of {len(want)} register facts on the right vendor's page, {len(pages)} vendor pages")
    # no fact of one vendor is on another vendor's page: every fact's source row names this vendor
    for p in pages.values():
        for f in p["facts"]:
            row = f["source"]["where"].split("!")[1]
            rown = "".join(ch for ch in row if ch.isdigit())
            first = next(k for k in want if k[1] == f["source"]["doc_id"] and k[2].endswith("A" + rown))
            assert any(CT.same_vendor(first[0], n) for n in p["names"]), (p["title"], f)
    # a customer's contract has no vendor page
    for c in customers:
        assert not any(CT.same_vendor(c, n) for ns in names.values() for n in ns), c
    assert customers >= {"Volta Lifting", "Harbor Rail Cars"}
