"""One read opens several documents: in our own tests an AI app spent 13 of its 26 steps a job on
reads, three quarters of them of a different document from the one before."""
import json

import pytest

pytest.importorskip("quickjs")

from tests import slim_fixture  # noqa: E402
from tests.test_slim_surface import call, tools  # noqa: E402


@pytest.fixture()
def S(tmp_path, monkeypatch):
    S = slim_fixture.build(tmp_path, monkeypatch)
    yield S
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()


def test_several_places_come_back_in_one_reply_each_under_its_own_name(S):
    out = call(S, "read", {"doc": ["register.pdf · p.2", "fees.xlsx · Terms", "call.vtt"]})
    assert "Clause 2:" in out and "Clause 1:" not in out
    assert "Payroll processing" in out and "ERP hosting | " not in out
    assert "Welcome to the Orvana" in out
    one = call(S, "read", {"doc": "register.pdf", "at": "p.2"})
    assert one in out                                    # the same words a single read gives


def test_a_place_can_be_written_as_search_prints_it_for_one_document_too(S):
    assert call(S, "read", {"doc": "register.pdf · p.2"}) == call(S, "read", {"doc": "register.pdf", "at": "p.2"})


@pytest.mark.parametrize("form", [json.dumps, "\n".join])
def test_a_list_sent_as_text_works(S, form):
    refs = ["register.pdf · p.1", "note-a.md"]
    assert call(S, "read", {"doc": form(refs)}) == call(S, "read", {"doc": refs})


def test_one_that_is_missing_does_not_lose_the_others(S):
    out = call(S, "read", {"doc": ["nowhere.pdf · p.1", "note-a.md"]})
    assert 'no document "nowhere.pdf"' in out and "incumbent payroll provider" in out


def test_a_document_whose_name_holds_the_separator_is_still_found(S):
    S.ingest_document("Terms · final.md", "The notice period is ninety days.", source="Terms · final.md")
    assert "ninety days" in call(S, "read", {"doc": "Terms · final.md"})
    assert "ninety days" in call(S, "read", {"doc": ["Terms · final.md", "note-a.md"]})


def test_they_share_one_ceiling_and_a_long_one_uses_what_short_ones_leave(S):
    from canongraph import slim
    long = "\n".join(f"Line {i}: the invented clause number {i} of the long agreement." for i in range(900))
    for n in "ab":
        S.ingest_document(f"long-{n}.md", long + n, source=f"long-{n}.md")
    out = call(S, "read", {"doc": ["long-a.md", "note-a.md"]})
    assert slim.budget("READ_MAX") * 0.85 < len(out) <= slim.budget("READ_MAX") + 100
    assert 'read(doc="long-a.md", cursor=' in out         # and says how to read on
    both = call(S, "read", {"doc": ["long-a.md", "long-b.md"]})
    assert len(both) <= slim.budget("READ_MAX") + 100 and both.count("chars left") == 2
    assert len(call(S, "read", {"doc": ["long-a.md", "long-b.md"], "max_chars": 3000})) < 3200


def test_only_what_was_sent_is_recorded_and_too_many_is_said(S, monkeypatch):
    from canongraph import session_log, slim
    seen = []
    monkeypatch.setattr(session_log, "returned", lambda d, loc="": seen.append((d, loc)))
    call(S, "read", {"doc": ["register.pdf · p.2", "note-a.md"]})
    assert len(seen) == 2 and {d for d, _ in seen} == {"register.pdf", "note-a.md"}
    out = call(S, "read", {"doc": [f"missing-{i}.pdf" for i in range(slim.MANY_MAX + 2)]})
    assert f"only the first {slim.MANY_MAX} of {slim.MANY_MAX + 2}" in out


def test_the_tool_says_so_and_stays_short(S):
    t = tools(S)["read"]
    assert "Several at once" in t.description and len(t.description) <= 420


def test_eight_long_ones_stay_under_the_ceiling_and_a_small_ask_reads_fewer(S):
    from canongraph import slim
    refs = []
    for n in range(8):
        S.ingest_document(f"part-{n}.md", "\n".join(f"Line {i} of invented part {n}." for i in range(900)), source=f"part-{n}.md")
        refs.append(f"part-{n}.md")
    out = call(S, "read", {"doc": refs})
    assert len(out) <= slim.budget("READ_MAX") + 100 and out.count("chars left") == 8
    out = call(S, "read", {"doc": refs, "max_chars": 1000, "cursor": 5})
    assert "only the first 1 of 8" in out and "cursor was not used" in out and len(out) < 1400


def test_every_place_search_prints_can_be_pasted(S):
    import re
    n = 0
    for q in ("payroll Keltrin", "Section review", "ERP hosting fee", "Payroll processing months"):
        for ln in call(S, "search", {"query": q}).splitlines():
            m = re.match(r"\d+\. \[[0-9a-f]+\] (\S+ · .+?) — ", ln)
            if m:
                n += 1
                for ref in (m.group(1), [m.group(1), "note-b.md"]):
                    out = call(S, "read", {"doc": ref})
                    assert "no document" not in out and "could not read" not in out and '" here. Units' not in out, (ref, out)
    assert n >= 6


def test_a_place_opens_that_sheet_and_not_one_of_nearly_its_name(S, tmp_path):
    from openpyxl import Workbook
    wb = Workbook()
    for i, name in enumerate(("Costs (2024-11)", "Costs (2024-12)", "Plan · B")):
        ws = wb.active if not i else wb.create_sheet()
        ws.title = name
        for row in (["Item", "Fee"], [f"Invented item {i}", 10 + i], [f"Second item {i}", 20 + i]):
            ws.append(row)
    wb.save(tmp_path / "months.xlsx")
    S.ingest_file(str(tmp_path / "months.xlsx"))
    for at, want in (("Costs (2024-12)", "Invented item 1"), ("Costs (2024-11)", "Invented item 0"), ("Plan · B", "Invented item 2"),
                     ("Costs (2024-12)!A1:B2 (2026-12-24) [older] [table, 2 rows]", "Invented item 1")):
        for kw in ({"doc": "months.xlsx", "at": at}, {"doc": f"months.xlsx · {at}"}):
            out = call(S, "read", kw)
            assert want in out and out.count("Invented item") == 1, (kw, out)


def test_a_line_that_is_not_there_is_said_not_guessed(S):
    assert "no \"line 99999\"" in call(S, "read", {"doc": "call.vtt", "at": "line 99999"})
    assert "no \"line 1\"" in call(S, "read", {"doc": "register.pdf", "at": "line 1"})
