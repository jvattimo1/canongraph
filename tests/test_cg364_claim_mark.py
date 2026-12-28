"""cg364 - an advisory claim on a finding: one AI app says "I am on this one"; the others and the person see it.
Invented data (Larch, Alder, Sorrel, Birch, Linden, Juniper); no model, no network."""
import json

import pytest

from canongraph import findings, session_log, slim
from tests._calm_memory import calm_memory  # noqa: F401
from tests.test_cg154_calls_to_sort import S  # noqa: F401
from tests.test_cg211_call_list import Sx  # noqa: F401
from tests.test_cg321_findings import seeded  # noqa: F401


@pytest.fixture()
def me(monkeypatch):
    """This session is `Alder Desk`; `other()` turns into a second session, `Birch Chat`."""
    monkeypatch.setattr(session_log, "_PROCESS", "sess-alder")
    monkeypatch.setattr(session_log, "_app", lambda: "Alder Desk")

    def other(app="Birch Chat", session="sess-birch"):
        monkeypatch.setattr(session_log, "_PROCESS", session)
        monkeypatch.setattr(session_log, "_app", lambda: app)

    def back():
        monkeypatch.setattr(session_log, "_PROCESS", "sess-alder")
        monkeypatch.setattr(session_log, "_app", lambda: "Alder Desk")
    other.back = back
    return other


def _open(Sx):
    return [i for i in findings.collect(Sx)["items"] if i["state"] == "open"]


def _file(Sx):
    return findings._claims_path(Sx)


def _read_items(Sx):
    return {i["id"]: i for i in findings.read_for_ai(Sx)["items"]}


def test_claim_then_refresh_by_the_same_session(seeded, me):
    Sx, *_ = seeded
    fid = _open(Sx)[0]["id"]
    out = findings.claim(Sx, fid)
    assert out["id"] == fid and out["claimed"] is True
    assert out["claimed_by"]["app"] == "Alder Desk" and out["claimed_by"]["you"] is True
    assert out["claimed_by"]["since"].endswith("Z") and len(out["claimed_by"]["since"]) == 20
    again = findings.claim(Sx, fid)
    assert again["claimed"] is True and again["claimed_by"]["you"] is True


def test_another_session_is_told_and_nothing_changes(seeded, me):
    Sx, *_ = seeded
    fid = _open(Sx)[0]["id"]
    findings.claim(Sx, fid)
    before = _file(Sx).read_text()
    me.__call__()                       # now Birch Chat
    out = findings.claim(Sx, fid)
    assert out == {"id": fid, "claimed": False,
                   "claimed_by": {"app": "Alder Desk", "since": out["claimed_by"]["since"], "you": False}}
    assert _file(Sx).read_text() == before
    # asking to let go of somebody else's claim changes nothing and says so
    rel = findings.claim(Sx, fid, release=True)
    assert rel["released"] is False and rel["claimed_by"]["you"] is False and rel["note"]
    assert _file(Sx).read_text() == before


def test_release_removes_only_your_own_claim(seeded, me):
    Sx, *_ = seeded
    fid = _open(Sx)[0]["id"]
    findings.claim(Sx, fid)
    out = findings.claim(Sx, fid, release=True)
    assert out == {"id": fid, "claimed": False, "released": True}
    assert fid not in findings._read_claims(Sx)
    me.__call__()
    assert findings.claim(Sx, fid)["claimed"] is True          # free for the other app now


def test_a_claim_lapses_after_the_ttl_and_is_pruned_on_write(seeded, me, monkeypatch):
    Sx, *_ = seeded
    a, b = [i["id"] for i in _open(Sx)[:2]]
    t0 = 1_800_000_000.0
    monkeypatch.setattr(findings.time, "time", lambda: t0)
    findings.claim(Sx, a)
    monkeypatch.setattr(findings.time, "time", lambda: t0 + findings.CLAIM_TTL_S - 1)
    assert a in findings._read_claims(Sx)
    me.__call__()
    assert findings.claim(Sx, a)["claimed"] is False
    monkeypatch.setattr(findings.time, "time", lambda: t0 + findings.CLAIM_TTL_S + 1)
    assert findings._read_claims(Sx) == {}
    assert "claimed_by" not in _read_items(Sx)[a]
    assert findings.claim(Sx, a)["claimed"] is True             # the other app may take it now
    findings.claim(Sx, b)                                       # a write: the lapsed one is gone from the file
    assert set(json.loads(_file(Sx).read_text())) == {a, b}
    monkeypatch.setattr(findings.time, "time", lambda: t0 + 3 * findings.CLAIM_TTL_S)
    me.back()
    findings.claim(Sx, a)
    assert set(json.loads(_file(Sx).read_text())) == {a}


def test_at_most_500_claims_are_kept_dropping_the_oldest(seeded):
    Sx, *_ = seeded
    now = findings.time.time()
    big = {f"k{n}": {"app": "Linden Pad", "session": "s", "at": now - 1000 + n * 0.001} for n in range(findings.CLAIMS_MAX + 5)}
    findings._write_claims(Sx, big)
    kept = json.loads(_file(Sx).read_text())
    assert len(kept) == findings.CLAIMS_MAX and "k0" not in kept and f"k{findings.CLAIMS_MAX + 4}" in kept


def test_an_unknown_or_closed_id_is_not_on_the_list(seeded, me):
    Sx, *_ = seeded
    with pytest.raises(LookupError, match="That is not on the list any more."):
        findings.claim(Sx, "no-such-item")
    from canongraph import findings as F
    fid = _open(Sx)[0]["id"]
    F.mark(Sx, fid, "dismissed")
    with pytest.raises(LookupError):
        findings.claim(Sx, fid)


def test_an_alias_claims_the_item_under_its_own_id(seeded, me):
    Sx, *_ = seeded
    it = next((i for i in _open(Sx) if i.get("aliases")), None)
    if it is None:
        pytest.skip("no item with an alias in this project")
    out = findings.claim(Sx, it["aliases"][0])
    assert out["id"] == it["id"] and it["id"] in findings._read_claims(Sx)


def test_marking_done_or_dismissed_drops_the_claim_but_open_keeps_it(seeded, me):
    Sx, *_ = seeded
    a, b = [i["id"] for i in _open(Sx) if i["kind"] != "action_open"][:2]
    findings.claim(Sx, a)
    findings.claim(Sx, b)
    findings.mark(Sx, a, "done")
    assert a not in findings._read_claims(Sx) and b in findings._read_claims(Sx)
    findings.mark(Sx, b, "dismissed")
    assert findings._read_claims(Sx) == {}


def test_a_claim_shows_on_the_next_read_and_the_cached_items_are_not_touched(seeded, me):
    Sx, *_ = seeded
    res = findings.collect(Sx)
    fid = _open(Sx)[0]["id"]
    assert all("claimed_by" not in i for i in _read_items(Sx).values())
    findings.claim(Sx, fid)
    got = _read_items(Sx)                                       # no drop_cache between: the cache is not keyed on claims
    assert got[fid]["claimed_by"]["app"] == "Alder Desk" and got[fid]["claimed_by"]["you"] is True
    assert sum("claimed_by" in i for i in got.values()) == 1
    assert findings.collect(Sx) is res                          # still the cached answer
    assert all("claimed_by" not in i for i in res["items"])     # and never changed
    me.__call__()
    assert _read_items(Sx)[fid]["claimed_by"] == {"app": "Alder Desk", "since": got[fid]["claimed_by"]["since"], "you": False}


def test_an_unreadable_claims_file_never_fails_a_read(seeded, me, monkeypatch):
    Sx, *_ = seeded
    fid = _open(Sx)[0]["id"]
    findings.claim(Sx, fid)
    _file(Sx).write_text("{ not json")
    out = findings.read_for_ai(Sx)
    assert out["items"] and all("claimed_by" not in i for i in out["items"])
    _file(Sx).write_text(json.dumps(["a", "list"]))
    assert all("claimed_by" not in i for i in findings.read_for_ai(Sx)["items"])
    _file(Sx).write_text(json.dumps({fid: {"app": 7, "session": None, "at": "now"}}))
    assert all("claimed_by" not in i for i in findings.read_for_ai(Sx)["items"])
    monkeypatch.setattr(findings, "_read_claims", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert findings.read_for_ai(Sx)["items"]


def test_the_file_holds_only_ids_app_session_and_time(seeded, me):
    Sx, *_ = seeded
    it = _open(Sx)[0]
    findings.claim(Sx, it["id"])
    raw = _file(Sx).read_text()
    assert _file(Sx).name == "claims.json" and _file(Sx).parent == findings._seen_path(Sx).parent
    data = json.loads(raw)
    assert list(data) == [it["id"]]
    assert set(data[it["id"]]) == {"app", "session", "at"}
    assert isinstance(data[it["id"]]["at"], (int, float))
    assert it["title"] not in raw


def test_without_a_named_app_the_claim_says_an_ai_app(seeded, monkeypatch):
    Sx, *_ = seeded
    monkeypatch.setattr(session_log, "_app", lambda: None)
    out = findings.claim(Sx, _open(Sx)[0]["id"])
    assert out["claimed_by"]["app"] == "an AI app"


def test_the_manage_action_is_listed_and_reaches_it(seeded, me):
    Sx, *_ = seeded
    helptext = slim.manage("help")
    assert "finding_claim" in helptext
    one = slim.manage("help", topic="finding_claim")
    assert "id: str (required)" in one and "release" in one
    assert "claimed_by" in slim.manage("help", topic="findings") and "finding_claim" in slim.manage("help", topic="findings")
    fid = _open(Sx)[0]["id"]
    out = json.loads(slim.manage("finding_claim", {"id": fid}))
    assert out["claimed"] is True and out["claimed_by"]["you"] is True
    listed = {i["id"]: i for i in json.loads(slim.manage("findings", {}))["items"]}
    assert listed[fid]["claimed_by"]["app"] == "Alder Desk"
    assert json.loads(slim.manage("finding_claim", {"id": fid, "release": True}))["released"] is True
    gone = slim.manage("finding_claim", {"id": "no-such-item"})
    assert "not on the list" in gone and "not_found" in gone


def test_read_only_mode_refuses_it(seeded, me, monkeypatch):
    Sx, *_ = seeded
    fid = _open(Sx)[0]["id"]
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert "CG_READ_ONLY=1: refusing `finding_claim`" in slim.manage("finding_claim", {"id": fid})
    import canongraph.server as Srv
    assert Srv.finding_claim(fid)["reason"] == "read_only"
    monkeypatch.delenv("CG_READ_ONLY")
    assert not _file(Sx).exists() or fid not in findings._read_claims(Sx)


# ── review round (cg364 review: M1, L1, L3, L4) ────────────────────────────────────────────────

def test_two_apps_asking_at_once_only_one_is_told_it_has_it(seeded, monkeypatch):
    # M1: the read, the change and the write are one step under a lock shared by every process.
    import threading
    Sx, *_ = seeded
    fid = _open(Sx)[0]["id"]
    who = threading.local()
    monkeypatch.setattr(findings, "_me", lambda: ("Alder Desk", who.s))
    slow = findings._read_claims
    gate = threading.Barrier(2, timeout=5)

    def read(S, now=None):
        got = slow(S, now)
        try:
            gate.wait(timeout=0.3)      # unlocked, both would read "nobody" here and both would write
        except threading.BrokenBarrierError:
            pass
        return got
    monkeypatch.setattr(findings, "_read_claims", read)
    out = {}

    def go(s):
        who.s = s
        out[s] = findings.claim(Sx, fid)
    ts = [threading.Thread(target=go, args=(s,)) for s in ("sess-a", "sess-b")]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(r["claimed"] for r in out.values()) == [False, True]
    assert len(json.loads(_file(Sx).read_text())) == 1


def test_a_time_that_is_not_a_time_is_not_a_claim(seeded, me):
    # L1: one bad row hid every claim, and claiming that id raised
    Sx, *_ = seeded
    a, b = [i["id"] for i in _open(Sx)[:2]]
    findings.claim(Sx, b)
    data = json.loads(_file(Sx).read_text())
    for bad in (float("nan"), float("inf"), 1e20, findings.time.time() + 86400):
        data[a] = {"app": "Linden Pad", "session": "s", "at": bad}
        _file(Sx).write_text(json.dumps(data))
        items = _read_items(Sx)
        assert "claimed_by" not in items[a] and items[b]["claimed_by"]["you"] is True
        assert findings.claim(Sx, a)["claimed"] is True
        findings.claim(Sx, a, release=True)


def test_one_app_holds_only_so_many_at_once(seeded, me, monkeypatch):
    # L3: its oldest goes first; another app's claims are left alone
    Sx, *_ = seeded
    monkeypatch.setattr(findings, "CLAIMS_EACH", 2)
    ids = [i["id"] for i in _open(Sx)]
    assert len(ids) >= 4
    me()
    findings.claim(Sx, ids[3])
    me.back()
    t0 = findings.time.time() - 10
    for n, fid in enumerate(ids[:3]):
        monkeypatch.setattr(findings.time, "time", lambda n=n: t0 + n)
        findings.claim(Sx, fid)
    assert set(json.loads(_file(Sx).read_text())) == {ids[1], ids[2], ids[3]}


def test_a_claim_is_not_shown_on_an_item_that_is_no_longer_open(seeded, me):
    # L4: closed somewhere that does not drop the claim (here: the file still names it)
    Sx, *_ = seeded
    it = next(i for i in _open(Sx) if i["kind"] != "action_open")
    findings.claim(Sx, it["id"])
    keep = _file(Sx).read_text()
    findings.mark(Sx, it["id"], "done")
    _file(Sx).write_text(keep)
    got = {i["id"]: i for i in findings.read_for_ai(Sx, state="all")["items"]}[it["id"]]
    assert got["state"] == "done" and "claimed_by" not in got
