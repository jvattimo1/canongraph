"""Reading: a model reads the documents; only what it quotes from both sides is kept."""
import json

import pytest

from canongraph import reading as RD
from tests import slim_fixture

CONTRACT = ("Supply agreement between Omega Mills Ltd and Pell Foods. The supply term is 18 months "
            "from signing, and the price is fixed at 4.20 per kilo for the whole term. ") * 6
PLAYBOOK = ("Separation playbook for Omega Mills. Pell Foods will keep supplying for up to 12 months "
            "after signing, and the plant at Ashby Vale stays with the seller. ") * 6
NOISE = ("Facilities note about the office move, the car park and the canteen menu. ") * 6


@pytest.fixture()
def S(tmp_path, monkeypatch):
    S = slim_fixture.build(tmp_path, monkeypatch)
    for name, text in (("supply.txt", CONTRACT), ("playbook.txt", PLAYBOOK), ("office.txt", NOISE)):
        p = tmp_path / name
        p.write_text(text)
        S.ingest_file(str(p))
    yield S
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()


ANSWER = {
    "relations": [
        {"docs": ["supply.txt", "playbook.txt"], "kind": "contradicts",
         "statement": "The supply term is 18 months in the contract and 12 in the playbook.",
         "evidence": [{"doc": "supply.txt", "quote": "The supply term is 18 months"},
                      {"doc": "playbook.txt", "quote": "for up to 12 months"}]},
        {"docs": ["supply.txt", "office.txt"], "kind": "explains", "statement": "Invented link.",
         "evidence": [{"doc": "supply.txt", "quote": "The supply term is 18 months"},
                      {"doc": "office.txt", "quote": "a sentence that is not in the document"}]}],
    "conflicts": [
        {"doc_a": "supply.txt", "doc_b": "playbook.txt", "what": "Length of supply after signing",
         "value_a": "18 months", "value_b": "up to 12 months",
         "evidence": [{"doc": "supply.txt", "quote": "supply term is 18 months"},
                      {"doc": "playbook.txt", "quote": "keep supplying for up to 12 months"}]}]}


def fake(answers):
    calls = []

    def caller(prompt, model, budget):
        calls.append({"prompt": prompt, "model": model, "budget": budget})
        return json.dumps(answers[min(len(calls), len(answers)) - 1]), {"cost_usd": 0.1}
    return caller, calls


def on(S, monkeypatch, answers, **kw):
    RD.save_settings(S, engine="claude", **kw)
    caller, calls = fake(answers)
    monkeypatch.setattr(RD, "CALLER", caller)
    return calls


def test_reading_is_off_until_a_memory_turns_it_on(S, monkeypatch):
    calls = []
    monkeypatch.setattr(RD, "CALLER", lambda *a: calls.append(a))
    assert RD.run(S)["ran"] is False and not calls


def test_a_whole_read_keeps_only_what_both_sides_quote(S, monkeypatch):
    calls = on(S, monkeypatch, [ANSWER, ANSWER])        # read, confirm, map, card
    rep = RD.run(S)
    assert rep["ran"] and rep["route"] == "whole" and len(calls) == 5      # read, confirm, the second look at its one conflict, map, card
    assert "<shortlist>" in calls[1]["prompt"]                       # the second read confirms
    assert "ONE possible conflict" in calls[2]["prompt"]             # the third looks at the conflict alone
    assert "mapping what these documents are about" in calls[3]["prompt"]   # the fourth maps them
    cur = RD.current(S)
    assert [r["kind"] for r in cur["relations"]] == ["contradicts"]
    assert rep["dropped_unquoted"] == 1
    ev = cur["conflicts"][0]["evidence"]
    assert ev[0]["quote"] == "supply term is 18 months" and ev[0]["start"] >= 0


def test_a_read_conflict_reaches_the_conflicts_index_and_search(S, monkeypatch):
    on(S, monkeypatch, [ANSWER, ANSWER])
    RD.run(S)
    from canongraph.conflicts import service as CS
    found = [c for c in CS.index(S)["conflicts"] if c.get("detector") == "reading"]
    assert len(found) == 1 and found[0]["status"] == "open"
    assert {s["doc_id"] for s in found[0]["sides"]} == {"supply.txt", "playbook.txt"}
    from canongraph import slim
    assert "linked (contradicts)" in slim.search("How long is the supply term after signing?")


def test_nothing_is_read_twice(S, monkeypatch):
    calls = on(S, monkeypatch, [ANSWER, ANSWER])
    RD.run(S)
    again = RD.run(S)
    assert again["ran"] is False and "nothing changed" in again["reason"] and len(calls) == 5


def test_a_changed_document_hides_its_old_links(S, monkeypatch, tmp_path):
    on(S, monkeypatch, [ANSWER, ANSWER])
    RD.run(S)
    p = tmp_path / "playbook.txt"
    p.write_text(PLAYBOOK + " The supply now runs for 18 months.")
    S.ingest_file(str(p))
    assert RD.current(S)["relations"] == []


def test_session_notes_are_not_read(S):
    s = S._store()
    S.ingest_document("notes/today", "A note that repeats the supply term of 18 months.",
                      source="session:abc")
    assert "notes/today" in [d["doc_id"] for d in s.current_documents()]
    assert "notes/today" not in [d["doc_id"] for d in RD.documents(S)]


def test_a_big_memory_is_carded_once_then_confirmed_in_batches(S, monkeypatch):
    monkeypatch.setattr(RD, "WHOLE_MAX_TOKENS", 10)
    card = {"summary": "A document.", "facts": ["Supply term 18 months"]}
    link = {"relations": [{"docs": ["supply.txt", "playbook.txt"], "kind": "contradicts", "why": "terms differ"}],
            "conflicts": []}
    n = len(RD.documents(S))
    calls = on(S, monkeypatch, [card] * n + [link, ANSWER])
    rep = RD.run(S)
    assert rep["route"] == "cards" and rep["relations"] == 1
    assert sum("Write a card" in c["prompt"] for c in calls) == n
    assert [c["model"] for c in calls][:n] == ["haiku"] * n
    confirm = [c for c in calls if "<shortlist>" in c["prompt"]][-1]
    assert "office.txt" not in confirm["prompt"].split("<shortlist>")[1]
    calls2 = on(S, monkeypatch, [link, ANSWER])
    RD.run(S, force=True)
    assert not any("Write a card" in c["prompt"] for c in calls2)    # cards are kept by content


def test_a_run_stops_at_its_budget(S, monkeypatch):
    RD.save_settings(S, engine="claude", budget_usd=0.5)
    monkeypatch.setattr(RD, "CALLER", lambda p, m, b: (json.dumps(ANSWER), {"cost_usd": 0.6}))
    rep = RD.run(S)
    assert rep["ran"] is False and "limit" in rep["reason"]


def test_tables_are_read_with_totals_computed_here(S, tmp_path):
    p = tmp_path / "kpi.csv"
    p.write_text("site,kg\nASH,100\nASH,120\nDUN,90\n")
    S.ingest_file(str(p))
    d = next(x for x in RD.documents(S) if x["doc_id"] == "kpi.csv")
    assert "DUN | 90" in d["text"] and "kg = 310" in d["text"]


def test_settings_are_checked():
    with pytest.raises(ValueError):
        RD._valid("engine", "gpt") or (_ for _ in ()).throw(ValueError())


def test_the_worker_never_reads_and_the_scheduler_waits_for_quiet(S, monkeypatch):
    on(S, monkeypatch, [ANSWER, ANSWER])
    monkeypatch.setattr(S, "_process_mode", lambda: True)
    started = []
    monkeypatch.setattr(RD, "start", lambda *a, **k: started.append(1))
    RD.after_batch(S)
    assert not started and RD.latest(S) is None
    RD._WATCH.clear()
    assert RD.due(S, now=1000.0) is False                       # first look: the clock starts
    assert RD.due(S, now=1000.0 + RD.QUIET_S - 1) is False      # still settling
    assert RD.due(S, now=1000.0 + RD.QUIET_S + 1) is True
    assert RD.due(S, now=1000.0 + RD.QUIET_S + 2) is False      # asked once per quiet stretch


NEW = {"relations": [{"docs": ["terms.txt", "supply.txt"], "kind": "supersedes", "newer": "terms.txt",
                      "statement": "The new terms replace the supply term.",
                      "evidence": [{"doc": "terms.txt", "quote": "replaces the 18 month term"},
                                   {"doc": "supply.txt", "quote": "The supply term is 18 months"}]},
                     {"docs": ["supply.txt", "office.txt"], "kind": "explains", "statement": "Old pair.",
                      "evidence": [{"doc": "supply.txt", "quote": "The supply term is 18 months"},
                                   {"doc": "office.txt", "quote": "the canteen menu"}]}],
       "conflicts": []}


def test_a_new_document_is_read_against_cards_and_old_results_stay(S, monkeypatch, tmp_path):
    on(S, monkeypatch, [ANSWER, ANSWER])
    RD.run(S)
    p = tmp_path / "terms.txt"
    p.write_text("Revised terms. This letter replaces the 18 month term with a rolling one. " * 5)
    S.ingest_file(str(p))
    n = len(RD.documents(S))
    card = {"summary": "A document.", "facts": ["term"]}
    link = {"relations": [{"docs": ["terms.txt", "supply.txt"], "kind": "supersedes", "why": "replaces"},
                          {"docs": ["supply.txt", "office.txt"], "kind": "explains", "why": "old pair"}],
            "conflicts": []}
    calls = on(S, monkeypatch, [card] * n + [link, NEW])
    rep = RD.run(S)
    assert rep["ran"] and rep["route"] == "new"
    assert "Only these documents are new or changed since the others were read: terms.txt" in calls[n]["prompt"]
    kinds = {(tuple(sorted(r["docs"])), r["kind"]) for r in RD.current(S)["relations"]}
    assert (("supply.txt", "terms.txt"), "supersedes") in kinds
    assert (("playbook.txt", "supply.txt"), "contradicts") in kinds          # the first read stands
    assert not any("office.txt" in k[0] for k in kinds)                       # two old documents: not re-judged here
    confirm = [c for c in calls if "<shortlist>" in c["prompt"]][-1]
    assert "office.txt" not in confirm["prompt"].split("<shortlist>")[1].split("</shortlist>")[0]
    mapped = [c for c in calls if "mapping what these documents are about" in c["prompt"]]
    assert len(mapped) == 1 and 'id="terms.txt"' in mapped[0]["prompt"]     # only the new document
    assert 'id="supply.txt"' not in mapped[0]["prompt"]


def test_a_full_re_read_replaces_what_it_covered(S, monkeypatch):
    on(S, monkeypatch, [ANSWER, ANSWER])
    RD.run(S)
    on(S, monkeypatch, [{"relations": [], "conflicts": []}] * 2)
    RD.run(S, force=True)
    assert RD.current(S) == {"relations": [], "conflicts": []}


def test_reading_stops_at_the_daily_limit(S, monkeypatch):
    calls = on(S, monkeypatch, [ANSWER, ANSWER], daily_usd=0.5)
    RD.save_settings(S, daily_usd=0.5)
    monkeypatch.setattr(RD, "_spent_today", lambda S: 0.6)
    rep = RD.run(S)
    assert rep["ran"] is False and "today" in rep["reason"] and not calls


def test_names_read_as_one_thing_join_the_glossary_but_only_when_both_are_written(S, monkeypatch):
    real = {"relations": [{"docs": ["supply.txt", "playbook.txt"], "kind": "identity",
                           "statement": "The seller's mills are the Ashby Vale plant.",
                           "names": ["Omega Mills Ltd", "Ashby Vale"],
                           "evidence": [{"doc": "supply.txt", "quote": "Omega Mills Ltd and Pell Foods"},
                                        {"doc": "playbook.txt", "quote": "the plant at Ashby Vale"}]},
                          {"docs": ["supply.txt", "playbook.txt"], "kind": "identity",
                           "statement": "Invented second name.", "names": ["Pell Foods", "Pell Group"],
                           "evidence": [{"doc": "supply.txt", "quote": "Omega Mills Ltd and Pell Foods"},
                                        {"doc": "playbook.txt", "quote": "Pell Foods will keep supplying"}]}],
            "conflicts": []}
    on(S, monkeypatch, [real, real])
    RD.run(S)
    assert RD.names(S) == [("Omega Mills Ltd", "Ashby Vale", "supply.txt")]
    from canongraph import glossary
    g = glossary.get(S._store())
    assert g.same("Ashby Vale", "Omega Mills Ltd")
    assert g.figure_entity("Ashby Vale") is None                  # finds, never compares figures


def test_a_link_brings_the_unshown_document_s_sentence_and_fits_the_question_first(S, monkeypatch):
    on(S, monkeypatch, [ANSWER, ANSWER])
    RD.run(S)
    lines = RD.links_for(S, ["supply.txt"], query="supply term after signing")
    assert len(lines) == 2                                               # the relation and the read conflict
    assert 'playbook.txt: "Pell Foods will keep supplying for up to 12 months after signing' in lines[0]
    both = RD.links_for(S, ["supply.txt", "playbook.txt"])
    assert all("\n" not in x for x in both)                              # both sides shown: statement only
    assert RD.links_for(S, ["office.txt"]) == []


def test_search_keeps_its_budget_with_linked_passages(S, monkeypatch):
    on(S, monkeypatch, [ANSWER, ANSWER])
    RD.run(S)
    from canongraph import slim
    monkeypatch.setenv("CG_SLIM_SEARCH_CHARS", "900")
    out = slim.search("How long is the supply term?", fresh=True)
    assert len(out) <= 900 and "linked (" in out


def test_a_document_read_as_replaced_is_marked_and_its_figure_disagreement_is_history(S, monkeypatch, tmp_path):
    on(S, monkeypatch, [ANSWER, ANSWER])
    RD.run(S)
    p = tmp_path / "terms.txt"
    p.write_text("Revised terms. This letter replaces the 18 month term with a rolling one. " * 5)
    S.ingest_file(str(p))
    calls = on(S, monkeypatch, [NEW, NEW])
    RD.run(S, force=True)
    assert "name the replacing document in newer" in calls[0]["prompt"]
    assert RD.replaced(S) == {"supply.txt": {"terms.txt"}}
    from canongraph import slim
    out = slim.search("supply term 18 months", fresh=True)
    assert "supply.txt" in out and "[later changed in terms.txt]" in out
    from canongraph.conflicts import service as CS
    at = RD.replacements(S)[0]["start"]
    near = {"doc_id": "supply.txt", "char_start": at + 10, "char_end": at + 30}
    far = {"doc_id": "supply.txt", "char_start": at + 5000, "char_end": at + 5020}
    found = [{"verdict": "conflict", "sides": [near, {"doc_id": "terms.txt", "char_start": 0, "char_end": 9}]},
             {"verdict": "conflict", "sides": [{"doc_id": "terms.txt", "char_start": 0, "char_end": 9}, near]},
             {"verdict": "conflict", "sides": [far, {"doc_id": "terms.txt", "char_start": 0, "char_end": 9}]},
             {"verdict": "conflict", "sides": [near, {"doc_id": "playbook.txt"}]}]
    CS._read_replacements(S, found)
    assert found[0]["klass"] == "superseded" and found[0]["current"] == 1 and found[0]["auto"]
    assert found[1]["klass"] == "superseded" and found[1]["current"] == 0
    assert "klass" not in found[2]                                # elsewhere in the old document: still open
    assert "klass" not in found[3]


def test_a_run_saves_a_sourced_brief_the_digest_prints(S, monkeypatch, capsys):
    on(S, monkeypatch, [ANSWER, ANSWER])
    RD.run(S)
    root = S._resolved().data_dir
    b = RD.read_brief(root)
    assert b.startswith("What reading found across ") and "documents (read " in b
    assert "disagree: Length of supply after signing: 18 months (supply.txt) vs up to 12 months (playbook.txt)" in b
    assert len(b) <= RD.BRIEF_CHARS
    import argparse
    from canongraph import cli
    cli.cmd_digest(argparse.Namespace(json=False, full=True, no_advance=True))
    assert "What reading found" in capsys.readouterr().out


def test_a_replacement_needs_its_direction_said_and_not_against_the_dates(S, monkeypatch, tmp_path):
    p = tmp_path / "terms.txt"
    p.write_text("Revised terms. This letter replaces the 18 month term with a rolling one. " * 5)
    S.ingest_file(str(p))
    unsaid = json.loads(json.dumps(NEW))
    del unsaid["relations"][0]["newer"]
    on(S, monkeypatch, [unsaid, unsaid])
    RD.run(S, force=True)
    assert RD.replaced(S) == {}                                    # docs order alone says nothing
    on(S, monkeypatch, [NEW, NEW])
    RD.run(S, force=True)
    from canongraph.docdates import fold
    monkeypatch.setattr(fold, "interval", lambda s, d: {"terms.txt": (100, 100), "supply.txt": (200, 200)}.get(d))
    assert RD.replaced(S) == {}                                    # the "newer" one is dated earlier
    monkeypatch.setattr(fold, "interval", lambda s, d: {"terms.txt": (300, 300), "supply.txt": (200, 200)}.get(d))
    assert RD.replaced(S) == {"supply.txt": {"terms.txt"}}


def test_what_reading_found_shows_in_the_graph_with_its_quotes(S, monkeypatch):
    on(S, monkeypatch, [ANSWER, ANSWER])
    RD.run(S)
    from canongraph import viewer, edge_inspect
    store = S._store()
    g = viewer.graph_base(store, annotate_store=store)
    read = [e for e in g["edges"] if e["kind"] == "read"]
    rels = {(e["from"], e["to"], e["rel"]) for e in read}
    assert ("doc::supply.txt", "doc::playbook.txt", "contradicts") in rels
    assert any(e["rel"] == "conflict" for e in read)
    assert g["counts"]["read"] == len(read)
    assert not any("office.txt" in (e["from"] + e["to"]) for e in read)      # unquoted: never a link
    # the snapshot refresh strips and re-adds them, so a patch never doubles them
    nodes = dict(g["nodes"])
    again = viewer.strip_doc_layer(nodes, list(g["edges"]))
    viewer.apply_doc_layer(store, nodes, again)
    assert sum(e["kind"] == "read" for e in again) == len(read)
    body = edge_inspect.edge(store, "read", "doc::playbook.txt", "doc::supply.txt", "contradicts",
                             lambda s, spans, cap=0: [dict(x) for x in spans])
    assert body["found"] and "18 months" in body["note"]
    assert {x["document"] for x in body["sources"]} == {"supply.txt", "playbook.txt"}
    assert all(x["added_by"]["label"] == "Claude (reading)" for x in body["sources"])
    assert any(x["quote"] == "The supply term is 18 months" for x in body["sources"])


# ── cg92: what a search pays to ask "has anything been read, and is it still current?" ──────

def _with_table(S, tmp_path):
    p = tmp_path / "kpi.csv"
    p.write_text("site,kg\nASH,100\nASH,120\nDUN,90\n")
    S.ingest_file(str(p))


def test_document_hashes_equal_the_ones_reading_records(S, tmp_path):
    _with_table(S, tmp_path)
    assert RD.doc_hashes(S) == {d["doc_id"]: d["hash"] for d in RD.documents(S)}


def test_document_hashes_are_worked_out_once_per_document_version(S, tmp_path, monkeypatch):
    _with_table(S, tmp_path)
    first = RD.doc_hashes(S)
    built = []
    real = RD._tables_text
    monkeypatch.setattr(RD, "_tables_text", lambda s, d: built.append(d) or real(s, d))
    assert RD.doc_hashes(S) == first and built == []          # nothing changed: nothing rebuilt
    RD._HASHES.clear()                                        # a new process: the saved file serves
    assert RD.doc_hashes(S) == first and built == []
    from canongraph import slim
    slim.remember("a note that changes the log but no document")
    RD._CUR.clear()
    assert RD._now_docs(S) == first and built == []
    p = tmp_path / "kpi.csv"
    p.write_text("site,kg\nASH,100\nASH,120\nDUN,95\n")
    S.ingest_file(str(p))
    after = RD.doc_hashes(S)
    assert built == ["kpi.csv"]                               # only the document that changed
    assert after["kpi.csv"] != first["kpi.csv"]
    assert {k: v for k, v in after.items() if k != "kpi.csv"} == \
           {k: v for k, v in first.items() if k != "kpi.csv"}
    assert after == {d["doc_id"]: d["hash"] for d in RD.documents(S)}


def test_a_memory_nobody_read_costs_search_nothing(S, tmp_path, monkeypatch):
    from canongraph import readmap
    _with_table(S, tmp_path)

    asked = []
    monkeypatch.setattr(RD, "_now_docs", lambda S: asked.append("hashes") or {})
    monkeypatch.setattr(RD, "documents", lambda S: asked.append("documents") or [])
    readmap._CACHE.clear()
    assert readmap.current_map(S) == {"things": [], "links": [], "noise": []}
    assert readmap.notes_for(S, "how long is the supply term", ["supply.txt"]) == []
    assert asked == []            # no run has a map, so no document is hashed


def test_table_text_for_reading_is_the_same_without_citations(S, tmp_path, monkeypatch):
    """Reading only needs the numbers; skipping the per-value citation lookups must not change a
    single character (the hash of this text is what earlier runs recorded)."""
    from canongraph.tabular import service as T
    _with_table(S, tmp_path)
    fast = RD._tables_text(S._store(), "kpi.csv")
    real_rows, real_agg = T.read_rows, T.aggregate
    monkeypatch.setattr(T, "read_rows", lambda *a, **k: real_rows(*a, **{**k, "cite": True}))
    monkeypatch.setattr(T, "aggregate", lambda *a, **k: real_agg(*a, **{**k, "cite": True}))
    assert RD._tables_text(S._store(), "kpi.csv") == fast and "kg = 310" in fast


def _wide(S, tmp_path, n=30):
    """A table with `n` number columns (more than one query's worth), blanks and negatives."""
    heads = ["site"] + [f"m{i}" for i in range(n)] + ["note"]
    rows = [["ASH"] + [str(i * 3 - 7) for i in range(n)] + ["ok"],
            ["DUN"] + [("" if i % 5 == 0 else str(i + 0.5)) for i in range(n)] + ["late"],
            ["ELM"] + [str(-i) for i in range(n)] + [""]]
    p = tmp_path / "wide.csv"
    p.write_text("\n".join(",".join(r) for r in [heads] + rows) + "\n")
    S.ingest_file(str(p))


def test_column_totals_come_from_one_query_per_twelve_columns_and_the_text_is_the_same(S, tmp_path, monkeypatch):
    """cg193: a query per number column made a workbook's table text cost thousands of queries.
    The text must not change by a character: its hash is what earlier runs recorded."""
    from canongraph.tabular import service as T
    _wide(S, tmp_path)
    s = S._store()
    calls = []
    real = T.aggregate
    monkeypatch.setattr(T, "aggregate", lambda *a, **k: calls.append(len(k.get("metrics") or [])) or real(*a, **k))
    batched = RD._tables_text(s, "wide.csv")
    assert calls == [12, 12, 6]                              # 30 number columns: three queries, not thirty
    calls.clear()
    monkeypatch.setattr(RD, "_SUMS_A_QUERY", 1)              # the old way: a query a column
    one_by_one = RD._tables_text(s, "wide.csv")
    assert len(calls) == 30 and one_by_one == batched
    assert "m1 = -3.5" in batched and "m29 = 80.5" in batched    # 3*1-7 + 1.5 - 1 ; 80 + 29.5 - 29


def test_one_column_that_cannot_be_summed_costs_only_itself(S, tmp_path, monkeypatch):
    from canongraph.tabular import service as T
    _wide(S, tmp_path, n=5)
    s = S._store()
    want = RD._tables_text(s, "wide.csv")
    real = T.aggregate

    def flaky(*a, **k):
        ms = k.get("metrics") or []
        if any(m == "sum:m2" for m in ms):
            raise T.TableToolError("column m2 is not a number", "not_numeric")
        return real(*a, **k)
    monkeypatch.setattr(T, "aggregate", flaky)
    got = RD._tables_text(s, "wide.csv")
    import re
    assert "m2 = -0.5; " in want                              # -1 + 2.5 - 2
    assert "m2 = " not in got and got == re.sub(r"m2 = [^;\n]+; ", "", want)


# ── cg92: forgetting a document forgets what was read from it ────────────────────────────────

def _everything_kept(S):
    """Every place a quote could sit: the whole event log, the card, the brief, the answer cache."""
    import os
    from canongraph import answer_cache as AC
    s = S._store()
    text = "\n".join(str(r["payload"]) for r in s.query("SELECT payload FROM event_log"))
    d = RD._dir(S)
    for name in ("card.json", RD.BRIEF_FILE):
        p = d / name
        if p.exists():
            text += "\n" + p.read_text(encoding="utf-8")
    path = AC._path()
    if path and os.path.exists(path):
        import sqlite3
        conn = sqlite3.connect(path)
        text += "\n" + "\n".join(f"{r[0]} {r[1]}" for r in conn.execute("SELECT question, reply FROM answer"))
        conn.close()
    return text


def test_forgetting_a_document_forgets_what_was_read_from_it(S, monkeypatch):
    from canongraph import cards as C
    from tests.test_cards import CARD
    on(S, monkeypatch, [ANSWER, ANSWER, {"things": [{"name": "Ashby Vale plant", "about": "The plant.",
                                                     "in": [{"doc": "playbook.txt",
                                                             "quote": "the plant at Ashby Vale stays with the seller"}]}]},
                        CARD])
    RD.run(S)
    before = _everything_kept(S)
    assert "Ashby Vale" in before and "for up to 12 months" in before
    assert any("playbook.txt" in r["docs"] for r in RD.current(S)["relations"])
    S.redact("playbook.txt")
    after = _everything_kept(S)
    for phrase in ("Ashby Vale", "for up to 12 months", "keep supplying"):
        assert phrase not in after, phrase                       # nothing the document said is left
    assert not any("playbook.txt" in r["docs"] for r in RD.current(S)["relations"])
    assert RD.current(S)["conflicts"] == []
    card = C.own(S) or {}
    assert all(f.get("doc") != "playbook.txt" for f in (card.get("figures") or []) + (card.get("decisions") or []))
    assert "The supply term is 18 months" in after               # the other document's quotes stay
