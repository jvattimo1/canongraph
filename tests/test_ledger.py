"""cg64 project ledger: event kinds, fold (replay == incremental), supersession, edit / undo, gates,
budget, consolidation determinism, calibration, privacy (redaction reaches the ledger), the session
anchor and shared lessons. Fictional data only (Harbor Freight, Northwind, Aster Clinics)."""
import json
import os
import random

import pytest

from canongraph.backends.sqlite_log_store import SqliteLogStore
from canongraph.ledger import calibration as CAL
from canongraph.ledger import consolidate as CO
from canongraph.ledger import events as EV
from canongraph.ledger import fold as F
from canongraph.ledger import render as R
from canongraph.ledger import service as SV
from canongraph.ledger import session as SE
from canongraph.slim import _resolve_doc


@pytest.fixture()
def lstore(tmp_path):
    s = SqliteLogStore(str(tmp_path / "log.sqlite"))
    s.init_schema()
    yield s
    s.close()


def add_doc(s, doc_id, text):
    from canongraph.vault.documents import version_events
    evs, _chunks = version_events(doc_id, text, len(s.document_versions(doc_id)) + 1)
    s.append_events([{"kind": "document", "source": doc_id,
                      "payload": {"doc_id": doc_id, "text": text, "source": doc_id, "links": []}}] + evs)
    s.apply_incremental()


def ctx(s, **kw):
    clock = iter(f"2026-10-{d:02d}T09:00:00+00:00" for d in range(1, 29))
    base = dict(store=s, session="s-test", resolve_doc=lambda r: _resolve_doc(s, r),
                doc_version=lambda d: (s.document_versions(d) or [{}])[-1].get("document_version_id"),
                now=lambda: next(clock, "2026-10-28T09:00:00+00:00"))
    base.update(kw)
    return SV.Ctx(**base)


@pytest.fixture()
def room(lstore):
    store = lstore
    add_doc(store, "harbor-q3.pdf", "Harbor Freight Q3 pack. Renewal churn was 14% in Q3. "
                                    "Northwind renewed at 9,876 $k.")
    add_doc(store, "harbor-q4.xlsx", "Q4 figures. Churn 17% at renewal. Downtime rose at two depots.")
    return store


def ok(res):
    assert res[0], res[1]
    return res[2].get("id")


# ── validators ──────────────────────────────────────────────────────────────────────────────

def base(**kw):
    p = {"op_id": "o1", "actor": "assistant", "at": "2026-10-01T00:00:00+00:00"}
    p.update(kw)
    return p


@pytest.mark.parametrize("kind,payload", [
    (EV.ENTRY, base(entry_id="c1a2b3", type="conclusion", text="x", cites=[])),           # uncited conclusion
    (EV.ENTRY, base(entry_id="c1a2b3", type="conclusion", text="x", cites=[{"session": "s"}])),
    (EV.ENTRY, base(entry_id="d1a2b3", type="conclusion", text="x", cites=[{"user": True, "session": "s"}])),
    (EV.ENTRY, base(entry_id="p1a2b3", type="prediction", text="x", cites=[])),            # no p
    (EV.ENTRY, base(entry_id="p1a2b3", type="prediction", text="x", p=1.5)),
    (EV.ENTRY, base(entry_id="u1a2b3", type="preference", text="x", origin="model")),     # model, uncited
    (EV.ENTRY, base(entry_id="u1a2b3", type="preference", text="x", version_of="u9a9a9")),
    (EV.EVIDENCE, base(hyp_id="h1a2b3", evidence_id="e1a2b3", direction="for", text="x", cites=[])),
    (EV.STATUS, base(hyp_id="h1a2b3", status="supported", reason="x", evidence_ids=[])),
    (EV.RESOLVED, base(pred_id="p1a2b3", outcome=1, cites=[])),
    (EV.RESOLVED, base(pred_id="p1a2b3", outcome=True, cites=[{"user": True, "session": "s"}])),
    (EV.CLOSED, base(entry_id="c1a2b3", how="merged", reason="dup")),                     # merge w/o into
    (EV.SETTING, base(share_lessons="yes")),
    (EV.UNDONE, base()),
])
def test_validators_refuse_malformed_payloads(lstore, kind, payload):
    with pytest.raises(ValueError):
        lstore.append_events([{"kind": kind, "payload": payload}])


def test_kinds_are_registered_read_off_the_log():
    from canongraph.backends.kinds import KIND_REGISTRY
    for k in EV.LEDGER_KINDS:
        h = KIND_REGISTRY[k]
        assert not h.materializes and not h.is_marker and not h.forces_full_replay and h.apply is None


# ── a scripted history touching every kind ─────────────────────────────────────────────────

def history(s):
    c = ctx(s)
    concl = ok(SV.record(c, "conclusion", "Churn concentrates at renewal #renewal",
                         cite="harbor-q3.pdf · p.1", project="Harbor"))
    ok(SV.record(c, "conclusion", "Churn concentrates at renewal, worst at two depots #renewal",
                 about=concl, cite="harbor-q4.xlsx · Sheet1!B2"))
    q = ok(SV.record(c, "question", "When does Northwind's contract renew?", project="Harbor"))
    ok(SV.record(c, "answer", "Northwind renewed in Q3", about=q, cite="harbor-q3.pdf"))
    h = ok(SV.record(c, "hypothesis", "Depot downtime drives churn", project="Harbor", p=0.55))
    ok(SV.record(c, "for", "Churn rose where downtime rose", about=h, cite="harbor-q4.xlsx"))
    ok(SV.record(c, "against", "Q3 churn was high before downtime rose", about=h, cite="harbor-q3.pdf"))
    ok(SV.record(c, "verdict", "supported: downtime explains the Q4 rise", about=h, p=0.7))
    pr = ok(SV.record(c, "prediction", "Northwind renews next year #renewal", project="Harbor",
                      p=0.8, by="2027-Q1"))
    ok(SV.record(c, "prediction", "Northwind renews next year #renewal", about=pr, p=0.7, by="2027-Q1"))
    ok(SV.record(c, "outcome", "no — it moved to a rival", about=pr, cite="harbor-q4.xlsx"))
    u = ok(SV.record(c, "preference", "Keep money in $k as the documents do"))
    ok(SV.record(c, "lesson", "Test management's explanation against the KPI tables first"))
    ok(SV.record(c, "drop", "superseded by the agreement", about=u))
    ok(SV.set_share(c, True))
    d = ok(SV.record(c, "decision", "Focus the Q1 review on the two depots", project="Harbor"))
    ok(SV.record(c, "undo", "", about=d))
    return c


def test_replay_equals_incremental_at_every_split_for_every_kind(room):
    history(room)
    evs = F.read_events(room)
    kinds = {k for _e, k, _p in evs}
    assert kinds == set(EV.LEDGER_KINDS), kinds          # the script covers every kind
    full = F.fold_events(evs).snapshot()
    undo_at = min(i for i, (_e, k, _p) in enumerate(evs) if k == EV.UNDONE)
    for k in range(len(evs) + 1):
        a, b = evs[:k], evs[k:]
        inc = F.fold_events(a)
        if any(kk == EV.UNDONE for _e, kk, _p in b):
            continue                                     # an undo reaches back: refold (tested below)
        inc.apply(b)
        assert inc.snapshot() == full, f"split at {k}"
    assert undo_at < len(evs)


def test_current_is_incremental_on_appends_and_refolds_on_undo(room, monkeypatch):
    c = ctx(room)
    calls = {"full": 0}
    real = F.fold_events

    def counting(evs):
        calls["full"] += 1
        return real(evs)
    monkeypatch.setattr(F, "fold_events", counting)
    ok(SV.record(c, "decision", "Review the Harbor depots first", project="Harbor"))
    F.current(room)
    n0 = calls["full"]
    for i in range(5):
        ok(SV.record(c, "question", f"Open item {i} for Harbor", project="Harbor"))
        F.current(room)
    assert calls["full"] == n0                            # appends: incremental, no refold
    ok(SV.undo(c, None))
    led = F.current(room)
    assert calls["full"] == n0 + 1                        # an undo: refold
    monkeypatch.setattr(F, "fold_events", real)
    assert led.snapshot() == F.fold_events(F.read_events(room)).snapshot()


def test_rebuild_from_log_leaves_the_ledger_unchanged(room):
    history(room)
    before = F.fold_events(F.read_events(room)).snapshot()
    room.replay()
    assert F.fold_events(F.read_events(room)).snapshot() == before
    assert F.current(room).snapshot() == before


def test_fold_is_deterministic_across_shuffled_appends_of_the_same_log(room, tmp_path):
    history(room)
    evs = F.read_events(room)
    other = SqliteLogStore(str(tmp_path / "copy.sqlite"))
    other.init_schema()
    other.append_events([{"kind": k, "payload": p} for _e, k, p in evs], canonicalize=False)
    a = F.fold_events(evs).snapshot()
    b = F.fold_events(F.read_events(other)).snapshot()
    # event ids differ between logs; everything else is identical
    def no_ids(x):
        if isinstance(x, dict):
            return {k: no_ids(v) for k, v in x.items() if k not in ("event_id", "first_event", "last_event",
                                                                   "last_event_id")}
        if isinstance(x, list):
            return [no_ids(v) for v in x]
        return x
    assert no_ids(a) == no_ids(b)
    other.close()


# ── supersession, edit, undo ────────────────────────────────────────────────────────────────

def test_supersession_keeps_history_and_answers_questions(room):
    history(room)
    led = F.current(room)
    concl = next(e for e in led.entries.values() if e["type"] == "conclusion" and e["supersedes"] is None
                 and len(e["versions"]) == 2)
    assert [v["v"] for v in concl["versions"]] == [1, 2]
    assert "Churn concentrates at renewal #renewal" == concl["versions"][0]["text"]
    q = next(e for e in led.entries.values() if e["type"] == "question")
    assert q["status"] == "superseded" and led.entries[q["superseded_by"]]["type"] == "conclusion"
    text = R.render(led, memory="m")
    assert "When does Northwind" not in text and "(answers " in text
    assert "When does Northwind" in R.render_line(led, q["id"])        # history kept


def test_revising_a_replaced_line_is_refused_with_the_line_that_replaced_it(room):
    c = ctx(room)
    q = ok(SV.record(c, "question", "Who reviews Harbor memos?", project="Harbor"))
    a = ok(SV.record(c, "answer", "Dana Kline reviews them", about=q, cite="user"))
    res = SV.record(c, "question", "Who reviews Harbor memos now?", about=q)
    assert not res[0] and a in res[1]
    res = SV.record(c, "hypothesis", "Dana decides", about=a)
    assert not res[0] and "cannot replace" in res[1]


def test_edit_is_a_version_and_undo_restores_then_redo(room):
    c = ctx(room)
    d = ok(SV.record(c, "decision", "Review depots in Q1", project="Harbor"))
    ok(SV.record(c, "decision", "Review depots in Q2", about=d))
    assert F.current(room).head(d)["text"] == "Review depots in Q2"
    res = SV.undo(c, d)
    assert res[0]
    assert F.current(room).head(d)["text"] == "Review depots in Q1"
    # undo the undo: the edit is back
    evs = F.read_events(room)
    undo_op = [p for _e, k, p in evs if k == EV.UNDONE][-1]["op_id"]
    SV._append(c, EV.UNDONE, {"target_op": undo_op})
    assert F.current(room).head(d)["text"] == "Review depots in Q2"


def test_exact_restatement_is_idempotent(room):
    c = ctx(room)
    a = ok(SV.record(c, "conclusion", "Churn is 17% at renewal", cite="harbor-q4.xlsx"))
    n = len(F.read_events(room))
    res = SV.record(c, "conclusion", "churn is 17% at renewal", cite="harbor-q4.xlsx")
    assert res[0] and res[2]["deduped"] and res[2]["id"] == a
    assert len(F.read_events(room)) == n


# ── gates ──────────────────────────────────────────────────────────────────────────────────

def test_gates_citations_and_evidence(room):
    c = ctx(room)
    assert not SV.record(c, "conclusion", "Churn is high")[0]                     # uncited
    assert "no document" in SV.record(c, "conclusion", "Churn is high", cite="ghost.pdf · p.2")[1]
    h = ok(SV.record(c, "hypothesis", "Pricing drives churn", project="Harbor"))
    r = SV.record(c, "verdict", "supported: obviously", about=h)
    assert not r[0] and "never" in r[1]
    assert not SV.record(c, "for", "It does", about=h)[0]                         # uncited evidence
    ok(SV.record(c, "against", "Churners saw no price rise", about=h, cite="harbor-q3.pdf"))
    assert not SV.record(c, "verdict", "supported: hmm", about=h)[0]              # evidence is against
    ok(SV.record(c, "verdict", "refuted: no price rise among churners", about=h))
    p = ok(SV.record(c, "prediction", "Churn falls in Q1", p=0.4, by="2027-Q1"))
    assert not SV.record(c, "outcome", "yes", about=p)[0]                         # uncited outcome
    assert not SV.record(c, "outcome", "maybe", about=p, cite="harbor-q4.xlsx")[0]
    assert not SV.record(c, "prediction", "No probability given")[0]


def test_fold_ignores_a_raw_verdict_without_evidence_and_an_uncited_model_line(room):
    room.append_events([
        {"kind": EV.ENTRY, "payload": base(op_id="oa", entry_id="h0a0a0", type="hypothesis",
                                           text="Weather drives churn", cites=[{"session": "s"}])},
        {"kind": EV.EVIDENCE, "payload": base(op_id="ob", hyp_id="h0a0a0", evidence_id="e0a0a0",
                                              direction="against", text="no link",
                                              cites=[{"doc_id": "harbor-q3.pdf"}])},
        # the validator accepts the shape (an evidence id is named) but the evidence is AGAINST
        {"kind": EV.STATUS, "payload": base(op_id="oc", hyp_id="h0a0a0", status="supported",
                                            reason="raw", evidence_ids=["e0a0a0"])}])
    led = F.current(room)
    assert led.entries["h0a0a0"]["hyp_status"] == "open"
    assert any("without recorded evidence" in i["why"] for i in led.ignored)


# ── budget ─────────────────────────────────────────────────────────────────────────────────

def test_render_enforces_the_budget_and_collapses_projects(room, monkeypatch):
    c = ctx(room)
    for pj in range(8):
        for i in range(30):
            ok(SV.record(c, "decision", f"Project {pj} decision number {i}: " + "detail " * 30,
                         project=f"P{pj}"))
    for i in range(10):
        ok(SV.record(c, "lesson", f"Lesson {i}: check the tables before the narrative " + "x" * 50))
    led = F.current(room)
    text = R.render(led, memory="m", since="2 new documents.")
    assert len(text) <= R.DEFAULT_CAP
    assert text.count("\n") + 1 <= R.MAX_LINES
    assert "How we work" in text and "Since the last session" in text
    assert 'read(doc="@ledger", at="P0")' in text                         # collapsed to a summary line
    monkeypatch.setenv("CG_SLIM_LEDGER_CHARS", "2000")
    small = R.render(led, memory="m")
    assert len(small) <= 2000 and small.startswith("PROJECT LEDGER")
    brief = R.render_brief(led, memory="m", cap=2800)
    assert len(brief) <= 2800 and "@ledger" in brief
    full_p = R.render_project(led, "P3")
    assert full_p.startswith("== P3") and len(full_p) <= R.DEFAULT_CAP


def test_render_is_deterministic(room):
    history(room)
    led = F.current(room)
    fl = CO.flags(room, led, today=__import__("datetime").date(2026, 10, 24))
    assert R.render(led, memory="m", flags=fl) == R.render(F.current(room), memory="m", flags=fl)


# ── consolidation ──────────────────────────────────────────────────────────────────────────

def test_consolidation_merges_duplicates_deterministically_and_flags_contradictions(room):
    c = ctx(room)
    a = ok(SV.record(c, "conclusion", "Renewal churn at Harbor depots was 17% in Q4 per the KPI pack",
                     cite="harbor-q4.xlsx", project="Harbor"))
    # a restatement: only articles and punctuation differ -> merged
    b = ok(SV.record(c, "conclusion", "Renewal churn at the Harbor depots was 17% in Q4, per the KPI pack.",
                     cite="harbor-q3.pdf", project="Harbor"))
    # one extra word: near, never merged — flagged "may restate"
    m = ok(SV.record(c, "conclusion", "Renewal churn at Harbor depots was clearly 17% in Q4 per the KPI pack",
                     cite="harbor-q3.pdf", project="Harbor"))
    x = ok(SV.record(c, "conclusion", "Renewal churn at Harbor depots was 14% in Q4 per the KPI pack",
                     cite="harbor-q3.pdf", project="Harbor"))
    led = F.current(room)
    p1, p2 = CO.plan(led), CO.plan(F.current(room))
    assert p1 == p2
    assert p1["merge"] == [(b, a)] and p1["contradict"] == [(a, x), (m, x)] and p1["maybe_dup"] == [(a, m)]
    cc = ctx(room, actor="consolidation", origin="consolidation")
    res = CO.run(cc)
    assert res["merged"] == [b]
    led = F.current(room)
    assert led.entries[b]["status"] == "merged" and led.entries[a]["merged_from"] == [b]
    assert led.entries[m]["status"] == "active"
    assert CO.plan(led)["merge"] == []                                     # a fixed point
    line = R.line(led, led.entries[a])
    assert "harbor-q4.xlsx" in line and "harbor-q3.pdf" in line            # cites unioned
    fl = CO.flags(room, led)
    assert any("may contradict" in f for f in fl[x])
    assert any("may restate" in f for f in fl[m])
    assert SV.undo(cc, b)[0] and F.current(room).entries[b]["status"] == "active"


def test_flags_newer_version_new_documents_and_past_due(room):
    import datetime
    c = ctx(room)
    a = ok(SV.record(c, "conclusion", "Churn was 14% in Q3", project="Harbor",
                     cite='harbor-q3.pdf · p.1 · "Renewal churn was 14% in Q3"'))
    h = ok(SV.record(c, "hypothesis", "Downtime drives churn", project="Harbor"))
    p = ok(SV.record(c, "prediction", "Churn tops 20% in Q1", project="Harbor", p=0.3, by="2026-Q1"))
    add_doc(room, "harbor-q3.pdf", "Harbor Freight Q3 pack, restated. Churn was revised.")
    led = F.current(room)
    fl = CO.flags(room, led, today=datetime.date(2026, 10, 24))
    assert any("newer version" in f for f in fl[a])
    assert any("quoted passage is no longer" in f for f in fl[a])
    assert any("arrived since" in f for f in fl[h])
    assert any("past its date" in f for f in fl[p])


# ── calibration ────────────────────────────────────────────────────────────────────────────

def test_calibration_scores_the_forecast_in_force_and_names_overconfidence(room):
    c = ctx(room)
    rows = [(0.9, 0, "renewal"), (0.8, 0, "renewal"), (0.85, 1, "renewal"), (0.9, 0, "renewal"),
            (0.3, 0, "pricing"), (0.2, 0, "pricing")]
    for i, (p, o, tag) in enumerate(rows):
        pid = ok(SV.record(c, "prediction", f"Event {i} #{tag}", p=0.5, project="Harbor"))
        ok(SV.record(c, "prediction", f"Event {i} revised #{tag}", about=pid, p=p))
        ok(SV.record(c, "outcome", "yes" if o else "no", about=pid, cite="harbor-q4.xlsx"))
    s = CAL.summary(F.current(room).entries.values())
    a = s["all"]
    assert a["n"] == 6
    want = sum((p - o) ** 2 for p, o, _t in rows) / 6
    assert abs(a["brier"] - round(want, 4)) < 1e-9
    assert s["tags"]["renewal"]["verdict"] == "overconfident"
    assert "Overconfident on #renewal" in "\n".join(CAL.sentences(s))
    assert s["tags"]["pricing"]["verdict"] is None                         # n < 4: no verdict


# ── privacy ────────────────────────────────────────────────────────────────────────────────

def test_redaction_scrubs_the_ledger_and_keeps_links(room):
    c = ctx(room)
    q = ok(SV.record(c, "question", "What was Q3 churn?", project="Harbor"))
    a = ok(SV.record(c, "answer", "Q3 renewal churn was 14% (Northwind stayed)", about=q,
                     cite='harbor-q3.pdf · p.1 · "Renewal churn was 14%"'))
    h = ok(SV.record(c, "hypothesis", "Depot downtime drives churn", project="Harbor"))
    e = ok(SV.record(c, "for", "Northwind renewed at 9,876 $k despite downtime", about=h,
                     cite="harbor-q3.pdf"))
    keep = ok(SV.record(c, "conclusion", "Q4 churn was 17%", cite="harbor-q4.xlsx", project="Harbor"))
    room.redact_document("harbor-q3.pdf")
    raw = json.dumps([p for _e, _k, p in F.read_events(room)])
    assert "Northwind" not in raw and "14%" not in raw and "harbor-q3.pdf" not in raw
    led = F.current(room)
    assert led.entries[a]["versions"][-1]["redacted"] and led.entries[a]["versions"][-1]["text"] == ""
    assert led.entries[q]["status"] == "superseded"                        # the link survives
    assert led.entries[h]["evidence"][0]["redacted"]
    assert led.head(keep)["text"] == "Q4 churn was 17%"
    text = R.render(led, memory="m")
    assert "removed with a forgotten document" in text and "Northwind" not in text
    assert "Northwind" not in R.render_history(F.read_events(room))
    assert e


def test_redaction_plan_is_pure_and_scrubs_names_in_text():
    rows = [(1, EV.ENTRY, {"text": "per secret-memo.docx the fee is 61k", "cites": [{"session": "s"}]}),
            (2, EV.ENTRY, {"text": "unrelated", "cites": [{"doc_id": "other.pdf"}]}),
            (3, "document", {"text": "secret-memo.docx"})]
    plan = EV.redaction_plan("secret-memo.docx", rows)
    assert set(plan) == {1} and plan[1]["text"] == "" and plan[1]["redacted"]


# ── the session anchor, shared lessons ──────────────────────────────────────────────────────

def test_session_anchor_first_none_then_previous_start(tmp_path, monkeypatch):
    monkeypatch.delenv("CG_SESSION_ID", raising=False)
    SE.forget_anchors()
    root = str(tmp_path)
    assert SE.anchor(root, 10) is None
    assert SE.anchor(root, 99) is None                  # once per process
    SE.forget_anchors()
    assert SE.anchor(root, 10) is None                  # the hook's start: same session
    monkeypatch.setattr(SE, "SAME_SESSION_S", 0)        # later sessions, outside the window
    SE.forget_anchors()
    assert SE.anchor(root, 25) == 10
    SE.forget_anchors()
    assert SE.anchor(root, 40) == 25
    SE.forget_anchors()


def test_session_anchor_survives_appends_between_hook_and_server(tmp_path, monkeypatch):
    """cg65 I7: session 1 starts at head 10; session 2's hook starts at head 25, then the server's
    startup consolidation appends (head 27) before the server reads the ledger. The server is the
    SAME session: its 'since' still reaches back to session 1's start (10), not to the hook's (25)."""
    monkeypatch.delenv("CG_SESSION_ID", raising=False)
    root = str(tmp_path)
    SE.forget_anchors()
    assert SE.anchor(root, 10) is None                  # session 1
    monkeypatch.setattr(SE, "SAME_SESSION_S", 0)
    SE.forget_anchors()
    assert SE.anchor(root, 25) == 10                    # session 2: the hook
    monkeypatch.setattr(SE, "SAME_SESSION_S", 120)
    SE.forget_anchors()
    assert SE.anchor(root, 27) == 10                    # session 2: the server, after an append
    # the same client session id is the same session at any age
    monkeypatch.setenv("CG_SESSION_ID", "sess-harbor-7")
    monkeypatch.setattr(SE, "SAME_SESSION_S", 0)
    SE.forget_anchors()
    assert SE.anchor(root, 30) == 25                    # new session sess-harbor-7; session 2 began at 25
    SE.forget_anchors()
    assert SE.anchor(root, 44) == 25                    # its server, much later: same session
    SE.forget_anchors()


def test_read_only_session_writes_no_anchor(tmp_path, monkeypatch):
    """cg65 Minor 3: a read under CG_READ_ONLY=1 leaves ledger-session.json alone."""
    monkeypatch.setenv("CG_READ_ONLY", "1")
    SE.forget_anchors()
    assert SE.anchor(str(tmp_path), 10) is None
    assert not (tmp_path / "ledger-session.json").exists()
    SE.forget_anchors()


def test_shared_lessons_need_both_memories_to_opt_in(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    from canongraph import profile as P
    for name in ("harbor", "aster"):
        P.create_profile(name)
    stores = {}
    for name in ("harbor", "aster"):
        r = P.resolve_read_profile(name)
        s = SqliteLogStore(os.path.join(r.data_dir, "log.sqlite"))
        s.init_schema()
        stores[name] = s
    ca, cb = ctx(stores["harbor"]), ctx(stores["aster"])
    ok(SV.record(cb, "lesson", "Reviewer wants risk bands, not point estimates"))
    led_a = F.current(stores["harbor"])
    assert SE.shared_lessons("harbor", led_a) == []                # neither shares
    ok(SV.set_share(ca, True))
    assert SE.shared_lessons("harbor", F.current(stores["harbor"])) == []   # aster does not share
    ok(SV.set_share(cb, True))
    got = SE.shared_lessons("harbor", F.current(stores["harbor"]))
    assert [(m, e["versions"][-1]["text"]) for m, e in got] == \
        [("aster", "Reviewer wants risk bands, not point estimates")]
    text = R.render(F.current(stores["harbor"]), memory="harbor", shared=got)
    assert '(from memory "aster")' in text
    ok(SV.set_share(cb, False))
    assert SE.shared_lessons("harbor", F.current(stores["harbor"])) == []
    for s in stores.values():
        s.close()


def test_random_histories_fold_the_same_incrementally(lstore):
    store = lstore
    add_doc(store, "aster-plan.docx", "Aster Clinics plan. Visits 1,200 per month.")
    rng = random.Random(7)
    c = ctx(store)
    ids = {"h": [], "p": [], "any": []}
    for i in range(60):
        r = rng.random()
        if r < 0.2:
            got = SV.record(c, "hypothesis", f"Hypothesis {i}", project=f"A{i % 3}", p=0.5)
            if got[0]:
                ids["h"].append(got[2]["id"])
        elif r < 0.35 and ids["h"]:
            SV.record(c, rng.choice(["for", "against"]), f"Evidence {i}", about=rng.choice(ids["h"]),
                      cite="aster-plan.docx")
        elif r < 0.45 and ids["h"]:
            SV.record(c, "verdict", rng.choice(["supported: x", "refuted: y", "open: z"]),
                      about=rng.choice(ids["h"]))
        elif r < 0.6:
            got = SV.record(c, "prediction", f"Forecast {i}", p=round(rng.random(), 2), by="2027-Q2")
            if got[0]:
                ids["p"].append(got[2]["id"])
        elif r < 0.7 and ids["p"]:
            SV.record(c, "outcome", rng.choice(["yes", "no"]), about=rng.choice(ids["p"]),
                      cite="aster-plan.docx")
        elif r < 0.85:
            got = SV.record(c, "decision", f"Decision {i}", project=f"A{i % 3}")
            if got[0]:
                ids["any"].append(got[2]["id"])
        elif ids["any"]:
            SV.record(c, rng.choice(["drop", "undo"]), "no longer holds", about=rng.choice(ids["any"]))
    evs = F.read_events(store)
    full = F.fold_events(evs).snapshot()
    last_undo = max([i for i, (_e, k, _p) in enumerate(evs) if k == EV.UNDONE] or [-1])
    for k in range(last_undo + 1, len(evs) + 1):
        inc = F.fold_events(evs[:k])
        inc.apply(evs[k:])
        assert inc.snapshot() == full


def test_labels_are_not_figures_no_false_merge_or_contradiction(room):
    c = ctx(room)
    a = ok(SV.record(c, "conclusion", "Depot 3 missed its renewal plan in the second quarter",
                     cite="harbor-q4.xlsx", project="Harbor"))
    b = ok(SV.record(c, "conclusion", "Depot 4 missed its renewal plan in the second quarter",
                     cite="harbor-q4.xlsx", project="Harbor"))
    p = CO.plan(F.current(room))
    assert p == {"merge": [], "contradict": [], "opposite": [], "reordered": [], "maybe_dup": []}, p
    assert a != b
