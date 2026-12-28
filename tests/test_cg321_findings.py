"""cg321 - Findings: ONE list of things worth a look. Invented data (plants and trees); no model, no network."""
import json
import time

import pytest

from canongraph import findings, rereading, requestlist, slim
from canongraph.calls import callbrief, followup, summary
from canongraph.overview import factsheet, personal, text as ovtext, timeline, view as ovview
from tests.test_cg211_call_list import Sx  # noqa: F401
from tests.test_cg154_calls_to_sort import S  # noqa: F401
from tests.test_cg279_summaries_on import client  # noqa: F401
from tests.test_cg317_since_last import CALL2, FILLER, HB, ITEMS, LO, RF, call, write
from tests._calm_memory import calm_memory  # noqa: F401

ROOT = __import__("pathlib").Path(__file__).resolve().parent.parent


def _reading(monkeypatch, qs):
    monkeypatch.setattr(rereading, "load", lambda S_: {"questions": qs})


def _requests(monkeypatch, rows=None):
    rows = rows if rows is not None else [
        {"id": "dq|t1|4", "ref": "1.1", "request": "Provide the greenhouse lease", "status": "outstanding",
         "list": "Nursery requests.xlsx", "doc_id": "dq", "sheet": "Sheet1", "row": 4, "note": "", "category": "Legal"},
        {"id": "dq|t1|5", "ref": "1.2", "request": "Provide the insurance schedule", "status": "answered",
         "list": "Nursery requests.xlsx", "doc_id": "dq", "sheet": "Sheet1", "row": 5, "note": "", "category": "Legal"}]
    monkeypatch.setattr(requestlist, "view", lambda S_, fresh=False, persist=False: {"rows": rows, "as_of": "2026-03-05"})


def _one_source(monkeypatch):
    base = {"as_of": "2026-03-05T00:00:00Z", "one_source": {"p1": {"document": "Nursery CIM.pdf", "doc_id": "dcim"}},
            "sec": {"products": [{"items": [{"id": "p1", "name": "Fern kit"}, {"id": "p2", "name": "Moss tray"}]}]},
            "row_docs": {}, "plan": {}}
    monkeypatch.setattr(ovview, "saved", lambda S_: base)
    monkeypatch.setattr(factsheet, "enabled", lambda S_: True)


@pytest.fixture()
def seeded(Sx, monkeypatch):
    c1 = call(Sx, "Agreement markup", "2026-03-02", [HB, RF], FILLER + [(RF, 20, "Fine.")])
    write(Sx, c1, ITEMS, open_questions=[{"text": "Is the cap acceptable to the insurer?", "ts": "02:00"}])
    c2 = call(Sx, "Agreement follow-up", "2026-03-09", [HB, RF], CALL2)
    write(Sx, c2, [("Review the term sheet", RF, "01:10", None)], figures=[
        {"measure": "revenue", "value": "2.5 million", "period": "FY2025", "speaker": HB, "ts": "03:00",
         "documents_say": {"value": "2.1 million", "document": "Larch CIM.pdf"}}])
    _reading(monkeypatch, {
        "q1": {"id": "q1", "text": "Is the cap acceptable for the insurer", "open": True, "doc": c1, "where": "02:00",
               "at": 1773000000},
        "q2": {"id": "q2", "text": "Who waters the ferns at the weekend?", "open": True, "at": 1773000000}})
    _requests(monkeypatch)
    _one_source(monkeypatch)
    personal._write(Sx, {"action": "proposal", "pid": "pr1", "by": "Claude", "summary": "Add a tab for the nursery",
                         "op": {"type": "add_tab", "title": "Nursery"}, "doc_ids": []})
    findings.drop_cache(Sx)
    return Sx, c1, c2


def _by(res, kind, state="open"):
    return [i for i in res["items"] if i["kind"] == kind and i["state"] == state]


# ── every kind ───────────────────────────────────────────────────────────────────────────────

def test_every_kind_is_on_the_list_with_one_shape(seeded):
    Sx, c1, c2 = seeded
    res = findings.collect(Sx, today="2026-03-20")
    assert res["skipped"] == []
    for k in findings.KINDS:
        assert _by(res, k), k
    for it in res["items"]:
        assert set(it) >= {"id", "kind", "title", "where", "since", "people", "state"}, it
        assert it["where"] and it["since"] and 0 < len(it["title"]) <= findings.TITLE_MAX
    act = {i["title"]: i for i in _by(res, "action_open")}
    assert "Send the marked-up agreement to Fernley Mill" not in act            # the later call says it was sent
    d = act["Draft the liability cap wording"]
    assert d["owner"] == LO and d["due_date"] == "2026-03-03" and d["overdue"] is True
    assert d["where"][0]["call"] == c1 and d["where"][0]["ts"] == "00:30" and d["since"] == "2026-03-02"
    assert act["Review the term sheet"]["overdue"] is False
    assert [i["where"][0]["label"] for i in _by(res, "request_outstanding")] == ["Nursery requests.xlsx, 1.1"]
    assert _by(res, "request_outstanding")[0]["where"][0]["locator"] == "Sheet1 row 4"
    one = _by(res, "one_source_row")
    assert len(one) == 1 and "Fern kit" in one[0]["title"] and one[0]["where"][0]["row"] == {"table": "products", "id": "p1"}
    said = _by(res, "said_vs_documents")
    assert len(said) == 1 and said[0]["where"][0]["ts"] == "03:00" and "2.1 million" in said[0]["title"]
    assert said[0]["people"] == [HB]
    ap = _by(res, "needs_your_approval")
    assert len(ap) == 1 and ap[0]["title"] == "Add a tab for the nursery" and ap[0]["where"][0]["screen"] == "overview"
    n = res["counts"]
    assert n["open"] == sum(n["by_kind"].values()) == len([i for i in res["items"] if i["state"] == "open"])
    assert res["line"].startswith(f"{n['open']} things to look at: ") and "open actions" in res["line"]
    assert [i["since"] for i in res["items"]] == sorted((i["since"] for i in res["items"]), reverse=True)


def test_a_panel_waiting_for_approval_is_on_the_list(seeded, monkeypatch):
    from canongraph import panels
    Sx, *_ = seeded
    monkeypatch.setattr(panels, "pending", lambda store: [{"id": 7, "name": "renewals", "title": "Renewal dates",
                                                           "proposed_by": "Claude", "proposed_at": "2026-03-04T10:00:00Z"}])
    findings.drop_cache(Sx)
    ap = _by(findings.collect(Sx), "needs_your_approval")
    assert {i["where"][0]["screen"] for i in ap} == {"overview", "panels"}
    assert any("Renewal dates" in i["title"] and i["since"] == "2026-03-04" for i in ap)


def test_an_empty_project_has_an_empty_list(Sx):
    res = findings.collect(Sx)
    assert res["items"] == [] and res["counts"]["open"] == 0 and res["line"] == "Nothing to look at."


# ── merging ──────────────────────────────────────────────────────────────────────────────────

def test_the_same_question_from_a_call_and_re_reading_is_one_item_with_both_places(seeded):
    Sx, c1, _ = seeded
    qs = _by(findings.collect(Sx), "open_question")
    cap = [q for q in qs if "insurer" in q["title"]]
    assert len(cap) == 1
    assert {w["from"] for w in cap[0]["where"]} == {"call", "reading"} and all(w["doc_id"] == c1 for w in cap[0]["where"])
    assert len(cap[0]["aliases"]) == 1
    assert any("ferns" in q["title"] for q in qs) and len(qs) == 2          # a different question stays apart


def test_a_question_that_cites_nothing_in_common_is_not_merged(seeded, monkeypatch):
    Sx, c1, c2 = seeded
    _reading(monkeypatch, {"q1": {"id": "q1", "text": "Is the cap acceptable to the insurer?", "open": True, "doc": c2}})
    findings.drop_cache(Sx)
    assert len([q for q in _by(findings.collect(Sx), "open_question") if "insurer" in q["title"]]) == 2


# ── ids and state ────────────────────────────────────────────────────────────────────────────

def test_ids_are_stable_across_recomputation(seeded):
    Sx, *_ = seeded
    a = findings.collect(Sx, today="2026-03-20")
    findings.drop_cache(Sx)
    b = findings.collect(Sx, today="2026-03-21")
    assert [i["id"] for i in a["items"]] == [i["id"] for i in b["items"]] and len({i["id"] for i in a["items"]}) == len(a["items"])
    assert {i["id"]: i["since"] for i in a["items"]} == {i["id"]: i["since"] for i in b["items"]}   # first seen does not move


def test_dismiss_done_and_undo_survive_a_recompute(seeded, monkeypatch):
    Sx, *_ = seeded
    q = _by(findings.collect(Sx), "open_question")[0]
    r = _by(findings.collect(Sx), "request_outstanding")[0]
    assert findings.mark(Sx, q["id"], "dismissed")["state"] == "dismissed"
    assert findings.mark(Sx, r["id"], "done")["item"]["state"] == "done"
    findings.drop_cache(Sx)                                              # the sources recompute: nothing is brought back
    res = findings.collect(Sx)
    assert {i["id"]: i["state"] for i in res["items"]}[q["id"]] == "dismissed"
    assert {i["id"]: i["state"] for i in res["items"]}[r["id"]] == "done"
    assert q["id"] not in {i["id"] for i in findings.select(res)}                  # the open list leaves them out
    assert res["counts"]["dismissed"] == 1 and res["counts"]["done"] == 1
    assert findings.mark(Sx, q["id"], "open")["state"] == "open"
    assert {i["id"]: i["state"] for i in findings.collect(Sx)["items"]}[q["id"]] == "open"
    with pytest.raises(LookupError):
        findings.mark(Sx, "nope", "done")
    with pytest.raises(ValueError):
        findings.mark(Sx, q["id"], "later")


def test_a_mark_on_a_merged_question_holds_through_either_id(seeded, monkeypatch):
    Sx, c1, _ = seeded
    cap = next(q for q in _by(findings.collect(Sx), "open_question") if "insurer" in q["title"])
    findings.mark(Sx, cap["id"], "dismissed")
    _reading(monkeypatch, {})                                            # re-reading no longer holds it; the call's id remains
    findings.drop_cache(Sx)
    mine = [q for q in findings.collect(Sx)["items"] if q["kind"] == "open_question" and "insurer" in q["title"]]
    assert len(mine) == 1 and mine[0]["state"] == "dismissed"


def test_marking_an_action_done_is_the_follow_through_mark_itself(seeded):
    Sx, c1, c2 = seeded
    a = next(i for i in _by(findings.collect(Sx), "action_open") if i["title"] == "Collect the insurer letter")
    item = a["ref"]["item"]
    assert findings.mark(Sx, a["id"], "done")["item"]["state"] == "done"
    assert followup.read_marks(Sx)[c1][item]["status"] == "done"                  # one truth: the follow-through's
    assert not [e for e in __import__("canongraph.overview.factsheet", fromlist=["x"]).payloads(Sx._store(), "finding_mark")]
    assert "Collect the insurer letter" not in {x["text"] for x in callbrief.brief(Sx, [HB])["open_items"]}
    findings.mark(Sx, a["id"], "dismissed")
    assert followup.read_marks(Sx)[c1][item]["status"] == "dropped"
    findings.mark(Sx, a["id"], "open")
    assert item not in followup.read_marks(Sx).get(c1, {})
    assert next(i for i in findings.collect(Sx)["items"] if i["id"] == a["id"])["state"] == "open"
    # a mark made in the call's own follow-through shows on the list
    followup.mark(Sx, c1, item, "dropped")
    assert next(i for i in findings.collect(Sx)["items"] if i["id"] == a["id"])["state"] == "dismissed"


def test_a_tick_is_done_and_undo_unticks(seeded):
    Sx, c1, _ = seeded
    a = next(i for i in _by(findings.collect(Sx), "action_open") if i["title"] == "Draft the liability cap wording")
    summary.tick(Sx, c1, a["ref"]["item"], True)
    assert next(i for i in findings.collect(Sx)["items"] if i["id"] == a["id"])["state"] == "done"
    findings.mark(Sx, a["id"], "open")
    assert not summary.ticks(Sx, c1).get(a["ref"]["item"])
    assert next(i for i in findings.collect(Sx)["items"] if i["id"] == a["id"])["state"] == "open"


# ── a source that fails ──────────────────────────────────────────────────────────────────────

def test_a_failing_source_is_skipped_and_named_and_the_rest_stand(seeded, monkeypatch):
    Sx, *_ = seeded

    def boom(*a, **k):
        raise RuntimeError("unreadable")
    monkeypatch.setattr(requestlist, "view", boom)
    monkeypatch.setattr(rereading, "load", boom)
    findings.drop_cache(Sx)
    res = findings.collect(Sx)
    assert set(res["skipped"]) == {"requests", "open questions"}
    assert not _by(res, "request_outstanding") and not _by(res, "open_question")
    assert _by(res, "action_open") and _by(res, "said_vs_documents") and _by(res, "needs_your_approval")
    assert findings.read_for_ai(Sx)["skipped"] == res["skipped"]


# ── the readers ──────────────────────────────────────────────────────────────────────────────

def test_the_call_brief_reads_the_list(seeded, monkeypatch):
    Sx, c1, c2 = seeded
    seen = []
    real = findings.collect
    monkeypatch.setattr(findings, "collect", lambda S_, *a, **k: seen.append(1) or real(S_, *a, **k))
    page = callbrief.brief(Sx, [HB, RF])
    assert seen
    assert {x["text"] for x in page["open_items"]} >= {"Check the notice period with finance", "Review the term sheet"}
    assert [x["text"] for x in page["waiting_on_us"]] == ["Draft the liability cap wording"]
    qs = [x for x in page["questions"] if "insurer" in x["text"]]
    assert {x["source"] for x in qs} == {"call", "reading"} and all(x["cite"].startswith("Agreement markup") for x in qs)
    assert [x["what"] for x in page["contradicted"]] == ["revenue"]
    findings.mark(Sx, next(i["id"] for i in _by(findings.collect(Sx), "action_open") if i["title"] == "Review the term sheet"), "dismissed")
    assert "Review the term sheet" not in {x["text"] for x in callbrief.brief(Sx, [RF])["open_items"]}


def test_the_overview_next_steps_are_the_open_actions_of_the_list(seeded):
    Sx, c1, c2 = seeded
    steps, n = timeline.next_steps(Sx)
    open_actions = {i["title"] for i in _by(findings.collect(Sx), "action_open")}
    assert {s["text"] for s in steps} == open_actions and n == 2
    assert all(s["call"] and s["where"] and s["doc_id"] for s in steps)
    gone = next(i for i in _by(findings.collect(Sx), "action_open") if i["title"] == steps[0]["text"])
    findings.mark(Sx, gone["id"], "done")
    assert steps[0]["text"] not in {s["text"] for s in timeline.next_steps(Sx)[0]}


def test_the_session_start_text_takes_at_most_five_lines_and_does_not_grow(seeded):
    Sx, *_ = seeded
    res = findings.collect(Sx)
    lines = findings.text_lines(res)
    assert 1 < len(lines) <= 5 and lines[0].startswith("Things to look at") and "open actions" in lines[0]
    outstanding = [{"status": "outstanding", "ref": f"1.{i}", "request": f"Provide the item number {i} of the lease"} for i in range(30)]
    rq = {"lists": [{"name": "Nursery requests.xlsx"}], "as_of": "2026-03-05", "rows": outstanding,
          "counts": {"total": 30, "answered": 0, "received": 0, "outstanding": 30, "not_applicable": 0}}
    ov = {"header": {"project": "Nursery"}, "as_of": "2026-03-05", "requests": rq}
    before = ovtext.session_text(ov)
    after = ovtext.session_text(dict(ov, findings={"counts": res["counts"], "lines": lines}))
    extra = sum(len(x) + 1 for x in lines)
    assert extra <= findings.TEXT_CHARS and len(after) <= len(before) + findings.TEXT_CHARS
    assert "Outstanding: " not in after and "Things to look at" in after
    assert len(after.splitlines()) - len(before.splitlines()) <= 5 and len(lines) <= 5


def test_the_manage_action_is_listed_and_answers(seeded):
    Sx, *_ = seeded
    assert "findings" in slim.manage("help")
    out = json.loads(slim.manage("findings", {}))
    assert out["counts"]["open"] and out["returned"] == len(out["items"]) and out["line"]
    only = json.loads(slim.manage("findings", {"kind": "request_outstanding"}))
    assert [i["kind"] for i in only["items"]] == ["request_outstanding"]
    mine = json.loads(slim.manage("findings", {"person": "hazel"}))
    assert mine["items"] and all(any("hazel" in n.lower() for n in i["people"]) for i in mine["items"])
    assert "kind must be one of" in slim.manage("findings", {"kind": "nonsense"})


def test_routes_need_the_token_validate_and_mark(seeded, client):
    Sx, *_ = seeded
    assert client.get("/api/v1/findings", headers={"Authorization": "Bearer wrong"}).status_code in (401, 403)
    r = client.get("/api/v1/findings")
    assert r.status_code == 200 and r.json()["counts"]["open"] >= 5
    assert client.get("/api/v1/findings", params={"kind": "x"}).status_code == 400
    q = next(i for i in r.json()["items"] if i["kind"] == "open_question")
    assert client.post("/api/v1/findings/mark", json={"id": q["id"]}, headers={"Authorization": "Bearer wrong"}).status_code in (401, 403)
    assert client.post("/api/v1/findings/mark", json={"id": q["id"], "state": "later"}).status_code == 400
    assert client.post("/api/v1/findings/mark", json={"id": "nope", "state": "done"}).status_code == 404
    m = client.post("/api/v1/findings/mark", json={"id": q["id"], "state": "dismissed"})
    assert m.status_code == 200 and m.json()["item"]["state"] == "dismissed"
    assert q["id"] not in {i["id"] for i in client.get("/api/v1/findings").json()["items"]}
    both = client.get("/api/v1/findings", params={"state": "dismissed"}).json()["items"]
    assert [i["id"] for i in both] == [q["id"]]


def test_the_routes_are_on_the_proxy_allow_list():
    rows = (ROOT / "desktop" / "src-tauri" / "allowed_routes.txt").read_text().splitlines()
    assert "GET /api/v1/findings" in rows and "POST /api/v1/findings/mark" in rows


# ── cost ─────────────────────────────────────────────────────────────────────────────────────

def test_cost_cold_and_cached(seeded, capsys):
    Sx, *_ = seeded
    findings.drop_cache(Sx)
    t0 = time.perf_counter()
    findings.collect(Sx)
    cold = time.perf_counter() - t0
    t1 = time.perf_counter()
    for _ in range(20):
        findings.collect(Sx)
    warm = (time.perf_counter() - t1) / 20
    with capsys.disabled():
        print(f"\nCG321_COST cold={cold * 1000:.0f} ms warm={warm * 1000:.2f} ms")
    assert warm < cold and warm < 0.25


def test_cost_on_a_project_of_forty_calls(Sx, monkeypatch, capsys):
    """Forty calls with written summaries (3 actions and a question each): the cold read and the cached read."""
    _reading(monkeypatch, {})
    _requests(monkeypatch, [])
    names = [HB, RF, LO]
    for n in range(40):
        day = f"2026-02-{1 + n % 28:02d}" if n < 28 else f"2026-03-{n - 27:02d}"
        d = call(Sx, f"Nursery call {n}", day, names[n % 3:] + names[:n % 3], FILLER + [(RF, 20, f"Fine, item {n}.")])
        write(Sx, d, [(f"Order tray number {n} {k}", names[k % 3], f"00:{10 + k}", None) for k in range(3)],
              open_questions=[{"text": f"Is tray {n} ready for the shop?", "ts": "01:00"}])
    findings.drop_cache(Sx)
    t0 = time.perf_counter()
    res = findings.collect(Sx)
    cold = time.perf_counter() - t0
    t1 = time.perf_counter()
    for _ in range(20):
        findings.collect(Sx)
    warm = (time.perf_counter() - t1) / 20
    with capsys.disabled():
        print(f"\nCG321_COST40 items={len(res['items'])} cold={cold * 1000:.0f} ms warm={warm * 1000:.2f} ms")
    assert len(_by(res, "action_open")) >= 100 and warm < 0.25


def test_a_call_with_only_the_built_in_summary_gives_no_contradicted_figure(seeded, monkeypatch):
    """Seen on a real project: the built-in digest's differences were all false alarms."""
    from canongraph import findings as FN
    from canongraph.calls import summary
    monkeypatch.setattr(summary, "stored", lambda S, d: {"engine": "rules", "summary": {
        "figures": [{"measure": "Seedlings", "value": "400", "ts": "00:10", "documents_say": {"value": "300", "document": "Larch plan.md"}}]}})
    FN._CACHE.clear() if hasattr(FN, "_CACHE") else None
    assert FN._said(seeded, [{"doc_id": "x", "day": "2026-11-03", "title": "Fern call"}]) == []
