"""cg60 text mirror: a deterministic plain-text rendering per document (pages, slides, sheets as CSV
with coordinates, call turns), served by `read` and written as greppable files, kept honest by a
stale-index guard. Fictional data room (tests/slim_fixture.py)."""
import os

import pytest

pytest.importorskip("quickjs")

from tests import slim_fixture  # noqa: E402


@pytest.fixture()
def S(tmp_path, monkeypatch):
    S = slim_fixture.build(tmp_path, monkeypatch)
    yield S
    S._reset_backend()


def read(*a, **k):
    from canongraph import slim
    return slim.read(*a, **k)


def test_pdf_is_served_page_by_page(S):
    out = read("register.pdf")
    assert out.startswith("register.pdf [pdf; 3 unit(s): p.1, p.2, p.3]")
    p2 = read("register.pdf", at="p.2")
    assert "=== p.2 ===" in p2 and "schedule 2" in p2 and "schedule 1" not in p2 and "schedule 3" not in p2
    both = read("register.pdf", at="pp.2-3")
    assert "schedule 2" in both and "schedule 3" in both and "schedule 1" not in both


def test_slides_sheets_and_calls_keep_their_own_locators(S):
    assert "=== slide 2 ===" in read("deck.pptx", at="slide 2")
    assert "Risks" in read("deck.pptx", at="slide 2") and "Transition overview" not in read("deck.pptx", at="slide 2")
    sheet = read("fees.xlsx", at="Fees")
    assert "A2: Payroll processing | B2: Orvana Shared Services | C2: 42000" in sheet
    rng = read("fees.xlsx", at="Fees!B2:C3")
    assert "B2: Orvana Shared Services | C2: 42000" in rng and "Payroll processing" not in rng
    assert "B3:" in rng and "A3:" not in rng
    call = read("call.vtt", at="1:30")
    assert "01:30\nAnna Ferro: " in call and "[01:30]" not in call


def test_the_mirror_is_deterministic(S):
    from canongraph import mirror
    first = {d: read(d) for d in ("register.pdf", "deck.pptx", "fees.xlsx", "call.vtt", "note-a.md")}
    mirror.forget_cache()
    assert first == {d: read(d) for d in first}


def test_cursor_pages_a_long_document_under_the_cap(S, monkeypatch):
    body = "\n".join(f"Line {i}: the fictional Orvana schedule continues here." for i in range(600))
    S.ingest_document("long.md", body, source="long.md")
    monkeypatch.setenv("CG_SLIM_READ_CHARS", "1500")
    got, cursor, rounds = "", 0, 0
    while True:
        out = read("long.md", cursor=cursor)
        assert len(out) <= 1500 + 400, len(out)              # the cap plus the one-line header/footer
        rounds += 1
        got += out
        import re
        m = re.search(r"cursor=(\d+)\)", out)
        if not m:
            break
        cursor = int(m.group(1))
        assert rounds < 100
    assert rounds > 3 and "Line 599:" in got and "Line 0:" in got


def test_files_on_disk_are_grep_able_and_read_only(S):
    from canongraph import mirror, slim
    slim._sync_mirror_quietly()
    root = mirror.mirror_dir(S._resolved().data_dir)
    names = sorted(os.listdir(root))
    assert "register.pdf.txt" in names and "fees.xlsx.txt" in names and ".state.json" in names
    text = open(os.path.join(root, "register.pdf.txt")).read()
    assert text.startswith("# canongraph-mirror/2 doc=register.pdf sha=")
    assert "=== p.3 ===" in text and "schedule 3" in text
    assert not os.access(os.path.join(root, "register.pdf.txt"), os.W_OK)
    assert "A2: Payroll processing | B2:" in open(os.path.join(root, "fees.xlsx.txt")).read()
    assert root in read()                                   # read() with no arguments names the folder


def test_stale_guard_a_changed_source_refreshes_and_a_removed_one_disappears(S):
    from canongraph import mirror, slim
    slim._sync_mirror_quietly()
    root = mirror.mirror_dir(S._resolved().data_dir)
    path = os.path.join(root, "note-a.md.txt")
    assert "incumbent" in open(path).read()
    S.ingest_document("note-a.md", "Keltrin Partners is now the payroll provider.", source="note-a.md")
    assert "now the payroll provider" in open(path).read()        # refreshed by the ingest hook
    assert "incumbent" not in read("note-a.md")                    # and read never serves the old text
    # a file that no longer matches the memory (edited behind our back): the next sync repairs it
    os.chmod(path, 0o644)
    open(path, "w").write("# canongraph-mirror/2 doc=note-a.md sha=0000 units=1 kind=text\nstale\n")
    S.ingest_document("note-c.md", "Dovecrest Systems runs network operations.", source="note-c.md")
    slim._sync_mirror_quietly()
    assert "now the payroll provider" in open(path).read()
    assert os.path.exists(os.path.join(root, "note-c.md.txt"))
    # a forgotten document's file is removed
    S.redact(doc_id="note-c.md")
    slim._sync_mirror_quietly()
    assert not os.path.exists(os.path.join(root, "note-c.md.txt"))


def test_unsafe_doc_ids_stay_inside_the_mirror_folder(S):
    from canongraph import mirror
    for did in ("../../etc/passwd", "a/../../b", "/abs/x", "we ird:name?.md"):
        name = mirror.file_name(did)
        assert not name.startswith("/") and ".." not in name.split("/"), name
    assert mirror.file_name("a/b.md") == "a/b.md.txt"
    assert mirror.file_name("a/b.md") != mirror.file_name("a_b.md")


def test_mirror_can_be_turned_off(S, monkeypatch):
    from canongraph import mirror
    monkeypatch.setenv("CG_MIRROR", "off")
    assert mirror.mirror_dir("/x") is None
    assert "register.pdf" in read("register.pdf")             # read still works from the store


def test_sheet_lines_are_quotable_verbatim_and_never_comma_joined(S):
    """cg63: a quote copied from a sheet line must verify against the original cells. The old
    CSV rows ("9,Headcount (year-end),214,227") let an agent paste comma-joined numbers that a
    checker normalizing thousands separators merged into one token."""
    sheet = read("fees.xlsx", at="Fees")
    line = next(ln for ln in sheet.splitlines() if ln.startswith("A2:"))
    assert "," not in line.replace("Payroll processing", "")        # no csv joins between cells
    assert line == "A2: Payroll processing | B2: Orvana Shared Services | C2: 42000"
    one = read("fees.xlsx", at="Fees!C2")
    assert "C2: 42000" in one and "B2" not in one


def test_slice_grid_handles_cells_that_contain_the_separator():
    from canongraph import mirror
    grid = "A1: x | y | B1: 2\nA2: q | B2: 3 | C2: z\n"
    assert mirror.slice_grid(grid, "A1:B1") == "A1: x | y | B1: 2\n"
    assert mirror.slice_grid(grid, "C2") == "C2: z\n"


def test_call_turns_show_the_line_the_source_has_and_the_time_beside_it(S):
    """cg63: `[01:30] Anna Ferro: words` never verifies against the original transcript line
    `Anna Ferro: words`; the stamp moves to its own line (it is the locator) and the line is quotable."""
    from canongraph import mirror, slim
    call = read("call.vtt", at="1:30")
    assert "Anna Ferro: The ERP hosting fee is the open item." in call
    assert mirror.unstamp("[00:13] Rohan: It is done.\n[00:24] Tessa: Next?") == "00:13\nRohan: It is done.\n00:24\nTessa: Next?"
    assert mirror.unstamp("a [not a stamp] b\n[x] y") == "a [not a stamp] b\n[x] y"
    slim._sync_mirror_quietly()
    root = mirror.mirror_dir(S._resolved().data_dir)
    assert "[01:30]" not in open(os.path.join(root, "call.vtt.txt")).read()


def test_search_snippets_never_end_mid_word(S):
    from canongraph import slim
    p = {"text": "alpha " * 3 + "x" * 5 + " " + "word " * 80, "matched_terms": []}
    out = slim._snippet(p, width=60)
    assert out.endswith("…") and not out[:-1].endswith("wor") and out[:-1].split()[-1] in ("word", "alpha", "xxxxx")


def test_a_snippet_opens_where_the_question_s_words_are_together(S):
    """cg102: it used to open at the first matching word, and stop before the answer."""
    from canongraph import slim
    filler = "The company was founded in Portland and has grown steadily. " * 6
    text = ("Harbor is mentioned once here. " + filler
            + "Harbor adjusted EBITDA margin was 18.4% in the period. " + filler)
    out = slim._snippet({"text": text, "matched_terms": []}, width=200, query="Harbor adjusted EBITDA margin")
    assert "18.4%" in out and out.startswith("…")
    # one word of the question, or none: as before, from that word or from the start
    assert slim._snippet({"text": text, "matched_terms": []}, width=200, query="Portland").startswith("…")
    assert slim._snippet({"text": text, "matched_terms": []}, width=200, query="zebra").startswith("Harbor is mentioned")
    assert slim._window_start("abc", [], 200) == 0
    # equally good places: the earliest
    t = [{"term": "a", "start": 300}, {"term": "b", "start": 320}, {"term": "a", "start": 900}, {"term": "b", "start": 910}]
    assert slim._window_start("x" * 1000, t, 200) == 250


def test_a_long_row_keeps_every_cell(S):
    from canongraph import slim
    row = "A9: Meridian Freight | B9: " + "a long description of the service line " * 12 + "| C9: 1,204,000 | D9: 57.1%"
    out = slim._row_text(row, 300)
    assert len(out) <= 360 and "C9: 1,204,000" in out and "D9: 57.1%" in out and "A9: Meridian Freight" in out and "…" in out
    short = "A9: Meridian Freight | B9: 1,204,000"
    assert slim._row_text(short, 300) == short


# ── cg92: a new process reads the mirror files back instead of re-parsing every source ───────

def test_a_mirror_file_reads_back_as_the_mirror_that_wrote_it(S):
    from canongraph import mirror
    store, assets, data_dir = S._store(), S._asset_store(), S._resolved().data_dir
    mirror.sync(store, assets, data_dir, force=True)
    for doc_id in ("fees.xlsx", "deck.pptx", "register.pdf"):
        built = mirror.build(store, assets, doc_id)
        back = mirror.load_file(store, data_dir, doc_id)
        assert back is not None, doc_id
        assert (back.kind, back.sha, back.keys()) == (built.kind, built.sha, built.keys())
        assert [u.text for u in back.units] == [u.text.rstrip("\n") for u in built.units]
        assert back.as_of == built.as_of


def test_a_fresh_process_does_not_parse_the_sources_again(S, monkeypatch):
    from canongraph import mirror
    store, assets, data_dir = S._store(), S._asset_store(), S._resolved().data_dir
    mirror.sync(store, assets, data_dir, force=True)
    mirror.forget_cache()                                    # what a new process starts with

    def never(*a, **k):
        raise AssertionError("the source was parsed again")
    monkeypatch.setattr(mirror, "sheet_units_from_bytes", never)
    monkeypatch.setattr(mirror, "_pdf_units", never)
    m = mirror.get(store, assets, data_dir, "fees.xlsx", write=False)
    assert m is not None and m.kind == "sheet" and "Fees" in m.keys()
    assert mirror.get(store, assets, data_dir, "register.pdf", write=False).kind == "pdf"


def test_a_stale_or_damaged_mirror_file_is_not_trusted(S):
    import os
    from canongraph import mirror
    store, assets, data_dir = S._store(), S._asset_store(), S._resolved().data_dir
    mirror.sync(store, assets, data_dir, force=True)
    path = os.path.join(mirror.mirror_dir(data_dir), mirror.file_name("fees.xlsx"))
    text = open(path, encoding="utf-8").read()
    os.chmod(path, 0o600)                                  # the files are written read-only
    open(path, "w", encoding="utf-8").write(text.replace(" sha=", " sha=0000", 1))
    assert mirror.load_file(store, data_dir, "fees.xlsx") is None          # another version's file
    open(path, "w", encoding="utf-8").write(text + "=== Extra ===\nx\n")
    assert mirror.load_file(store, data_dir, "fees.xlsx") is None          # unit count is off
