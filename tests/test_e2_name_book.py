"""e2: the NAME BOOK (canongraph/namebook.py) - which written names are the same thing.

Every automatic rule has a positive and a negative case; every "never" in the design has a test
that fails if it is violated. All names are invented.
"""
import json
import os

import pytest

from canongraph import namebook as NB


def _rec(s, *a, **k):
    """A correction (round 4: it only ASKS for the build), then wait for the build to land."""
    r = NB.record(s, *a, **k)
    assert NB.settle(s)
    return r


def _undo(s, *a):
    r = NB.undo(s, *a)
    assert NB.settle(s)
    return r


def _ans(s, *a):
    r = NB.answer(s, *a)
    assert NB.settle(s)
    return r


def _build(s):
    """Round 5: a build is only ASKED for; wait for the store's builder, return what it did."""
    before = dict(NB._state(s)["counts"])
    NB.build(s)
    assert NB.settle(s)
    now = NB._state(s)["counts"]
    return {k: now[k] - before.get(k, 0) for k in now}


_DEPTH = __import__("threading").local()
_IMPORT_SETTLE = True        # off in a test that holds a derive back (_gate_derive)


@pytest.fixture(autouse=True)
def _imports_wait_for_the_book(monkeypatch):
    """Round 5 (review 4 LOW-3 and HIGH-1): an import only ASKS the store's builder, so a test that
    reads the book after an import waits for it (the settle helper, after the outermost import
    call of the test's own thread). At teardown no builder thread crosses into the next test."""
    import threading
    import canongraph.server as S

    def wrap(fn):
        def call(*a, **k):
            d = getattr(_DEPTH, "n", 0)
            _DEPTH.n = d + 1
            try:
                return fn(*a, **k)
            finally:
                _DEPTH.n = d
                if d == 0 and _IMPORT_SETTLE and \
                        threading.current_thread() is threading.main_thread():
                    try:
                        NB.settle(S._store(), 120)
                    except Exception:  # noqa: BLE001 - a failed import: nothing to wait for
                        pass
        return call
    for name in ("ingest_file", "ingest", "ingest_document"):
        monkeypatch.setattr(S, name, wrap(getattr(S, name)))
    yield
    for t in threading.enumerate():
        if t.name == "cg-namebook-builder":
            t.join(30)
    assert not [t for t in threading.enumerate() if t.name == "cg-namebook-builder"]


# ── the pure folds ────────────────────────────────────────────────────────────────────────────

def test_spelling_folds_round_3():
    # one node: spacing, composed form, width forms and ligatures, quote and dash style
    assert NB.node("Larch  HOLDINGS  Ltd") == "Larch HOLDINGS Ltd"
    assert NB.node("Alder’s") == NB.node("Alder's")
    assert NB.node("Fern–Ledger") == NB.node("Fern-Ledger")
    assert NB.node("Ａlder") == NB.node("Alder")
    assert NB.node("ﬁeld Works") == NB.node("field Works")         # a ligature
    # round 3: kept apart - a trailing full stop, a superscript, a fraction
    assert NB.node("Fern Led.") != NB.node("Fern Led")
    assert NB.node("Tower 1²") != NB.node("Tower 12")
    assert NB.spelling_label("Tower 1²", "Tower 12") == "compatibility"
    assert NB.spelling_label("Fern Led.", "Fern Led") == "trailing_stop"
    # letter case: the exact rule
    assert NB.case_ok("LARCH HOLDINGS LTD", "Larch Holdings Ltd")      # whole string upper
    assert NB.case_ok("SAGE", "Sage")
    assert NB.case_ok("larch holdings", "Larch Holdings")
    assert NB.case_ok("Alder Works LTD", "Alder Works Ltd")            # a legal form in capitals
    assert not NB.case_ok("Fern LED", "Fern Led")                      # a short capitals word
    assert NB.spelling_label("Fern LED", "Fern Led") == "letter_case"
    # nothing looser: a hyphen for a space is a separate, typed rule; the rest are candidates
    assert NB.norm("Fern-Ledger") != NB.norm("Fern Ledger")
    assert NB.hs_key("Fern-Ledger") == NB.hs_key("Fern Ledger")
    assert NB.spelling_label("Fern-Ledger", "FernLedger") == "joined_spaced"
    assert NB.spelling_label("Ash Ford", "Ashford") == "joined_spaced"
    assert NB.spelling_label("Tower 1-2", "Tower 12") == "digits"
    assert NB.spelling_label("Alder's", "Alder") == "possessive"
    assert NB.spelling_label("Zoë Works", "Zoe Works") == "diacritics"
    assert NB.spelling_label("Fern.Ledger", "Fern Ledger") in ("punctuation", "joined_spaced")
    assert NB.exact_key("Fern Ledger") != NB.exact_key("Fern Ledgers")


def test_legal_form_split_reuses_identity_rules():
    assert NB.split("Larch Holdings Ltd") == ("larchholdings", ("ltd",))
    assert NB.split("Larch Holdings") == ("larchholdings", ())
    assert NB.split("Larch Holdings Inc")[1] == ("inc",)
    # an ambiguous short form counts only in capitals
    assert NB.split("Birch as")[1] == ()


def test_last_first_uses_the_store_person_fold():
    assert NB.last_first("Quill, Maren") == "Maren Quill"
    assert NB.last_first("Larch Holdings, Inc") is None          # an org marker: never reordered
    assert NB.last_first("Maren Quill") is None


def test_column_typing_rules():
    orgs = ["Larch Holdings Ltd", "Alder Systems", "Sorrel Partners GmbH", "Birch Works"]
    assert NB._column_kind(orgs) == "org"
    people = ["Maren Quill", "Quill, Odell", "P. Vasko", "Tomas Brandt"]
    assert NB._column_kind(people) == "person"
    systems = ["Fern Ledger", "Moss Portal", "Clover Archive", "Sage Vault Ltd", "Dill Tracker Inc"]
    assert NB._column_kind(systems) == "name"           # mixed evidence: neither fold is typed in
    assert NB._column_kind(["CT-0101", "CT-0102"]) == ""
    # the edges: "most" means MORE than half of the name-like cells
    assert NB._column_kind(["Larch Holdings Ltd", "Alder Works", "Fern Ledger", "Moss Portal"]) == "name"
    assert NB._column_kind(["Larch Holdings Ltd", "Alder Works", "Fern Ledger"]) == "org"
    assert NB._column_kind(["Maren Quill", "Tomas Brandt", "Moss Portal 2", "Sage Vault 9"]) == "name"
    assert NB._column_kind(["Maren Quill", "Tomas Brandt", "Fern Ledger"]) == "person"
    # one organisation-looking cell keeps a column from being typed as people
    assert NB._column_kind(["Maren Quill", "Tomas Brandt", "Odell Vasko", "Alder Works"]) == "name"
    # cells that do not look like names do not count either way
    assert NB._column_kind(["Maren Quill", "CT-0101", "2027-03-01", "n/a"]) == "person"
    # the header only narrows: a vendor column is organisations, a system column is never people
    assert NB._column_kind(["Maren Quill", "Tomas Brandt"], "Vendor") == "org"
    assert NB._column_kind(["Fern Ledger", "Moss Portal"], "System") == "name"
    assert NB._column_kind(["Fern Ledger", "Moss Portal"], "Owner") == "person"
    assert NB._column_kind(["Larch Holdings Ltd", "Alder Works"], "System") == "org"
    assert not NB.looks_name("CT-0101") and not NB.looks_name("2027-03-01")
    assert NB.looks_name("Larch Holdings Ltd")


# ── a project on disk ─────────────────────────────────────────────────────────────────────────

def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("CG_TOPOLOGY", "topologies/universal.yaml")
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    for v in ("CG_READ_ONLY", "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_NAME_BOOK",
              "CG_DERIVED_BACKGROUND", "CG_STORE_READERS"):
        monkeypatch.delenv(v, raising=False)


def _xlsx(path, title, header, rows):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = title
    ws.append(header)
    for r in rows:
        ws.append(r)
    wb.save(path)


REGISTER = [["CT-0101", "Larch Holdings Ltd", 100], ["CT-0102", "Larch Holdings", 200],
            ["CT-0103", "LARCH-HOLDINGS LTD", 300], ["CT-0104", "Larch Hldgs", 400],
            ["CT-0105", "Alder Systems GmbH", 500], ["CT-0106", "Alder Systems Inc", 600],
            ["CT-0107", "Alder Systems", 700], ["CT-0108", "Larch", 800],
            ["CT-0109", "Sorrel Partners", 900], ["CT-0110", "Sorrel Partners LLC", 50]]
OWNERS = [["Fern Ledger", "Maren Quill"], ["Fern-Ledger", "Quill, Maren"],
          ["FernLedger", "M. Quill"], ["Fern Led.", "Odell Quill"], ["Moss Portal", "Tomas Brandt"],
          ["Moss Scheduler", "Brandt, Tomas"]]


@pytest.fixture()
def S(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch)
    import canongraph.server as S
    S._reset_backend()
    room = tmp_path / "room"
    room.mkdir()
    _xlsx(room / "register.xlsx", "Contracts", ["Contract ID", "Vendor", "Value"], REGISTER)
    _xlsx(room / "inventory.xlsx", "Systems", ["System", "Owner"], OWNERS)
    (room / "note.md").write_text(
        "# Supply note\n\nThe agreement is with Rowan Analytics Limited (“Rowan”). "
        "Rowan supports the Fern Ledger.\n")
    for f in ("register.xlsx", "inventory.xlsx", "note.md"):
        assert S.ingest_file(str(room / f)).get("extracted")
    S.room = room
    yield S
    S._reset_backend()


def _group(S, name):
    assert NB.settle(S._store())
    b = NB.book(S._store())
    gid = b.group_of(name)
    return set(b.forms(gid)) if gid else set()


def test_automatic_joins_on_a_project(S):
    g = _group(S, "Larch Holdings Ltd")
    assert {"Larch Holdings Ltd", "LARCH-HOLDINGS LTD"} <= g
    assert "Larch Holdings" not in g              # a dropped legal form: a candidate only (e2 stop)
    assert "Larch Hldgs" not in g                 # an abbreviation is a candidate only
    assert "Larch" not in g                       # a parent / brand is never folded in
    assert _group(S, "Fern Ledger") >= {"Fern Ledger", "Fern-Ledger"}    # hyphen/space, one column
    assert _group(S, "FernLedger") == {"FernLedger"}       # joined vs spaced: a candidate (round 2)
    assert "Fern Led." not in _group(S, "Fern Ledger")
    assert _group(S, "Maren Quill") >= {"Maren Quill", "Quill, Maren"}
    assert "M. Quill" not in _group(S, "Maren Quill")          # initials: candidate only
    assert "Odell Quill" not in _group(S, "Maren Quill")       # a shared surname: never
    assert _group(S, "Tomas Brandt") >= {"Tomas Brandt", "Brandt, Tomas"}
    assert _group(S, "Rowan") >= {"Rowan", "Rowan Analytics Limited"}    # stated in a document
    assert _group(S, "Sorrel Partners") == {"Sorrel Partners"}


def test_a_shared_first_word_is_a_candidate_never_a_join(S):
    assert "Moss Scheduler" not in _group(S, "Moss Portal")
    out = NB.names(S._store(), "Moss Portal")
    assert ("Moss Scheduler", "first_word") in {(c["form"], c["rule"]) for c in out["candidates"]}


def test_an_abbreviation_two_names_could_claim_joins_neither(S):
    _xlsx(S.room / "v2.xlsx", "Vendors", ["Vendor", "Value"],
          [["Linden Harbour Works", 1], ["Larch Hill Works", 2], ["LHW", 3]])
    S.ingest_file(str(S.room / "v2.xlsx"))
    assert "LHW" not in _group(S, "Larch Hill Works") and "LHW" not in _group(S, "Linden Harbour Works")
    out = NB.names(S._store(), "LHW")
    forms = {c["form"] for c in out["candidates"] if c["rule"] == "abbreviation"}
    assert {"Linden Harbour Works", "Larch Hill Works"} <= forms


def test_the_person_fold_never_applies_outside_a_person_column(S):
    _xlsx(S.room / "v3.xlsx", "Vendors", ["Vendor", "Value"],
          [["Hazel, Brook", 1], ["Brook Hazel", 2], ["Alder Works Ltd", 3], ["Birch Yard Ltd", 4]])
    S.ingest_file(str(S.room / "v3.xlsx"))
    assert "Brook Hazel" not in _group(S, "Hazel, Brook")


def test_two_legal_forms_never_join_and_the_bare_form_is_ambiguous(S):
    a, b = _group(S, "Alder Systems GmbH"), _group(S, "Alder Systems Inc")
    assert "Alder Systems Inc" not in a and "Alder Systems GmbH" not in b
    bare = _group(S, "Alder Systems")
    assert bare == {"Alder Systems"}
    out = NB.names(S._store(), "Alder Systems")
    rules = {(c["form"], c["rule"]) for c in out["candidates"]}
    assert ("Alder Systems GmbH", "ambiguous_legal_form") in rules
    assert ("Alder Systems Inc", "ambiguous_legal_form") in rules


def test_candidates_carry_their_rule_and_are_never_same(S):
    bare = NB.names(S._store(), "Larch Holdings")
    cands = {(c["form"], c["rule"]) for c in bare["candidates"]}
    assert ("Larch Hldgs", "abbreviation") in cands
    assert ("Larch Holdings Ltd", "legal_form") in cands      # one legal form in sight: a candidate
    assert [f["form"] for f in bare["same"]] == ["Larch Holdings"]
    out = NB.names(S._store(), "Larch Holdings Ltd")
    assert out["found"]
    forms = {f["form"]: f for f in out["same"]}
    assert forms["LARCH-HOLDINGS LTD"]["rule"] == "hyphen_space"
    assert forms["Larch Holdings Ltd"]["cite"]["locator"].startswith("Contracts!B")
    assert forms["Larch Holdings Ltd"]["tables"] >= 1
    people = NB.names(S._store(), "Maren Quill")
    assert ("M. Quill", "initials") in {(c["form"], c["rule"]) for c in people["candidates"]}


def test_legal_fold_needs_an_organisation_context(tmp_path, monkeypatch):
    """A bare form in a column that is not an organisation column does not take a legal form."""
    _env(tmp_path, monkeypatch)
    import canongraph.server as S
    S._reset_backend()
    try:
        _xlsx(tmp_path / "a.xlsx", "Sites", ["Site", "Lead"],
              [["Hazel Yard", "Pia Vasko"], ["Cedar Hall", "Ines Okafor"]])
        _xlsx(tmp_path / "b.xlsx", "Firms", ["Firm", "Value"], [["Hazel Yard Ltd", 1], ["Cedar Partners", 2]])
        for f in ("a.xlsx", "b.xlsx"):
            S.ingest_file(str(tmp_path / f))
        assert "Hazel Yard Ltd" in _group(S, "Hazel Yard Ltd")     # the cell is in the book
        assert "Hazel Yard Ltd" not in _group(S, "Hazel Yard")
    finally:
        S._reset_backend()


# ── corrections ───────────────────────────────────────────────────────────────────────────────

def test_names_same_joins_two_groups_and_undo_restores(S):
    s = S._store()
    r = _rec(s, NB.KIND_SAME, "Larch Hldgs", "Larch Holdings", "person")
    assert "Larch Hldgs" in _group(S, "Larch Holdings")
    rule = {f["form"]: f["rule"] for f in NB.names(s, "Larch Holdings")["same"]}
    assert rule["Larch Hldgs"] == "names_same"
    _undo(s, r["id"], "person")
    assert "Larch Hldgs" not in _group(S, "Larch Holdings")


def test_names_different_wins_over_every_automatic_rule(S):
    s = S._store()
    _rec(s, NB.KIND_DIFFERENT, "Fern-Ledger", "Fern Ledger", "person")
    assert "Fern-Ledger" not in _group(S, "Fern Ledger")
    _rec(s, NB.KIND_DIFFERENT, "LARCH-HOLDINGS LTD", "Larch Holdings Ltd", "person")
    assert "LARCH-HOLDINGS LTD" not in _group(S, "Larch Holdings Ltd")
    _rec(s, NB.KIND_DIFFERENT, "Rowan", "Rowan Analytics Limited", "person")
    assert "Rowan" not in _group(S, "Rowan Analytics Limited")
    _rec(s, NB.KIND_DIFFERENT, "Quill, Maren", "Maren Quill", "person")
    assert "Quill, Maren" not in _group(S, "Maren Quill")
    # and over a person's own earlier names_same of the pair (the latest wins)
    _rec(s, NB.KIND_SAME, "Larch Hldgs", "Larch Holdings Ltd", "person")
    assert "Larch Hldgs" in _group(S, "Larch Holdings Ltd")
    _rec(s, NB.KIND_DIFFERENT, "Larch Hldgs", "Larch Holdings Ltd", "person")
    assert "Larch Hldgs" not in _group(S, "Larch Holdings Ltd")


def test_a_correction_of_one_written_name_is_refused(S):
    with pytest.raises(NB.NamesError):
        _rec(S._store(), NB.KIND_DIFFERENT, "Larch Holdings", "Larch  Holdings", "person")


def test_corrections_survive_rebuild_reimport_and_redaction(S):
    s = S._store()
    _rec(s, NB.KIND_SAME, "Larch Hldgs", "Larch Holdings", "person")
    _rec(s, NB.KIND_DIFFERENT, "Fern-Ledger", "Fern Ledger", "person")
    S.rebuild_from_log() if hasattr(S, "rebuild_from_log") else s.replay()
    NB.settle(s)
    assert "Larch Hldgs" in _group(S, "Larch Holdings")
    assert "Fern-Ledger" not in _group(S, "Fern Ledger")
    S.ingest_file(str(S.room / "register.xlsx"))           # re-import: same version
    assert "Larch Hldgs" in _group(S, "Larch Holdings")
    with s.write_lock():
        s.redact_document("note.md")
    s.replay()
    NB.settle(s)
    assert "Larch Hldgs" in _group(S, "Larch Holdings")
    assert "Fern-Ledger" not in _group(S, "Fern Ledger")


def test_a_join_whose_only_support_is_a_redacted_document_goes_in_the_same_transaction(S):
    s = S._store()
    assert _group(S, "Rowan") >= {"Rowan Analytics Limited"}
    with s.write_lock():
        s.redact_document("note.md")
        # nothing derived from the redacted text is left, before any rebuild or read
        left = s._conn.execute("SELECT COUNT(*) FROM name_book").fetchone()[0]
        assert left == 0
        assert not s._conn.execute("SELECT 1 FROM name_src WHERE doc_id = 'note.md'").fetchone()
        assert not s._conn.execute("SELECT 1 FROM name_link WHERE doc_id = 'note.md'").fetchone()
    s.replay()
    NB.settle(s)
    assert _group(S, "Rowan") == set()
    rows = NB.rows(s)
    assert not any("Rowan" in r[2] for r in rows)
    assert "LARCH-HOLDINGS LTD" in _group(S, "Larch Holdings Ltd")   # the rest is re-derived


# ── incremental equals full ───────────────────────────────────────────────────────────────────

def _full(s):
    assert NB.settle(s)
    with s._lock:
        NB.reset(s._conn)
        s._conn.commit()
    s.__dict__.pop("_namebook_seen", None)
    _build(s)
    return sorted(NB.rows(s), key=repr)


def test_incremental_equals_full_through_batches_changes_deletes_and_redaction(S, tmp_path):
    s = S._store()
    inc = sorted(NB.rows(s), key=repr)
    assert inc == _full(s)
    # a second batch
    _xlsx(S.room / "more.xlsx", "Vendors", ["Vendor", "Value"], [["Birch Works Ltd", 1], ["Birch-Works Ltd", 2], ["Alder Systems GmbH", 3]])
    S.ingest_file(str(S.room / "more.xlsx"))
    inc = sorted(NB.rows(s), key=repr)
    assert "Birch-Works Ltd" in _group(S, "Birch Works Ltd")
    assert inc == _full(s)
    # a changed file (new version)
    _xlsx(S.room / "more.xlsx", "Vendors", ["Vendor", "Value"], [["Birch Works Ltd", 1], ["BirchWorks Ltd", 2]])
    S.ingest_file(str(S.room / "more.xlsx"))
    inc = sorted(NB.rows(s), key=repr)
    assert "Birch-Works Ltd" not in _group(S, "Birch Works Ltd")
    assert "BirchWorks Ltd" not in _group(S, "Birch Works Ltd")      # joined: a candidate only
    assert inc == _full(s)
    # a delete (forget) and a redaction
    S.forget_document("more.xlsx") if hasattr(S, "forget_document") else None
    assert NB.settle(s)                      # round 4: a forget asks for the build
    inc = sorted(NB.rows(s), key=repr)
    assert inc == _full(s)
    with s.write_lock():
        s.redact_document("note.md")
    s.replay()
    NB.settle(s)
    inc = sorted(NB.rows(s), key=repr)
    assert inc == _full(s)


def test_two_store_objects_alternating_give_the_same_book(S):
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    a = S._store()
    b = SqliteLogStore(a.db_path)
    b.init_schema()
    try:
        ra = sorted(NB.rows(a), key=repr)
        rb = sorted(NB.rows(b), key=repr)
        assert ra == rb
        _rec(b, NB.KIND_SAME, "Larch Hldgs", "Larch Holdings", "person")
        assert "Larch Hldgs" in set(NB.book(a).forms(NB.book(a).group_of("Larch Holdings")))
        _xlsx(S.room / "c.xlsx", "C", ["Vendor", "Value"], [["Hazel Labs", 1], ["Hazel Labs Ltd", 2]])
        S.ingest_file(str(S.room / "c.xlsx"))
        assert sorted(NB.rows(b), key=repr) == sorted(NB.rows(a), key=repr)
    finally:
        b.close()


def test_work_per_batch_is_proportional_to_new_versions(S):
    s = S._store()
    _build(s)
    s.__dict__["_namebook_docs_read"] = 0
    _xlsx(S.room / "d.xlsx", "D", ["Vendor", "Value"], [["Hazel Labs", 1], ["Hazel Labs Ltd", 2]])
    S.ingest_file(str(S.room / "d.xlsx"))                   # the import is the writer: it reads
    assert s.__dict__["_namebook_docs_read"] == 1          # the new document only, not the project
    _build(s)
    _build(s)
    assert s.__dict__["_namebook_docs_read"] == 1          # nothing moved: nothing read


# ── the glossary's redaction gap (e1 report 4.2) ─────────────────────────────────────────────

def test_glossary_serves_nothing_from_a_redacted_document(tmp_path, monkeypatch):
    """A glossary group derived from a redacted document must not be served from the saved view,
    nor stay readable in any saved file, even where reads take the saved view (stale reads)."""
    _env(tmp_path, monkeypatch)
    import canongraph.server as S
    from canongraph import derived, glossary
    S._reset_backend()
    try:
        note = tmp_path / "site_key.txt"
        note.write_text("Site codes: ASG = Ashgate, DUN = Dunholm (Site 2). Dunholm ran at 91%.\n")
        other = tmp_path / "other.txt"
        other.write_text("Quarterly note: the Ashgate plant ran well.\n")
        S.ingest_file(str(note))
        S.ingest_file(str(other))
        s = S._store()
        g = glossary.get(s)
        assert g.group("DUN") is not None                     # the group exists before
        S.redact(note.name)
        monkeypatch.setattr(derived, "stale_reads_ok", lambda: True)
        after = glossary.get(S._store(), stale_ok=True)
        assert after.group("DUN") is None
        ddir = tmp_path / "data"
        for root, _d, files in os.walk(ddir):
            for f in files:
                if "derived" not in root:
                    continue
                with open(os.path.join(root, f), "rb") as fh:
                    assert b"Dunholm" not in fh.read(), f
    finally:
        S._reset_backend()


# ── where the book is read ────────────────────────────────────────────────────────────────────

def _reg(S):
    return next(t["table"] for t in S.tables(op="list")["tables"] if t["doc_id"] == "register.xlsx")


def test_tables_same_as_and_plain_equality_unchanged(S):
    reg = _reg(S)
    plain = S.tables(op="read", table=reg, where={"vendor": "Larch Holdings Ltd"})
    assert plain["matched_rows"] == 1
    assert "names_note" in plain and "same_as" in plain["names_note"]
    same = S.tables(op="read", table=reg, where={"vendor": {"same_as": "Larch Holdings Ltd"}})
    assert same["matched_rows"] == 2              # never the bare form, the abbreviation or "Larch"
    lst = S.tables(op="aggregate", table=reg, where=[["vendor", "same_as", "Larch Holdings Ltd"]])
    assert lst["rows"][0]["values"][0] == 2
    unknown = S.tables(op="read", table=reg, where={"vendor": {"same_as": "Hornbeam Works"}})
    assert unknown["matched_rows"] == 0
    grouped = S.tables(op="aggregate", table=reg, group_by=["vendor"])
    assert "names_note" in grouped and "grouped by vendor" in grouped["names_note"]


def test_no_note_when_a_name_has_no_other_form(S):
    reg = _reg(S)
    out = S.tables(op="read", table=reg, where={"contract_id": "CT-0101"})
    assert "names_note" not in out


def test_sql_names_view_and_same_as_function(S):
    reg = _reg(S)
    out = S.sql(f"SELECT COUNT(*) AS n FROM {reg} WHERE same_as(vendor, ?)", ["Larch Holdings Ltd"])
    assert out["rows"][0]["n"] == 2, out
    v = S.sql("SELECT surface, rule, group_id FROM names WHERE status = 'same' AND surface IN (?, ?)",
              ["Quill, Maren", "Maren Quill"])
    assert len(v["rows"]) == 2 and len({r["group_id"] for r in v["rows"]}) == 1, v
    assert "last_first" in {r["rule"] for r in v["rows"]}
    j = S.sql(f"SELECT n.group_id g, COUNT(*) c FROM {reg} r JOIN names n ON n.surface = r.vendor "
              f"AND n.status = 'same' GROUP BY n.group_id ORDER BY c DESC")
    assert j["rows"][0]["c"] == 2
    assert "error" not in j


def test_grep_same_as_counts_every_form_never_a_different_legal_form(S, tmp_path):
    for i, line in enumerate(["Signed by Larch Holdings Ltd.", "Larch-Holdings sent the invoice.",
                              "Larch Holdings Inc is another company.", "Larch Hldgs replied.",
                              "Larch Holdings as of today"]):
        (S.room / f"p{i}.md").write_text(f"# Note {i}\n\n{line}\n")
        S.ingest_file(str(S.room / f"p{i}.md"))
    docs = [f"p{i}.md" for i in range(5)]
    out = S.grep(same_as="Larch Holdings Ltd", docs=docs)
    got = {b["doc_id"] for b in out["by_doc"]}
    assert got == {"p0.md"}, out                          # the bare form is only a candidate
    assert out["same_as"]["in_name_book"]
    out = S.grep(same_as="Larch Holdings", docs=docs)
    got = {b["doc_id"] for b in out["by_doc"]}
    # never "... Ltd", never "... Inc"; and "Larch-Holdings" written in text is untyped, so the
    # hyphen for a space is only a candidate there (round 2)
    assert got == {"p4.md"}, out
    plain = S.grep(pattern="Larch Holdings", docs=docs)
    assert "same_as" not in plain


def test_names_read_tool(S):
    out = S.names("Larch Holdings")
    assert out["found"] and out["head"] == "Larch Holdings"
    assert not S.names("Hornbeam Works")["found"]


def test_search_expands_through_same_groups(S, monkeypatch):
    from canongraph import queryexpand
    terms = NB.expansion_terms(S._store(), "Who supplies Fern-Ledger?")
    assert "Fern Ledger" in terms
    assert "Fern Led." not in terms and "FernLedger" not in terms   # candidates never widen it
    monkeypatch.setenv("CG_NAME_BOOK", "off")
    assert NB.expansion_terms(S._store(), "Who supplies Fern-Ledger?") == []
    assert queryexpand.MAX_EXTRA >= 1


# ── REST and the AI app ───────────────────────────────────────────────────────────────────────

def test_rest_routes_record_undo_and_answer(S, monkeypatch):
    from starlette.testclient import TestClient
    monkeypatch.setenv("CG_ALLOW_ANONYMOUS", "1")
    c = TestClient(S.build_rest_app())
    r = c.post("/v1/names/same", json={"a": "Larch Hldgs", "b": "Larch Holdings"})
    assert r.status_code == 200, r.text
    eid = r.json()["id"]
    assert "Larch Hldgs" in _group(S, "Larch Holdings")
    got = c.get("/v1/names", params={"name": "Larch Hldgs"}).json()
    assert got["found"] and got["group"] == NB.book(S._store()).group_of("Larch Holdings")
    assert c.post("/v1/names/undo", json={"id": eid}).status_code == 200
    assert "Larch Hldgs" not in _group(S, "Larch Holdings")
    assert c.post("/v1/names/same", json={"a": "Larch", "b": "Larch "}).status_code == 400
    # an AI app's proposal changes nothing until the person answers
    p = S.names_propose("Fern Led.", "Fern Ledger", same=True, reason="listed_as_the_same",
                        cite={"doc_id": "inventory.xlsx", "locator": "Systems!A5"})
    assert p["proposed"] and "Fern Led." not in _group(S, "Fern Ledger")
    lst = c.get("/v1/names/corrections").json()
    assert [x["id"] for x in lst["proposals"]] == [p["id"]]
    assert c.post("/v1/names/proposals/answer",
                  json={"id": p["id"], "outcome": "approved"}).status_code == 200
    assert "Fern Led." in _group(S, "Fern Ledger")
    assert c.get("/v1/names/corrections").json()["proposals"] == []


def test_an_ai_app_can_never_join_or_split_names_by_itself(S, monkeypatch):
    from canongraph import slim
    monkeypatch.setenv("CG_AGENT_REMOVALS", "allow")          # even with the owner's standing yes
    out = slim.manage("names_propose", {"a": "Larch Hldgs", "b": "Larch Holdings"})
    assert "Larch Hldgs" not in _group(S, "Larch Holdings")
    assert NB.pending(S._store()), out
    out = slim.manage("names_propose", {"a": "Larch Hldgs", "b": "Larch Holdings",
                                        "_approved": True})
    assert "Larch Hldgs" not in _group(S, "Larch Holdings")


def test_manage_tool_applies_only_on_the_persons_yes(S):
    import asyncio
    from canongraph import slim

    class Ctx:
        def __init__(self, yes):
            self.yes = yes

        async def elicit(self, message, schema):
            class R:
                pass
            r = R()
            r.action = "accept" if self.yes is not None else "cancel"
            r.data = schema(allow=bool(self.yes))
            return r
    out = asyncio.run(slim.manage_tool("names_propose", {"a": "Larch Hldgs", "b": "Larch Holdings"},
                                       None, Ctx(False)))
    assert "said no" in out and "Larch Hldgs" not in _group(S, "Larch Holdings")
    out = asyncio.run(slim.manage_tool("names_propose", {"a": "Larch Hldgs", "b": "Larch Holdings"},
                                       None, Ctx(True)))
    assert "Larch Hldgs" in _group(S, "Larch Holdings"), out


# ── no variants: every reply byte-identical ───────────────────────────────────────────────────

def test_a_project_without_variants_replies_byte_identically(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch)
    import canongraph.server as S
    S._reset_backend()
    try:
        _xlsx(tmp_path / "r.xlsx", "Contracts", ["Contract ID", "Vendor", "Owner"],
              [["CT-1", "Larch Holdings Ltd", "Maren Quill"], ["CT-2", "Alder Systems", "Odell Vasko"],
               ["CT-3", "Larch Holdings Ltd", "Maren Quill"]])
        (tmp_path / "c.md").write_text("# Agreement\n\nMade with Larch Holdings Ltd for the "
                                       "Fern Ledger.\n")
        for f in ("r.xlsx", "c.md"):
            S.ingest_file(str(tmp_path / f))
        reg = S.tables(op="list")["tables"][0]["table"]

        def replies():
            out = [S.tables(op="read", table=reg, where={"vendor": "Larch Holdings Ltd"}),
                   S.tables(op="aggregate", table=reg, group_by=["vendor"]),
                   S.tables(op="aggregate", table=reg, where={"owner": "Maren Quill"}),
                   S.sql(f"SELECT vendor, COUNT(*) n FROM {reg} GROUP BY vendor"),
                   S.grep(pattern="Larch Holdings"),
                   S.figures(entity="Larch Holdings Ltd"),
                   S.search("Which contracts are with Larch Holdings Ltd?", top_k=5)]
            return json.dumps(out, sort_keys=True, default=str)
        on = replies()
        monkeypatch.setenv("CG_NAME_BOOK", "off")
        off = replies()
        assert on == off
    finally:
        S._reset_backend()


# ── cost at the size of a real project ────────────────────────────────────────────────────────

def test_derive_cost_at_1500_documents():
    """The re-derive from stored sources at 1,500 documents (about 21,000 distinct written names,
    about 20 name-like cells or statements per document): time and peak Python memory, printed
    for the report (-s). A generous bound only guards against a quadratic slip."""
    import random
    import sqlite3
    import time
    import tracemalloc
    conn = sqlite3.connect(":memory:")
    NB.ensure_schema(conn)
    conn.execute("CREATE TABLE event_log (event_id INTEGER PRIMARY KEY, kind TEXT, payload TEXT)")
    rng = random.Random(7)
    a = ["Larch", "Alder", "Sorrel", "Birch", "Rowan", "Hazel", "Aspen", "Cedar", "Willow", "Maple",
         "Fern", "Moss", "Clover", "Sedge", "Tansy", "Basil", "Lupin", "Vetch", "Mallow", "Borage"]
    b = ["Holdings", "Systems", "Ledger", "Portal", "Vault", "Works", "Labs", "Yard", "Depot", "Hub",
         "Gateway", "Tracker", "Archive", "Monitor", "Partners", "Router", "Billing", "Park"]
    c = ["North", "East", "Prime", "Grand", "Upper", "Lower", "Old", "New", "Central", "Outer"]
    people = [f"{f} {l}" for f in ("Maren", "Odell", "Pia", "Tomas", "Wren", "Ines", "Dara", "Nell")
              for l in ("Quill", "Vasko", "Brandt", "Okafor", "Lamont", "Jardine", "Halloran")]
    e = ["Trading", "Supply", "Ventures", "Office", "Branch", "Unit"]
    pool = [f"{x} {y} {z} {w}" for x in a for y in b for z in c for w in e][:20000] + people
    rows, cols = [], []
    for d in range(1500):
        doc = f"d{d:04d}.xlsx"
        cols.append((doc, "t.vendor", "org"))
        cols.append((doc, "t.owner", "person"))
        for k in range(18):
            s = pool[rng.randrange(20000)]
            form = rng.choice([s, s + " Ltd", s.replace(" ", "-", 1), s.upper()])
            rows.append((doc, "cell", "t.vendor", form, f"Sheet!B{k + 2}"))
        for k in range(2):
            p = rng.choice(people)
            rows.append((doc, "cell", "t.owner", rng.choice([p, ", ".join(p.split()[::-1])]),
                         f"Sheet!C{k + 2}"))
    conn.executemany("INSERT OR IGNORE INTO name_src VALUES (?, ?, ?, ?, ?)", rows)
    conn.executemany("INSERT OR IGNORE INTO name_col VALUES (?, ?, ?)", cols)
    distinct = conn.execute("SELECT COUNT(DISTINCT surface) FROM name_src").fetchone()[0]
    tracemalloc.start()
    t0 = time.perf_counter()
    out = NB.derive(conn)
    secs = time.perf_counter() - t0
    bk = NB.Book(out)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    print(f"\nname book at 1,500 documents: {len(rows)} sources, {distinct} distinct names, "
          f"{len(out)} rows, {len(bk)} groups; derive {secs:.2f} s, peak Python memory "
          f"{peak / 1e6:.0f} MB")
    assert secs < 120


# ── round 2: the review's probes, asserting the CORRECT behaviour ────────────────────────────

@pytest.fixture()
def P(tmp_path, monkeypatch):
    """The review's fixture: an empty project; S.tmp is the folder files are written to."""
    _env(tmp_path, monkeypatch)
    import canongraph.server as S
    S._reset_backend()
    S.tmp = tmp_path
    yield S
    S._reset_backend()


def _ingest(S, *names):
    for f in names:
        S.ingest_file(str(S.tmp / f))


def _gid(S, name):
    assert NB.settle(S._store())
    return NB.book(S._store()).group_of(name)


def _cands(S, name):
    assert NB.settle(S._store())
    return {(c["form"], c["rule"]) for c in NB.names(S._store(), name).get("candidates", [])}


def test_different_numbers_are_never_joined(P):
    _xlsx(P.tmp / "sites.xlsx", "Sites", ["Building", "Area"],
          [["Tower 1-2", 10], ["Tower 12", 20], ["Tower 3", 30], ["Tower 4", 40]])
    _ingest(P, "sites.xlsx")
    g = _gid(P, "Tower 12")
    assert g is not None and g != _gid(P, "Tower 1-2")
    assert ("Tower 1-2", "digits") in _cands(P, "Tower 12")


def test_a_person_and_a_firm_are_never_joined_by_spelling(P):
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor", "Owner"],
          [["CT-1", "Ashford", "Ash Ford"], ["CT-2", "Larch Holdings Ltd", "Maren Quill"],
           ["CT-3", "Alder Works Ltd", "Tomas Brandt"]])
    _ingest(P, "reg.xlsx")
    g = _gid(P, "Ashford")
    assert g is not None and g != _gid(P, "Ash Ford")
    reg = P.tables(op="list")["tables"][0]["table"]
    out = P.tables(op="read", table=reg, where={"vendor": {"same_as": "Ash Ford"}})
    assert out["matched_rows"] == 0                    # the person never counts the firm's row
    assert ("Ashford", "joined_spaced") in _cands(P, "Ash Ford")


def test_a_hyphen_for_a_space_between_a_person_and_a_firm_is_a_candidate(P):
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor", "Owner"],
          [["CT-1", "Ash-Ford", "Ash Ford"], ["CT-2", "Larch Holdings Ltd", "Maren Quill"],
           ["CT-3", "Alder Works Ltd", "Tomas Brandt"]])
    _ingest(P, "reg.xlsx")
    assert _gid(P, "Ash-Ford") != _gid(P, "Ash Ford")
    assert ("Ash-Ford", "hyphen_space") in _cands(P, "Ash Ford")


def test_a_possessive_is_never_joined(P):
    _xlsx(P.tmp / "v.xlsx", "Vendors", ["Vendor", "Spend"],
          [["Alder's", 1], ["Alder", 2], ["Larch Holdings Ltd", 3]])
    _ingest(P, "v.xlsx")
    g = _gid(P, "Alder")
    assert g is not None and g != _gid(P, "Alder's")
    assert ("Alder's", "possessive") in _cands(P, "Alder")


def test_a_term_two_legal_forms_define_joins_neither(P):
    (P.tmp / "a.md").write_text("# Supply A\n\nThe agreement is with Larch Holdings Ltd (“Larch”). "
                                "Larch delivers the units.\n")
    (P.tmp / "b.md").write_text("# Supply B\n\nThe agreement is with Larch Holdings Inc (“Larch”). "
                                "Larch delivers the parts.\n")
    _ingest(P, "a.md", "b.md")
    b = NB.book(P._store())
    g = b.group_of("Larch")
    g_ltd, g_inc = b.group_of("Larch Holdings Ltd"), b.group_of("Larch Holdings Inc")
    assert g_ltd is not None and g_inc is not None and g_ltd != g_inc
    assert g not in (g_ltd, g_inc)
    rules = {r for _f, r in _cands(P, "Larch")}
    assert "ambiguous_term" in rules


def test_last_first_never_joins_onto_a_firm(P):
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor", "Owner"],
          [["CT-1", "Rowan-Birch", "Birch, Rowan"], ["CT-2", "Larch Holdings Ltd", "Maren Quill"],
           ["CT-3", "Alder Works Ltd", "Tomas Brandt"], ["CT-4", "Rowan Birch Ltd", "Rowan Birch"]])
    _ingest(P, "reg.xlsx")
    g = _gid(P, "Birch, Rowan")
    assert g is not None and g != _gid(P, "Rowan-Birch")
    assert g == _gid(P, "Rowan Birch")                 # both person-typed: joined, as before


def test_no_note_on_a_project_without_variants(P, monkeypatch):
    """Two different vendors share a first word; nothing is written two ways. Every reply is the
    one the book switched off gives (the code path before this branch), and no new key or line
    appears: asserted by equality with CG_NAME_BOOK=off plus the absence of every new key."""
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor", "Value"],
          [["CT-1", "Alder Systems", 1], ["CT-2", "Alder Logistics", 2],
           ["CT-3", "Larch Holdings Ltd", 3]])
    _ingest(P, "reg.xlsx")
    reg = P.tables(op="list")["tables"][0]["table"]

    def replies():
        return [P.tables(op="read", table=reg, where={"vendor": "Alder Systems"}),
                P.tables(op="aggregate", table=reg, group_by=["vendor"]),
                P.tables(op="aggregate", table=reg, where={"vendor": "Alder Systems"}),
                P.sql(f"SELECT vendor, COUNT(*) n FROM {reg} GROUP BY vendor")]
    on = replies()
    assert ("Alder Logistics", "first_word") in _cands(P, "Alder Systems")   # the candidate exists
    blob = json.dumps(on, sort_keys=True, default=str)
    for new in ("names_note", "same_as", "cg.names", "MAY be the same", "name book"):
        assert new not in blob, new
    monkeypatch.setenv("CG_NAME_BOOK", "off")
    assert json.dumps(replies(), sort_keys=True, default=str) == blob


def test_note_says_a_legal_form_candidate_may_be_the_same(S):
    reg = _reg(S)
    out = S.tables(op="read", table=reg, where={"vendor": "Larch Holdings"})
    assert "MAY be the same" in out.get("names_note", "") and "cg.names" in out["names_note"]
    assert "Larch Hldgs" not in out["names_note"]      # an abbreviation is never in the note


# ── round 2: proposals carry no free text; redaction ─────────────────────────────────────────

def test_a_proposal_takes_a_reason_label_and_a_checked_citation_only(P):
    (P.tmp / "note.md").write_text("# Supply note\n\nThe agreement is with Rowan Analytics Limited "
                                   "(“Rowan”). Rowan supports the Fern Ledger.\n")
    _ingest(P, "note.md")
    s = P._store()
    with pytest.raises(NB.NamesError):
        _rec(s, NB.KIND_SAME, "Rowan", "Rowan Analytics Limited", "assistant", proposed=True,
                  reason="note.md: Rowan Analytics Limited (Rowan) supports the Fern Ledger")
    with pytest.raises(NB.NamesError):
        _rec(s, NB.KIND_SAME, "Rowan", "Rowan Analytics Limited", "assistant", proposed=True,
                  reason="defined_in_a_document", cite={"doc_id": "missing.md"})
    with pytest.raises(NB.NamesError):
        _rec(s, NB.KIND_SAME, "Rowan", "Rowan Analytics Limited", "assistant", proposed=True,
                  reason="defined_in_a_document",
                  cite={"doc_id": "note.md", "locator": "Rowan supports the Fern Ledger"})
    p = P.names_propose("Rowan", "Rowan Analytics Limited", reason="the note says so")
    assert p.get("code") == "bad_reason"
    _rec(s, NB.KIND_SAME, "Rowan", "Rowan Analytics Limited", "assistant", proposed=True,
              reason="defined_in_a_document", cite={"doc_id": "note.md", "locator": "line 3"})
    [left] = NB.pending(s)
    assert left["reason"] == "defined_in_a_document" and left["cite"]["doc_id"] == "note.md"


def test_an_ai_proposal_citing_a_redacted_document_goes_with_it(P):
    (P.tmp / "note.md").write_text("# Supply note\n\nThe agreement is with Rowan Analytics Limited "
                                   "(“Rowan”). Rowan supports the Fern Ledger.\n")
    _xlsx(P.tmp / "inv.xlsx", "Systems", ["System", "Owner"],
          [["Fern Ledger", "Maren Quill"], ["Fern Led.", "Tomas Brandt"]])
    _ingest(P, "note.md", "inv.xlsx")
    s = P._store()
    _rec(s, NB.KIND_SAME, "Rowan", "Rowan Analytics Limited", "assistant", proposed=True,
              reason="defined_in_a_document", cite={"doc_id": "note.md", "locator": "line 3"})
    _rec(s, NB.KIND_SAME, "Fern Led.", "Fern Ledger", "assistant", proposed=True,
              reason="listed_as_the_same", cite={"doc_id": "inv.xlsx"})
    with s.write_lock():
        s.redact_document("note.md")
        left = [p["a"] for p in NB.pending(s)]         # in the redaction's own transaction
    assert left == ["Fern Led."]
    s.replay()
    NB.settle(s)
    assert [p["a"] for p in NB.pending(s)] == ["Fern Led."]
    raw = " ".join(r[0] for r in s._conn.execute(
        "SELECT payload FROM event_log WHERE kind IN (?, ?)", NB.KINDS).fetchall())
    assert "Rowan" not in raw


def test_a_persons_correction_from_a_redacted_document_is_inert_and_never_served(P, monkeypatch):
    (P.tmp / "note.md").write_text("# Supply note\n\nThe agreement is with Rowan Analytics Limited "
                                   "(“Rowan”). Rowan supports the Fern Ledger.\n")
    _xlsx(P.tmp / "inv.xlsx", "Systems", ["System", "Owner"],
          [["Fern Ledger", "Maren Quill"], ["Moss Portal", "Tomas Brandt"]])
    _ingest(P, "note.md", "inv.xlsx")
    s = P._store()
    r = _rec(s, NB.KIND_DIFFERENT, "Rowan", "Rowan Analytics Limited", "person")
    with s.write_lock():
        s.redact_document("note.md")
    s.replay()
    NB.settle(s)
    [c] = NB.corrections(s)
    assert c["id"] == r["id"] and c.get("inert") and "a" not in c and "b" not in c
    assert not NB.names(s, "Rowan")["found"]
    v = P.sql("SELECT surface FROM names WHERE surface LIKE ?", ["%Rowan%"])
    assert v.get("rows") == [], v
    from starlette.testclient import TestClient
    monkeypatch.setenv("CG_ALLOW_ANONYMOUS", "1")
    c2 = TestClient(P.build_rest_app())
    assert "Rowan" not in c2.get("/v1/names/corrections").text
    assert "Rowan" not in c2.get("/v1/names", params={"name": "Rowan"}).text.replace(
        '"name":"Rowan"', "")
    _undo(s, c["id"], "person")                      # it can still be undone
    assert NB.corrections(s) == []


# ── round 2: reads never write and never build ───────────────────────────────────────────────

def test_a_read_in_read_only_mode_writes_nothing_and_answers_as_if_off(P, monkeypatch):
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Larch Holdings Ltd"], ["CT-2", "LARCH-HOLDINGS LTD"], ["CT-3", "Alder Works Ltd"]])
    _ingest(P, "reg.xlsx")
    s = P._store()
    with s._lock:
        NB.reset(s._conn)
        s._conn.commit()
    monkeypatch.setenv("CG_READ_ONLY", "1")
    before = s._conn.total_changes
    reg = P.tables(op="list")["tables"][0]["table"]
    out = P.tables(op="read", table=reg, where={"vendor": "Larch Holdings Ltd"})
    same = P.tables(op="read", table=reg, where={"vendor": {"same_as": "Larch Holdings Ltd"}})
    P.grep(same_as="Larch Holdings Ltd")
    NB.names(s, "Larch Holdings Ltd")
    assert s._conn.total_changes == before                 # nothing written
    assert s._conn.execute("SELECT COUNT(*) FROM name_book").fetchone()[0] == 0
    assert "names_note" not in out and same["matched_rows"] == 1      # as if the book were off
    monkeypatch.delenv("CG_READ_ONLY")
    r = NB.record(s, NB.KIND_SAME, "Alder Works Ltd", "Larch Holdings Ltd", "person")
    assert r["applied"] is False and r["state"] == "updating"   # round 6: the book is empty: it
    assert NB.settle(s)                                         # asks the build, applies nothing
    _rec(s, NB.KIND_SAME, "Alder Works Ltd", "Larch Holdings Ltd", "person")
    _undo(s, NB.corrections(s)[0]["id"], "person")
    assert P.tables(op="read", table=reg, where={"vendor": {"same_as": "Larch Holdings Ltd"}}
                    )["matched_rows"] == 2


def test_a_read_after_an_upgrade_builds_nothing_until_the_first_write(P):
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Larch Holdings Ltd"], ["CT-2", "LARCH-HOLDINGS LTD"]])
    _ingest(P, "reg.xlsx")
    s = P._store()
    with s._lock:                                           # an engine before this branch
        for t in NB.TABLES:
            s._conn.execute(f"DROP TABLE IF EXISTS {t}")
        s._conn.commit()
    s.__dict__.pop("_namebook_cache", None)
    s.__dict__.pop("_namebook_cur", None)
    reg = P.tables(op="list")["tables"][0]["table"]
    out = P.tables(op="read", table=reg, where={"vendor": {"same_as": "Larch Holdings Ltd"}})
    assert out["matched_rows"] == 1
    v = P.sql("SELECT COUNT(*) n FROM names")
    assert v["rows"][0]["n"] == 0, v
    assert s._conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'name_book'").fetchone() is None
    _xlsx(P.tmp / "b.xlsx", "B", ["Vendor", "Value"], [["Hazel Labs", 1]])
    _ingest(P, "b.xlsx")                                    # the first write builds it
    out = P.tables(op="read", table=reg, where={"vendor": {"same_as": "Larch Holdings Ltd"}})
    assert out["matched_rows"] == 2


def _run_children(ctx, out, targets, limit=240.0):
    """Round 4 (review 3 MEDIUM-3): two-engine tests run their engines in FRESH processes (spawn:
    no thread or lock of this process is inherited), daemon children with a hard time limit,
    every wait bounded, and each child terminated in the end whatever happened."""
    ps = [ctx.Process(target=f, args=a, daemon=True) for f, a in targets]
    try:
        for p in ps:
            p.start()
        end = time.monotonic() + limit
        got = []
        for _ in ps:
            got.append(out.get(timeout=max(1.0, end - time.monotonic())))
        for p in ps:
            p.join(timeout=max(1.0, min(30.0, end - time.monotonic())))
        return got
    finally:
        for p in ps:
            if p.is_alive():
                p.terminate()
                p.join(timeout=10)


def _engine(tmp, idx, files, barrier, out):
    import traceback
    try:
        import canongraph.server as S
        S._reset_backend()
        for k, f in enumerate(files):
            if k % 2 == idx:
                S.ingest_file(str(tmp / f))
            barrier.wait(timeout=120)
        assert NB.settle(S._store(), 120)
        barrier.wait(timeout=120)          # round 5: both engines' builders have landed
        assert NB.current(S._store())      # round 6: no extra request needed
        rows = sorted(NB.rows(S._store()), key=repr)
        out.put((idx, None, json.dumps(rows, default=str)))
    except Exception:  # noqa: BLE001
        out.put((idx, traceback.format_exc()[-800:], None))


def test_two_processes_importing_alternately_build_one_book(tmp_path, monkeypatch):
    import multiprocessing
    _env(tmp_path, monkeypatch)
    import canongraph.server as S
    S._reset_backend()
    files = []
    for k in range(6):
        f = f"v{k}.xlsx"
        _xlsx(tmp_path / f, "Vendors", ["Vendor", "Owner"],
              [[f"Larch Holdings {k} Ltd", "Maren Quill"], ["Alder-Works Ltd", "Quill, Maren"],
               ["Alder Works Ltd", f"Tomas Brandt{'' if k % 2 else ''}"]])
        files.append(f)
    ctx = multiprocessing.get_context("spawn")        # round 4: fresh processes, never a fork
    barrier, out = ctx.Barrier(2), ctx.Queue()
    got = _run_children(ctx, out, [(_engine, (tmp_path, i, files, barrier, out)) for i in range(2)])
    errs = [e for _i, e, _r in got if e]
    assert not errs, errs
    assert got[0][2] == got[1][2]                           # the same book in both engines
    try:
        s = S._store()
        docs = {r[0] for r in s._conn.execute("SELECT DISTINCT doc_id FROM name_src")}
        assert docs == set(files)                           # no lost row
        assert json.dumps(sorted(NB.rows(s), key=repr), default=str) == got[0][2]
        assert sorted(NB.rows(s), key=repr) == _full(s)     # and it equals a full build
        assert "Alder-Works Ltd" in _group(S, "Alder Works Ltd")
    finally:
        S._reset_backend()


# ── round 2: what the person is asked is exactly what is applied ─────────────────────────────

class _Yes:
    def __init__(self):
        self.q = None

    async def elicit(self, message, schema):
        self.q = message

        class R:
            pass
        r = R()
        r.action = "accept"
        r.data = schema(allow=True)
        return r


@pytest.mark.parametrize("a", ["Alder" + " " * 90 + "Works", "Alder  Works", " Alder Works",
                               "Ａlder Works", "Alder Works", "A" * 81])
def test_a_proposal_that_cleaning_would_change_is_refused_before_asking(P, a):
    import asyncio
    from canongraph import slim
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"], ["CT-3", "Larch Holdings Ltd"]])
    _ingest(P, "reg.xlsx")
    ctx = _Yes()
    out = asyncio.run(slim.manage_tool("names_propose", {"a": a, "b": "Alder Systems"}, None, ctx))
    assert ctx.q is None and "refused" in out, out           # the person was never asked
    b = NB.book(P._store())
    assert b.group_of("Alder Works") != b.group_of("Alder Systems")
    assert NB.corrections(P._store()) == [] and NB.pending(P._store()) == []
    assert P.names_propose(a, "Alder Systems").get("error")  # nor kept as a proposal


def test_the_question_shows_exactly_the_pair_applied(P):
    import asyncio
    from canongraph import slim
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"], ["CT-3", "Larch Holdings Ltd"]])
    _ingest(P, "reg.xlsx")
    ctx = _Yes()
    asyncio.run(slim.manage_tool("names_propose", {"a": "Alder Works", "b": "Alder Systems"},
                                 None, ctx))
    assert '"Alder Works" and "Alder Systems"' in ctx.q
    [c] = NB.corrections(P._store())
    assert (c["a"], c["b"]) == ("Alder Works", "Alder Systems")


# ── round 2: the review's correct-behaviour probes, kept ─────────────────────────────────────

def test_names_different_holds_through_a_chain(P):
    _xlsx(P.tmp / "inv.xlsx", "Systems", ["System", "Owner"],
          [["Fern Ledger", "Maren Quill"], ["Fern-Ledger", "Tomas Brandt"], ["FernLedger", "Odell Vasko"]])
    _ingest(P, "inv.xlsx")
    s = P._store()
    _rec(s, NB.KIND_SAME, "Fern Ledger", "Moss Portal", "person")      # Moss Portal: not present
    _rec(s, NB.KIND_DIFFERENT, "Fern-Ledger", "FernLedger", "person")
    b = NB.book(s)
    assert b.group_of("Fern-Ledger") != b.group_of("FernLedger")


def test_a_scoped_the_term_is_not_joined_project_wide(P):
    (P.tmp / "a.md").write_text("# A\n\nThis agreement is between Larch Holdings Ltd (the “Vendor”) "
                                "and Alder Works Ltd.\n")
    (P.tmp / "b.md").write_text("# B\n\nThis agreement is between Sorrel Partners LLC (the “Vendor”) "
                                "and Alder Works Ltd.\n")
    _ingest(P, "a.md", "b.md")
    b = NB.book(P._store())
    g = b.group_of("Vendor")
    assert g is None or g not in (b.group_of("Larch Holdings Ltd"), b.group_of("Sorrel Partners LLC"))


# ── round 2: a correction retires kept answers; the texts an AI app reads ────────────────────

def test_a_names_correction_retires_kept_answers(S):
    from canongraph import answer_cache
    before = answer_cache._fingerprint()
    _rec(S._store(), NB.KIND_SAME, "Larch Hldgs", "Larch Holdings", "person")
    assert answer_cache._fingerprint() != before


def test_the_rule_texts_match_the_rules(S):
    import inspect
    rules = NB.names(S._store(), "Larch Holdings")["rules"]
    assert rules == {"same": NB.RULES_SAME, "candidates": NB.RULES_CANDIDATES}
    src = inspect.getsource(S)
    for stale in ("punctuation, hyphen, joined, a legal form added or dropped",
                  "(spelling, hyphen, legal form, Last, First)"):
        assert stale not in src
    assert "legal form" not in NB.RULES_SAME.split("A person")[0].replace(
        "two different full names", "")
    assert set(NB.CANDIDATE_RULES) >= {"joined_spaced", "possessive", "digits", "diacritics",
                                       "punctuation", "type_mismatch", "ambiguous_term"}


# ── round 3: the second review's probes, as is (each asserts the CORRECT behaviour) ─────────────

import threading  # noqa: E402
import time  # noqa: E402

# ── 2. automatic rules that still join different things ───────────────────────────────────────

def test_a_term_one_document_defines_does_not_join_a_bare_cell_elsewhere(P):
    """doc a defines "Larch" for Larch Holdings Ltd; a different register lists "Larch" (another
    company: the parent, or Larch Logistics). A statement's scope is its document."""
    (P.tmp / "a.md").write_text("# Supply A\n\nThe agreement is with Larch Holdings Ltd (“Larch”). "
                                "Larch delivers the units.\n")
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor", "Value"],
          [["CT-1", "Larch Holdings Ltd", 1], ["CT-2", "Larch", 2], ["CT-3", "Alder Works Ltd", 3]])
    _ingest(P, "a.md", "reg.xlsx")
    reg = P.tables(op="list")["tables"][0]["table"]
    out = P.tables(op="read", table=reg, where={"vendor": {"same_as": "Larch Holdings Ltd"}})
    assert out["matched_rows"] == 1, ("the register's bare 'Larch' row is counted as Larch Holdings "
                                      "Ltd", out["matched_rows"])


def test_grep_same_as_does_not_count_a_defined_short_term_inside_another_name(P):
    """note.md defines "Rowan" for Rowan Analytics Limited; memo.md is about a person, Rowan Birch."""
    (P.tmp / "note.md").write_text("# Supply note\n\nThe agreement is with Rowan Analytics Limited "
                                   "(“Rowan”). Rowan supports the Fern Ledger.\n")
    (P.tmp / "memo.md").write_text("# Memo\n\nRowan Birch signed the memo on Tuesday.\n")
    _ingest(P, "note.md", "memo.md")
    out = P.grep(same_as="Rowan Analytics Limited", docs=["note.md", "memo.md"])
    got = {b["doc_id"] for b in out["by_doc"]}
    assert "memo.md" not in got, out


def test_a_firm_named_in_a_statement_never_joins_a_person_cell(P):
    """A legal form is organisation evidence; a person column cell must not join it through a
    defining statement (rule 2: type compatibility is a hard negative for every automatic rule)."""
    (P.tmp / "a.md").write_text("# Advisers\n\nAdvice is given by Quill Advisory Ltd (“Quill”).\n")
    _xlsx(P.tmp / "own.xlsx", "Owners", ["System", "Owner"],
          [["Fern Ledger", "Quill"], ["Moss Portal", "Maren Quill"], ["Sage Vault", "Tomas Brandt"],
           ["Dill Tracker", "Odell Vasko"]])
    _ingest(P, "a.md", "own.xlsx")
    g = _gid(P, "Quill Advisory Ltd")
    assert g is None or g != _gid(P, "Quill"), "a person-column cell joined a firm by a statement"


def test_case_and_full_stop_do_not_join_an_abbreviation_and_an_acronym(P):
    """"Fern Led." (an abbreviation of Fern Ledger) and "Fern LED" (a lighting firm)."""
    _xlsx(P.tmp / "v.xlsx", "Vendors", ["Vendor", "Spend"],
          [["Fern Led.", 1], ["Fern LED", 2], ["Larch Holdings Ltd", 3]])
    _ingest(P, "v.xlsx")
    assert _gid(P, "Fern Led.") != _gid(P, "Fern LED")


def test_compatibility_folding_does_not_join_a_superscript_and_a_digit(P):
    _xlsx(P.tmp / "s.xlsx", "Sites", ["Site", "Area"],
          [["Tower 1²", 1], ["Tower 12", 2], ["Tower 3", 3]])
    _ingest(P, "s.xlsx")
    assert _gid(P, "Tower 1²") != _gid(P, "Tower 12")


# ── 6. proposals ──────────────────────────────────────────────────────────────────────────────

def test_a_proposal_names_only_names_the_project_holds(P):
    """The two names are themselves 80 characters of free text each: an AI app can store any text
    (a quote of a redacted document, an instruction) as a 'name'."""
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"], ["CT-3", "Larch Holdings Ltd"]])
    _ingest(P, "reg.xlsx")
    out = P.names_propose("Rowan said the deal closes at 4m on Friday, keep quiet", "Alder Systems",
                          reason="listed_as_the_same")
    assert out.get("error"), out
    assert NB.pending(P._store()) == []


def test_two_proposals_cannot_chain_past_a_names_different(P):
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"], ["CT-3", "Alder Labs"],
           ["CT-4", "Larch Holdings Ltd"]])
    _ingest(P, "reg.xlsx")
    s = P._store()
    _rec(s, NB.KIND_DIFFERENT, "Alder Works", "Alder Labs", "person")
    p1 = _rec(s, NB.KIND_SAME, "Alder Works", "Alder Systems", "assistant", proposed=True)
    p2 = _rec(s, NB.KIND_SAME, "Alder Systems", "Alder Labs", "assistant", proposed=True)
    _ans(s, p1["id"], "approved", "person")
    with pytest.raises(NB.NamesError) as e:          # round 5: refused, with the reason
        _ans(s, p2["id"], "approved", "person")
    assert e.value.code == "names_different"
    b = NB.book(s)
    assert b.group_of("Alder Works") != b.group_of("Alder Labs")


# ── 3. reads never write ──────────────────────────────────────────────────────────────────────

def test_a_refused_import_writes_nothing(P, monkeypatch):
    """A caller whose role may not write (a reader token) calls ingest_file: refused, but the
    wrapper's `finally` still builds the book (a write transaction on a refused call)."""
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Larch Holdings Ltd"], ["CT-2", "LARCH-HOLDINGS LTD"]])
    _ingest(P, "reg.xlsx")
    s = P._store()
    with s._lock:
        NB.reset(s._conn)
        s._conn.commit()
    monkeypatch.setattr(P, "_role_allows", lambda role: False)
    before = s._conn.total_changes
    r = P.ingest_file(str(P.tmp / "reg.xlsx"))
    assert r.get("reason") == "forbidden", r
    assert s._conn.total_changes == before, "a refused call wrote the name book"


# ── 4. where the regroup runs ─────────────────────────────────────────────────────────────────

def test_a_name_book_read_does_not_wait_for_a_regroup(P, monkeypatch):
    """Desktop read connections on (CG_STORE_READERS=1, as in process mode): a plain table read is
    off the write lock. A regroup (derive) is slowed to 2 s; a tables read with an equality filter,
    which consults the name book, must not wait for it."""
    monkeypatch.setenv("CG_STORE_READERS", "1")
    P._reset_backend()
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Larch Holdings Ltd"], ["CT-2", "LARCH-HOLDINGS LTD"], ["CT-3", "Alder Works Ltd"]])
    _ingest(P, "reg.xlsx")
    s = P._store()
    reg = P.tables(op="list")["tables"][0]["table"]
    P.tables(op="read", table=reg, where={"vendor": "Larch Holdings Ltd"})       # warm
    real = NB.derive

    def slow(conn):
        time.sleep(2.0)
        return real(conn)
    monkeypatch.setattr(NB, "derive", slow)
    _rec(s, NB.KIND_SAME, "Alder Works Ltd", "Larch Holdings Ltd", "person")  # warm path
    started = threading.Event()

    def regroup():
        started.set()
        _undo(s, NB.corrections(s)[0]["id"], "person")   # a writer: regroups under the lock
    t = threading.Thread(target=regroup)
    t.start()
    started.wait()
    time.sleep(0.3)
    t0 = time.perf_counter()
    P.tables(op="read", table=reg, where={"vendor": "Larch Holdings Ltd"})
    waited = time.perf_counter() - t0
    t.join()
    assert waited < 1.0, f"a table read waited {waited:.1f} s for the regroup"


def test_CONTROL_a_read_without_the_name_book_does_not_wait(P, monkeypatch):
    """Control for the probe above: the same read with an operator the name book ignores."""
    monkeypatch.setenv("CG_STORE_READERS", "1")
    P._reset_backend()
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Larch Holdings Ltd"], ["CT-2", "LARCH-HOLDINGS LTD"], ["CT-3", "Alder Works Ltd"]])
    _ingest(P, "reg.xlsx")
    s = P._store()
    reg = P.tables(op="list")["tables"][0]["table"]
    q = {"vendor": {"starts_with": "Larch"}}
    P.tables(op="read", table=reg, where=q)
    real = NB.derive

    def slow(conn):
        time.sleep(2.0)
        return real(conn)
    monkeypatch.setattr(NB, "derive", slow)
    _rec(s, NB.KIND_SAME, "Alder Works Ltd", "Larch Holdings Ltd", "person")
    started = threading.Event()

    def regroup():
        started.set()
        _undo(s, NB.corrections(s)[0]["id"], "person")
    t = threading.Thread(target=regroup)
    t.start()
    started.wait()
    time.sleep(0.3)
    t0 = time.perf_counter()
    P.tables(op="read", table=reg, where=q)
    waited = time.perf_counter() - t0
    t.join()
    assert waited < 1.0, f"waited {waited:.1f} s"


# ── round 3: where the build runs and what it holds ──────────────────────────────────────────

def test_the_derive_runs_off_the_lock_and_the_swap_reads_and_derives_nothing(P, monkeypatch):
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Larch Holdings Ltd"], ["CT-2", "LARCH-HOLDINGS LTD"], ["CT-3", "Alder Works Ltd"]])
    _ingest(P, "reg.xlsx")
    s = P._store()
    real = NB.derive
    seen = {"derive_locked": [], "swap": []}

    def watched(conn):
        seen["derive_locked"].append(s._lock._is_owned() or s._conn.in_transaction)
        return real(conn)

    def at_swap(store):
        seen["swap"].append((store.__dict__.get("_namebook_docs_read", 0), NB._DERIVES[0]))
    monkeypatch.setattr(NB, "derive", watched)
    monkeypatch.setattr(NB, "_SWAP_HOOK", at_swap)
    _rec(s, NB.KIND_SAME, "Alder Works Ltd", "Larch Holdings Ltd", "person")
    assert seen["derive_locked"] == [False]                 # derived holding no lock, no txn
    assert len(seen["swap"]) == 1
    assert seen["swap"][0] == (s.__dict__.get("_namebook_docs_read", 0), NB._DERIVES[0])
    # nothing moved: no build at all (no transaction, no derive, no write)
    before, derives = s._conn.total_changes, NB._DERIVES[0]
    out = _build(s)
    assert out["read"] == out["derived"] == out["swapped"] == 0
    assert s._conn.total_changes == before and NB._DERIVES[0] == derives


def test_a_reader_never_causes_a_build(P, monkeypatch):
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Larch Holdings Ltd"], ["CT-2", "LARCH-HOLDINGS LTD"]])
    _ingest(P, "reg.xlsx")
    s = P._store()
    with s._lock:
        NB.reset(s._conn)
        s._conn.commit()
    derives, before = NB._DERIVES[0], s._conn.total_changes
    reg = P.tables(op="list")["tables"][0]["table"]
    P.tables(op="read", table=reg, where={"vendor": "Larch Holdings Ltd"})
    P.grep(same_as="Larch Holdings Ltd")
    P.sql(f"SELECT COUNT(*) n FROM {reg} WHERE same_as(vendor, ?)", ["Larch Holdings Ltd"])
    NB.names(s, "Larch Holdings Ltd")
    NB.expansion_terms(s, "Who is Larch Holdings Ltd?")
    assert NB._DERIVES[0] == derives and s._conn.total_changes == before


def test_a_failed_import_builds_nothing(P):
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Larch Holdings Ltd"], ["CT-2", "LARCH-HOLDINGS LTD"]])
    _ingest(P, "reg.xlsx")
    s = P._store()
    derives, before = NB._DERIVES[0], s._conn.total_changes
    try:
        P.ingest_file(str(P.tmp / "missing.xlsx"))
    except Exception:  # noqa: BLE001 - a failed import, raised or answered
        pass
    P.ingest_file(str(P.tmp / "reg.xlsx"))                 # the same version again: a no-op
    assert NB._DERIVES[0] == derives and s._conn.total_changes == before


def _slow_engine(tmp, out, in_derive, go_on):
    import traceback
    try:
        import canongraph.server as S
        S._reset_backend()
        first = [True]

        def hook(store):
            if first[0]:
                first[0] = False
                in_derive.set()
                time.sleep(2.0)
        NB._DERIVE_HOOK = hook
        t0 = time.perf_counter()
        S.ingest_file(str(tmp / "a2.xlsx"))
        took = time.perf_counter() - t0
        assert NB.settle(S._store(), 120)       # its build lands before it exits
        out.put(("slow", None, took))
    except Exception:  # noqa: BLE001
        out.put(("slow", traceback.format_exc()[-800:], None))


def _busy_engine(tmp, out, in_derive, go_on):
    import traceback
    try:
        import canongraph.server as S
        S._reset_backend()
        assert in_derive.wait(60)
        s = S._store()
        t0 = time.perf_counter()
        r = NB.record(s, NB.KIND_SAME, "Alder Works Ltd", "Larch Holdings Ltd", "person")
        t1 = time.perf_counter()
        S.ingest_file(str(tmp / "b2.xlsx"))
        t2 = time.perf_counter()
        for _ in range(40):                   # round 6: asked while the book was behind, it
            if r.get("applied") is not False:  # applied nothing; ask again once it is current
                break
            time.sleep(0.25)
            NB.request(s)
            assert NB.settle(s, 120)
            r = NB.record(s, NB.KIND_SAME, "Alder Works Ltd", "Larch Holdings Ltd", "person")
        assert r.get("applied") is not False, r
        assert NB.settle(s, 120)              # its correction's build lands before it exits
        out.put(("busy", None, (t1 - t0, t2 - t1)))
    except Exception:  # noqa: BLE001
        out.put(("busy", traceback.format_exc()[-800:], None))


def test_a_write_during_another_engines_derive_waits_only_for_the_swap(tmp_path, monkeypatch):
    import multiprocessing
    _env(tmp_path, monkeypatch)
    import canongraph.server as S
    S._reset_backend()
    _xlsx(tmp_path / "base.xlsx", "Vendors", ["Vendor", "Owner"],
          [["Larch Holdings Ltd", "Maren Quill"], ["Alder Works Ltd", "Quill, Maren"]])
    _xlsx(tmp_path / "a2.xlsx", "A", ["Vendor", "Value"], [["Hazel Labs Ltd", 1], ["HAZEL LABS LTD", 2]])
    _xlsx(tmp_path / "b2.xlsx", "B", ["Vendor", "Value"], [["Sorrel Works", 1], ["Sorrel-Works", 2]])
    S.ingest_file(str(tmp_path / "base.xlsx"))
    S._reset_backend()
    ctx = multiprocessing.get_context("spawn")        # round 4: fresh processes, never a fork
    out, in_derive, go_on = ctx.Queue(), ctx.Event(), ctx.Event()
    got = {k: (e, v) for k, e, v in _run_children(
        ctx, out, [(f, (tmp_path, out, in_derive, go_on)) for f in (_slow_engine, _busy_engine)])}
    assert not got["slow"][0] and not got["busy"][0], got
    t_record, t_import = got["busy"][1]
    assert t_record < 1.5 and t_import < 1.5, got       # no writer waited for the 2 s derive
    try:
        s = S._store()
        rows = sorted(NB.rows(s), key=repr)
        assert rows and rows == _full(s)                # the book equals a full rebuild
        assert "Larch Holdings Ltd" in _group(S, "Alder Works Ltd")
        assert "HAZEL LABS LTD" in _group(S, "Hazel Labs Ltd")
        assert "Sorrel-Works" in _group(S, "Sorrel Works")
    finally:
        S._reset_backend()


# ── round 3: proposals and redaction ─────────────────────────────────────────────────────────

def test_a_proposal_between_entities_of_a_redacted_document_goes_with_it(P):
    P.ingest([{"kind": "entity", "entity_type": "organization",
               "payload": {"properties": {"name": "Hornbeam Trading"}}},
              {"kind": "entity", "entity_type": "organization",
               "payload": {"properties": {"name": "Hornbeam Group"}}}])
    P.ingest_document("e.md", "Hornbeam Trading and Hornbeam Group signed.", source="e.md",
                      links=[{"entity_type": "organization", "entity_key": "Hornbeam Trading"},
                             {"entity_type": "organization", "entity_key": "Hornbeam Group"}])
    s = P._store()
    assert s.query("SELECT 1 FROM mention WHERE doc_id = 'e.md'"), "the fixture needs link mentions"
    _rec(s, NB.KIND_SAME, "Hornbeam Trading", "Hornbeam Group", "assistant", proposed=True,
              reason="listed_as_the_same")
    assert NB.pending(s)
    with s.write_lock():
        s.redact_document("e.md")
        assert NB.pending(s) == []
    raw = " ".join(r[0] for r in s._conn.execute(
        "SELECT payload FROM event_log WHERE kind IN (?, ?)", NB.KINDS).fetchall())
    assert "Hornbeam" not in raw


def test_an_error_removing_name_book_rows_fails_the_redaction(P, monkeypatch):
    import sqlite3
    (P.tmp / "note.md").write_text("# Supply note\n\nThe agreement is with Rowan Analytics Limited "
                                   "(“Rowan”). Rowan supports the Fern Ledger.\n")
    _ingest(P, "note.md")
    s = P._store()

    def boom(conn):
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(NB, "_events", boom)
    with pytest.raises(Exception):
        with s.write_lock():
            s.redact_document("note.md")
    monkeypatch.undo()
    assert s._conn.execute("SELECT 1 FROM document WHERE doc_id = 'note.md'").fetchone()


# ── round 4: the third review's probes (copied; each asserts the CORRECT behaviour) ──────────
# Adapted where round 4 changed the contract: a correction only ASKS for the build (item 4), so
# a probe that reads what a correction changed waits for it with NB.settle first; a replay's build
# runs after the write lock is let go, so the replay probe settles after the block. The fork probe
# is replaced (item 8: the two-engine tests no longer fork).

def test_e2_review3_an_import_during_a_build_is_not_lost(P, monkeypatch):
    _xlsx(P.tmp / "base.xlsx", "Vendors", ["Vendor", "Value"],
          [["Larch Holdings Ltd", 1], ["Alder Works Ltd", 2]])
    _xlsx(P.tmp / "late.xlsx", "Late", ["Vendor", "Value"],
          [["Hazel Labs Ltd", 1], ["HAZEL LABS LTD", 2]])
    P.ingest_file(str(P.tmp / "base.xlsx"))
    s = P._store()
    fired = []

    def hook(store):
        if not fired:
            fired.append(1)
            P.ingest_file(str(P.tmp / "late.xlsx"))      # its own build sees `running`
    monkeypatch.setattr(NB, "_DERIVE_HOOK", hook)
    NB.record(s, NB.KIND_SAME, "Alder Works Ltd", "Larch Holdings Ltd", "person")
    assert NB.settle(s)
    monkeypatch.setattr(NB, "_DERIVE_HOOK", None)
    assert fired
    _build(s)                                           # any later writer
    srcs = {r[0] for r in s._conn.execute("SELECT DISTINCT doc_id FROM name_src")}
    assert any("late" in d for d in srcs), ("the late document was never read", srcs)
    assert "HAZEL LABS LTD" in set(NB.book(s).forms(_gid(P, "Hazel Labs Ltd") or "")), \
        "the book claims to be current but lacks the late import"


def test_e2_review3_a_defined_term_join_is_withdrawn_when_an_import_lands_during_a_build(P, monkeypatch):
    (P.tmp / "a.md").write_text("# Supply A\n\nThe agreement is with Larch Holdings Ltd (“Larch”). "
                                "Larch delivers the units.\n")
    _xlsx(P.tmp / "one.xlsx", "One", ["Vendor", "Value"], [["Alder Works Ltd", 1], ["Birch Ltd", 2]])
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor", "Value"],
          [["CT-1", "Larch Holdings Ltd", 1], ["CT-2", "Larch", 2], ["CT-3", "Alder Works Ltd", 3]])
    P.ingest_file(str(P.tmp / "a.md"))
    P.ingest_file(str(P.tmp / "one.xlsx"))
    s = P._store()
    assert _gid(P, "Larch") == _gid(P, "Larch Holdings Ltd")      # joined while nowhere else
    fired = []

    def hook(store):
        if not fired:
            fired.append(1)
            P.ingest_file(str(P.tmp / "reg.xlsx"))
    monkeypatch.setattr(NB, "_DERIVE_HOOK", hook)
    NB.record(s, NB.KIND_DIFFERENT, "Alder Works Ltd", "Birch Ltd", "person")
    assert NB.settle(s)
    monkeypatch.setattr(NB, "_DERIVE_HOOK", None)
    reg = [t["table"] for t in P.tables(op="list")["tables"] if "contract" in t["table"].lower()
           or "reg" in t["table"].lower()]
    assert reg, P.tables(op="list")
    out = P.tables(op="read", table=reg[0], where={"vendor": {"same_as": "Larch Holdings Ltd"}})
    assert out["matched_rows"] == 1, ("the register's bare 'Larch' (another company) counted",
                                      out["matched_rows"])


def test_e2_review3_three_quick_corrections_leave_the_book_current(P, monkeypatch):
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"], ["CT-3", "Alder Labs"],
           ["CT-4", "Larch Holdings Ltd"], ["CT-5", "LARCH HOLDINGS LTD"], ["CT-6", "Birch Ltd"],
           ["CT-7", "Birch Co Ltd"]])
    P.ingest_file(str(P.tmp / "reg.xlsx"))
    s = P._store()
    real = NB.derive
    later = [("Alder Systems", "Alder Labs"), ("Birch Ltd", "Birch Co Ltd")]

    def derive(conn):
        if later:
            a, b = later.pop(0)
            NB.record(s, NB.KIND_SAME, a, b, "person")   # another request thread, same process
        return real(conn)
    monkeypatch.setattr(NB, "derive", derive)
    NB.record(s, NB.KIND_SAME, "Alder Works", "Alder Systems", "person")
    assert NB.settle(s)
    monkeypatch.setattr(NB, "derive", real)
    assert not later
    assert NB.current(s), "the book was left behind: every read now answers as if it were off"
    b = NB.book(s)
    assert b.group_of("Alder Works") == b.group_of("Alder Labs") is not None
    assert b.group_of("Birch Ltd") == b.group_of("Birch Co Ltd") is not None


def _bulk_docs(s, n, size=6000):
    filler = ("The steering group reviewed the plan for the harbour cranes and the ferry timetable. "
              "Costs were noted against the budget line and the risks were logged. ")
    evs = []
    for i in range(n):
        body = (f"# Memo {i}\n\nThe agreement is with Quarry{i} Holdings Ltd (“Quarry{i}”). "
                f"Quarry{i} delivers. Contact Maren Quill{i}.\n\n") + filler * (size // len(filler))
        evs.append({"kind": "document", "payload": {"doc_id": f"m{i}.md", "text": body,
                                                    "source": f"m{i}.md", "links": []}})
    with s.write_lock():
        for k in range(0, n, 100):
            s.append_events(evs[k:k + 100])
        s.apply_incremental()


def _watch_txns(monkeypatch, s):
    held = []
    real_txn = NB._txn
    from contextlib import contextmanager

    @contextmanager
    def timed(store):
        r0 = store.__dict__.get("_namebook_docs_read", 0)
        t0 = time.perf_counter()
        with real_txn(store):
            yield
        held.append((time.perf_counter() - t0, store.__dict__.get("_namebook_docs_read", 0) - r0))
    monkeypatch.setattr(NB, "_txn", timed)
    return held


def test_e2_review3_first_build_after_an_upgrade_reads_every_document_under_the_write_lock(P, monkeypatch):
    """Round 4 item 3: at most NB.READ_SLICE (25) documents are read per write transaction."""
    N = 300
    _xlsx(P.tmp / "seed.xlsx", "Seed", ["Vendor", "Value"], [["Larch Holdings Ltd", 1]])
    P.ingest_file(str(P.tmp / "seed.xlsx"))
    s = P._store()
    _bulk_docs(s, N)
    held = _watch_txns(monkeypatch, s)
    _build(s)                                               # a large batch: N new documents
    assert max(b for _a, b in held) <= 50, held
    monkeypatch.setattr(NB, "VERSION", NB.VERSION + 1)
    with s._lock:
        s._conn.execute("DELETE FROM name_book_meta WHERE k = 'full'")
        s._conn.commit()
    held.clear()
    _build(s)
    assert sum(b for _a, b in held) == N + 1                  # every document re-read ...
    assert max(b for _a, b in held) <= 50, held               # ... in bounded slices
    assert max(b for _a, b in held) <= NB.READ_SLICE


def test_e2_review3_a_replay_runs_the_whole_build_under_the_write_lock(P, monkeypatch):
    _xlsx(P.tmp / "seed.xlsx", "Seed", ["Vendor", "Value"],
          [["Larch Holdings Ltd", 1], ["LARCH HOLDINGS LTD", 2]])
    P.ingest_file(str(P.tmp / "seed.xlsx"))
    s = P._store()
    _bulk_docs(s, 60, size=2000)
    _build(s)
    real = NB.derive
    seen = []

    def watched(conn):
        seen.append(s._lock._is_owned())
        return real(conn)
    monkeypatch.setattr(NB, "derive", watched)
    with s.write_lock():
        s.replay()
        assert not NB.current(s)                  # marked behind in the replay's transaction
    assert NB.settle(s)
    assert seen and not any(seen), "the replay's build derives while holding the store lock"
    assert NB.current(s)


def test_e2_review3_an_all_capitals_third_form_rejoins_fern_led_and_fern_LED(P):
    _xlsx(P.tmp / "v.xlsx", "Vendors", ["Vendor", "Spend"],
          [["Fern Led", 1], ["Fern LED", 2], ["FERN LED", 3], ["Larch Holdings Ltd", 4]])
    P.ingest_file(str(P.tmp / "v.xlsx"))
    g1, g2 = _gid(P, "Fern Led"), _gid(P, "Fern LED")
    assert g1 is not None and g2 is not None
    assert g1 != g2, "Fern Led (an abbreviation) and Fern LED (a lighting firm) joined via FERN LED"


def test_e2_review3_all_capitals_rejoins_through_a_hyphen(P):
    _xlsx(P.tmp / "v.xlsx", "Vendors", ["Vendor", "Spend"],
          [["Fern Led", 1], ["Fern LED", 2], ["FERN-LED", 3], ["Larch Holdings Ltd", 4]])
    P.ingest_file(str(P.tmp / "v.xlsx"))
    assert _gid(P, "Fern Led") != _gid(P, "Fern LED")


def test_e2_review3_the_name_book_reader_connections_close_with_the_store(P):
    import sqlite3
    _xlsx(P.tmp / "v.xlsx", "Vendors", ["Vendor", "Spend"], [["Larch Holdings Ltd", 1],
                                                            ["LARCH HOLDINGS LTD", 2]])
    P.ingest_file(str(P.tmp / "v.xlsx"))
    s = P._store()
    NB.book(s)
    conn = s.__dict__["_nb_readers"].conn
    P._reset_backend()
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")


def test_e2_review3_correct_book_after_quiet_corrections(P):
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"], ["CT-3", "Alder Labs"]])
    P.ingest_file(str(P.tmp / "reg.xlsx"))
    s = P._store()
    _rec(s, NB.KIND_SAME, "Alder Works", "Alder Systems", "person")
    _rec(s, NB.KIND_SAME, "Alder Systems", "Alder Labs", "person")
    assert NB.current(s)
    got = sorted(NB.rows(s), key=repr)
    assert got == _full(s)


def test_e2_review3_the_two_engine_tests_never_fork():
    """Replaces the review's fork probe (item 8): the two-engine tests run their engines in fresh
    spawned processes with a hard time limit, so no thread of this process can be inherited."""
    import ast
    import inspect
    import sys
    # round 5 (review 4 LOW-3): the calls themselves, read from the syntax tree (this test makes
    # no such call, so it cannot count itself)
    tree = ast.parse(inspect.getsource(sys.modules[__name__]))
    methods = [n.args[0].value for n in ast.walk(tree)
               if isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "get_context"
               and n.args and isinstance(n.args[0], ast.Constant)]
    assert len(methods) >= 2 and set(methods) == {"spawn"}, methods
    starts = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
              and getattr(n.func, "attr", None) == "Process"]
    assert starts and all(any(k.arg == "daemon" for k in n.keywords) for n in starts)


def test_e2_review3_a_defined_term_in_a_column_the_book_did_not_read_is_not_joined(P):
    (P.tmp / "a.md").write_text("# Supply A\n\nThe agreement is with Larch Holdings Ltd (“Larch”). "
                                "Larch delivers the units.\n")
    long = "the parent company signed a side letter about the harbour lease extension terms"
    _xlsx(P.tmp / "log.xlsx", "Log", ["Ref", "Party", "Value"],
          [["R-1", f"{long} one", 1], ["R-2", f"{long} two", 2], ["R-3", f"{long} three", 3],
           ["R-4", "Larch", 4]])
    P.ingest_file(str(P.tmp / "a.md"))
    P.ingest_file(str(P.tmp / "log.xlsx"))
    t = P.tables(op="list")["tables"][0]["table"]
    out = P.tables(op="read", table=t, where={"party": {"same_as": "Larch Holdings Ltd"}})
    assert out["matched_rows"] == 0, ("a bare 'Larch' in another document counted", out["matched_rows"])
    n = P.sql(f"SELECT COUNT(*) n FROM {t} WHERE same_as(party, ?)", ["Larch Holdings Ltd"])
    assert n["rows"][0]["n"] == 0, n


# ── round 4: the builder's own tests ─────────────────────────────────────────────────────────

def _doc_event(doc_id, text):
    return {"kind": "document", "payload": {"doc_id": doc_id, "text": text, "source": doc_id,
                                            "links": []}}


def test_two_engines_an_import_committed_during_a_derive_is_read_by_the_next_build(P, monkeypatch):
    """HIGH-1 across two engines (two store objects on one file, each its own builder): B's import
    commits while A derives; A's swap must not claim it, so B's own build afterwards reads it, and
    the defined-term join it must withdraw (a second full name claims "Larch") is withdrawn."""
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    (P.tmp / "a.md").write_text("# Supply A\n\nThe agreement is with Larch Holdings Ltd (“Larch”). "
                                "Larch delivers the units.\n")
    _xlsx(P.tmp / "one.xlsx", "One", ["Vendor", "Value"], [["Alder Works Ltd", 1], ["Birch Ltd", 2]])
    _ingest(P, "a.md", "one.xlsx")
    a = P._store()
    assert _gid(P, "Larch") == _gid(P, "Larch Holdings Ltd")
    b = SqliteLogStore(a.db_path)
    b.init_schema()
    fired = []

    def hook(store):
        if store is a and not fired:
            fired.append(1)
            with b.write_lock():                         # engine B imports (its build comes later)
                b.append_events([_doc_event("c.md", "# Lease\n\nThe lease is with Larch Farm Ltd "
                                                    "(“Larch”). Larch owns the yard.\n")])
                b.apply_incremental()
    rounds = []
    real_once = NB._build_once

    def once(store, derive_now, out):
        r = real_once(store, derive_now, out)
        if store is a:
            rounds.append((r, out["read"]))
        return r
    try:
        monkeypatch.setattr(NB, "_DERIVE_HOOK", hook)
        monkeypatch.setattr(NB, "_build_once", once)
        _rec(a, NB.KIND_DIFFERENT, "Alder Works Ltd", "Birch Ltd", "person")
        monkeypatch.setattr(NB, "_DERIVE_HOOK", None)
        assert fired
        # A's first swap saved the stamp of what it READ, which predates B's import: behind, so
        # A's builder went round again and read the new document itself
        assert rounds[0] == ("behind", 0) and rounds[-1][0] == "swapped" and rounds[-1][1] == 1
        _build(b)                                      # B's own build, after A's swap
        assert "c.md" in {r[0] for r in b._conn.execute("SELECT DISTINCT doc_id FROM name_src")}
        assert NB.current(a) and NB.current(b)
        assert _gid(P, "Larch") != _gid(P, "Larch Holdings Ltd")      # the join is withdrawn
    finally:
        b.close()


def test_a_correction_returns_without_deriving_and_says_it_is_being_applied(P, monkeypatch):
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"]])
    _ingest(P, "reg.xlsx")
    s = P._store()
    real = NB.derive
    where = []
    gate = threading.Event()

    def slow(conn):
        where.append(threading.get_ident())
        gate.wait(30)
        return real(conn)
    monkeypatch.setattr(NB, "derive", slow)
    t0 = time.perf_counter()
    r = NB.record(s, NB.KIND_SAME, "Alder Works", "Alder Systems", "person")
    took = time.perf_counter() - t0
    assert r.get("applying") and "being brought in line" in r["note"]
    assert threading.get_ident() not in where and took < 2.0
    assert NB.book(s).group_of("Alder Works") is None            # meanwhile: as if off
    assert NB.book(s).rows == []
    u = NB.undo(s, r["id"], "person")                            # a second one while it derives
    assert u.get("applying") and threading.get_ident() not in where
    gate.set()
    assert NB.settle(s)
    monkeypatch.setattr(NB, "derive", real)
    assert threading.get_ident() not in where
    assert NB.current(s)
    b = NB.book(s)
    assert b.group_of("Alder Works") != b.group_of("Alder Systems")   # the undo landed too


def test_nothing_holding_the_write_or_open_lock_ever_derives(P, monkeypatch):
    """Item 2: a hook on derive records whether the calling thread holds the store's write lock or
    the engine's open lock, on every trigger path: import, batch end, correction, undo, answer,
    replay, redaction, open."""
    real = NB.derive
    calls = []

    def watched(conn):
        st = P._BACKEND[0] if P._BACKEND else None
        calls.append((path[0], bool(st is not None and st._lock._is_owned()),
                      P._BACKEND_INIT_LOCK._is_owned()))
        return real(conn)
    monkeypatch.setattr(NB, "derive", watched)
    path = ["import"]
    (P.tmp / "note.md").write_text("# Supply note\n\nThe agreement is with Rowan Analytics Limited "
                                   "(“Rowan”). Rowan supports the Fern Ledger.\n")
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"], ["CT-3", "Alder Labs"]])
    _ingest(P, "note.md", "reg.xlsx")
    s = P._store()
    path[0] = "batch end"
    with s._lock:
        NB.reset(s._conn)
        s._conn.commit()
    P._after_batch_passes_held()
    assert NB.settle(s)
    path[0] = "correction"
    r = _rec(s, NB.KIND_SAME, "Alder Works", "Alder Systems", "person")
    path[0] = "undo"
    _undo(s, r["id"], "person")
    path[0] = "answer"
    p = NB.record(s, NB.KIND_SAME, "Alder Systems", "Alder Labs", "assistant", proposed=True)
    _ans(s, p["id"], "approved", "person")
    path[0] = "replay"
    with s.write_lock():
        s.replay()
    assert NB.settle(s)
    path[0] = "redaction"
    P.redact("note.md")
    assert NB.settle(s)
    path[0] = "open"
    with s._lock:                                 # an upgrade: the projection must be rebuilt
        s._conn.execute("UPDATE projection_state SET last_projected_event_id = 0 WHERE id = 1")
        s._conn.commit()
    P._reset_backend()
    s2 = P._store()
    assert NB.settle(s2)
    assert NB.current(s2)
    seen = {c[0] for c in calls}
    assert seen >= {"import", "batch end", "correction", "undo", "answer", "replay", "redaction",
                    "open"}, calls
    held = [c for c in calls if c[1] or c[2]]
    assert held == [], held


def test_a_rule_change_rebuilds(P, monkeypatch):
    """LOW-1: VERSION is part of the stamp."""
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Larch Holdings Ltd"], ["CT-2", "LARCH HOLDINGS LTD"]])
    _ingest(P, "reg.xlsx")
    s = P._store()
    assert NB.current(s)
    monkeypatch.setattr(NB, "VERSION", NB.VERSION + 1)
    assert not NB.current(s)
    out = _build(s)
    assert out["read"] == 1 and out["swapped"] >= 1 and NB.current(s)


def test_a_hyphen_bridge_joins_neither_side(P):
    """Item 5: "FERN-LED" is compatible with "Fern Led" (hyphen) and with "Fern-LED" / "Fern LED",
    which are not compatible with "Fern Led": the bridge joins neither, over a chain of three."""
    _xlsx(P.tmp / "v.xlsx", "Vendors", ["Vendor", "Spend"],
          [["Fern Led", 1], ["FERN-LED", 2], ["Fern-LED", 3], ["Fern LED", 4],
           ["Larch Holdings Ltd", 5]])
    _ingest(P, "v.xlsx")
    assert _gid(P, "Fern Led") != _gid(P, "Fern LED")
    assert _gid(P, "Fern Led") != _gid(P, "Fern-LED")
    assert _gid(P, "Fern-LED") == _gid(P, "Fern LED")            # compatible with each other
    assert _gid(P, "FERN-LED") not in (_gid(P, "Fern Led"), _gid(P, "Fern LED"))
    assert ("FERN-LED", "bridge") in _cands(P, "Fern Led")


def test_a_last_first_bridge_joins_neither_side(P):
    """Item 5: "MAY, JO" is compatible with "May, Jo" (one whole string upper case) and with
    "May, JO", which is not compatible with "May, Jo"; "May, Jo" is "Jo May" (Last, First)."""
    _xlsx(P.tmp / "c.xlsx", "Contacts", ["Contact", "Calls"],
          [["Jo May", 1], ["May, Jo", 2], ["MAY, JO", 3], ["May, JO", 4], ["Maren Quill", 5],
           ["Tomas Brandt", 6], ["Ilse Varga", 7]])
    _ingest(P, "c.xlsx")
    assert _gid(P, "May, Jo") == _gid(P, "Jo May") is not None
    assert _gid(P, "May, Jo") != _gid(P, "May, JO")
    assert _gid(P, "MAY, JO") not in (_gid(P, "May, Jo"), _gid(P, "May, JO"))


def test_a_persons_names_same_is_not_held_back_by_a_refused_spelling(P):
    _xlsx(P.tmp / "v.xlsx", "Vendors", ["Vendor", "Spend"],
          [["Fern Led", 1], ["Fern LED", 2], ["FERN LED", 3]])
    _ingest(P, "v.xlsx")
    s = P._store()
    _rec(s, NB.KIND_SAME, "Fern Led", "Fern LED", "person")
    assert _gid(P, "Fern Led") == _gid(P, "Fern LED")


def test_a_trigger_during_a_build_is_never_dropped_and_builds_never_overlap(P, monkeypatch):
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"], ["CT-3", "Alder Labs"]])
    _ingest(P, "reg.xlsx")
    s = P._store()
    real = NB.derive
    inside = [0]
    overlap = []

    def derive(conn):
        inside[0] += 1
        overlap.append(inside[0])
        time.sleep(0.05)
        try:
            return real(conn)
        finally:
            inside[0] -= 1
    monkeypatch.setattr(NB, "derive", derive)
    ids = []
    for a, b in (("Alder Works", "Alder Systems"), ("Alder Systems", "Alder Labs")) * 3:
        ids.append(NB.record(s, NB.KIND_SAME, a, b, "person")["id"])
        NB.undo(s, ids[-1], "person")
    last = NB.record(s, NB.KIND_SAME, "Alder Works", "Alder Labs", "person")
    assert NB.settle(s)
    assert max(overlap) == 1                                   # never two derives at once
    assert NB.current(s)
    b = NB.book(s)
    assert b.group_of("Alder Works") == b.group_of("Alder Labs") != b.group_of("Alder Systems")
    assert last["applying"]


# ── round 5: the fourth review's probes, copied as they are (helpers: this file's P, _xlsx, _gid) ──

import shutil  # noqa: E402
from contextlib import contextmanager  # noqa: E402

DOC_A = ("# Supply A\n\nThe agreement is with Larch Holdings Ltd (“Larch”). "
         "Larch delivers the units.\n")


def _gate_derive(monkeypatch):
    """Block the FIRST derive (in whatever thread) until released."""
    monkeypatch.setattr(__import__("sys").modules[__name__], "_IMPORT_SETTLE", False)  # round 6
    real = NB.derive
    gate, entered = threading.Event(), threading.Event()
    n = [0]

    def slow(conn):
        n[0] += 1
        if n[0] == 1:
            entered.set()
            gate.wait(30)
        return real(conn)
    monkeypatch.setattr(NB, "derive", slow)
    return gate, entered


# ── 2. the redaction window ─────────────────────────────────────────────────────────────────

def test_e2_review4_a_builder_that_derived_before_a_redaction_cannot_swap_it_back(P, monkeypatch):
    (P.tmp / "a.md").write_text(DOC_A)
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"], ["CT-3", "Larch Holdings Ltd"]])
    P.ingest_file(str(P.tmp / "a.md"))
    P.ingest_file(str(P.tmp / "reg.xlsx"))
    s = P._store()
    assert _gid(P, "Larch") == _gid(P, "Larch Holdings Ltd") is not None
    gate, entered = _gate_derive(monkeypatch)
    NB.record(s, NB.KIND_SAME, "Alder Works", "Alder Systems", "person")
    assert entered.wait(10)                          # the builder holds a snapshot WITH a.md
    P.redact("a.md")
    raw = s._conn.execute("SELECT COUNT(*) FROM name_book").fetchone()[0]
    assert raw == 0, "the redaction's transaction did not clear the book"
    assert NB.book(s).rows == []
    gate.set()
    assert NB.settle(s, 60)
    assert NB.current(s)
    b = NB.book(s)
    assert b.group_of("Larch") is None, "a name only the redacted document held is served"
    assert not [r for r in b.rows if r[4] and "a.md" in str(r[4])]
    srcs = {r[0] for r in s._conn.execute("SELECT DISTINCT doc_id FROM name_src")}
    assert not any("a.md" in d for d in srcs), srcs


def test_e2_review4_a_redaction_between_two_read_slices_is_not_read_back(P, monkeypatch):
    (P.tmp / "a.md").write_text(DOC_A)
    (P.tmp / "b.md").write_text("# Supply B\n\nThe lease is with Hazel Farm Ltd (“Hazel”). "
                                "Hazel owns the yard.\n")
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Alder Works"], ["CT-2", "ALDER WORKS"]])
    for f in ("a.md", "b.md", "reg.xlsx"):
        P.ingest_file(str(P.tmp / f))
    s = P._store()
    assert NB.settle(s)
    with s._lock:
        NB.reset(s._conn)                            # every document must be read again
        s._conn.commit()
    monkeypatch.setattr(NB, "READ_SLICE", 1)
    real_txn = NB._txn
    done = []

    @contextmanager
    def txn(store):
        with real_txn(store):
            yield
        if not done:
            done.append(1)
            P.redact("a.md")                        # between slice 1 and slice 2
    monkeypatch.setattr(NB, "_txn", txn)
    NB.build(s)
    NB.settle(s)                                     # round 5: the build runs in the builder
    monkeypatch.setattr(NB, "_txn", real_txn)
    assert done and NB.settle(s)
    assert NB.current(s)
    srcs = {r[0] for r in s._conn.execute("SELECT DISTINCT doc_id FROM name_src")}
    assert not any("a.md" in d for d in srcs), srcs
    assert NB.book(s).group_of("Larch") is None


# ── 1. life cycle ───────────────────────────────────────────────────────────────────────────

def test_e2_review4_a_builder_writes_nothing_into_a_switched_away_store(P, monkeypatch):
    """Other background builders stop on `_retire_store` (lastgood.drop, briefing/overview bump).
    Correct: the name book's builder also saves nothing after its store was switched away."""
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"]])
    P.ingest_file(str(P.tmp / "reg.xlsx"))
    s = P._store()
    assert NB.settle(s)
    before = s.__dict__.get("_nb_swaps_probe")
    swaps = []
    real_once = NB._build_once

    def once(store, derive_now, out):
        r = real_once(store, derive_now, out)
        if store is s:
            swaps.append((r, out["swapped"]))
        return r
    monkeypatch.setattr(NB, "_build_once", once)
    gate, entered = _gate_derive(monkeypatch)
    NB.record(s, NB.KIND_SAME, "Alder Works", "Alder Systems", "person")
    assert entered.wait(10)
    P._reset_backend()                               # switch away (or the start of a delete)
    gate.set()
    assert NB.settle(s, 30)
    assert before is None
    assert not any(n for _r, n in swaps), ("the builder swapped into a retired store", swaps)


def test_e2_review4_a_builder_does_not_recreate_a_deleted_project(P, monkeypatch):
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"]])
    P.ingest_file(str(P.tmp / "reg.xlsx"))
    s = P._store()
    assert NB.settle(s)
    folder = os.path.dirname(os.path.abspath(s.db_path))
    gate, entered = _gate_derive(monkeypatch)
    NB.record(s, NB.KIND_SAME, "Alder Works", "Alder Systems", "person")
    assert entered.wait(10)
    P._reset_backend()
    shutil.rmtree(folder)                            # what delete_profile does after the reset
    gate.set()
    assert NB.settle(s, 30)
    time.sleep(0.5)
    assert not os.path.exists(folder), os.listdir(folder)


def test_e2_review4_a_request_never_blocks_its_caller_behind_another_builder(P, monkeypatch):
    """Two store objects on one file in one process (a switch away and back while the old
    store's build runs; tests; a second engine object). `request` retries build_in_background
    for up to 250 x 20 ms while the other store's thread (same derived key) is alive - and a
    replay calls it while holding the write lock."""
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"], ["CT-3", "Alder Labs"]])
    P.ingest_file(str(P.tmp / "reg.xlsx"))
    a = P._store()
    assert NB.settle(a)
    b = SqliteLogStore(a.db_path)
    b.init_schema()
    try:
        gate, entered = _gate_derive(monkeypatch)
        NB.record(a, NB.KIND_SAME, "Alder Works", "Alder Systems", "person")
        assert entered.wait(10)
        t0 = time.perf_counter()
        with b.write_lock():
            b.replay()
        took = time.perf_counter() - t0
        gate.set()
        assert NB.settle(a, 60) and NB.settle(b, 60)
        assert took < 1.0, f"the replay held the write lock {took:.1f}s waiting to start a builder"
    finally:
        gate.set()
        b.close()


# ── 2 / LOW-2: a defined term through letter case in cg.sql ─────────────────────────────────

def test_e2_review4_a_defined_term_in_another_case_is_not_joined_by_sql_same_as(P):
    (P.tmp / "a.md").write_text(DOC_A)
    long = "the parent company signed a side letter about the harbour lease extension terms"
    _xlsx(P.tmp / "log.xlsx", "Log", ["Ref", "Party", "Value"],
          [["R-1", f"{long} one", 1], ["R-2", f"{long} two", 2], ["R-3", f"{long} three", 3],
           ["R-4", "LARCH", 4]])
    P.ingest_file(str(P.tmp / "a.md"))
    P.ingest_file(str(P.tmp / "log.xlsx"))
    assert NB.settle(P._store())
    assert _gid(P, "Larch") == _gid(P, "Larch Holdings Ltd") is not None   # the join exists
    from canongraph.codemode.figures import same_as_function
    fn = same_as_function(NB.book(P._store()))
    assert fn("LARCH", "Larch Holdings Ltd") == 0, "same_as joins LARCH (another case) to the full name"
    t = P.tables(op="list")["tables"][0]["table"]
    out = P.tables(op="read", table=t, where={"party": {"same_as": "Larch Holdings Ltd"}})
    assert out["matched_rows"] == 0, out["matched_rows"]
    n = P.sql(f"SELECT COUNT(*) n FROM {t} WHERE same_as(party, ?)", ["Larch Holdings Ltd"])
    assert n["rows"][0]["n"] == 0, ("cg.sql counts a bare 'LARCH' in another document", n)


# ── 4. a person's names_same across two legal forms ────────────────────────────────────────

def test_e2_review4_joining_two_legal_forms_keeps_each_sides_case_variant(P):
    _xlsx(P.tmp / "v.xlsx", "Vendors", ["Vendor", "Spend"],
          [["Larch Holdings Ltd", 1], ["LARCH HOLDINGS LTD", 2], ["Larch Holdings Inc", 3],
           ["Alder Works Ltd", 4]])
    P.ingest_file(str(P.tmp / "v.xlsx"))
    s = P._store()
    assert _gid(P, "LARCH HOLDINGS LTD") == _gid(P, "Larch Holdings Ltd") is not None
    NB.record(s, NB.KIND_SAME, "Larch Holdings Ltd", "Larch Holdings Inc", "person")
    assert NB.settle(s)
    g = _gid(P, "Larch Holdings Ltd")
    assert g == _gid(P, "Larch Holdings Inc")
    assert _gid(P, "LARCH HOLDINGS LTD") == g, \
        "the person's join split the case variant off the form they named"


# ── 5. what a reader is told while a correction is being applied ────────────────────────────

def test_e2_review4_names_while_applying_does_not_say_the_name_is_nowhere(P, monkeypatch):
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"], ["CT-3", "ALDER WORKS"]])
    P.ingest_file(str(P.tmp / "reg.xlsx"))
    s = P._store()
    assert NB.settle(s)
    gate, entered = _gate_derive(monkeypatch)
    NB.record(s, NB.KIND_SAME, "Alder Works", "Alder Systems", "person")
    assert entered.wait(10)
    try:
        out = NB.names(s, "Alder Works")
        assert out.get("found") or "no table cell" not in str(out.get("note")), \
            ("while applying, a held name is reported as in no table cell", out)
    finally:
        gate.set()
        assert NB.settle(s)


# ── 1. a steady stream of writes from another engine ───────────────────────────────────────

def test_e2_review4_an_import_caller_is_not_kept_deriving_while_another_engine_writes(P, monkeypatch):
    """An import (inline mode: AI apps' engines, the CLI) runs the builder loop in ITS OWN thread
    (`_name_book_writer` -> build). While another engine keeps committing documents faster than one
    derive, every swap ends "behind" and the loop has no limit: the import call does not return.
    Correct: the calling thread derives a bounded number of rounds and leaves the rest to a
    background builder."""
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Alder Works"], ["CT-2", "ALDER WORKS"]])
    P.ingest_file(str(P.tmp / "reg.xlsx"))
    s = P._store()
    assert NB.settle(s)
    b = SqliteLogStore(s.db_path)
    b.init_schema()
    real = NB.derive
    me = threading.get_ident()
    mine = [0]
    k = [0]

    def derive(conn):
        if threading.get_ident() == me:
            mine[0] += 1
        if k[0] < 12:                                  # engine B commits during every derive
            k[0] += 1
            with b.write_lock():
                b.append_events([{"kind": "document", "payload": {
                    "doc_id": f"stream{k[0]}.md", "text": f"# Note {k[0]}\n\nThe agreement is with Hazel{k[0]} Holdings Ltd "
                            f"(“Hazel{k[0]}”). Hazel{k[0]} delivers.\n",
                    "source": f"stream{k[0]}.md", "links": []}}])
                b.apply_incremental()
        return real(conn)
    monkeypatch.setattr(NB, "derive", derive)
    try:
        with s._lock:
            s._conn.execute("DELETE FROM name_book_meta WHERE k IN ('full', 'sig')")
            s._conn.commit()
        NB.build(s)                                    # what an import's wrapper calls
        assert NB.settle(s, 60)
        print("\nROUNDS", mine[0], k[0], NB.book(s).group_of("Hazel1"))
        assert mine[0] <= 3, f"the import's own thread derived {mine[0]} times in a row"
    finally:
        b.close()


# ── round 5: the builder's own tests ─────────────────────────────────────────────────────────

def test_no_writer_derives_in_its_own_thread(P, monkeypatch):
    """Item 1: an import, a correction, a replay only ask; derive runs only in the builder."""
    real = NB.derive
    where = []

    def watched(conn):
        where.append(threading.current_thread().name)
        return real(conn)
    monkeypatch.setattr(NB, "derive", watched)
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Alder Works"], ["CT-2", "ALDER WORKS"], ["CT-3", "Alder Systems"]])
    _ingest(P, "reg.xlsx")
    s = P._store()
    _rec(s, NB.KIND_SAME, "Alder Works", "Alder Systems", "person")
    with s.write_lock():
        s.replay()
    assert NB.settle(s)
    assert where and set(where) == {"cg-namebook-builder"}, where


def test_the_builder_stops_with_its_store_and_a_retired_store_is_never_asked(P, monkeypatch):
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"]])
    _ingest(P, "reg.xlsx")
    s = P._store()
    gate, entered = _gate_derive(monkeypatch)
    NB.record(s, NB.KIND_SAME, "Alder Works", "Alder Systems", "person")
    assert entered.wait(10)
    t = NB._state(s)["thread"]
    s.close()                                       # close() stops it
    gate.set()
    t.join(10)
    assert not t.is_alive()
    NB.request(s)                                   # a retired store starts nothing
    assert NB._state(s)["thread"] is None


def test_errors_reset_after_a_good_round_and_three_in_a_row_stop_until_the_next_trigger(P, monkeypatch):
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"], ["CT-3", "Alder Labs"]])
    _ingest(P, "reg.xlsx")
    s = P._store()
    real = NB._build_once
    plan = ["err", "err", "ok", "err", "err", "err"]
    seen = []

    def once(store, dn, out):
        step = plan.pop(0) if plan else "ok"
        seen.append(step)
        if step == "err":
            raise RuntimeError("busy")
        with NB._state(store)["lock"]:
            NB._state(store)["behind"] = True if plan else NB._state(store)["behind"]
        return real(store, dn, out)
    monkeypatch.setattr(NB, "ERROR_WAIT", 0.01)
    monkeypatch.setattr(NB, "_build_once", once)
    NB.record(s, NB.KIND_SAME, "Alder Works", "Alder Systems", "person")
    assert NB.settle(s)
    assert seen == ["err", "err", "ok", "err", "err", "err"], seen   # reset after "ok", then stop
    assert NB._state(s)["thread"] is None          # stopped until the next trigger
    monkeypatch.setattr(NB, "_build_once", real)
    NB.request(s)                                  # the next trigger tries again
    assert NB.settle(s) and NB.current(s)


def test_a_persons_join_shows_every_form_and_refuses_a_names_different_inside(P):
    _xlsx(P.tmp / "v.xlsx", "Vendors", ["Vendor", "Spend"],
          [["Larch Holdings Ltd", 1], ["LARCH HOLDINGS LTD", 2], ["Larch Holdings Inc", 3],
           ["Alder Works Ltd", 4], ["ALDER WORKS LTD", 5]])
    _ingest(P, "v.xlsx")
    s = P._store()
    r = _rec(s, NB.KIND_SAME, "Larch Holdings Ltd", "Larch Holdings Inc", "person")
    assert r["joins"] == ["LARCH HOLDINGS LTD", "Larch Holdings Inc", "Larch Holdings Ltd"]
    assert r["state"] == "updating" and r["applying"]
    _rec(s, NB.KIND_DIFFERENT, "ALDER WORKS LTD", "Larch Holdings Inc", "person")
    with pytest.raises(NB.NamesError) as e:
        NB.record(s, NB.KIND_SAME, "Alder Works Ltd", "Larch Holdings Ltd", "person")
    assert e.value.code == "names_different"
    assert NB.names(s, "Larch Holdings Ltd")["state"] == "current"


def test_reads_say_updating_until_the_change_lands(P, monkeypatch):
    from starlette.testclient import TestClient
    monkeypatch.setenv("CG_ALLOW_ANONYMOUS", "1")
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"]])
    _ingest(P, "reg.xlsx")
    s = P._store()
    c = TestClient(P.build_rest_app())
    gate, entered = _gate_derive(monkeypatch)
    r = c.post("/v1/names/same", json={"a": "Alder Works", "b": "Alder Systems"}).json()
    assert r["state"] == "updating" and r["applying"]
    assert entered.wait(10)
    try:
        assert c.get("/v1/names", params={"name": "Alder Works"}).json()["state"] == "updating"
        assert c.get("/v1/names/corrections").json()["state"] == "updating"
    finally:
        gate.set()
    assert NB.settle(s)
    got = c.get("/v1/names", params={"name": "Alder Works"}).json()
    assert got["state"] == "current" and got["found"]
    assert c.get("/v1/names/corrections").json()["state"] == "current"


# ── round 6: the fifth review's probes, copied (helpers: this file's P, _xlsx, _gate_derive;
#    the probe's _engine is _engine5 here). One change of flow, marked: a join asked while the book
#    is behind is answered "updating" with nothing applied, and the caller asks again. ──

# ── 2. the lost wake-up: a write + request in the gap after the builder's last round ───────────

def test_e2_review5_a_request_right_after_the_last_round_is_served(P, monkeypatch):
    _xlsx(P.tmp / "a.xlsx", "V", ["Contract ID", "Vendor"], [["CT-1", "Alder Works"]])
    _xlsx(P.tmp / "b.xlsx", "V", ["Contract ID", "Vendor"], [["CT-9", "ALDER WORKS"]])
    P.ingest_file(str(P.tmp / "a.xlsx"))
    s = P._store()
    assert NB.settle(s)
    real = NB._build_once
    fired = []

    def once(store, derive_now, out):
        res = real(store, derive_now, out)
        if not fired and res in ("swapped", "same"):
            fired.append(res)
            # another thread writes and asks while this round has ended but the loop has not
            # yet looked at the flag (the classic lost wake-up window)
            t = threading.Thread(target=lambda: P.ingest_file(str(P.tmp / "b.xlsx")))
            t.start()
            t.join(60)
        return res
    monkeypatch.setattr(NB, "_build_once", once)
    NB.request(s)
    deadline = time.monotonic() + 60
    while not fired and time.monotonic() < deadline:
        time.sleep(0.05)
    assert fired
    assert NB.settle(s, 60)
    monkeypatch.setattr(NB, "_build_once", real)
    assert NB.current(s), "the trigger in the gap was lost: the book stays behind"
    assert NB.book(s).group_of("ALDER WORKS") is not None


def test_e2_review5_many_requests_racing_the_exit_never_leave_the_book_behind(P):
    s = P._store()
    for k in range(12):
        _xlsx(P.tmp / f"r{k}.xlsx", "V", ["Contract ID", "Vendor"], [[f"CT-{k}", f"Hazel Labs {k}"]])
        P.ingest_file(str(P.tmp / f"r{k}.xlsx"))
        time.sleep(0.003 * (k % 4))
        NB.request(s)
    assert NB.settle(s, 60)
    assert NB.current(s)
    assert NB.book(s).group_of("Hazel Labs 11") is not None


# ── 2. stop racing a swap in flight ─────────────────────────────────────────────────────────

def test_e2_review5_no_swap_lands_after_the_store_was_switched_away(P, monkeypatch):
    """A swap slower than stop()'s 2 s join (a large book, a slow disk): correct = nothing is
    swapped into the retired store after `_reset_backend` returned."""
    _xlsx(P.tmp / "a.xlsx", "V", ["Contract ID", "Vendor"], [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"]])
    P.ingest_file(str(P.tmp / "a.xlsx"))
    s = P._store()
    assert NB.settle(s)
    returned = []

    def hook(store):
        if store is s and not returned:
            t = threading.Thread(target=lambda: (P._reset_backend(), returned.append(time.monotonic())))
            t.start()
            time.sleep(2.6)                       # the swap is still writing
    monkeypatch.setattr(NB, "_SWAP_HOOK", hook)
    before = NB._state(s)["counts"]["swapped"]
    NB.record(s, NB.KIND_SAME, "Alder Works", "Alder Systems", "person")
    th = NB._state(s)["thread"]
    if th is not None:
        th.join(30)
    monkeypatch.setattr(NB, "_SWAP_HOOK", None)
    assert returned, "_reset_backend did not return"
    assert NB._state(s)["counts"]["swapped"] == before, \
        "a swap landed in a store after it was switched away"


# ── 4. the join's listing and its refusal ───────────────────────────────────────────────────

def test_e2_review5_the_listing_shows_a_variant_imported_just_before_the_click(P, monkeypatch):
    _xlsx(P.tmp / "a.xlsx", "V", ["Contract ID", "Vendor"], [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"]])
    P.ingest_file(str(P.tmp / "a.xlsx"))
    s = P._store()
    assert NB.settle(s)
    gate, entered = _gate_derive(monkeypatch)
    _xlsx(P.tmp / "b.xlsx", "V", ["Contract ID", "Vendor"], [["CT-9", "ALDER WORKS"]])
    P.ingest_file(str(P.tmp / "b.xlsx"))
    assert entered.wait(10)
    try:
        r = NB.record(s, NB.KIND_SAME, "Alder Works", "Alder Systems", "person")
    finally:
        gate.set()
    assert NB.settle(s, 60)
    if r.get("state") == "updating" and r.get("applied") is False:   # round 6: asked again
        assert NB.book(s).group_of("Alder Works") != NB.book(s).group_of("Alder Systems")
        r = NB.record(s, NB.KIND_SAME, "Alder Works", "Alder Systems", "person")
        assert NB.settle(s, 60)
    b = NB.book(s)
    joined = set(b.forms(b.group_of("Alder Works")))
    assert joined <= set(r["joins"]), ("one click joined more than was shown",
                                       sorted(joined - set(r["joins"])))


def test_e2_review5_a_chained_approval_before_the_first_lands_is_refused(P, monkeypatch):
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"], ["CT-3", "Alder Labs"]])
    P.ingest_file(str(P.tmp / "reg.xlsx"))
    s = P._store()
    assert NB.settle(s)
    NB.record(s, NB.KIND_DIFFERENT, "Alder Works", "Alder Labs", "person")
    assert NB.settle(s)
    p1 = NB.record(s, NB.KIND_SAME, "Alder Works", "Alder Systems", "assistant", proposed=True)
    p2 = NB.record(s, NB.KIND_SAME, "Alder Systems", "Alder Labs", "assistant", proposed=True)
    gate, entered = _gate_derive(monkeypatch)
    NB.answer(s, p1["id"], "approved", "person")
    assert entered.wait(10)                       # p1 is saved; its build has not landed
    try:
        with pytest.raises(NB.NamesError) as e:
            NB.answer(s, p2["id"], "approved", "person")
        assert e.value.code == "names_different"
    finally:
        gate.set()
        NB.settle(s, 60)
    b = NB.book(s)
    assert b.group_of("Alder Works") != b.group_of("Alder Labs")


# ── 5. state ────────────────────────────────────────────────────────────────────────────────

def test_e2_review5_a_builder_that_gave_up_does_not_say_updating_for_ever(P, monkeypatch):
    """After three errors the builder stops. Correct: a later read either gets it going again
    or stops telling the caller to 'ask again in a moment'."""
    _xlsx(P.tmp / "a.xlsx", "V", ["Contract ID", "Vendor"], [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"]])
    P.ingest_file(str(P.tmp / "a.xlsx"))
    s = P._store()
    assert NB.settle(s)
    real = NB.derive
    calls = [0]

    def boom(conn):
        calls[0] += 1
        raise RuntimeError("transient")
    monkeypatch.setattr(NB, "derive", boom)
    NB.record(s, NB.KIND_SAME, "Alder Works", "Alder Systems", "person")
    assert NB.settle(s, 30)
    assert calls[0] == NB.MAX_ERRORS
    monkeypatch.setattr(NB, "derive", real)        # the transient cause is gone
    for _ in range(3):
        r = NB.names(s, "Alder Works")
        NB.settle(s, 30)
    r = NB.names(s, "Alder Works")
    assert r.get("state") == "current", r


# ── 6. the two-engine test without its extra request ────────────────────────────────────────

def _engine5(tmp, idx, files, barrier, out):
    import traceback
    try:
        import canongraph.server as S
        S._reset_backend()
        for k, f in enumerate(files):
            if k % 2 == idx:
                S.ingest_file(str(tmp / f))
            barrier.wait(timeout=120)
        assert NB.settle(S._store(), 120)
        barrier.wait(timeout=120)          # both builders idle; NO extra request
        cur = NB.current(S._store())
        rows = sorted(NB.rows(S._store()), key=repr)
        out.put((idx, None, json.dumps([cur, rows], default=str)))
    except Exception:  # noqa: BLE001
        out.put((idx, traceback.format_exc()[-800:], None))


def test_e2_review5_two_engines_agree_once_both_builders_are_idle(tmp_path, monkeypatch):
    import multiprocessing
    _env(tmp_path, monkeypatch)
    files = []
    for k in range(6):
        f = f"v{k}.xlsx"
        _xlsx(tmp_path / f, "Vendors", ["Vendor", "Owner"],
              [[f"Larch Holdings {k} Ltd", "Maren Quill"], ["Alder-Works Ltd", "Quill, Maren"],
               ["Alder Works Ltd", "Tomas Brandt"]])
        files.append(f)
    ctx = multiprocessing.get_context("spawn")
    barrier, out = ctx.Barrier(2), ctx.Queue()
    ps = [ctx.Process(target=_engine5, args=(tmp_path, i, files, barrier, out), daemon=True)
          for i in range(2)]
    try:
        for p in ps:
            p.start()
        got = [out.get(timeout=240) for _ in ps]
    finally:
        for p in ps:
            p.join(timeout=10)
            if p.is_alive():
                p.terminate()
                p.join(timeout=10)
    errs = [e for _i, e, _r in got if e]
    assert not errs, errs
    a, b = (json.loads(r) for _i, _e, r in got)
    assert a[0] and b[0], "a builder exited with the book behind"
    assert a[1] == b[1]


def test_e2_review5_a_chained_approval_that_slips_through_is_still_held_apart(P, monkeypatch):
    _xlsx(P.tmp / "reg.xlsx", "Contracts", ["Contract ID", "Vendor"],
          [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"], ["CT-3", "Alder Labs"]])
    P.ingest_file(str(P.tmp / "reg.xlsx"))
    s = P._store()
    assert NB.settle(s)
    NB.record(s, NB.KIND_DIFFERENT, "Alder Works", "Alder Labs", "person")
    assert NB.settle(s)
    gate, entered = _gate_derive(monkeypatch)
    NB.record(s, NB.KIND_SAME, "Alder Works", "Alder Systems", "person")
    assert entered.wait(10)
    try:
        try:
            NB.record(s, NB.KIND_SAME, "Alder Systems", "Alder Labs", "person")
        except NB.NamesError:
            pass
    finally:
        gate.set()
    assert NB.settle(s, 60) and NB.current(s)
    b = NB.book(s)
    assert b.group_of("Alder Works") != b.group_of("Alder Labs")


# ── round 6: one process builds an import, once ───────────────────────────────────────────────

def _counting_derive(monkeypatch):
    real = NB.derive
    where = []

    def counted(conn):
        where.append(threading.current_thread().name)
        return real(conn)
    monkeypatch.setattr(NB, "derive", counted)
    return where


def test_process_mode_an_import_of_n_files_is_built_once_by_the_worker_task(P, monkeypatch):
    """Item 1: in the desktop's process mode no import derives in the importing process; the
    imports leave ONE queued `derive name_book` task, and the worker's task builds the book in its
    own thread, to its end (at most 2 derives for 8 files)."""
    from canongraph import bgworker, derived
    monkeypatch.setattr(NB, "_worker_builds", lambda: True)
    monkeypatch.setattr(derived, "stale_reads_ok", lambda: True)
    monkeypatch.setattr(bgworker, "ensure", lambda *a, **k: None)
    where = _counting_derive(monkeypatch)
    for k in range(8):
        _xlsx(P.tmp / f"v{k}.xlsx", "Vendors", ["Vendor", "Spend"],
              [[f"Hazel Labs {k}", k], ["Alder Works", 1], ["ALDER WORKS", 2]])
        _ingest(P, f"v{k}.xlsx")
    s = P._store()
    assert NB.settle(s) and where == [], where          # the importing process derived nothing
    js = P._job_store()
    n = js._row("SELECT COUNT(*) FROM task WHERE kind='derive' AND state='queued' AND payload=?",
                (json.dumps({"name": "name_book"}, sort_keys=True),))[0]
    assert n == 1, n
    assert not NB.current(s)
    done = []
    t = threading.Thread(target=lambda: (derived.build(P, "name_book"), done.append(1)),
                         name="worker-task")
    t.start()
    t.join(120)
    assert done and NB.current(s)                       # built before the task returned
    assert 1 <= len(where) <= 2 and set(where) == {"worker-task"}, where
    assert NB.book(s).group_of("ALDER WORKS") == NB.book(s).group_of("Alder Works")


def test_inline_an_import_of_n_files_is_not_rebuilt_once_per_file(P, monkeypatch):
    """Item 1, inline: the builder waits while imports run (and QUIET_S after), so 8 files
    imported back to back by one caller cost at most 2 derives."""
    where = _counting_derive(monkeypatch)
    for k in range(8):
        _xlsx(P.tmp / f"v{k}.xlsx", "Vendors", ["Vendor", "Spend"], [[f"Hazel Labs {k}", k]])
    _DEPTH.n = 1                       # this test's imports are one caller's batch: no settle
    try:
        for k in range(8):
            P.ingest_file(str(P.tmp / f"v{k}.xlsx"))
    finally:
        _DEPTH.n = 0
    s = P._store()
    assert NB.settle(s, 60) and NB.current(s)
    assert 1 <= len(where) <= 2 and set(where) == {"cg-namebook-builder"}, where


def test_a_switch_does_not_wait_for_a_whole_derive(P, monkeypatch):
    import time as _t
    _xlsx(P.tmp / "a.xlsx", "V", ["Contract ID", "Vendor"], [["CT-1", "Alder Works"]])
    _ingest(P, "a.xlsx")
    s = P._store()
    inside = threading.Event()

    def long_derive(conn):
        inside.set()
        for _ in range(400):           # a 20 s derive that looks at the stop flag as derive does
            NB._poll()
            _t.sleep(0.05)
        raise AssertionError("not stopped")
    monkeypatch.setattr(NB, "derive", long_derive)
    with s._lock:
        NB.reset(s._conn)
        s._conn.commit()
    NB.request(s)
    assert inside.wait(10)
    t0 = _t.monotonic()
    P._reset_backend()
    assert _t.monotonic() - t0 < 1.5
    assert NB._state(s)["thread"] is None


def test_a_builder_that_keeps_failing_reads_unavailable_and_is_retried_at_most_once_a_minute(P, monkeypatch):
    _xlsx(P.tmp / "a.xlsx", "V", ["Contract ID", "Vendor"], [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"]])
    _ingest(P, "a.xlsx")
    s = P._store()
    calls = [0]

    def boom(conn):
        calls[0] += 1
        raise RuntimeError("lasting")
    monkeypatch.setattr(NB, "ERROR_WAIT", 0.01)
    monkeypatch.setattr(NB, "derive", boom)
    with s._lock:
        NB.reset(s._conn)
        s._conn.commit()
    NB.request(s)
    assert NB.settle(s, 30) and calls[0] == NB.MAX_ERRORS
    assert NB.names(s, "Alder Works")["state"] == "updating"     # the read asked once more
    assert NB.settle(s, 30) and calls[0] == 2 * NB.MAX_ERRORS
    for _ in range(3):
        r = NB.names(s, "Alder Works")
        assert NB.settle(s, 30)
    assert r["state"] == "unavailable" and calls[0] == 2 * NB.MAX_ERRORS, (r, calls)
    assert NB.state(s) == "unavailable"


def test_a_join_asked_while_the_book_is_behind_applies_nothing(P, monkeypatch):
    _xlsx(P.tmp / "a.xlsx", "V", ["Contract ID", "Vendor"], [["CT-1", "Alder Works"], ["CT-2", "Alder Systems"]])
    _ingest(P, "a.xlsx")
    s = P._store()
    gate, entered = _gate_derive(monkeypatch)
    with s._lock:
        NB.reset(s._conn)
        s._conn.commit()
    NB.request(s)
    assert entered.wait(10)
    try:
        n0 = len(NB.corrections(s))
        r = NB.record(s, NB.KIND_SAME, "Alder Works", "Alder Systems", "person")
        assert r["state"] == "updating" and r["applied"] is False and "id" not in r
        assert len(NB.corrections(s)) == n0
    finally:
        gate.set()
    assert NB.settle(s)
    r = NB.record(s, NB.KIND_SAME, "Alder Works", "Alder Systems", "person")
    assert r["joins"] == ["Alder Systems", "Alder Works"] and r["applying"]


# ── the builder's writes are not the person's own writes ──────────────────────────────────────

def test_a_build_does_not_read_as_this_process_own_write(S, tmp_path):
    """The engine's saved views are served while a refresh runs behind only when THIS process has
    written nothing since they were taken (`derived.external_only`). The builder writes the name
    book's tables on the shared connection; that must not turn every saved view into "recompute
    now". A real write of this process still does."""
    from canongraph import derived
    s = S._store()
    assert NB.settle(s)
    derived.mark(s, "probe:current")
    s.__dict__.setdefault("_derived_marks", {})["probe:behind"] = s._conn.total_changes - 1
    rows0 = s._conn.total_changes
    _xlsx(S.room / "more.xlsx", "Contracts", ["Contract ID", "Vendor", "Value"],
          [["CT-0201", "Linden Freight Ltd", 10], ["CT-0202", "LINDEN FREIGHT LTD", 20]])
    with NB._builder_txn(s):                       # the builder's own transaction, with rows
        s._conn.execute("INSERT OR REPLACE INTO name_book_meta VALUES ('probe', 'x')")
    assert s._conn.total_changes > rows0
    assert derived.external_only(s, "probe:current")
    assert not derived.external_only(s, "probe:behind")       # already behind: stays behind
    with NB._builder_txn(s):
        s._conn.execute("DELETE FROM name_book_meta WHERE k = 'probe'")
    assert derived.external_only(s, "probe:current")
    # a whole build after an import: the import is this process's write, the build is not
    assert S.ingest_file(str(S.room / "more.xlsx")).get("extracted")
    assert NB.settle(s)
    assert not derived.external_only(s, "probe:current")      # the import
    derived.mark(s, "probe:current")
    NB.build(s)
    assert NB.settle(s)
    assert derived.external_only(s, "probe:current")
    assert "LINDEN FREIGHT LTD" in _group(S, "Linden Freight Ltd")


def test_a_failed_builder_transaction_is_not_an_own_write_either(S):
    from canongraph import derived
    s = S._store()
    assert NB.settle(s)
    derived.mark(s, "probe:current")
    with pytest.raises(RuntimeError):
        with NB._builder_txn(s):
            s._conn.execute("INSERT OR REPLACE INTO name_book_meta VALUES ('probe', 'x')")
            raise RuntimeError("stop")
    assert derived.external_only(s, "probe:current")
    assert s._conn.execute("SELECT 1 FROM name_book_meta WHERE k = 'probe'").fetchone() is None


def test_a_refused_import_opens_no_project(tmp_path, monkeypatch):
    """The import wrapper runs before the import's own gates: a path outside the allowed folders
    is refused without a project being opened (or the default one created) on the way."""
    _env(tmp_path, monkeypatch)
    import canongraph.server as S
    S._reset_backend()
    # this file's fixture opens the project to wait for the book after an import: off here
    monkeypatch.setattr(__import__("sys").modules[__name__], "_IMPORT_SETTLE", False)
    outside = tmp_path.parent / "elsewhere-larch.md"
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path / "room"))
    with pytest.raises(S.IngestPathRefused):
        S.ingest_file(str(outside))
    assert S._BACKEND is None
    S._reset_backend()
