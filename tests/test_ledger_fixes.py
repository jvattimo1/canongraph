"""cg65: regression tests for the cg64 ledger review (C1-C2, I1-I8 and the fixed Minors), one per
finding, each on the review's concrete scenario. Fictional data only (Harbor Freight, Northwind,
Aster Clinics)."""
import datetime
import hashlib
import json

import pytest

from canongraph.backends.sqlite_log_store import SqliteLogStore
from canongraph.ledger import consolidate as CO
from canongraph.ledger import events as EV
from canongraph.ledger import fold as F
from canongraph.ledger import render as R
from canongraph.ledger import service as SV
from canongraph.slim import _resolve_doc


@pytest.fixture()
def room(tmp_path):
    s = SqliteLogStore(str(tmp_path / "log.sqlite"))
    s.init_schema()
    add_doc(s, "harbor-q3.pdf", "Harbor Freight Q3 pack. Renewal churn was 14% in Q3. "
                                "Northwind renewed at 9,876 $k.")
    add_doc(s, "harbor-q4.xlsx", "Q4 figures. Churn 17% at renewal. Downtime rose at two depots.")
    add_doc(s, "board-deck.pdf", "Board deck. Churn falls to 12% next year on the depot plan.")
    yield s
    s.close()


def add_doc(s, doc_id, text):
    from canongraph.vault.documents import version_events
    evs, _chunks = version_events(doc_id, text, len(s.document_versions(doc_id)) + 1)
    s.append_events([{"kind": "document", "source": doc_id,
                      "payload": {"doc_id": doc_id, "text": text, "source": doc_id, "links": []}}] + evs)
    s.apply_incremental()


def ctx(s, **kw):
    clock = iter(f"2026-10-{d:02d}T09:{m:02d}:00+00:00" for d in range(1, 29) for m in range(60))
    base = dict(store=s, session="s-test", resolve_doc=lambda r: _resolve_doc(s, r),
                doc_version=lambda d: (s.document_versions(d) or [{}])[-1].get("document_version_id"),
                now=lambda: next(clock, "2026-10-28T09:00:00+00:00"))
    base.update(kw)
    return SV.Ctx(**base)


def ok(res):
    assert res[0], res[1]
    return res[2].get("id")


def cons(s):
    return ctx(s, actor="consolidation", origin="consolidation")


def raw(s):
    return json.dumps([p for _e, _k, p in F.read_events(s)])


# ── C1: consolidation never merges opposite statements ───────────────────────────────────────

def test_c1_negation_and_reversed_order_are_never_merged(room):
    c = ctx(room)
    a = ok(SV.record(c, "conclusion", "Northwind will renew the Harbor contract at the next renewal",
                     cite="harbor-q3.pdf", project="Harbor"))
    b = ok(SV.record(c, "conclusion", "Northwind will not renew the Harbor contract at the next renewal",
                     cite="harbor-q4.xlsx", project="Harbor"))
    x = ok(SV.record(c, "conclusion", "Harbor outperforms Aster on renewal margin this year",
                     cite="harbor-q3.pdf", project="Harbor"))
    y = ok(SV.record(c, "conclusion", "Aster outperforms Harbor on renewal margin this year",
                     cite="harbor-q4.xlsx", project="Harbor"))
    p = CO.plan(F.current(room))
    assert p["merge"] == []
    assert (a, b) in p["opposite"] and (x, y) in p["reordered"]
    res = CO.run(cons(room))
    assert res["merged"] == []
    led = F.current(room)
    assert all(led.entries[i]["status"] == "active" for i in (a, b, x, y))
    fl = CO.flags(room, led)
    assert any("opposite polarity" in f for f in fl[b])
    assert any("different order" in f for f in fl[y])
    text = R.render(led, memory="m", flags=fl)
    assert "will not renew" in text and "Aster outperforms Harbor" in text


# ── C2: a cache that sees in-place rewrites without a rewrite counter (store.Store) ──────────

class _NoCounterStore:
    """A store like the server `store.Store`: no `log_signature`, a checksum the dialect computes."""

    def __init__(self, inner, checksum=True):
        self._inner, self._checksum = inner, checksum

    def query(self, sql, params=()):
        if sql == F._PG_CONTENT_KEY:
            if not self._checksum:
                raise RuntimeError("no md5 in this dialect")
            rows = self._inner.query(
                "SELECT payload FROM event_log WHERE kind IN (" + ",".join("%s" for _ in params)
                + ") ORDER BY event_id", params)
            h = hashlib.md5(",".join(hashlib.md5(json.dumps(json.loads(r["payload"]) if isinstance(
                r["payload"], str) else r["payload"], sort_keys=True).encode()).hexdigest()
                for r in rows).encode()).hexdigest()
            return [{"k": h}]
        return self._inner.query(sql, params)

    def __getattr__(self, name):
        if name == "log_signature":
            raise AttributeError(name)
        return getattr(self._inner, name)


def _rewrite_behind_the_cache(store, doc_id):
    """Another process scrubs the ledger in place: no marker, no counter, no in-process hook."""
    plan = EV.redaction_plan(doc_id, F.read_events(store))
    with store._lock:
        for eid, payload in plan.items():
            store._conn.execute("UPDATE event_log SET payload = ? WHERE event_id = ?",
                                (json.dumps(payload, sort_keys=True), eid))
        store._conn.commit()
    return plan


@pytest.mark.parametrize("checksum", [True, False])
def test_c2_cache_sees_an_in_place_scrub_without_a_rewrite_counter(room, checksum):
    c = ctx(room)
    a = ok(SV.record(c, "conclusion", "Churn falls to 12% next year per the board", cite="board-deck.pdf",
                     project="Harbor"))
    pg = _NoCounterStore(room, checksum=checksum)
    assert F.current(pg).head(a)["text"].startswith("Churn falls")
    assert F.current(pg).head(a)["text"].startswith("Churn falls")     # (cached when it can be)
    assert _rewrite_behind_the_cache(room, "board-deck.pdf")
    led = F.current(pg)
    assert led.head(a)["text"] == "" and led.head(a)["redacted"]
    # the next append goes incremental from a CLEAN fold, not the stale one
    ok(SV.record(ctx(pg), "question", "What does Q1 show?", project="Harbor"))
    assert "12%" not in json.dumps(F.current(pg).snapshot())


def test_c2_redact_and_rewrite_drop_the_in_process_cache(room):
    c = ctx(room)
    a = ok(SV.record(c, "conclusion", "Churn falls to 12% next year per the board", cite="board-deck.pdf"))
    F.current(room)
    assert room._cg_ledger_cache is not None
    room.redact_document("board-deck.pdf")
    assert room._cg_ledger_cache is None
    F.current(room)
    room.rewrite_payloads({})                                        # nothing to do: cache kept
    assert room._cg_ledger_cache is not None
    eid = F.read_events(room)[0][0]
    p = dict(F.read_events(room)[0][2], text="", redacted=True)
    room.rewrite_payloads({eid: p})
    assert room._cg_ledger_cache is None
    assert F.current(room).head(a)["text"] == ""


# ── I1: a full fold never reads past its signature ───────────────────────────────────────────

def test_i1_append_between_signature_and_read_is_not_applied_twice(room, monkeypatch):
    c = ctx(room)
    d = ok(SV.record(c, "decision", "Review depots in Q1", project="Harbor"))
    real = F._sig
    state = {"armed": True}

    def racing(store):
        sig = real(store)
        if state["armed"]:
            state["armed"] = False
            # another writer lands a new version between the signature and the read
            room.append_events([{"kind": EV.ENTRY, "payload": {
                "op_id": "orace1", "actor": "user", "at": "2026-10-20T00:00:00+00:00",
                "entry_id": d, "version_of": d, "type": "decision", "text": "Review depots in Q2",
                "cites": [{"session": "s"}]}}])
        return sig
    room._cg_ledger_cache = None
    monkeypatch.setattr(F, "_sig", racing)
    F.current(room)
    monkeypatch.setattr(F, "_sig", real)
    led = F.current(room)
    assert [v["text"] for v in led.entries[d]["versions"]] == ["Review depots in Q1", "Review depots in Q2"]
    assert led.snapshot() == F.fold_events(F.read_events(room)).snapshot()


# ── I2: redaction reaches every event on the line, and the lines derived from it ─────────────

def test_i2_redaction_scrubs_uncited_verdicts_versions_and_derived_lines(room):
    c = ctx(room)
    h = ok(SV.record(c, "hypothesis", "Churn falls once the depot plan lands", project="Harbor"))
    ok(SV.record(c, "for", "The board expects churn to fall to 12%", about=h, cite="board-deck.pdf"))
    ok(SV.record(c, "verdict", "supported: the board deck shows churn falling to 12%", about=h))
    concl = ok(SV.record(c, "conclusion", "Board targets 12% churn", cite="board-deck.pdf · p.2",
                         project="Harbor"))
    # a v2 paraphrasing the deck, written without re-citing it
    ok(SV.record(c, "conclusion", "Board now targets 12% churn by Q4", about=concl, cite="user"))
    q = ok(SV.record(c, "question", "What churn does the board target? (per board-deck.pdf)",
                     project="Harbor"))
    # a decision that replaces that question with no source of its own beyond the session: lineage
    ans = ok(SV.record(c, "decision", "Plan around the 12% churn target", about=q))
    keep = ok(SV.record(c, "conclusion", "Q4 churn was 17%", cite="harbor-q4.xlsx", project="Harbor"))
    room.redact_document("board-deck.pdf")
    blob = raw(room)
    assert "12%" not in blob and "board deck" not in blob.casefold() and "board-deck.pdf" not in blob
    led = F.current(room)
    assert all(v["text"] == "" for v in led.entries[concl]["versions"])
    assert all(s_["reason"] == "" for s_ in led.entries[h]["status_history"])
    assert led.head(ans)["text"] == ""                            # derived from the scrubbed question
    assert led.head(keep)["text"] == "Q4 churn was 17%"           # an unrelated line is untouched
    assert led.entries[q]["status"] == "superseded"               # links kept


def test_i2_a_replacement_with_its_own_source_is_kept(room):
    c = ctx(room)
    concl = ok(SV.record(c, "conclusion", "Board targets 12% churn", cite="board-deck.pdf"))
    x = ok(SV.record(c, "correction", "Churn target is in the Q4 pack, 17% today", about=concl,
                     cite="harbor-q4.xlsx"))
    room.redact_document("board-deck.pdf")
    led = F.current(room)
    assert led.head(concl)["text"] == "" and led.head(x)["text"].startswith("Churn target")


def test_i2_purge_by_source_document_reaches_the_whole_line():
    rows = [(1, EV.ENTRY, {"entry_id": "h1a2b3", "type": "hypothesis", "text": "Depots drive churn",
                           "cites": [{"session": "s"}], "_prov": {"actor": "a"}}),
            (2, EV.EVIDENCE, {"hyp_id": "h1a2b3", "evidence_id": "e1a2b3", "direction": "for",
                              "text": "deck says 12%", "cites": [{"doc_id": "deck.pdf"}]}),
            (3, EV.STATUS, {"hyp_id": "h1a2b3", "status": "supported", "reason": "deck: 12%",
                            "evidence_ids": ["e1a2b3"]})]
    plan = EV.purge_plan({"source_doc_id": "deck.pdf"}, rows)
    assert set(plan) == {1, 2, 3} and all(p["redacted"] for p in plan.values())


# ── I3: an undone merge stays undone ─────────────────────────────────────────────────────────

def test_i3_undoing_a_merge_sticks_across_the_next_consolidation_and_redo_restores_it(room):
    c = ctx(room)
    a = ok(SV.record(c, "conclusion", "Renewal churn at Harbor was 17% in Q4", cite="harbor-q4.xlsx",
                     project="Harbor"))
    b = ok(SV.record(c, "conclusion", "Renewal churn at the Harbor was 17% in Q4.", cite="harbor-q3.pdf",
                     project="Harbor"))
    assert CO.run(cons(room))["merged"] == [b]
    ok(SV.undo(ctx(room, actor="user"), b))
    assert F.current(room).entries[b]["status"] == "active"
    assert CO.run(cons(room))["merged"] == []                     # the next session start
    led = F.current(room)
    assert led.entries[b]["status"] == "active"
    assert any("may restate" in f for f in CO.flags(room, led)[b])
    ok(SV.redo(ctx(room, actor="user"), b))                       # the person changes their mind
    assert F.current(room).entries[b]["status"] == "merged"


# ── I4: redo is reachable ────────────────────────────────────────────────────────────────────

def test_i4_redo_restores_a_mistaken_undo_and_a_second_undo_still_works(room):
    c = ctx(room)
    d = ok(SV.record(c, "decision", "Review depots in Q1", project="Harbor"))
    ok(SV.record(c, "decision", "Review depots in Q2", about=d))
    ok(SV.record(c, "undo", "", about=d))
    assert F.current(room).head(d)["text"] == "Review depots in Q1"
    res = SV.record(c, "redo", "", about=d)
    assert res[0], res[1]
    assert F.current(room).head(d)["text"] == "Review depots in Q2"
    assert not SV.record(c, "redo", "", about=d)[0]               # nothing left to redo
    ok(SV.record(c, "undo", "", about=d))
    assert F.current(room).head(d)["text"] == "Review depots in Q1"


# ── I5: the idempotence check never swallows a revision or an answer ─────────────────────────

def test_i5_revisions_with_new_cites_p_or_by_are_written(room):
    c = ctx(room)
    d = ok(SV.record(c, "conclusion", "Churn is 17% at renewal", cite="harbor-q4.xlsx", project="Harbor"))
    res = SV.record(c, "conclusion", "Churn is 17% at renewal", about=d, cite="harbor-q3.pdf")
    assert res[0] and not res[2].get("deduped")
    assert {x.get("doc_id") for x in F.current(room).head(d)["cites"]} == {"harbor-q3.pdf", "harbor-q4.xlsx"}
    h = ok(SV.record(c, "hypothesis", "Downtime drives churn", project="Harbor", p=0.5))
    res = SV.record(c, "hypothesis", "Downtime drives churn", about=h, p=0.8)
    assert res[0] and not res[2].get("deduped") and F.current(room).head(h)["confidence"] == 0.8
    pr = ok(SV.record(c, "prediction", "Northwind renews", project="Harbor", p=0.7, by="2027-Q1"))
    res = SV.record(c, "prediction", "Northwind renews", about=pr, p=0.7, by="2027-Q2")
    assert res[0] and not res[2].get("deduped") and F.current(room).head(pr)["by"] == "2027-Q2"
    assert SV.record(c, "prediction", "Northwind renews", about=pr, p=0.7, by="2027-Q2")[2]["deduped"]


def test_i5_an_answer_equal_to_a_conclusion_still_closes_the_question(room):
    c = ctx(room)
    ok(SV.record(c, "conclusion", "Northwind renewed in Q3", cite="harbor-q3.pdf", project="Harbor"))
    q = ok(SV.record(c, "question", "Did Northwind renew?", project="Harbor"))
    ans = ok(SV.record(c, "answer", "Northwind renewed in Q3", about=q, cite="harbor-q3.pdf"))
    led = F.current(room)
    assert led.entries[q]["status"] == "superseded" and led.entries[q]["superseded_by"] == ans


def test_i5_same_words_with_another_probability_is_not_reported_as_saved(room):
    c = ctx(room)
    pr = ok(SV.record(c, "prediction", "Aster opens a third clinic", p=0.4, by="2027"))
    res = SV.record(c, "prediction", "Aster opens a third clinic", p=0.6, by="2027")
    assert not res[0] and pr in res[1] and "about=" in res[1]
    assert F.current(room).head(pr)["p"] == 0.4


# ── I6: budget truncation is visible ─────────────────────────────────────────────────────────

def test_i6_how_we_work_and_projects_are_never_dropped_silently(room, monkeypatch):
    c = ctx(room)
    for i in range(40):
        ok(SV.record(c, "correction" if i % 2 else "lesson",
                     f"Rule {i}: figures in $k as the documents give them, item {i} " + "x" * 60))
    for pj in range(8):
        for i in range(12):
            ok(SV.record(c, "decision", f"Project {pj} decision {i}: " + "detail " * 25, project=f"P{pj}"))
    led = F.current(room)
    text = R.render(led, memory="m", cap=4000)
    assert len(text) <= 4000
    assert 'read(doc="@ledger", at="how")' in text and "more — " in text
    shown = sum(1 for pj in range(8) if f"== P{pj} " in text)
    counted = 0
    if "more project(s)" in text:
        counted = int(text.split("more project(s)")[0].rsplit("+", 1)[1])
    assert shown + counted == 8
    full = R.render_how(led, cap=100000)
    assert "Rule 0:" in full and "Rule 39:" in full
    assert all(f"P{pj}" in R.render_projects(led) for pj in range(8))
    tiny = R.render(led, memory="m", cap=1500)
    assert len(tiny) <= 1500 and ("more project(s)" in tiny or all(f"P{pj}" in tiny for pj in range(8)))


def test_i6_brief_says_how_many_lines_it_left_out(room):
    c = ctx(room)
    for i in range(15):
        ok(SV.record(c, "lesson", f"Lesson {i}: test the narrative against the KPI tables"))
    brief = R.render_brief(F.current(room), memory="m")
    assert '+3 more — read(doc="@ledger", at="how")' in brief


# ── I8: a revision keeps the sources the line rested on ──────────────────────────────────────

def test_i8_revision_without_cite_keeps_document_citations_and_their_flags(room):
    c = ctx(room)
    d = ok(SV.record(c, "decision", "Price the Harbor renewal off the Q4 churn",
                     cite="harbor-q4.xlsx · Sheet1!B2", project="Harbor"))
    ok(SV.record(c, "decision", "Price the Harbor renewal off Q4 churn, depot by depot", about=d))
    head = F.current(room).head(d)
    assert [x.get("doc_id") for x in head["cites"]] == ["harbor-q4.xlsx"]
    assert "harbor-q4.xlsx · Sheet1!B2" in R.line(F.current(room), F.current(room).entries[d])
    add_doc(room, "harbor-q4.xlsx", "Q4 figures, restated. Churn 18% at renewal.")
    fl = CO.flags(room, F.current(room), today=datetime.date(2026, 10, 24))
    assert any("newer version" in f for f in fl[d])
    # the CLI's `ledger edit <conclusion> <text>` without --cite is no longer refused
    k = ok(SV.record(c, "conclusion", "Churn is 17% at renewal", cite="harbor-q4.xlsx"))
    res = SV.add_line(c, "conclusion", "Churn is 17% at renewal in Q4", about=k, cite=None)
    assert res[0], res[1]


# ── Minors fixed ─────────────────────────────────────────────────────────────────────────────

def test_minor1_second_close_of_a_line_is_ignored(room):
    c = ctx(room)
    a = ok(SV.record(c, "conclusion", "Q4 churn was 17%", cite="harbor-q4.xlsx"))
    b = ok(SV.record(c, "conclusion", "The Q4 churn was 17%", cite="harbor-q3.pdf"))
    plan = CO.plan(F.current(room))
    cc = cons(room)
    for _ in range(2):                         # the CLI and the server both apply the same plan
        SV._append(cc, EV.CLOSED, {"entry_id": b, "how": "merged", "into": a,
                                   "reason": f"restates [{a}]", "origin": "consolidation"})
    led = F.current(room)
    assert plan["merge"] == [(b, a)] and led.entries[a]["merged_from"] == [b]
    assert any("already merged" in i["why"] for i in led.ignored)


def test_minor4_reopened_merged_line_leaves_the_survivor(room):
    c = ctx(room)
    a = ok(SV.record(c, "conclusion", "Q4 churn was 17%", cite="harbor-q4.xlsx"))
    b = ok(SV.record(c, "conclusion", "The Q4 churn was 17%", cite="harbor-q3.pdf"))
    cc = cons(room)
    SV._append(cc, EV.CLOSED, {"entry_id": b, "how": "merged", "into": a, "reason": f"restates [{a}]",
                               "origin": "consolidation"})
    assert F.current(room).entries[a]["merged_from"] == [b]
    room.append_events([{"kind": EV.ENTRY, "payload": {
        "op_id": "oreopen", "actor": "user", "at": "2026-10-21T00:00:00+00:00", "entry_id": b,
        "version_of": b, "type": "conclusion", "text": "Q4 churn was 17% excluding depots",
        "cites": [{"doc_id": "harbor-q3.pdf"}]}}])
    led = F.current(room)
    assert led.entries[b]["status"] == "active" and led.entries[a]["merged_from"] == []


def test_minor5_the_latest_resolved_forecasts_are_shown_with_a_count(room):
    c = ctx(room)
    ids = []
    for i in range(5):
        pid = ok(SV.record(c, "prediction", f"Forecast {i} for Harbor", project="Harbor", p=0.5))
        ok(SV.record(c, "outcome", "yes", about=pid, cite="harbor-q4.xlsx"))
        ids.append(pid)
    text = R.render(F.current(room), memory="m")
    assert "Forecast 4" in text and "Forecast 0" not in text
    assert '+2 older resolved forecast(s) — read(doc="@ledger", at="Harbor")' in text
    assert "Forecast 0" in R.render_project(F.current(room), "Harbor")


def test_minor7_actor_purge_rescrubs_a_redacted_payload_that_still_cites():
    rows = [(1, EV.ENTRY, {"entry_id": "c1a2b3", "type": "conclusion", "text": "", "redacted": True,
                           "cites": [{"doc_id": "other.pdf", "loc": "p.2"}],
                           "_prov": {"actor": "bot"}})]
    plan = EV.purge_plan({"actor": "bot"}, rows)
    assert plan[1]["cites"] == []


def test_minor8_undo_on_a_survivor_takes_back_its_own_change_not_a_merge(room):
    c = ctx(room, actor="user")
    d = ok(SV.record(c, "decision", "Audit fuel costs", project="Harbor"))
    ok(SV.record(c, "decision", "Audit Harbor fuel costs", about=d))          # the person's edit
    e = ok(SV.record(c, "decision", "Audit the Harbor fuel costs", project="Harbor"))
    assert CO.run(cons(room))["merged"] == [e]                               # newest op on d's family
    res = SV.undo(c, d)
    assert res[0]
    led = F.current(room)
    assert led.head(d)["text"] == "Audit fuel costs"                          # the edit went back
    assert led.entries[e]["status"] == "merged"                               # the merge stays


def test_minor9_no_verdict_on_a_retired_hypothesis(room):
    c = ctx(room)
    h = ok(SV.record(c, "hypothesis", "Weather drives churn", project="Harbor"))
    ok(SV.record(c, "drop", "no longer relevant", about=h))
    res = SV.record(c, "verdict", "open: revisit", about=h)
    assert not res[0] and "retired" in res[1]


def test_minor10_a_quote_copied_from_the_mirror_is_not_flagged_stale(room):
    c = ctx(room)
    a = ok(SV.record(c, "conclusion", "Q4 churn was 17%", project="Harbor",
                     cite='harbor-q4.xlsx · B2 · "Churn | 17%"'))
    led = F.current(room)
    assert any("quoted passage" in f for f in CO.flags(room, led).get(a, []))
    fl = CO.flags(room, led, mirror_text=lambda d: "A | B\nChurn | 17%\n")
    assert not any("quoted passage" in f for f in fl.get(a, []))


def test_i5_restating_without_p_is_not_a_change(room):
    c = ctx(room)
    h = ok(SV.record(c, "hypothesis", "Downtime drives churn", project="Harbor", p=0.5))
    res = SV.record(c, "hypothesis", "Downtime drives churn", project="Harbor")
    assert res[0] and res[2]["deduped"] and res[2]["id"] == h
