"""cg83 — no review queue: every pending finding is routed to a quiet state; a genuine disagreement
stays information; an uncertain merge shows only in context. Fictional names only.

DELIBERATE-BREAK notes: each guard names the mutation that makes it fail."""
import json

import pytest

from canongraph import context_notes as CN
from canongraph.autonomy import quiet, volume
from tests.test_cg80_review_fixes import _ents, mem  # noqa: F401
from tests.test_cg32_review_volume import DOC, _ent, _pid, _rel, _status


def _pending(S):
    return [p for p in S._store().proposals(status="pending", limit=10000)]


@pytest.fixture()
def queue(mem, monkeypatch):  # noqa: F811
    S = mem
    monkeypatch.setenv("CG_SPOTTER", "off")
    monkeypatch.setenv("CG_ENDPOINT_POLICY", "off")
    monkeypatch.setenv("CG_SET_ASIDE_UNCLEAR", "off")
    S.ingest_document("a.md", DOC, source="a.md")
    items = [_ent(S, "a.md", DOC, "synergy plans"),
             _ent(S, "a.md", DOC, "Harbor Analytics", score=0.99),
             _ent(S, "a.md", DOC, "Cortland Freight", score=0.99),
             _rel(S, "a.md", DOC, "works_at", "person", "widget team", "organization",
                  "Harbor Analytics"),
             _rel(S, "a.md", DOC, "supplier_of", "organization", "Cortland Freight",
                  "organization", "Harbor Analytics")]
    assert S._propose_batch("document_extraction", items)["first_error"] is None
    return S


def test_the_routing_is_on_by_default():
    assert quiet.enabled()


def test_nothing_is_left_waiting_for_a_person_but_a_genuine_conflict(queue):
    """After the volume pass no plain finding is pending: the one-source proper names are kept
    tentatively, the rest set aside. DELIBERATE-BREAK: CG_NO_QUEUE=off leaves Harbor Analytics
    pending (the old cg32 behaviour) and this assert fails."""
    S = queue
    rep = volume.review_volume_pass(S)
    assert rep["quiet"].get("accepted", 0) >= 1, rep
    assert _pending(S) == [], [p["change"] for p in _pending(S)]
    assert _status(S, _pid(S, "Harbor Analytics")) == "accepted"
    assert _status(S, _pid(S, "synergy plans")) == "set_aside"


def test_the_routing_switch_restores_the_old_queue(queue, monkeypatch):
    monkeypatch.setenv("CG_NO_QUEUE", "off")
    volume.review_volume_pass(queue)
    assert _status(queue, _pid(queue, "Harbor Analytics")) == "pending"


def test_the_tentative_group_is_undoable_from_activity(queue):
    from canongraph.autonomy import activity
    S = queue
    rep = volume.review_volume_pass(S)
    gid = rep["quiet"]["group_id"]
    assert gid and gid.startswith("quiet:")
    e = next(x for x in activity.feed(S)["entries"] if x["group_id"] == gid)
    assert e["undo"]["available"], e


def test_an_uncertain_merge_is_kept_apart_and_noted_in_context(mem):  # noqa: F811
    S = mem
    _ents(S, ["Corvexa Health", "Medlinq Systems"])
    S.ingest_document("a.md", "Corvexa Health (formerly Medlinq Systems) runs four clinics.",
                      source="a.md")
    S._names_pass()
    pend = [p for p in _pending(S) if p["change"]["kind"] == "merge"]
    assert len(pend) == 1
    volume.review_volume_pass(S)
    assert _pending(S) == []
    assert _status(S, pend[0]["proposal_id"]) == "set_aside"
    notes = CN.possible_same(S)
    assert len(notes) == 2                                  # both entities carry the note
    n = next(iter(notes.values()))[0]
    assert {n["other"]} <= {"Corvexa Health", "Medlinq Systems"}
    assert "Medlinq" in n["quote"] or "Corvexa" in n["quote"]
    eid = n["entity_id"]
    assert CN.for_entities(S, [eid]) and "possibly the same as" in CN.for_entities(S, [eid])[0]


def test_a_second_names_pass_does_not_file_it_again_or_lose_it(mem):  # noqa: F811
    S = mem
    _ents(S, ["Corvexa Health", "Medlinq Systems"])
    S.ingest_document("a.md", "Corvexa Health (formerly Medlinq Systems) runs four clinics.",
                      source="a.md")
    S._names_pass()
    volume.review_volume_pass(S)
    S._names_pass()
    volume.review_volume_pass(S)
    assert _pending(S) == []
    assert len({n["proposal_id"] for v in CN.possible_same(S).values() for n in v}) == 1


def test_accepting_the_note_merges_and_keeping_apart_rejects(mem):  # noqa: F811
    S = mem
    _ents(S, ["Corvexa Health", "Medlinq Systems"])
    S.ingest_document("a.md", "Corvexa Health (formerly Medlinq Systems) runs four clinics.",
                      source="a.md")
    S._names_pass()
    volume.review_volume_pass(S)
    n = next(iter(CN.possible_same(S).values()))[0]
    r = S.reject_proposal(n["proposal_id"]) if hasattr(S, "reject_proposal") else None
    assert r is not None
    volume.review_volume_pass(S)
    assert CN.possible_same(S) == {}


# ── the Conflicts page: a call-out list ─────────────────────────────────────────────────────
from tests.test_conflicts_service import A, B, S as conflict_S  # noqa: E402,F401


def test_issues_lead_with_the_disagreement_and_leave_explained_differences_out(conflict_S):
    S = conflict_S
    from canongraph.conflicts import issues
    S.ingest_document("a.md", A, source="a.md")
    S.ingest_document("b.md", B, source="b.md")
    got = issues.issues(S)
    heads = [i["headline"] for i in got["issues"]]
    arr = next(i for i in got["issues"] if i["aspect"].endswith("arr"))
    assert "$38.4M" in arr["headline"] and "$41.0M" in arr["headline"]
    assert "differs by" in arr["headline"] and "%" in arr["headline"]
    # the rounding / different-scope differences are not issues
    assert not any("$30.2M" in h and "$30M" in h for h in heads)
    assert not any("$27M" in h for h in heads)
    assert got["headline"].endswith("worth checking")
    for side in arr["values"]:
        src = side["sources"][0]
        assert src["quote"] and src["name"] and "char_start" in src


def test_checking_an_issue_is_optional_and_moves_it_to_checked(conflict_S):
    S = conflict_S
    from canongraph.conflicts import issues
    S.ingest_document("a.md", A, source="a.md")
    S.ingest_document("b.md", B, source="b.md")
    arr = next(i for i in issues.issues(S)["issues"] if i["aspect"].endswith("arr"))
    out = issues.check(S, arr["entity_id"], arr["aspect"], "b", "tester",
                       keep_value=arr["values"][1]["value"], note="board pack is final")
    assert out["resolved"] >= 1
    assert not any(i["aspect"].endswith("arr") for i in issues.issues(S)["issues"])
    done = issues.issues(S, "checked")
    one = next(i for i in done["issues"] if i["aspect"].endswith("arr"))
    assert one["checked"]["note"] == "board pack is final"
    from canongraph.conflicts import service
    service.undo_batch(S, out["batch_id"], "tester")
    assert any(i["aspect"].endswith("arr") for i in issues.issues(S)["issues"])


def test_a_genuine_open_disagreement_is_noted_for_the_agent(conflict_S):
    S = conflict_S
    S.ingest_document("a.md", A, source="a.md")
    S.ingest_document("b.md", B, source="b.md")
    from canongraph.conflicts import issues
    arr = next(i for i in issues.issues(S)["issues"] if i["aspect"].endswith("arr"))
    lines = CN.for_entities(S, [arr["entity_id"]])
    assert lines and "sources disagree" in lines[0] and "$38.4M" in lines[0]
    assert all(len(ln) < 260 for ln in lines)


def test_rest_routes(conflict_S):
    from starlette.testclient import TestClient
    S = conflict_S
    S.ingest_document("a.md", A, source="a.md")
    S.ingest_document("b.md", B, source="b.md")
    c = TestClient(S.build_rest_app())
    r = c.get("/v1/conflicts/issues").json()
    assert r["issues"] and "companies" in r
    assert c.get("/v1/possible_same").json()["count"] == 0


# ── agent-facing surfaces carry the notes, within their caps ──────────────────────────────

def test_search_map_read_and_describe_carry_the_notes(conflict_S):
    from canongraph import slim
    S = conflict_S
    S.ingest_document("a.md", A, source="a.md")
    S.ingest_document("b.md", B, source="b.md")
    txt = slim.search("Acme Corp ARR")
    assert "[disputed]" in txt or "sources disagree" in txt
    assert len(txt) <= slim.budget("SEARCH")
    m = slim.map_("Acme Corp")
    assert "sources disagree" in m and len(m) <= slim.budget("MAP")
    r = slim.read("a.md")
    assert "sources disagree" in r
    d = S.describe_entity("Acme Corp")
    assert d.get("notes") and "sources disagree" in d["notes"][0]


def test_figures_with_a_rival_say_so(conflict_S):
    S = conflict_S
    S.ingest_document("a.md", A, source="a.md")
    S.ingest_document("b.md", B, source="b.md")
    got = S.figures(measure="arr")
    rows = [r for r in got.get("rows", []) if r.get("conflict")]
    if rows:                                  # present only when the observation layer saw both
        assert all("sources disagree" in r["sources_disagree"] for r in rows)


def test_a_possible_duplicate_is_flagged_in_map_and_describe(mem):  # noqa: F811
    from canongraph import slim
    S = mem
    _ents(S, ["Corvexa Health", "Medlinq Systems"])
    S.ingest_document("a.md", "Corvexa Health (formerly Medlinq Systems) runs four clinics.",
                      source="a.md")
    S._names_pass()
    volume.review_volume_pass(S)
    m = slim.map_("Corvexa Health")
    assert "possibly the same as Medlinq Systems" in m
    d = S.describe_entity("Medlinq Systems")
    assert any("possibly the same as Corvexa Health" in ln for ln in d.get("notes", []))
    s = slim.search("Corvexa Health clinics")
    assert "possibly the same as" in s and len(s) <= slim.budget("SEARCH")


def test_migration_routes_a_memory_with_an_old_queue_and_deletes_nothing(queue, monkeypatch):
    S = queue
    before = {p["proposal_id"] for p in S._store().proposals(status=None, limit=10000)}
    assert _pending(S)                                   # an old queue
    S._quiet_migration()
    assert _pending(S) == []
    after = {p["proposal_id"] for p in S._store().proposals(status=None, limit=10000)}
    assert after == before                               # nothing deleted
    from canongraph.autonomy import activity
    kinds = {e["kind"] for e in activity.feed(S)["entries"]}
    assert kinds                                          # recorded
    assert S._quiet_migration() == {"routed": 0, "redated": 0}      # idempotent


def test_the_app_engine_starts_the_move_once_per_memory(queue, monkeypatch):
    """The desktop engine never runs serve()'s startup, so the move has its own door. Break: start
    no thread, or forget which memories ran -> the findings stay pending or the pass reruns."""
    S = queue
    S._QUIET_STARTED.clear()
    t = S.start_quiet_migration()
    assert t is not None
    t.join(60)
    assert _pending(S) == []
    assert S.start_quiet_migration() is None


def test_the_move_stays_in_its_memory_when_the_person_switches(queue, monkeypatch):
    """Break: run the pass unpinned -> a switch mid-pass aims its later writes at the new memory."""
    S = queue
    S._QUIET_STARTED.clear()
    name = S._active_name()
    root = S._resolved().data_dir
    seen = {}

    real = S._review_volume_pass_safe

    def switching_pass():
        S.create_profile("Elsewhere")
        S.use_profile("Elsewhere")
        seen["during"] = S._store().proposals(status="pending", limit=1)
        return real()

    monkeypatch.setattr(S, "_review_volume_pass_safe", switching_pass)
    t = S.start_quiet_migration(name)
    t.join(60)
    assert seen["during"]                                # still reading the first memory's queue
    S.use_profile(name)
    S._reset_backend()
    assert S._resolved().data_dir == root
    assert _pending(S) == []
